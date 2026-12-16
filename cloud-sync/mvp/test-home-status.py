"""UI v2 Phase 1（home_status / UI-V2-PHASE1-TECH-CONTRACT / T-M01〜03 / UX-M02 / UX-M06）総合検証試験。"""
import argparse
import ctypes as c
import hashlib
import json
import os
from pathlib import Path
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
    print("PASS UI v2 Phase 1 技術契約（読み取り専用・LK01-12・T-M01〜03・遷移/解放待ち）")


if __name__ == "__main__":
    main()
