"""Phase 2（Issue #42 / UX-07 / P2-M01〜03 / P2-m01〜04 / R01〜R14）総合受入試験。"""
import argparse
import ctypes as c
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import drive_gui
from drive_gui import (
    CONTROLLER_DOWN,
    CONTROLLER_UP,
    KEY_DOWN,
    KEY_UP,
    Event,
    build_apply_result_blocks,
    build_confirm_v2_view,
    build_history_v2_view,
    build_reason_detail_blocks,
    build_result_detail_blocks,
    build_result_scopes_view,
    build_result_v2_view,
    build_status_detail_blocks,
    build_tech_detail_blocks,
    home_v2_view,
    run as run_gui,
)
from drive_sync import App, Stop, SyncLifecycleTracker, durable, write_sync_status
import home_status
from home_status import (
    collect_home_snapshot,
    describe_run_record,
    observe_storage,
    resolve_execution_result,
    verify_owned_active_pending,
)
import ui_theme
from ui_theme import WARN, layout_scroll_lines


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def _ev(kind, code, repeat=0):
    ev = Event()
    ev.kind = kind
    if kind in (CONTROLLER_DOWN, CONTROLLER_UP):
        ev.controller.button = code
    elif kind in (KEY_DOWN, KEY_UP):
        ev.key.scancode = code
        ev.key.repeat = repeat
    return ev


def make_isolated_app(base: Path, rclone: Path, *, production=False, name="p2"):
    lab = base / f"lab-{name}"
    root = base / (f"google-drive-sync-production-{name}" if production else f"cfg-{name}")
    root.mkdir(parents=True, exist_ok=True)
    gba = lab / "local" / "roms" / "GBA"
    sfc = lab / "local" / "roms" / "SFC"
    sav = lab / "local" / "pickles" / "sram" / "mgba"
    for d in (gba, sfc, sav, lab / "remote" / "Gaming" / "roms" / "gba",
              lab / "remote" / "Gaming" / "roms" / "sfc", lab / "remote" / "Gaming" / "saves" / "mgba" / "pickles"):
        d.mkdir(parents=True, exist_ok=True)
    (root / "rclone.conf").touch()
    scopes = [
        {"id": "roms-gba", "local": str(gba), "remote": "Gaming/roms/gba", "enabled": True, "label": "GBA ROM"},
        {"id": "roms-sfc", "local": str(sfc), "remote": "Gaming/roms/sfc", "enabled": True, "label": "SFC ROM"},
        {"id": "pickles-mgba-saves", "local": str(sav), "remote": "Gaming/saves/mgba/pickles",
         "format": "pickles", "rom_scope": "roms-gba", "enabled": False, "label": "GBA セーブ"},
    ]
    write_json(root / "profile.json", {
        "model": "rg35xxh",
        "device": f"rg35xxh-{name}",
        "drive": f"dest-{name}",
        "production_root_id": f"dest-{name}",
        "rclone": str(rclone),
        "scopes": scopes,
    })
    return lab, root, App(root, lab=lab, guard=lambda: None)


class ViewRecorder:
    """wrap_text でレイアウト計測を共有しつつ draw_view を記録する。"""

    def __init__(self, events=()):
        self.views = []
        self.api = Mock()
        self._queue = list(events)
        self.api.SDL_PollEvent.side_effect = self._poll

    def _poll(self, ev_ptr):
        if self._queue:
            nxt = self._queue.pop(0)
            if nxt is None:
                return 0
            c.memmove(ev_ptr, c.byref(nxt), c.sizeof(Event))
            return 1
        return 0

    def draw_view(self, view):
        self.views.append(json.loads(json.dumps(view, default=str)))


def t01_t05_pending_lifecycle_ux07(base: Path, rclone: Path):
    _, root, app = make_isolated_app(base, rclone, name="ux07")
    pair = app.state_root / "pickles-mgba-saves"
    write_json(pair / "pickles-received.json", {"drive": "local-lab", "sha256": "a" * 64})
    tracker = SyncLifecycleTracker()
    pending_file = root / "pending.json"
    payload = {"scope": "roms-gba", "status": "同期中"}

    # T01: 正常同期中に自アプリが作成した pending.json -> P_PENDING_INCOMPLETE だけ抑制、apply_access は blocked 維持
    tracker.emit("run_started", run_id="run-01", destination_id="local-lab")
    tracker.emit("destination_confirmed", drive="local-lab")
    tracker.emit("scope_started", scope_id="roms-gba")
    durable(pending_file, payload)
    st = pending_file.lstat()
    tracker.emit("pending_created", scope_id="roms-gba", phase="bisync",
                 pending_payload=payload, pending_stat=(st.st_ino, st.st_size, st.st_mtime_ns, st.st_dev))
    snap1 = collect_home_snapshot(app, local_activity="sync", lifecycle=tracker, storage_cache=observe_storage(mounts=()))
    assert snap1["owned_active_pending"] is True
    assert snap1["pending"]["sync_pending"] == "present"
    assert snap1["apply_access"] in ("busy", "blocked")
    assert snap1["sync_access"] in ("busy", "blocked")
    assert "P_PENDING_INCOMPLETE" not in [n["id"] for n in snap1["notices"]]
    hv1 = home_v2_view(app, snap1)
    assert hv1["status_card"]["result_headline"] == "◎ 同期実行中"

    # T03a: 同期中に pending.json の中身/サイズが外部改変されたら即座に警告復帰
    durable(pending_file, {"scope": "roms-gba", "status": "tampered", "extra": 123})
    snap3a = collect_home_snapshot(app, local_activity="sync", lifecycle=tracker, storage_cache=observe_storage(mounts=()))
    assert snap3a["owned_active_pending"] is False
    assert "P_PENDING_INCOMPLETE" in [n["id"] for n in snap3a["notices"]]

    # T03b (POSIX): symlink 差し替え時は unavailable と確認不能文言
    if os.name == "posix":
        pending_file.unlink()
        pending_file.symlink_to(root / "nonexistent")
        snap3b = collect_home_snapshot(app, local_activity="sync", lifecycle=tracker, storage_cache=observe_storage(mounts=()))
        assert snap3b["owned_active_pending"] is False
        assert snap3b["pending"]["sync_pending"] == "unavailable"
        assert "P_PENDING_UNAVAILABLE" in [n["id"] for n in snap3b["notices"]]
        pending_file.unlink()

    # T05: 正常/異常終了 (run_finished) 後に pending.json が残存していれば即座に警告表示
    durable(pending_file, payload)
    tracker.emit("run_finished", final_state="停止", recording_failed=False)
    snap5 = collect_home_snapshot(app, local_activity=None, lifecycle=tracker, storage_cache=observe_storage(mounts=()))
    assert snap5["owned_active_pending"] is False
    assert any(n["id"] == "P_PENDING_INCOMPLETE" and n["short"] == "未完了の同期処理があります" for n in snap5["notices"])
    pending_file.unlink()

    # T02: 同期開始前（run_started のみ・pending_created 以前）に残存 pending.json -> 抑制せず停止
    durable(pending_file, {"scope": "roms-gba", "status": "停止"})
    tracker.reset()
    tracker.emit("run_started", run_id="run-02", destination_id="dest-ux07")
    snap2 = collect_home_snapshot(app, local_activity="sync", lifecycle=tracker, storage_cache=observe_storage(mounts=()))
    assert snap2["owned_active_pending"] is False
    assert "P_PENDING_INCOMPLETE" in [n["id"] for n in snap2["notices"]]
    try:
        app.sync(lifecycle=tracker)
    except Stop:
        pass
    else:
        raise AssertionError("残存 pending.json がある状態で同期が停止しませんでした")

    # T04: 外部プロセスが sync.lock + pending.json を保持時は常に警告・結果未定維持
    (root / "sync.lock").write_text("424242\n", encoding="ascii")
    with patch("home_status._pid_running", return_value=True):
        snap4 = collect_home_snapshot(app, local_activity=None, lifecycle=tracker, storage_cache=observe_storage(mounts=()))
        assert snap4["owned_active_pending"] is False
        assert snap4["activity"]["external_state"] == "active"
        assert "P_PENDING_INCOMPLETE" in [n["id"] for n in snap4["notices"]]
    (root / "sync.lock").unlink()
    pending_file.unlink()


def t06_t09_result_resolution_and_legacy(base: Path, rclone: Path):
    _, root, app = make_isolated_app(base, rclone, name="res")
    # 初回成功を記録
    app.sync()
    st_ok = json.loads((root / "sync-status.json").read_text(encoding="utf-8"))
    ok_at = st_ok["last_success_at"]

    # T06: 結果書込障害 (sync-status-unconfirmed + recording_failed) -> 結果確認中 -> 結果未確認、最終成功日時保全
    scr = ViewRecorder()
    from threading import Event as ThreadEvent
    import time as _tmod
    real_sleep = _tmod.sleep
    t06_step = {"started": False, "confirm_seen": False, "final_seen": False}
    def t06_poll(_ptr):
        t06_poll.calls += 1
        if t06_poll.calls >= 400:
            raise RuntimeError(f"t06 exceeded polls: {[(v.get('title'), v.get('hint')) for v in scr.views[-5:]]}")
        if t06_poll.calls % 2 == 1:
            if len(scr.views) >= 2 and not t06_step["final_seen"]:
                real_sleep(0.02)
            return True
        return False
    t06_poll.calls = 0
    scr.api.SDL_PollEvent.side_effect = t06_poll
    def t06_cmd(_ev):
        v = scr.views[-1] if scr.views else {}
        h = str(v.get("hint", ""))
        if not t06_step["started"]:
            if v.get("title") == "同期内容の確認":
                t06_step["started"] = True
            return "accept"
        if "結果確認中" in h:
            t06_step["confirm_seen"] = True
            return None
        if t06_step["confirm_seen"] or ("同期結果を確認できません" in h and v.get("badge") != "同期中"):
            t06_step["final_seen"] = True
            return "back"
        return None
    with patch("drive_sync.write_sync_status", side_effect=PermissionError("disk-locked")), \
         patch("drive_gui.command", side_effect=t06_cmd), \
         patch("drive_gui.sleep"):
        run_gui(scr, app)
    hints = [str(v.get("hint", "")) for v in scr.views]
    assert any("結果確認中" in h for h in hints), hints
    assert any("同期結果を確認できません" in h for h in hints), hints
    assert not any("同期が完了しました" in h for h in hints), hints
    snap_after = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_after["execution_result"]["key"] == "unconfirmed"
    assert snap_after["last_success"]["status"] == "confirmed" and snap_after["last_success"]["at"] == ok_at
    (root / "sync-status-unconfirmed.json").unlink(missing_ok=True)

    # T07: prior success 保持しつつ pre-run_id 停止時に旧完了を誤表示しない
    snap_ok = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    attempt_pre_stop = {
        "expects_lifecycle": True, "completed": True, "emitted_run_id": None,
        "expected_dest_id": "dest-res", "recording_failed": False, "error": "接続診断に失敗しました",
    }
    res_pre = resolve_execution_result(snap_ok, active_attempt=attempt_pre_stop, app=app)
    assert res_pre["key"] == "unconfirmed" and res_pre["short"] == "結果未確認"

    # stop_phase 識別 (before_start vs during_sync)
    before_run = {
        "run_id": "r-bef", "destination_id": "local-lab", "state": "停止", "stop_phase": "before_start",
        "started_at": "2026-12-17 02:00", "finished_at": "2026-12-17 02:00",
        "summary": "事前条件を確認できません", "scopes": [],
    }
    dur_run = {
        "run_id": "r-dur", "destination_id": "local-lab", "state": "停止", "stop_phase": "during_sync",
        "started_at": "2026-12-17 02:01", "finished_at": "2026-12-17 02:02",
        "summary": "共有コア競合により停止", "scopes": [{"id": "roms-gba", "state": "停止", "stage": "競合停止"}],
    }
    assert describe_run_record(before_run, expected_dest="local-lab")["short"] == "開始不可"
    assert describe_run_record(dur_run, expected_dest="local-lab")["short"] == "中断"

    # T08: run_id 不一致 & destination_id 不一致 -> 結果未確認
    attempt_mismatch = {
        "expects_lifecycle": True, "completed": True, "emitted_run_id": "other-run-id",
        "expected_dest_id": "local-lab", "recording_failed": False, "error": "",
    }
    assert resolve_execution_result(snap_ok, active_attempt=attempt_mismatch, app=app)["key"] == "unconfirmed"
    other_dest_run = {**st_ok["current"], "destination_id": "another-dest"}
    assert describe_run_record(other_dest_run, expected_dest="local-lab")["key"] == "unconfirmed"

    # T09: scopes 欠損の旧履歴 -> counts_known=False (集計を確認できません)、8分類維持
    legacy_no_scopes = {
        "current": {
            "run_id": "leg-1", "destination_id": "local-lab", "state": "完了",
            "started_at": "2026-12-17 03:00", "finished_at": "2026-12-17 03:01",
            "summary": "legacy",
        },
        "previous": None, "last_success_at": "2026-12-17 03:01",
    }
    write_json(root / "sync-status.json", legacy_no_scopes)
    snap_leg = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_leg["history"]["counts_known"] is False
    rv_leg = build_result_v2_view(snap_leg, app)
    assert rv_leg["counts_known"] is False
    assert rv_leg["count_chips"] == []


