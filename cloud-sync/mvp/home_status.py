"""UI v2 Phase 1 ホーム画面・状態確認向けの読み取り専用状態観測レイヤー。

このモジュールは表示・導線判定のための軽量な読み取り専用スナップショットのみを提供し、
ファイル生成・更新・削除・recover・authenticate・rclone 実行・flock 試行は一切行わない。
"""
import configparser
import json
import os
from pathlib import Path
import re
import shutil
import stat
import time

from drive_sync import (
    STATUS_FILE,
    STATUS_UNCONFIRMED_FILE,
    _pid_running,
    classify_scope_outcome,
    destination_state,
    normalize_run_record,
)
from local_bisync import assert_plain, plain_chain

TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_AUTH_BYTES = 65536

NOTICE_ORDER = (
    "P_PROFILE_MISMATCH",
    "P_PROFILE_UNAVAILABLE",
    "P_ROOT_UNAVAILABLE",
    "P_EXTERNAL_ACTIVE",
    "P_EXTERNAL_OCCUPIED",
    "P_EXTERNAL_STALE",
    "P_EXTERNAL_UNKNOWN",
    "P_AUTH_RECOVERY_CANDIDATE",
    "P_PENDING_INCOMPLETE",
    "P_PENDING_UNAVAILABLE",
    "P_APPLY_INTERRUPTED",
    "P_APPLY_UNAVAILABLE",
    "S_AUTH_INVALID",
    "S_AUTH_MISSING",
    "S_DEST_MISSING",
    "S_NO_TARGETS",
    "U_RECEIPTS",
    "U_HISTORY",
    "U_UNCONFIRMED",
    "U_STORAGE",
    "H_LAST_FAILED",
    "H_LAST_STOPPED",
    "H_CONN_FAILED",
    "W_STORAGE_LOW",
    "I_RECEIPTS_WAIT",
)


def _safe_app_device(app):
    profile = getattr(app, "profile", None)
    if isinstance(profile, dict) and isinstance(profile.get("device"), str) and profile["device"]:
        return profile["device"]
    return getattr(app, "device", None)


def _safe_app_is_legacy(app):
    profile = getattr(app, "profile", None)
    if not isinstance(profile, dict):
        return True
    partition = profile.get("state_partition")
    return not partition or partition == profile.get("legacy_destination")


def _safe_state_root(app):
    if hasattr(app, "state_root"):
        return app.state_root
    root = getattr(app, "root", None)
    profile = getattr(app, "profile", None)
    if not isinstance(root, Path) or not isinstance(profile, dict):
        return None
    if _safe_app_is_legacy(app):
        dev = _safe_app_device(app)
        return (root / dev) if dev else None
    part = profile.get("state_partition")
    return destination_state(root, part) if isinstance(part, str) and part else None


def _safe_report_root(app):
    if hasattr(app, "report_root"):
        return app.report_root
    root = getattr(app, "root", None)
    if not isinstance(root, Path):
        return None
    return root if _safe_app_is_legacy(app) else _safe_state_root(app)


def observe_json_file(path, *, expect_type=dict, plain_root=None):
    """JSON ファイルを読み取り専用で厳密観測し、(state, data, error) を返す。"""
    anchor = plain_root if isinstance(plain_root, Path) else Path(path.anchor)
    try:
        plain_chain(anchor, path.parent)
    except FileNotFoundError:
        return "absent", None, None
    except (OSError, ValueError) as exc:
        return "unavailable", None, str(exc)
    try:
        if not os.path.lexists(path):
            return "absent", None, None
        info = assert_plain(path)
        if not stat.S_ISREG(info.st_mode):
            return "unavailable", None, "通常ファイルではありません"
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except FileNotFoundError:
        return "absent", None, None
    except (OSError, ValueError, UnicodeError) as exc:
        return "unavailable", None, str(exc)
    if expect_type is not None and not isinstance(data, expect_type):
        return "unavailable", None, "JSON 形式が不正です"
    return "present", data, None


def _valid_timestamp(value):
    return isinstance(value, str) and bool(TIMESTAMP_RE.fullmatch(value))


def format_short_time(value):
    if _valid_timestamp(value):
        return value[5:].replace("-", "/")
    if isinstance(value, str) and value:
        return value
    return "—"


def format_duration(seconds):
    if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds >= 0:
        total = int(round(seconds))
        mins, secs = divmod(total, 60)
        hours, mins = divmod(mins, 60)
        if hours:
            return f"{hours:02d}:{mins:02d}:{secs:02d}"
        return f"{mins:02d}:{secs:02d}"
    return "—"


def _probe_proc_flock(stat_info, proc_locks_path=Path("/proc/locks")):
    """Linux /proc/locks を読み取り専用で参照し、対象 inode への flock 保持を補助観測する。

    戻り値: "held" / "not_held" / "unknown"
    取得不能時は決して非保持 ("not_held") と断定しない。
    """
    if os.name != "posix" or not hasattr(os, "major") or not hasattr(os, "minor"):
        return "unknown"
    try:
        text = proc_locks_path.read_text(encoding="ascii", errors="replace")
    except OSError:
        return "unknown"
    target_maj = os.major(stat_info.st_dev)
    target_min = os.minor(stat_info.st_dev)
    target_ino = stat_info.st_ino
    parsed_any = False
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return "not_held"
    for line in lines:
        parts = line.split()
        # 典型形式: "1: FLOCK  ADVISORY  WRITE 12345 08:01:987654 0 EOF"
        if len(parts) < 6 or ":" not in parts[0]:
            continue
        parsed_any = True
        kind = parts[1]
        if kind != "FLOCK":
            continue
        dev_ino = None
        for token in parts[4:]:
            if token.count(":") == 2:
                dev_ino = token
                break
        if dev_ino is None:
            continue
        maj_s, min_s, ino_s = dev_ino.split(":")
        try:
            maj = int(maj_s, 16)
            minor = int(min_s, 16)
            ino = int(ino_s, 10)
        except ValueError:
            continue
        if (maj, minor, ino) == (target_maj, target_min, target_ino):
            return "held"
    return "not_held" if parsed_any else "unknown"


