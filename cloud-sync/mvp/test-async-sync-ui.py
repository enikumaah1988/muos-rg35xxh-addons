"""同期中のUI操作分離・安全な中断終了（Issue #21）の検証。"""
import argparse
import json
import os
import stat
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event as ThreadEvent
from unittest.mock import Mock, patch

from drive_gui import run as run_gui
from drive_sync import App, Stop


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def async_ui_test(base, rclone):
    lab = base / "lab-ui"
    root = base / "cfg-ui"
    root.mkdir(parents=True)
    (lab / "local" / "roms" / "GBA").mkdir(parents=True, exist_ok=True)
    (lab / "local" / "roms" / "GBA" / "keep.gba").write_bytes(b"gba-data")
    write_json(root / "profile.json", {
        "model": "rg35xxh",
        "device": "rg35xxh-test",
        "rclone": str(rclone),
        "scopes": [{
            "id": "roms-gba",
            "local": str(lab / "local" / "roms" / "GBA"),
            "remote": "Gaming/roms/gba",
            "enabled": True,
            "label": "GBA ROM",
        }],
    })
    app = App(root, lab=lab, guard=lambda: None)

    # 1. 同期中の UI 操作分離（閲覧・移動は可能、競合操作は禁止、終了確認は継続復帰可能）
    started = ThreadEvent()
    release = ThreadEvent()
    finished = ThreadEvent()
    calls = []

    def fake_sync(progress=lambda text: None, *, cancel=None):
        progress("1/1 GBA ROM  ローカル準備中")
        started.set()
        release.wait(timeout=5)
        calls.append((cancel, cancel.is_set() if cancel is not None else None))
        if cancel is not None and cancel.is_set():
            raise Stop("同期を中断しました")
        finished.set()

    app.sync = fake_sync
    script = iter([
        "accept", "accept",  # 同期確認 -> 今すぐ同期する (開始)
    ])

    phase2 = iter([
        "down", "accept",                  # 同期対象 (home focus 1)
        "accept",                          # GBA
        "accept",                          # GBA ROM トグル試行 -> 同期中は変更不可
        "back", "back",                    # home へ戻る (focus=0)
        "accept",                          # 同期確認 (focus=0) -> 二重同期禁止で拒否
        "down", "down", "accept",          # 同期結果 (focus=2, 閲覧可能)
        "back",                            # home (focus=0)
        "down", "down", "down", "accept",  # 受信版反映 (focus=3) -> 同期中は拒否 (focus=3 のまま)
        "down", "accept",                  # 詳細設定 (prefs, focus=4)
        "accept",                          # アカウント設定 (prefs focus=0) -> 同期中は拒否
        "down", "accept",                  # ストレージ容量 (prefs focus=1, 閲覧可能)
        "back",                            # prefs (focus=1 に復元)
        "down", "accept",                  # 接続先フォルダー変更 (prefs focus=2) -> 同期中は拒否
        "back",                            # home (focus=0)
        "back",                            # 同期中に戻る -> 終了確認画面 (sync-exit-confirm)
        "accept",                          # 同期を続けて画面に戻る (index 0)
    ])

    stage = {"step": 0}
    polls = {"count": 0}
    screen = Mock()

    def poll_event(_ev):
        polls["count"] += 1
        return polls["count"] % 2 == 1

    def next_cmd(_ev):
        if stage["step"] == 0:
            try:
                return next(script)
            except StopIteration:
                assert started.wait(timeout=2), "同期スレッドが開始しませんでした"
                stage["step"] = 1
        if stage["step"] == 1:
            try:
                return next(phase2)
            except StopIteration:
                release.set()
                assert finished.wait(timeout=2), "同期スレッドが完了しませんでした"
                stage["step"] = 2
                return None
        # 完了メッセージを 1 フレーム反映してから安全に終了する
        if stage["step"] == 2:
            stage["step"] = 3
            return None
        return "back"

    screen.api.SDL_PollEvent.side_effect = poll_event
    with patch("drive_gui.command", side_effect=next_cmd), patch("drive_gui.sleep"):
        run_gui(screen, app)

    assert len(calls) == 1 and calls[0][0] is not None and calls[0][1] is False
    assert app.scopes[0]["enabled"] is True, "同期中に同期対象が変更されてはいけません"
    draw_calls = screen.draw.call_args_list
    titles = [c.args[0] for c in draw_calls]
    hints = [str(c.args[3]) for c in draw_calls]
    assert any("ローカル準備中" in h and "同期中" in h for h in hints)
    assert all(c.args[4] is False for c in draw_calls), "同期中は全面ロック状態にしないこと"
    assert "同期結果" in titles and "ストレージ容量" in titles, f"titles={titles}"
    assert "同期処理が実行中です" in titles
    assert any("同期中は同期対象を変更できません" in h for h in hints)
    assert any("現在は同期中です。完了後に再実行してください" in h for h in hints)
    assert any("同期中は受信版を反映できません" in h for h in hints)
    assert any("同期中はアカウント設定を変更・参照できません" in h for h in hints)
    assert any("同期中はドライブ参照・接続先変更を行えません" in h for h in hints)
    assert any("同期が完了しました" in h for h in hints)

    # 2. 同期中に「同期を安全に中断して終了」を選んだ場合、cancel が伝播しスレッド終了後に抜ける
    started2 = ThreadEvent()
    cancelled2 = ThreadEvent()
    joined2 = ThreadEvent()

    def cancellable_sync(progress=lambda text: None, *, cancel=None):
        started2.set()
        assert cancel is not None
        cancel.wait(timeout=5)
        if cancel.is_set():
            cancelled2.set()
        joined2.set()
        raise Stop("同期を中断しました")

    app.sync = cancellable_sync
    exit_cmds = iter(["accept", "accept", "__WAIT__", "back", "down", "accept"])
    polls2 = {"count": 0}
    screen2 = Mock()

    def poll2(_ev):
        polls2["count"] += 1
        return polls2["count"] % 2 == 1

    def next_cmd2(_ev):
        cmd = next(exit_cmds, None)
        if cmd == "__WAIT__":
            assert started2.wait(timeout=2)
            return next(exit_cmds)
        return cmd

    screen2.api.SDL_PollEvent.side_effect = poll2
    with patch("drive_gui.command", side_effect=next_cmd2), patch("drive_gui.sleep"):
        run_gui(screen2, app)

    assert cancelled2.is_set() and joined2.is_set()