def t10_t16_ui_navigation_safety(base: Path, rclone: Path):
    _, root, app = make_isolated_app(base, rclone, name="ui")
    pair = app.state_root / "pickles-mgba-saves"
    write_json(pair / "pickles-received.json", {"drive": "local-lab", "sha256": "e" * 64})
    mixed_scopes = [
        {"id": "s1", "label": "GBA ROM", "outcome": "synced", "state": "完了"},
        {"id": "s2", "label": "SFC ROM", "outcome": "unchanged", "state": "変更なし", "skipped": True},
        {"id": "s3", "label": "GBA セーブ", "outcome": "pending_apply", "state": "反映待ち", "stage": "Pickles 受信版の反映待ち"},
        {"id": "s4", "label": "FC ROM", "outcome": "stopped", "state": "停止", "stage": "共有コア競合",
         "error": "共有コア・保存先を使用する別機種（PCECD）と競合するため同期を停止しました。" + ("詳細補足説明テキストを確認してください。" * 45)},
        {"id": "s5", "label": "PCE ROM", "outcome": "failed", "state": "失敗", "stage": "rcloneエラー"},
        {"id": "s6", "label": "PS ROM", "outcome": "not_run", "state": "未実施", "stage": "未実施で停止"},
    ]
    past_ok_run = {
        "run_id": "run-past-01", "destination_id": "local-lab", "state": "完了",
        "started_at": "2026-12-17 01:00", "finished_at": "2026-12-17 01:05",
        "summary": "全6範囲が正常に同期されました",
        "scopes": [{"id": "s1", "label": "GBA ROM", "outcome": "synced", "state": "完了"}],
    }
    cur_stop_run = {
        "run_id": "run-cur-02", "destination_id": "local-lab", "state": "停止", "stop_phase": "during_sync",
        "started_at": "2026-12-17 02:00", "finished_at": "2026-12-17 02:04",
        "summary": "共有コア・保存先を使用する別機種（PCECD）と競合するため同期を停止しました。" + (" 設定重複および退避先の詳細を確認してください。" * 15),
        "scopes": mixed_scopes,
    }
    write_json(root / "sync-status.json", {
        "current": cur_stop_run, "previous": past_ok_run, "last_success_at": "2026-12-17 01:05",
    })

    # T10: 異常停止 + pending_apply 共存時の原因詳細 -> 状態確認 -> receive (pending 有無で許可/拒否)
    snap_ok = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_ok["execution_result"]["counts"]["pending_apply"] == 1
    assert snap_ok["execution_result"]["level"] == "warn"
    _, btns_ok = build_reason_detail_blocks(cur_stop_run, snap_ok["execution_result"], app, snap_ok, allow_fn=lambda _op: "")
    assert btns_ok[0]["key"] == "status-detail"
    sd_blocks_ok, sd_btns_ok = build_status_detail_blocks(snap_ok, app=app)
    assert any(b["key"] == "receive" for b in sd_btns_ok)

    write_json(root / "pending.json", {"scope": "s4", "status": "停止"})
    snap_blk = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    sd_blocks_blk, sd_btns_blk = build_status_detail_blocks(snap_blk, app=app)
    assert not any(b["key"] == "receive" for b in sd_btns_blk)
    assert any("解消後に反映できます" in b[1] for b in sd_blocks_blk if b[0] == "text")
    (root / "pending.json").unlink()

    # T11 + T13 + T16: GUI 実イベントでの過去結果閲覧専用、安定 ID/スクロール保持、長押し/端クランプ
    ev_seq = [
        _ev(KEY_DOWN, 81), _ev(KEY_UP, 81),          # ↓ home.history
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0),  # A -> result (current)
        _ev(KEY_DOWN, 81), _ev(KEY_UP, 81),          # ↓ -> bottom_left (scopes)
        _ev(KEY_DOWN, 79), _ev(KEY_UP, 79),          # → -> bottom_right (history)
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0),  # A -> history
        _ev(KEY_DOWN, 81), _ev(KEY_UP, 81),          # ↓ -> run-past-01
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0),  # A -> result (past)
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1),  # B -> history (run-past-01 維持)
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1),  # B -> result (current, history 維持)
        _ev(KEY_DOWN, 80), _ev(KEY_UP, 80),          # ← -> scopes
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0),  # A -> result-scopes (初期: s4 stopped)
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0),  # A -> result-detail (s4 長文)
        _ev(KEY_DOWN, 81), _ev(KEY_DOWN, 81), _ev(KEY_UP, 81),  # ↓ 連続スクロール許可
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1),  # B -> result-scopes (s4 保持)
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1),  # B -> result (current)
        _ev(KEY_DOWN, 82), _ev(KEY_UP, 82),          # ↑ -> primary (原因を確認)
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0),  # A -> reason-detail (ボタンあり)
        _ev(KEY_DOWN, 79), _ev(KEY_UP, 79),          # → 本文右スクロール
        _ev(KEY_DOWN, 81), _ev(KEY_UP, 81),          # ↓ ボタン 1 (技術詳細を見る)
        _ev(CONTROLLER_DOWN, 0),                     # A 押下したまま遷移 (押下持越し禁止)
        _ev(CONTROLLER_DOWN, 0),                     # 解放前の連打も抑止
        _ev(CONTROLLER_UP, 0),
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1),  # B -> reason-detail (scroll=1 & btn=1 保持)
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1),
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1),
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1),
        _ev(CONTROLLER_DOWN, 1),                     # B -> exit
    ]
    rec = ViewRecorder(ev_seq)
    with patch("drive_gui.sleep"):
        run_gui(rec, app)

    past_res = next(v for v in rec.views if v.get("layout") == "result-v2" and v.get("status_badge") == "過去の結果")
    assert all(b["key"] != "history" for b in past_res["bottom_btns"])
    assert past_res["primary_btn"]["key"] == "reason"
    hist_views = [v for v in rec.views if v.get("layout") == "history-v2"]
    assert hist_views[-1]["focus"] == 1  # run-past-01 に復帰
    rscopes = [v for v in rec.views if v.get("title") == "項目別結果"]
    assert rscopes[0]["_scope_ids"][rscopes[0]["focus"]] == "s4"
    assert rscopes[-1]["_scope_ids"][rscopes[-1]["focus"]] == "s4"
    rd_views = [v for v in rec.views if v.get("title") == "原因詳細"]
    assert rd_views[-1]["scroll"] >= 1 and rd_views[-1]["focus"] == 1

    # T12: confirm R12 再照合 — 対象設定または同期先が変化したら同期開始を禁止して戻るへ
    cf_events = [
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0),  # home -> confirm (初期 focus=1 同期開始)
        _ev(KEY_DOWN, 82), _ev(KEY_UP, 82),              # ↑ -> targets
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0),  # A -> confirm-targets
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1),  # B -> confirm
        _ev(KEY_DOWN, 81), _ev(KEY_UP, 81),              # ↓ -> start (focus=1)
        # ここで設定変化を起こしてから A を押下する（イベント処理前コールバックで確認）
    ]
    cf_scr = ViewRecorder(cf_events)
    mutated = {"done": False}
    orig_poll = cf_scr._poll
    def cf_poll(ptr):
        if len(cf_scr._queue) == 0 and not mutated["done"]:
            mutated["done"] = True
            app.toggle(1)
            cf_scr._queue.extend([
                _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0),
                _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1),
                _ev(CONTROLLER_DOWN, 1),
            ])
        return orig_poll(ptr)
    cf_scr.api.SDL_PollEvent.side_effect = cf_poll
    _orig_sync = app.sync
    app.sync = Mock(side_effect=AssertionError("R12: 設定変化後に sync が開始されてはいけません"))
    try:
        with patch("drive_gui.sleep"):
            run_gui(cf_scr, app)
    finally:
        app.sync = _orig_sync
        if not app.scopes[1]["enabled"]:
            app.toggle(1)
    cf_after = [v for v in cf_scr.views if v.get("title") == "同期内容の確認"]
    assert cf_after[-1]["focus"] == 2  # 戻るへ自動移動
    assert "変化" in cf_after[-1]["hint"]

    # T14: Pickles apply 成功・照合済のみ「反映済」、失敗/未照合では出さない (run_gui 経路も検証)
    ok_blk = build_apply_result_blocks({"verified": True, "scope_label": "GBA セーブ", "games": ("GBA/a.srm",), "backup": "/tmp/bk"})
    bad_blk = build_apply_result_blocks({"verified": False, "error": "照合未完了"})
    assert ok_blk[0][1] == "反映済" and bad_blk[0][1] != "反映済"

    from threading import Event as ThreadEvent
    import time as _tmod2
    _real_sleep2 = _tmod2.sleep
    ap_done = ThreadEvent()
    ap_bk_dir = base / "bk-ok-dir"
    ap_bk_dir.mkdir(parents=True, exist_ok=True)
    def _fake_apply_ok(_app, _sc, _rc):
        try:
            (pair / "pickles-received.json").unlink(missing_ok=True)
            write_json(app.report_root / "pickles-last-apply.json", {
                "scope": "GBA セーブ", "backup": str(ap_bk_dir), "games": ["GBA/a.srm"],
            })
        finally:
            ap_done.set()

    ap_scr = ViewRecorder()
    ap_step = {"submitted": False, "result_seen": False, "polls": 0}
    def ap_poll(_ptr):
        ap_step["polls"] += 1
        if ap_step["polls"] >= 200:
            raise RuntimeError(f"ap exceeded polls: {[(v.get('title'), v.get('focus'), v.get('hint')) for v in ap_scr.views[-6:]]}")
        if ap_step["polls"] % 2 == 1:
            if ap_step["submitted"] and not ap_step["result_seen"]:
                _real_sleep2(0.01)
            return True
        return False
    ap_scr.api.SDL_PollEvent.side_effect = ap_poll
    def ap_cmd(_e):
        v = ap_scr.views[-1] if ap_scr.views else {}
        if v.get("busy"):
            return None
        if v.get("title") == "反映結果":
            ap_step["result_seen"] = True
            return "back"
        if ap_step["result_seen"] and v.get("layout") == "home-v2":
            return "back"
        if not ap_step["submitted"]:
            if v.get("layout") == "home-v2":
                return "up" if v.get("_focus_id") != "home.receipts" else "accept"
            if "反映待ち" in v.get("title", ""):
                return "accept"
            if "の反映確認" in v.get("title", ""):
                if v.get("focus", 0) != 1:
                    return "down"
                ap_step["submitted"] = True
                return "accept"
        if ap_step["submitted"]:
            ap_done.wait(timeout=3)
            return None
        return "back"
    with patch("pickles_apply.preview", return_value=["GBA/a.srm"]), \
         patch("pickles_apply.apply", side_effect=_fake_apply_ok), \
         patch("drive_gui.command", side_effect=ap_cmd), \
         patch("drive_gui.sleep"):
        run_gui(ap_scr, app)
    assert any(v.get("title") == "反映結果" and any(b[1] == "反映済" for b in v.get("body_blocks", ())) for v in ap_scr.views), [v.get("title") for v in ap_scr.views]

    # 失敗時 (OSError/Stop) は「反映済」を出さない
    write_json(pair / "pickles-received.json", {"drive": "local-lab", "sha256": "e" * 64})
    ap_err_done = ThreadEvent()
    def _fake_apply_err(_app, _sc, _rc):
        ap_err_done.set()
        raise Stop("ロールバック復元済み")
    ap_err_scr = ViewRecorder()
    ap_err_step = {"submitted": False, "waited": False, "polls": 0}
    def ap_err_poll(_ptr):
        ap_err_step["polls"] += 1
        if ap_err_step["polls"] >= 200:
            raise RuntimeError(f"ap_err exceeded polls: {[(v.get('title'), v.get('focus'), v.get('hint')) for v in ap_err_scr.views[-6:]]}")
        if ap_err_step["polls"] % 2 == 1:
            if ap_err_step["submitted"] and not ap_err_step["waited"]:
                _real_sleep2(0.01)
            return True
        return False
    ap_err_scr.api.SDL_PollEvent.side_effect = ap_err_poll
    def ap_err_cmd(_e):
        v = ap_err_scr.views[-1] if ap_err_scr.views else {}
        if v.get("busy"):
            return None
        if not ap_err_step["submitted"]:
            if v.get("layout") == "home-v2":
                return "up" if v.get("_focus_id") != "home.receipts" else "accept"
            if "反映待ち" in v.get("title", ""):
                return "accept"
            if "の反映確認" in v.get("title", ""):
                if v.get("focus", 0) != 1:
                    return "down"
                ap_err_step["submitted"] = True
                return "accept"
        if ap_err_step["submitted"] and not ap_err_step["waited"]:
            ap_err_done.wait(timeout=3)
            if v.get("layout") == "home-v2" and v.get("hint"):
                ap_err_step["waited"] = True
                return "back"
            return None
        return "back"
    with patch("pickles_apply.preview", return_value=["GBA/a.srm"]), \
         patch("pickles_apply.apply", side_effect=_fake_apply_err), \
         patch("drive_gui.command", side_effect=ap_err_cmd), \
         patch("drive_gui.sleep"):
        run_gui(ap_err_scr, app)
    assert not any(v.get("title") == "反映結果" and any(b[1] == "反映済" for b in v.get("body_blocks", ())) for v in ap_err_scr.views)
    (app.report_root / "pickles-last-apply.json").unlink(missing_ok=True)
    (pair / "pickles-received.json").unlink(missing_ok=True)

    # T13 追加: 端で移動不能方向をガイドから省き、repeat=1 の方向キーのみ許可・A/B 連打抑止
    ctrl_seqs = [v.get("controls") for v in rd_views]
    assert any(isinstance(c, (tuple, list)) and "→ 本文" in c[0] and "←" not in c[0] for c in ctrl_seqs), ctrl_seqs
    rep_scr = ViewRecorder([
        _ev(KEY_DOWN, 81), _ev(KEY_UP, 81), None,      # ↓ home.history
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0), None,  # result
        _ev(KEY_DOWN, 81), _ev(KEY_UP, 81), None,      # ↓ scopes
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0), None,  # result-scopes
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0), None,  # result-detail (長文・ボタンなし)
        _ev(KEY_DOWN, 81, repeat=1), None,             # 下方向長押し (repeat=1 許可)
        _ev(KEY_DOWN, 81, repeat=1), None,
        _ev(KEY_UP, 81), None,
        _ev(KEY_DOWN, 40, repeat=1), None,             # Return(A) repeat=1 は無視
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1), None,
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1), None,
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1), None,
        _ev(CONTROLLER_DOWN, 1),
    ])
    with patch("drive_gui.sleep"):
        run_gui(rep_scr, app)
    rdet_views = [v for v in rep_scr.views if v.get("title") == "FC ROM"]
    assert len(rdet_views) >= 2 and rdet_views[-1]["scroll"] >= 1
    assert isinstance(rdet_views[0]["controls"], (tuple, list)) and "↓ スクロール" in rdet_views[0]["controls"][0]
    assert "↑" not in rdet_views[0]["controls"][0]

    # T15: SDL2_ttf (or layout_scroll_lines) 折返し・5分類超・大数値(999)・反映待ち色統一(WARN)
    wide_res = {
        "counts_known": True,
        "counts": {"total": 999, "synced": 400, "unchanged": 300, "pending_apply": 100, "stopped": 100, "failed": 99},
        "execution_result": snap_ok["execution_result"],
    }
    big_run = {
        "run_id": "big-1", "destination_id": "local-lab", "state": "停止", "stop_phase": "during_sync",
        "started_at": "2026-12-17 04:00", "finished_at": "2026-12-17 04:10", "summary": "複合停止",
        "scopes": [
            {"id": "a", "outcome": "synced", "state": "完了"} for _ in range(10)
        ] + [
            {"id": "b", "outcome": "unchanged", "state": "変更なし", "skipped": True},
            {"id": "c", "outcome": "pending_apply", "state": "反映待ち"},
            {"id": "d", "outcome": "stopped", "state": "停止"},
            {"id": "e", "outcome": "failed", "state": "失敗"},
            {"id": "f", "outcome": "not_run", "state": "未実施"},
        ],
    }
    big_snap = {**snap_ok, "execution_result": describe_run_record(big_run, expected_dest="local-lab")}
    big_rv = build_result_v2_view(big_snap, app)
    assert len(big_rv["count_chips"]) >= 5  # 2段チップ切替対象
    assert big_rv["reason_level"] == "warn"
    hv_warn = home_v2_view(app, {**snap_ok, "execution_result": describe_run_record(
        {**past_ok_run, "scopes": [{"id": "c", "outcome": "pending_apply", "state": "反映待ち"}]}, expected_dest="local-lab",
    )})
    assert hv_warn["receipt_card"]["title_color"] == WARN
    assert hv_warn["status_card"]["result_color"] == WARN
    long_vis = layout_scroll_lines(
        lambda t, w, s=16, m=False: drive_gui.wrap_text(t, max(12, w // max(8, s // 2))),
        [("text", "あ" * 180, "text")], 568,
    )
    assert len(long_vis) >= 3


def at01_ux07_strict_real_sync(base: Path, rclone: Path):
    """AT-01 (M01): 実 App.sync 経路上での UX-07 7条件・置換・symlink・欠損時の警告維持/復帰を検証。"""
    _, root, app = make_isolated_app(base, rclone, name="at01")
    pair = app.state_root / "pickles-mgba-saves"
    write_json(pair / "pickles-received.json", {"drive": "local-lab", "sha256": "a" * 64})
    tracker = SyncLifecycleTracker()
    observed = {}
    orig_emit = tracker.emit

    def capture_emit(kind, **fields):
        res = orig_emit(kind, **fields)
        if kind == "pending_created":
            snap_mid = collect_home_snapshot(
                app, local_activity="sync", lifecycle=tracker, storage_cache=observe_storage(mounts=()),
            )
            observed["mid_snap"] = snap_mid
            observed["lc"] = tracker.snapshot()
            # 1) pending_stat 欠損時は抑制しない
            lc_no_stat = {**observed["lc"], "pending_stat": None}
            observed["no_stat_ok"] = verify_owned_active_pending(
                app, root, snap_mid["profile_consistency"], snap_mid["activity"], snap_mid["pending"], lc_no_stat,
            )
            # 2) destination_id 空時は抑制しない
            lc_empty_dest = {**observed["lc"], "destination_id": ""}
            observed["empty_dest_ok"] = verify_owned_active_pending(
                app, root, snap_mid["profile_consistency"], snap_mid["activity"], snap_mid["pending"], lc_empty_dest,
            )
            # 3) 内容同一のまま別 inode へ置換 -> pending_stat (st_ino) 不一致で警告復帰
            p_file = root / "pending.json"
            payload_copy = json.loads(p_file.read_text(encoding="utf-8"))
            orig_bytes = p_file.read_bytes()
            tmp_swap = root / "pending.swap.tmp"
            tmp_swap.write_bytes(orig_bytes)
            tmp_swap.replace(p_file)
            snap_swap = collect_home_snapshot(
                app, local_activity="sync", lifecycle=tracker, storage_cache=observe_storage(mounts=()),
            )
            observed["swap_owned"] = snap_swap["owned_active_pending"]
            observed["swap_notices"] = [n["id"] for n in snap_swap["notices"]]
            observed["swap_apply"] = snap_swap["apply_access"]
            # 実同期の本来の pending_created 継続前に元の payload を書き直して後続削除が通るようにする
            durable(p_file, payload_copy)
        return res

    tracker.emit = capture_emit
    app.sync(lifecycle=tracker)
    assert not (root / "pending.json").exists()
    assert observed["mid_snap"]["owned_active_pending"] is True
    assert "P_PENDING_INCOMPLETE" not in [n["id"] for n in observed["mid_snap"]["notices"]]
    assert observed["mid_snap"]["apply_access"] in ("busy", "blocked")
    assert isinstance(observed["lc"].get("pending_stat"), tuple)
    assert observed["lc"].get("destination_id") == "local-lab"
    assert observed["no_stat_ok"] is False
    assert observed["empty_dest_ok"] is False
    if os.name == "posix":
        assert observed["swap_owned"] is False
        assert "P_PENDING_INCOMPLETE" in observed["swap_notices"]
    # 4) observe_json_and_stat 単体で symlink 置換・不備検出と本体同期非停止
    p_file = root / "pending.json"
    if os.name == "posix":
        p_file.symlink_to(root / "nonexistent-target")
        st_sym, _, _, err_sym = home_status.observe_json_and_stat(p_file, plain_root=root)
        assert st_sym == "unavailable" and err_sym
        p_file.unlink()
    orig_ap = home_status.assert_plain
    def fail_pending_stat(p, *args, **kwargs):
        if Path(p).name == "pending.json":
            raise OSError("stat-fail")
        return orig_ap(p, *args, **kwargs)
    with patch("drive_sync.assert_plain", side_effect=fail_pending_stat):
        app.sync(lifecycle=tracker)
    payload_m01 = observed["lc"]["pending_payload"]
    # 5) M01-R1 & M01-R2: JSON 読取中の置換（別inode / 同一inode同一サイズ） -> 読取後再照合で unavailable 検知
    if os.name == "posix":
        durable(p_file, payload_m01)
        real_loads = home_status.json.loads
        swapped_mid = {"done": False}
        def swap_during_loads(txt):
            if not swapped_mid["done"]:
                swapped_mid["done"] = True
                tmp_s = root / "pending.mid.tmp"
                tmp_s.write_text(txt, encoding="utf-8")
                tmp_s.replace(p_file)
            return real_loads(txt)
        with patch("home_status.json.loads", side_effect=swap_during_loads):
            st_mid, _, _, err_mid = home_status.observe_json_and_stat(p_file, plain_root=root)
        assert st_mid == "unavailable" and "置き換" in str(err_mid), (st_mid, err_mid)

        # M01-R2a: 同一 inode・同一サイズ・mtime_ns 変更の読取中上書き改変を検知
        durable(p_file, payload_m01)
        st_orig = p_file.lstat()
        orig_raw = p_file.read_bytes()
        in_place_done = {"done": False}
        def tamper_in_place_during_loads(txt):
            if not in_place_done["done"]:
                in_place_done["done"] = True
                with p_file.open("r+b") as wf:
                    wf.write(orig_raw)
                    wf.flush()
                os.utime(p_file, ns=(st_orig.st_atime_ns, st_orig.st_mtime_ns + 1_000_000_000))
            return real_loads(txt)
        with patch("home_status.json.loads", side_effect=tamper_in_place_during_loads):
            st_same, _, _, err_same = home_status.observe_json_and_stat(p_file, plain_root=root)
        st_after = p_file.lstat()
        assert (st_after.st_ino, st_after.st_size) == (st_orig.st_ino, st_orig.st_size)
        assert st_same == "unavailable" and "更新" in str(err_same), (st_same, err_same)

        # M01-R2b: 内容が同長・同一inodeで書き換わった場合は collect_home_snapshot 確定前・単体で抑制しない
        tr_r2 = SyncLifecycleTracker()
        tr_r2.emit("run_started", run_id="run-m01-r2", destination_id="local-lab")
        tr_r2.emit("destination_confirmed", drive="local-lab")
        tr_r2.emit("scope_started", scope_id="roms-gba")
        alt_payload = {**payload_m01}
        raw_orig_bytes = json.dumps(payload_m01, ensure_ascii=False, indent=2).encode("utf-8")
        mutated_key = next(
            k for k, v in payload_m01.items()
            if isinstance(v, str) and len(v) >= 1 and v[0].isascii()
        )
        alt_payload[mutated_key] = ("Z" if payload_m01[mutated_key][0] != "Z" else "X") + payload_m01[mutated_key][1:]
        raw_alt_bytes = json.dumps(alt_payload, ensure_ascii=False, indent=2).encode("utf-8")
        assert len(raw_alt_bytes) == len(raw_orig_bytes)
        p_file.write_bytes(raw_orig_bytes)
        st_pre_t = p_file.lstat()
        tr_r2.emit("pending_created", scope_id="roms-gba", phase="bisync",
                   pending_payload=payload_m01,
                   pending_stat=(st_pre_t.st_ino, st_pre_t.st_size, st_pre_t.st_mtime_ns, st_pre_t.st_dev))
        snap_ok_r2 = collect_home_snapshot(app, local_activity="sync", lifecycle=tr_r2, storage_cache=observe_storage(mounts=()))
        assert snap_ok_r2["owned_active_pending"] is True
        with p_file.open("r+b") as wf:
            wf.write(raw_alt_bytes)
            wf.flush()
        os.utime(p_file, ns=(st_pre_t.st_atime_ns, st_pre_t.st_mtime_ns + 2_000_000_000))
        st_post_t = p_file.lstat()
        assert (st_post_t.st_ino, st_post_t.st_size) == (st_pre_t.st_ino, st_pre_t.st_size)
        snap_tamp_r2 = collect_home_snapshot(app, local_activity="sync", lifecycle=tr_r2, storage_cache=observe_storage(mounts=()))
        assert snap_tamp_r2["owned_active_pending"] is False
        assert "P_PENDING_INCOMPLETE" in [n["id"] for n in snap_tamp_r2["notices"]]
        # スナップショット確定直前（verify_owned_active_pending直前）に同一inode・同一サイズでmtime変化しても抑制しない
        p_file.write_bytes(raw_orig_bytes)
        st_pre_fin = p_file.lstat()
        tr_r2.emit("pending_created", scope_id="roms-gba", phase="bisync",
                   pending_payload=payload_m01,
                   pending_stat=(st_pre_fin.st_ino, st_pre_fin.st_size, st_pre_fin.st_mtime_ns, st_pre_fin.st_dev))
        tamp_before_final = {"done": False}
        orig_pls = home_status._path_lstat_sig
        calls_pls = {"n": 0}
        def tamper_just_before_final(path_arg):
            calls_pls["n"] += 1
            if Path(path_arg).name == "pending.json" and calls_pls["n"] == 2 and not tamp_before_final["done"]:
                tamp_before_final["done"] = True
                os.utime(p_file, ns=(st_pre_fin.st_atime_ns, st_pre_fin.st_mtime_ns + 3_000_000_000))
            return orig_pls(path_arg)
        with patch("home_status._path_lstat_sig", side_effect=tamper_just_before_final):
            snap_fin_tamp = collect_home_snapshot(app, local_activity="sync", lifecycle=tr_r2, storage_cache=observe_storage(mounts=()))
        assert tamp_before_final["done"] is True
        assert snap_fin_tamp["owned_active_pending"] is False
        assert "P_PENDING_INCOMPLETE" in [n["id"] for n in snap_fin_tamp["notices"]]
        p_file.unlink(missing_ok=True)
    # 6) M01-R1 / M01-R2: run_gui 内の refresh_snapshot 再照合で同一inode・同一サイズ・mtime_ns 不一致時も古い抑制をキャッシュしない
    from threading import Event as _M01Ev
    real_lp = drive_gui.lightweight_probe
    p_file.unlink(missing_ok=True)
    m01_entered, m01_release = _M01Ev(), _M01Ev()
    def _hold_sync(progress=lambda _t: None, lifecycle=None):
        lifecycle.emit("run_started", run_id="run-m01-ui", destination_id="local-lab")
        lifecycle.emit("destination_confirmed", drive="local-lab")
        lifecycle.emit("scope_started", scope_id="roms-gba")
        durable(p_file, payload_m01)
        pst_now = p_file.lstat()
        lifecycle.emit("pending_created", scope_id="roms-gba", phase="bisync",
                       pending_payload=payload_m01,
                       pending_stat=(pst_now.st_ino, pst_now.st_size, pst_now.st_mtime_ns, pst_now.st_dev))
        m01_entered.set()
        assert m01_release.wait(timeout=5)
        p_file.unlink(missing_ok=True)
        lifecycle.emit("run_finished", final_state="完了", recording_failed=False)
    def swapped_probe(*a, **kw):
        res_lp = real_lp(*a, **kw)
        if m01_entered.is_set() and not m01_release.is_set() and isinstance(res_lp.get("pending_sig"), tuple) and res_lp["pending_sig"][0] == "present":
            cur_ps = res_lp["pending_sig"]
            # M01-R2: 同一 st_ino・同一 st_size・同一 st_dev で st_mtime_ns のみ変化
            return {**res_lp, "pending_sig": ("present", cur_ps[1], cur_ps[2], int(cur_ps[3]) + 5_000_000_000, cur_ps[4]),
                    "signature": (*res_lp["signature"], "mtime-bumped")}
        return res_lp
    m01_ui_step = {"started": False, "saw_degraded_warn": False, "polls": 0}
    import time as _m01_t
    _m01_sleep = _m01_t.sleep
    scr_m01 = ViewRecorder()
    def m01_poll(_p):
        m01_ui_step["polls"] += 1
        if m01_ui_step["polls"] >= 300:
            raise RuntimeError(f"at01 m01 ui polls exceeded: {[(v.get('title'), v.get('hint')) for v in scr_m01.views[-4:]]}")
        if m01_ui_step["polls"] % 2 == 1 and m01_ui_step["started"] and not m01_release.is_set():
            _m01_sleep(0.01)
        return m01_ui_step["polls"] % 2 == 1
    scr_m01.api.SDL_PollEvent.side_effect = m01_poll
    def m01_cmd(_e):
        v = scr_m01.views[-1] if scr_m01.views else {}
        if v.get("busy"):
            return None
        if not m01_ui_step["started"]:
            if v.get("title") == "同期内容の確認":
                m01_ui_step["started"] = True
            return "accept"
        if m01_entered.is_set() and not m01_release.is_set():
            if v.get("title") == "同期状況":
                return "back"
            if (
                v.get("layout") == "home-v2"
                and v["status_card"]["result_headline"] == "◎ 同期実行中"
                and isinstance(v.get("notice"), dict)
                and "! 状態詳細" in str(v["notice"].get("text", ""))
                and v["status_card"].get("border_level") == "warn"
            ):
                m01_ui_step["saw_degraded_warn"] = True
                m01_release.set()
                return None
            return None
        if m01_release.is_set() and v.get("layout") == "result-v2":
            return "back"
        if m01_release.is_set() and v.get("layout") == "home-v2" and v["status_card"]["result_headline"] != "◎ 同期実行中" and "確認中" not in str(v["status_card"]["result_headline"]):
            return "back"
        return None
    orig_app_sync = app.sync
    try:
        app.sync = _hold_sync
        with patch("drive_gui.lightweight_probe", side_effect=swapped_probe), \
             patch("drive_gui.command", side_effect=m01_cmd), \
             patch("drive_gui.sleep"):
            run_gui(scr_m01, app)
    finally:
        app.sync = orig_app_sync
        p_file.unlink(missing_ok=True)
    assert m01_ui_step["saw_degraded_warn"] is True, scr_m01.views[-5:]


def at02_sync_progress_and_home_isolation(base: Path, rclone: Path):
    """AT-02 (M02): 同期開始前・run_id 不一致時の過去結果流用防止、接続先切替時の attempted リセットを検証。"""
    from threading import Event as ThreadEvent
    _, root, app = make_isolated_app(base, rclone, name="at02")
    app.sync()
    prior_st = json.loads((root / "sync-status.json").read_text(encoding="utf-8"))
    prior_ok_at = prior_st["last_success_at"]

    # sync_started だが run_started / sync-status.json 更新前に home -> confirm -> start -> home -> sync-progress を表示
    entered_sync = ThreadEvent()
    proceed_lc = ThreadEvent()
    proceed_done = ThreadEvent()

    def staged_sync(progress=lambda text: None, lifecycle=None):
        progress("接続先を準備中…")
        entered_sync.set()
        assert proceed_lc.wait(timeout=5)
        lifecycle.emit("run_started", run_id="run-new-02", destination_id="local-lab")
        write_sync_status(app.report_root / "sync-status.json", {
            "current": {
                "run_id": "run-new-02", "destination_id": "local-lab", "state": "同期中",
                "started_at": "2026-12-17 05:00", "finished_at": None, "summary": "新規実行を同期中",
                "scopes": [{"id": "roms-gba", "label": "GBA ROM", "outcome": "running", "state": "同期中"}],
            },
            "previous": prior_st["current"], "last_success_at": prior_ok_at,
        })
        assert proceed_done.wait(timeout=5)
        write_sync_status(app.report_root / "sync-status.json", {
            "current": {
                "run_id": "run-new-02", "destination_id": "local-lab", "state": "完了",
                "started_at": "2026-12-17 05:00", "finished_at": "2026-12-17 05:01", "summary": "新規完了",
                "scopes": [{"id": "roms-gba", "label": "GBA ROM", "outcome": "synced", "state": "完了"}],
            },
            "previous": prior_st["current"], "last_success_at": "2026-12-17 05:01",
        })
        lifecycle.emit("run_finished", final_state="完了", recording_failed=False)

    import time as _at02_t
    _at02_sleep = _at02_t.sleep
    scr = ViewRecorder()
    state = {"phase": 0, "polls": 0}
    def poll(_p):
        state["polls"] += 1
        if state["polls"] >= 400:
            raise RuntimeError(f"at02 polls exceeded: {[(v.get('title'), v.get('layout'), v.get('progress_head')) for v in scr.views[-6:]]}")
        if state["polls"] % 2 == 1 and state["phase"] >= 2:
            _at02_sleep(0.01)
        return state["polls"] % 2 == 1
    scr.api.SDL_PollEvent.side_effect = poll

    def cmd(_e):
        v = scr.views[-1] if scr.views else {}
        if v.get("busy"):
            return None
        if state["phase"] == 0:
            if v.get("title") == "同期内容の確認":
                state["phase"] = 1
            return "accept"
        if state["phase"] == 1:
            assert entered_sync.wait(timeout=5)
            # v3 では開始直後に同期状況へ自動遷移する -> 一旦ホームへ戻り home_pre_views も検証
            if v.get("title") == "同期状況":
                state["pre_view"] = v
                state["phase"] = 2
                return "back"
            return None
        if state["phase"] == 2:
            if v.get("layout") == "home-v2":
                proceed_lc.set()
                state["phase"] = 3
                return "accept"
            return None
        if state["phase"] == 3:
            if v.get("title") == "同期状況" and "0/1" in str(v.get("progress_head", "")):
                state["live_view"] = v
                proceed_done.set()
                state["phase"] = 4
                return None
            return None
        if state["phase"] == 4:
            if v.get("layout") == "result-v2":
                return "back"
            if v.get("layout") == "home-v2" and "同期が完了しました" in str(v.get("hint", "")):
                return "back"
            return None
        return "back"

    app.sync = staged_sync
    with patch("drive_gui.command", side_effect=cmd), patch("drive_gui.sleep"):
        run_gui(scr, app)

    pre_v = state["pre_view"]
    live_v = state["live_view"]
    # 準備段階では前歴の集計や完了要約を流用しない
    assert pre_v["progress_bar"] == 0.0
    assert pre_v["progress_chips"] == []
    assert "準備" in str(pre_v["rows"])
    assert "準備" in str(pre_v.get("progress_detail", "")) or "準備" in str(pre_v.get("progress_head", ""))
    # run_started + sync-status 更新後は新規実行の進捗へ切替
    assert "GBA ROM" in str(live_v.get("rows", ""))
    assert len(live_v["progress_chips"]) >= 1
    # home-v2 同期中も前回完了要約を出さない
    home_pre_views = [v for v in scr.views if v.get("layout") == "home-v2" and v["status_card"]["result_headline"] == "◎ 同期実行中"]
    assert home_pre_views
    assert all("全範囲" not in v["status_card"]["result_sub1"] for v in home_pre_views)

    # 2b) invalidate_conn=True 経路（設定変更/認証解除完了）で active_attempt がリセットされ次回照合を誤判定しないこと
    import destination_settings
    scr_dest = ViewRecorder()
    d_state = {"phase": 0, "polls": 0}
    def d_poll(_p):
        d_state["polls"] += 1
        if d_state["polls"] >= 250:
            raise RuntimeError("at02 dest polls exceeded")
        return d_state["polls"] % 2 == 1
    scr_dest.api.SDL_PollEvent.side_effect = d_poll
    from threading import Event as ThreadEvent
    disc_done = ThreadEvent()
    def fake_disc(_app):
        disc_done.set()
    def d_cmd(_e):
        v = scr_dest.views[-1] if scr_dest.views else {}
        if v.get("busy"):
            return None
        if d_state["phase"] == 0:
            if v.get("title") == "同期内容の確認":
                d_state["phase"] = 1
            return "accept"
        if d_state["phase"] == 1:
            if v.get("layout") == "result-v2" and "同期結果を確認できません" in str(v.get("hint", "")):
                d_state["phase"] = 2
                return "back"
            if v.get("layout") == "home-v2" and "同期結果を確認できません" in str(v.get("hint", "")):
                d_state["phase"] = 2
                return "down"
            return None
        if d_state["phase"] == 2:
            if v.get("layout") == "home-v2":
                if v.get("_focus_id") == "home.primary":
                    return "down"
                return "right" if v.get("_focus_id") != "home.settings" else "accept"
            if v.get("title") in ("設定", "管理・設定"):
                if v.get("layout") == "v3-menu":
                    if v.get("focus", 0) != 2:
                        return "down"
                    return "accept"
                return "accept"
            if v.get("title") == "Google Drive":
                if v.get("focus", 0) != 1:
                    return "down"
                return "accept"
            if v.get("title") == "アカウント設定":
                if v.get("focus", 0) != 2:
                    return "down"
                return "accept"
            if v.get("title") == "端末内の認証情報を解除しますか？":
                if v.get("focus", 0) != 1:
                    return "down"
                d_state["phase"] = 3
                return "accept"
        if d_state["phase"] == 3:
            disc_done.wait(timeout=3)
            if v.get("layout") == "home-v2":
                d_state["phase"] = 4
                return "back"
            if not v.get("busy"):
                return "back"
            return None
        return "back"
    app.sync = lambda progress=(lambda _t: None), lifecycle=None: (
        lifecycle.emit("run_started", run_id="r-inv-01", destination_id=home_status.expected_destination_id(app)),
        lifecycle.emit("run_finished", final_state="失敗", recording_failed=True),  # recording_failed=True で本来 unconfirmed
    )
    with patch("account_settings.disconnect", side_effect=fake_disc), \
         patch("drive_gui.command", side_effect=d_cmd), \
         patch("drive_gui.sleep"):
        run_gui(scr_dest, app)
    after_disc_homes = [v for v in scr_dest.views if v.get("layout") == "home-v2" and "認証を解除" in str(v.get("hint", ""))]
    assert after_disc_homes or d_state["phase"] == 4
    # M02-R1 (AT-02 L814-816 修正): 同一同期先での認証解除では今回結果未確認が消えず、旧成功「✓ 同期完了」を復活させない
    last_homes = [v for v in scr_dest.views if v.get("layout") == "home-v2"]
    assert last_homes and last_homes[-1]["status_card"]["result_headline"] == "? 結果未確認"

    # 2c) M02-R1: 同一同期先での反映操作でも結果未確認維持 & 後続の正当な新規同期記録への更新を妨げないこと
    from threading import Event as _M02Ev
    pair_m02 = app.state_root / "pickles-mgba-saves"
    bk_m02 = base / "bk-m02-apply"
    bk_m02.mkdir(parents=True, exist_ok=True)
    write_json(pair_m02 / "pickles-received.json", {"drive": "local-lab", "sha256": "b" * 64})
    m02_ap_done = _M02Ev()
    def _m02_apply(_a, _s, _r):
        try:
            (pair_m02 / "pickles-received.json").unlink(missing_ok=True)
            write_json(app.report_root / "pickles-last-apply.json", {
                "scope": "GBA セーブ", "backup": str(bk_m02), "games": ["GBA/a.srm"],
            })
        finally:
            m02_ap_done.set()
    sync_mode = {"ok": False}
    def _m02_sync(progress=lambda _t: None, lifecycle=None):
        if not sync_mode["ok"]:
            lifecycle.emit("run_started", run_id="r-m02-fail", destination_id=home_status.expected_destination_id(app))
            lifecycle.emit("run_finished", final_state="失敗", recording_failed=True)
            return
        lifecycle.emit("run_started", run_id="r-m02-ok", destination_id=home_status.expected_destination_id(app))
        write_sync_status(app.report_root / "sync-status.json", {
            "current": {
                "run_id": "r-m02-ok", "destination_id": "local-lab", "state": "完了",
                "started_at": "2026-12-17 06:00", "finished_at": "2026-12-17 06:02", "summary": "新規成功",
                "scopes": [{"id": "roms-gba", "label": "GBA ROM", "outcome": "synced", "state": "完了"}],
            },
            "previous": prior_st["current"], "last_success_at": "2026-12-17 06:02",
        })
        lifecycle.emit("run_finished", final_state="完了", recording_failed=False)
    app.sync = _m02_sync
    scr_m02 = ViewRecorder()
    m02_step = {"phase": 0, "polls": 0, "saw_unconf_after_apply": False, "saw_synced_after_new": False}
    import time as _m02_t
    _m02_sleep = _m02_t.sleep
    def _m02_poll(_p):
        m02_step["polls"] += 1
        if m02_step["polls"] >= 350:
            raise RuntimeError(f"at02 2c polls exceeded: {[(v.get('title'), v.get('hint'), m02_step['phase']) for v in scr_m02.views[-5:]]}")
        if m02_step["polls"] % 2 == 1 and m02_step["phase"] in (1, 2, 4, 5):
            _m02_sleep(0.005)
        return m02_step["polls"] % 2 == 1
    scr_m02.api.SDL_PollEvent.side_effect = _m02_poll
    def _m02_cmd(_e):
        v = scr_m02.views[-1] if scr_m02.views else {}
        if v.get("busy"):
            return None
        ph = m02_step["phase"]
        if ph == 0:
            if v.get("title") == "同期内容の確認":
                m02_step["phase"] = 1
            return "accept"
        if ph == 1:
            if v.get("layout") == "result-v2" and "同期結果を確認できません" in str(v.get("hint", "")):
                m02_step["phase"] = 2
                return "back"
            if v.get("layout") == "home-v2" and "同期結果を確認できません" in str(v.get("hint", "")):
                m02_step["phase"] = 2
                return "up" if v.get("_focus_id") != "home.receipts" else "accept"
            return None
        if ph == 2:
            if v.get("layout") == "home-v2":
                return "up" if v.get("_focus_id") != "home.receipts" else "accept"
            if "反映待ち" in v.get("title", ""):
                return "accept"
            if "の反映確認" in v.get("title", ""):
                if v.get("focus", 0) != 1:
                    return "down"
                return "accept"
            if v.get("title") == "反映結果":
                m02_ap_done.wait(timeout=3)
                m02_step["phase"] = 3
                return "back"
            return None
        if ph == 3:
            if v.get("layout") == "home-v2":
                if v["status_card"]["result_headline"] == "? 結果未確認":
                    m02_step["saw_unconf_after_apply"] = True
                # 同一 run_gui セッション内のまま、後続の新しい正当な同期を実行して正常更新できることを確認
                sync_mode["ok"] = True
                m02_step["phase"] = 4
                return "accept"  # -> confirm
            return "back"
        if ph == 4:
            if v.get("title") == "同期内容の確認":
                m02_step["phase"] = 5
                return "accept"
            return None
        if ph == 5:
            if v.get("layout") == "result-v2" and v.get("primary_btn", {}).get("key") == "exit":
                return "back"
            if v.get("layout") == "home-v2" and "同期が完了しました" in str(v.get("hint", "")):
                m02_step["saw_synced_after_new"] = True
                return "back"
            return None
        return "back"
    with patch("pickles_apply.preview", return_value=["GBA/a.srm"]), \
         patch("pickles_apply.apply", side_effect=_m02_apply), \
         patch("drive_gui.command", side_effect=_m02_cmd), \
         patch("drive_gui.sleep"):
        run_gui(scr_m02, app)
    assert m02_step["saw_unconf_after_apply"] is True
    assert m02_step["saw_synced_after_new"] is True
    ok_homes = [v for v in scr_m02.views if v.get("layout") == "home-v2"]
    assert ok_homes and ok_homes[-1]["status_card"]["result_headline"] == "✓ 同期完了"
    ok_res_views = [v for v in scr_m02.views if v.get("layout") == "result-v2" and v.get("primary_btn", {}).get("key") == "exit"]
    assert ok_res_views and not ok_res_views[-1].get("hint")

    # #44: result-v2 でヒントあり時でも下部ボタンとヒント枠が重ならないこと
    btn_boxes_with_hint = []
    fake_scr = Mock()
    fake_scr.measure.return_value = (40, 20)
    fake_scr.draw_chrome.return_value = None
    fake_scr.draw_v3_header.return_value = None
    fake_scr.draw_v3_card.return_value = None
    fake_scr.draw_v3_badge.return_value = None
    fake_scr.draw_v3_button.side_effect = lambda x, y, w, h, *a, **kw: btn_boxes_with_hint.append((y, y + h))
    fake_scr.wrap.side_effect = lambda text, *_a, **_kw: [text]
    fake_scr.wrap_text.side_effect = lambda text, *_a, **_kw: [text]
    fake_scr.text.return_value = None
    fake_scr.rect.return_value = None
    fake_scr.box.return_value = None
    fake_scr.present.return_value = None
    fake_scr.api.SDL_UpdateWindowSurface.return_value = 0
    import ui_theme as _ut
    _ut.Screen.draw_view(fake_scr, {
        "layout": "result-v2", "title": "同期結果", "hint": "記録状態を確認してください", "hint_level": "warn",
        "result_summary": {"level": "warn", "headline": "? 結果未確認", "subline": "", "duration_text": "—"},
        "counts_known": False,
        "reason_lines": ["状態確認"],
        "primary_btn": {"label": "記録状態を確認", "focused": True, "enabled": True},
        "bottom_btns": [{"label": "項目別結果未確認"}, {"label": "同期履歴"}],
    })
    assert len(btn_boxes_with_hint) == 3
    assert all(bottom <= _ut.HINT_TOP - 6 for _top, bottom in btn_boxes_with_hint), btn_boxes_with_hint

    # I44-RV-M01: タブあり・集計チップ2段・ヒントあり時に原因説明欄が主ボタンと重ならない（>=4px 余白）こと
    panel_boxes_2row = []
    btn_boxes_2row = []
    fake_scr2 = Mock()
    fake_scr2.measure.return_value = (40, 20)
    fake_scr2.draw_chrome.return_value = None
    fake_scr2.draw_v3_tabs.return_value = None
    fake_scr2.draw_v3_button.side_effect = lambda x, y, w, h, *a, **kw: btn_boxes_2row.append((y, y + h))
    fake_scr2.wrap.side_effect = lambda text, *_a, **_kw: [text]
    fake_scr2.text.return_value = None
    fake_scr2.present.return_value = None
    fake_scr2.api.SDL_UpdateWindowSurface.return_value = 0

    def rec_panel(_scr, x, y, w, h, *a, **kw):
        panel_boxes_2row.append((x, y, w, h))

    with patch.object(_ut, "draw_panel", side_effect=rec_panel):
        _ut.Screen.draw_view(fake_scr2, {
            "layout": "result-v2", "title": "同期結果", "hint": "一部停止・反映待ちがあります", "hint_level": "warn",
            "tabs": [("最新の結果", True), ("同期履歴", False)],
            "result_summary": {"level": "warn", "headline": "! 一部停止・未反映", "subline": "", "duration_text": "01:42"},
            "count_chips": [("同期完了", 5, "ok"), ("変更なし", 20, "ok"), ("反映待ち", 1, "warn"), ("停止", 1, "warn"), ("失敗", 1, "err")],
            "counts_known": True,
            "reason_title": "中断・停止理由",
            "reason_text": "原因詳細から状態確認へ進めます。",
            "primary_btn": {"label": "原因を確認", "focused": True, "enabled": True},
            "bottom_btns": [{"label": "項目別結果"}, {"label": "同期履歴"}],
        })
    reason_panel = panel_boxes_2row[-1]
    reason_bottom = reason_panel[1] + reason_panel[3]
    pbtn_top = min(top for top, _bot in btn_boxes_2row)
    assert pbtn_top - reason_bottom >= 4, (reason_panel, btn_boxes_2row)
    assert all(bot <= _ut.HINT_TOP - 6 for _top, bot in btn_boxes_2row), btn_boxes_2row


def at03_corrupt_record_detection(base: Path, rclone: Path):
    """AT-03 (M03): 矛盾 counts・不正 outcome・不整合 state・現行記録 destination_id 欠損時は結果未確認、有効旧形式は維持。"""
    _, root, app = make_isolated_app(base, rclone, name="at03")
    prev_ok = {
        "run_id": "prev-ok", "destination_id": "local-lab", "state": "完了",
        "started_at": "2026-12-17 01:00", "finished_at": "2026-12-17 01:05", "summary": "ok",
        "scopes": [{"id": "roms-gba", "outcome": "synced", "state": "完了"}],
        "counts": {"total": 1, "synced": 1, "unchanged": 0, "pending_apply": 0, "stopped": 0, "failed": 0, "not_run": 0, "running": 0, "queued": 0},
    }
    # 1) counts が synced=1 だが実 scopes が stopped -> 結果未確認（偽成功にしない）& valid previous 保護
    corrupt_counts_run = {
        "run_id": "cur-bad-1", "destination_id": "local-lab", "state": "完了",
        "started_at": "2026-12-17 02:00", "finished_at": "2026-12-17 02:05", "summary": "偽完了",
        "scopes": [{"id": "roms-gba", "outcome": "stopped", "state": "停止"}],
        "counts": {"total": 1, "synced": 1, "unchanged": 0, "pending_apply": 0, "stopped": 0, "failed": 0, "not_run": 0, "running": 0, "queued": 0},
    }
    write_json(root / "sync-status.json", {
        "current": corrupt_counts_run, "previous": prev_ok, "last_success_at": "2026-12-17 02:05",
    })
    snap1 = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap1["execution_result"]["key"] == "unconfirmed"
    assert snap1["last_success"]["at"] != "2026-12-17 02:05"

    # 2) 不正 outcome 値 -> unconfirmed
    bad_outcome = {**prev_ok, "run_id": "bad-out", "scopes": [{"id": "roms-gba", "outcome": "invalid_xyz", "state": "完了"}], "counts": None}
    assert describe_run_record(bad_outcome, expected_dest="local-lab")["key"] == "unconfirmed"

    # 3) state=="完了" に not_run 混在 -> unconfirmed
    bad_state_mix = {**prev_ok, "run_id": "bad-mix", "scopes": [{"id": "roms-gba", "outcome": "not_run", "state": "未実施"}], "counts": None}
    assert describe_run_record(bad_state_mix, expected_dest="local-lab")["key"] == "unconfirmed"

    # 4) 現行記録（stop_phase あり または destination_id="" または require_dest=True）で destination_id 欠損/空 -> unconfirmed
    assert describe_run_record({"run_id": "x", "state": "停止", "stop_phase": "before_start", "scopes": []}, expected_dest="local-lab")["key"] == "unconfirmed"
    assert describe_run_record({"run_id": "x", "destination_id": "", "state": "完了", "scopes": []}, expected_dest="local-lab")["key"] == "unconfirmed"
    assert describe_run_record({"run_id": "x", "state": "完了", "scopes": []}, expected_dest="local-lab", require_dest=True)["key"] == "unconfirmed"

    # 5) 有効な旧形式（scopes なし・stop_phase なし）は引き続き同期完了 (counts_known=False)
    leg = {"run_id": "leg-old", "state": "完了", "finished_at": "2026-12-17 01:05"}
    assert describe_run_record(leg, expected_dest="local-lab")["key"] == "synced"
    assert describe_run_record(leg, expected_dest="local-lab")["counts_known"] is False

    # 6) M03-R1: 最新正常・過去破損（矛盾 counts または 不正 outcome）の組合せ -> 正規化後も過去履歴を正常完了と誤判定しない
    cur_ok = {
        "run_id": "cur-ok-6", "destination_id": "local-lab", "state": "完了",
        "started_at": "2026-12-17 03:00", "finished_at": "2026-12-17 03:05", "summary": "正常完了",
        "scopes": [{"id": "roms-gba", "outcome": "synced", "state": "完了"}],
        "counts": {"total": 1, "synced": 1, "unchanged": 0, "pending_apply": 0, "stopped": 0, "failed": 0, "not_run": 0, "running": 0, "queued": 0},
    }
    for bad_prev in (
        corrupt_counts_run,
        {**prev_ok, "run_id": "prev-bad-out", "scopes": [{"id": "roms-gba", "outcome": "invalid_xyz", "state": "完了"}], "counts": None},
    ):
        write_json(root / "sync-status.json", {
            "current": cur_ok, "previous": bad_prev, "last_success_at": "2026-12-17 03:05",
        })
        snap_mixed = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
        assert snap_mixed["history"]["status"] == "available"
        assert snap_mixed["execution_result"]["key"] == "synced"
        assert snap_mixed["history"]["prev_corrupt"] is True
        hv_mixed = build_history_v2_view(snap_mixed, app)
        assert len(hv_mixed["history_rows"]) == 2
        assert hv_mixed["history_rows"][0]["result_text"] == "同期完了"
        assert hv_mixed["history_rows"][1]["result_text"] == "結果未確認"
        assert hv_mixed["history_rows"][1]["actionable"] is False


def at04_degraded_recheck_safety(base: Path, rclone: Path):
    """AT-04 (M04): 同期完了直後の再照合失敗で _safe_degraded_snapshot が KeyError なく結果未確認へ縮退する。"""
    _, root, app = make_isolated_app(base, rclone, name="at04")
    app.sync()
    import time as _at04_t
    _at04_sleep = _at04_t.sleep
    scr = ViewRecorder()
    state = {"started": False, "degrade": False, "polls": 0}
    orig_probe = drive_gui.lightweight_probe

    def probe_toggle(*args, **kwargs):
        res = orig_probe(*args, **kwargs)
        if state["degrade"]:
            return {
                **res,
                "consistency": {"status": "unavailable", "sticky": True, "reason": "再照合中に設定が変化しました"},
                "signature": ("degraded",),
            }
        return res

    def poll(_p):
        state["polls"] += 1
        if state["polls"] >= 400:
            raise RuntimeError(f"at04 polls exceeded: {[(v.get('title'), v.get('hint')) for v in scr.views[-4:]]}")
        if state["polls"] % 2 == 1 and state["started"] and not state["degrade"]:
            _at04_sleep(0.05)
        return state["polls"] % 2 == 1
    scr.api.SDL_PollEvent.side_effect = poll

    def cmd(_e):
        v = scr.views[-1] if scr.views else {}
        if v.get("busy"):
            return None
        h = str(v.get("hint", ""))
        if not state["started"]:
            if v.get("title") == "同期内容の確認":
                state["started"] = True
            return "accept"
        if "結果確認中" in h:
            state["degrade"] = True
            return None
        if state["degrade"] and v.get("title") == "状態確認":
            return "back"
        if state["degrade"] and v.get("layout") == "home-v2":
            return "back"
        return None

    with patch("drive_gui.lightweight_probe", side_effect=probe_toggle), \
         patch("drive_gui.command", side_effect=cmd), \
         patch("drive_gui.sleep"):
        run_gui(scr, app)

    degraded_homes = [v for v in scr.views if v.get("layout") == "home-v2" and v["primary_btn"]["target"] == "status-detail"]
    assert degraded_homes, scr.views[-3:]
    assert degraded_homes[-1]["status_card"]["result_headline"] == "? 結果未確認"


def at05_scroll_button_stable_id_and_readonly_scroll(base: Path, rclone: Path):
    """AT-05 (M05 / m02): 動的ボタン再編・消失時の安定 ID 追従、確定直前再照合、有効ボタンなし時の読専スクロール。"""
    _, root, app_dyn = make_isolated_app(base, rclone, name="at05")
    # P_PENDING_INCOMPLETE + S_NO_TARGETS -> status-detail に [confirm, scopes] の2ボタンを作る
    write_json(root / "pending.json", {"scope": "roms-gba", "status": "停止"})
    app_dyn.toggle(0)
    app_dyn.toggle(1)

    phase = {"step": 0, "polls": 0}
    scr = ViewRecorder()
    def poll(_p):
        phase["polls"] += 1
        if phase["polls"] >= 250:
            raise RuntimeError(f"at05 polls exceeded: {[(v.get('title'), v.get('focus'), v.get('hint')) for v in scr.views[-5:]]}")
        return phase["polls"] % 2 == 1
    scr.api.SDL_PollEvent.side_effect = poll

    def cmd(_e):
        v = scr.views[-1] if scr.views else {}
        if phase["step"] == 0:
            if v.get("layout") == "home-v2":
                return "up" if v.get("_focus_id") != "home.notice" else "accept"
            if v.get("title") == "状態確認":
                phase["step"] = 1
                return "down"  # -> focus=1 (scopes)
        if phase["step"] == 1:
            assert v.get("buttons") and v["buttons"][1]["key"] == "scopes" and v["buttons"][1]["focused"]
            # 先頭 confirm ボタン (pending.json) を消して scopes を位置 0 へ繰り上げても focus キー維持
            (root / "pending.json").unlink()
            phase["step"] = 2
            return "right"  # had_input=True で即座にプローブ再取得＆再描画させる
        if phase["step"] == 2:
            btns = v.get("buttons") or []
            if len(btns) == 1 and btns[0]["key"] == "scopes":
                assert btns[0]["focused"] is True
                phase["shifted_ok"] = True
                # 決定押下直前に残る scopes ボタンも消滅させる（対象1件有効化で S_NO_TARGETS 解消）
                app_dyn.toggle(0)
                phase["step"] = 3
                return "accept"
            return None
        if phase["step"] == 3:
            if "変化" in str(v.get("hint", "")):
                phase["vanish_blocked"] = True
                phase["step"] = 4
                return "back"
            return None
        return "back"

    with patch("drive_gui.command", side_effect=cmd), patch("drive_gui.sleep"):
        run_gui(scr, app_dyn)
    assert phase.get("shifted_ok") is True
    assert phase.get("vanish_blocked") is True

    # m02: ボタンなし（および全ボタン無効）の scroll-text で「↑↓ スクロール」ガイド＆本文スクロール動作
    _, ro_root, app_ro = make_isolated_app(base, rclone, name="at05ro")
    long_run = {
        "run_id": "ro-1", "destination_id": "local-lab", "state": "完了",
        "started_at": "2026-12-17 01:00", "finished_at": "2026-12-17 01:05", "summary": "ok",
        "scopes": [{"id": "s1", "label": "GBA ROM", "outcome": "synced", "state": "完了",
                    "detail": {"local": "/a/" + ("x" * 200), "remote": "Gaming/" + ("y" * 200),
                               "conflicts": [f"file_{i}.sav" for i in range(18)]}}],
    }
    write_json(ro_root / "sync-status.json", {"current": long_run, "previous": None, "last_success_at": "2026-12-17 01:05"})
    # disabled ボタンのみを status-detail で直接検証
    (ro_root / "pending.json").write_text('{"status":"停止"}', encoding="utf-8")
    dis_scr2 = ViewRecorder([
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0), None,  # home.primary -> status-detail (draw scroll=0)
        _ev(KEY_DOWN, 81), _ev(KEY_UP, 81), None,              # ↓ -> 本文スクロール (draw scroll=1)
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1), None,  # B -> home
        _ev(CONTROLLER_DOWN, 1),                               # B -> exit
    ])
    with patch("drive_gui.build_status_detail_blocks", return_value=(
        [("heading", "通知", "warn"), *[("text", f"長文説明行 {i} " + ("x" * 20), "text") for i in range(16)]],
        [{"key": "disabled-only", "label": "操作不可", "enabled": False}],
    )), patch("drive_gui.sleep"):
        run_gui(dis_scr2, app_ro)
    (ro_root / "pending.json").unlink()
    dis_views = [v for v in dis_scr2.views if v.get("layout") == "scroll-text"]
    assert len(dis_views) >= 2 and dis_views[-1]["scroll"] >= 1
    assert "スクロール" in dis_views[0]["controls"][0] and "決定" not in dis_views[0]["controls"][1]
    scr_ro = ViewRecorder([
        _ev(KEY_DOWN, 81), _ev(KEY_UP, 81), None,  # home.history
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0), None,  # result
        _ev(KEY_DOWN, 81), _ev(KEY_UP, 81), None,  # scopes
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0), None,  # result-scopes
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0), None,  # result-detail (scroll-text, buttons=[])
        _ev(KEY_DOWN, 81), _ev(KEY_UP, 81), None,              # ↓ 本文スクロール
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1), None,
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1), None,
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1), None,
        _ev(CONTROLLER_DOWN, 1),
    ])
    with patch("drive_gui.sleep"):
        run_gui(scr_ro, app_ro)
    ro_dets = [v for v in scr_ro.views if v.get("layout") == "scroll-text" and not v.get("buttons")]
    assert len(ro_dets) >= 2 and ro_dets[-1]["scroll"] >= 1
    assert "スクロール" in ro_dets[0]["controls"][0] and "決定" not in ro_dets[0]["controls"][1]