def _auth_guard_attrs_ok(info):
    if not stat.S_ISREG(info.st_mode) or info.st_size != 0:
        return False
    if os.name == "posix":
        return info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o600
    return True


def observe_lock_state(root, *, local_activity=None, proc_locks_path=Path("/proc/locks")):
    """T-M01/T-M02 および LK-01〜12 に従い、GUI 自身の処理と外部排他観測を独立に評価する。

    flock() 試行・ロック作成・回収は一切行わない。
    """
    self_state = local_activity if local_activity in ("sync", "modal") else "idle"
    base = {
        "self_state": self_state,
        "external_state": "idle",
        "holding_unknown": False,
        "auth_recovery_candidate": False,
        "same_inode": False,
        "kind_known": self_state != "idle",
        "detail": "",
    }
    if not isinstance(root, Path):
        return {**base, "external_state": "unknown", "detail": "管理フォルダーを確認できません"}
    try:
        plain_chain(Path(root.anchor), root)
        root_info = assert_plain(root)
        if not stat.S_ISDIR(root_info.st_mode):
            return {**base, "external_state": "unknown", "detail": "管理フォルダーが不正です"}
    except (OSError, ValueError) as exc:
        return {**base, "external_state": "unknown", "detail": f"管理フォルダーを確認できません ({exc})"}

    sync_lock = root / "sync.lock"
    auth_lock = root / ".auth.lock"
    sync_exists = os.path.lexists(sync_lock)
    auth_exists = os.path.lexists(auth_lock)

    auth_info = None
    if auth_exists:
        try:
            auth_info = assert_plain(auth_lock)
            if not _auth_guard_attrs_ok(auth_info):
                return {**base, "external_state": "unknown", "detail": ".auth.lock の形式または権限が不正です"}
        except (OSError, ValueError) as exc:
            return {**base, "external_state": "unknown", "detail": f".auth.lock を確認できません ({exc})"}

    sync_info = None
    if sync_exists:
        try:
            sync_info = assert_plain(sync_lock)
            if not stat.S_ISREG(sync_info.st_mode):
                return {**base, "external_state": "unknown", "detail": "sync.lock が通常ファイルではありません"}
        except (OSError, ValueError) as exc:
            return {**base, "external_state": "unknown", "detail": f"sync.lock を確認できません ({exc})"}

    # ケース1・2: sync.lock 不在
    if not sync_exists:
        if not auth_exists:
            return base
        # .auth.lock 単独存在: 正常状態か取得途中を確認
        if os.name == "posix" and auth_info.st_nlink != 1:
            return {**base, "external_state": "unknown", "detail": ".auth.lock のリンク数が不正です"}
        flock_state = _probe_proc_flock(auth_info, proc_locks_path)
        if flock_state == "held":
            if self_state == "modal":
                return base
            return {**base, "external_state": "active", "detail": "認証処理が開始途中の可能性があります"}
        if flock_state == "unknown":
            return {**base, "external_state": "idle", "holding_unknown": True}
        return base

    # ケース3: sync.lock 存在、.auth.lock との同一 inode 関係を確認
    if auth_exists and auth_info is not None and sync_info is not None:
        try:
            same_inode = os.path.samestat(auth_info, sync_info)
        except OSError:
            same_inode = False
        if same_inode:
            nlink_ok = (auth_info.st_nlink == 2) if os.name == "posix" else True
            if not nlink_ok or sync_info.st_size != 0:
                return {**base, "external_state": "unknown", "same_inode": True,
                        "detail": "認証ロックのリンク構造が不正です"}
            flock_state = _probe_proc_flock(auth_info, proc_locks_path)
            if self_state == "modal":
                # GUI 自身の auth_transaction が実行中
                return {**base, "same_inode": True}
            if flock_state == "held":
                return {**base, "external_state": "active", "same_inode": True,
                        "detail": "外部で認証設定の変更処理が実行中です"}
            if flock_state == "not_held":
                return {
                    **base,
                    "external_state": "stale",
                    "same_inode": True,
                    "auth_recovery_candidate": True,
                    "detail": "前回の認証変更処理が中断した残存ロックの可能性があります",
                }
            return {
                **base,
                "external_state": "occupied",
                "holding_unknown": True,
                "same_inode": True,
                "auth_recovery_candidate": True,
                "detail": "認証変更ロックが残存している可能性があります（保持状態未確認）",
            }

    # ケース4: 通常の sync.lock（PID ベースまたは空ロック）
    try:
        raw_text = sync_lock.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError) as exc:
        return {**base, "external_state": "unknown", "detail": f"sync.lock を読み取れません ({exc})"}

    if not raw_text:
        if self_state == "modal":
            return base
        return {**base, "external_state": "occupied", "detail": "sync.lock が空のまま残っています（取得中の可能性）"}

    try:
        pid = int(raw_text)
    except ValueError:
        return {**base, "external_state": "occupied", "detail": "sync.lock の PID 形式を確認できません"}

    if pid <= 0:
        return {**base, "external_state": "occupied", "detail": "sync.lock の PID が不正です"}

    if pid == os.getpid() and self_state in ("sync", "modal"):
        # GUI 自身が現在生成した排他ロック
        return base

    if _pid_running(pid):
        return {**base, "external_state": "active", "detail": f"別プロセス（PID {pid}）が実行中です"}
    return {**base, "external_state": "stale", "detail": f"終了済みプロセス（PID {pid}）のロックが残っています"}


