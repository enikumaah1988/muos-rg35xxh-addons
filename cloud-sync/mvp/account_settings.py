"""認証設定を端末内で検証してから置き換える。"""
from contextlib import contextmanager
from copy import copy
import configparser
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
from tempfile import TemporaryDirectory

from drive_sync import CONFLICT, Stop, durable, flush_directory, plain_chain, read, require

INBOX = "auth-import.conf"
IDENTITY = "auth-identity.json"
STAGING = ".auth-staging"
GUARD = ".auth.lock"
CLIENT_ID = re.compile(r"[0-9]+-[A-Za-z0-9_-]+\.apps\.googleusercontent\.com")
MAX_SIZE = 65536


@contextmanager
def auth_transaction(root):
    import fcntl

    plain_chain(Path(root.anchor), root)
    info = root.stat()
    require(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700,
            "認証管理フォルダーの所有者と権限を確認してください")
    gate = root / GUARD
    lock = root / "sync.lock"
    descriptor = os.open(gate, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        guard_info = os.fstat(descriptor)
        require(stat.S_ISREG(guard_info.st_mode) and guard_info.st_uid == os.geteuid()
                and stat.S_IMODE(guard_info.st_mode) == 0o600 and guard_info.st_size == 0,
                "認証ロックの所有者と権限を確認してください")
        flush_directory(root)
        try:
            matches = os.path.samestat(guard_info, lock.lstat())
        except FileNotFoundError:
            matches = False
        require(guard_info.st_nlink == (2 if matches else 1), "認証ロックのリンクが不正です")
        if matches:
            # 同じ inode の認証ロックだけを回収する。既存同期のロックには触れない。
            lock.unlink()
        os.link(gate, lock, follow_symlinks=False)
        try:
            yield descriptor
        finally:
            if os.path.samestat(guard_info, lock.lstat()):
                lock.unlink()
    finally:
        os.close(descriptor)


def clear_staging(root):
    stage = root / STAGING
    try:
        info = stage.lstat()
    except FileNotFoundError:
        return
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
            and stat.S_IMODE(info.st_mode) == 0o700 and shutil.rmtree.avoids_symlink_attacks,
            "認証の一時領域の所有者・権限・リンクを確認してください")
    shutil.rmtree(stage)
    flush_directory(root)


def recover_on_startup(root):
    stage, lock, gate = (root / name for name in (STAGING, "sync.lock", GUARD))
    if not os.path.lexists(stage) and not (os.path.lexists(lock) and os.path.lexists(gate)):
        return
    try:
        with auth_transaction(root):
            clear_staging(root)
    except (BlockingIOError, FileExistsError):
        # 認証または同期が実行中。起動時の回収は見送る。
        pass


def private_write(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def credential_bytes(path):
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.geteuid()
                    and stat.S_IMODE(info.st_mode) == 0o600 and 0 < info.st_size <= MAX_SIZE,
                    "認証ファイルは所有者だけが読み書きできる通常ファイル（600）にしてください")
            data = stream.read(MAX_SIZE + 1)
            require(0 < len(data) <= MAX_SIZE, "認証ファイルのサイズが不正です")
            return data
    except FileNotFoundError:
        raise Stop("認証設定ファイルがありません") from None
    except OSError:
        raise Stop("認証ファイルの配置・権限を確認してください") from None


def snapshot(app):
    require(app.lab is None, "ローカル試験で実際の認証設定は変更できません")
    app.require_current_profile()
    root = app.root
    require(not (root / "pending.json").exists(), "前回の同期が未完了です")
    report = app.report_root / "result.json"
    if report.exists():
        result = read(report)
        require(result.get("status") not in ("停止", "来歴未確認の競合") or not result.get("conflicts"),
                "未解決の競合を確認してください")
    fingerprints = {app.profile["state_partition"]} if app.profile.get("state_partition") else set()
    identity = app.report_root / IDENTITY
    if identity.exists():
        fingerprints.add(read(identity))
    for scope in app.scopes:
        pair = app.state_root / scope["id"]
        if not pair.exists():
            continue
        plain_chain(root, pair)
        require(not any((pair / name).exists() for name in ("delete-edit.json", "pickles-received.json",
                                                           "pickles-apply.json")),
                "未解決の競合・未反映の受信版・中断した反映を確認してください")
        baseline = pair / "baseline.json"
        if baseline.exists():
            state = read(baseline)
            require(not any(CONFLICT.search(name) and name not in state.get("accepted_conflicts", {})
                            for name in state["files"]), "未解決の競合を確認してください")
            fingerprints.add(state.get("drive"))
        else:
            state = pair / "state"
            require(not state.exists() or not any(state.iterdir()), "同期一覧の状態を確認してください")
    require(len(fingerprints) <= 1 and all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
                                          for value in fingerprints), "既存の接続先識別を確認できません")
    return next(iter(fingerprints), None)


