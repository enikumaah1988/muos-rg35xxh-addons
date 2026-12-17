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
                 pending_payload=payload, pending_stat=(st.st_ino, st.st_size))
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
    rscopes = [v for v in rec.views if v.get("title") == "範囲別結果"]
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
    def _fake_apply_ok(_app, _sc, _rc):
        try:
            (pair / "pickles-received.json").unlink(missing_ok=True)
            write_json(app.report_root / "pickles-last-apply.json", {"backup": "/tmp/bk-ok", "games": ["GBA/a.srm"]})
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
    print("PASS Phase 2 総合試験（T01〜T16: UX-07/R01〜R14/安定ID/R12再照合/反映済/長文折返し）")


if __name__ == "__main__":
    main()
