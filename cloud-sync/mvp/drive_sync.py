"""Google Drive Sync の手動同期。rclone が転送と退避を担当する。"""
import argparse
import configparser
from contextlib import contextmanager
import hashlib
from http.client import HTTPSConnection, HTTPException
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import stat
import subprocess
import threading
import time
import unicodedata
import uuid
from urllib.parse import quote

from local_bisync import assert_plain, exclusive, plain_chain, safe_slug

MARKER = "RCLONE_TEST"
CATEGORIES = {
    "roms": ("roms",),
    "bios": ("muos/bios",),
    "saves": ("muos/save/file", "muos/pickles/sram"),
    "states": ("muos/save/state", "muos/pickles/state"),
    "artwork": ("muos/info/catalogue",),
    "metadata": ("muos/info/catalogue", "muos/info/name"),
    "configs": ("muos/info/config",),
}
EXTENSIONS = {
    "roms": "zip 7z nes sfc smc gb gbc gba md gen sms gg pce bin cue chd iso pbp nds n64 z64 v64 m3u",
    "bios": "bin rom bios img pce dat fd zip",
    "saves": "srm sav eep fla sra mpk ram nv rtc mcr",
    "states": "state st0",
    "artwork": "png jpg jpeg webp svg gif mp4",
    "metadata": "txt json",
    "configs": "cfg opt rmp",
}
CONFLICT = re.compile(r"\.gds-conflict[0-9]+$", re.IGNORECASE)
FINGERPRINT = re.compile(r"[0-9a-f]{64}")
STATUS_FILE = "sync-status.json"
STATUS_UNCONFIRMED_FILE = "sync-status-unconfirmed.json"
FAILURE_HINTS = (
    "rclone が停止しました", "タイムアウト", "空き容量", "認証", "接続",
    "確認できません", "取得できません", "一致しません", "rclone の必須オプション", "破損", "壊れ",
)


def _wifi_operstate():
    """実機の無線 LAN 状態を非破壊で読み取る（不明時は 'unknown'）。"""
    try:
        wlan = Path("/sys/class/net/wlan0/operstate")
        if wlan.is_file():
            st = wlan.read_text(encoding="ascii", errors="replace").strip().lower()
            return "up" if st == "up" else "down"
    except OSError:
        pass
    return "unknown"


def _classify_rclone_stderr(raw_stderr):
    """#7: rclone の標準エラーから非機密な接続障害分類のみを返す（生文字・ローカル障害誤認なし）。"""
    if not raw_stderr:
        return ""
    if isinstance(raw_stderr, bytes):
        txt = raw_stderr[:4096].decode("utf-8", errors="replace")
    else:
        txt = str(raw_stderr)[:4096]
    low = txt.casefold()
    if any(k in low for k in (
        "no such host", "temporary failure in name resolution", "name or service not known",
        "could not resolve host", "server misbehaving", "nodename nor servname", "dial tcp: lookup",
    )):
        return "DNS 名前解決異常"
    if any(k in low for k in (
        "invalid_grant", "invalid_client", "401 unauthorized", "unauthorized_client",
        "googleapi: error 401", "http/1.1 401", "http/2 401",
    )):
        return "Google Drive 認証異常"
    if any(k in low for k in (
        "network is unreachable", "connection refused", "connection reset",
        "i/o timeout", "context deadline exceeded", "tls handshake timeout",
        "connection timed out", "no route to host", "dial tcp", "unexpected eof",
    )):
        return "ネットワーク通信異常"
    if any(k in low for k in (
        "403 forbidden", "insufficientpermissions", "ratelimitexceeded", "userratelimitexceeded",
        "dailylimitexceeded", "storagequotaexceeded", "429 too many requests",
        "500 internal server error", "502 bad gateway", "503 service unavailable", "504 gateway timeout",
        "backenderror", "googleapi: error 403", "googleapi: error 429",
        "googleapi: error 500", "googleapi: error 502", "googleapi: error 503", "googleapi: error 504",
    )):
        return "Google Drive 側の権限・サービス異常"
    return ""


def timestamp_text(epoch=None):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(epoch))


SCOPE_OUTCOMES = (
    "synced",         # 通常同期完了（bisync 実行・成功。ファイル変更の有無は問わない）
    "unchanged",      # 変更なし（同期省略）
    "pending_apply",  # 反映待ち（Pickles 受信版保護中）
    "stopped",        # 停止
    "failed",         # 失敗
    "not_run",        # 未実施
    "running",        # 処理中
    "queued",         # 処理待ち
)


def classify_scope_outcome(entry):
    """個別範囲レコード（現行・旧形式双方）を一意の 8 分類キーへ写像する。"""
    if not isinstance(entry, dict):
        return "stopped"
    explicit = entry.get("outcome")
    if explicit in SCOPE_OUTCOMES:
        return explicit
    state = entry.get("state")
    stage = entry.get("stage", "")
    detail = entry.get("detail") if isinstance(entry.get("detail"), dict) else {}
    if state in ("待機中", "処理待ち"):
        return "queued"
    if state in ("同期中", "処理中"):
        return "running"
    if state == "変更なし" or bool(entry.get("skipped")) or bool(detail.get("skipped")) or stage == "同期省略":
        return "unchanged"
    if (state == "反映待ち" or stage == "Pickles 受信版の反映待ち"
            or detail.get("status") == "Pickles 受信版の反映待ち"):
        return "pending_apply"
    if state == "未実施" or (state == "停止" and stage in ("未実施で停止", "未実施")):
        return "not_run"
    if state == "失敗":
        return "failed"
    if state == "停止":
        return "stopped"
    if state == "完了":
        return "synced"
    return "stopped"


def summarize_scope_counts(scopes):
    """個別範囲一覧を正本として集計 counts 辞書を生成する。"""
    counts = {"total": 0, **{key: 0 for key in SCOPE_OUTCOMES}}
    if not isinstance(scopes, list):
        return counts
    for item in scopes:
        if not isinstance(item, dict):
            continue
        counts["total"] += 1
        counts[classify_scope_outcome(item)] += 1
    return counts


def normalize_run_record(run_data, active, pending_exists):
    """同期実行レコードを正規化し、異常終了後の未完了項目・集計値を整合させる。"""
    if not isinstance(run_data, dict):
        return None
    raw_scopes = run_data.get("scopes") if isinstance(run_data.get("scopes"), list) else []
    clean_scopes = [item for item in raw_scopes if isinstance(item, dict)]
    if run_data.get("state") == "同期中" and not active:
        normalized_scopes = []
        for item in clean_scopes:
            kind = classify_scope_outcome(item)
            if kind == "running":
                normalized_scopes.append({
                    **item,
                    "outcome": "stopped",
                    "state": "停止",
                    "stage": "異常終了・未完了",
                })
            elif kind == "queued":
                normalized_scopes.append({
                    **item,
                    "outcome": "not_run",
                    "state": "停止",
                    "stage": "未実施で停止",
                })
            else:
                normalized_scopes.append({**item, "outcome": kind})
        return {
            **run_data,
            "state": "停止",
            "summary": ("前回の同期が異常終了しました（pending.json を確認してください）"
                        if pending_exists else "前回の同期は完了せずに終了しました"),
            "finished_at": run_data.get("finished_at"),
            "scopes": normalized_scopes,
            "counts": summarize_scope_counts(normalized_scopes),
        }
    normalized_scopes = [{**item, "outcome": classify_scope_outcome(item)} for item in clean_scopes]
    return {
        **run_data,
        "scopes": normalized_scopes,
        "counts": summarize_scope_counts(normalized_scopes),
    }


def classify_stop(error):
    text = str(error)
    if "中断" in text:
        return "停止"
    if not isinstance(error, Stop):
        return "失敗"
    return "失敗" if any(hint in text for hint in FAILURE_HINTS) else "停止"


