"""同期結果・進捗表示・履歴対比（Issue #6）の検証。"""
import argparse
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event as ThreadEvent
from unittest.mock import Mock, patch

from drive_gui import result_detail_rows, result_view, run as run_gui
from drive_sync import App, Stop, read


TIMESTAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def sync_results_test(base, rclone):
    lab = base / "lab"
    root = base / "cfg"
    root.mkdir(parents=True)
    (root / "rclone.conf").touch()
    (lab / "local" / "roms" / "GBA").mkdir(parents=True, exist_ok=True)
    (lab / "local" / "roms" / "SFC").mkdir(parents=True, exist_ok=True)
    (lab / "remote" / "Gaming" / "roms" / "gba").mkdir(parents=True, exist_ok=True)
    (lab / "remote" / "Gaming" / "roms" / "sfc").mkdir(parents=True, exist_ok=True)
    (lab / "local" / "roms" / "GBA" / "a.gba").write_bytes(b"gba-a")
    (lab / "local" / "roms" / "SFC" / "b.sfc").write_bytes(b"sfc-b")

    scopes = [
        {"id": "roms-gba", "local": str(lab / "local" / "roms" / "GBA"),
         "remote": "Gaming/roms/gba", "enabled": True, "label": "GBA ROM"},
        {"id": "roms-sfc", "local": str(lab / "local" / "roms" / "SFC"),
         "remote": "Gaming/roms/sfc", "enabled": True, "label": "SFC ROM"},
    ]
    write_json(root / "profile.json", {"model": "rg35xxh", "device": "rg35xxh-test", "rclone": str(rclone), "scopes": scopes})
    app = App(root, lab=lab, guard=lambda: None)

    # 1. 初回同期前: 未実行 & 前回なし、偽の % や残り時間が出ない
    initial_rows, _ = result_view(app.root, app.report_root)
    assert any("未実行" in line for line in initial_rows)
    assert any("前回  なし" in line for line in initial_rows)
    assert all("%" not in line and "残り" not in line for line in initial_rows)

    # 2. 1回目同期: 同期中の逐次更新・完了状態・result.json 互換性を確認
    observed_mid_states = []

    def observe_progress(text):
        assert "%" not in text and "残り" not in text
        snap = read(app.report_root / "sync-status.json")
        observed_mid_states.append((snap["current"]["state"], [(s["id"], s["state"]) for s in snap["current"]["scopes"]]))

    app.sync(observe_progress, cancel=ThreadEvent())
    assert any(st == "同期中" for st, _ in observed_mid_states)
    assert any(("roms-gba", "完了") in sc and ("roms-sfc", "同期中") in sc for _, sc in observed_mid_states)
    assert (app.report_root / "result.json").is_file()

    run1 = read(app.report_root / "sync-status.json")
    assert run1["current"]["state"] == "完了"
    assert run1["previous"] is None
    assert TIMESTAMP_RE.fullmatch(run1["current"]["started_at"])
    assert TIMESTAMP_RE.fullmatch(run1["current"]["finished_at"])
    assert [s["state"] for s in run1["current"]["scopes"]] == ["完了", "完了"]

    # 3. 2回目同期: 2範囲目で競合停止 -> 今回=停止、前回=完了 に分離記録される
    (lab / "local" / "roms" / "SFC" / "b.sfc").write_bytes(b"local-edit")
    (lab / "remote" / "Gaming" / "roms" / "sfc" / "b.sfc").write_bytes(b"remote-edit")
    try:
        app.sync()
    except Stop as err:
        assert "競合" in str(err)
    else:
        raise AssertionError("競合時に停止しませんでした")

    run2 = read(app.report_root / "sync-status.json")
    assert run2["current"]["state"] == "停止"
    assert run2["previous"]["state"] == "完了"
    assert [s["state"] for s in run2["current"]["scopes"]] == ["完了", "停止"]
    sfc_entry = run2["current"]["scopes"][1]
    assert sfc_entry["error"] and isinstance(sfc_entry["detail"], dict)
    detail_lines = result_detail_rows(sfc_entry)
    assert any("競合" in line for line in detail_lines)
    assert any("conflict-archive" in line for line in detail_lines)

    # 4. GUI で「同期結果」->「範囲詳細」および「前回の範囲結果を見る」へ遷移できること
    rows, actions = result_view(app.root, app.report_root)
    assert any("今回  停止" in line for line in rows)
    assert any("前回  完了" in line for line in rows)
    assert any("最終同期日時" in line for line in rows)
    detail_idx = next(i for i, a in enumerate(actions) if a and a[0] == "detail" and a[1]["id"] == "roms-sfc")
    prev_idx = next(i for i, a in enumerate(actions) if a and a[0] == "previous")

    cmds = [
        "down", "down", "accept",          # 同期結果を開く
        *(["down"] * detail_idx), "accept",  # SFC ROM の詳細へ
        "back",
        *(["down"] * (prev_idx - detail_idx)), "accept",  # 前回の範囲結果一覧へ
        "back", "back", "back",
    ]
    screen = Mock()
    screen.api.SDL_PollEvent.side_effect = [True, False] * (len(cmds) + 3)
    with patch("drive_gui.command", side_effect=cmds), patch("drive_gui.sleep"):
        run_gui(screen, app)
    titles = [c.args[0] for c in screen.draw.call_args_list]
    assert "同期結果" in titles and "SFC ROM" in titles and "前回の同期結果" in titles

    # 5. 3回目: rclone 実行失敗を模擬 -> 今回=失敗、前回=停止
    bad_rc = base / ("missing-rc.exe" if __import__("os").name == "nt" else "missing-rc.sh")
    bad_rc.write_text("", encoding="utf-8")
    # app.call が rclone エラー（終了コード 1）で Stop("rclone が停止しました...") を投げる経路
    with patch.object(App, "drive_fingerprint", side_effect=Stop("rclone が停止しました（終了コード 1）")):
        try:
            app.sync()
        except Stop:
            pass
        else:
            raise AssertionError("エラー時に停止しませんでした")
    run3 = read(app.report_root / "sync-status.json")
    assert run3["current"]["state"] == "失敗"
    assert run3["previous"]["state"] == "停止"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rclone", required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        sync_results_test(Path(tmp), args.rclone)
    print("PASS 同期結果・進捗・今回と前回の対比・範囲詳細・失敗と停止の区別")


if __name__ == "__main__":
    main()