def check_profile_consistency(app, *, sticky_mismatch=False, own_busy=False):
    """T-M03: メモリ上の app.profile とディスク上の profile.json の整合性を確認する。"""
    if sticky_mismatch:
        return {"status": "mismatch", "sticky": True, "reason": "起動後に設定が外部変更されました。アプリを開き直してください"}
    if app is None:
        return {"status": "unavailable", "sticky": False, "reason": "設定を読み込めません"}
    root = getattr(app, "root", None)
    if not isinstance(root, Path):
        return {"status": "unavailable", "sticky": False, "reason": "管理フォルダーを確認できません"}
    profile_path = root / "profile.json"
    state, disk_data, err = observe_json_file(profile_path, expect_type=dict, plain_root=Path(root.anchor))
    if state != "present":
        reason = "profile.json が見つかりません" if state == "absent" else f"profile.json を読み取れません ({err})"
        return {"status": "unavailable", "sticky": False, "reason": reason}
    mem_profile = getattr(app, "profile", None)
    if disk_data == mem_profile:
        return {"status": "consistent", "sticky": False, "disk_profile": disk_data, "reason": ""}
    if own_busy:
        return {"status": "updating", "sticky": False, "reason": "処理中の設定更新が完了するまで待機してください"}
    return {
        "status": "mismatch",
        "sticky": True,
        "reason": "設定ファイルが外部で変更されました。アプリを開き直してください",
    }


def _observe_pending(root, app, consistency_status):
    """pending.json（同期未完了）と pickles-apply.json（反映中断）を区別して観測する。"""
    if not isinstance(root, Path):
        return {"sync_pending": "unavailable", "apply_interrupted": "unavailable", "apply_scopes": []}
    sync_pending, _, p_err = observe_json_file(root / "pending.json", expect_type=dict, plain_root=Path(root.anchor))
    apply_status = "absent"
    apply_scopes = []
    if consistency_status != "consistent":
        return {
            "sync_pending": sync_pending,
            "sync_error": p_err,
            "apply_interrupted": "unavailable",
            "apply_scopes": [],
        }
    state_root = _safe_state_root(app)
    if state_root is None:
        return {"sync_pending": sync_pending, "sync_error": p_err, "apply_interrupted": "absent", "apply_scopes": []}
    try:
        if os.path.lexists(state_root):
            plain_chain(root, state_root)
            if not stat.S_ISDIR(assert_plain(state_root).st_mode):
                return {"sync_pending": sync_pending, "sync_error": p_err, "apply_interrupted": "unavailable", "apply_scopes": []}
    except (OSError, ValueError):
        return {"sync_pending": sync_pending, "sync_error": p_err, "apply_interrupted": "unavailable", "apply_scopes": []}

    for scope in getattr(app, "scopes", ()):
        if scope.get("format") != "pickles":
            continue
        pair = state_root / scope["id"]
        apply_file = pair / "pickles-apply.json"
        if not os.path.lexists(pair):
            continue
        try:
            plain_chain(root, pair)
            if not stat.S_ISDIR(assert_plain(pair).st_mode):
                apply_status = "unavailable"
                break
        except (OSError, ValueError):
            apply_status = "unavailable"
            break
        st, _, _ = observe_json_file(apply_file, expect_type=dict, plain_root=root)
        if st == "unavailable":
            apply_status = "unavailable"
            break
        if st == "present":
            apply_status = "present"
            apply_scopes.append(scope.get("label", scope["id"]))
    return {
        "sync_pending": sync_pending,
        "sync_error": p_err,
        "apply_interrupted": apply_status,
        "apply_scopes": apply_scopes,
    }


def _receipt_category(app, scope):
    remote = scope.get("remote", "")
    parts = remote.removeprefix("Gaming/").split("/")
    return parts[0] if parts else ""


def observe_receipts(app, consistency_status):
    """P1-T03/TG-04: 全 Pickles 範囲（OFF 含む）の受信待ちを読み取り専用で厳密観測する。"""
    if app is None or consistency_status != "consistent":
        return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                "items": [], "error": "設定が未確認のため反映待ちを取得できません"}
    root = getattr(app, "root", None)
    state_root = _safe_state_root(app)
    scopes = getattr(app, "scopes", None)
    if not isinstance(root, Path) or not isinstance(scopes, list):
        return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                "items": [], "error": "設定が不正なため反映待ちを確認できません"}
    pickles_scopes = [s for s in scopes if s.get("format") == "pickles"]
    if not pickles_scopes:
        return {"status": "available", "count": 0, "save_count": 0, "state_count": 0, "items": [], "error": ""}
    if not isinstance(state_root, Path):
        return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                "items": [], "error": "状態保存領域を確認できません"}

    profile = getattr(app, "profile", {}) if isinstance(getattr(app, "profile", None), dict) else {}
    partition = profile.get("state_partition") or profile.get("legacy_destination") or "local-lab"
    synced_map = profile.get("synced_scopes") if isinstance(profile.get("synced_scopes"), dict) else {}
    synced_set = set(synced_map.get(partition, ())) if isinstance(synced_map.get(partition), list) else set()

    if not os.path.lexists(state_root):
        if any(s["id"] in synced_set for s in pickles_scopes):
            return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                    "items": [], "error": "同期履歴のある状態領域が見つかりません"}
        return {"status": "available", "count": 0, "save_count": 0, "state_count": 0, "items": [], "error": ""}
    try:
        plain_chain(root, state_root)
        if not stat.S_ISDIR(assert_plain(state_root).st_mode):
            return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                    "items": [], "error": "状態領域がフォルダーではありません"}
    except (OSError, ValueError) as exc:
        return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                "items": [], "error": f"状態領域を確認できません ({exc})"}

    items = []
    save_n = 0
    state_n = 0
    for scope in pickles_scopes:
        pair = state_root / scope["id"]
        if not os.path.lexists(pair):
            if scope["id"] in synced_set:
                return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                        "items": [], "error": f"同期済み範囲 {scope.get('label', scope['id'])} の状態が見つかりません"}
            continue
        try:
            plain_chain(root, pair)
            if not stat.S_ISDIR(assert_plain(pair).st_mode):
                return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                        "items": [], "error": f"{scope.get('label', scope['id'])} の状態フォルダーが不正です"}
        except (OSError, ValueError) as exc:
            return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                    "items": [], "error": f"{scope.get('label', scope['id'])} の状態を確認できません ({exc})"}
        receipt_path = pair / "pickles-received.json"
        st, data, err = observe_json_file(receipt_path, expect_type=dict, plain_root=root)
        if st == "unavailable":
            return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                    "items": [], "error": f"反映待ち情報（{scope.get('label', scope['id'])}）が破損または読取不能です"}
        if st == "present":
            sha = data.get("sha256")
            drv = data.get("drive")
            if not (isinstance(sha, str) and SHA256_HEX_RE.fullmatch(sha) and isinstance(drv, str) and bool(drv)):
                return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                        "items": [], "error": f"反映待ち記録（{scope.get('label', scope['id'])}）の照合形式が不正です"}
            items.append((scope, data))
            cat = _receipt_category(app, scope)
            if cat == "states":
                state_n += 1
            else:
                save_n += 1
    return {
        "status": "available",
        "count": len(items),
        "save_count": save_n,
        "state_count": state_n,
        "items": items,
        "error": "",
    }


