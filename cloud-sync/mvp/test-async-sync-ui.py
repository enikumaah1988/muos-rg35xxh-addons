"""同期中のUI操作分離・完了前の終了抑止（Issue #21 / PR #25 R03）の検証。"""
import argparse
import inspect
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event as ThreadEvent
from unittest.mock import Mock, patch

from drive_gui import run as run_gui
from drive_sync import App


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def async_ui_test(base, rclone):
    lab = base / "lab-ui"
    root = base / "cfg-ui"
    root.mkdir(parents=True)
    (lab / "local" / "roms" / "GBA").mkdir(parents=True, exist_ok=True)
    (lab / "local" / "roms" / "GBA" / "keep.gba").write_bytes(b"gba-data")
    # Pickles 受信待ちデータを 1 件用意し、「セーブデータの反映」が同期中に拒否されることも同時検証する
    (lab / "local" / "roms" / "GBA").mkdir(parents=True, exist_ok=True)
    (lab / "local" / "pickles" / "sram" / "mgba").mkdir(parents=True, exist_ok=True)
    write_json(root / "profile.json", {
        "model": "rg35xxh",
        "device": "rg35xxh-test",
        "rclone": str(rclone),
        "scopes": [
            {
                "id": "roms-gba",
                "local": str(lab / "local" / "roms" / "GBA"),
                "remote": "Gaming/roms/gba",
                "enabled": True,
                "label": "GBA ROM",
            },
            {
                "id": "pickles-mgba-saves",
                "local": str(lab / "local" / "pickles" / "sram" / "mgba"),
                "remote": "Gaming/saves/mgba/pickles",
                "format": "pickles",
                "rom_scope": "roms-gba",
                "enabled": False,
                "label": "GBA セーブ",
            },
        ],
    })
    write_json(root / "rg35xxh-test" / "pickles-mgba-saves" / "pickles-received.json",
               {"drive": "local-lab", "sha256": "d" * 64})
    app = App(root, lab=lab, guard=lambda: None)

    # 0. R03: App.sync に強制中断用 cancel 引数を残していないこと
    assert "cancel" not in inspect.signature(app.sync).parameters

    # 1. 同期中の UI 操作分離（閲覧・移動は可能、競合操作および同期完了前の終了は禁止）
    started = ThreadEvent()
    release = ThreadEvent()
    finished = ThreadEvent()

    def fake_sync(progress=lambda text: None):
        progress("1/1 GBA ROM  ローカル準備中")
        started.set()
        release.wait(timeout=5)
        finished.set()

    app.sync = fake_sync
    script = iter([
        "accept", "accept",  # 同期確認 -> 今すぐ同期する (開始)
    ])

    phase2 = iter([
        "accept", "back",                  # 同期状況モニター (home.primary -> 同期状況閲覧可能)
        "down", "left", "accept",          # 同期対象 (home.history -> home.data -> scopes left)
        "right", "accept",                 # GBA ROM トグル試行 -> 同期中は変更不可
        "back",                            # scopes -> home へ戻る (home.data 保持)
        "right", "accept",                 # 同期履歴 (home.data -> home.history -> result 閲覧可能)
        "back",                            # home へ (home.history 保持)
        "up", "up", "accept",              # 反映待ちカード (home.history -> home.primary -> home.receipts) -> 同期中は拒否
        "down", "down", "right", "accept", # 管理・設定 (prefs, home.receipts -> primary -> history -> settings)
        "down", "down", "accept",          # Google Drive メニュー (prefs focus=2)
        "accept",                          # ファイルブラウザ (focus=0) -> 同期中は拒否
        "down", "accept",                  # アカウント設定 (focus=1) -> 同期中は拒否
        "down", "accept",                  # 接続診断 (focus=2) -> 同期中は拒否
        "back",                            # prefs (focus=2 に復元)
        "down", "accept",                  # ストレージ (prefs focus=3, 閲覧可能)
        "back",                            # prefs (focus=3 に復元)
        "back",                            # home へ
        "back",                            # 同期中に戻る -> 終了抑止メッセージ表示し、アプリ終了しない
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
        if stage["step"] == 2:
            stage["step"] = 3
            return None
        return "back"

    screen.api.SDL_PollEvent.side_effect = poll_event
    with patch("drive_gui.command", side_effect=next_cmd), patch("drive_gui.sleep"):
        run_gui(screen, app)

    assert finished.is_set()
    assert app.scopes[0]["enabled"] is True, "同期中に同期対象が変更されてはいけません"
    draw_calls = screen.draw.call_args_list
    titles = [c.args[0] for c in draw_calls]
    hints = [str(c.args[3]) for c in draw_calls]
    assert any("ローカル準備中" in h and "同期中" in h for h in hints)
    assert all(c.args[4] is False for c in draw_calls), "同期中は全面ロック状態にしないこと"
    assert "同期状況" in titles and "同期結果" in titles and "ストレージ容量" in titles
    assert "同期処理が実行中です" not in titles
    assert any("同期完了までアプリを終了できません" in h for h in hints)
    assert any("同期中は同期対象を変更できません" in h for h in hints)
    assert any("同期中は反映操作を実行できません" in h for h in hints)
    assert any("同期中はアカウント設定を変更・参照できません" in h for h in hints)
    assert any("同期中は接続診断を実行できません" in h for h in hints)
    assert any("同期中はドライブ参照・接続先変更を行えません" in h for h in hints)
    # R11: 模擬ワーカーが sync-status.json を書かない場合、終了イベントだけで完了通知を出さない
    assert any("同期結果を確認できません" in h for h in hints)


def quit_event_blocked_during_sync_test(base, rclone):
    lab = base / "lab-quit"
    root = base / "cfg-quit"
    root.mkdir(parents=True)
    (lab / "local" / "roms" / "GBA").mkdir(parents=True, exist_ok=True)
    write_json(root / "profile.json", {
        "model": "rg35xxh",
        "device": "rg35xxh-quit",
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
    started = ThreadEvent()
    release = ThreadEvent()
    finished = ThreadEvent()

    def slow_sync(progress=lambda text: None):
        progress("1/1 GBA ROM  実行中")
        started.set()
        release.wait(timeout=5)
        finished.set()

    app.sync = slow_sync
    screen = Mock()
    polls = {"count": 0}
    step = {"i": 0}

    def poll(ev):
        polls["count"] += 1
        if polls["count"] % 2 == 0:
            return False
        if step["i"] == 2:
            started.wait(timeout=2)
            ev._obj.kind = 0x100  # SDL_QUIT -> command() を呼ばず "back" 扱い
            step["i"] = 3
        else:
            ev._obj.kind = 0x300
        return True

    def next_cmd(_ev):
        idx = step["i"]
        step["i"] += 1
        if idx in (0, 1):
            return "accept"
        if idx == 3:
            release.set()
            assert finished.wait(timeout=2)
            return None
        return "back"

    screen.api.SDL_PollEvent.side_effect = poll
    with patch("drive_gui.command", side_effect=next_cmd), patch("drive_gui.sleep"):
        run_gui(screen, app)

    assert finished.is_set()
    hints = [str(c.args[3]) for c in screen.draw.call_args_list]
    assert any("同期完了までアプリを終了できません" in h for h in hints)


def real_rclone_async_gui_test(base, rclone):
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
    cmds = iter(["accept", "accept", "down", "accept", "back"])
    polls = {"n": 0}
    screen = Mock()

    def poll(_ev):
        polls["n"] += 1
        return polls["n"] % 2 == 1

    def next_cmd(_ev):
        cmd = next(cmds, None)
        if cmd is not None:
            return cmd
        titles = [str(c.args[0]) for c in screen.draw.call_args_list]
        hints = [str(c.args[3]) for c in screen.draw.call_args_list]
        if any("同期が完了しました" in h for h in hints) or (titles and titles[-1] == "同期結果"):
            return "back"
        return None

    screen.api.SDL_PollEvent.side_effect = poll
    with patch("drive_gui.command", side_effect=next_cmd), patch("drive_gui.sleep"):
        run_gui(screen, app)

    assert not (root / "sync.lock").exists()
    assert (lab / "remote" / "Gaming" / "roms" / "gba" / "demo.gba").read_bytes() == b"demo-rom"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rclone", required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        base = Path(tmp)
        async_ui_test(base, args.rclone)
        quit_event_blocked_during_sync_test(base, args.rclone)
        real_rclone_async_gui_test(base, args.rclone)
    print("PASS async sync ui test (no forced cancel)")


if __name__ == "__main__":
    main()