class SyncLifecycleTracker:
    """R09/R11: 同期ワーカーの実行ライフサイクルと生成した pending.json をメモリ上で識別する。"""

    def __init__(self, on_event=None):
        self._lock = threading.Lock()
        self._on_event = on_event
        self._state = {
            "attempt_active": False,
            "run_id": None,
            "destination_id": None,
            "drive": None,
            "scope_id": None,
            "phase": "idle",
            "pending_active": False,
            "pending_payload": None,
            "pending_stat": None,
            "stop_phase": None,
            "final_state": None,
            "recording_failed": False,
        }

    def emit(self, event_kind, **fields):
        try:
            with self._lock:
                st = self._state
                if event_kind == "run_started":
                    st.update({
                        "attempt_active": True,
                        "run_id": fields.get("run_id"),
                        "destination_id": fields.get("destination_id"),
                        "drive": None,
                        "scope_id": None,
                        "phase": "run_started",
                        "pending_active": False,
                        "pending_payload": None,
                        "pending_stat": None,
                        "stop_phase": None,
                        "final_state": None,
                        "recording_failed": False,
                    })
                elif event_kind == "destination_confirmed":
                    st["drive"] = fields.get("drive")
                    st["phase"] = "destination_confirmed"
                elif event_kind == "scope_started":
                    st["scope_id"] = fields.get("scope_id")
                    st["phase"] = "scope_started"
                elif event_kind == "pending_created":
                    st["scope_id"] = fields.get("scope_id")
                    st["phase"] = fields.get("phase", "bisync")
                    st["pending_active"] = True
                    payload = fields.get("pending_payload")
                    st["pending_payload"] = dict(payload) if isinstance(payload, dict) else None
                    st["pending_stat"] = fields.get("pending_stat")
                elif event_kind == "pending_removed":
                    st["phase"] = "pending_removed"
                    st["pending_active"] = False
                    st["pending_payload"] = None
                    st["pending_stat"] = None
                elif event_kind == "run_finished":
                    st["attempt_active"] = False
                    st["phase"] = "finished"
                    st["pending_active"] = False
                    st["pending_payload"] = None
                    st["pending_stat"] = None
                    st["stop_phase"] = fields.get("stop_phase")
                    st["final_state"] = fields.get("final_state")
                    st["recording_failed"] = bool(fields.get("recording_failed"))
                snap = self._copy_locked()
            if callable(self._on_event):
                self._on_event(event_kind, snap)
        except Exception:
            pass

    def _copy_locked(self):
        st = dict(self._state)
        if isinstance(st.get("pending_payload"), dict):
            st["pending_payload"] = dict(st["pending_payload"])
        return st

    def snapshot(self):
        try:
            with self._lock:
                return self._copy_locked()
        except Exception:
            return {"attempt_active": False, "pending_active": False, "phase": "error"}

    def reset(self):
        try:
            with self._lock:
                self._state.update({
                    "attempt_active": False, "run_id": None, "destination_id": None,
                    "drive": None, "scope_id": None, "phase": "idle",
                    "pending_active": False, "pending_payload": None, "pending_stat": None,
                    "stop_phase": None, "final_state": None, "recording_failed": False,
                })
        except Exception:
            pass


def _pid_running(pid):
    if pid <= 0:
        return False
    if os.name == "posix":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False
        stat_path = Path(f"/proc/{pid}/stat")
        if stat_path.exists():
            try:
                text = stat_path.read_text(encoding="ascii", errors="replace")
                rparen = text.rfind(")")
                if rparen != -1:
                    fields = text[rparen + 2:].split()
                    if fields and fields[0] in ("Z", "X"):
                        return False
            except OSError:
                pass
        return True
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return kernel32.GetLastError() == 5
        try:
            code = wintypes.DWORD()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == 259
            return False
        finally:
            kernel32.CloseHandle(handle)
    return False


def sync_lock_active(root):
    lock = root / "sync.lock"
    if not os.path.lexists(lock):
        return False
    try:
        info = assert_plain(lock)
        text = lock.read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        return True
    if not text:
        return (time.time() - info.st_mtime) < 5
    try:
        pid = int(text)
    except ValueError:
        return True
    return _pid_running(pid)