def _has_prior_sync_evidence(app, report_root, state_root):
    root = getattr(app, "root", None)
    profile = getattr(app, "profile", {}) if isinstance(getattr(app, "profile", None), dict) else {}
    partition = profile.get("state_partition") or profile.get("legacy_destination")
    synced = profile.get("synced_scopes")
    if isinstance(synced, dict) and isinstance(partition, str) and synced.get(partition):
        return True
    if isinstance(report_root, Path) and os.path.lexists(report_root / "result.json"):
        return True
    if isinstance(root, Path) and os.path.lexists(root / "pending.json"):
        return True
    if isinstance(state_root, Path) and os.path.isdir(state_root):
        for scope in getattr(app, "scopes", ()):
            if os.path.lexists(state_root / scope["id"] / "baseline.json"):
                return True
    return False


def _select_last_success(status_data, cur, prev, unconfirmed_data, is_unconfirmed):
    """T-m01: 同一端点・妥当日時・確認済み条件を満たす最終成功日時を選択する。"""
    candidates = []
    had_invalid_field = False

    raw_top = status_data.get("last_success_at") if isinstance(status_data, dict) else None
    if raw_top is not None:
        if _valid_timestamp(raw_top):
            candidates.append(("status_last_success", raw_top))
        else:
            had_invalid_field = True

    if not is_unconfirmed and isinstance(cur, dict) and cur.get("state") == "完了":
        fin = cur.get("finished_at")
        if _valid_timestamp(fin):
            candidates.append(("current", fin))
        elif fin is not None:
            had_invalid_field = True

    if isinstance(prev, dict) and prev.get("state") == "完了":
        fin = prev.get("finished_at")
        if _valid_timestamp(fin):
            candidates.append(("previous", fin))
        elif fin is not None:
            had_invalid_field = True

    if isinstance(unconfirmed_data, dict):
        preserved = unconfirmed_data.get("last_success_at")
        if preserved is not None:
            if _valid_timestamp(preserved):
                candidates.append(("unconfirmed_preserved", preserved))
            else:
                had_invalid_field = True

    if not candidates:
        if had_invalid_field:
            return {"status": "unknown", "at": None, "source": "invalid_timestamp"}
        return {"status": "none", "at": None, "source": "no_record"}

    # 最新の日時を採用（YYYY-MM-DD HH:MM 形式の辞書順一致）。未確認マーカー値と矛盾しない確認済み最新を優先
    distinct = sorted({val for _, val in candidates})
    chosen = distinct[-1]
    return {"status": "confirmed", "at": chosen, "source": "contradicted_resolved" if len(distinct) > 1 else "consistent"}


def observe_history(app, consistency_status, *, sync_active=False, status_failed=False):
    """P1-T04/TG-03: 同期履歴・未確認マーカー・最終成功日時を読み取り専用で観測する。"""
    empty_result = {
        "status": "unavailable",
        "current": None,
        "previous": None,
        "last_success": {"status": "unknown", "at": None, "source": "unavailable"},
        "abnormal_ended": False,
        "unconfirmed_stamp": None,
        "error": "",
    }
    if app is None or consistency_status != "consistent":
        return {**empty_result, "error": "設定が未確認のため履歴を取得できません"}
    root = getattr(app, "root", None)
    report_root = _safe_report_root(app)
    state_root = _safe_state_root(app)
    if not isinstance(root, Path) or not isinstance(report_root, Path):
        return {**empty_result, "error": "履歴保存領域を確認できません"}

    pending_exists = os.path.lexists(root / "pending.json")
    if os.path.lexists(report_root):
        try:
            plain_chain(root, report_root)
            if not stat.S_ISDIR(assert_plain(report_root).st_mode):
                return {**empty_result, "error": "履歴保存領域がフォルダーではありません"}
        except (OSError, ValueError) as exc:
            return {**empty_result, "error": f"履歴保存領域を確認できません ({exc})"}

    unconf_st, unconf_data, unconf_err = observe_json_file(
        report_root / STATUS_UNCONFIRMED_FILE, expect_type=dict, plain_root=root,
    )
    is_unconfirmed = (not sync_active) and (unconf_st != "absent" or bool(status_failed))
    unconf_stamp = None
    if isinstance(unconf_data, dict):
        unconf_stamp = unconf_data.get("recorded_at") or unconf_data.get("started_at")

    st_state, st_data, st_err = observe_json_file(
        report_root / STATUS_FILE, expect_type=dict, plain_root=root,
    )
    if st_state == "unavailable":
        last_succ = _select_last_success(None, None, None, unconf_data, True)
        return {
            "status": "unconfirmed" if is_unconfirmed else "unavailable",
            "current": None,
            "previous": None,
            "last_success": last_succ,
            "abnormal_ended": False,
            "unconfirmed_stamp": unconf_stamp,
            "error": st_err or unconf_err or "sync-status.json を読み取れません",
        }
    if st_state == "absent":
        has_evidence = _has_prior_sync_evidence(app, report_root, state_root)
        if is_unconfirmed:
            return {
                "status": "unconfirmed",
                "current": None,
                "previous": None,
                "last_success": _select_last_success(None, None, None, unconf_data, True),
                "abnormal_ended": False,
                "unconfirmed_stamp": unconf_stamp,
                "error": "状態記録に失敗しました",
            }
        return {
            "status": "unrecorded" if has_evidence else "empty",
            "current": None,
            "previous": None,
            "last_success": {"status": "none", "at": None, "source": "no_history"},
            "abnormal_ended": False,
            "unconfirmed_stamp": None,
            "error": "",
        }

    raw_cur = st_data.get("current")
    raw_prev = st_data.get("previous")
    if raw_cur is not None and not isinstance(raw_cur, dict):
        return {**empty_result, "error": "最新履歴（current）の形式が不正です"}
    if raw_prev is not None and not isinstance(raw_prev, dict):
        return {**empty_result, "error": "前回履歴（previous）の形式が不正です"}

    was_abnormal = bool(isinstance(raw_cur, dict) and raw_cur.get("state") == "同期中" and not sync_active)
    cur = normalize_run_record(raw_cur, sync_active, pending_exists) if isinstance(raw_cur, dict) else None
    prev = normalize_run_record(raw_prev, False, pending_exists) if isinstance(raw_prev, dict) else None
    last_succ = _select_last_success(st_data, cur, prev, unconf_data, is_unconfirmed)

    if is_unconfirmed:
        return {
            "status": "unconfirmed",
            "current": cur,
            "previous": prev,
            "last_success": last_succ,
            "abnormal_ended": was_abnormal,
            "unconfirmed_stamp": unconf_stamp,
            "error": "sync-status.json の更新に失敗したため最新結果を確定できません",
        }
    if cur is None:
        has_evidence = _has_prior_sync_evidence(app, report_root, state_root)
        return {
            "status": "unrecorded" if has_evidence else "empty",
            "current": None,
            "previous": prev,
            "last_success": last_succ,
            "abnormal_ended": False,
            "unconfirmed_stamp": None,
            "error": "",
        }
    return {
        "status": "available",
        "current": cur,
        "previous": prev,
        "last_success": last_succ,
        "abnormal_ended": was_abnormal,
        "unconfirmed_stamp": None,
        "error": "",
    }