def at06_past_vs_current_isolation(base: Path, rclone: Path):
    """AT-06 (M06): 過去の同期結果が現在の pending.json / sync-status / 操作導線に汚染されない。"""
    _, root, app = make_isolated_app(base, rclone, name="at06")
    past_pa_run = {
        "run_id": "past-pa", "destination_id": "local-lab", "state": "停止", "stop_phase": "during_sync",
        "started_at": "2026-12-17 01:00", "finished_at": "2026-12-17 01:04",
        "summary": "前回の同期が異常終了しました（pending.json を確認してください）",
        "scopes": [{"id": "s1", "outcome": "pending_apply", "state": "反映待ち", "stage": "Pickles 受信版の反映待ち"}],
    }
    cur_bad_run = {
        "run_id": "cur-ok", "destination_id": "local-lab", "state": "完了",
        "started_at": "2026-12-17 02:00", "finished_at": "2026-12-17 02:02", "summary": "完了",
        "scopes": [{"id": "s1", "outcome": "synced", "state": "完了"}],
    }
    write_json(root / "sync-status.json", {"current": cur_bad_run, "previous": past_pa_run, "last_success_at": "2026-12-17 02:02"})
    write_json(root / "pending.json", {"scope": "s1", "status": "停止"})
    snap = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap["pending"]["sync_pending"] == "present"
    past_desc = describe_run_record(past_pa_run, expected_dest="local-lab")
    rd_blocks, rd_btns = build_reason_detail_blocks(
        past_pa_run, past_desc, app, snap, context="past", allow_fn=lambda _op: "現在は停止中です",
    )
    td_blocks = build_tech_detail_blocks(past_pa_run, None, past_desc, snap, context="past")
    rd_texts = [str(b[1]) for b in rd_blocks if len(b) > 1]
    assert [b["key"] for b in rd_btns] == ["tech-detail"]
    assert not any("操作制限中" in t for t in rd_texts)
    assert not any("通常の変更操作を制限しています" in t for t in rd_texts)
    assert any("ありました" in t for t in rd_texts)
    td_keys = [b[1] for b in td_blocks if b[0] == "kv"]
    assert "pending.json" not in td_keys and "sync-status.json 観測" not in td_keys
    assert not any("管理状態ファイル" == b[1] for b in td_blocks if b[0] == "heading")