def read_status_safe(path):
    if not os.path.lexists(path):
        return {}
    assert_plain(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_sync_status(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        temp.unlink()
    except FileNotFoundError:
        pass
    try:
        with temp.open("x", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(8):
            try:
                temp.replace(path)
                break
            except PermissionError:
                if os.name != "nt" or attempt == 7:
                    raise
                time.sleep(0.01)
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass
    flush_directory(path.parent)


def endpoint_fingerprint(account, folder):
    return hashlib.sha256(json.dumps([account, folder]).encode("utf-8")).hexdigest()


def destination_state(root, fingerprint):
    return root / "destinations" / fingerprint[:24]


class Stop(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise Stop(message)


def durable(path, value):
    temp = path.with_name(path.name + ".tmp")
    with temp.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    temp.replace(path)
    flush_directory(path.parent)


def flush_directory(path):
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def read(path):
    assert_plain(path)
    return json.loads(path.read_text(encoding="utf-8"))


def validate_name(name):
    path = PurePosixPath(name)
    require(path.parts and path.as_posix() == name and not path.is_absolute()
            and all(part not in (".", "..") and not part.endswith((".", " ")) for part in path.parts)
            and not any(c in '\\:*?"<>|' or ord(c) < 32 for c in name),
            "端点に扱えない名前があります")


def check_spelling(name, spellings):
    path = PurePosixPath(name)
    for part in (path, *path.parents):
        key = unicodedata.normalize("NFC", str(part)).casefold()
        require(spellings.setdefault(key, part) == part, "大文字・小文字または文字表記が衝突しています")


def digest(path, algorithm="sha256"):
    if os.name == "nt" and len(str(path)) >= 240:
        path = Path(chr(92) * 2 + "?" + chr(92) + str(path))
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, algorithm).hexdigest()


def classify_remote_category(remote, *, require_gaming=False):
    """Drive 側パス（共通ストレージ構成 v0.4 および旧構成）を内部カテゴリへ解決する。"""
    validate_name(remote)
    parts = PurePosixPath(remote).parts
    if require_gaming:
        require(parts and parts[0] == "Gaming", "試験用の Drive パスは Gaming/ から指定してください")
        parts = parts[1:]
    require(parts, "Drive 側の対応付けが不正です")
    head = parts[0]
    if head in ("system", "bios"):
        require(len(parts) == 1, "Drive 側の対応付けが不正です")
        return "bios"
    if head == "muos":
        require(len(parts) == 4 and parts[1] == "catalogue" and parts[3] in ("box", "preview", "text"),
                "Drive 側の対応付けが不正です")
        safe_slug(parts[2])
        return "metadata" if parts[3] == "text" else "artwork"
    if head in ("config", "configs"):
        require(len(parts) >= 2, "Drive 側の対応付けが不正です")
        for part in parts[1:]:
            safe_slug(part)
        return "configs"
    require(head in CATEGORIES and len(parts) >= 2, "Drive 側の対応付けが不正です")
    for part in parts[1:]:
        safe_slug(part)
    return head


def logical_scope_slot(remote, *, require_gaming=False):
    """旧パスと v0.4 新パスが同一論理資産を指す場合の識別キーを返す（同時書込み・重複防止用）。"""
    parts = PurePosixPath(str(remote or "")).parts
    if parts and parts[0] == "Gaming":
        parts = parts[1:]
    elif require_gaming:
        return None
    if not parts:
        return None
    head = parts[0]
    if head in ("system", "bios"):
        return ("bios",)
    if head == "muos" and len(parts) == 4 and parts[1] == "catalogue":
        kind = parts[3].casefold()
        sub = "text" if kind == "text" else "image"
        return ("catalogue", sub, parts[2].casefold(), *(() if kind == "text" else (kind,)))
    if head == "artwork" and len(parts) >= 2 and parts[1] == "muos":
        if len(parts) == 2:
            return ("catalogue", "image")
        if len(parts) == 3:
            return ("catalogue", "image", parts[2].casefold())
        return ("catalogue", "image", parts[2].casefold(), parts[3].casefold())
    if head == "metadata" and len(parts) >= 2 and parts[1] == "muos":
        if len(parts) == 2:
            return ("catalogue", "text")
        return ("catalogue", "text", parts[2].casefold())
    return None


def _slot_conflicts(existing, candidate):
    return any(
        slot[:min(len(slot), len(candidate))] == candidate[:min(len(slot), len(candidate))]
        for slot in existing
    )


def has_overlap(paths):
    for index, path in enumerate(paths):
        for other in paths[:index]:
            if path == other or path in other.parents or other in path.parents:
                return True
    return False


def game_idle():
    # 外部エミュレータも含め、既存の mux アプリ専用起動境界を前提とする。
    launchers = (b"/google-drive-sync/mux_launch.sh", b"/google-drive-sync-production/mux_launch.sh")
    launched = False
    pid = os.getppid()
    while pid > 1:
        status = Path(f"/proc/{pid}/status").read_text()
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        launched |= any(arg.endswith(launchers) for arg in argv[:2])
        pid = int(re.search(r"^PPid:\s+(\d+)", status, re.M)[1])
    require(launched, "muOS アプリメニューから起動してください")
    for comm in Path("/proc").glob("[0-9]*/comm"):
        try:
            name = comm.read_text().strip().lower()
        except FileNotFoundError:
            continue
        require(not re.search(r"retroarch|muxretro|pickles|drastic|ppsspp|scummvm|flycast|mupen|mgba|portmaster",
                              name), "ゲームを終了してから同期してください")


def _case_insensitive_ext_rule(ext):
    return "+ **." + "".join(f"[{char}{char.upper()}]" if char.isalpha() else char for char in ext)


class App:
    def __init__(self, root, *, lab=None, guard=game_idle):
        plain_chain(Path(root.anchor), root)
        self.root, self.lab, self.guard = root, lab, guard
        if lab is None:
            require(os.name == "posix" and root.stat().st_mode & 0o077 == 0,
                    "管理フォルダーの権限を 700 にしてください")
        self.profile = read(root / "profile.json")
        require(self.profile["model"] == "rg35xxh", "端末機種が一致しません")
        self.device = safe_slug(self.profile["device"])
        partition = self.profile.get("state_partition")
        previous = self.profile.get("previous_destinations", [])
        require(isinstance(previous, list) and all(isinstance(key, str) and FINGERPRINT.fullmatch(key)
                                                   for key in previous), "接続先の保全記録が不正です")
        legacy = self.profile.get("legacy_destination")
        if legacy is not None:
            require(self.production and isinstance(legacy, str) and FINGERPRINT.fullmatch(legacy)
                    and partition is not None and (legacy == partition or legacy in previous),
                    "初期接続先の状態領域が不正です")
        synced = self.profile.get("synced_scopes")
        if synced is not None:
            require(self.production and isinstance(synced, dict)
                    and all(isinstance(key, str) and FINGERPRINT.fullmatch(key)
                            and isinstance(values, list) and len(set(values)) == len(values)
                            and all(isinstance(item, str) and bool(item) for item in values)
                            for key, values in synced.items()),
                    "接続先の同期履歴記録が不正です")
            if partition is not None:
                require(set(synced) <= {partition, *previous}, "接続先の同期履歴記録が不正です")
        if partition is not None:
            require(self.production and isinstance(partition, str) and FINGERPRINT.fullmatch(partition)
                    and partition not in previous and previous, "接続先の状態領域が不正です")
            for path in (root / "destinations", self.state_root):
                if os.path.lexists(path):
                    require(stat.S_ISDIR(assert_plain(path).st_mode), "接続先の状態領域を確認してください")
        self.scopes = self.profile["scopes"]
        self.rc = Path(self.profile["rclone"])
        require(self.rc.is_absolute() and self.rc.is_file(), "rclone を確認してください")
        self.config = root / "rclone.conf"
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("RCLONE_")}
        self._bisync_verified = False
        self.validate_scopes(self.scopes)

    def validate_scopes(self, scopes):
        """プロファイル内の全同期範囲定義を一括検証し、旧新競合・重複・境界違反を拒否する。"""
        ids, locals_, remotes, slots, config_gens = [], [], [], set(), set()
        for scope in scopes:
            ids.append(safe_slug(scope["id"]))
            require(type(scope["enabled"]) is bool, "有効状態が不正です")
            require(isinstance(scope.get("label", scope["id"]), str), "表示名が不正です")
            if "extensions" in scope:
                exts = scope["extensions"]
                require(isinstance(exts, list) and bool(exts)
                        and all(isinstance(e, str) and re.fullmatch(r"[a-z0-9]{1,10}", e) for e in exts),
                        "拡張子の指定が不正です")
            local, remote = self.endpoints(scope)
            remote_parts = PurePosixPath(scope["remote"]).parts
            head = (remote_parts[1] if (not self.production and remote_parts and remote_parts[0] == "Gaming"
                                         and len(remote_parts) > 1)
                    else (remote_parts[0] if remote_parts else ""))
            if head in ("config", "configs"):
                config_gens.add(head)
            slot = logical_scope_slot(scope["remote"], require_gaming=not self.production)
            if slot is not None:
                require(not _slot_conflicts(slots, slot), "旧構成と v0.4 共通ストレージ構成の範囲が競合しています")
                slots.add(slot)
            locals_.append(PurePosixPath(str(local).casefold()))
            remotes.append(PurePosixPath(scope["remote"].casefold()))
        require(len(config_gens) <= 1, "旧構成と v0.4 共通ストレージ構成の設定領域が競合しています（configs/ と config/ は併用できません）")
        require(len(ids) == len(set(ids)) and not has_overlap(locals_) and not has_overlap(remotes),
                "同期対象の範囲が重複しています")

    @property
    def production(self):
        return self.root.name == "google-drive-sync-production"

    @property
    def is_legacy_state(self):
        partition = self.profile.get("state_partition")
        return not partition or partition == self.profile.get("legacy_destination")

    @property
    def state_root(self):
        return self.root / self.device if self.is_legacy_state else destination_state(
            self.root, self.profile["state_partition"])

    @property
    def report_root(self):
        return self.root if self.is_legacy_state else self.state_root

    def require_current_profile(self):
        require(read(self.root / "profile.json") == self.profile,
                "設定が変わりました。アプリを開き直してください")

    def verify_bisync_options(self):
        """同一同期実行内で rclone bisync の必須オプション対応を初回のみ検証する。"""
        if self._bisync_verified:
            return
        help_text = self.call("bisync", "--help", output=True)
        require(all(flag in help_text for flag in
                    (b"--check-access", b"--backup-dir1", b"--backup-dir2", b"--conflict-suffix",
                     b"--max-delete", b"--compare")), "rclone の必須オプションが不足しています")
        self._bisync_verified = True

    def remote_category(self, scope):
        return classify_remote_category(scope["remote"], require_gaming=not self.production)

    def endpoints(self, scope):
        category = self.remote_category(scope)
        local = Path(scope["local"])
        if self.lab is None:
            folded = PurePosixPath(local.as_posix().casefold())
            roots = [PurePosixPath(mount) / prefix
                     for mount in ("/mnt/mmc", "/mnt/sdcard") for prefix in CATEGORIES[category]]
            if category == "configs":
                roots.append(PurePosixPath("/opt/muos/share/info/config"))
            require(local.is_absolute() and ".." not in local.parts and
                    any(folded.is_relative_to(root) and (folded != root or category == "bios")
                        for root in roots), "端末側の対応付けが不正です")
        else:
            require(local.is_absolute() and local.is_relative_to(self.lab / "local"),
                    "試験用の端点が不正です")
        pickles = "pickles" in [part.casefold() for part in local.parts]
        require(pickles == (scope.get("format") == "pickles") or self.lab is not None,
                "Pickles は保存データ一式の同期を指定してください")
        if scope.get("format") == "pickles":
            require(category in ("saves", "states"), "Pickles の範囲が不正です")
        require(not has_overlap([PurePosixPath(str(local)), PurePosixPath(str(self.root))]),
                "同期範囲に管理フォルダーが含まれています")
        r_parts = PurePosixPath(scope["remote"]).parts
        if not self.production and r_parts and r_parts[0] == "Gaming":
            r_parts = r_parts[1:]
        if r_parts and r_parts[0] == "muos":
            remote_kind = r_parts[3].casefold()
            require(local.name.casefold() == remote_kind,
                    "Catalogue の保存先種別（box/preview/text）が端末と Drive で一致しません")
            if self.lab is None:
                relative = [part.casefold() for part in local.parts]
                require(len(relative) == 8 and relative[3:6] == ["muos", "info", "catalogue"],
                        "端末側の Catalogue 保存先階層が不正です")
            if remote_kind == "text":
                require(scope.get("catalogue_text") is True and "files" not in scope,
                        "ゲーム説明の Catalogue 範囲が不正です")
        elif r_parts and r_parts[0] == "artwork" and len(r_parts) >= 2 and r_parts[1] == "muos":
            if len(r_parts) >= 4 and r_parts[3].casefold() in ("box", "preview"):
                if (self.lab is None or local.name.casefold() in ("box", "preview", "text")
                        or any(part.casefold() == "catalogue" for part in local.parts)):
                    require(local.name.casefold() == r_parts[3].casefold(),
                            "Catalogue の保存先種別（box/preview/text）が端末と Drive で一致しません")
            elif len(r_parts) <= 3 and local.name.casefold() in ("box", "preview", "text"):
                require(False, "Catalogue の保存先種別（box/preview/text）が端末と Drive で一致しません")
        if scope.get("catalogue_text") is True:
            relative = [part.casefold() for part in local.parts]
            valid_prod = len(relative) == 8 and relative[3:6] == ["muos", "info", "catalogue"]
            valid_lab = self.lab is not None and len(relative) >= 3 and relative[-3] == "catalogue"
            require(category == "metadata" and (valid_prod or valid_lab) and relative[-1] == "text"
                    and "files" not in scope, "ゲーム説明の Catalogue 範囲が不正です")
        elif category in ("configs", "metadata"):
            require(isinstance(scope.get("files"), list) and bool(scope["files"]),
                    "メタデータ・個別設定はファイルを明示してください")
            for name in scope["files"]:
                validate_name(name)
                require(not any(c in name for c in "[]{}") and
                        not any(part.startswith(".") for part in PurePosixPath(name).parts) and
                        Path(name).suffix.lstrip(".").lower() in EXTENSIONS[category].split() and
                        not re.search(
                            r"(^|/)(retroarch\.cfg|retroarch-keychain\.cfg|.*keychain.*\.cfg|"
                            r"config\.json|core\.json|rclone\.conf|auth-import\.conf)$",
                            name, re.I,
                        ),
                        "個別ファイルの指定が不正です")
        return local, "drive:" + scope["remote"] if self.lab is None else str(self.lab / "remote" / scope["remote"])

    def authenticate(self, config_path=None, *, exact_destination=False):
        config_path = config_path or self.config
        require(config_path.exists(), "認証設定がありません。アカウント設定から取り込んでください")
        status = assert_plain(config_path)
        require(stat.S_ISREG(status.st_mode), "rclone 設定が不正です")
        if self.lab is not None:
            require(status.st_size == 0, "試験用 rclone 設定は空にしてください")
            return
        require(status.st_mode & 0o077 == 0 and status.st_uid == os.geteuid(),
                "認証ファイルの所有者と権限 600 を確認してください")
        config = configparser.ConfigParser(interpolation=None)
        try:
            with config_path.open(encoding="utf-8") as handle:
                config.read_file(handle)
        except (configparser.Error, UnicodeError):
            raise Stop("rclone 設定の形式を確認してください") from None
        keys = {"type", "scope", "client_id", "client_secret", "token"}
        require(config.sections() == ["drive"] and not config.defaults()
                and keys <= config["drive"].keys() <= keys | {"root_folder_id"}
                and config["drive"]["type"] == "drive" and config["drive"]["scope"] == "drive"
                and all(config["drive"][key] for key in keys), "利用者自身の Drive 認証を設定してください")

        if self.production:
            expected = self.profile.get("production_root_id")
            permitted = {expected}
            if self.profile.get("state_partition") and not exact_destination:
                original = self.profile.get("credential_root_id")
                require(isinstance(original, str) and re.fullmatch(r"[A-Za-z0-9_-]{10,}", original),
                        "元の認証設定の同期先を確認してください")
                permitted.add(original)
            require(isinstance(expected, str) and re.fullmatch(r"[A-Za-z0-9_-]{10,}", expected)
                    and config["drive"].get("root_folder_id") in permitted,
                    "本番用プロファイルと認証設定の専用ルート ID を照合してください")
            test_config = self.root.with_name("google-drive-sync") / "rclone.conf"
            if test_config.exists():
                test = configparser.ConfigParser(interpolation=None)
                try:
                    with test_config.open(encoding="utf-8") as handle:
                        test.read_file(handle)
                except (configparser.Error, UnicodeError):
                    raise Stop("試験用 Drive ルートを確認してください") from None
                require(expected != test.get("drive", "root_folder_id", fallback=""),
                        "本番用と試験用で同じ Drive ルートを使用できません")
        return config["drive"]

    @contextmanager
    def drive_metadata(self):
        # rclone に通常のトークン更新を任せ、接続先の照会には更新後の値を使う。
        self.authenticate()
        self.call("about", "drive:", "--json")
        config = self.authenticate()
        try:
            token = json.loads(config["token"])["access_token"]
        except (ValueError, KeyError, TypeError):
            raise Stop("Drive の認証を確認できません") from None
        require(isinstance(token, str) and bool(token), "Drive の認証を確認できません")
        try:
            connection = HTTPSConnection("www.googleapis.com", timeout=10)
            try:
                def get(path):
                    connection.request("GET", path, headers={"Authorization": "Bearer " + token})
                    response = connection.getresponse()
                    if response.status != 200:
                        if response.status == 401:
                            raise Stop("Drive の接続先を確認できません（Google Drive 認証異常: HTTP 401）")
                        if response.status in (403, 429) or response.status >= 500:
                            raise Stop(f"Drive の接続先を確認できません（Google Drive 側の権限・サービス異常: HTTP {response.status}）")
                        raise Stop(f"Drive の接続先を確認できません（HTTP {response.status}）")
                    result = json.loads(response.read(65536))
                    require(isinstance(result, dict), "Drive の応答を確認できません")
                    return result

                yield get, config
            finally:
                connection.close()
        except socket.gaierror:
            detail = "Wi-Fi 未接続" if (self.lab is None and _wifi_operstate() == "down") else "DNS 名前解決異常"
            raise Stop(f"Drive の接続先を確認できません（{detail}）") from None
        except (OSError, HTTPException, TimeoutError):
            detail = "Wi-Fi 未接続" if (self.lab is None and _wifi_operstate() == "down") else "ネットワーク通信異常"
            raise Stop(f"Drive の接続先を確認できません（{detail}）") from None
        except (ValueError, KeyError, TypeError):
            raise Stop("Drive の接続先を確認できません") from None

    def drive_fingerprint(self, *, details=False):
        if self.lab is not None:
            return "local-lab"

        with self.drive_metadata() as (get, config):
            info = get("/drive/v2/about?fields=permissionId,rootFolderId")
            account, root = info["permissionId"], info["rootFolderId"]
            configured = self.profile.get("production_root_id") if self.profile.get("state_partition") else config.get(
                "root_folder_id", "")
            my_drive = root
            if configured and configured != "root":
                fields = "id,mimeType,trashed,name,parents,driveId" if details else "id,mimeType,trashed"
                folder = get("/drive/v3/files/" + quote(configured, safe="")
                             + "?fields=" + fields + "&supportsAllDrives=true")
                require(folder["id"] == configured
                        and folder["mimeType"] == "application/vnd.google-apps.folder"
                        and folder.get("trashed") is False, "Drive のルートを確認できません")
                root = folder["id"]
            require(all(isinstance(value, str) and value for value in (account, root)),
                    "Drive の接続先を確認できません")
            fingerprint = endpoint_fingerprint(account, root)
            require(not self.profile.get("state_partition") or fingerprint == self.profile["state_partition"],
                    "現在の接続先と同期状態が一致しません")
            if details:
                user = get("/drive/v3/about?fields=user(emailAddress)")["user"]
                rows = ["認証状態  接続済み", "Google アカウント  " + user.get("emailAddress", "非公開"),
                        "OAuth クライアント ID  ****" + config["client_id"][:4]]
                if root == my_drive:
                    return rows + ["同期先  マイドライブ"]
                rows += ["同期フォルダー  " + folder["name"]]
                names = []
                visited = {root}
                while not folder.get("driveId") and len(visited) <= 16:
                    parents = folder.get("parents", [])
                    if len(parents) != 1 or parents[0] in visited:
                        break
                    parent = parents[0]
                    if parent == my_drive:
                        return rows + ["配置  マイドライブ", *reversed(names)]
                    visited.add(parent)
                    folder = get("/drive/v3/files/" + quote(parent, safe="")
                                 + "?fields=name,parents,driveId&supportsAllDrives=true")
                    names.append(folder["name"])
                return rows + ["配置  マイドライブ内の親を確認できません"]
            return fingerprint

    def call(self, *args, output=False, missing=False, timeout=60):
        root_override = []
        if self.lab is None and self.profile.get("state_partition"):
            root_override = ["--drive-root-folder-id", self.profile["production_root_id"]]
        result = subprocess.run([str(self.rc), "--config", str(self.config), "--cache-dir",
                                 str(self.root / "cache"), "--low-level-retries", "2", "--retries", "1",
                                 "--contimeout", "10s", "--timeout", "30s", "--log-level", "ERROR",
                                 *root_override, *map(str, args)], env=self.env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE if output else subprocess.DEVNULL,
                                stderr=subprocess.PIPE, timeout=timeout,
                                pass_fds=(self.auth_guard_fd,) if hasattr(self, "auth_guard_fd") else ())
        if missing and result.returncode == 3:
            return None
        if result.returncode != 0:
            cause = _classify_rclone_stderr(getattr(result, "stderr", None))
            if self.lab is None and _wifi_operstate() == "down" and cause in ("DNS 名前解決異常", "ネットワーク通信異常"):
                cause = "Wi-Fi 未接続"
            suffix = f"（{cause}）" if cause else ""
            require(False, f"rclone が停止しました（終了コード {result.returncode}）{suffix}")
        return result.stdout

    def connection_details(self):
        with exclusive(self.root):
            self.require_current_profile()
            if self.lab is not None:
                self.authenticate()
                return ["認証状態  ローカル試験",
                        "Google アカウント  使用しません",
                        "同期先  隔離したローカル端点"]
            return self.drive_fingerprint(details=True)

    def connect(self):
        with exclusive(self.root):
            self.require_current_profile()
            self.authenticate()
            if self.lab is None:
                self.drive_fingerprint()
            else:
                self.call("lsjson", self.lab / "remote", "--max-depth", 1)

    def inventory(self, endpoint, filters=None, missing=False):
        options = ["--filter-from", filters] if filters is not None else []
        raw = self.call("lsjson", endpoint, "-R", "--hash", "--hash-type", "MD5",
                        *options, output=True, missing=missing, timeout=900)
        if raw is None:
            return None
        entries, spellings, result = set(), {}, {}
        for item in json.loads(raw):
            name = item["Path"]
            validate_name(name)
            require(name not in entries, "Drive に同名の項目があります")
            entries.add(name)
            check_spelling(name, spellings)
            if not item["IsDir"]:
                md5 = {key.lower(): value for key, value in item.get("Hashes", {}).items()}.get("md5")
                require(isinstance(md5, str) and re.fullmatch("[0-9a-f]{32}", md5)
                        and item["Size"] >= 0, "MD5 を確認できない項目があります")
                result[name] = [item["Size"], md5]
        require(not any(str(parent) in result for name in entries for parent in PurePosixPath(name).parents),
                "ファイルとフォルダーの名前が衝突しています")
        return result

    def filter_text(self, scope):
        category = self.remote_category(scope)
        if scope.get("format") == "pickles":
            return "+ /RCLONE_TEST\n+ /pickles.tar\n+ /pickles.tar.gds-conflict[0-9]*\n- **\n"
        rules = ["+ /" + MARKER, "+ **.gds-conflict[0-9]*",
                 "- **/rclone.conf", "- **/retroarch.cfg", "- **/core.json", "- **/config.json",
                 "- **/.*", "- **/.*/**", "- **/cache/**", "- **/logs/**", "- **/log/**"]
        if scope.get("catalogue_text") is True:
            rules.append("+ /*.txt")
        elif category == "configs":
            rules += [
                "- **/auth-import.conf", "- **/retroarch-keychain.cfg", "- **/*keychain*",
                "- **/*.conf", "- **/*.key",
            ]
            rules += ["+ /" + file for file in sorted(set(scope["files"]))]
        elif category == "metadata":
            rules += ["+ /" + file for file in sorted(set(scope["files"]))]
        elif self.production and scope["remote"] == "roms/ps1":
            rules += [_case_insensitive_ext_rule(ext) for ext in ("chd", "bin", "cue", "pbp", "m3u", "iso")]
        elif category == "bios":
            rules += [
                "- /rclone.conf", "- /retroarch.cfg", "- /core.json", "- /config.json",
                "- /.*", "- /.*/**", "- /cache/**", "- /logs/**", "- /log/**",
            ]
            exts = scope["extensions"] if "extensions" in scope else EXTENSIONS[category].split()
            rules += [_case_insensitive_ext_rule(ext) for ext in exts]
        else:
            exts = scope["extensions"] if "extensions" in scope else EXTENSIONS[category].split()
            rules += ["+ **." + ext for ext in exts]
            if category == "states":
                rules.append("+ **.state[0-9]*")
        return "\n".join([*rules, "- **", ""])

    def state_hashes(self, state):
        hashes = {}
        for file in state.iterdir():
            info = assert_plain(file)
            require(stat.S_ISREG(info.st_mode), "同期一覧が不正です")
            hashes[file.name] = digest(file)
        require(sum(name.endswith(".lst") for name in hashes) == 2, "同期一覧が不足しています")
        return hashes

    def sync(self, progress=lambda message: None, *, lifecycle=None):
        self.guard()
        with exclusive(self.root):
            from pickles_apply import recover
            from destination_settings import check_sync_boundary

            self.require_current_profile()
            current = App(self.root, lab=self.lab, guard=self.guard)
            status_path = current.report_root / STATUS_FILE
            unconfirmed_path = current.report_root / STATUS_UNCONFIRMED_FILE
            prior_data = read_status_safe(status_path)
            prior_unconfirmed = read_status_safe(unconfirmed_path)
            previous_run = prior_data.get("previous") if isinstance(prior_data.get("previous"), dict) else None
            last_success_raw = prior_data.get("last_success_at")
            last_success_at = last_success_raw if isinstance(last_success_raw, str) else None
            if last_success_at is None and isinstance(prior_unconfirmed.get("last_success_at"), str):
                last_success_at = prior_unconfirmed.get("last_success_at")
            old_current = prior_data.get("current")
            if isinstance(old_current, dict):
                old_current = normalize_run_record(
                    old_current, active=False, pending_exists=(self.root / "pending.json").exists(),
                )
                if last_success_at is None and old_current.get("state") == "完了" and isinstance(old_current.get("finished_at"), str):
                    last_success_at = old_current.get("finished_at")
                previous_run = old_current
            if (last_success_at is None and isinstance(previous_run, dict)
                    and previous_run.get("state") == "完了" and isinstance(previous_run.get("finished_at"), str)):
                last_success_at = previous_run.get("finished_at")
            preserved_last_success = last_success_at
            self._status_recording_failed = False
            run_started_mono = time.monotonic()
            dest_id = ("local-lab" if current.lab is not None
                       else (current.profile.get("state_partition")
                             or current.profile.get("legacy_destination")
                             or current.profile.get("production_root_id") or ""))
            run_record = {
                "run_id": uuid.uuid4().hex,
                "destination_id": dest_id,
                "state": "同期中",
                "started_at": timestamp_text(),
                "finished_at": None,
                "duration_sec": None,
                "summary": "同期の準備中",
                "counts": summarize_scope_counts([]),
                "scopes": [],
            }

            def notify(kind, **fields):
                if lifecycle is None:
                    return
                try:
                    if hasattr(lifecycle, "emit"):
                        lifecycle.emit(kind, **fields)
                    elif callable(lifecycle):
                        lifecycle(kind, fields)
                except Exception:
                    pass

            def flush_status(final=False):
                run_record["counts"] = summarize_scope_counts(run_record["scopes"])
                try:
                    write_sync_status(status_path, {
                        "destination_id": dest_id,
                        "current": run_record,
                        "previous": previous_run,
                        "last_success_at": last_success_at,
                    })
                    self._status_recording_failed = False
                    if unconfirmed_path.exists():
                        unconfirmed_path.unlink()
                except OSError:
                    # sync-status.json は表示用情報のため、書込障害で同期本体の成否・保全を妨げない
                    if final:
                        self._status_recording_failed = True
                        try:
                            durable(unconfirmed_path, {
                                "run_id": run_record["run_id"],
                                "destination_id": dest_id,
                                "started_at": run_record["started_at"],
                                "recorded_at": timestamp_text(),
                                "sync_state": run_record["state"],
                                "stop_phase": run_record.get("stop_phase"),
                                "last_success_at": preserved_last_success,
                            })
                        except OSError:
                            pass

            current_index = None
            drive = None
            notify("run_started", run_id=run_record["run_id"], destination_id=dest_id)
            try:
                recover(current)
                current.authenticate()
                require(self.lab is not None or current.profile.get("device_verified") is True,
                        "実機確認が済むまで同期を停止しています")
                require(not (self.root / "pending.json").exists(), "前回の処理を確認してください（pending.json）")
                active = [scope for scope in current.scopes if scope["enabled"]]
                require(bool(active), "同期対象を選択してください")
                require(not any(current.remote_category(scope) == "configs" for scope in active),
                        "設定資産（config/）の同期は個別認定（#48）完了まで実行できません")
                drive = current.drive_fingerprint()
                if current.lab is None:
                    check_sync_boundary(current, drive)
                notify("destination_confirmed", run_id=run_record["run_id"], destination_id=dest_id,
                       drive=drive, scope_ids=[scope["id"] for scope in active])
                run_record["summary"] = f"{len(active)} 件の対象を同期中"
                run_record["scopes"] = [
                    {
                        "id": scope["id"],
                        "label": scope.get("label", scope["id"]),
                        "outcome": "queued",
                        "state": "待機中",
                        "stage": "",
                        "skipped": False,
                        "started_at": None,
                        "finished_at": None,
                        "duration_sec": None,
                        "detail": None,
                        "error": None,
                    }
                    for scope in active
                ]
                flush_status()
                current._pending_lifecycle = (notify, run_record["run_id"], dest_id, drive)
                for index, scope in enumerate(active, 1):
                    current_index = index - 1
                    entry = run_record["scopes"][current_index]
                    prefix = f"{index}/{len(active)} {entry['label']}"
                    scope_t0 = time.monotonic()
                    entry["outcome"] = "running"
                    entry["state"] = "同期中"
                    entry["stage"] = "開始"
                    entry["started_at"] = timestamp_text()
                    notify("scope_started", run_id=run_record["run_id"], destination_id=dest_id,
                           drive=drive, scope_id=scope["id"])
                    flush_status()

                    def on_stage(stage, item=entry, label_prefix=prefix):
                        item["stage"] = stage
                        flush_status()
                        progress(f"{label_prefix}  {stage}")

                    self.guard()
                    current._last_scope_report = None
                    current.sync_scope(scope, drive, on_stage)
                    detail = getattr(current, "_last_scope_report", None)
                    is_skipped = isinstance(detail, dict) and bool(detail.get("skipped"))
                    is_pending = isinstance(detail, dict) and detail.get("status") == "Pickles 受信版の反映待ち"
                    entry["skipped"] = is_skipped
                    if is_skipped:
                        entry["outcome"] = "unchanged"
                        entry["state"] = "変更なし"
                        entry["stage"] = "同期省略"
                    elif is_pending:
                        entry["outcome"] = "pending_apply"
                        entry["state"] = "完了"
                        entry["stage"] = "Pickles 受信版の反映待ち"
                    else:
                        entry["outcome"] = "synced"
                        entry["state"] = "完了"
                        entry["stage"] = detail.get("status", "成功") if isinstance(detail, dict) else "成功"
                    entry["detail"] = detail
                    entry["finished_at"] = timestamp_text()
                    entry["duration_sec"] = round(max(0.0, time.monotonic() - scope_t0), 3)
                    flush_status()
                current_index = None
                run_counts = summarize_scope_counts(run_record["scopes"])
                waiting_count = run_counts["pending_apply"]
                skipped_count = run_counts["unchanged"]
                synced_count = run_counts["synced"]
                finished_at = timestamp_text()
                run_record["state"] = "完了"
                run_record["finished_at"] = finished_at
                run_record["duration_sec"] = round(max(0.0, time.monotonic() - run_started_mono), 3)
                run_record["counts"] = run_counts
                if waiting_count:
                    run_record["summary"] = (
                        f"受信版が反映待ちです（同期省略 {skipped_count} 件）"
                        if skipped_count else "受信版が反映待ちです"
                    )
                elif skipped_count == len(active):
                    run_record["summary"] = f"変更なし（{len(active)} 件すべて同期省略）"
                elif skipped_count > 0:
                    run_record["summary"] = f"同期完了 {synced_count} 件・変更なし {skipped_count} 件"
                else:
                    run_record["summary"] = f"{len(active)} 件の同期が完了しました"
                last_success_at = finished_at
                flush_status(final=True)
            except Exception as err:
                outcome = classify_stop(err)
                reason = safe_sync_reason(err)
                now = timestamp_text()
                if outcome == "停止":
                    run_record["stop_phase"] = "before_start" if current_index is None else "during_sync"
                if current_index is not None and current_index < len(run_record["scopes"]):
                    entry = run_record["scopes"][current_index]
                    entry["outcome"] = "failed" if outcome == "失敗" else "stopped"
                    entry["state"] = outcome
                    entry["stage"] = outcome
                    entry["error"] = reason
                    entry["finished_at"] = now
                    detail = getattr(current, "_last_scope_report", None)
                    if detail is not None:
                        entry["detail"] = detail
                for entry in run_record["scopes"]:
                    if classify_scope_outcome(entry) == "queued":
                        entry["outcome"] = "not_run"
                        entry["state"] = "停止"
                        entry["stage"] = "未実施で停止"
                run_record["state"] = outcome
                run_record["finished_at"] = now
                run_record["duration_sec"] = round(max(0.0, time.monotonic() - run_started_mono), 3)
                run_record["counts"] = summarize_scope_counts(run_record["scopes"])
                run_record["summary"] = reason
                try:
                    flush_status(final=True)
                except OSError:
                    pass
                raise
            finally:
                current._pending_lifecycle = None
                notify("run_finished", run_id=run_record["run_id"], destination_id=dest_id, drive=drive,
                       final_state=run_record["state"], stop_phase=run_record.get("stop_phase"),
                       recording_failed=bool(self._status_recording_failed))

    def _verify_bios_endpoint(self, local, initial_identity=None):
        """BIOS 保存先を bindmap・マウント・非 symlink・samefile で照合し、実体識別情報を返す。"""
        from muos_catalog import resolve_bios_location

        resolved_bios, bios_reason = resolve_bios_location(lab=self.lab)
        require(resolved_bios is not None, bios_reason or "BIOS の有効な保存先を特定できないため同期を停止しました")
        try:
            plain_chain(Path(local.anchor), local)
            local_info = assert_plain(local)
            require(stat.S_ISDIR(local_info.st_mode), "BIOS の保存先がディレクトリではないため同期を停止しました")
            same = os.path.samefile(local, resolved_bios)
            resolved_info = assert_plain(resolved_bios)
        except Stop:
            raise
        except (OSError, ValueError) as exc:
            raise Stop("BIOS 保存先の実体を安全に照合できないため同期を停止しました") from exc
        require(same, "設定済みの BIOS 保存先が現在の有効参照先と異なるため同期を停止しました")
        entity = (
            str(resolved_bios),
            int(local_info.st_dev),
            int(local_info.st_ino),
            int(resolved_info.st_dev),
            int(resolved_info.st_ino),
        )
        if initial_identity is not None:
            require(entity == initial_identity, "同期中に BIOS 保存先の実体が変更されたため同期を停止しました")
        return entity

    def sync_scope(self, scope, drive, progress):
        progress("同期前の照合中")
        local, remote = self.endpoints(scope)
        require(self.remote_category(scope) != "configs",
                "設定資産（config/）の同期は個別認定（#48）完了まで実行できません")
        bios_origin = self._verify_bios_endpoint(local) if self.remote_category(scope) == "bios" else None
        plain_chain(Path(local.anchor), local)
        def walk_error(error):
            raise error

        for base, dirs, files in os.walk(local, onerror=walk_error):
            for name in [*dirs, *files]:
                info = assert_plain(Path(base) / name)
                require(stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode), "通常ファイルのみ同期できます")
        run = uuid.uuid4().hex
        pair = self.state_root / scope["id"]
        pair.mkdir(parents=True, exist_ok=True)
        plain_chain(self.root, pair)
        state, filters, baseline = (pair / name for name in ("state", "filters.txt", "baseline.json"))
        state.mkdir(exist_ok=True)
        assert_plain(state)
        settings = self.filter_text(scope)
        if not filters.exists():
            require(not baseline.exists() and not any(state.iterdir()), "フィルターを確認してください")
            with filters.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(settings)
        assert_plain(filters)
        require(filters.read_text(encoding="utf-8") == settings, "対象が変わりました。旧状態を保全して確認してください")
        identity = [str(local), remote, local.stat().st_dev]
        pickles = scope.get("format") == "pickles"
        if pickles:
            identity.append("pickles-bundle-v1")
        initial = not baseline.exists()
        if initial:
            require(not any(state.iterdir()), "初回として扱えない同期状態です")
            old, accepted = {}, {}
        else:
            saved = read(baseline)
            require(saved.get("drive") == drive,
                    "Drive の接続先が未記録か変わりました。旧同期状態を保全してください")
            require(saved["identity"] == identity and saved["filters"] == settings
                    and saved["state"] == self.state_hashes(state),
                    "端点または同期状態が変わりました")
            old, accepted = saved["files"], saved.get("accepted_conflicts", {})
        if pickles:
            from muos_catalog import shared_pickles_collision
            from pickles_apply import manifest, record_receipt
            from pickles_bundle import BUNDLE, prepare

            conflict_sys = shared_pickles_collision(self.scopes, scope, lab=self.lab)
            require(not conflict_sys, f"共有コア・保存先を使用する別機種（{conflict_sys}）と競合するため同期を停止しました")

            work = pair / "bundle"
            work.mkdir(exist_ok=True)
            plain_chain(self.root, work)
            self.guard()
            if (pair / "pickles-received.json").exists():
                progress("未反映の受信版を保護しています")
                self._last_scope_report = {"scope": scope.get("label", scope["id"]),
                                           "status": "Pickles 受信版の反映待ち",
                                           "local": str(scope["local"]), "remote": remote,
                                           "local_backup": "-", "drive_backup": "-", "conflicts": []}
                return
            bundle_archive = work / BUNDLE
            origin = pair / "pickles-origin.json"
            local_origin = read(origin) if origin.exists() else None
            unresolved_local = any(CONFLICT.search(item.name) and item.name not in accepted
                                   for item in work.iterdir())
            if (bundle_archive.is_file() and not unresolved_local
                    and record_receipt(pair, bundle_archive, drive, local_origin)):
                progress("受信版を反映するまで、この範囲の更新を保留します")
                self._last_scope_report = {"scope": scope.get("label", scope["id"]),
                                           "status": "Pickles 受信版の反映待ち",
                                           "local": str(scope["local"]), "remote": remote,
                                           "local_backup": "-", "drive_backup": "-", "conflicts": []}
                return
            describe = (lambda entries: manifest(self, scope, entries)) if scope.get("rom_scope") else None
            if not unresolved_local and prepare(
                    local, work, self.remote_category(scope), read, durable, describe):
                local_origin = digest(bundle_archive)
                durable(origin, local_origin)
            self.guard()
            local = work
        left = self.inventory(local, filters)
        right = self.inventory(remote, filters, missing=initial)
        if right is None:
            right = {}
        spellings = {}
        names = left.keys() | right.keys() | old.keys()
        for name in names:
            check_spelling(name, spellings)
            require(not any(parent.as_posix() in names for parent in PurePosixPath(name).parents),
                    "端点間でファイルとフォルダー名が衝突しています")
        delete_edit = pair / "delete-edit.json"
        if delete_edit.exists():
            held = read(delete_edit)
            require(held["drive"] == drive and held["identity"] == identity,
                    "競合を記録した接続先が変わりました")
            durable(self.report_root / "result.json", held["report"])
            self._last_scope_report = held["report"]
            require(all(left.get(name) == right.get(name) == version
                        for name, version in held["versions"].items()),
                    "削除と編集の競合があります。編集版を両端の元の名前へ戻してください")
        variants = {name for name in left.keys() | right.keys() if CONFLICT.search(name)}
        unresolved = variants - accepted.keys()
        require(all(left.get(name) in (None, version) and right.get(name) in (None, version)
                    for name, version in accepted.items()), "確認済みの競合版の内容が変わりました")
        archived = sorted(name for name in old if CONFLICT.search(name) and name not in accepted)
        if archived:
            archive_id = saved.get("conflict_archive")
            require(isinstance(archive_id, str) and re.fullmatch("[0-9a-f]{32}", archive_id),
                    "競合の保全先を確認できません")
            conflict_archive_dir = self.root / "conflict-archive" / archive_id
            resolution = {"scope": scope.get("label", scope["id"]), "status": "未解決の競合", "conflicts": archived,
                          "local": str(local), "remote": remote,
                          "local_backup": str(self.root / "backups" / archive_id),
                          "drive_backup": self.drive_backup(archive_id),
                          "conflict_archive": str(conflict_archive_dir)}
            durable(self.report_root / "result.json", resolution)
            self._last_scope_report = resolution
            require(unresolved <= set(archived), "来歴未確認の競合版があります")
            for name in archived:
                require(left.get(name) == right.get(name) == old[name],
                        "両端の競合版を保全時の内容に戻してください")
                stored = conflict_archive_dir / name
                if not stored.exists():
                    raise Stop("競合の保全コピーを確認できません")
                plain_chain(self.root, stored)
                info = assert_plain(stored)
                original = CONFLICT.sub("", name)
                require(stat.S_ISREG(info.st_mode) and
                        [info.st_size, digest(stored, "md5")] == old[name],
                        "競合の保全コピーが一致しません")
                require(original in left and left[original] == right.get(original),
                        "解決した元の名前のファイルを両端で一致させてください")
            accepted = accepted | {name: old[name] for name in archived}
        elif unresolved:
            unresolved_report = {"scope": scope.get("label", scope["id"]), "status": "来歴未確認の競合",
                                 "conflicts": sorted(unresolved), "local": str(local), "remote": remote,
                                 "local_backup": str(local), "drive_backup": remote}
            durable(self.report_root / "result.json", unresolved_report)
            self._last_scope_report = unresolved_report
            raise Stop("未確認の競合版を保全してから同期してください")
        # 初回衝突と、削除と編集が競合する場合は両端を変更せずに停止する。
        if initial:
            conflicts = sorted(name for name in left.keys() & right.keys()
                               if name != MARKER and left[name] != right[name])
        else:
            conflicts = sorted(name for name, previous in old.items() if name != MARKER
                               and ((name not in left and name in right and right[name] != previous)
                                    or (name not in right and name in left and left[name] != previous)))
        backup_local = self.root / "backups" / run
        backup_remote = self.drive_backup(run)
        report = {"scope": scope.get("label", scope["id"]), "status": "停止", "conflicts": conflicts,
                  "local": str(local), "remote": remote,
                  "local_backup": str(backup_local), "drive_backup": backup_remote}
        report_path = self.report_root / "result.json"
        if conflicts:
            if not initial:
                durable(delete_edit, {"identity": identity, "drive": drive, "report": report,
                                      "versions": {name: left.get(name) or right[name] for name in conflicts}})
            durable(report_path, report)
            self._last_scope_report = report
            raise Stop("競合を検出しました。同期結果で元の保全先を確認してください")
        marker = left.get(MARKER) or right.get(MARKER)
        if not initial:
            require(marker and left.get(MARKER) == right.get(MARKER) == old.get(MARKER),
                    "端点マーカーを確認できません")
        else:
            require(not (MARKER in left and MARKER in right) or left[MARKER] == right[MARKER],
                    "初回の端点マーカーが一致しません")
        report_path = self.report_root / "result.json"
        pickles_consistent = True
        if pickles:
            if bundle_archive.is_file():
                pickles_consistent = (
                    "pickles.tar" in old
                    and saved.get("bundle_sha256") == local_origin
                    and isinstance(local_origin, str)
                    and digest(bundle_archive) == local_origin
                ) if not initial else False
            else:
                pickles_consistent = (not initial) and ("pickles.tar" not in old) and (local_origin is None)
        if (not initial and not delete_edit.exists() and not variants and not archived
                and not conflicts and pickles_consistent and left == old and right == old):
            # S1: 事前照合・両端実 MD5 一覧が baseline と完全一致するため、不要な bisync と事後走査を省略する。
            self.guard()
            if bios_origin is not None:
                self._verify_bios_endpoint(local, bios_origin)
            skip_report = {
                "scope": scope.get("label", scope["id"]),
                "status": "変更なし（同期省略）",
                "skipped": True,
                "conflicts": [],
                "local": str(local),
                "remote": remote,
            }
            durable(report_path, skip_report)
            self._last_scope_report = skip_report
            progress("変更なし（同期省略）")
            return
        local_need = sum(size for size, _ in right.values()) + 64 * 1024**2
        drive_need = sum(size for size, _ in left.values()) + 64 * 1024**2
        require(shutil.disk_usage(local).free >= local_need and
                shutil.disk_usage(self.root).free >= local_need, "端末の空き容量が不足しています")
        free = (json.loads(self.call("about", "drive:", "--json", output=True)).get("free")
                if self.lab is None else shutil.disk_usage(self.lab).free)
        require(isinstance(free, int) and free >= drive_need, "Drive の空き容量を確認できません")
        self.verify_bisync_options()
        self.guard()
        pending = self.root / "pending.json"
        durable(pending, report)
        hook = getattr(self, "_pending_lifecycle", None)
        if hook is not None:
            try:
                p_info = assert_plain(pending)
                if stat.S_ISREG(p_info.st_mode):
                    p_mtime_ns = getattr(p_info, "st_mtime_ns", None)
                    if p_mtime_ns is None and getattr(p_info, "st_mtime", None) is not None:
                        p_mtime_ns = int(p_info.st_mtime * 1e9)
                    hook[0]("pending_created", run_id=hook[1], destination_id=hook[2], drive=hook[3],
                            scope_id=scope["id"], phase="bisync", pending_payload=dict(report),
                            pending_stat=(int(p_info.st_ino), int(p_info.st_size), int(p_mtime_ns), int(p_info.st_dev)))
            except Exception:
                pass
        durable(report_path, report)
        if initial:
            if bios_origin is not None:
                self._verify_bios_endpoint(local, bios_origin)
            if MARKER not in left:
                if MARKER in right:
                    self.call("copyto", remote + "/" + MARKER, local / MARKER, "--immutable")
                else:
                    with (local / MARKER).open("xb") as handle:
                        handle.write(uuid.uuid4().hex.encode("ascii"))
            if MARKER not in right:
                self.call("copyto", local / MARKER, remote + "/" + MARKER, "--immutable")
        command = ["bisync", local, remote, "--workdir", state, "--filters-file", filters,
                   "--check-access", "--max-delete", "20", "--compare", "size,checksum",
                   "--conflict-resolve", "none", "--conflict-loser", "num", "--conflict-suffix", "gds-conflict",
                   "--backup-dir1", backup_local, "--backup-dir2", backup_remote,
                   "--transfers", "1", "--checkers", "2"]
        if initial:
            command.extend(("--resync", "--immutable"))
        if bios_origin is not None:
            self._verify_bios_endpoint(local, bios_origin)
        progress("双方向同期中")
        self.call(*command, timeout=7200)
        progress("同期結果の照合中")
        current = self.inventory(local, filters)
        require(current == self.inventory(remote, filters), "同期後の内容が一致しません")
        if initial:
            require({k: v for k, v in current.items() if k != MARKER} ==
                    {k: v for k, v in (left | right).items() if k != MARKER},
                    "初回の結果が事前一覧と一致しません")
        if bios_origin is not None:
            self._verify_bios_endpoint(local, bios_origin)
        accepted = {name: value for name, value in accepted.items() if current.get(name) == value}
        report["conflicts"] = sorted(name for name in current if CONFLICT.search(name) and name not in accepted)
        report["status"] = "競合あり" if report["conflicts"] else "成功"
        if pickles and not report["conflicts"] and "pickles.tar" in current:
            report["bundle_sha256"] = digest(local / "pickles.tar")
        if report["conflicts"]:
            report["conflict_archive"] = str(self.root / "conflict-archive" / run)
        durable(baseline, {"identity": identity, "drive": drive, "filters": settings,
                           "state": self.state_hashes(state), "files": current,
                           "bundle_sha256": report.get("bundle_sha256"),
                           "accepted_conflicts": accepted, "conflict_archive": run if report["conflicts"] else None})
        if "bundle_sha256" in report and record_receipt(pair, local / BUNDLE, drive, local_origin):
            report["status"] = "Pickles 受信版の反映待ち"
        durable(report_path, report)
        self._last_scope_report = report
        if delete_edit.exists():
            delete_edit.unlink()
            flush_directory(pair)
        pending.unlink()
        flush_directory(self.root)
        if hook is not None:
            try:
                hook[0]("pending_removed", run_id=hook[1], destination_id=hook[2], drive=hook[3],
                        scope_id=scope["id"], phase="pending_removed")
            except Exception:
                pass
        if report["conflicts"]:
            raise Stop("競合版を両端に保全しました")

    def drive_backup(self, run):
        if self.production:
            backup = f"backups/{self.device}/{run}"
            return "drive:" + backup if self.lab is None else str(self.lab / "remote" / backup)
        if self.lab is None:
            return f"drive:Google Drive Sync Backups/{self.device}/{run}"
        return str(self.lab / "remote-backups" / run)

    def set_scopes_enabled(self, indices, enabled):
        with exclusive(self.root):
            self.require_current_profile()
            profile = read(self.root / "profile.json")
            target = list(dict.fromkeys(indices))
            for index in target:
                require(0 <= index < len(profile["scopes"]), "同期対象の範囲が不正です")
                if enabled:
                    require(self.remote_category(profile["scopes"][index]) != "configs",
                            "設定資産（config/）の有効化は個別認定（#48）完了まで保留されています")
                profile["scopes"][index]["enabled"] = bool(enabled)
            durable(self.root / "profile.json", profile)
            self.profile, self.scopes = profile, profile["scopes"]

    def toggle(self, index):
        with exclusive(self.root):
            self.require_current_profile()
            profile = read(self.root / "profile.json")
            new_enabled = not profile["scopes"][index]["enabled"]
            if new_enabled:
                require(self.remote_category(profile["scopes"][index]) != "configs",
                        "設定資産（config/）の有効化は個別認定（#48）完了まで保留されています")
            profile["scopes"][index]["enabled"] = new_enabled
            durable(self.root / "profile.json", profile)
            self.profile, self.scopes = profile, profile["scopes"]


_SAFE_SYNC_REASON_MAP = (
    ("Wi-Fi 未接続", "Drive の接続先を確認できません（Wi-Fi 未接続）"),
    ("DNS 名前解決異常", "Drive の接続先を確認できません（DNS 名前解決異常）"),
    ("ネットワーク通信異常", "Drive の接続先を確認できません（ネットワーク通信異常）"),
    ("Google Drive 認証異常", "Drive の接続先を確認できません（Google Drive 認証異常）"),
    ("Google Drive 側の権限・サービス異常", "Drive の接続先を確認できません（Google Drive 側の権限・サービス異常）"),
    ("Google Drive の認証", "Google Drive の認証に失敗したため停止しました"),
    ("Drive の認証を確認できません", "Drive の認証を確認できません"),
    ("認証設定がありません", "認証設定がありません。アカウント設定から取り込んでください"),
    ("利用者自身の Drive 認証", "利用者自身の Drive 認証を設定してください"),
    ("認証ファイルの所有者と権限", "認証ファイルの所有者と権限 600 を確認してください"),
    ("rclone 設定の形式", "rclone 設定の形式を確認してください"),
    ("rclone 設定が不正", "rclone 設定が不正です"),
    ("Drive の接続先を確認できません", "Drive の接続先を確認できません"),
    ("rclone が停止", "rclone が停止しました"),
    ("管理フォルダーの権限", "管理フォルダーの権限を 700 にしてください"),
    ("pending.json", "前回の処理を確認してください（pending.json）"),
    ("共有コア・保存先", "共有コア・保存先の競合があるため停止しました"),
    ("競合", "競合を検出しました。同期結果で元の保全先を確認してください"),
    ("ゲーム", "ゲームを終了してから同期してください"),
    ("空き容量", "空き容量を確認してください"),
    ("実機確認が済むまで", "実機確認が済むまで同期を停止しています"),
    ("同期対象を選択", "同期対象を選択してください"),
    ("設定資産", "設定資産（config/）の同期は個別認定（#48）完了まで実行できません"),
    ("Endpoint", "接続先または管理領域の状態を確認してください"),
    ("接続先", "接続先または同期状態を確認してください"),
    ("Pickles", "Pickles の保存状態または反映待ちを確認してください"),
    ("取り込み前の確認", "取り込み前の確認に失敗しました"),
    ("同期前", "同期前後の状態確認に失敗しました"),
    ("同期後", "同期後の状態確認に失敗しました"),
    ("MD5", "MD5 を確認できない項目があります"),
    ("同名", "同じ名前の項目が衝突しているため停止しました"),
)


def safe_sync_reason(error):
    """結果記録・診断向けに一般例外と Stop の双方を固定の非機密文言へ変換する。"""
    if isinstance(error, Stop):
        raw = str(error)
        for token, fixed in _SAFE_SYNC_REASON_MAP:
            if token in raw:
                return fixed
        return "設定・保存領域・同期状態を確認してください"
    return message(error)


def message(error):
    if isinstance(error, Stop):
        return str(error)
    if isinstance(error, FileExistsError):
        return "別の処理が実行中か、前回の状態が残っています"
    if isinstance(error, subprocess.TimeoutExpired):
        return "処理がタイムアウトしました"
    return "設定・保存領域・同期状態を確認してください"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("action", choices=["sync", "connect", "result"])
    args = parser.parse_args()
    try:
        app = App(args.root.absolute())
        if args.action == "sync":
            app.sync(print)
        elif args.action == "connect":
            app.connect()
        else:
            print(json.dumps(read(app.report_root / "result.json"), ensure_ascii=False, indent=2))
    except (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        parser.exit(1, message(error) + "\n")


if __name__ == "__main__":
    main()