def observe_authentication(app):
    """認証設定の存在と形式のみを読み取り専用で確認する（秘密値は一切保持・表示しない）。"""
    if app is None:
        return {"status": "unavailable", "label": "認証：取得不能", "error": "アプリ設定を取得できません"}
    if getattr(app, "lab", None) is not None:
        return {"status": "lab", "label": "認証：ローカル試験", "error": ""}
    root = getattr(app, "root", None)
    if not isinstance(root, Path):
        return {"status": "unavailable", "label": "認証：取得不能", "error": "管理フォルダーを確認できません"}
    conf = root / "rclone.conf"
    try:
        plain_chain(Path(root.anchor), conf.parent)
        if not os.path.lexists(conf):
            return {"status": "missing", "label": "認証：未設定", "error": "Google Drive の認証設定がありません"}
        info = assert_plain(conf)
        if not stat.S_ISREG(info.st_mode) or not (0 < info.st_size <= MAX_AUTH_BYTES):
            return {"status": "unavailable", "label": "認証：形式不正", "error": "認証ファイル形式またはサイズを確認してください"}
        if os.name == "posix" and (info.st_mode & 0o077 != 0 or info.st_uid != os.geteuid()):
            return {"status": "unavailable", "label": "認証：権限不正", "error": "認証ファイルの所有者・権限 600 を確認してください"}
        text = conf.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"status": "missing", "label": "認証：未設定", "error": "Google Drive の認証設定がありません"}
    except (OSError, ValueError, UnicodeError) as exc:
        return {"status": "unavailable", "label": "認証：取得不能", "error": f"認証ファイルを確認できません ({exc})"}

    cfg = configparser.ConfigParser(interpolation=None)
    try:
        cfg.read_string(text)
    except configparser.Error:
        return {"status": "unavailable", "label": "認証：形式不正", "error": "rclone.conf の構文を確認してください"}
    keys = {"type", "scope", "client_id", "client_secret", "token"}
    if (cfg.sections() != ["drive"] or cfg.defaults()
            or not (keys <= cfg["drive"].keys())
            or cfg["drive"].get("type") != "drive"
            or cfg["drive"].get("scope") != "drive"
            or not all(cfg["drive"].get(k) for k in keys)):
        return {"status": "unavailable", "label": "認証：設定不正", "error": "Google Drive 認証項目が不足しています"}
    return {"status": "configured", "label": "認証設定済み", "error": ""}


def observe_destination(app, consistency_status, connection_diag=None):
    """ローカルで確認できる範囲で同期先名・ID末尾を決定する。推測しない。"""
    if app is None or consistency_status != "consistent":
        return {"status": "unavailable", "display": "設定を確認できません", "id_present": False}
    if getattr(app, "lab", None) is not None:
        return {"status": "lab", "display": "ローカル試験", "id_present": True}
    profile = getattr(app, "profile", {})
    root_id = profile.get("production_root_id") if isinstance(profile, dict) else None
    is_prod = getattr(app, "production", False)
    if not isinstance(root_id, str) or not root_id:
        if is_prod:
            return {"status": "missing", "display": "同期先 未設定", "id_present": False}
        return {"status": "lab", "display": "試験環境", "id_present": True}
    # 同一端点の明示的接続診断結果にフォルダ名が含まれている場合のみ名称を優先表示
    if (isinstance(connection_diag, dict)
            and connection_diag.get("status") == "ok"
            and connection_diag.get("root_id") == root_id
            and isinstance(connection_diag.get("folder_name"), str)
            and connection_diag["folder_name"]):
        return {"status": "configured", "display": connection_diag["folder_name"], "id_present": True}
    return {"status": "configured", "display": f"ID …{root_id[-8:]}", "id_present": True}