def at07_minors_verification(base: Path, rclone: Path):
    """AT-07 (m01/m03/m04/m05): Pickles 記録不一致拒否、範囲結果未確認表記、内部ファイル名非露出、confirm 初期フォーカス。"""
    _, root, app = make_isolated_app(base, rclone, name="at07")
    pair = app.state_root / "pickles-mgba-saves"
    # m01: scope 不一致または存在しない backup では「反映済」を出さない
    from threading import Event as ThreadEvent
    bad_done = ThreadEvent()
    write_json(pair / "pickles-received.json", {"drive": "local-lab", "sha256": "f" * 64})
    def fake_bad_apply(_a, _s, _r):
        try:
            (pair / "pickles-received.json").unlink(missing_ok=True)
            write_json(app.report_root / "pickles-last-apply.json", {
                "scope": "別範囲ラベル", "backup": str(base / "does-not-exist"), "games": ["GBA/a.srm"],
            })
        finally:
            bad_done.set()
    import time as _bad_t
    _bad_sleep = _bad_t.sleep
    bad_scr = ViewRecorder()
    bad_step = {"sub": False, "seen": False, "polls": 0}
    def bad_poll(_p):
        bad_step["polls"] += 1
        if bad_step["polls"] >= 200:
            raise RuntimeError(f"at07 bad_scr polls exceeded: {[(v.get('title'), v.get('hint')) for v in bad_scr.views[-4:]]}")
        if bad_step["polls"] % 2 == 1:
            if bad_step["sub"] and not bad_step["seen"]:
                _bad_sleep(0.01)
            return True
        return False
    bad_scr.api.SDL_PollEvent.side_effect = bad_poll
    def bad_cmd(_e):
        v = bad_scr.views[-1] if bad_scr.views else {}
        if v.get("busy"):
            return None
        if v.get("title") == "反映結果":
            bad_step["seen"] = True
            return "back"
        if bad_step["seen"] and v.get("layout") == "home-v2":
            return "back"
        if not bad_step["sub"]:
            if v.get("layout") == "home-v2":
                return "up" if v.get("_focus_id") != "home.receipts" else "accept"
            if "反映待ち" in v.get("title", ""):
                return "accept"
            if "の反映確認" in v.get("title", ""):
                if v.get("focus", 0) != 1:
                    return "down"
                bad_step["sub"] = True
                return "accept"
        bad_done.wait(timeout=3)
        return None
    with patch("pickles_apply.preview", return_value=["GBA/a.srm"]), \
         patch("pickles_apply.apply", side_effect=fake_bad_apply), \
         patch("drive_gui.command", side_effect=bad_cmd), \
         patch("drive_gui.sleep"):
        run_gui(bad_scr, app)
    res_views = [v for v in bad_scr.views if v.get("title") == "反映結果"]
    assert res_views and res_views[0]["body_blocks"][0][1] == "反映結果を確認できません"
    (app.report_root / "pickles-last-apply.json").unlink(missing_ok=True)

    # m03: 範囲結果未確認表記
    assert build_result_scopes_view(None)["rows"] == ["項目結果未確認"]

    # m04: 内部ファイル名非露出 (notices / status-detail / reason-detail)
    write_json(root / "pending.json", {"scope": "s1", "status": "停止"})
    (root / "sync-status.json").write_text("{corrupt", encoding="utf-8")
    snap_err = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    forbidden = ("pending.json", "sync-status.json", "pickles-apply.json", "rclone.conf", "sync.lock", ".auth.lock")
    notice_blob = json.dumps(snap_err["notices"], ensure_ascii=False)
    sd_b, _ = build_status_detail_blocks(snap_err, app=app)
    rd_b, _ = build_reason_detail_blocks(None, snap_err["execution_result"], app, snap_err)
    ui_blob = json.dumps([sd_b, rd_b], ensure_ascii=False)
    for tok in forbidden:
        assert tok not in notice_blob, tok
        assert tok not in ui_blob, tok
    td_b = build_tech_detail_blocks(None, None, snap_err["execution_result"], snap_err, context="current")
    assert any(b[1] == "pending.json" for b in td_b if b[0] == "kv")
    (root / "pending.json").unlink()
    (root / "sync-status.json").unlink()

    # m05: confirm で開始不可条件（対象0）では start 無効化
    app.toggle(0)
    app.toggle(1)
    snap_dis = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    _, btns_dis, _ = build_confirm_v2_view(snap_dis, app, allow_err="")
    assert btns_dis[1]["key"] == "start" and btns_dis[1]["enabled"] is False
    app.toggle(0)
    app.sync()
    # 開始不可の状態で confirm へ入った初期フレームが即座に focus=2 (戻る) になることも確認
    cf_m05_init = ViewRecorder([
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0),  # confirm 初期描画 (focus=2)
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1),
        _ev(CONTROLLER_DOWN, 1),
    ])
    _orig_cf_view = drive_gui.build_confirm_v2_view
    def _unstartable_confirm(snap_arg, app_arg, **kw):
        return _orig_cf_view(snap_arg, app_arg, **{**kw, "allow_err": "外部排他確認中のため開始できません"})
    with patch("drive_gui.build_confirm_v2_view", side_effect=_unstartable_confirm), patch("drive_gui.sleep"):
        run_gui(cf_m05_init, app)
    init_cfs = [v for v in cf_m05_init.views if v.get("title") == "同期内容の確認"]
    assert init_cfs and init_cfs[0]["focus"] == 2 and init_cfs[0]["buttons"][2]["focused"] is True
    cf_m05 = ViewRecorder()
    m05_step = {"entered": False, "polls": 0}
    def m05_poll(_p):
        m05_step["polls"] += 1
        if m05_step["polls"] >= 150:
            raise RuntimeError("at07 m05 exceeded polls")
        return m05_step["polls"] % 2 == 1
    cf_m05.api.SDL_PollEvent.side_effect = m05_poll
    def m05_cmd(_e):
        v = cf_m05.views[-1] if cf_m05.views else {}
        if v.get("layout") == "home-v2":
            return "accept" if not m05_step["entered"] else "back"
        if v.get("title") == "同期内容の確認":
            if not m05_step["entered"]:
                assert v["focus"] == 1
                m05_step["entered"] = True
                (root / "pending.json").write_text("{corrupt", encoding="utf-8")
                return "right"  # had_input=True で即座にプローブ再取得＆focus=2更新させる
            if v.get("focus") == 2:
                return "back"
            return None
        return "back"
    with patch("drive_gui.command", side_effect=m05_cmd), patch("drive_gui.sleep"):
        run_gui(cf_m05, app)
    cf_m05_views = [v for v in cf_m05.views if v.get("title") == "同期内容の確認"]
    assert cf_m05_views and cf_m05_views[0]["focus"] == 1
    assert cf_m05_views[-1]["focus"] == 2
    (root / "pending.json").unlink()