def subprocess_cancel_test(base):
    root = base / "cfg-cancel"
    lab = base / "lab-cancel"
    root.mkdir(parents=True)
    (root / "rclone.conf").touch()
    (lab / "local" / "roms" / "GBA").mkdir(parents=True, exist_ok=True)
    (lab / "local" / "roms" / "GBA" / "save.gba").write_bytes(b"important-save")
    (lab / "remote" / "Gaming" / "roms" / "gba").mkdir(parents=True, exist_ok=True)

    # 子プロセスとして長時間実行されるフェイク rclone を用意し、Popen 中断時に確実に終了し lock が解放されることを検証
    marker = base / "bisync-started.flag"
    fake_py = base / "fake_rclone.py"
    fake_py.write_text(
        f"""import json, pathlib, sys, time
args = sys.argv[1:]
for idx, a in enumerate(args):
    if a in ("--config", "--cache-dir", "--contimeout", "--timeout", "--log-level", "--drive-root-folder-id", "--retries", "--low-level-retries"):
        continue
cmd = next((a for a in args if not a.startswith("-") and a not in (str(args[args.index("--config")+1]) if "--config" in args else "", str(args[args.index("--cache-dir")+1]) if "--cache-dir" in args else "")), "")
if "version" in args:
    print("rclone v1.76.0")
elif "listremotes" in args:
    print("gdrive:")
elif "about" in args:
    print(json.dumps({{"total": 1000, "used": 100}}))
elif "lsjson" in args:
    print("[]")
elif "bisync" in args:
    pathlib.Path({str(marker)!r}).write_text("started", encoding="utf-8")
    time.sleep(10)
elif "mkdir" in args:
    pass
""",
        encoding="utf-8",
    )
    if os.name == "nt":
        wrapper = base / "fake_rclone.cmd"
        wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{fake_py}" %*\r\n', encoding="utf-8")
    else:
        wrapper = base / "fake_rclone.sh"
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake_py}" "$@"\n', encoding="utf-8")
        wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)

    write_json(root / "profile.json", {
        "model": "rg35xxh",
        "device": "rg35xxh-cancel",
        "rclone": str(wrapper),
        "scopes": [{
            "id": "roms-gba",
            "local": str(lab / "local" / "roms" / "GBA"),
            "remote": "Gaming/roms/gba",
            "enabled": True,
            "label": "GBA ROM",
        }],
    })
    app = App(root, lab=lab, guard=lambda: None)
    cancel = ThreadEvent()

    from threading import Thread
    result = {}

    def worker():
        try:
            app.sync(cancel=cancel)
        except BaseException as exc:
            result["error"] = exc

    thread = Thread(target=worker)
    thread.start()
    deadline = __import__("time").monotonic() + 5
    while not marker.exists() and "error" not in result and __import__("time").monotonic() < deadline:
        __import__("time").sleep(0.05)
    assert marker.exists(), f"bisync プロセスが開始しませんでした: {result!r}"
    cancel.set()
    thread.join(timeout=5)
    assert not thread.is_alive(), "中断後に同期スレッドが残留しています"
    assert isinstance(result.get("error"), Stop), f"期待外の終了結果: {result}"
    assert "中断" in str(result["error"])
    assert not (root / "sync.lock").exists(), "中断後に sync.lock が残っています"
    assert (lab / "local" / "roms" / "GBA" / "save.gba").read_bytes() == b"important-save"


def real_rclone_cancel_token_test(base, rclone):
    root = base / "cfg-real"
    lab = base / "lab-real"
    root.mkdir(parents=True)
    (root / "rclone.conf").touch()
    (lab / "local" / "roms" / "GBA").mkdir(parents=True, exist_ok=True)
    (lab / "local" / "roms" / "GBA" / "demo.gba").write_bytes(b"demo-rom")
    (lab / "remote" / "Gaming" / "roms" / "gba").mkdir(parents=True, exist_ok=True)
    write_json(root / "profile.json", {
        "model": "rg35xxh",
        "device": "rg35xxh-real",
        "rclone": str(rclone),
        "scopes": [{
            "id": "roms-gba",
            "local": str(lab / "local" / "roms" / "GBA"),
            "remote": "Gaming/roms/gba",
            "enabled": True,
            "label": "GBA ROM",
        }],
    })
    app = App(root, lab=lab, guard=lambda: None)
    cancel = ThreadEvent()
    events = []
    app.sync(events.append, cancel=cancel)
    assert events and not (root / "sync.lock").exists()
    assert (lab / "remote" / "Gaming" / "roms" / "gba" / "demo.gba").read_bytes() == b"demo-rom"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rclone", required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        base = Path(tmp)
        async_ui_test(base, args.rclone)
        subprocess_cancel_test(base)
        real_rclone_cancel_token_test(base, args.rclone)
    print("async sync ui test ok")


if __name__ == "__main__":
    main()