def observe_connection(app, consistency_status, connection_diag=None):
    """メモリ上の一時的な接続診断結果を検証して返す。Wi-Fi OFF や過去同期失敗と混同しない。"""
    if getattr(app, "lab", None) is not None:
        return {"status": "lab", "label": "ローカル試験環境（Drive 接続不要）"}
    if consistency_status != "consistent":
        return {"status": "unverified", "label": "接続未確認"}
    profile = getattr(app, "profile", {}) if isinstance(getattr(app, "profile", None), dict) else {}
    cur_root_id = profile.get("production_root_id")
    if not isinstance(connection_diag, dict) or connection_diag.get("root_id") != cur_root_id:
        return {"status": "unverified", "label": "接続未確認"}
    st = connection_diag.get("status")
    stamp = connection_diag.get("checked_at")
    if st == "ok":
        return {"status": "ok", "label": f"接続確認済み ({format_short_time(stamp)})" if stamp else "接続確認済み"}
    if st == "failed":
        return {"status": "failed", "label": "前回の接続診断：失敗"}
    return {"status": "unverified", "label": "接続未確認"}


def observe_targets(app, consistency_status):
    """DB-03/P1-T06: 機種数・3 統合種別の有効状態を読み取り専用で集計する（重複集計なし）。"""
    if app is None or consistency_status != "consistent":
        return {
            "status": "unavailable",
            "active_systems": None,
            "total_systems": None,
            "enabled_count": None,
            "categories": {},
        }
    scopes = getattr(app, "scopes", None)
    if not isinstance(scopes, list):
        return {
            "status": "unavailable",
            "active_systems": None,
            "total_systems": None,
            "enabled_count": None,
            "categories": {},
        }
    from drive_gui import scope_groups

    groups = scope_groups(scopes)
    active_systems = sum(
        1 for cats in groups.values()
        if any(scopes[idx].get("enabled") for idxs in cats.values() for idx in idxs)
    )
    enabled_count = sum(1 for s in scopes if s.get("enabled"))

    buckets = {"roms": [], "save_state": [], "media": []}
    for scope in scopes:
        cat = scope.get("remote", "").removeprefix("Gaming/").split("/")[0]
        if cat == "roms":
            buckets["roms"].append(scope)
        elif cat in ("saves", "states"):
            buckets["save_state"].append(scope)
        elif cat in ("artwork", "metadata"):
            buckets["media"].append(scope)

    cat_states = {}
    for key, items in buckets.items():
        if not items:
            cat_states[key] = "非対応"
        else:
            on_cnt = sum(1 for s in items if s.get("enabled"))
            if on_cnt == len(items):
                cat_states[key] = "有効"
            elif on_cnt > 0:
                cat_states[key] = "一部有効"
            else:
                cat_states[key] = "無効"

    return {
        "status": "available",
        "active_systems": active_systems,
        "total_systems": len(groups),
        "enabled_count": enabled_count,
        "categories": cat_states,
    }


def observe_storage(mounts=(("SD1", "/mnt/mmc"), ("SD2", "/mnt/sdcard"))):
    """SD1/SD2 の空き容量・15%境界警告を丸め前値で算出する（v2 ホーム用 free/total）。"""
    gib = 1024 ** 3
    tib = 1024 ** 4
    items = []
    any_unavailable = False
    low_labels = []
    for label, location in mounts:
        try:
            if not os.path.ismount(location):
                items.append({"label": label, "status": "unmounted", "text": "未マウント", "ratio": None, "low": False})
                continue
            usage = shutil.disk_usage(location)
            total = int(usage.total)
            free = int(usage.free)
            if total <= 0 or free < 0 or free > total:
                any_unavailable = True
                items.append({"label": label, "status": "unavailable", "text": "容量異常", "ratio": None, "low": False})
                continue
        except OSError:
            any_unavailable = True
            items.append({"label": label, "status": "unavailable", "text": "未確認", "ratio": None, "low": False})
            continue
        low = (free * 100) < (total * 15)
        if low:
            low_labels.append(label)
        if total >= tib:
            text = f"{free / tib:.1f} / {total / tib:.1f} TiB"
        else:
            text = f"{free / gib:.1f} / {total / gib:.1f} GiB"
        items.append({
            "label": label,
            "status": "ok",
            "text": text,
            "ratio": free / total,
            "low": low,
            "free": free,
            "total": total,
        })
    return {"items": items, "any_unavailable": any_unavailable, "low_labels": low_labels}