def verify(app, stage, data, descriptor, *, candidate):
    clone = copy(app)
    clone.root = stage / app.root.name
    clone.root.mkdir(mode=0o700)
    clone.config = clone.root / "rclone.conf"
    if descriptor is not None:
        clone.auth_guard_fd = descriptor
    private_write(clone.config, data)
    config = app.authenticate(clone.config, exact_destination=candidate)
    if candidate:
        require(config.get("root_folder_id") not in ("", "root", None), "専用のDriveフォルダーIDを指定してください")
        require(CLIENT_ID.fullmatch(config["client_id"]), "Google OAuthクライアントIDの形式が不正です")
        try:
            token = json.loads(config["token"])
            require(isinstance(token["access_token"], str) and bool(token["access_token"])
                    and isinstance(token["refresh_token"], str) and bool(token["refresh_token"]),
                    "認証トークンの形式が不正です")
        except (ValueError, KeyError, TypeError):
            raise Stop("認証トークンの形式が不正です") from None
    return clone.drive_fingerprint(), clone.config


def temporary(app):
    # 認証ロックと共有の同期ロックを取得済み。
    root = app.root / STAGING
    clear_staging(app.root)
    root.mkdir(mode=0o700)
    return TemporaryDirectory(dir=root)


def import_settings(app, approved=None):
    with auth_transaction(app.root) as descriptor:
        expected = snapshot(app)
        source = app.root / INBOX
        data = credential_bytes(source)
        live = credential_bytes(app.config) if app.config.exists() or app.config.is_symlink() else None
        if live is not None:
            active = app.authenticate()
        with temporary(app) as work:
            stage = Path(work)
            if expected is None and live is not None:
                expected, _ = verify(app, stage, live, descriptor, candidate=False)
                stage = stage / "candidate"
                stage.mkdir(mode=0o700)
            require(expected is not None, "同一アカウントを確認できる同期状態または現在の認証が必要です")
            # 本番のルートはプロファイルで検証する。試験側でも既存ルートとの差を先に拒否する。
            if not app.production and live is not None:
                probe = configparser.ConfigParser(interpolation=None)
                try:
                    probe.read_string(data.decode("utf-8"))
                    incoming = probe.get("drive", "root_folder_id", fallback="")
                except (ValueError, configparser.Error):
                    raise Stop("認証設定の形式を確認してください") from None
                require(incoming == active.get("root_folder_id", ""), "異なるDriveフォルダーIDは取り込めません")
            fingerprint, staged = verify(app, stage, data, descriptor, candidate=True)
            require(fingerprint == expected, "GoogleアカウントまたはDriveフォルダーIDが現在の接続先と異なります")
            ticket = hashlib.sha256(data).digest(), hashlib.sha256(live).digest() if live is not None else None, expected
            if approved is None:
                return ticket
            require(approved == ticket and credential_bytes(source) == data,
                    "承認後に認証設定が変わりました。最初から確認してください")
            if live is not None:
                require(credential_bytes(app.config) == live, "現在の認証設定が変わりました。確認し直してください")
            else:
                require(not app.config.exists() and not app.config.is_symlink(), "現在の認証設定が変わりました")
            credential_bytes(staged)
            with staged.open("r+b") as stream:
                os.fsync(stream.fileno())
            preserved = stage / "previous.conf"
            if live is not None:
                private_write(preserved, live)
            flush_directory(staged.parent)
            source.unlink()
            flush_directory(app.root)
            staged.replace(app.config)
            try:
                flush_directory(app.root)
            except OSError:
                if live is None:
                    app.config.unlink()
                else:
                    preserved.replace(app.config)
                flush_directory(app.root)
                raise


def disconnect(app):
    with auth_transaction(app.root) as descriptor:
        expected = snapshot(app)
        live = credential_bytes(app.config)
        app.authenticate()
        with temporary(app) as stage:
            if expected is None:
                expected, _ = verify(app, Path(stage), live, descriptor, candidate=False)
            require(credential_bytes(app.config) == live, "現在の認証設定が変わりました。確認し直してください")
            app.report_root.mkdir(mode=0o700, parents=True, exist_ok=True)
            plain_chain(app.root, app.report_root)
            durable(app.report_root / IDENTITY, expected)
            (app.root / INBOX).unlink(missing_ok=True)
            preserved = Path(stage) / "revoked.conf"
            app.config.replace(preserved)
            try:
                flush_directory(app.root)
            except OSError:
                preserved.replace(app.config)
                flush_directory(app.root)
                raise
