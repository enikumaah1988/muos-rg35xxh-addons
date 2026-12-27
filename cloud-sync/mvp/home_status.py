"""UI v2 Phase 1 ホーム画面・状態確認向けの読み取り専用状態観測レイヤー。

このモジュールは表示・導線判定のための軽量な読み取り専用スナップショットのみを提供し、
ファイル生成・更新・削除・recover・authenticate・rclone 実行・flock 試行は一切行わない。
"""
import configparser
from datetime import datetime
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import time

from drive_sync import (
    SCOPE_OUTCOMES,
    STATUS_FILE,
    STATUS_UNCONFIRMED_FILE,
    Stop,
    _pid_running,
    classify_remote_category,
    classify_scope_outcome,
    destination_state,
    normalize_run_record,
    summarize_scope_counts,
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


def _sanitize_notice_line(text, fallback=""):
    txt = str(text or "")
    for token in (
        "pending.json", "sync-status-unconfirmed.json", "sync-status.json",
        "pickles-apply.json", "pickles-received.json", "pickles-last-apply.json",
        "rclone.conf", "sync.lock", ".auth.lock", "gui.lock", "profile.json", "baseline.json",
    ):
        txt = txt.replace(token, "管理情報")
    txt = re.sub(r"\[Errno\s+\d+\]\s*", "", txt)
    txt = re.sub(r"/(?:mnt|root|tmp|opt|var|home)/\S+", "管理パス", txt)
    txt = re.sub(r"\b[0-9a-f]{32,64}\b", "内部ハッシュ", txt, flags=re.IGNORECASE)
    txt = re.sub(r"（\s*管理情報\s*を確認してください\s*）", "（状態を確認してください）", txt)
    txt = txt.strip()
    return txt or fallback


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


def _safe_path_stat(path):
    """assert_plain の結果または (None, error_msg, is_absent) を返す共通補助。"""
    try:
        info = assert_plain(path)
        return info, None, False
    except FileNotFoundError:
        return None, None, True
    except (OSError, ValueError) as exc:
        return None, str(exc), False


def observe_path_state(path, *, expect="any", plain_root=None):
    """パス存在・親経路・種別を厳密観測し、(state, info, error, parent_absent) を返す。

    os.path.lexists に依存せず、FileNotFoundError (absent) と権限障害・I/O障害・
    不正パス・親領域エラー・種別不正 (unavailable) を明確に区別する。
    """
    if not isinstance(path, Path) or not path.is_absolute():
        return "unavailable", None, "不正なパスです", False
    if plain_root is not None:
        if not isinstance(plain_root, Path) or not plain_root.is_absolute():
            return "unavailable", None, "基準フォルダーが不正です", False
        try:
            path.relative_to(plain_root)
        except ValueError:
            return "unavailable", None, "管理領域外のパスです", False
        chain_root = plain_root
    else:
        chain_root = Path(path.anchor)
        if not chain_root.is_absolute():
            return "unavailable", None, "基準フォルダーが不正です", False

    if path != chain_root:
        try:
            rel_parent = path.parent.relative_to(chain_root)
            for item in (chain_root, *(chain_root.joinpath(*rel_parent.parts[:i]) for i in range(1, len(rel_parent.parts) + 1))):
                pinfo = assert_plain(item)
                if not stat.S_ISDIR(pinfo.st_mode):
                    return "unavailable", None, "親経路がフォルダーではありません", False
        except FileNotFoundError:
            return "absent", None, "親フォルダーが存在しません", True
        except (OSError, ValueError) as exc:
            return "unavailable", None, str(exc), False

    info, err, absent = _safe_path_stat(path)
    if absent:
        if path != chain_root:
            p_info, _, p_abs = _safe_path_stat(path.parent)
            if p_abs:
                return "absent", None, "親フォルダーが存在しません", True
            if p_info is not None and not stat.S_ISDIR(p_info.st_mode):
                return "unavailable", None, "親経路がフォルダーではありません", False
        return "absent", None, None, False
    if info is None:
        return "unavailable", None, err or "パスを確認できません", False
    if expect == "file" and not stat.S_ISREG(info.st_mode):
        return "unavailable", None, "通常ファイルではありません", False
    if expect == "dir" and not stat.S_ISDIR(info.st_mode):
        return "unavailable", None, "フォルダーではありません", False
    return "present", info, None, False


def _stat_sig(info):
    """inode・サイズ・更新日時(ns)・デバイス識別情報の 4 要素署名を返す。"""
    if info is None:
        return None
    ino = getattr(info, "st_ino", None)
    size = getattr(info, "st_size", None)
    mtime_ns = getattr(info, "st_mtime_ns", None)
    if mtime_ns is None and getattr(info, "st_mtime", None) is not None:
        mtime_ns = int(info.st_mtime * 1e9)
    dev = getattr(info, "st_dev", None)
    vals = (ino, size, mtime_ns, dev)
    if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in vals):
        return None
    return (int(ino), int(size), int(mtime_ns), int(dev))


def observe_json_and_stat(path, *, expect_type=dict, plain_root=None):
    """JSON ファイルを非 symlink で単一オープンし、同一 FD の (state, data, (st_ino, st_size, st_mtime_ns, st_dev), error) を返す。"""
    st, info, err, _ = observe_path_state(path, expect="file", plain_root=plain_root)
    if st != "present":
        return st, None, None, err
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    cur_info = info
    for attempt in range(2):
        try:
            fd = os.open(path, flags)
            with os.fdopen(fd, "r", encoding="utf-8") as handle:
                finfo = os.fstat(handle.fileno())
                if not stat.S_ISREG(finfo.st_mode):
                    return "unavailable", None, None, "通常ファイルではありません"
                cur_sig = _stat_sig(cur_info)
                f_sig = _stat_sig(finfo)
                if cur_sig is None or f_sig is None:
                    return "unavailable", None, None, "ファイルの識別情報を取得できません"
                if f_sig != cur_sig:
                    return "unavailable", None, None, "観測中にファイルが置き換わりまたは更新されました"
                raw = handle.read()
                data = json.loads(raw)
                st_post, post_info, err_post, _ = observe_path_state(path, expect="file", plain_root=plain_root)
                post_sig = _stat_sig(post_info) if (st_post == "present" and post_info is not None) else None
                if st_post != "present" or post_sig is None:
                    return "unavailable", None, None, err_post or "読取中にファイルの識別情報を再確認できませんでした"
                if post_sig != f_sig:
                    return "unavailable", None, None, "読取中にファイルが置き換わりまたは更新されました"
        except FileNotFoundError as exc:
            if attempt == 0:
                st2, info2, err2, _ = observe_path_state(path, expect="file", plain_root=plain_root)
                if st2 == "present":
                    cur_info = info2
                    continue
                return "unavailable", None, None, err2 or f"観測後に対象ファイルが消失しました ({exc})"
            return "unavailable", None, None, f"観測後の再読取中にファイルが消失しました ({exc})"
        except (OSError, ValueError, UnicodeError) as exc:
            return "unavailable", None, None, str(exc)
        if expect_type is not None and not isinstance(data, expect_type):
            return "unavailable", None, None, "JSON 形式が不正です"
        return "present", data, f_sig, None
    return "unavailable", None, None, "観測後の再読取に失敗しました"


def observe_json_file(path, *, expect_type=dict, plain_root=None):
    """JSON ファイルを読み取り専用で厳密観測し、(state, data, error) を返す。"""
    st, _, err, _ = observe_path_state(path, expect="file", plain_root=plain_root)
    if st != "present":
        return st, None, err
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except FileNotFoundError:
        # 観測時に存在していたファイルが読取直前に消失した場合は、直ちに正常 absent にせず限定再確認後も読めなければ取得不能
        st2, _, err2, _ = observe_path_state(path, expect="file", plain_root=plain_root)
        if st2 == "present":
            try:
                raw2 = path.read_text(encoding="utf-8")
                data2 = json.loads(raw2)
            except FileNotFoundError as exc2:
                return "unavailable", None, f"観測後の再読取中にファイルが消失しました ({exc2})"
            except (OSError, ValueError, UnicodeError) as exc2:
                return "unavailable", None, f"観測後の再読取中に状態が変化しました ({exc2})"
            if expect_type is not None and not isinstance(data2, expect_type):
                return "unavailable", None, "JSON 形式が不正です"
            return "present", data2, None
        return "unavailable", None, err2 or "観測後に対象ファイルが消失しました"
    except (OSError, ValueError, UnicodeError) as exc:
        return "unavailable", None, str(exc)
    if expect_type is not None and not isinstance(data, expect_type):
        return "unavailable", None, "JSON 形式が不正です"
    return "present", data, None