def _evaluate_access_and_notices(app, consistency, activity, pending, receipts, history, auth, dest, conn, targets, storage):
    notices = {}

    def add(nid, level, short, details, action_page=None, action_label=None):
        notices[nid] = {
            "id": nid, "level": level, "short": short,
            "details": list(details), "action_page": action_page, "action_label": action_label,
        }

    ext = activity["external_state"]
    self_st = activity["self_state"]
    cons_st = consistency["status"]

    # 1. 保全・現在禁止
    if cons_st == "mismatch":
        add("P_PROFILE_MISMATCH", "err", "設定ファイルが外部変更されました",
            [consistency["reason"], "設定変更・同期・反映は禁止しています。アプリを開き直してください"])
    elif cons_st in ("unavailable", "updating"):
        add("P_PROFILE_UNAVAILABLE", "err", "設定ファイルを確認できません",
            [consistency["reason"], "安全のため操作を制限しています。状態確認または開き直しを行ってください"])

    if cons_st == "consistent" and activity["auth_recovery_candidate"]:
        add("P_AUTH_RECOVERY_CANDIDATE", "warn", "前回の認証設定変更が残存している可能性があります",
            [activity["detail"], "Google Drive 設定または同期先の確認から正規の認証操作を実行できます"],
            action_page="account", action_label="Google Drive 設定を開く")
    elif ext == "active":
        add("P_EXTERNAL_ACTIVE", "warn", "別プロセスが同期・認証を実行中です",
            [activity["detail"], "完了まで同期・設定変更・反映を停止しています（終了は可能です）"])
    elif ext == "occupied":
        add("P_EXTERNAL_OCCUPIED", "warn", "排他ロック（取得中または残存）を検出しました",
            [activity["detail"], "同期・設定変更・反映を停止しています（終了は可能です）"])
    elif ext == "stale":
        add("P_EXTERNAL_STALE", "warn", "終了済みプロセスのロックが残存しています",
            [activity["detail"], "安全のため一覧操作を制限しています。状態を確認してください"])
    elif ext == "unknown":
        add("P_EXTERNAL_UNKNOWN", "err", "排他状態を確認できません",
            [activity["detail"], "ロックまたは管理フォルダーの状態を確認してください"])

    if pending["sync_pending"] == "present":
        add("P_PENDING_INCOMPLETE", "warn", "前回の未完了処理があります（pending.json）",
            ["未完了の同期記録が残っているため、通常の反映・設定変更を停止しています",
             "既存の同期確認から安全確認付きで再試行できます（未解消時は安全停止します）"],
            action_page="confirm" if (cons_st == "consistent" and ext == "idle" and self_st == "idle") else None,
            action_label="同期確認を開く")
    elif pending["sync_pending"] == "unavailable":
        add("P_PENDING_UNAVAILABLE", "err", "pending.json を確認できません",
            [f"未完了状態ファイルを確認できません ({pending.get('sync_error', '')})"])

    if pending["apply_interrupted"] == "present":
        scopes_txt = "、".join(pending["apply_scopes"])
        add("P_APPLY_INTERRUPTED", "warn", "中断した反映記録があります",
            [f"未完了のセーブ反映トランザクションがあります（{scopes_txt}）",
             "同期または反映時の既存復旧確認を実行するまで変更を制限します"])
    elif pending["apply_interrupted"] == "unavailable":
        add("P_APPLY_UNAVAILABLE", "err", "反映状態の保存領域を確認できません",
            ["pickles-apply.json または状態フォルダーの検証に失敗しました"])

    # 2. 設定不足（profile 整合時のみ判定）
    shortages = []
    if cons_st == "consistent":
        if auth["status"] == "unavailable":
            add("S_AUTH_INVALID", "err", "認証設定ファイルの形式・権限が不正です",
                [auth["error"]], action_page="account" if ext == "idle" else None, action_label="Google Drive 設定を開く")
            shortages.append("S_AUTH_INVALID")
        elif auth["status"] == "missing":
            add("S_AUTH_MISSING", "warn", "Google Drive の認証設定がありません",
                [auth["error"]], action_page="account" if ext == "idle" else None, action_label="認証設定を開く")
            shortages.append("S_AUTH_MISSING")
        if dest["status"] == "missing":
            add("S_DEST_MISSING", "warn", "同期先フォルダーが未設定です",
                ["マイドライブ参照から専用の同期先フォルダーを選択してください"],
                action_page="folder-browser" if (ext == "idle" and auth["status"] in ("configured", "lab")) else None,
                action_label="同期先を選択")
            shortages.append("S_DEST_MISSING")
        if targets["status"] == "available" and targets["enabled_count"] == 0:
            add("S_NO_TARGETS", "warn", "同期対象が 1 件も有効化されていません",
                ["データ選択画面から同期したい機種・種別を有効にしてください"],
                action_page="scopes" if ext == "idle" else None, action_label="データ選択を開く")
            shortages.append("S_NO_TARGETS")

    # 3. 取得不能
    if cons_st == "consistent" and receipts["status"] == "unavailable":
        add("U_RECEIPTS", "warn", "反映待ち情報を確認できません",
            [receipts["error"], "安全のため直接の反映一覧遷移を停止しています"])
    if cons_st == "consistent" and history["status"] == "unconfirmed":
        add("U_UNCONFIRMED", "warn", "最新の同期結果は未確認です",
            [history["error"], "sync-status.json を更新できなかったため、過去成功を最新結果として扱いません"],
            action_page="result", action_label="同期結果・履歴を確認")
    elif cons_st == "consistent" and history["status"] == "unavailable":
        add("U_HISTORY", "warn", "同期履歴を取得できません",
            [history["error"]], action_page="result", action_label="同期結果・履歴を確認")
    if storage["any_unavailable"]:
        add("U_STORAGE", "warn", "SD カード容量の一部を確認できません",
            ["マウント状態または容量値を確認してください"],
            action_page="storage", action_label="ストレージ詳細を開く")

    # 4. 過去失敗
    if cons_st == "consistent" and history["status"] == "available" and isinstance(history["current"], dict):
        cstate = history["current"].get("state")
        if cstate == "失敗":
            add("H_LAST_FAILED", "err", "前回の同期が失敗しました",
                [history["current"].get("summary") or "通信・認証または設定を確認してください"],
                action_page="result", action_label="前回の同期結果を確認")
        elif cstate == "停止":
            add("H_LAST_STOPPED", "warn", "前回の同期が安全停止しました",
                [history["current"].get("summary") or "詳細な理由を同期結果で確認してください"],
                action_page="result", action_label="前回の同期結果を確認")
    if cons_st == "consistent" and conn["status"] == "failed":
        add("H_CONN_FAILED", "err", "前回の接続診断でエラーが発生しました",
            ["接続診断または Google Drive 設定から接続状態を再確認してください"],
            action_page="connection" if ext == "idle" else None, action_label="接続診断を開く")

    # 5. 容量注意
    if storage["low_labels"]:
        add("W_STORAGE_LOW", "warn", f"{' / '.join(storage['low_labels'])} の空き容量が少なくなっています（15%未満）",
            ["空き容量を確認のうえ、不要なデータや対象範囲を調整してください"],
            action_page="storage", action_label="ストレージ容量を確認")

    # 6. 正常反映待ち
    if cons_st == "consistent" and receipts["status"] == "available" and receipts["count"] > 0:
        add("I_RECEIPTS_WAIT", "info", f"反映待ちが {receipts['count']} 件あります",
            ["Drive から受信済みのセーブ・ステートを手動確認後に端末へ反映できます"],
            action_page="receive" if (ext == "idle" and self_st == "idle" and pending["sync_pending"] == "absent"
                                      and pending["apply_interrupted"] == "absent") else None,
            action_label="反映待ち一覧を開く")

    ordered_notices = [notices[nid] for nid in NOTICE_ORDER if nid in notices]

    # sync_access / apply_access 独立判定
    preserve_block_ids = {
        "P_PROFILE_MISMATCH", "P_PROFILE_UNAVAILABLE", "P_AUTH_RECOVERY_CANDIDATE",
        "P_EXTERNAL_ACTIVE", "P_EXTERNAL_OCCUPIED", "P_EXTERNAL_STALE", "P_EXTERNAL_UNKNOWN",
        "P_PENDING_INCOMPLETE", "P_PENDING_UNAVAILABLE", "P_APPLY_INTERRUPTED", "P_APPLY_UNAVAILABLE",
    }
    has_preserve_block = any(nid in notices for nid in preserve_block_ids)

    if self_st != "idle":
        sync_access = "busy"
        apply_access = "busy"
    elif cons_st != "consistent" or ext == "unknown" or pending["sync_pending"] == "unavailable":
        sync_access = "unknown"
        apply_access = "unknown"
    elif has_preserve_block or any(s != "S_NO_TARGETS" for s in shortages if s == "S_AUTH_INVALID"):
        sync_access = "blocked"
        apply_access = "blocked"
    elif shortages:
        sync_access = "blocked"
        # 認証や対象が不足していても既存のローカル Pickles 反映自体は別軸
        apply_access = "no_known_block" if receipts["status"] == "available" else (
            "unknown" if receipts["status"] == "unavailable" else "blocked"
        )
    else:
        sync_access = "no_known_block"
        if pending["apply_interrupted"] != "absent" or pending["sync_pending"] != "absent" or ext != "idle":
            apply_access = "blocked"
        elif receipts["status"] == "unavailable":
            apply_access = "unknown"
        else:
            apply_access = "no_known_block"

    # UX-M01 主操作優先決定表
    ban_line = ""
    if self_st == "sync":
        primary = {"label": "同期状況", "target": "sync-progress", "state": "running", "enabled": True}
    elif self_st == "modal":
        primary = {"label": "処理中…", "target": "status-detail", "state": "busy", "enabled": True}
    elif has_preserve_block or "S_AUTH_INVALID" in shortages:
        primary = {"label": "状態を確認", "target": "status-detail", "state": "blocked", "enabled": True}
        first_p = next((n for n in ordered_notices if n["id"] in preserve_block_ids or n["id"] == "S_AUTH_INVALID"), None)
        if first_p:
            ban_line = f"同期不可：{first_p['short']}"
    elif len(shortages) >= 2:
        primary = {"label": "状態を確認", "target": "status-detail", "state": "blocked", "enabled": True}
        ban_line = "同期不可：複数の設定不足があります"
    elif shortages == ["S_AUTH_MISSING"]:
        primary = {"label": "認証設定", "target": "account", "state": "action", "enabled": True}
    elif shortages == ["S_DEST_MISSING"]:
        primary = {"label": "同期先設定", "target": "folder-browser", "state": "action", "enabled": True}
    elif shortages == ["S_NO_TARGETS"]:
        primary = {"label": "データ選択", "target": "scopes", "state": "action", "enabled": True}
    else:
        primary = {"label": "同期開始", "target": "confirm", "state": "ready", "enabled": True}

    return sync_access, apply_access, ordered_notices, primary, ban_line


