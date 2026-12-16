"""UI v2 Phase 1（home_status / UI-V2-PHASE1-TECH-CONTRACT / T-M01〜03 / UX-M02 / UX-M06）総合検証試験。"""
import argparse
import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import account_settings
import drive_gui
from drive_gui import (
    format_scope_badge,
    home_focus_layout,
    home_v2_view,
    move_home_focus,
    repair_home_focus,
    run as run_gui,
    status_detail_rows,
)
import drive_sync
from drive_sync import App, Stop
import home_status
from home_status import (
    check_profile_consistency,
    collect_home_snapshot,
    observe_lock_state,
    observe_storage,
)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def tree_hashes(root: Path) -> dict[str, str]:
    out = {}
    if not root.exists():
        return out
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.is_symlink():
            out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def make_isolated_app(base: Path, rclone: Path, *, production=False, name="env", empty_scopes=False):
    lab = base / f"lab-{name}"
    root = base / ("google-drive-sync-production" if production else f"cfg-{name}")
    root.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        root.chmod(0o700)
    (lab / "remote").mkdir(parents=True, exist_ok=True)
    (lab / "cores").mkdir(parents=True, exist_ok=True)
    (lab / "cores" / "mgba_libretro.so").write_bytes(b"core")
    gba = lab / "local" / "roms" / "GBA"
    sav = lab / "local" / "pk" / "mgba"
    gba.mkdir(parents=True, exist_ok=True)
    (sav / "GBA").mkdir(parents=True, exist_ok=True)
    (gba / "Alpha.gba").write_bytes(b"rom-v1")
    (sav / "GBA" / "Alpha.srm").write_bytes(b"sav-v1")

    rem_prefix = "" if production else "Gaming/"
    scopes = [] if empty_scopes else [
        {"id": "roms-gba", "local": str(gba), "remote": f"{rem_prefix}roms/gba", "enabled": True, "label": "GBA ROM"},
        {"id": "pk-gba-s", "local": str(sav), "remote": f"{rem_prefix}saves/mgba/p",
         "format": "pickles", "rom_scope": "roms-gba", "enabled": False, "label": "GBA セーブ"},
    ]
    prof = {"model": "rg35xxh", "device": "rg35xxh-t", "rclone": str(rclone), "scopes": scopes}
    if production:
        prof["production_root_id"] = "folder_prod_12345678"
        (root / "rclone.conf").write_text(
            '[drive]\ntype = drive\nscope = drive\nclient_id = 123-abc.apps.googleusercontent.com\n'
            'client_secret = sec\ntoken = {"access_token":"at","refresh_token":"rt"}\n'
            'root_folder_id = folder_prod_12345678\n',
            encoding="utf-8",
        )
        if os.name == "posix":
            (root / "rclone.conf").chmod(0o600)
        write_json(root / "profile.json", prof)
        app = SimpleNamespace(
            root=root, lab=None, scopes=scopes, profile=prof,
            device="rg35xxh-t", production=True,
            state_root=root / "rg35xxh-t", report_root=root,
        )
    else:
        (root / "rclone.conf").write_bytes(b"")
        write_json(root / "profile.json", prof)
        app = App(root, lab=lab, guard=lambda: None)
    return lab, root, app


def test_readonly_and_notices(base: Path, rclone: Path):
    lab, root, app = make_isolated_app(base, rclone, name="ro")
    before = tree_hashes(root)

    with patch.object(app, "guard", side_effect=AssertionError("must not call guard")), \
         patch.object(drive_sync.App, "authenticate", side_effect=AssertionError("must not call authenticate")), \
         patch.object(drive_sync.App, "call", side_effect=AssertionError("must not run rclone")), \
         patch("pickles_apply.recover", side_effect=AssertionError("must not recover")):
        snap = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))

    assert before == tree_hashes(root), "状態取得のみで管理ファイルが変化しました"
    assert snap["sync_access"] == "no_known_block"
    assert snap["apply_access"] == "no_known_block"
    assert snap["history"]["status"] == "empty"
    assert snap["primary"]["label"] == "同期開始" and snap["primary"]["target"] == "confirm"

    # 複合優先順チェック: pending (priority 1) > auth missing (2) > receipts unavailable (3) > last failed (4) > storage low (5) > receipts wait (6)
    _, root_c, app_c = make_isolated_app(base, rclone, production=True, name="prio")
    (root_c / "rclone.conf").unlink()  # S_AUTH_MISSING
    write_json(root_c / "pending.json", {"status": "停止"})  # P_PENDING_INCOMPLETE
    write_json(root_c / "rg35xxh-t" / "pk-gba-s" / "pickles-received.json", {"drive": "abc"})  # U_RECEIPTS (sha256 欠落)
    write_json(root_c / "sync-status.json", {
        "current": {"run_id": "r1", "state": "失敗", "started_at": "2026-12-16 10:00",
                    "finished_at": "2026-12-16 10:01", "summary": "通信エラー", "scopes": []},
        "last_success_at": "2026-12-16 09:00",
    })
    low_storage = {"items": [{"label": "SD1", "status": "ok", "text": "1.0 / 10.0 GiB", "ratio": 0.1, "low": True}],
                   "any_unavailable": False, "low_labels": ["SD1"]}
    snap_c = collect_home_snapshot(app_c, storage_cache=low_storage)
    ids = [n["id"] for n in snap_c["notices"]]
    assert ids == ["P_PENDING_INCOMPLETE", "S_AUTH_MISSING", "U_RECEIPTS", "H_LAST_FAILED", "W_STORAGE_LOW"], ids
    assert snap_c["primary"]["label"] == "状態を確認" and snap_c["primary"]["target"] == "status-detail"
    # Wi-Fi OFF / 空き少 / 過去失敗だけでは同期禁止しない
    (root_c / "pending.json").unlink()
    (root_c / "rclone.conf").write_text(
        '[drive]\ntype = drive\nscope = drive\nclient_id = 123-abc.apps.googleusercontent.com\n'
        'client_secret = sec\ntoken = {"access_token":"at","refresh_token":"rt"}\n'
        'root_folder_id = folder_prod_12345678\n',
        encoding="utf-8",
    )
    if os.name == "posix":
        (root_c / "rclone.conf").chmod(0o600)
    snap_ok = collect_home_snapshot(app_c, storage_cache=low_storage)
    assert snap_ok["sync_access"] == "no_known_block"
    assert snap_ok["primary"]["label"] == "同期開始"
    assert snap_ok["apply_access"] == "unknown"  # U_RECEIPTS で反映は unknown 維持