def _parse_timestamp(value):
    if not isinstance(value, str) or not TIMESTAMP_RE.fullmatch(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def _valid_timestamp(value):
    return _parse_timestamp(value) is not None


def format_short_time(value):
    if _parse_timestamp(value) is not None:
        return value[5:].replace("-", "/")
    return "—"


def format_duration(seconds):
    if (isinstance(seconds, (int, float)) and not isinstance(seconds, bool)
            and math.isfinite(seconds) and 0 <= seconds <= 86400 * 365):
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
    取得不能時および不完全解析時は決して非保持 ("not_held") と断定しない。
    """
    if os.name != "posix" or not hasattr(os, "major") or not hasattr(os, "minor") or stat_info is None:
        return "unknown"
    try:
        target_maj = os.major(stat_info.st_dev)
        target_min = os.minor(stat_info.st_dev)
        target_ino = int(stat_info.st_ino)
        text = proc_locks_path.read_text(encoding="ascii", errors="strict")
    except (OSError, ValueError, TypeError):
        return "unknown"
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return "not_held"
    incomplete = False
    for line in lines:
        parts = line.split()
        # 典型形式: "1: FLOCK  ADVISORY  WRITE 12345 08:01:987654 0 EOF"
        if len(parts) < 8 or not re.fullmatch(r"\d+:", parts[0]):
            incomplete = True
            continue
        kind = parts[1]
        if kind != "FLOCK":
            if parts[5].count(":") != 2:
                incomplete = True
            continue
        dev_ino = None
        for token in parts[4:]:
            if re.fullmatch(r"[0-9a-fA-F]+:[0-9a-fA-F]+:\d+", token):
                dev_ino = token
                break
        if dev_ino is None:
            incomplete = True
            continue
        maj_s, min_s, ino_s = dev_ino.split(":")
        try:
            maj = int(maj_s, 16)
            minor = int(min_s, 16)
            ino = int(ino_s, 10)
        except ValueError:
            incomplete = True
            continue
        if (maj, minor, ino) == (target_maj, target_min, target_ino):
            return "held"
    return "unknown" if incomplete else "not_held"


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
    if not isinstance(root, Path) or not root.is_absolute():
        return {**base, "external_state": "unknown", "detail": "管理フォルダーを確認できません"}
    root_st, _, root_err, _ = observe_path_state(root, expect="dir")
    if root_st != "present":
        return {**base, "external_state": "unknown", "detail": f"管理フォルダーを確認できません ({root_err or '不存在'})"}

    sync_lock = root / "sync.lock"
    auth_lock = root / ".auth.lock"
    sync_st, sync_info, sync_err, _ = observe_path_state(sync_lock, expect="file", plain_root=root)
    auth_st, auth_info, auth_err, _ = observe_path_state(auth_lock, expect="file", plain_root=root)

    if auth_st == "unavailable":
        return {**base, "external_state": "unknown", "detail": f".auth.lock を確認できません ({auth_err})"}
    if auth_st == "present" and not _auth_guard_attrs_ok(auth_info):
        return {**base, "external_state": "unknown", "detail": ".auth.lock の形式または権限が不正です"}
    if sync_st == "unavailable":
        return {**base, "external_state": "unknown", "detail": f"sync.lock を確認できません ({sync_err})"}

    sync_exists = sync_st == "present"
    auth_exists = auth_st == "present"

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
            return {**base, "external_state": "active", "kind_known": True,
                    "detail": "別プロセスが認証処理を実行中の可能性があります"}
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
                return {**base, "external_state": "active", "same_inode": True, "kind_known": True,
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
    except FileNotFoundError:
        return {**base, "external_state": "unknown", "detail": "sync.lock の状態が取得中に変化しました"}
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
    if not isinstance(root, Path) or not root.is_absolute():
        return {"status": "unavailable", "sticky": False, "reason": "管理フォルダーを確認できません"}
    root_st, _, root_err, _ = observe_path_state(root, expect="dir")
    if root_st != "present":
        return {"status": "unavailable", "sticky": False, "reason": f"管理フォルダーを確認できません ({root_err or '不存在'})"}
    profile_path = root / "profile.json"
    state, disk_data, err = observe_json_file(profile_path, expect_type=dict, plain_root=root)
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


def _state_root_must_exist(app, root, synced_set, *, pickles_only=False):
    """本来存在すべき状態領域が消失していないか判定し、True / False / None（不明）を返す。"""
    if pickles_only:
        if any(s.get("id") in synced_set for s in getattr(app, "scopes", ()) if s.get("format") == "pickles"):
            return True
    elif synced_set:
        return True
    report_root = _safe_report_root(app)
    if isinstance(report_root, Path) and isinstance(root, Path):
        if report_root == root or report_root.parent == root:
            st, sdata, _, s_pabs = observe_json_file_with_parent(report_root / STATUS_FILE, expect_type=dict, plain_root=root)
            if st == "unavailable" or (st == "absent" and s_pabs):
                return None
            if st == "present":
                cur = sdata.get("current") if isinstance(sdata.get("current"), dict) else {}
                scopes_done = any(
                    isinstance(sc, dict) and sc.get("state") in ("完了", "変更なし", "停止")
                    for sc in (cur.get("scopes") if isinstance(cur.get("scopes"), list) else ())
                )
                if (sdata.get("last_success_at") is not None
                        or isinstance(sdata.get("previous"), dict)
                        or cur.get("state") in ("完了", "停止")
                        or scopes_done):
                    return True
            ust, udata, _, u_pabs = observe_json_file_with_parent(report_root / STATUS_UNCONFIRMED_FILE, expect_type=dict, plain_root=root)
            if ust == "unavailable" or (ust == "absent" and u_pabs):
                return None
            if ust == "present" and (udata.get("last_success_at") is not None or udata.get("sync_state") == "完了"):
                return True
            rst, _, _, r_pabs = observe_path_state(report_root / "result.json", expect="file", plain_root=root)
            if rst == "unavailable" or (rst == "absent" and r_pabs):
                return None
            if rst == "present":
                return True
    if isinstance(root, Path):
        p_st, _, _, _ = observe_path_state(root / "pending.json", expect="file", plain_root=root)
        if p_st == "present":
            return True
        if p_st == "unavailable":
            return None
    return False


def _observe_pending(root, app, consistency_status):
    """pending.json（同期未完了）と pickles-apply.json（反映中断）を区別して観測する。"""
    if not isinstance(root, Path):
        return {"sync_pending": "unavailable", "sync_error": "管理フォルダーを確認できません",
                "apply_interrupted": "unavailable", "apply_scopes": [],
                "pending_data": None, "pending_stat": None}
    p_path = root / "pending.json"
    p_st_raw, p_info, p_err0, p_parent_abs = observe_path_state(p_path, expect="file", plain_root=root)
    if p_parent_abs:
        return {"sync_pending": "unavailable", "sync_error": "管理フォルダーが存在しません",
                "apply_interrupted": "unavailable", "apply_scopes": [],
                "pending_data": None, "pending_stat": None}
    p_data = None
    p_stat = None
    p_lstat = _stat_sig(p_info) if (p_st_raw == "present" and p_info is not None) else None
    if p_st_raw == "present":
        if p_lstat is None:
            sync_pending, p_data, p_stat, p_err = "unavailable", None, None, "待機ファイルの識別情報を取得できません"
        else:
            sync_pending, p_data, p_stat, p_err = observe_json_and_stat(p_path, expect_type=dict, plain_root=root)
            if sync_pending == "present" and p_stat != p_lstat:
                sync_pending, p_data, p_stat, p_err = "unavailable", None, None, "観測中に待機ファイルが置き換わりまたは更新されました"
    else:
        sync_pending, p_err = p_st_raw, p_err0
    apply_status = "absent"
    apply_scopes = []
    if consistency_status != "consistent":
        return {
            "sync_pending": sync_pending,
            "sync_error": p_err,
            "apply_interrupted": "unavailable",
            "apply_scopes": [],
            "pending_data": p_data,
            "pending_stat": p_stat,
            "pending_lstat": p_lstat,
        }
    pickles_scopes = [s for s in getattr(app, "scopes", ()) if s.get("format") == "pickles"]
    if not pickles_scopes:
        return {"sync_pending": sync_pending, "sync_error": p_err, "apply_interrupted": "absent",
                "apply_scopes": [], "pending_data": p_data, "pending_stat": p_stat, "pending_lstat": p_lstat}
    state_root = _safe_state_root(app)
    if not isinstance(state_root, Path):
        return {"sync_pending": sync_pending, "sync_error": p_err, "apply_interrupted": "unavailable",
                "apply_scopes": [], "pending_data": p_data, "pending_stat": p_stat, "pending_lstat": p_lstat}
    profile = getattr(app, "profile", {}) if isinstance(getattr(app, "profile", None), dict) else {}
    partition = profile.get("state_partition") or profile.get("legacy_destination") or "local-lab"
    synced_map = profile.get("synced_scopes") if isinstance(profile.get("synced_scopes"), dict) else {}
    synced_set = set(synced_map.get(partition, ())) if isinstance(synced_map.get(partition), list) else set()

    sr_st, _, _, sr_parent_abs = observe_path_state(state_root, expect="dir", plain_root=root)
    if sr_st == "unavailable":
        return {"sync_pending": sync_pending, "sync_error": p_err, "apply_interrupted": "unavailable",
                "apply_scopes": [], "pending_data": p_data, "pending_stat": p_stat, "pending_lstat": p_lstat}
    if sr_st == "absent":
        must_exist = _state_root_must_exist(app, root, synced_set, pickles_only=True)
        if must_exist is not False or (sr_parent_abs and state_root.parent == root):
            return {"sync_pending": sync_pending, "sync_error": p_err, "apply_interrupted": "unavailable",
                    "apply_scopes": [], "pending_data": p_data, "pending_stat": p_stat, "pending_lstat": p_lstat}
        return {"sync_pending": sync_pending, "sync_error": p_err, "apply_interrupted": "absent",
                "apply_scopes": [], "pending_data": p_data, "pending_stat": p_stat, "pending_lstat": p_lstat}

    for scope in pickles_scopes:
        pair = state_root / scope["id"]
        pair_st, _, _, pair_parent_abs = observe_path_state(pair, expect="dir", plain_root=root)
        if pair_st == "unavailable" or (pair_st == "absent" and pair_parent_abs):
            apply_status = "unavailable"
            break
        if pair_st == "absent":
            if scope["id"] in synced_set:
                apply_status = "unavailable"
                break
            continue
        apply_file = pair / "pickles-apply.json"
        st, _, _, f_parent_abs = observe_json_file_with_parent(apply_file, expect_type=dict, plain_root=root)
        if st == "unavailable" or (st == "absent" and f_parent_abs):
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
        "pending_data": p_data,
        "pending_stat": p_stat,
        "pending_lstat": p_lstat,
    }


def observe_json_file_with_parent(path, *, expect_type=dict, plain_root=None):
    st, _, err, p_abs = observe_path_state(path, expect="file", plain_root=plain_root)
    if st != "present":
        return st, None, err, p_abs
    st2, data, err2 = observe_json_file(path, expect_type=expect_type, plain_root=plain_root)
    if st2 != "present":
        return st2, None, err2, False
    return "present", data, None, False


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
    is_lab = getattr(app, "lab", None) is not None

    sr_st, _, sr_err, sr_parent_abs = observe_path_state(state_root, expect="dir", plain_root=root)
    if sr_st == "unavailable":
        return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                "items": [], "error": f"状態領域を確認できません ({sr_err})"}
    if sr_st == "absent":
        must_exist = _state_root_must_exist(app, root, synced_set, pickles_only=True)
        if must_exist is True or (sr_parent_abs and state_root.parent == root):
            return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                    "items": [], "error": "同期履歴のある状態領域が見つかりません"}
        if must_exist is None:
            return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                    "items": [], "error": "状態領域の整合性を確認できません"}
        return {"status": "available", "count": 0, "save_count": 0, "state_count": 0, "items": [], "error": ""}

    items = []
    save_n = 0
    state_n = 0
    for scope in pickles_scopes:
        pair = state_root / scope["id"]
        pair_st, _, pair_err, pair_parent_abs = observe_path_state(pair, expect="dir", plain_root=root)
        if pair_st == "unavailable":
            return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                    "items": [], "error": f"{scope.get('label', scope['id'])} の状態を確認できません ({pair_err})"}
        if pair_st == "absent":
            if pair_parent_abs:
                return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                        "items": [], "error": "走査中に状態保存領域が消失しました"}
            if scope["id"] in synced_set:
                return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                        "items": [], "error": f"同期済み範囲 {scope.get('label', scope['id'])} の状態が見つかりません"}
            continue
        receipt_path = pair / "pickles-received.json"
        st, data, err, r_parent_abs = observe_json_file_with_parent(receipt_path, expect_type=dict, plain_root=root)
        if st == "unavailable" or (st == "absent" and r_parent_abs):
            return {"status": "unavailable", "count": None, "save_count": None, "state_count": None,
                    "items": [], "error": f"反映待ち情報（{scope.get('label', scope['id'])}）を確認できません ({err or '親領域が消失'})"}
        if st == "present":
            sha = data.get("sha256")
            drv = data.get("drive")
            drv_ok = isinstance(drv, str) and (drv == "local-lab" if is_lab else bool(FINGERPRINT_RE.fullmatch(drv)))
            if not (isinstance(sha, str) and SHA256_HEX_RE.fullmatch(sha) and drv_ok):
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
    """過去の同期証拠を厳密観測し、True / False / None（観測不能）を返す。"""
    root = getattr(app, "root", None)
    profile = getattr(app, "profile", {}) if isinstance(getattr(app, "profile", None), dict) else {}
    partition = profile.get("state_partition") or profile.get("legacy_destination")
    synced = profile.get("synced_scopes")
    if isinstance(synced, dict) and isinstance(partition, str) and synced.get(partition):
        return True
    unknown = False
    if isinstance(report_root, Path) and isinstance(root, Path):
        st, _, _, _ = observe_path_state(report_root / "result.json", expect="file", plain_root=root)
        if st == "present":
            return True
        if st == "unavailable":
            unknown = True
    if isinstance(root, Path):
        st, _, _, _ = observe_path_state(root / "pending.json", expect="file", plain_root=root)
        if st == "present":
            return True
        if st == "unavailable":
            unknown = True
    if isinstance(state_root, Path) and isinstance(root, Path):
        sr_st, _, _, _ = observe_path_state(state_root, expect="dir", plain_root=root)
        if sr_st == "unavailable":
            unknown = True
        elif sr_st == "present":
            for scope in getattr(app, "scopes", ()):
                b_st, _, _, _ = observe_path_state(state_root / scope["id"] / "baseline.json", expect="file", plain_root=root)
                if b_st == "present":
                    return True
                if b_st == "unavailable":
                    unknown = True
    return None if unknown else False


def _valid_stat_pair(pair):
    return (
        isinstance(pair, tuple)
        and len(pair) == 4
        and all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in pair)
    )


def _record_matches_endpoint(record, expected_partition):
    if not isinstance(record, dict) or not expected_partition:
        return True
    for key in ("state_partition", "partition", "endpoint", "destination_id"):
        val = record.get(key)
        if val is not None and val != "" and val != expected_partition:
            return False
    return True


def _dest_id_state(record, expected_dest=None, *, required=False):
    """実行レコード内の接続先識別子（destination_id / partition）を厳密検証する。"""
    if not isinstance(record, dict):
        return False, "記録形式が不正です"
    if "destination_id" in record:
        dest_id = record.get("destination_id")
        if not isinstance(dest_id, str) or not dest_id:
            return False, "同期先の識別子が記録されていません"
        if expected_dest and dest_id != expected_dest:
            return False, "同期先の記録が現在の接続先と一致しません"
    elif required or ("stop_phase" in record):
        return False, "同期先の識別子が記録されていません"
    if expected_dest and not _record_matches_endpoint(record, expected_dest):
        return False, "同期先の記録が現在の接続先と一致しません"
    return True, ""


def expected_destination_id(app):
    """現在のアプリ設定に対応する接続先識別子（state_partition / legacy_destination / production_root_id / local-lab）を返す。"""
    if app is None:
        return ""
    if getattr(app, "lab", None) is not None:
        return "local-lab"
    profile = getattr(app, "profile", None)
    if not isinstance(profile, dict):
        return ""
    return profile.get("state_partition") or profile.get("legacy_destination") or profile.get("production_root_id") or ""


def verify_owned_active_pending(app, root, consistency, activity, pending, lifecycle):
    """R09: 現在の自アプリ正常同期が生成・保持中の pending.json か 7 条件すべてを厳密検証する。"""
    if hasattr(lifecycle, "snapshot") and callable(lifecycle.snapshot):
        lifecycle = lifecycle.snapshot()
    if app is None or not isinstance(root, Path) or not isinstance(lifecycle, dict):
        return False
    if consistency.get("status") != "consistent":
        return False
    if activity.get("self_state") != "sync" or activity.get("external_state") != "idle":
        return False
    if not isinstance(pending, dict) or pending.get("sync_pending") != "present":
        return False
    if not (lifecycle.get("attempt_active") and lifecycle.get("pending_active")):
        return False
    if lifecycle.get("phase") != "bisync":
        return False
    run_id = lifecycle.get("run_id")
    scope_id = lifecycle.get("scope_id")
    if not (isinstance(run_id, str) and run_id and isinstance(scope_id, str) and scope_id):
        return False
    exp_dest = expected_destination_id(app)
    lc_dest = lifecycle.get("destination_id")
    if not (isinstance(exp_dest, str) and exp_dest and isinstance(lc_dest, str) and lc_dest and lc_dest == exp_dest):
        return False
    expected_payload = lifecycle.get("pending_payload")
    actual_payload = pending.get("pending_data")
    if not isinstance(expected_payload, dict) or not expected_payload or not isinstance(actual_payload, dict):
        return False
    if actual_payload != expected_payload:
        return False
    expected_stat = lifecycle.get("pending_stat")
    actual_stat = pending.get("pending_stat")
    if not (_valid_stat_pair(expected_stat) and _valid_stat_pair(actual_stat)):
        return False
    if actual_stat != expected_stat:
        return False
    return True


def _validate_run_record(raw_run, field_label):
    if raw_run is None:
        return True, None
    if not isinstance(raw_run, dict):
        return False, f"履歴（{field_label}）の形式が不正です"
    state = raw_run.get("state")
    if not isinstance(state, str) or not state:
        return False, f"履歴（{field_label}）の状態値が不正です"
    if "scopes" in raw_run:
        scopes = raw_run.get("scopes")
        if not isinstance(scopes, list):
            return False, f"履歴（{field_label}）の scopes 形式が不正です"
        for entry in scopes:
            if not isinstance(entry, dict):
                return False, f"履歴（{field_label}）の scopes 要素が不正です"
            if "id" in entry and (not isinstance(entry["id"], str) or not entry["id"]):
                return False, f"履歴（{field_label}）の scope 識別子が不正です"
    if "counts" in raw_run and raw_run.get("counts") is not None and not isinstance(raw_run.get("counts"), dict):
        return False, f"履歴（{field_label}）の counts 形式が不正です"
    return True, None


def _select_last_success(status_data, cur, prev, unconfirmed_data, is_unconfirmed, *, expected_partition=None,
                         cur_corrupt=False, prev_corrupt=False):
    """T-m01: 同一端点・妥当日時・整合確認済み条件を満たす最終成功日時を選択する。"""
    candidates = []
    had_invalid_field = False

    if isinstance(status_data, dict) and not _record_matches_endpoint(status_data, expected_partition):
        return {"status": "unknown", "at": None, "source": "endpoint_mismatch"}

    raw_top = status_data.get("last_success_at") if isinstance(status_data, dict) else None
    if raw_top is not None:
        if _valid_timestamp(raw_top):
            candidates.append(("status_last_success", raw_top))
        else:
            had_invalid_field = True

    cur_dest_ok = _dest_id_state(cur, expected_partition)[0] if isinstance(cur, dict) else False
    cur_valid = bool(isinstance(cur, dict) and not cur_corrupt and cur_dest_ok)
    if not is_unconfirmed and cur_valid and cur.get("state") == "完了":
        fin = cur.get("finished_at")
        if _valid_timestamp(fin):
            candidates.append(("current", fin))
        elif fin is not None:
            had_invalid_field = True

    prev_dest_ok = _dest_id_state(prev, expected_partition)[0] if isinstance(prev, dict) else False
    prev_valid = bool(isinstance(prev, dict) and not prev_corrupt and prev_dest_ok)
    if prev_valid and prev.get("state") == "完了":
        fin = prev.get("finished_at")
        if _valid_timestamp(fin):
            candidates.append(("previous", fin))
        elif fin is not None:
            had_invalid_field = True

    preserved = None
    if isinstance(unconfirmed_data, dict) and _record_matches_endpoint(unconfirmed_data, expected_partition):
        preserved = unconfirmed_data.get("last_success_at")
        if preserved is not None:
            if _valid_timestamp(preserved):
                candidates.append(("unconfirmed_preserved", preserved))
            else:
                had_invalid_field = True

    if had_invalid_field and raw_top is not None and not _valid_timestamp(raw_top):
        return {"status": "unknown", "at": None, "source": "invalid_timestamp"}
    if had_invalid_field and not candidates:
        return {"status": "unknown", "at": None, "source": "invalid_timestamp"}
    if not candidates:
        return {"status": "none", "at": None, "source": "no_record"}

    if is_unconfirmed:
        # 未確認時の保全候補に矛盾がない場合のみ確定し、新旧比較だけで採用しない
        valid_pres = isinstance(preserved, str) and _valid_timestamp(preserved)
        valid_top = isinstance(raw_top, str) and _valid_timestamp(raw_top)
        prev_vals = [v for src, v in candidates if src == "previous"]
        if valid_pres and valid_top and preserved != raw_top:
            # 開始前保全値と status_data.last_success_at が矛盾する場合でも、未確認マーカーの開始前退避値が正当な保護値
            # ただし previous とさらに矛盾するなど確認不能な場合は安全側へ
            if prev_vals and len(set(prev_vals)) > 1:
                return {"status": "unknown", "at": None, "source": "contradiction"}
            return {"status": "confirmed", "at": preserved, "source": "unconfirmed_preserved"}
        if valid_pres:
            return {"status": "confirmed", "at": preserved, "source": "unconfirmed_preserved"}
        if valid_top:
            if isinstance(cur, dict) and (not cur_valid or cur.get("state") in ("停止", "失敗")) and cur.get("finished_at") == raw_top:
                return {"status": "unknown", "at": None, "source": "contradiction"}
            if prev_vals and any(pv != raw_top for pv in prev_vals) and (not cur_valid or cur.get("state") != "完了"):
                # 過去完了以外に成功根拠がない場合、単なる新旧比較で決めない
                return {"status": "unknown", "at": None, "source": "contradiction"}
            return {"status": "confirmed", "at": raw_top, "source": "status_last_success"}
        if prev_vals and len(set(prev_vals)) == 1:
            return {"status": "confirmed", "at": prev_vals[0], "source": "previous"}
        return {"status": "unknown", "at": None, "source": "contradiction" if candidates else "unconfirmed"}

    cur_vals = [v for src, v in candidates if src == "current"]
    if cur_vals and isinstance(raw_top, str) and _valid_timestamp(raw_top):
        if cur_vals[-1] != raw_top:
            # 同一最新完了記録なのに current.finished_at と last_success_at が矛盾 -> 不明
            return {"status": "unknown", "at": None, "source": "contradiction"}
        return {"status": "confirmed", "at": raw_top, "source": "consistent"}
    if isinstance(raw_top, str) and _valid_timestamp(raw_top):
        if isinstance(cur, dict) and (not cur_valid or cur.get("state") in ("停止", "失敗")) and cur.get("finished_at") == raw_top:
            # 破損・不一致または停止/失敗の時刻が last_success_at に混入している矛盾
            return {"status": "unknown", "at": None, "source": "contradiction"}
        return {"status": "confirmed", "at": raw_top, "source": "status_last_success"}
    if cur_vals:
        if len(set(cur_vals)) == 1:
            return {"status": "confirmed", "at": cur_vals[0], "source": "current"}
        return {"status": "unknown", "at": None, "source": "contradiction"}
    distinct = sorted({val for _, val in candidates})
    if len(distinct) == 1:
        return {"status": "confirmed", "at": distinct[0], "source": "consistent"}
    return {"status": "unknown", "at": None, "source": "contradiction"}


def _inspect_run_counts(raw_run):
    """生レコードの scopes / counts の整合性を検査し、(counts_known, is_corrupt) を返す。"""
    if not isinstance(raw_run, dict):
        return False, True
    if "scopes" not in raw_run:
        if raw_run.get("counts") is None:
            return False, False
        return False, True
    scopes = raw_run.get("scopes")
    if not isinstance(scopes, list):
        return False, True
    for item in scopes:
        if not isinstance(item, dict):
            return False, True
        if not isinstance(item.get("id"), str) or not item["id"]:
            return False, True
        if "outcome" in item and item["outcome"] is not None and item["outcome"] not in SCOPE_OUTCOMES:
            return False, True
        if item.get("state") is not None and not isinstance(item.get("state"), str):
            return False, True
    expected_counts = summarize_scope_counts(scopes)
    raw_counts = raw_run.get("counts")
    if raw_counts is not None:
        if not isinstance(raw_counts, dict):
            return False, True
        valid_keys = {"total", *SCOPE_OUTCOMES}
        for key, val in raw_counts.items():
            if key not in valid_keys or isinstance(val, bool) or not isinstance(val, int) or val < 0:
                return False, True
        if "total" in raw_counts and raw_counts["total"] != expected_counts["total"]:
            return False, True
        for key in SCOPE_OUTCOMES:
            if key in raw_counts and raw_counts[key] != expected_counts[key]:
                return False, True
        if all(k in raw_counts for k in SCOPE_OUTCOMES) and sum(raw_counts[k] for k in SCOPE_OUTCOMES) != expected_counts["total"]:
            return False, True
    state = raw_run.get("state")
    err_or_pend = (
        expected_counts["stopped"] + expected_counts["failed"] + expected_counts["not_run"]
        + expected_counts["running"] + expected_counts["queued"]
    )
    if state == "完了" and err_or_pend > 0:
        return False, True
    if state in ("停止", "失敗") and (expected_counts["running"] + expected_counts["queued"]) > 0:
        return False, True
    return True, False


def _run_counts_valid(raw_run):
    """生レコードの scopes / counts に矛盾・未知形式がないか確認する。"""
    counts_known, is_corrupt = _inspect_run_counts(raw_run)
    return counts_known and not is_corrupt


def _detect_stop_phase(run_data):
    """記録上の根拠がある場合のみ停止段階 ('before_start' / 'during_sync') を返す。件数0からは推測しない。"""
    if not isinstance(run_data, dict):
        return None
    sp = run_data.get("stop_phase")
    if sp in ("before_start", "during_sync"):
        return sp
    scopes = run_data.get("scopes")
    if isinstance(scopes, list) and scopes:
        outcomes = [classify_scope_outcome(s) for s in scopes]
        if any(o in ("synced", "unchanged", "pending_apply") for o in outcomes):
            return "during_sync"
        if any(o in ("stopped", "failed") for o in outcomes) and any(o == "not_run" for o in outcomes):
            return "during_sync"
    return None


def describe_run_record(run_data, *, abnormal=False, expected_dest=None, counts_known=None, unconfirmed=False,
                        require_dest=False):
    """任意の同期レコード（今回または過去）そのものから P2-M01 状態記述を生成する。"""
    if unconfirmed or not isinstance(run_data, dict):
        return {
            "priority": 3, "key": "unconfirmed", "headline": "同期結果を確認できません",
            "short": "結果未確認", "icon": "?", "level": "warn",
            "counts": None, "counts_known": False, "duration_text": "—", "stop_phase": None,
            "reason": "記録内容または状態確定の根拠を確認できません",
        }
    dest_ok, dest_err = _dest_id_state(run_data, expected_dest, required=require_dest)
    if not dest_ok:
        return {
            "priority": 3, "key": "unconfirmed", "headline": "同期結果を確認できません",
            "short": "結果未確認", "icon": "?", "level": "warn",
            "counts": None, "counts_known": False, "duration_text": "—", "stop_phase": None,
            "reason": dest_err,
        }
    ins_known, is_corrupt = _inspect_run_counts(run_data)
    if is_corrupt:
        return {
            "priority": 3, "key": "unconfirmed", "headline": "同期結果を確認できません",
            "short": "結果未確認", "icon": "?", "level": "warn",
            "counts": None, "counts_known": False, "duration_text": format_duration(run_data.get("duration_sec")), "stop_phase": None,
            "reason": "範囲集計または記録内容に矛盾があります",
        }
    c_known = ins_known if counts_known is None else (bool(counts_known) and ins_known)
    scopes = run_data.get("scopes") if isinstance(run_data.get("scopes"), list) else []
    counts = dict(run_data.get("counts")) if (c_known and isinstance(run_data.get("counts"), dict)) else (
        summarize_scope_counts(scopes) if c_known else None
    )
    dur = format_duration(run_data.get("duration_sec"))
    state = run_data.get("state")

    if c_known:
        err_or_pend = counts.get("stopped", 0) + counts.get("failed", 0) + counts.get("not_run", 0) + counts.get("running", 0) + counts.get("queued", 0)
        if state == "完了" and err_or_pend > 0:
            return {
                "priority": 3, "key": "unconfirmed", "headline": "同期結果を確認できません",
                "short": "結果未確認", "icon": "?", "level": "warn",
                "counts": None, "counts_known": False, "duration_text": dur, "stop_phase": None,
                "reason": "完了状態と範囲集計が矛盾しています",
            }
        if state in ("停止", "失敗") and (counts.get("running", 0) + counts.get("queued", 0)) > 0:
            return {
                "priority": 3, "key": "unconfirmed", "headline": "同期結果を確認できません",
                "short": "結果未確認", "icon": "?", "level": "warn",
                "counts": None, "counts_known": False, "duration_text": dur, "stop_phase": None,
                "reason": "終了状態に実行中・待機中の範囲が残っています",
            }

    is_abnormal = bool(abnormal or any(isinstance(s, dict) and s.get("stage") == "異常終了・未完了" for s in scopes))
    if is_abnormal:
        return {
            "priority": 4, "key": "abnormal_ended", "headline": "同期が途中で終了しました",
            "short": "異常終了", "icon": "△", "level": "warn",
            "counts": counts if c_known else None, "counts_known": c_known, "duration_text": dur, "stop_phase": "during_sync",
            "reason": str(run_data.get("summary") or "前回の同期が途中で終了しました"),
        }
    if state == "失敗":
        return {
            "priority": 5, "key": "failed", "headline": "同期できませんでした",
            "short": "同期失敗", "icon": "×", "level": "err",
            "counts": counts if c_known else None, "counts_known": c_known, "duration_text": dur, "stop_phase": None,
            "reason": str(run_data.get("summary") or "同期に失敗しました"),
        }
    if state == "停止":
        sp = _detect_stop_phase(run_data)
        if sp == "before_start":
            head, short = "同期を開始できませんでした", "開始不可"
        elif sp == "during_sync":
            head, short = "同期を中断しました", "中断"
        else:
            head, short = "同期が停止しました", "同期停止"
        return {
            "priority": 5, "key": "stopped", "headline": head,
            "short": short, "icon": "△", "level": "warn",
            "counts": counts if c_known else None, "counts_known": c_known, "duration_text": dur, "stop_phase": sp,
            "reason": str(run_data.get("summary") or "同期が停止しました"),
        }
    if state == "完了":
        if c_known and counts.get("pending_apply", 0) > 0:
            return {
                "priority": 6, "key": "pending_apply", "headline": "反映待ちのデータがあります",
                "short": "反映待ち", "icon": "◆", "level": "warn",
                "counts": counts, "counts_known": True, "duration_text": dur, "stop_phase": None,
                "reason": "受信データはまだ端末に反映されていません。",
            }
        if c_known and counts.get("total", 0) > 0 and counts.get("unchanged", 0) == counts.get("total", 0):
            return {
                "priority": 7, "key": "unchanged", "headline": "変更はありませんでした",
                "short": "変更なし", "icon": "✓", "level": "ok",
                "counts": counts, "counts_known": True, "duration_text": dur, "stop_phase": None,
                "reason": "照合により全範囲の同期を省略しました。",
            }
        return {
            "priority": 8, "key": "synced", "headline": "同期が完了しました",
            "short": "同期完了", "icon": "✓", "level": "ok",
            "counts": counts if c_known else None, "counts_known": c_known, "duration_text": dur, "stop_phase": None,
            "reason": str(run_data.get("summary") or "対象の同期処理が終了しました。"),
        }
    return {
        "priority": 3, "key": "unconfirmed", "headline": "同期結果を確認できません",
        "short": "結果未確認", "icon": "?", "level": "warn",
        "counts": None, "counts_known": False, "duration_text": "—", "stop_phase": None,
        "reason": f"未定義の同期状態 ({state}) です",
    }


def resolve_execution_result(snapshot, *, confirming=False, active_attempt=None, app=None):
    """P2-M01 / R11: ホーム・進捗・結果・最新履歴・完了通知で共有する単一判定関数（優先順 1..8）。"""
    activity = snapshot.get("activity", {})
    history = snapshot.get("history", {})
    consistency = snapshot.get("profile_consistency", {})
    cur = history.get("current")
    h_status = history.get("status")
    exp_dest = expected_destination_id(app) if app is not None else None

    # 1. 同期中（自アプリ同期ワーカー稼働確認済み）
    if activity.get("self_state") == "sync":
        att_dest = active_attempt.get("expected_dest_id") if isinstance(active_attempt, dict) else exp_dest
        target_dest = att_dest or exp_dest
        att_run_id = active_attempt.get("emitted_run_id") if isinstance(active_attempt, dict) else None
        expects_lc = active_attempt.get("expects_lifecycle", True) if isinstance(active_attempt, dict) else False
        cur_live = None
        if isinstance(cur, dict) and cur.get("state") == "同期中":
            id_match = (cur.get("run_id") == att_run_id) if att_run_id else (not expects_lc)
            dest_ok = _dest_id_state(cur, target_dest, required=bool(expects_lc and target_dest))[0]
            _, cur_corrupt = _inspect_run_counts(cur)
            if id_match and dest_ok and not cur_corrupt:
                cur_live = cur
        if cur_live is not None:
            scopes = cur_live.get("scopes") if isinstance(cur_live.get("scopes"), list) else []
            c_known = len(scopes) > 0
            counts = dict(cur_live.get("counts")) if (c_known and isinstance(cur_live.get("counts"), dict)) else (
                summarize_scope_counts(scopes) if c_known else None
            )
            reason_live = str(cur_live.get("summary") or "同期を実行しています…")
        else:
            c_known, counts, reason_live = False, None, "同期対象を準備しています…"
        return {
            "priority": 1, "key": "running", "headline": "同期を実行中です",
            "short": "同期実行中", "icon": "◎", "level": "ok",
            "counts": counts, "counts_known": c_known, "duration_text": "—", "stop_phase": None,
            "reason": reason_live,
            "run": cur_live,
        }

    # 2. 結果確認中（終了イベント受信直後・再照合完了前）
    if confirming:
        return {
            "priority": 2, "key": "confirming", "headline": "結果確認中",
            "short": "結果確認中", "icon": "?", "level": "warn",
            "counts": None, "counts_known": False, "duration_text": "—", "stop_phase": None,
            "reason": "最新の同期結果ファイルを確認しています…",
            "run": None,
        }

    # 3. 結果未確認・整合不能・今回実行と記録の不一致
    attempt_unconfirmed_reason = ""
    att_completed = bool(isinstance(active_attempt, dict) and active_attempt.get("completed"))
    if att_completed:
        if active_attempt.get("expects_lifecycle", True):
            emitted_id = active_attempt.get("emitted_run_id")
            att_dest = active_attempt.get("expected_dest_id")
            if active_attempt.get("recording_failed"):
                attempt_unconfirmed_reason = "結果記録の更新に失敗したため最新結果を確定できません"
            elif not emitted_id:
                attempt_unconfirmed_reason = active_attempt.get("error") or "同期結果の記録前に処理が停止したため結果を確認できません"
            elif not isinstance(cur, dict) or cur.get("run_id") != emitted_id:
                attempt_unconfirmed_reason = "今回の実行に対応する同期結果記録を確認できません"
            elif att_dest and (not isinstance(cur.get("destination_id"), str) or cur["destination_id"] != att_dest):
                attempt_unconfirmed_reason = "同期先と結果記録の対応が一致しません"
        elif h_status == "empty":
            attempt_unconfirmed_reason = "今回の実行に対応する同期結果記録を確認できません"

    if consistency.get("status") != "consistent":
        return {
            "priority": 3, "key": "unconfirmed", "headline": "同期結果を確認できません",
            "short": "結果未確認", "icon": "?", "level": "warn",
            "counts": None, "counts_known": False, "duration_text": "—", "stop_phase": None,
            "reason": consistency.get("reason") or "設定状態を確認できません",
            "run": None,
        }

    if attempt_unconfirmed_reason or h_status in ("unconfirmed", "unavailable"):
        return {
            "priority": 3, "key": "unconfirmed", "headline": "同期結果を確認できません",
            "short": "結果未確認", "icon": "?", "level": "warn",
            "counts": None, "counts_known": False, "duration_text": "—", "stop_phase": None,
            "reason": attempt_unconfirmed_reason or history.get("error") or "最新の同期結果を確定できません",
            "run": None,
        }

    if h_status == "empty":
        if history.get("never_synced_confirmed"):
            return {
                "priority": 9, "key": "empty", "headline": "まだ同期していません",
                "short": "未実行", "icon": "－", "level": "info",
                "counts": None, "counts_known": False, "duration_text": "—", "stop_phase": None,
                "reason": "この接続先での同期はまだ実行されていません。",
                "run": None,
            }
        return {
            "priority": 9, "key": "empty_history", "headline": "同期履歴なし",
            "short": "同期履歴なし", "icon": "－", "level": "info",
            "counts": None, "counts_known": False, "duration_text": "—", "stop_phase": None,
            "reason": "最新の同期記録はありません。",
            "run": None,
        }

    if h_status == "unrecorded":
        return {
            "priority": 9, "key": "unrecorded", "headline": "同期履歴が記録されていません",
            "short": "履歴未記録", "icon": "－", "level": "warn",
            "counts": None, "counts_known": False, "duration_text": "—", "stop_phase": None,
            "reason": "同期済みの記録はありますが詳細履歴が未記録です。",
            "run": None,
        }

    desc = describe_run_record(
        cur,
        abnormal=bool(history.get("abnormal_ended")),
        expected_dest=exp_dest,
        counts_known=history.get("counts_known"),
        require_dest=att_completed,
    )
    desc["run"] = cur if desc["key"] != "unconfirmed" else None
    return desc


def observe_history(app, consistency_status, *, sync_active=False, status_failed=False, external_sync_possible=False):
    """P1-T04/TG-03: 同期履歴・未確認マーカー・最終成功日時を読み取り専用で観測する。"""
    empty_result = {
        "status": "unavailable",
        "current": None,
        "previous": None,
        "last_success": {"status": "unknown", "at": None, "source": "unavailable"},
        "abnormal_ended": False,
        "unconfirmed_stamp": None,
        "counts_known": False,
        "prev_counts_known": False,
        "prev_corrupt": False,
        "never_synced_confirmed": False,
        "error": "",
    }
    if app is None or consistency_status != "consistent":
        return {**empty_result, "error": "設定が未確認のため履歴を取得できません"}
    root = getattr(app, "root", None)
    report_root = _safe_report_root(app)
    state_root = _safe_state_root(app)
    if not isinstance(root, Path) or not isinstance(report_root, Path):
        return {**empty_result, "error": "履歴保存領域を確認できません"}

    profile = getattr(app, "profile", {}) if isinstance(getattr(app, "profile", None), dict) else {}
    expected_partition = profile.get("state_partition") or profile.get("legacy_destination")

    pending_st, _, pending_err, _ = observe_path_state(root / "pending.json", expect="file", plain_root=root)
    if pending_st == "unavailable":
        return {**empty_result, "error": f"pending.json を確認できません ({pending_err})"}
    pending_exists = pending_st == "present"

    rr_st, _, rr_err, _ = observe_path_state(report_root, expect="dir", plain_root=root)
    if rr_st == "unavailable":
        return {**empty_result, "error": f"履歴保存領域を確認できません ({rr_err})"}

    unconf_st, unconf_data, unconf_err = observe_json_file(
        report_root / STATUS_UNCONFIRMED_FILE, expect_type=dict, plain_root=root,
    )
    is_unconfirmed = (not sync_active) and (unconf_st != "absent" or bool(status_failed))
    unconf_stamp = None
    if isinstance(unconf_data, dict):
        raw_stamp = unconf_data.get("recorded_at") or unconf_data.get("started_at")
        if _valid_timestamp(raw_stamp):
            unconf_stamp = raw_stamp

    st_state, st_data, st_err = observe_json_file(
        report_root / STATUS_FILE, expect_type=dict, plain_root=root,
    )
    if st_state == "unavailable":
        if unconf_st == "present" and isinstance(unconf_data, dict) and _record_matches_endpoint(unconf_data, expected_partition):
            raw_pres = unconf_data.get("last_success_at")
            if raw_pres is None and "last_success_at" in unconf_data:
                last_succ = {"status": "none", "at": None, "source": "unconfirmed_explicit_none"}
            elif _valid_timestamp(raw_pres):
                last_succ = {"status": "confirmed", "at": raw_pres, "source": "unconfirmed_preserved"}
            else:
                last_succ = {"status": "unknown", "at": None, "source": "unavailable"}
        else:
            last_succ = {"status": "unknown", "at": None, "source": "unavailable"}
        return {
            "status": "unconfirmed" if is_unconfirmed else "unavailable",
            "current": None,
            "previous": None,
            "last_success": last_succ,
            "abnormal_ended": False,
            "unconfirmed_stamp": unconf_stamp,
            "counts_known": False,
            "prev_counts_known": False,
            "prev_corrupt": False,
            "never_synced_confirmed": False,
            "error": st_err or unconf_err or "sync-status.json を読み取れません",
        }
    if st_state == "absent":
        has_evidence = _has_prior_sync_evidence(app, report_root, state_root)
        if is_unconfirmed:
            if unconf_st == "present" and isinstance(unconf_data, dict) and _record_matches_endpoint(unconf_data, expected_partition):
                raw_pres = unconf_data.get("last_success_at")
                if raw_pres is None and "last_success_at" in unconf_data:
                    last_succ = {"status": "none", "at": None, "source": "unconfirmed_explicit_none"}
                elif _valid_timestamp(raw_pres):
                    last_succ = {"status": "confirmed", "at": raw_pres, "source": "unconfirmed_preserved"}
                else:
                    last_succ = {"status": "unknown", "at": None, "source": "unconfirmed"}
            else:
                last_succ = {"status": "unknown", "at": None, "source": "unconfirmed"}
            return {
                "status": "unconfirmed",
                "current": None,
                "previous": None,
                "last_success": last_succ,
                "abnormal_ended": False,
                "unconfirmed_stamp": unconf_stamp,
                "counts_known": False,
                "prev_counts_known": False,
                "prev_corrupt": False,
                "never_synced_confirmed": False,
                "error": unconf_err or "状態記録に失敗しました",
            }
        if has_evidence is None:
            return {**empty_result, "error": "過去の同期証拠を確認できません"}
        if has_evidence:
            return {
                "status": "unrecorded",
                "current": None,
                "previous": None,
                "last_success": {"status": "unknown", "at": None, "source": "unrecorded"},
                "abnormal_ended": False,
                "unconfirmed_stamp": None,
                "counts_known": False,
                "prev_counts_known": False,
                "prev_corrupt": False,
                "never_synced_confirmed": False,
                "error": "",
            }
        return {
            "status": "empty",
            "current": None,
            "previous": None,
            "last_success": {"status": "none", "at": None, "source": "no_history"},
            "abnormal_ended": False,
            "unconfirmed_stamp": None,
            "counts_known": False,
            "prev_counts_known": False,
            "prev_corrupt": False,
            "never_synced_confirmed": True,
            "error": "",
        }

    raw_cur = st_data.get("current")
    raw_prev = st_data.get("previous")
    cur_ok, cur_err = _validate_run_record(raw_cur, "current")
    if not cur_ok:
        return {**empty_result, "error": cur_err}
    prev_ok, prev_err = _validate_run_record(raw_prev, "previous")
    if not prev_ok:
        return {**empty_result, "error": prev_err}

    prev_ck, prev_corrupt = _inspect_run_counts(raw_prev) if isinstance(raw_prev, dict) else (False, False)
    if isinstance(raw_prev, dict) and not _dest_id_state(raw_prev, expected_partition)[0]:
        prev_corrupt = True
    if prev_corrupt:
        prev_ck = False

    if isinstance(raw_cur, dict) and raw_cur.get("state") == "同期中" and not sync_active and external_sync_possible:
        # 外部プロセス実行中または排他観測不能時は、実行中とも異常終了とも断定しない
        prev = raw_prev if prev_corrupt else (
            normalize_run_record(raw_prev, False, pending_exists) if isinstance(raw_prev, dict) else None
        )
        last_succ = _select_last_success(
            st_data, None, prev, unconf_data, True, expected_partition=expected_partition,
            prev_corrupt=prev_corrupt,
        )
        return {
            "status": "unconfirmed",
            "current": None,
            "previous": prev,
            "last_success": last_succ,
            "abnormal_ended": False,
            "unconfirmed_stamp": unconf_stamp,
            "counts_known": False,
            "prev_counts_known": prev_ck,
            "prev_corrupt": bool(prev_corrupt),
            "never_synced_confirmed": False,
            "error": "外部プロセスまたは排他状態を確認できないため、前回同期の結果・進行を確定できません",
        }

    was_abnormal = bool(isinstance(raw_cur, dict) and raw_cur.get("state") == "同期中" and not sync_active)
    cur_ck, cur_corrupt = _inspect_run_counts(raw_cur) if isinstance(raw_cur, dict) else (False, False)
    if isinstance(raw_cur, dict) and not _dest_id_state(raw_cur, expected_partition)[0]:
        cur_corrupt = True
    cur = normalize_run_record(raw_cur, sync_active, pending_exists) if isinstance(raw_cur, dict) else None
    prev = raw_prev if prev_corrupt else (
        normalize_run_record(raw_prev, False, pending_exists) if isinstance(raw_prev, dict) else None
    )
    if cur_corrupt:
        cur_ck = False
    last_succ = _select_last_success(
        st_data, cur, prev, unconf_data, is_unconfirmed or cur_corrupt,
        expected_partition=expected_partition, cur_corrupt=cur_corrupt, prev_corrupt=prev_corrupt,
    )

    if is_unconfirmed or cur_corrupt:
        return {
            "status": "unconfirmed",
            "current": None if cur_corrupt else cur,
            "previous": prev if not prev_corrupt else None,
            "last_success": last_succ,
            "abnormal_ended": False if cur_corrupt else was_abnormal,
            "unconfirmed_stamp": unconf_stamp,
            "counts_known": False if cur_corrupt else cur_ck,
            "prev_counts_known": prev_ck,
            "prev_corrupt": bool(prev_corrupt),
            "never_synced_confirmed": False,
            "error": (unconf_err or "最新の同期記録に不整合が見つかったため結果を確定できません") if cur_corrupt
            else (unconf_err or "結果記録の更新に失敗したため最新結果を確定できません"),
        }
    if cur is None:
        has_evidence = _has_prior_sync_evidence(app, report_root, state_root)
        if has_evidence is None:
            return {
                **empty_result,
                "previous": prev,
                "prev_counts_known": prev_ck,
                "prev_corrupt": bool(prev_corrupt),
                "last_success": last_succ,
                "error": "過去の同期証拠を確認できません",
            }
        eff_last = last_succ if (last_succ["status"] == "confirmed" or not has_evidence) else {
            "status": "unknown", "at": None, "source": "unrecorded",
        }
        return {
            "status": "unrecorded" if has_evidence else "empty",
            "current": None,
            "previous": prev,
            "last_success": eff_last,
            "abnormal_ended": False,
            "unconfirmed_stamp": None,
            "counts_known": False,
            "prev_counts_known": prev_ck,
            "prev_corrupt": bool(prev_corrupt),
            "never_synced_confirmed": bool((not has_evidence) and (prev is None) and eff_last.get("status") == "none"),
            "error": "",
        }
    return {
        "status": "available",
        "current": cur,
        "previous": prev,
        "last_success": last_succ,
        "abnormal_ended": was_abnormal,
        "unconfirmed_stamp": None,
        "counts_known": cur_ck,
        "prev_counts_known": prev_ck,
        "prev_corrupt": bool(prev_corrupt),
        "never_synced_confirmed": False,
        "error": "",
    }


def observe_authentication(app, consistency_status="consistent"):
    """認証設定の存在と形式のみを読み取り専用で確認する（秘密値は一切保持・表示しない）。"""
    if app is None:
        return {"status": "unavailable", "label": "認証：取得不能", "error": "アプリ設定を取得できません"}
    if consistency_status != "consistent":
        return {"status": "unavailable", "label": "認証：確認不能", "error": "設定が未確認のため認証状態を確認できません"}
    if getattr(app, "lab", None) is not None:
        return {"status": "lab", "label": "認証：ローカル試験", "error": ""}
    root = getattr(app, "root", None)
    if not isinstance(root, Path) or not root.is_absolute():
        return {"status": "unavailable", "label": "認証：取得不能", "error": "管理フォルダーを確認できません"}
    root_st, _, root_err, _ = observe_path_state(root, expect="dir")
    if root_st != "present":
        return {"status": "unavailable", "label": "認証：取得不能", "error": f"管理フォルダーを確認できません ({root_err or '不存在'})"}
    conf = root / "rclone.conf"
    conf_st, info, conf_err, _ = observe_path_state(conf, expect="file", plain_root=root)
    if conf_st == "absent":
        return {"status": "missing", "label": "認証：未設定", "error": "Google Drive の認証設定がありません"}
    if conf_st == "unavailable":
        return {"status": "unavailable", "label": "認証：取得不能", "error": f"認証ファイルを確認できません ({conf_err})"}
    if not (0 < info.st_size <= MAX_AUTH_BYTES):
        return {"status": "unavailable", "label": "認証：形式不正", "error": "認証ファイル形式またはサイズを確認してください"}
    if os.name == "posix" and (info.st_mode & 0o077 != 0 or info.st_uid != os.geteuid()):
        return {"status": "unavailable", "label": "認証：権限不正", "error": "認証ファイルの所有者・権限 600 を確認してください"}
    try:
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
    sys_groups = {k: cats for k, cats in groups.items() if k != "other"}
    active_systems = sum(
        1 for cats in sys_groups.values()
        if any(scopes[idx].get("enabled") for idxs in cats.values() for idx in idxs)
    )
    enabled_count = sum(1 for s in scopes if s.get("enabled"))

    buckets = {"roms": [], "save_state": [], "media": [], "bios": []}
    for scope in scopes:
        remote = scope.get("remote", "")
        try:
            cat = classify_remote_category(remote.removeprefix("Gaming/"))
        except (Stop, ValueError):
            cat = remote.removeprefix("Gaming/").split("/")[0]
        if cat == "roms":
            buckets["roms"].append(scope)
        elif cat in ("saves", "states"):
            buckets["save_state"].append(scope)
        elif cat in ("artwork", "metadata"):
            buckets["media"].append(scope)
        elif cat == "bios":
            buckets["bios"].append(scope)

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
        "total_systems": len(sys_groups),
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


def _evaluate_access_and_notices(app, consistency, activity, pending, receipts, history, auth, dest, conn, targets, storage,
                                 *, pending_owned_normal=False):
    notices = {}
    suppressed_notices = []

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
        active_msg = "別プロセスが認証変更を実行中です" if activity["kind_known"] else "別プロセスを実行中です（種別不明）"
        add("P_EXTERNAL_ACTIVE", "warn", active_msg,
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
        if pending_owned_normal:
            # R09 / UX-07: 自アプリ正常処理が生成した一時 pending.json の表示用警告のみ抑制し、安全判定は維持
            suppressed_notices.append("P_PENDING_INCOMPLETE")
        else:
            add("P_PENDING_INCOMPLETE", "warn", "未完了の同期処理があります",
                ["未完了の同期記録が残っているため、通常の反映・設定変更を停止しています",
                 "既存の同期確認から安全確認付きで再試行できます（未解消時は同期を停止します）"],
                action_page="confirm" if (cons_st == "consistent" and ext == "idle" and self_st == "idle") else None,
                action_label="同期確認を開く")
    elif pending["sync_pending"] == "unavailable":
        add("P_PENDING_UNAVAILABLE", "err", "未完了状態を確認できません",
            ["未完了の同期状態を確認できません（詳細は技術詳細をご確認ください）"])

    if pending["apply_interrupted"] == "present":
        scopes_txt = "、".join(pending["apply_scopes"])
        apply_act_page, apply_act_label = None, None
        if cons_st == "consistent" and ext == "idle" and self_st == "idle" and pending["sync_pending"] == "absent":
            if not any(
                (auth["status"] == "unavailable" or auth["status"] == "missing"
                 or dest["status"] == "missing"
                 or (targets["status"] == "available" and targets["enabled_count"] == 0))
                for _ in (0,)
            ):
                apply_act_page, apply_act_label = "confirm", "同期確認を開く（既存復旧確認）"
            elif receipts["status"] == "available" and receipts["count"] > 0:
                apply_act_page, apply_act_label = "receive", "反映待ち一覧を開く"
        add("P_APPLY_INTERRUPTED", "warn", "中断した反映記録があります",
            [f"未完了のセーブ反映トランザクションがあります（{scopes_txt}）",
             "既存の同期確認または反映確認から安全照合と復元（recover）を実行できます"],
            action_page=apply_act_page, action_label=apply_act_label)
    elif pending["apply_interrupted"] == "unavailable":
        add("P_APPLY_UNAVAILABLE", "err", "反映状態の保存領域を確認できません",
            ["反映状態の記録または保存フォルダーの検証に失敗しました"])

    # 2. 設定不足（profile 整合時のみ判定）
    shortages = []
    if cons_st == "consistent":
        if auth["status"] == "unavailable":
            add("S_AUTH_INVALID", "err", "認証設定ファイルの形式・権限が不正です",
                [_sanitize_notice_line(auth["error"], "認証設定ファイルの形式または権限を確認してください")],
                action_page="account" if ext == "idle" else None, action_label="Google Drive 設定を開く")
            shortages.append("S_AUTH_INVALID")
        elif auth["status"] == "missing":
            add("S_AUTH_MISSING", "warn", "Google Drive の認証設定がありません",
                [_sanitize_notice_line(auth["error"], "Google Drive の認証設定がありません")],
                action_page="account" if ext == "idle" else None, action_label="認証設定を開く")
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
            [_sanitize_notice_line(receipts["error"], "反映待ちの状態を確認できません"), "安全のため直接の反映一覧遷移を停止しています"])
    if cons_st == "consistent" and history["status"] == "unconfirmed":
        add("U_UNCONFIRMED", "warn", "最新の同期結果は未確認です",
            ["最新の同期記録を更新または確認できなかったため、過去の完了結果を最新結果として表示していません"],
            action_page="result", action_label="同期結果・履歴を確認")
    elif cons_st == "consistent" and history["status"] == "unavailable":
        add("U_HISTORY", "warn", "同期履歴を取得できません",
            [_sanitize_notice_line(history["error"], "同期履歴の記録を確認できません")],
            action_page="result", action_label="同期結果・履歴を確認")
    if storage["any_unavailable"]:
        add("U_STORAGE", "warn", "SD カード容量の一部を確認できません",
            ["マウント状態または容量値を確認してください"],
            action_page="storage", action_label="ストレージ詳細を開く")

    # 4. 過去失敗
    if cons_st == "consistent" and history["status"] == "available" and isinstance(history["current"], dict):
        cstate = history["current"].get("state")
        if cstate == "失敗":
            add("H_LAST_FAILED", "err", "前回の同期が失敗しました",
                [_sanitize_notice_line(history["current"].get("summary"), "通信・認証または設定を確認してください")],
                action_page="result", action_label="前回の同期結果を確認")
        elif cstate == "停止":
            add("H_LAST_STOPPED", "warn", "前回の同期が停止しました",
                [_sanitize_notice_line(history["current"].get("summary"), "詳細な理由を同期結果で確認してください")],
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

    # 6. 正常反映待ち（AP-09-04: 既存注意色 WARN で統一。pickles-apply 単独残存時でも一覧遷移を維持）
    if cons_st == "consistent" and receipts["status"] == "available" and receipts["count"] > 0:
        add("I_RECEIPTS_WAIT", "warn", f"反映待ちが {receipts['count']} 件あります",
            ["Drive から受信済みのセーブ・ステートを手動確認後に端末へ反映できます"],
            action_page="receive" if (ext == "idle" and self_st == "idle" and pending["sync_pending"] == "absent"
                                      and pending["apply_interrupted"] != "unavailable") else None,
            action_label="反映待ち一覧を開く")

    ordered_notices = [notices[nid] for nid in NOTICE_ORDER if nid in notices]

    # sync_access / apply_access 独立判定（pickles-apply.json 単独残存では一覧/確認入口を一律塞がない）
    preserve_block_ids = {
        "P_PROFILE_MISMATCH", "P_PROFILE_UNAVAILABLE", "P_AUTH_RECOVERY_CANDIDATE",
        "P_EXTERNAL_ACTIVE", "P_EXTERNAL_OCCUPIED", "P_EXTERNAL_STALE", "P_EXTERNAL_UNKNOWN",
        "P_PENDING_INCOMPLETE", "P_PENDING_UNAVAILABLE", "P_APPLY_UNAVAILABLE",
    }
    has_preserve_block = any(nid in notices for nid in preserve_block_ids) or (pending["sync_pending"] == "present")

    if self_st != "idle":
        sync_access = "busy"
        apply_access = "busy"
    elif (cons_st != "consistent" or ext == "unknown"
          or pending["sync_pending"] == "unavailable" or pending["apply_interrupted"] == "unavailable"):
        sync_access = "unknown"
        apply_access = "unknown"
    elif ext != "idle":
        sync_access = "blocked"
        apply_access = "blocked"
    else:
        if pending["sync_pending"] == "present" or shortages:
            sync_access = "blocked"
        else:
            sync_access = "no_known_block"

        if pending["sync_pending"] == "present":
            apply_access = "blocked"
        elif receipts["status"] == "unavailable":
            apply_access = "unknown"
        else:
            # 認証設定不備・同期先未設定・対象0・正常な pickles-apply.json 残存ではローカル反映を妨げない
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


def _invalidate_setting_dependent_parts(pending, consistency_reason):
    """T-M03 / 取得途中不成立時に認証設定を含めすべての設定依存情報を安全に無効化する。"""
    inv_pending = {
        "sync_pending": pending.get("sync_pending", "unavailable") if isinstance(pending, dict) else "unavailable",
        "sync_error": pending.get("sync_error") if isinstance(pending, dict) else consistency_reason,
        "apply_interrupted": "unavailable",
        "apply_scopes": [],
    }
    inv_receipts = {
        "status": "unavailable", "count": None, "save_count": None, "state_count": None,
        "items": [], "error": consistency_reason or "設定が未確認のため反映待ちを取得できません",
    }
    inv_history = {
        "status": "unavailable", "current": None, "previous": None,
        "last_success": {"status": "unknown", "at": None, "source": "unavailable"},
        "abnormal_ended": False, "unconfirmed_stamp": None,
        "counts_known": False, "prev_counts_known": False, "prev_corrupt": False,
        "error": consistency_reason or "設定が未確認のため履歴を取得できません",
    }
    inv_auth = {
        "status": "unavailable",
        "label": "認証：確認不能",
        "error": consistency_reason or "設定が未確認のため認証状態を確認できません",
    }
    inv_conn = {"status": "unverified", "label": "接続未確認"}
    inv_dest = {"status": "unavailable", "display": "設定を確認できません", "id_present": False}
    inv_targets = {
        "status": "unavailable", "active_systems": None, "total_systems": None,
        "enabled_count": None, "categories": {},
    }
    return inv_pending, inv_receipts, inv_history, inv_auth, inv_conn, inv_dest, inv_targets


def _path_lstat_sig(path):
    if not isinstance(path, Path):
        return ("invalid", None, None, None, None)
    try:
        info = assert_plain(path)
        sig = _stat_sig(info)
        if sig is None:
            return ("unavailable", "ファイル識別情報を取得できません", None, None, None)
        return ("present", *sig)
    except FileNotFoundError:
        return ("absent", None, None, None, None)
    except (OSError, ValueError) as exc:
        return ("unavailable", str(exc), None, None, None)


def lightweight_probe(app, *, local_activity=None, sticky_mismatch=False, status_failed=False,
                      proc_locks_path=Path("/proc/locks"), receipt_paths=(), include_pickles_lstat=False):
    """描画ループ周期内で全走査を回避するための O(1) 軽量整合・ファイル変更観測。

    全 Pickles JSON・履歴 JSON・認証 INI・baseline・scope 集計は読取・パースしない。
    """
    root = getattr(app, "root", None) if app is not None else None
    own_busy = local_activity in ("sync", "modal")
    cons = check_profile_consistency(app, sticky_mismatch=sticky_mismatch, own_busy=own_busy)
    act = observe_lock_state(root, local_activity=local_activity, proc_locks_path=proc_locks_path)
    report_root = _safe_report_root(app)
    pend_sig = _path_lstat_sig(root / "pending.json") if isinstance(root, Path) else ("invalid", None, None, None, None)
    sig_files = []
    if isinstance(root, Path):
        sig_files.extend([
            _path_lstat_sig(root / "profile.json"),
            pend_sig,
            _path_lstat_sig(root / "rclone.conf"),
        ])
    if isinstance(report_root, Path):
        sig_files.extend([
            _path_lstat_sig(report_root / STATUS_FILE),
            _path_lstat_sig(report_root / STATUS_UNCONFIRMED_FILE),
            _path_lstat_sig(report_root / "result.json"),
        ])
    seen = set()
    for extra in receipt_paths:
        if extra not in seen:
            seen.add(extra)
            sig_files.append(_path_lstat_sig(extra))
    if include_pickles_lstat and app is not None:
        state_root = _safe_state_root(app)
        if isinstance(state_root, Path):
            sig_files.append(_path_lstat_sig(state_root))
            for scope in getattr(app, "scopes", ()):
                if scope.get("format") != "pickles":
                    continue
                pair = state_root / scope["id"]
                for target in (pair, pair / "pickles-received.json", pair / "pickles-apply.json"):
                    if target not in seen:
                        seen.add(target)
                        sig_files.append(_path_lstat_sig(target))
    sig = (
        cons["status"],
        bool(cons["sticky"]),
        act["external_state"],
        act["auth_recovery_candidate"],
        act["same_inode"],
        act["holding_unknown"],
        act["kind_known"],
        bool(status_failed),
        local_activity,
        tuple(sig_files),
    )
    return {"consistency": cons, "activity": act, "pending_sig": pend_sig, "signature": sig}


def collect_home_snapshot(app, *, local_activity=None, sticky_mismatch=False, status_failed=False,
                          connection_diag=None, storage_cache=None, proc_locks_path=Path("/proc/locks"),
                          lifecycle=None, confirming=False, active_attempt=None):
    """ホーム画面および操作直前チェック用の HomeSnapshot を読み取り専用で構築する。"""
    root = getattr(app, "root", None) if app is not None else None
    own_busy = local_activity in ("sync", "modal")
    own_sync_active = local_activity == "sync"

    def _cons_key(c):
        return (c["status"], c.get("sticky"), c.get("disk_profile"))

    def _act_key(a):
        return (a["external_state"], a["auth_recovery_candidate"], a["same_inode"], a["holding_unknown"], a["kind_known"])

    def _pend_matches_sig(pend_obj, sig):
        st = pend_obj.get("sync_pending") if isinstance(pend_obj, dict) else None
        if not isinstance(sig, tuple) or not sig:
            return False
        if st == "present":
            return (
                sig[0] == "present"
                and _valid_stat_pair(sig[1:])
                and pend_obj.get("pending_stat") == sig[1:]
                and pend_obj.get("pending_lstat") == sig[1:]
            )
        if st == "absent":
            return sig[0] == "absent"
        if st == "unavailable":
            return (sig[0] in ("unavailable", "invalid")) or (
                sig[0] == "present" and _valid_stat_pair(sig[1:]) and pend_obj.get("pending_lstat") == sig[1:]
            )
        return False

    cons_stable = False
    act_stable = False
    pend_stable = False
    cons2 = None
    act2 = None
    p_sig2 = ("invalid", None, None, None, None)
    pending = receipts = history = auth = conn = dest = targets = storage = None

    for attempt in range(2):
        cons1 = check_profile_consistency(app, sticky_mismatch=sticky_mismatch, own_busy=own_busy)
        act1 = observe_lock_state(root, local_activity=local_activity, proc_locks_path=proc_locks_path)

        ext_sync_possible = (act1["external_state"] in ("active", "occupied", "unknown")) and (not act1["same_inode"])
        pending = _observe_pending(root, app, cons1["status"])
        receipts = observe_receipts(app, cons1["status"])
        history = observe_history(
            app, cons1["status"],
            sync_active=own_sync_active,
            status_failed=status_failed,
            external_sync_possible=ext_sync_possible,
        )
        auth = observe_authentication(app, cons1["status"])
        conn = observe_connection(app, cons1["status"], connection_diag)
        dest = observe_destination(app, cons1["status"], connection_diag)
        targets = observe_targets(app, cons1["status"])
        storage = storage_cache if isinstance(storage_cache, dict) else observe_storage()

        cons2 = check_profile_consistency(app, sticky_mismatch=sticky_mismatch or cons1["sticky"], own_busy=own_busy)
        act2 = observe_lock_state(root, local_activity=local_activity, proc_locks_path=proc_locks_path)
        p_sig2 = _path_lstat_sig(root / "pending.json") if isinstance(root, Path) else ("invalid", None, None, None, None)
        cons_stable = (_cons_key(cons1) == _cons_key(cons2))
        act_stable = (_act_key(act1) == _act_key(act2))
        pend_stable = _pend_matches_sig(pending, p_sig2)
        transient_disappear = (
            "消失" in str(receipts.get("error", ""))
            or "変化" in str(receipts.get("error", ""))
            or "消失" in str(history.get("error", ""))
            or "変化" in str(history.get("error", ""))
            or "消失" in str(pending.get("sync_error", ""))
            or "置き換" in str(pending.get("sync_error", ""))
        )
        if cons_stable and act_stable and pend_stable and not transient_disappear:
            break

    if not cons_stable:
        sticky_any = bool(sticky_mismatch or (cons1 and cons1.get("sticky")) or (cons2 and cons2.get("sticky")))
        consistency = {
            "status": "unavailable",
            "sticky": sticky_any,
            "reason": "取得中に設定状態が変化しました。再確認してください",
        }
    else:
        consistency = cons2

    if not act_stable:
        activity = {
            **act2,
            "external_state": "unknown",
            "auth_recovery_candidate": False,
            "detail": "取得中に排他状態が変化しました",
        }
        # 排他変化時に旧排他前提で読んだ履歴・進行状態を確定値にしない
        if isinstance(history, dict) and history.get("status") not in ("empty", "unavailable"):
            history = {
                "status": "unavailable",
                "current": None,
                "previous": history.get("previous"),
                "last_success": history.get("last_success", {"status": "unknown", "at": None, "source": "unavailable"}),
                "abnormal_ended": False,
                "unconfirmed_stamp": history.get("unconfirmed_stamp"),
                "error": "取得中に排他状態が変化したため履歴を確定できません",
            }
    else:
        activity = act2

    if not pend_stable:
        pending = {
            **pending,
            "pending_data": None,
            "pending_stat": None,
            "pending_lstat": None,
            "sync_error": "取得中に待機状態が変化しました",
        }
        if p_sig2[0] != "present":
            pending["sync_pending"] = "unavailable"

    if consistency["status"] != "consistent":
        pending, receipts, history, auth, conn, dest, targets = _invalidate_setting_dependent_parts(
            pending, consistency["reason"],
        )

    if isinstance(root, Path) and pending.get("sync_pending") == "present" and pending.get("pending_stat") is not None:
        p_sig_final = _path_lstat_sig(root / "pending.json")
        if p_sig_final[0] != "present" or p_sig_final[1:] != pending.get("pending_stat"):
            pending = {
                **pending,
                "pending_data": None,
                "pending_stat": None,
                "pending_lstat": None,
                "sync_error": "確定直前に待機ファイルが更新または置き換わりました",
            }
            if p_sig_final[0] != "present":
                pending["sync_pending"] = "unavailable"

    pending_owned_normal = verify_owned_active_pending(app, root, consistency, activity, pending, lifecycle)

    sync_access, apply_access, notices, primary, ban_line = _evaluate_access_and_notices(
        app, consistency, activity, pending, receipts, history, auth, dest, conn, targets, storage,
        pending_owned_normal=pending_owned_normal,
    )

    snap_out = {
        "sync_access": sync_access,
        "apply_access": apply_access,
        "activity": activity,
        "profile_consistency": consistency,
        "pending": pending,
        "owned_active_pending": pending_owned_normal,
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
    snap_out["execution_result"] = resolve_execution_result(
        snap_out, confirming=confirming, active_attempt=active_attempt, app=app,
    )
    return snap_out