def collect_home_snapshot(app, *, local_activity=None, sticky_mismatch=False, status_failed=False,
                          connection_diag=None, storage_cache=None, proc_locks_path=Path("/proc/locks")):
    """ホーム画面および操作直前チェック用の HomeSnapshot を読み取り専用で構築する。"""
    root = getattr(app, "root", None) if app is not None else None
    own_busy = local_activity in ("sync", "modal")

    for attempt in range(2):
        cons1 = check_profile_consistency(app, sticky_mismatch=sticky_mismatch, own_busy=own_busy)
        act1 = observe_lock_state(root, local_activity=local_activity, proc_locks_path=proc_locks_path)

        sync_active = (local_activity == "sync") or (act1["self_state"] == "sync") or (act1["external_state"] == "active")
        pending = _observe_pending(root, app, cons1["status"])
        receipts = observe_receipts(app, cons1["status"])
        history = observe_history(
            app, cons1["status"], sync_active=(local_activity == "sync"), status_failed=status_failed,
        )
        auth = observe_authentication(app)
        conn = observe_connection(app, cons1["status"], connection_diag)
        dest = observe_destination(app, cons1["status"], connection_diag)
        targets = observe_targets(app, cons1["status"])
        storage = storage_cache if isinstance(storage_cache, dict) else observe_storage()

        cons2 = check_profile_consistency(app, sticky_mismatch=sticky_mismatch or cons1["sticky"], own_busy=own_busy)
        act2 = observe_lock_state(root, local_activity=local_activity, proc_locks_path=proc_locks_path)
        if (cons1["status"], act1["external_state"], act1["auth_recovery_candidate"]) == (
                cons2["status"], act2["external_state"], act2["auth_recovery_candidate"]) or attempt == 1:
            consistency, activity = cons2, act2
            break
    else:
        consistency, activity = cons2, act2

    sync_access, apply_access, notices, primary, ban_line = _evaluate_access_and_notices(
        app, consistency, activity, pending, receipts, history, auth, dest, conn, targets, storage,
    )

    return {
        "sync_access": sync_access,
        "apply_access": apply_access,
        "activity": activity,
        "profile_consistency": consistency,
        "pending": pending,
        "receipts": receipts,
        "history": history,
        "last_success": history["last_success"],
        "authentication": auth,
        "connection": conn,
        "destination": dest,
        "targets": targets,
        "storage": storage,
        "notices": notices,
        "primary": primary,
        "ban_line": ban_line,
    }