def test_lock_lk01_to_lk12(base: Path, rclone: Path):
    _, root, app = make_isolated_app(base, rclone, name="lk")
    plocks = base / "fake-proc-locks"

    # LK-01: idle
    assert observe_lock_state(root, proc_locks_path=plocks)["external_state"] == "idle"

    # LK-02: 生存中外部 PID (別プロセス模擬: Popen / sys.executable sleep ではなく 0/現在テスト対象として dummy_pid を patch)
    (root / "sync.lock").write_text("424242\n", encoding="ascii")
    with patch("home_status._pid_running", return_value=True):
        obs2 = observe_lock_state(root, proc_locks_path=plocks)
    assert obs2["external_state"] == "active" and not obs2["auth_recovery_candidate"]
    assert obs2["kind_known"] is False

    # LK-04: 終了済み PID -> stale (通常 PID は T-M01 認証候補にしない)
    with patch("home_status._pid_running", return_value=False):
        obs4 = observe_lock_state(root, proc_locks_path=plocks)
    assert obs4["external_state"] == "stale" and not obs4["auth_recovery_candidate"]
    (root / "sync.lock").unlink()

    # LK-12: 空ロック（5秒超経過でも idle にしない！）
    (root / "sync.lock").write_bytes(b"")
    old_t = os.path.getmtime(root / "sync.lock") - 120
    os.utime(root / "sync.lock", (old_t, old_t))
    obs12 = observe_lock_state(root, proc_locks_path=plocks)
    assert obs12["external_state"] == "occupied" and not obs12["auth_recovery_candidate"]
    (root / "sync.lock").unlink()

    # LK-10: 不正 .auth.lock
    (root / ".auth.lock").write_bytes(b"bad")
    assert observe_lock_state(root, proc_locks_path=plocks)["external_state"] == "unknown"
    (root / ".auth.lock").unlink()

    # LK-05, 06, 07: .auth.lock 単独存在 + flock 保持/非保持/不明
    (root / ".auth.lock").write_bytes(b"")
    if os.name == "posix":
        (root / ".auth.lock").chmod(0o600)
    with patch("home_status._probe_proc_flock", return_value="held"):
        assert observe_lock_state(root, proc_locks_path=plocks)["external_state"] == "active"
    with patch("home_status._probe_proc_flock", return_value="not_held"):
        obs6 = observe_lock_state(root, proc_locks_path=plocks)
        assert obs6["external_state"] == "idle" and obs6["holding_unknown"] is False
    with patch("home_status._probe_proc_flock", return_value="unknown"):
        obs7 = observe_lock_state(root, proc_locks_path=plocks)
        assert obs7["external_state"] == "idle" and obs7["holding_unknown"] is True

    # LK-08, 09: 同一 inode (ハードリンク)
    os.link(root / ".auth.lock", root / "sync.lock")
    with patch("home_status._probe_proc_flock", return_value="held"):
        obs8 = observe_lock_state(root, proc_locks_path=plocks)
        assert obs8["external_state"] == "active" and obs8["auth_recovery_candidate"] is False
    with patch("home_status._probe_proc_flock", return_value="not_held"):
        obs9 = observe_lock_state(root, proc_locks_path=plocks)
        assert obs9["external_state"] == "stale" and obs9["same_inode"] and obs9["auth_recovery_candidate"] is True
    with patch("home_status._probe_proc_flock", return_value="unknown"):
        obs9b = observe_lock_state(root, proc_locks_path=plocks)
        assert obs9b["external_state"] == "occupied" and obs9b["same_inode"] and obs9b["auth_recovery_candidate"] is True

    # T-M01 限定導線検証: auth_recovery_candidate 時は status-detail から account へ到達可、Drive/同期は禁止
    snap_cand = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    with patch("home_status._probe_proc_flock", return_value="unknown"):
        snap_cand = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_cand["activity"]["auth_recovery_candidate"] is True
    assert snap_cand["notices"][0]["id"] == "P_AUTH_RECOVERY_CANDIDATE"
    assert snap_cand["notices"][0]["action_page"] == "account"
    # status-detail -> account 限定導線の実 GUI 遷移確認 (T-M01)
    auth_views = []
    class _AuthScr:
        def __init__(self):
            self.api = Mock()
        def draw_view(self, v):
            auth_views.append(v)
    ascr = _AuthScr()
    ascr.api.SDL_PollEvent.side_effect = [True, False] * 12
    a_state = {"entered_detail": False, "accepted_account": False, "back_cnt": 0}
    def auth_cmd(_ev):
        cur = auth_views[-1] if auth_views else {}
        title = cur.get("title")
        if not a_state["entered_detail"]:
            a_state["entered_detail"] = True
            return "accept"  # home.primary -> status-detail
        if title == "状態確認" and not a_state["accepted_account"]:
            rows_cur = cur.get("rows", [])
            foc = cur.get("focus", 0)
            if 0 <= foc < len(rows_cur) and rows_cur[foc].startswith("→ "):
                a_state["accepted_account"] = True
                return "accept"
            return "down"
        return "back"
    with patch("home_status._probe_proc_flock", return_value="unknown"), \
         patch("drive_gui.command", side_effect=auth_cmd), patch("drive_gui.sleep"):
        run_gui(ascr, app)
    assert any(v.get("title") == "アカウント設定" for v in auth_views), [v.get("title") for v in auth_views]

    # POSIX ext4 上での実 flock / auth_transaction 連携テスト（LK-03 / 実ハードリンク回収）
    if os.name == "posix":
        import fcntl
        (root / "sync.lock").unlink(missing_ok=True)
        (root / ".auth.lock").unlink(missing_ok=True)
        # 実 auth_transaction 中は /proc/locks で held を検出し、5秒超後も active になる (LK-03)
        with account_settings.auth_transaction(root):
            obs_real_held = observe_lock_state(root)
            assert obs_real_held["external_state"] == "active"
            assert obs_real_held["same_inode"] and not obs_real_held["auth_recovery_candidate"]
        # 手動で中断残存（同inode, non-held）を作ってから auth_transaction による正規回収が成功する
        (root / ".auth.lock").write_bytes(b"")
        (root / ".auth.lock").chmod(0o600)
        os.link(root / ".auth.lock", root / "sync.lock")
        obs_real_stale = observe_lock_state(root)
        assert obs_real_stale["auth_recovery_candidate"] is True
        with account_settings.auth_transaction(root):
            assert os.path.lexists(root / "sync.lock")
        assert not os.path.lexists(root / "sync.lock")

    # LK-11: 不正シンボリックリンク (POSIX)
    if os.name == "posix":
        (root / "sync.lock").unlink(missing_ok=True)
        (root / "sync.lock").symlink_to(root / "nonexistent")
        assert observe_lock_state(root)["external_state"] == "unknown"
        (root / "sync.lock").unlink()

    # T-M02: GUI 上で外部ロック時はホーム B / SDL_QUIT で終了可、同期状況モニターには行かない
    (root / "sync.lock").write_text("424242\n", encoding="ascii")
    (root / ".auth.lock").unlink(missing_ok=True)
    ext_views = []
    class _ExtScr:
        def __init__(self):
            self.api = Mock()
        def draw_view(self, v):
            ext_views.append(v)
    escr = _ExtScr()
    escr.api.SDL_PollEvent.side_effect = [True, False] * 4
    with patch("home_status._pid_running", return_value=True), \
         patch("drive_gui.command", side_effect=["accept", "back", "back"]), patch("drive_gui.sleep"):
        run_gui(escr, app)
    assert any(v.get("title") == "状態確認" for v in ext_views)
    assert not any(v.get("title") == "同期状況モニター" for v in ext_views)
    # 外部 active 状態からでもホーム B で正常に終了でき、footer に B 終了が表示されている
    assert ext_views[0]["footer_right"] == "A 決定　B 終了"
    (root / "sync.lock").unlink()


def test_tm03_profile_mismatch_and_guards(base: Path, rclone: Path):
    _, root, app = make_isolated_app(base, rclone, name="tm03")
    orig_prof = json.loads((root / "profile.json").read_text(encoding="utf-8"))

    # 外部で profile.json を変更 -> 元に戻しても sticky=True で開き直しまで無効維持
    changed = {**orig_prof, "device": "tampered-dev"}
    write_json(root / "profile.json", changed)
    c1 = check_profile_consistency(app, sticky_mismatch=False, own_busy=False)
    assert c1["status"] == "mismatch" and c1["sticky"] is True
    write_json(root / "profile.json", orig_prof)
    c2 = check_profile_consistency(app, sticky_mismatch=c1["sticky"], own_busy=False)
    assert c2["status"] == "mismatch" and c2["sticky"] is True

    # GUI 上で設定変更を検出したら下位画面から安全退避し、データ/履歴/設定を無効化、容量・終了のみ維持
    views_m = []
    class _MisScr:
        def __init__(self):
            self.api = Mock()
        def draw_view(self, v):
            views_m.append(v)
    mscr = _MisScr()
    mscr.api.SDL_PollEvent.side_effect = [True, False] * 8
    step = {"i": 0}
    def mis_cmd(_ev):
        step["i"] += 1
        if step["i"] == 1:
            return "down"
        if step["i"] == 2:
            return "left"  # home.data
        if step["i"] == 3:
            return "accept"  # enter scopes
        if step["i"] == 4:
            # 滞在中に外部で profile.json 改変
            write_json(root / "profile.json", {**orig_prof, "device": "ext-hijack"})
            return "down"
        return "back"

    with patch("drive_gui.command", side_effect=mis_cmd), patch("drive_gui.sleep"):
        run_gui(mscr, app)
    assert any(v.get("title") == "状態確認" for v in views_m), [v.get("title") for v in views_m]
    last_homes = [v for v in views_m if v.get("layout") == "home-v2"]
    assert last_homes and all(not b["enabled"] for b in last_homes[-1]["bottom_btns"])
    assert last_homes[-1]["primary_btn"]["label"] == "状態を確認"
    write_json(root / "profile.json", orig_prof)