def at08_r2_minor_fixes(base: Path, rclone: Path):
    """AT-08 (R2-m01/R2-m02/R2-m03): 過去結果見出し・時制統一、範囲結果未確認の非選択描画、範囲詳細の技術情報分離。"""
    import ui_theme
    _, root, app = make_isolated_app(base, rclone, name="at08")
    dest_id = home_status.expected_destination_id(app)
    past_ok = {
        "run_id": "p-ok", "destination_id": dest_id, "state": "完了",
        "started_at": "2026-12-17 01:00", "finished_at": "2026-12-17 01:01",
        "summary": "全1範囲が正常に同期されました",
        "scopes": [{"id": "s1", "label": "FC ROM", "outcome": "synced", "state": "完了"}],
    }
    past_pa = {
        "run_id": "p-pa", "destination_id": dest_id, "state": "完了",
        "started_at": "2026-12-17 01:10", "finished_at": "2026-12-17 01:11",
        "summary": "反映待ちがあります",
        "scopes": [{"id": "s1", "label": "FC ROM", "outcome": "pending_apply", "state": "反映待ち"}],
    }
    past_auth_stop = {
        "run_id": "p-auth", "destination_id": dest_id, "state": "停止", "stop_phase": "pre_sync",
        "started_at": "2026-12-17 01:20", "finished_at": "2026-12-17 01:21",
        "summary": "Google Drive の認証に失敗したため停止しました",
        "scopes": [
            {"id": "s1", "label": "FC ROM", "outcome": "stopped", "state": "停止",
             "error": "認証トークンが期限切れです (pending.json)",
             "detail": {"local": "/mnt/sdcard/Roms/FC", "remote": "Emulator/FC",
                        "local_backup": "/mnt/sdcard/bak/FC", "drive_backup": "Backup/FC",
                        "conflict_archive": "/mnt/sdcard/arc/FC.zip",
                        "conflicts": ["mario.nes"], "bundle_sha256": "a" * 64}},
            {"id": "s2", "label": "SFC ROM", "outcome": "not_run", "state": "未実施"},
        ],
    }
    write_json(root / "sync-status.json", {
        "current": past_auth_stop, "previous": past_pa, "last_success_at": "2026-12-17 01:01",
    })
    snap = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))

    # R2-m01: 過去モードの見出し・時制統一（過去反映待ち主見出し=「反映待ちがありました」、現在=維持）
    for rec in (past_ok, past_pa):
        rv_p = build_result_v2_view(snap, app, context="past", past_run=rec)
        assert rv_p["reason_title"] == "当時の結果", rv_p["reason_title"]
        assert rv_p["reason_title"] != "今回の結果"
    rv_pa_past = build_result_v2_view(snap, app, context="past", past_run=past_pa)
    assert rv_pa_past["result_summary"]["headline"] == "◆ 反映待ちがありました", rv_pa_past["result_summary"]["headline"]
    assert rv_pa_past["rows"][0] == "結果  反映待ちがありました", rv_pa_past["rows"][0]

    # 現在結果の反映待ち主見出し維持 + 下段無効「範囲結果未確認」/有効「範囲別結果」
    write_json(root / "sync-status.json", {
        "current": {**past_pa, "run_id": "cur-pa"}, "previous": past_ok, "last_success_at": "2026-12-17 01:01",
    })
    snap_cur_pa = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    rv_pa_cur = build_result_v2_view(snap_cur_pa, app, context="current")
    assert rv_pa_cur["result_summary"]["headline"] == "◆ 反映待ちのデータがあります", rv_pa_cur["result_summary"]["headline"]
    assert rv_pa_cur["bottom_btns"][0]["enabled"] is True and rv_pa_cur["bottom_btns"][0]["label"] == "項目別結果"

    no_scopes_cur = {
        "run_id": "cur-noscopes", "destination_id": dest_id, "state": "完了",
        "started_at": "2026-12-17 01:30", "finished_at": "2026-12-17 01:31",
        "summary": "旧形式記録",
    }
    write_json(root / "sync-status.json", {
        "current": no_scopes_cur, "previous": past_ok, "last_success_at": "2026-12-17 01:31",
    })
    snap_no_sc = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    rv_no_sc = build_result_v2_view(snap_no_sc, app, context="current")
    assert rv_no_sc["bottom_btns"][0]["key"] == "scopes"
    assert rv_no_sc["bottom_btns"][0]["enabled"] is False
    assert rv_no_sc["bottom_btns"][0]["label"] == "項目結果未確認"

    write_json(root / "sync-status.json", {
        "current": past_auth_stop, "previous": past_pa, "last_success_at": "2026-12-17 01:01",
    })
    rv_cur = build_result_v2_view(snap, app, context="current")
    assert rv_cur["reason_title"] != "当時の結果"
    desc_auth = describe_run_record(past_auth_stop, expected_dest=dest_id)
    rd_past, rd_past_btns = build_reason_detail_blocks(past_auth_stop, desc_auth, app, snap, context="past")
    rd_past_text = json.dumps(rd_past, ensure_ascii=False)
    assert [b["key"] for b in rd_past_btns] == ["tech-detail"]
    assert "今回の同期への影響" not in rd_past_text and "次に確認すること" not in rd_past_text
    assert "当時の同期への影響" in rd_past_text and "確認の目安" in rd_past_text
    assert "記録されました" in rd_past_text and "となっています" not in rd_past_text
    assert "同期できませんでした" in rd_past_text

    # R2-m02: 「範囲結果未確認」の非選択表示 (focus=0 でも非選択配色・接頭辞)
    sv_unconf = build_result_scopes_view(None)
    assert sv_unconf["rows"] == ["項目結果未確認"] and sv_unconf["actionable"] == [False]
    assert sv_unconf["controls"] == ("", "B 戻る")
    sv_mixed = build_result_scopes_view({"scopes": [{}, {"id": "s2", "label": "SFC ROM", "outcome": "synced", "state": "完了"}]})
    assert sv_mixed["rows"][0] == "項目結果未確認" and sv_mixed["actionable"] == [False, True]
    assert sv_mixed["focus"] == 1
    fake_scr = type("DummyListScr", (), {
        "panels": [], "texts": [],
        "text": lambda self, x, y, txt, sz, col, max_width=0, medium=False: self.texts.append((txt, col, medium)),
        "rect": lambda self, *a, **kw: None,
    })()
    with patch.object(ui_theme, "draw_panel", side_effect=lambda s, x, y, w, h, fill=None, border=None, border_width=1: s.panels.append((fill, border))):
        ui_theme.Screen.draw_list_rows(fake_scr, ["範囲結果未確認"], 0, actionable=[False], row_colors=[ui_theme.WARN])
    assert fake_scr.panels == [(ui_theme.BG, ui_theme.BORDER)]
    assert fake_scr.texts == [("· 範囲結果未確認", ui_theme.WARN, False)]

    # R2-m03: result-detail 利用者向け説明と X「技術詳細」分離
    s1_entry = past_auth_stop["scopes"][0]
    det_blocks = build_result_detail_blocks(s1_entry, context="past")
    det_blob = json.dumps(det_blocks, ensure_ascii=False)
    for tech_lbl in ("端末パス", "Drive パス", "端末の退避先", "Drive の退避先", "競合版の保全先", "アーカイブ SHA-256", "pending.json"):
        assert tech_lbl not in det_blob, tech_lbl
    assert "競合ファイル" in det_blob and "mario.nes" in det_blob
    assert "技術詳細" in det_blob and "管理情報" in det_blob

    # #44 (AP10-UX-m01 / R2-m03 / IMP02-M01): 過去結果時制・閲覧専用status-detail維持・同期直後receive誘導・受信状態取得不能時非断定
    past_pa_only = {**past_pa, "scopes": [{"id": "s1", "label": "FC ROM", "outcome": "pending_apply", "state": "反映待ち"}]}
    desc_past_pa = describe_run_record(past_pa_only, expected_dest=dest_id)
    rd_pa_past, rd_pa_past_btns = build_reason_detail_blocks(past_pa_only, desc_past_pa, app, snap, context="past")
    rd_pa_past_blob = json.dumps(rd_pa_past, ensure_ascii=False)
    assert "当時は受信データが端末に反映されていませんでした。" in rd_pa_past_blob, rd_pa_past_blob
    assert "まだ端末に反映されていません" not in rd_pa_past_blob, rd_pa_past_blob
    assert [b["key"] for b in rd_pa_past_btns] == ["tech-detail"]

    snap_avail_rec = {**snap, "receipts": {"status": "available", "count": 1, "save_count": 1, "state_count": 0, "items": [], "error": ""}}
    rd_pa_cur, rd_pa_cur_btns = build_reason_detail_blocks(past_pa_only, desc_past_pa, app, snap_avail_rec, context="current")
    assert "受信データはまだ端末に反映されていません。" in json.dumps(rd_pa_cur, ensure_ascii=False)
    assert any(b["key"] == "receive" for b in rd_pa_cur_btns)
    rd_pa_blk, rd_pa_blk_btns = build_reason_detail_blocks(
        past_pa_only, desc_past_pa, app, snap_avail_rec, context="current", allow_fn=lambda op: "排他中" if op == "receive_list" else "",
    )
    assert "操作制限中: 排他中" in json.dumps(rd_pa_blk, ensure_ascii=False)
    assert not any(b["key"] == "receive" for b in rd_pa_blk_btns)

    rd_pa_browse, rd_pa_browse_btns = build_reason_detail_blocks(past_pa_only, desc_past_pa, app, snap_avail_rec, context="browse")
    assert "状態を確認" in json.dumps(rd_pa_browse, ensure_ascii=False)
    assert [b["key"] for b in rd_pa_browse_btns] == ["status-detail", "tech-detail"], rd_pa_browse_btns

    snap_unavail_rec = {**snap, "receipts": {"status": "unavailable", "count": 0, "error": "読取不可"},
                        "execution_result": desc_past_pa}
    rd_pa_unav, rd_pa_unav_btns = build_reason_detail_blocks(past_pa_only, desc_past_pa, app, snap_unavail_rec, context="current")
    assert "手動で反映できます" not in json.dumps(rd_pa_unav, ensure_ascii=False)
    assert [b["key"] for b in rd_pa_unav_btns] == ["status-detail", "tech-detail"], rd_pa_unav_btns
    rv_unav = build_result_v2_view(snap_unavail_rec, app, context="current")
    assert rv_unav["primary_btn"]["key"] == "status", rv_unav["primary_btn"]

    # 実画面遷移でホーム「同期結果・履歴」(browse) -> 結果詳細が閲覧専用(status-detail)に留まることを確認（受信利用可能時）
    app.state_root.mkdir(parents=True, exist_ok=True)
    write_json(root / "sync-status.json", {
        "current": {**past_pa_only, "run_id": "cur-pa-browse"}, "previous": past_ok, "last_success_at": "2026-12-17 01:01",
    })
    browse_scr = ViewRecorder([
        _ev(KEY_DOWN, 81), _ev(KEY_UP, 81), None,            # home -> 同期結果・履歴
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0), None,  # result (browse)
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0), None,  # reason-detail (browse)
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1), None,  # B -> result
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1), None,  # B -> home
        _ev(CONTROLLER_DOWN, 1),
    ])
    with patch("drive_gui.sleep"):
        run_gui(browse_scr, app)
    browse_rd = [v for v in browse_scr.views if v.get("title") == "原因詳細" and "状態を確認" in json.dumps(v.get("body_blocks", []), ensure_ascii=False)]
    assert browse_rd, "閲覧経由の pending_apply 原因詳細が表示されること"
    assert [b["key"] for b in browse_rd[0].get("buttons", [])] == ["status-detail", "tech-detail"], browse_rd[0].get("buttons")
    assert not any(v.get("title") == "受信データの反映" for v in browse_scr.views)
    write_json(root / "sync-status.json", {
        "current": past_auth_stop, "previous": past_pa, "last_success_at": "2026-12-17 01:01",
    })
    san_err = build_result_detail_blocks(
        {"id": "s1", "label": "FC ROM", "outcome": "failed", "state": "失敗",
         "error": "[Errno 13] /mnt/sdcard/secret/save.srm " + ("a" * 32) + " (pending.json)"},
        context="current",
    )
    san_blob = json.dumps(san_err, ensure_ascii=False)
    assert "Errno" not in san_blob and "/mnt/sdcard" not in san_blob and ("a" * 32) not in san_blob and "pending.json" not in san_blob
    assert "管理パス" in san_blob and "内部ハッシュ" in san_blob and "管理情報" in san_blob

    x_scr = ViewRecorder([
        _ev(KEY_DOWN, 81), _ev(KEY_UP, 81), None,      # home.history
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0), None,  # result
        _ev(KEY_DOWN, 81), _ev(KEY_UP, 81), None,      # scopes
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0), None,  # result-scopes (s1)
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0), None,  # result-detail (FC ROM)
        _ev(CONTROLLER_DOWN, 2), _ev(CONTROLLER_UP, 2), None,  # X -> tech-detail (s1 技術情報)
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1), None,  # B -> result-detail
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1), None,
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1), None,
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1), None,
        _ev(CONTROLLER_DOWN, 1),
    ])
    with patch("drive_gui.sleep"):
        run_gui(x_scr, app)
    det_views = [v for v in x_scr.views if v.get("title") == "FC ROM"]
    tech_views = [v for v in x_scr.views if v.get("title") == "技術詳細"]
    assert det_views and det_views[0].get("buttons") == [] and "X 技術詳細" in det_views[0]["controls"][1]
    assert tech_views, "X ボタンで技術詳細へ遷移できること"
    tech_blob = json.dumps(tech_views[0].get("body_blocks", []), ensure_ascii=False)
    for raw_tok in ("/mnt/sdcard/Roms/FC", "Emulator/FC", "a" * 32, "アーカイブ照合用 SHA-256", "pending.json", "s1"):
        assert raw_tok in tech_blob, raw_tok
    assert det_views[-1].get("title") == "FC ROM"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", type=Path, required=True)
    args = parser.parse_args()
    rclone = args.rclone.resolve(strict=True)
    with TemporaryDirectory(prefix="p2-issue42-", ignore_cleanup_errors=True) as tmp:
        base = Path(tmp)
        t01_t05_pending_lifecycle_ux07(base, rclone)
        t06_t09_result_resolution_and_legacy(base, rclone)
        t10_t16_ui_navigation_safety(base, rclone)
        at01_ux07_strict_real_sync(base, rclone)
        at02_sync_progress_and_home_isolation(base, rclone)
        at03_corrupt_record_detection(base, rclone)
        at04_degraded_recheck_safety(base, rclone)
        at05_scroll_button_stable_id_and_readonly_scroll(base, rclone)
        at06_past_vs_current_isolation(base, rclone)
        at07_minors_verification(base, rclone)
        at08_r2_minor_fixes(base, rclone)
    print("PASS Phase 2 総合試験（T01〜T16 + AT-01〜AT-08: UX-07/R01〜R14/M01〜M06/m01〜m05/R2-m01〜03）")


if __name__ == "__main__":
    main()
