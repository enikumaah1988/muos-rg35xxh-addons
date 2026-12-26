"""同期結果・進捗表示・異常終了後の誤表示防止・日時区別（Issue #6 / PR #26 R04・R05）の検証。"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from drive_gui import result_detail_rows, result_view, run as run_gui
from drive_sync import App, Stop, read, sync_lock_active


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

    # 1. 初回同期前: 実行履歴なし・確認済み成功記録なし、偽の % や残り時間が出ない
    initial_rows, _ = result_view(app.root, app.report_root)
    assert any("実行履歴なし" in line for line in initial_rows), initial_rows
    assert any("最終成功日時  確認済み成功記録なし" in line for line in initial_rows), initial_rows
    assert any("前回  なし" in line for line in initial_rows)
    assert all("%" not in line and "残り" not in line for line in initial_rows)

    # 2. 1回目同期: 実行中の同期ロック検出と、完了時の最終成功日時記録 ("2026-12-15 05:10")
    observed_mid_states = []

    def observe_progress(text):
        assert "%" not in text and "残り" not in text
        snap = read(app.report_root / "sync-status.json")
        assert sync_lock_active(app.root) is True
        observed_mid_states.append((snap["current"]["state"], [(s["id"], s["state"]) for s in snap["current"]["scopes"]]))

    with patch("drive_sync.timestamp_text", return_value="2026-12-15 05:10"):
        app.sync(observe_progress)
    assert any(st == "同期中" for st, _ in observed_mid_states)
    assert any(("roms-gba", "完了") in sc and ("roms-sfc", "同期中") in sc for _, sc in observed_mid_states)
    assert (app.report_root / "result.json").is_file()

    run1 = read(app.report_root / "sync-status.json")
    assert run1["current"]["state"] == "完了"
    assert run1["last_success_at"] == "2026-12-15 05:10"
    assert run1["previous"] is None
    assert [s["state"] for s in run1["current"]["scopes"]] == ["完了", "完了"]

    # 3. 2回目同期: 2範囲目で競合停止 ("2026-12-15 06:20") -> 最終実行日時と最終成功日時が区別される (R05)
    (lab / "local" / "roms" / "SFC" / "b.sfc").write_bytes(b"local-edit")
    (lab / "remote" / "Gaming" / "roms" / "sfc" / "b.sfc").write_bytes(b"remote-edit")
    with patch("drive_sync.timestamp_text", return_value="2026-12-15 06:20"):
        try:
            app.sync()
        except Stop as err:
            assert "競合" in str(err)
        else:
            raise AssertionError("競合時に停止しませんでした")

    run2 = read(app.report_root / "sync-status.json")
    assert run2["current"]["state"] == "停止"
    assert run2["current"]["finished_at"] == "2026-12-15 06:20"
    assert run2["last_success_at"] == "2026-12-15 05:10"
    assert run2["previous"]["state"] == "完了"
    rows_r2, actions_r2 = result_view(app.root, app.report_root)
    assert any("最終実行日時  2026-12-15 06:20" in line for line in rows_r2)
    assert any("最終成功日時  2026-12-15 05:10" in line for line in rows_r2)

    # 4. GUI で「同期結果」->「範囲別結果」->「SFC ROM」および「同期履歴」->「過去の結果」へ遷移できること
    cmds = [
        "down", "accept",                  # home -> 同期結果
        "down", "accept",                  # 範囲別結果 (初期フォーカスは stopped の roms-sfc)
        "accept",                          # SFC ROM (範囲詳細)
        "back", "back",                    # 同期結果へ (下段=範囲別結果に復帰)
        "right", "accept",                 # 同期履歴へ
        "accept",                          # 過去の結果へ
        "back", "back", "back", "back",
    ]
    views_r = []
    class _ResScr:
        def __init__(self):
            self.api = Mock()
        def draw_view(self, v):
            views_r.append(v)
    screen = _ResScr()
    screen.api.SDL_PollEvent.side_effect = [True, False] * (len(cmds) + 3)
    with patch("drive_gui.command", side_effect=cmds), patch("drive_gui.sleep"):
        run_gui(screen, app)
    titles = [v.get("title") for v in views_r]
    assert "同期結果" in titles and "項目別結果" in titles and "SFC ROM" in titles, titles
    assert any(v.get("layout") == "history-v2" for v in views_r)
    assert any(v.get("title") == "同期結果" and v.get("status_badge") == "過去の結果" for v in views_r)

    # 5. R04 / R05: 異常終了後の「同期中」残り・不明日時推測禁止・生きた別プロセスの誤認防止
    stale_payload = {
        "current": {
            "run_id": "crash1",
            "state": "同期中",
            "started_at": "2026-12-15 06:30",
            "finished_at": None,
            "summary": "2 件の対象を同期中",
            "scopes": [
                {"id": "roms-gba", "label": "GBA ROM", "state": "同期中", "stage": "双方向同期中",
                 "started_at": "2026-12-15 06:30", "finished_at": None, "detail": None, "error": None},
                {"id": "roms-sfc", "label": "SFC ROM", "state": "待機中", "stage": "",
                 "started_at": None, "finished_at": None, "detail": None, "error": None},
            ],
        },
        "previous": run2["current"],
        "last_success_at": "2026-12-15 05:10",
    }
    write_json(app.report_root / "sync-status.json", stale_payload)

    # 5a. ロック無し＝実処理なし -> 「停止」扱い、終了時刻は推測せず不明、最終成功日時は 05:10 を維持
    crashed_rows, crashed_actions = result_view(app.root, app.report_root)
    assert any("今回  停止" in line for line in crashed_rows)
    assert not any("今回  同期中" in line for line in crashed_rows)
    assert any("最終実行日時  2026-12-15 06:30 開始・終了時刻不明" in line for line in crashed_rows)
    assert any("最終成功日時  2026-12-15 05:10" in line for line in crashed_rows)
    assert any("異常終了・未完了" in line for line in crashed_rows)
    assert any("未実施で停止" in line for line in crashed_rows)
    crashed_detail = next(a[1] for a in crashed_actions if a and a[0] == "detail")
    assert any("終了  不明" in line for line in result_detail_rows(crashed_detail))

    # 5b. 死んだ PID の stale sync.lock + pending.json がある場合も復旧状態を変えず「停止」表示
    (root / "sync.lock").write_text("99999999\n", encoding="ascii")
    write_json(root / "pending.json", {"scope": "GBA ROM", "status": "停止", "conflicts": [],
                                       "local": "-", "remote": "-", "local_backup": "-", "drive_backup": "-"})
    try:
        stale_lock_rows, _ = result_view(app.root, app.report_root)
        assert any("確認が必要です" in line for line in stale_lock_rows)
        assert any("今回  停止" in line for line in stale_lock_rows)
        assert (root / "sync.lock").exists() and (root / "pending.json").exists()
    finally:
        (root / "sync.lock").unlink()
        (root / "pending.json").unlink()

    # 5c. 実際に別プロセスが sync.lock を保持している場合は「同期中」を維持（誤認しない）
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    try:
        (root / "sync.lock").write_text(f"{proc.pid}\n", encoding="ascii")
        live_rows, _ = result_view(app.root, app.report_root)
        assert any("今回  同期中" in line for line in live_rows)
    finally:
        proc.terminate()
        proc.wait(timeout=3)
        (root / "sync.lock").unlink()

    # 6. 異常終了直後の次実行: prior old_current.finished_at が None なら不明のまま推測埋めしない (R05)
    with patch.object(App, "drive_fingerprint", side_effect=Stop("rclone が停止しました（終了コード 1）")):
        with patch("drive_sync.timestamp_text", return_value="2026-12-15 06:45"):
            try:
                app.sync()
            except Stop:
                pass
    run3 = read(app.report_root / "sync-status.json")
    assert run3["current"]["state"] == "失敗"
    assert run3["previous"]["state"] == "停止"
    assert run3["previous"]["finished_at"] is None, "不明な前回の終了時刻を推測して埋めてはいけません"
    assert run3["last_success_at"] == "2026-12-15 05:10"

    # 7. R08 障害耐性: 破損 sync-status.json + pending.json / 型破損 / 同時読み書き / 書込失敗・リトライ上限
    # 7a. 破損 JSON + pending.json -> pending.json の要確認表示へ安全フォールバック
    (app.report_root / "sync-status.json").write_text("{corrupt-json", encoding="utf-8")
    write_json(root / "pending.json", {"scope": "GBA ROM", "status": "停止", "conflicts": [],
                                       "local": "-", "remote": "-", "local_backup": "-", "drive_backup": "-"})
    try:
        corrupt_pending_rows, _ = result_view(app.root, app.report_root)
        assert corrupt_pending_rows[0] == "確認が必要です"
    finally:
        (root / "pending.json").unlink()

    # 7b. 型破損 (scopes が文字列, finished_at が数値, last_success_at が配列) でもクラッシュせず未確認・不明として扱う
    write_json(app.report_root / "sync-status.json", {
        "current": {"state": "完了", "started_at": "2026-12-15 06:50", "finished_at": 12345, "scopes": "bad"},
        "last_success_at": [999],
    })
    bad_type_rows, _ = result_view(app.root, app.report_root)
    assert any("結果未確認" in line for line in bad_type_rows), bad_type_rows
    assert any("最終成功日時  不明" in line for line in bad_type_rows), bad_type_rows

    # 7c. 破損した sync-status.json がある状態でも、本体同期は停止せず安全に復旧記録できる
    (app.report_root / "sync-status.json").write_text("[1, 2, 3]", encoding="utf-8")
    (lab / "local" / "roms" / "SFC" / "b.sfc").unlink(missing_ok=True)
    for conflicted in (lab / "local" / "roms" / "SFC").glob("b.gds-conflict*"):
        conflicted.unlink()
    app.toggle(1)  # SFC 競合テスト済みを OFF にし、GBA のみ通常同期する
    from threading import Event as ThreadEvent, Thread
    stop_reader = ThreadEvent()
    reader_errors = []

    def concurrent_reader():
        while not stop_reader.is_set():
            try:
                rows, _ = result_view(app.root, app.report_root)
                assert rows
            except Exception as exc:
                reader_errors.append(exc)

    reader = Thread(target=concurrent_reader)
    reader.start()
    try:
        app.sync()
    finally:
        stop_reader.set()
        reader.join(timeout=3)
    assert not reader_errors, f"同時読取エラー: {reader_errors}"
    assert read(app.report_root / "sync-status.json")["current"]["state"] == "完了"

    # 7d. 表示用 write_sync_status がリトライ上限に達して OSError を出しても、実同期の成功やロック解放を妨げない
    prev_success_at = read(app.report_root / "sync-status.json")["last_success_at"]
    (lab / "local" / "roms" / "GBA" / "c.gba").write_bytes(b"real-sync")
    with patch("drive_sync.write_sync_status", side_effect=PermissionError("win-lock-limit")):
        app.sync()
    assert not (root / "sync.lock").exists()
    assert read(app.report_root / "result.json")["status"] == "成功"

    # 7e. R08 追補: 開始・終了双方の状態書込失敗時（およびアプリ再起動後）に古い「完了」を今回結果として誤表示しない
    assert (app.report_root / "sync-status-unconfirmed.json").is_file()
    # 新規 App インスタンス（アプリ再起動相当）でも「結果未確認」となり、最終成功日時と前回履歴を保全する
    restarted_app = App(root, lab=lab, guard=lambda: None)
    unconf_rows, unconf_actions = result_view(restarted_app.root, restarted_app.report_root)
    assert any("今回  結果未確認" in line for line in unconf_rows), unconf_rows
    assert not any("今回  完了" in line for line in unconf_rows), unconf_rows
    assert any(f"最終成功日時  {prev_success_at}" in line for line in unconf_rows), unconf_rows
    assert any("前回  完了" in line for line in unconf_rows), unconf_rows
    prev_only_rows, _ = result_view(restarted_app.root, restarted_app.report_root, previous_only=True)
    assert any("前回  完了" in line for line in prev_only_rows), prev_only_rows

    # 7f. 状態書込失敗後に競合停止しても古い「完了」は表示せず「結果未確認」とし、さらに次回の正常書込で解除される
    with patch("drive_sync.write_sync_status", side_effect=PermissionError("win-lock-limit")):
        with patch.object(App, "drive_fingerprint", side_effect=Stop("rclone が停止しました（終了コード 1）")):
            try:
                app.sync()
            except Stop:
                pass
    fail_unconf_rows, _ = result_view(app.root, app.report_root)
    assert any("今回  結果未確認" in line for line in fail_unconf_rows)
    assert any(f"最終成功日時  {prev_success_at}" in line for line in fail_unconf_rows)
    # 状態ファイルが書込可能に復帰した通常同期で unconfirmed は解消し、最終成功日時も更新される
    with patch("drive_sync.timestamp_text", return_value="2026-12-16 02:10"):
        app.sync()
    assert not (app.report_root / "sync-status-unconfirmed.json").exists()
    recovered_rows, _ = result_view(app.root, app.report_root)
    assert any("今回  完了" in line for line in recovered_rows)
    assert any("最終成功日時  2026-12-16 02:10" in line for line in recovered_rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rclone", required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        sync_results_test(Path(tmp), args.rclone)
    print("PASS 同期結果・異常終了後の誤表示防止・別プロセス判定・最終実行と最終成功の日時区別")


if __name__ == "__main__":
    main()