def test_history_receipts_storage_and_ui_ops(base: Path, rclone: Path):
    _, root, app = make_isolated_app(base, rclone, name="hrs")

    # 15% 容量境界（丸め前厳密値: 1500/10000 = OK, 1499/10000 = LOW, 2 TiB スケーリング）
    with patch("os.path.ismount", return_value=True), \
         patch("shutil.disk_usage", side_effect=[
             SimpleNamespace(total=10000, free=1500, used=8500),
             SimpleNamespace(total=10000, free=1499, used=8501),
         ]):
        st_b = observe_storage()
        assert st_b["items"][0]["low"] is False and st_b["items"][1]["low"] is True
        assert st_b["low_labels"] == ["SD2"]

    with patch("os.path.ismount", return_value=True), \
         patch("shutil.disk_usage", return_value=SimpleNamespace(total=2 * 1024**4, free=1024**4, used=1024**4)):
        st_tib = observe_storage(mounts=(("SD1", "/mnt/mmc"),))
        assert st_tib["items"][0]["text"] == "1.0 / 2.0 TiB"

    # 不正容量値 (free > total) -> unavailable
    with patch("os.path.ismount", return_value=True), \
         patch("shutil.disk_usage", return_value=SimpleNamespace(total=100, free=200, used=0)):
        st_bad = observe_storage(mounts=(("SD1", "/mnt/mmc"),))
        assert st_bad["items"][0]["status"] == "unavailable" and st_bad["items"][0]["ratio"] is None

    # 履歴: 矛盾候補（未確認の今回完了を last_success に昇格しない）と旧形式読み込み
    write_json(root / "sync-status.json", {
        "current": {"run_id": "r2", "state": "完了", "finished_at": "2026-12-16 14:00", "scopes": []},
        "previous": {"run_id": "r1", "state": "完了", "finished_at": "2026-12-16 12:00", "scopes": []},
        "last_success_at": "2026-12-16 12:00",
    })
    write_json(root / "sync-status-unconfirmed.json", {
        "run_id": "r3", "started_at": "2026-12-16 15:00", "recorded_at": "2026-12-16 15:01",
        "sync_state": "完了", "last_success_at": "2026-12-16 12:00",
    })
    snap_u = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_u["history"]["status"] == "unconfirmed"
    # Unconfirmed current run's 14:00 may be prior synced if r2 was confirmed, check explicit bad timestamp -> unknown
    (root / "sync-status-unconfirmed.json").unlink()
    write_json(root / "sync-status.json", {
        "current": {"run_id": "r2", "state": "完了", "finished_at": "not-a-timestamp", "scopes": []},
        "last_success_at": "bad",
    })
    snap_unk = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_unk["last_success"]["status"] == "unknown"
    (root / "sync-status.json").unlink()

    # 2D 安定遷移・下段保持・新規出現でフォーカスを奪わない・修復順・実 SDL KEY_UP リリース待ち
    rows_2d = [["home.notice"], ["home.receipts"], ["home.primary"], ["home.data", "home.history", "home.settings"]]
    assert move_home_focus("home.primary", "down", rows_2d, "home.settings") == ("home.settings", "home.settings")
    assert move_home_focus("home.settings", "right", rows_2d, "home.settings") == ("home.settings", "home.settings")
    assert move_home_focus("home.settings", "left", rows_2d, "home.settings") == ("home.history", "home.history")
    assert move_home_focus("home.primary", "up", rows_2d, "home.history") == ("home.receipts", "home.history")
    assert move_home_focus("home.receipts", "up", rows_2d, "home.history") == ("home.notice", "home.history")
    assert move_home_focus("home.notice", "up", rows_2d, "home.history") == ("home.notice", "home.history")
    # 反映待ち消滅時は home.primary に修復
    rows_no_rec = [["home.primary"], ["home.data", "home.history", "home.settings"]]
    assert repair_home_focus("home.receipts", rows_no_rec, "home.settings") == "home.primary"
    # 新規反映待ち出現しても home.primary を維持（奪わない）
    assert repair_home_focus("home.primary", rows_2d, "home.settings") == "home.primary"

    # 実 SDL KEY_DOWN + 未解放 KEY_DOWN(hold) + KEY_UP 検証 (T-m02):
    # A 押下 -> 状態変化により操作先更新 -> KEY_UP 前の押下イベントは無視、KEY_UP 後の新規押下のみ受理
    rel_views = []
    class _RelScr:
        def __init__(self):
            self.api = Mock()
        def draw_view(self, v):
            rel_views.append(v)
    rscr = _RelScr()
    ev_seq = [
        (drive_gui.KEY_DOWN, 4, 0),          # accept down #1 -> target changed -> update + arm_release
        (drive_gui.KEY_DOWN, 4, 0),          # accept down before release -> MUST IGNORE!
        (drive_gui.KEY_UP, 4, 0),            # accept released!
        (drive_gui.CONTROLLER_DOWN, 0, 0),   # controller A down #1 (target is now status-detail) -> enters status-detail!
        (drive_gui.CONTROLLER_UP, 0, 0),     # controller A released!
        (drive_gui.CONTROLLER_DOWN, 1, 0),   # controller B down -> back to home
        (drive_gui.CONTROLLER_UP, 1, 0),     # controller B released
        (drive_gui.KEY_DOWN, 5, 0),          # home back down -> exit
        (drive_gui.KEY_UP, 5, 0),
    ]
    poll_calls = {"i": 0}
    def rel_poll(ev):
        if poll_calls["i"] < len(ev_seq):
            k, code, rep = ev_seq[poll_calls["i"]]
            poll_calls["i"] += 1
            ev._obj.kind = k
            if k in (drive_gui.CONTROLLER_DOWN, drive_gui.CONTROLLER_UP):
                ev._obj.controller.button = code
            else:
                ev._obj.key.scancode = code
                ev._obj.key.repeat = rep
            return True
        return False

    # 最初の get_snapshot (n==1) は通常 -> accept 直前の get_snapshot (n==2) で突然 pending.json が現れ、ターゲットが変わる模擬
    orig_collect = home_status.collect_home_snapshot
    call_cnt = {"n": 0}
    def dynamic_collect(*args, **kwargs):
        call_cnt["n"] += 1
        if call_cnt["n"] >= 2 and not (root / "pending.json").exists():
            write_json(root / "pending.json", {"status": "停止"})
        return orig_collect(*args, **kwargs)

    rscr.api.SDL_PollEvent.side_effect = rel_poll
    with patch("drive_gui.collect_home_snapshot", side_effect=dynamic_collect), patch("drive_gui.sleep"):
        run_gui(rscr, app)
    # 1) KEY_DOWN 未解放中の押下は status-detail に誤遷移せず状態変化通知を表示
    # 2) KEY_UP 解放後は次の CONTROLLER_DOWN A で正常に「状態確認」へ遷移し、CONTROLLER_UP / B で戻る
    titles = [v.get("title") for v in rel_views]
    assert "状態確認" in titles and "ゲーム終了と同期対象を確認してください" not in titles, titles
    assert titles.index("状態確認") >= 2
    assert any("状態が変化したため操作先を更新しました" in str(v.get("hint", "")) for v in rel_views)
    (root / "pending.json").unlink(missing_ok=True)


def test_imp_m01_m03_recover_and_independence(base: Path, rclone: Path):
    _, root, app = make_isolated_app(base / "iso-m01", rclone, production=True, name="m01")
    pair = app.state_root / "pk-gba-s"
    pair.mkdir(parents=True, exist_ok=True)
    # baseline 作成 + 正当な本番 fingerprint 形式 receipt
    fp = drive_sync.endpoint_fingerprint("acc-1", "folder_prod_12345678")
    write_json(pair / "baseline.json", {"drive": fp, "bundle_sha256": "e" * 64, "files": {}})
    write_json(pair / "pickles-received.json", {"drive": fp, "sha256": "e" * 64})
    write_json(pair / "pickles-apply.json", {"run": "0" * 32, "source": "/mnt/sdcard/Saves", "media": 1, "before": {}, "after": {}})

    # IMP-M01: pickles-apply.json 単独残存（pending なし）では同期・反映を一律禁止しない
    snap_ap = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_ap["sync_access"] == "no_known_block"
    assert snap_ap["apply_access"] == "no_known_block"
    n_ap = next(n for n in snap_ap["notices"] if n["id"] == "P_APPLY_INTERRUPTED")
    assert n_ap["action_page"] == "confirm"
    n_rw = next(n for n in snap_ap["notices"] if n["id"] == "I_RECEIPTS_WAIT")
    assert n_rw["action_page"] == "receive"

    # 実 GUI で P_APPLY_INTERRUPTED -> 状態確認 -> 同期確認へ到達し app.sync へ委譲でき、また受信一覧からも apply 側 recover 経路へ到達可
    class _RecScr:
        def __init__(self):
            self.api = Mock()
            self.views = []
        def draw_view(self, v):
            self.views.append(v)

    scr_rec = _RecScr()
    scr_rec.api.SDL_PollEvent.side_effect = [True, False] * 25
    step_s = {"started": False, "synced": False}
    from threading import Event as _Ev
    sync_ran = _Ev()
    def _fake_sync(*_a, **_k):
        sync_ran.set()
    app.sync = Mock(side_effect=_fake_sync)
    def cmd_ap(_ev):
        v = scr_rec.views[-1] if scr_rec.views else {}
        if v.get("layout") == "home-v2" and not step_s["started"]:
            fid = v.get("_focus_id")
            if fid != "home.notice":
                return "up"
            return "accept"
        if v.get("title") == "状態確認" and not step_s["started"]:
            rows = v.get("rows", [])
            f = v.get("focus", 0)
            if 0 <= f < len(rows) and rows[f].startswith("→ "):
                step_s["started"] = True
                return "accept"
            return "down"
        if v.get("title") == "ゲーム終了と同期対象を確認してください":
            return "accept"
        if step_s["started"] and not step_s["synced"]:
            sync_ran.wait(timeout=2)
            step_s["synced"] = True
            return None
        if v.get("badge") == "同期中" or (v.get("primary_btn") or {}).get("state") == "running":
            return None
        return "back"

    with patch("pickles_apply.recover", side_effect=AssertionError("UI must not call recover directly")), \
         patch("drive_gui.command", side_effect=cmd_ap), patch("drive_gui.sleep"):
        run_gui(scr_rec, app)
    assert app.sync.call_count == 1
    assert any(v.get("title") == "ゲーム終了と同期対象を確認してください" for v in scr_rec.views)

    # IMP-M03: 認証不備 (S_AUTH_INVALID / S_AUTH_MISSING) でもローカル反映 (apply_access) は妨げない
    (root / "rclone.conf").write_text("[broken", encoding="utf-8")
    snap_bad_auth = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_bad_auth["sync_access"] == "blocked"
    assert snap_bad_auth["apply_access"] == "no_known_block"
    scr_apply = _RecScr()
    scr_apply.api.SDL_PollEvent.side_effect = [True, False] * 25
    step_a = {"opened_apply": False, "waited": False}
    apply_ran = _Ev()
    def cmd_apply(_ev):
        v = scr_apply.views[-1] if scr_apply.views else {}
        if v.get("busy"):
            return None
        if v.get("layout") == "home-v2" and not step_a["opened_apply"]:
            if v.get("_focus_id") != "home.receipts":
                return "up"
            return "accept"
        if "反映待ち" in v.get("title", "") and not step_a["opened_apply"]:
            return "accept"
        if "端末へ反映しますか？" in v.get("title", "") and not step_a["opened_apply"]:
            if v.get("focus", 0) != 1:
                return "down"
            step_a["opened_apply"] = True
            return "accept"
        if step_a["opened_apply"] and not step_a["waited"]:
            apply_ran.wait(timeout=2)
            step_a["waited"] = True
            return None
        return "back"
    with patch("pickles_apply.preview", return_value=["ROM/Alpha"]), \
         patch("pickles_apply.apply", side_effect=lambda *a, **k: apply_ran.set()) as mock_apply, \
         patch("drive_gui.command", side_effect=cmd_apply), patch("drive_gui.sleep"):
        run_gui(scr_apply, app)
    assert mock_apply.call_count == 1

    # pending.json 残存時は通常反映・同期禁止、状態確認から確認へは到達可能
    write_json(root / "pending.json", {"status": "停止"})
    snap_pend = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_pend["sync_access"] == "blocked" and snap_pend["apply_access"] == "blocked"
    n_p = next(n for n in snap_pend["notices"] if n["id"] == "P_PENDING_INCOMPLETE")
    assert n_p["action_page"] == "confirm"
    (root / "pending.json").unlink()


def test_imp_m02_and_minor01_strict_paths_and_proclocks(base: Path, rclone: Path):
    _, root, app = make_isolated_app(base / "iso-m02", rclone, production=True, name="m02")
    pair = app.state_root / "pk-gba-s"
    pair.mkdir(parents=True, exist_ok=True)
    fp = drive_sync.endpoint_fingerprint("acc-1", "folder_prod_12345678")
    app.profile["synced_scopes"] = {"local-lab": ["pk-gba-s"]}
    write_json(root / "profile.json", app.profile)
    write_json(pair / "baseline.json", {"drive": fp})

    # 相対パス・管理領域外パス・ファイル親 (ENOTDIR) -> unavailable
    assert home_status.observe_path_state(Path("relative/file.json"))[0] == "unavailable"
    assert home_status.observe_path_state(base / "outside.json", plain_root=root)[0] == "unavailable"
    file_parent = root / "not-a-dir"
    file_parent.write_text("x", encoding="utf-8")
    assert home_status.observe_path_state(file_parent / "child.json", plain_root=root)[0] == "unavailable"

    # PermissionError / EIO で absent・0件・未設定・idle・empty に誤変換しない
    with patch("home_status.assert_plain", side_effect=PermissionError("denied")):
        assert home_status.observe_json_file(root / "pending.json", plain_root=root)[0] == "unavailable"
        assert observe_lock_state(root)["external_state"] == "unknown"
        assert home_status.observe_authentication(app)["status"] == "unavailable"
        assert home_status.observe_receipts(app, "consistent")["status"] == "unavailable"

    # sync-status.json なくとも baseline.json が PermissionError なら履歴は empty にせず unavailable
    orig_obs = home_status.observe_path_state
    def deny_baseline(p, *args, **kwargs):
        if isinstance(p, Path) and p.name == "baseline.json":
            return "unavailable", None, "PermissionError", False
        return orig_obs(p, *args, **kwargs)
    app_no_sync = SimpleNamespace(
        root=root, lab=None, scopes=app.scopes,
        profile={**app.profile, "synced_scopes": {}},
        state_root=app.state_root, report_root=app.report_root, device=app.device, production=True,
    )
    with patch("home_status.observe_path_state", side_effect=deny_baseline):
        h_den = home_status.observe_history(app_no_sync, "consistent")
        assert h_den["status"] == "unavailable", h_den

    # 親領域（destinations/ の配下や親フォルダー）の取得不能も unavailable
    with patch("home_status.observe_path_state", side_effect=lambda p, *a, **k: (
        ("unavailable", None, "EIO", False) if isinstance(p, Path) and p == app.state_root else orig_obs(p, *a, **k)
    )):
        assert home_status.observe_receipts(app, "consistent")["status"] == "unavailable"

    # POSIX 実 chmod 000 試験（非 root 時）
    if os.name == "posix" and os.geteuid() != 0:
        locked_dir = root / "locked-sub"
        locked_dir.mkdir()
        (locked_dir / "x.json").write_text("{}", encoding="utf-8")
        locked_dir.chmod(0o000)
        try:
            assert home_status.observe_path_state(locked_dir / "x.json", plain_root=root)[0] == "unavailable"
        finally:
            locked_dir.chmod(0o700)

    # IMP-m01: /proc/locks の不完全解析・壊れた行を not_held と断定しない
    if os.name == "posix":
        pl = base / "bad-proc-locks"
        dummy = root / ".auth.lock"
        dummy.write_bytes(b"")
        dummy.chmod(0o600)
        info = dummy.lstat()
        # 1行目は正常な別 inode、2行目が壊れた不完全行 -> unknown！
        pl.write_text(
            "1: FLOCK  ADVISORY  WRITE 100 00:01:999999999 0 EOF\n"
            "2: FLOCK  ADVISORY  WRITE 200 BROKEN\n",
            encoding="ascii",
        )
        assert home_status._probe_proc_flock(info, proc_locks_path=pl) == "unknown"
        # 未知行フォーマットが混入している場合も unknown！
        pl.write_text(
            "1: FLOCK  ADVISORY  WRITE 100 00:01:999999999 0 EOF\n"
            "truncated-line\n",
            encoding="ascii",
        )
        assert home_status._probe_proc_flock(info, proc_locks_path=pl) == "unknown"
        # 全行妥当な別 inode のみなら not_held
        pl.write_text("1: FLOCK  ADVISORY  WRITE 100 00:01:999999999 0 EOF\n", encoding="ascii")
        assert home_status._probe_proc_flock(info, proc_locks_path=pl) == "not_held"
        dummy.unlink()


def test_imp_m04_m05_m06_m07_and_minors(base: Path, rclone: Path):
    _, root, app = make_isolated_app(base / "iso-m47", rclone, production=True, name="m47")
    pair = app.state_root / "pk-gba-s"
    pair.mkdir(parents=True, exist_ok=True)
    fp = drive_sync.endpoint_fingerprint("acc-1", "folder_prod_12345678")

    # IMP-m02: 異常日時・NaN/Inf/負数所要時間
    assert home_status.format_short_time("bad-date") == "—"
    assert home_status.format_short_time("2026-02-30 10:00") == "—"
    assert home_status.format_duration(float("nan")) == "—"
    assert home_status.format_duration(float("inf")) == "—"
    assert home_status.format_duration(-1) == "—"
    assert home_status.format_duration(10**12) == "—"
    assert drive_gui._run_time_label({"state": "完了", "started_at": "bad", "finished_at": "2026-99-99 00:00"}) == "日時不明"
    det_rows = drive_gui.result_detail_rows({"state": "完了", "started_at": 123, "finished_at": "2026-02-30 12:00"})
    assert "開始  不明" in det_rows and "終了  不明" in det_rows

    # IMP-M04: 破損 unconfirmed マーカー・scopes 型破損・別端点・外部排他存在中の誤認防止
    (root / "sync-status-unconfirmed.json").write_text("{corrupt", encoding="utf-8")
    write_json(root / "sync-status.json", {
        "current": {"run_id": "ok1", "state": "完了", "started_at": "2026-12-16 10:00",
                    "finished_at": "2026-12-16 10:05", "scopes": []},
        "last_success_at": "2026-12-16 09:00",
    })
    snap_uc = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_uc["history"]["status"] == "unconfirmed"
    rv_uc, _ = drive_gui.result_view(app.root, app.report_root, history=snap_uc["history"])
    assert any("結果未確認" in r for r in rv_uc)
    (root / "sync-status-unconfirmed.json").unlink()

    # scopes 要素に非 dict 混入 -> unavailable (0件正常にしない)
    write_json(root / "sync-status.json", {
        "current": {"run_id": "bad1", "state": "完了", "started_at": "2026-12-16 10:00",
                    "finished_at": "2026-12-16 10:05", "scopes": ["not-dict"]},
        "last_success_at": "2026-12-16 09:00",
    })
    snap_bad_sc = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_bad_sc["history"]["status"] == "unavailable"
    rv_bad_sc, _ = drive_gui.result_view(app.root, app.report_root)
    assert any("結果未確認" in r for r in rv_bad_sc)

    # 外部ロック存在中＋記録上「同期中」-> 実行中にも異常終了にも断定しない
    write_json(root / "sync-status.json", {
        "current": {"run_id": "r-mid", "state": "同期中", "started_at": "2026-12-16 10:00", "scopes": []},
        "previous": {"run_id": "r-prev", "state": "完了", "started_at": "2026-12-16 08:00",
                     "finished_at": "2026-12-16 08:05", "scopes": []},
        "last_success_at": "2026-12-16 08:05",
    })
    (root / "sync.lock").write_text("55555\n", encoding="ascii")
    with patch("home_status._pid_running", return_value=True):
        snap_ext_mid = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_ext_mid["history"]["status"] == "unconfirmed"
    assert snap_ext_mid["history"]["abnormal_ended"] is False
    assert snap_ext_mid["activity"]["kind_known"] is False
    # IMP-m03: 外部 PID 処理種別不明時の文言
    p_ext = next(n for n in snap_ext_mid["notices"] if n["id"] == "P_EXTERNAL_ACTIVE")
    assert "種別不明" in p_ext["short"]
    hv_ext = home_v2_view(app, snap_ext_mid)
    assert "種別不明" in hv_ext["status_card"]["result_headline"]
    (root / "sync.lock").unlink()
    (root / "sync-status.json").unlink()

    # IMP-M05: 非 lab 環境で drive=="local-lab" は形式不正 -> unavailable
    write_json(pair / "pickles-received.json", {"drive": "local-lab", "sha256": "a" * 64})
    assert home_status.observe_receipts(app, "consistent")["status"] == "unavailable"
    # IMP-m03: U_RECEIPTS 単独時は home.notice（選択可能 ! 状態詳細）を出さず重複導線回避、複合時は保持
    snap_ur = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    rows_ur, _, n_ur, rc_ur, _ = home_focus_layout(snap_ur, app)
    assert ["home.notice"] not in rows_ur
    assert rc_ur["target"] == "status-detail"
    assert n_ur["selectable"] is False and "反映情報未取得" in n_ur["text"]

    # 正当 receipt に戻して IMP-M05 実 GUI: receive 中改変および apply-confirm 中消失・破損で apply() 呼ばないこと
    write_json(pair / "pickles-received.json", {"drive": fp, "sha256": "a" * 64})
    class _GuiScr:
        def __init__(self):
            self.api = Mock()
            self.views = []
        def draw_view(self, v):
            self.views.append(v)

    scr_rx = _GuiScr()
    scr_rx.api.SDL_PollEvent.side_effect = [True, False] * 20
    rx_step = {"entered": False, "pressed": False}
    def cmd_rx(_ev):
        v = scr_rx.views[-1] if scr_rx.views else {}
        if v.get("layout") == "home-v2" and not rx_step["entered"]:
            if v.get("_focus_id") != "home.receipts":
                return "up"
            rx_step["entered"] = True
            return "accept"
        if "反映待ち" in v.get("title", "") and not rx_step["pressed"]:
            # 滞在中に受信版が差し替わった直後に決定！
            write_json(pair / "pickles-received.json", {"drive": fp, "sha256": "b" * 64})
            rx_step["pressed"] = True
            return "accept"
        return "back"
    with patch("pickles_apply.preview", side_effect=AssertionError("変更後に preview を呼んではいけません")), \
         patch("drive_gui.command", side_effect=cmd_rx), patch("drive_gui.sleep"):
        run_gui(scr_rx, app)
    assert any("受信版の状態が変わったため" in str(v.get("hint", "")) for v in scr_rx.views)

    # apply-confirm まで進んだ後に削除された場合は apply() に進まないこと
    scr_ac = _GuiScr()
    scr_ac.api.SDL_PollEvent.side_effect = [True, False] * 20
    ac_step = {"in_rx": False, "in_cf": False, "mutated": False}
    def cmd_ac(_ev):
        v = scr_ac.views[-1] if scr_ac.views else {}
        if v.get("layout") == "home-v2" and not ac_step["in_rx"]:
            return "up" if v.get("_focus_id") != "home.receipts" else (ac_step.__setitem__("in_rx", True) or "accept")
        if "反映待ち" in v.get("title", "") and not ac_step["in_cf"]:
            ac_step["in_cf"] = True
            return "accept"
        if "端末へ反映しますか？" in v.get("title", "") and not ac_step["mutated"]:
            if v.get("focus", 0) != 1:
                return "down"
            (pair / "pickles-received.json").unlink()
            ac_step["mutated"] = True
            return "accept"
        return "back"
    with patch("pickles_apply.preview", return_value=["ROM/Alpha"]), \
         patch("pickles_apply.apply", side_effect=AssertionError("消失後に apply を呼んではいけません")), \
         patch("drive_gui.command", side_effect=cmd_ac), patch("drive_gui.sleep"):
        run_gui(scr_ac, app)
    assert any("受信版の状態が変わった" in str(v.get("hint", "")) or "受信版が変更または削除" in str(v.get("hint", "")) for v in scr_ac.views)

    # IMP-M06: confirm 滞在中の外部設定変更 -> 退避 & 取得途中連続変化時は旧情報を確定値にしない
    orig_prof = json.loads((root / "profile.json").read_text(encoding="utf-8"))
    scr_cf = _GuiScr()
    scr_cf.api.SDL_PollEvent.side_effect = [True, False] * 15
    cf_step = {"in_cf": False, "tampered": False}
    def cmd_cf(_ev):
        v = scr_cf.views[-1] if scr_cf.views else {}
        if v.get("layout") == "home-v2" and not cf_step["in_cf"]:
            cf_step["in_cf"] = True
            return "accept"  # enter confirm
        if v.get("title") == "ゲーム終了と同期対象を確認してください" and not cf_step["tampered"]:
            write_json(root / "profile.json", {**orig_prof, "device": "changed-in-confirm"})
            cf_step["tampered"] = True
            return "down"
        return "back"
    with patch("drive_gui.command", side_effect=cmd_cf), patch("drive_gui.sleep"):
        run_gui(scr_cf, app)
    assert any(v.get("title") == "状態確認" for v in scr_cf.views), [v.get("title") for v in scr_cf.views]
    write_json(root / "profile.json", orig_prof)

    # sync-progress 滞在中の外部設定変更でもスレッドを強制終了せず安全退避すること
    from threading import Event as _SpEv
    sp_start, sp_rel, sp_done = _SpEv(), _SpEv(), _SpEv()
    def _slow_sync_sp(progress=lambda _t: None):
        progress("1/1 同期中")
        sp_start.set()
        sp_rel.wait(timeout=3)
        sp_done.set()
    app.sync = _slow_sync_sp
    scr_sp = _GuiScr()
    scr_sp.api.SDL_PollEvent.side_effect = [True, False] * 30
    sp_st = {"step": 0}
    def cmd_sp(_ev):
        v = scr_sp.views[-1] if scr_sp.views else {}
        if sp_st["step"] == 0:
            sp_st["step"] = 1
            return "accept"  # home -> confirm
        if sp_st["step"] == 1:
            sp_st["step"] = 2
            return "accept"  # confirm -> start_sync & return home
        if sp_st["step"] == 2:
            sp_start.wait(timeout=2)
            sp_st["step"] = 3
            return "accept"  # home.primary (running) -> sync-progress
        if v.get("title") == "同期状況モニター" and sp_st["step"] == 3:
            # 外部で profile.json 改変 -> 同期スレッドは止めず、完了後再照合で状態確認へ退避
            write_json(root / "profile.json", {**orig_prof, "device": "changed-in-sync-progress"})
            sp_st["step"] = 4
            return "down"
        if not sp_done.is_set():
            sp_rel.set()
            sp_done.wait(timeout=2)
            home_status.time.sleep(0.005)
            return None
        if v.get("badge") == "同期中":
            home_status.time.sleep(0.005)
            return None
        return "back"
    with patch("drive_gui.command", side_effect=cmd_sp), patch("drive_gui.sleep"):
        run_gui(scr_sp, app)
    assert sp_done.is_set()
    assert any(v.get("title") == "状態確認" for v in scr_sp.views), [v.get("title") for v in scr_sp.views]
    write_json(root / "profile.json", orig_prof)

    # collect_home_snapshot 途中変化の継続不成立 -> unavailable/unknown
    flip = {"n": 0}
    def unstable_cons(*args, **kwargs):
        flip["n"] += 1
        return {"status": "consistent", "sticky": False, "disk_profile": {"v": flip["n"]}, "reason": ""}
    with patch("home_status.check_profile_consistency", side_effect=unstable_cons):
        snap_un = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_un["profile_consistency"]["status"] == "unavailable"
    assert snap_un["receipts"]["status"] == "unavailable" and snap_un["history"]["status"] == "unavailable"

    # IMP-M07: 状態不変の描画ループ (無入力10フレーム + 十字キー移動4回) で全走査が繰り返されないこと
    scr_lw = _GuiScr()
    # 無入力 8 回 -> down, left, right, up -> back (終了)
    lw_seq = [False] * 8 + [True, False, True, False, True, False, True, False, True, False]
    scr_lw.api.SDL_PollEvent.side_effect = lw_seq
    lw_cmds = iter(["down", "left", "right", "up", "back"])
    with patch("drive_gui.collect_home_snapshot", wraps=home_status.collect_home_snapshot) as w_snap, \
         patch("home_status.observe_receipts", wraps=home_status.observe_receipts) as w_rec, \
         patch("home_status.observe_history", wraps=home_status.observe_history) as w_hist, \
         patch("home_status.observe_authentication", wraps=home_status.observe_authentication) as w_auth, \
         patch("drive_gui.command", side_effect=lw_cmds), patch("drive_gui.sleep"):
        run_gui(scr_lw, app)
    assert w_snap.call_count == 1, f"状態不変ループで全走査が繰り返されました: {w_snap.call_count}"
    assert w_rec.call_count == 1 and w_hist.call_count == 1 and w_auth.call_count == 1

    # IMP-M07 後半: 必要な更新契機（設定変更 -> ホーム復帰 -> 操作直前）では再取得が行われること
    app.toggle = Mock(side_effect=lambda idx: app.scopes[idx].__setitem__("enabled", not app.scopes[idx]["enabled"]))
    scr_upd = _GuiScr()
    scr_upd.api.SDL_PollEvent.side_effect = [True, False] * 14
    # home.primary -> down(home.history) -> left(home.data) -> accept(scopes) -> down/down(GBA) -> right(roms) -> accept(toggle) -> back(home復帰) -> accept(home.data) -> back -> back
    upd_cmds = iter(["down", "left", "accept", "down", "down", "right", "accept", "back", "accept", "back", "back"])
    with patch("drive_gui.collect_home_snapshot", wraps=home_status.collect_home_snapshot) as w_snap2, \
         patch("drive_gui.command", side_effect=upd_cmds), patch("drive_gui.sleep"):
        run_gui(scr_upd, app)
    assert app.toggle.call_count == 1
    assert w_snap2.call_count >= 4, f"更新契機・操作直前で再照合されていません: {w_snap2.call_count}"


def test_r1_remaining_majors(base: Path, rclone: Path):
    """PR #41 残存 Major 4件（IMP-M02-R1 / M06-R1 / M05-R1 / M04-R1）の重点再現・検出試験。"""
    _, root, app = make_isolated_app(base / "iso-r1", rclone, production=True, name="r1")
    # 2つ目の Pickles 範囲も定義して未知範囲追加・途中消失を検証可能にする
    pair1 = app.state_root / "pk-gba-s"
    pair2 = app.state_root / "pk-sfc-s"
    sfc_dir = (base / "iso-r1" / "lab-r1" / "local" / "pk" / "snes9x")
    sfc_dir.mkdir(parents=True, exist_ok=True)
    app.scopes.append({
        "id": "pk-sfc-s", "local": str(sfc_dir), "remote": "saves/snes9x/p",
        "format": "pickles", "rom_scope": "roms-gba", "enabled": False, "label": "SFC セーブ",
    })
    app.profile["scopes"] = app.scopes
    write_json(root / "profile.json", app.profile)
    fp = drive_sync.endpoint_fingerprint("acc-1", "folder_prod_12345678")

    # ------------------------------------------------------------------
    # IMP-M02-R1: 未作成領域 vs 同期済み消失 vs 親取得不能 vs 読取前JSON消失 vs 走査途中消失
    # ------------------------------------------------------------------
    # 1) 初回同期前の正常未作成領域 (state_root 不存在, synced_scopes 空, 証拠なし) -> 0件正常・absent
    assert not app.state_root.exists()
    r_init = home_status.observe_receipts(app, "consistent")
    assert r_init["status"] == "available" and r_init["count"] == 0
    p_init = home_status._observe_pending(root, app, "consistent")
    assert p_init["apply_interrupted"] == "absent"

    # 1b) 初回同期前接続失敗（state_root 未作成のまま sync-status 失敗のみ記録、過去成功なし）-> unavailable に誤認しない
    write_json(root / "sync-status.json", {
        "current": {"run_id": "f0", "state": "失敗", "finished_at": "2026-12-16 09:50", "scopes": []},
        "last_success_at": None,
    })
    assert home_status.observe_receipts(app, "consistent")["status"] == "available"
    assert home_status._observe_pending(root, app, "consistent")["apply_interrupted"] == "absent"
    (root / "sync-status.json").unlink()

    # 2) 本来存在すべき管理領域の消失（同期記録 sync-status.json ありなのに state_root 不在）-> unavailable
    write_json(root / "sync-status.json", {
        "current": {"run_id": "x", "state": "完了", "finished_at": "2026-12-16 10:00", "scopes": []},
        "last_success_at": "2026-12-16 10:00",
    })
    assert home_status.observe_receipts(app, "consistent")["status"] == "unavailable"
    assert home_status._observe_pending(root, app, "consistent")["apply_interrupted"] == "unavailable"
    (root / "sync-status.json").unlink()

    # 3) 存在確認後の JSON 消失 -> 即座に absent にせず有限再確認後も消えていれば unavailable
    pair1.mkdir(parents=True, exist_ok=True)
    rec1 = pair1 / "pickles-received.json"
    write_json(rec1, {"drive": fp, "sha256": "a" * 64})
    orig_read_text = Path.read_text
    def vanish_after_stat(self, *args, **kwargs):
        if self == rec1:
            raise FileNotFoundError("vanished-mid-read")
        return orig_read_text(self, *args, **kwargs)
    with patch.object(Path, "read_text", vanish_after_stat):
        st_van, _, err_van = home_status.observe_json_file(rec1, plain_root=root)
        assert st_van == "unavailable" and "消失" in str(err_van)

    # 4) 走査途中の領域変化（1範囲目存在後に 2範囲目で parent_absent=True が返った場合 -> unavailable）
    orig_obs_ps = home_status.observe_path_state
    def mid_scan_parent_vanish(p, *args, **kwargs):
        if isinstance(p, Path) and p == pair2:
            return "absent", None, "親フォルダーが存在しません", True
        return orig_obs_ps(p, *args, **kwargs)
    with patch("home_status.observe_path_state", side_effect=mid_scan_parent_vanish):
        assert home_status.observe_receipts(app, "consistent")["status"] == "unavailable"
        assert home_status._observe_pending(root, app, "consistent")["apply_interrupted"] == "unavailable"

    # 5) collect_home_snapshot で有限再取得後も不整合が残る場合 -> unavailable のまま返る（無制限ループしない）
    with patch("home_status.observe_path_state", side_effect=mid_scan_parent_vanish):
        snap_van = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_van["receipts"]["status"] == "unavailable"

    # ------------------------------------------------------------------
    # IMP-M06-R1: 外部変更時 authentication 無効化 + 最終 probe 不一致保護 + 排他変化時履歴保護
    # ------------------------------------------------------------------
    orig_prof = json.loads((root / "profile.json").read_text(encoding="utf-8"))
    write_json(root / "profile.json", {**orig_prof, "device": "hijack-m06"})
    snap_m06 = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_m06["profile_consistency"]["status"] == "mismatch"
    assert snap_m06["authentication"]["status"] == "unavailable"
    assert snap_m06["authentication"]["label"] == "認証：確認不能"
    hv_m06 = home_v2_view(app, snap_m06)
    assert hv_m06["status_card"]["auth_line"] == "認証：確認不能"
    assert hv_m06["footer_right"] == "A 決定　B 終了"
    assert len(hv_m06["storage_card"]["items"]) == len(snap_m06["storage"]["items"])
    write_json(root / "profile.json", orig_prof)

    # 再取得途中で排他状態が揺れ続けた場合 -> history も確定値として残さない
    act_seq = {"n": 0}
    def flipping_lock(r, *args, **kwargs):
        act_seq["n"] += 1
        ext = "idle" if act_seq["n"] % 2 == 1 else "active"
        return {
            "self_state": "idle", "external_state": ext, "holding_unknown": False,
            "auth_recovery_candidate": False, "same_inode": False, "kind_known": False,
            "detail": "flip",
        }
    write_json(root / "sync-status.json", {
        "current": {"run_id": "c1", "state": "完了", "finished_at": "2026-12-16 11:00", "scopes": []},
        "last_success_at": "2026-12-16 11:00",
    })
    with patch("home_status.observe_lock_state", side_effect=flipping_lock):
        snap_flip_act = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_flip_act["activity"]["external_state"] == "unknown"
    assert snap_flip_act["history"]["status"] == "unavailable"
    (root / "sync-status.json").unlink()

    # refresh_snapshot の最終 probe だけで不一致が出た場合: 直前の旧 snapshot をそのまま返さない
    class _M06Scr:
        def __init__(self):
            self.api = Mock()
            self.views = []
        def draw_view(self, v):
            self.views.append(v)

    scr_probe = _M06Scr()
    scr_probe.api.SDL_PollEvent.side_effect = [True, False] * 3
    orig_probe = home_status.lightweight_probe
    p_cnt = {"n": 0}
    def tampered_final_probe(*args, **kwargs):
        res = orig_probe(*args, **kwargs)
        p_cnt["n"] += 1
        if p_cnt["n"] <= 2:
            # 1・2回目の refresh_snapshot 最終 probe だけ常に外部不一致を返す模擬
            res["consistency"] = {"status": "mismatch", "sticky": True, "reason": "最終照合で外部変更検出"}
            res["signature"] = ("mismatch", *res["signature"][1:])
        return res
    with patch("drive_gui.lightweight_probe", side_effect=tampered_final_probe), \
         patch("drive_gui.command", side_effect=["back"]), patch("drive_gui.sleep"):
        run_gui(scr_probe, app)
    assert scr_probe.views
    v0 = scr_probe.views[0]
    assert v0["status_card"]["auth_line"] == "認証：確認不能"
    assert all(not b["enabled"] for b in v0["bottom_btns"])

    # ------------------------------------------------------------------
    # IMP-M05-R1: 新規 receipt 追加 / 受信一覧中の未知追加 / 削除変更 / pickles-apply 変化 / 容量更新反映
    # ------------------------------------------------------------------
    rec1.unlink(missing_ok=True)
    pair2.mkdir(parents=True, exist_ok=True)
    rec2 = pair2 / "pickles-received.json"
    rec2.unlink(missing_ok=True)
    ap1 = pair1 / "pickles-apply.json"
    ap1.unlink(missing_ok=True)

    # 1) ホーム表示中に 新規 receipt 追加 & pickles-apply.json 追加 & 容量キャッシュ更新(5s) -> 全取得へ自動反映
    fake_clock = {"t": 100.0}
    scr_m05 = _M06Scr()
    scr_m05.api.SDL_PollEvent.side_effect = [True, False] * 20
    sd_ok = {"items": [{"label": "SD1", "status": "ok", "text": "20.0 / 40.0 GiB", "ratio": 0.5, "low": False}],
             "any_unavailable": False, "low_labels": []}
    sd_low = {"items": [{"label": "SD1", "status": "ok", "text": "1.0 / 40.0 GiB", "ratio": 0.025, "low": True}],
              "any_unavailable": False, "low_labels": ["SD1"]}
    sd_state = {"val": sd_ok}
    m05_step = {"n": 0, "entered_rx": False}
    def cmd_m05(_ev):
        m05_step["n"] += 1
        cur_v = scr_m05.views[-1]
        if m05_step["n"] == 1:
            # 0.6s 後に新規 receipt + pickles-apply 追加（lstat 監視検知）
            write_json(rec1, {"drive": fp, "sha256": "a" * 64})
            write_json(ap1, {"run": "0" * 32, "source": "/mnt/sdcard/S", "media": 1, "before": {}, "after": {}})
            fake_clock["t"] += 0.6
            return "up"  # move/focus on home (lstat変化で再取得)
        if m05_step["n"] == 2:
            # 既知 receipt 変更 & 容量変化(+5.5s で 5s 容量キャッシュ更新)
            write_json(rec1, {"drive": fp, "sha256": "b" * 64})
            ap1.unlink()
            sd_state["val"] = sd_low
            fake_clock["t"] += 5.5
            return "down"
        if not m05_step["entered_rx"]:
            if cur_v.get("layout") == "home-v2":
                if cur_v.get("_focus_id") != "home.receipts":
                    return "up"
                m05_step["entered_rx"] = True
                return "accept"
        if "反映待ち" in cur_v.get("title", "") and not rec2.exists():
            write_json(rec2, {"drive": fp, "sha256": "c" * 64})
            fake_clock["t"] += 0.6
            return "down"
        return "back"

    with patch("drive_gui.observe_storage", side_effect=lambda: sd_state["val"]), \
         patch("home_status.time.monotonic", side_effect=lambda: fake_clock["t"]), \
         patch("drive_gui.time.monotonic", side_effect=lambda: fake_clock["t"]), \
         patch("drive_gui.command", side_effect=cmd_m05), patch("drive_gui.sleep"):
        run_gui(scr_m05, app)

    assert any((v.get("receipt_card") or {}).get("title") == "ゲーム内セーブの反映待ち  1件" for v in scr_m05.views if v.get("layout") == "home-v2")
    assert any(v.get("notice") and "状態詳細" in str(v["notice"].get("text", "")) for v in scr_m05.views if v.get("layout") == "home-v2")
    assert any(any(it.get("low") for it in (v.get("storage_card") or {}).get("items", [])) for v in scr_m05.views if v.get("layout") == "home-v2")
    receive_views = [v for v in scr_m05.views if "反映待ち" in v.get("title", "")]
    assert any(len(v.get("rows", [])) == 2 for v in receive_views), [v.get("rows") for v in receive_views]
    rec1.unlink(missing_ok=True)
    rec2.unlink(missing_ok=True)
    ap1.unlink(missing_ok=True)

    # ------------------------------------------------------------------
    # IMP-M04-R1: 履歴なし / 未記録 / 取得不能 / 未確認と保存成功 / 日時候補矛盾
    # ------------------------------------------------------------------
    # 1) 実行履歴なし (empty): ホームと履歴画面で「未実行」「未成功」に断定しない
    shutil.rmtree(app.state_root, ignore_errors=True)
    snap_empty = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_empty["history"]["status"] == "empty"
    hv_emp = home_v2_view(app, snap_empty)
    assert "実行履歴なし" in hv_emp["status_card"]["result_headline"]
    assert "確認済み成功記録なし" in hv_emp["status_card"]["result_sub1"]
    rv_emp, _ = drive_gui.result_view(app.root, app.report_root)
    assert any("実行履歴なし" in r for r in rv_emp) and any("確認済み成功記録なし" in r for r in rv_emp)

    # 2) 履歴未記録 (unrecorded: baseline.json ありだが sync-status.json なし) -> 未実行/未成功にしない
    pair1.mkdir(parents=True, exist_ok=True)
    write_json(pair1 / "baseline.json", {"drive": fp, "files": {}})
    snap_unrec = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_unrec["history"]["status"] == "unrecorded"
    hv_unrec = home_v2_view(app, snap_unrec)
    assert "履歴未記録" in hv_unrec["status_card"]["result_headline"]
    rv_unrec, _ = drive_gui.result_view(app.root, app.report_root)
    assert any("履歴未記録" in r for r in rv_unrec) and any("不明" in r for r in rv_unrec)

    # 3) 履歴取得不能 (sync-status.json 破損、unconfirmed なし) -> last_success は none でなく unknown!
    (root / "sync-status.json").write_text("{corrupt", encoding="utf-8")
    snap_unav = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_unav["history"]["status"] == "unavailable"
    assert snap_unav["last_success"]["status"] == "unknown"
    rv_unav, _ = drive_gui.result_view(app.root, app.report_root)
    assert any("履歴取得不能" in r for r in rv_unav) and any("最終成功日時  不明" in r for r in rv_unav)

    # 4) 根拠矛盾する最終成功日時（current.finished_at と last_success_at 不一致）-> 日時大小だけで採用せず unknown!
    write_json(root / "sync-status.json", {
        "current": {"run_id": "c-con", "state": "完了", "started_at": "2026-12-16 09:00",
                    "finished_at": "2026-12-16 09:10", "scopes": []},
        "last_success_at": "2026-12-16 12:00",
    })
    snap_con = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_con["last_success"]["status"] == "unknown"
    rv_con, _ = drive_gui.result_view(app.root, app.report_root, history=snap_con["history"])
    assert any("最終成功日時  不明" in r for r in rv_con)

    # 5) 未確認の今回完了結果 + 記録失敗マーカー (last_success_at=None) -> 今回完了を成功扱いせず確認済み成功記録なし
    write_json(root / "sync-status.json", {
        "current": {"run_id": "c-bad", "state": "完了", "finished_at": "2026-12-16 14:00", "scopes": []},
        "last_success_at": None,
    })
    write_json(root / "sync-status-unconfirmed.json", {
        "run_id": "c-next", "started_at": "2026-12-16 15:00", "recorded_at": "2026-12-16 15:01",
        "sync_state": "完了", "last_success_at": None,
    })
    snap_uc2 = collect_home_snapshot(app, storage_cache=observe_storage(mounts=()))
    assert snap_uc2["history"]["status"] == "unconfirmed"
    assert snap_uc2["last_success"]["status"] == "none"
    rv_uc2, _ = drive_gui.result_view(app.root, app.report_root, history=snap_uc2["history"])
    assert any("確認済み成功記録なし" in r for r in rv_uc2)


def test_ut_m01_init_failure_readonly(base: Path, rclone: Path):
    """UT-M01: app=None 初期化失敗時の読み取り専用 状態確認遷移・操作制限・解放待ち・正常系非干渉。"""
    def run_seq(app_obj, seq, *, initial_status="", unavailable_storage=False):
        views = []
        class _SeqScr:
            def __init__(self):
                self.api = Mock()
            def draw_view(self, v):
                views.append({
                    "layout": v.get("layout"),
                    "title": v.get("title"),
                    "rows": list(v.get("rows", [])),
                    "actionable": list(v.get("actionable", [])),
                    "controls": v.get("controls"),
                    "primary_btn": dict(v["primary_btn"]) if isinstance(v.get("primary_btn"), dict) else None,
                    "focus_id": v.get("_focus_id"),
                })

        scr = _SeqScr()
        state = {"i": 0, "emit": True}

        def seq_poll(ev):
            if state["emit"] and state["i"] < len(seq):
                k, code, rep = seq[state["i"]]
                state["i"] += 1
                state["emit"] = False
                ev._obj.kind = k
                if k in (drive_gui.CONTROLLER_DOWN, drive_gui.CONTROLLER_UP):
                    ev._obj.controller.button = code
                else:
                    ev._obj.key.scancode = code
                    ev._obj.key.repeat = rep
                return True
            state["emit"] = True
            return False

        scr.api.SDL_PollEvent.side_effect = seq_poll
        obs_patch = patch(
            "home_status.observe_storage",
            return_value={
                "items": [{"label": "SD1", "status": "unavailable", "text": "確認不能", "ratio": None, "low": False}],
                "low_labels": [],
                "any_unavailable": True,
            },
        )
        if unavailable_storage:
            with obs_patch, patch("drive_gui.sleep"):
                run_gui(scr, app_obj, initial_status=initial_status)
        else:
            with patch("drive_gui.sleep"):
                run_gui(scr, app_obj, initial_status=initial_status)
        return views

    init_err = "管理フォルダーの権限を 700 にしてください"
    # 1〜6: app=None ホーム -> A(状態を確認) -> status-detail -> 初期化失敗理由表示・非遷移・解放待ち・B復帰・終了
    views_fail = run_seq(
        None,
        [
            (drive_gui.CONTROLLER_DOWN, 0, 0),   # Home(home.primary=状態を確認) A down -> status-detail
            (drive_gui.CONTROLLER_DOWN, 0, 0),   # A未解放 repeat相当 -> 無視され非遷移
            (drive_gui.CONTROLLER_UP, 0, 0),     # A release
            (drive_gui.CONTROLLER_DOWN, 0, 0),   # status-detail上でA押下 -> 読み取り専用のため遷移しない
            (drive_gui.CONTROLLER_UP, 0, 0),     # A release
            (drive_gui.CONTROLLER_DOWN, 2, 0),   # status-detail上でX(details)押下 -> 変更・遷移しない
            (drive_gui.CONTROLLER_UP, 2, 0),     # X release
            (drive_gui.KEY_DOWN, 81, 0),         # status-detail内 ↓ スクロール
            (drive_gui.KEY_UP, 81, 0),
            (drive_gui.KEY_DOWN, 5, 0),          # status-detail B down -> Home復帰 + arm_release("back")
            (drive_gui.KEY_DOWN, 5, 0),          # B未解放 repeat相当 -> Home即終了しない!
            (drive_gui.KEY_UP, 5, 0),            # B release
            (drive_gui.KEY_DOWN, 82, 0),         # Home ↑ -> home.notice (! 状態詳細)
            (drive_gui.KEY_UP, 82, 0),
            (drive_gui.CONTROLLER_DOWN, 0, 0),   # home.notice A -> status-detail へ遷移可能
            (drive_gui.CONTROLLER_UP, 0, 0),
            (drive_gui.CONTROLLER_DOWN, 1, 0),   # B -> Home復帰 (home.notice にフォーカス復帰)
            (drive_gui.CONTROLLER_UP, 1, 0),
            (drive_gui.KEY_DOWN, 5, 0),          # 解放後の B -> 正常終了
            (drive_gui.KEY_UP, 5, 0),
        ],
        initial_status=init_err,
        unavailable_storage=True,
    )
    assert views_fail[0]["layout"] == "home-v2"
    assert views_fail[0]["primary_btn"]["label"] == "状態を確認"
    assert views_fail[0]["primary_btn"]["target"] == "status-detail"
    detail_views = [v for v in views_fail if v["title"] == "状態確認"]
    assert len(detail_views) >= 2, views_fail
    assert any(init_err in row for row in detail_views[0]["rows"]), detail_views[0]["rows"]
    # storage unavailable でも app=None 時は storage 等へ遷移する actionable 行を作らない（完全読み取り専用）
    assert all(not any(v["actionable"]) for v in detail_views), detail_views
    assert all(v["controls"] == "↑↓ スクロール   B 戻る" for v in detail_views), detail_views
    # 許可されていない画面へ一切遷移していないこと
    allowed_titles = {"試験用メニュー", "状態確認"}
    assert all(v["title"] in allowed_titles for v in views_fail), [v["title"] for v in views_fail]
    # B長押し（status-detail -> Home）で即アプリ終了せず、Home が再描画された後に解放後 B で終了すること
    title_seq = [v["title"] for v in views_fail]
    assert title_seq.count("試験用メニュー") >= 3 and title_seq[-1] == "試験用メニュー", title_seq
    assert views_fail[-1]["focus_id"] == "home.notice", views_fail[-1]

    # 7: 正常 App 時は従来どおり A 操作（同期確認遷移・status-detail から actionable 行への遷移）が維持されること
    _, root_ok, normal_app = make_isolated_app(base / "iso-utm01-ok", rclone, production=True, name="utm01-ok")
    views_ok_ready = run_seq(
        normal_app,
        [
            (drive_gui.CONTROLLER_DOWN, 0, 0),   # Home(同期開始) -> confirm
            (drive_gui.CONTROLLER_UP, 0, 0),
            (drive_gui.CONTROLLER_DOWN, 1, 0),   # B -> Home
            (drive_gui.CONTROLLER_UP, 1, 0),
            (drive_gui.KEY_DOWN, 5, 0),          # B -> exit
        ],
    )
    ready_titles = [v["title"] for v in views_ok_ready]
    assert "ゲーム終了と同期対象を確認してください" in ready_titles and ready_titles[-1] == "メニュー", ready_titles

    (root_ok / "rclone.conf").unlink()
    views_ok_notice = run_seq(
        normal_app,
        [
            (drive_gui.KEY_DOWN, 82, 0),         # ↑ -> home.notice (! 状態詳細)
            (drive_gui.KEY_UP, 82, 0),
            (drive_gui.CONTROLLER_DOWN, 0, 0),   # A -> status-detail (actionable 行あり)
            (drive_gui.CONTROLLER_UP, 0, 0),
            (drive_gui.KEY_DOWN, 81, 0),         # ↓ 1 (details)
            (drive_gui.KEY_UP, 81, 0),
            (drive_gui.KEY_DOWN, 81, 0),         # ↓ 2 (→ 認証設定を開く)
            (drive_gui.KEY_UP, 81, 0),
            (drive_gui.CONTROLLER_DOWN, 0, 0),   # A -> account (Google Drive)
            (drive_gui.CONTROLLER_UP, 0, 0),
            (drive_gui.CONTROLLER_DOWN, 1, 0),   # B -> status-detail
            (drive_gui.CONTROLLER_UP, 1, 0),
            (drive_gui.CONTROLLER_DOWN, 1, 0),   # B -> Home
            (drive_gui.CONTROLLER_UP, 1, 0),
            (drive_gui.KEY_DOWN, 5, 0),          # B -> exit
        ],
    )
    notice_titles = [v["title"] for v in views_ok_notice]
    assert "状態確認" in notice_titles and "アカウント設定" in notice_titles, notice_titles
    ok_detail = next(v for v in views_ok_notice if v["title"] == "状態確認")
    assert any(ok_detail["actionable"]) and ok_detail["controls"] == "↑↓ 選択   A 対応画面へ   B 戻る"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", type=Path, required=True)
    args = parser.parse_args()
    rclone = args.rclone.resolve(strict=True)
    with TemporaryDirectory(prefix="hs-", ignore_cleanup_errors=True) as tmp:
        base = Path(tmp)
        test_readonly_and_notices(base, rclone)
        test_lock_lk01_to_lk12(base, rclone)
        test_tm03_profile_mismatch_and_guards(base, rclone)
        test_history_receipts_storage_and_ui_ops(base, rclone)
        test_imp_m01_m03_recover_and_independence(base, rclone)
        test_imp_m02_and_minor01_strict_paths_and_proclocks(base, rclone)
        test_imp_m04_m05_m06_m07_and_minors(base, rclone)
        test_r1_remaining_majors(base, rclone)
        test_ut_m01_init_failure_readonly(base, rclone)
    print("PASS UI v2 Phase 1 技術契約（読み取り専用・LK01-12・T-M01〜03・IMP-M01〜07/R1/m01〜03）")


if __name__ == "__main__":
    main()
