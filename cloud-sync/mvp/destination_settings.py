"""同一アカウント内で同期先と状態の選択を一つのプロファイル変更として確定する。"""
import configparser
from contextlib import ExitStack
from copy import copy
from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat

from account_settings import auth_transaction, credential_bytes, snapshot, temporary
from drive_browser import Folder, folder_trail
from drive_sync import Stop, assert_plain, destination_state, durable, endpoint_fingerprint, flush_directory, read, require


@dataclass(frozen=True)
class Destination:
    identity: tuple[str, str]
    current: tuple[Folder, ...]
    selected: tuple[Folder, ...]
    trial: tuple[Folder, ...]
    before: str
    after: str


def trial_folder(root):
    text = credential_bytes(root / "rclone.conf")
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(text.decode("utf-8"))
        return parser["drive"]["root_folder_id"]
    except (ValueError, KeyError, configparser.Error):
        raise Stop("試験用Driveの同期先を確認できません") from None


def overlaps(left, right):
    return left[-1].id in {item.id for item in right} or right[-1].id in {item.id for item in left}


def check_archives(profile, get, account, root_id, selected):
    ids = profile.get("previous_folder_ids", [])
    hashes = profile.get("previous_destinations", [])
    require(isinstance(ids, list) and all(isinstance(value, str) for value in ids)
            and [endpoint_fingerprint(account, key) for key in ids] == hashes,
            "保全済み接続先の配置を照合できません")
    for key in ids:
        trail = folder_trail(get, root_id, key)
        require(bool(trail) and not overlaps(trail, selected), "保全済みの旧接続先と重複または包含しています")


def check_sync_boundary(app, fingerprint):
    other = app.root.with_name("google-drive-sync" if app.production else "google-drive-sync-production")
    configured = os.path.lexists(other / "rclone.conf")
    if not configured and not app.profile.get("previous_destinations"):
        return
    with app.drive_metadata() as (get, config):
        info = get("/drive/v2/about?fields=permissionId,rootFolderId")
        account, root_id = info["permissionId"], info["rootFolderId"]
        active = app.profile["production_root_id"] if app.production else config.get("root_folder_id", "")
        require(active and endpoint_fingerprint(account, active) == fingerprint,
                "同期先の識別を再確認できません")
        current = folder_trail(get, root_id, active, for_sync=True)
        if configured:
            peer = trial_folder(other) if app.production else read(other / "profile.json")["production_root_id"]
            trail = folder_trail(get, root_id, peer)
            require(bool(trail) and not overlaps(current, trail),
                    "本番用と試験用の同期先が重複または包含しています")
        check_archives(app.profile if app.production else read(other / "profile.json") if configured else {},
                       get, account, root_id, current)


def destination_change(app, target, identity, approved=None):
    require(app.production and app.lab is None, "同期先変更は本番用アプリで行います")
    root = app.root
    trial_root = root.with_name("google-drive-sync")
    with ExitStack() as stack:
        descriptor = stack.enter_context(auth_transaction(root))
        trial_configured = os.path.lexists(trial_root / "rclone.conf")
        if trial_configured:
            stack.enter_context(auth_transaction(trial_root))
        require(read(root / "profile.json") == app.profile, "設定が変わりました。アプリを開き直してください")
        expected = snapshot(app)
        inspected = copy(app)
        if descriptor is not None:
            inspected.auth_guard_fd = descriptor
        with inspected.drive_metadata() as (get, config):
            info = get("/drive/v2/about?fields=permissionId,rootFolderId")
            account, root_id = info["permissionId"], info["rootFolderId"]
            require(isinstance(account, str) and bool(account) and (account, root_id) == identity,
                    "Googleアカウントが変わりました。マイドライブから開き直してください")
            old_id = app.profile["production_root_id"]
            require(isinstance(target, str) and re.fullmatch(r"[A-Za-z0-9_-]{10,256}", target)
                    and target != root_id, "マイドライブ内の専用フォルダーを選択してください")
            current = folder_trail(get, root_id, old_id)
            selected = folder_trail(get, root_id, target, for_sync=True)
            require(bool(current), "現在の同期先を確認できません")
            previous_fingerprint = endpoint_fingerprint(account, old_id)
            require(expected is None or expected == previous_fingerprint, "既存の接続先と同期状態が一致しません")
            candidate = endpoint_fingerprint(account, target)
            if old_id != target:
                require(not overlaps(current, selected), "現在の同期先と親子関係にあるフォルダーは選べません")
                storage = root / "destinations"
                if os.path.lexists(storage):
                    require(stat.S_ISDIR(assert_plain(storage).st_mode), "接続先の状態領域を確認してください")
                known = (*app.profile.get("previous_destinations", []), previous_fingerprint)
                require(all(destination_state(root, candidate) != destination_state(root, old) for old in known)
                        and not os.path.lexists(destination_state(root, candidate)),
                        "以前の接続先への復帰はまだ利用できません")
            check_archives(app.profile, get, account, root_id, selected)
            trial = ()
            if trial_configured:
                trial_id = trial_folder(trial_root)
                require(bool(trial_id) and trial_id not in (root_id, "root"),
                        "試験用Driveの専用フォルダーを確認してください")
                trial = folder_trail(get, root_id, trial_id)
                require(bool(trial) and not overlaps(trial, selected),
                        "本番用と試験用の同期先が重複または包含しています")
            proposal = Destination(identity, current, selected, trial, previous_fingerprint, candidate)
            if approved is None:
                return proposal
            require(approved == proposal, "承認後にフォルダーの配置または表示名が変わりました。確認し直してください")
            if candidate == previous_fingerprint:
                return proposal
            profile = app.profile | {
                "production_root_id": target,
                "credential_root_id": config["root_folder_id"],
                "state_partition": candidate,
                "previous_destinations": [*app.profile.get("previous_destinations", []), previous_fingerprint],
                "previous_folder_ids": [*app.profile.get("previous_folder_ids", []), old_id],
            }
        # 認証ファイルと旧状態には書き込まず、有効な組み合わせを一度の置換で選ぶ。
        with temporary(app) as work:
            next_profile = Path(work) / "profile.json"
            durable(next_profile, profile)
            next_profile.replace(root / "profile.json")
            try:
                flush_directory(root)
            except OSError:
                raise Stop("変更の保存を確認できません。同期せずアプリを開き直し、表示された同期先を確認してください") from None
            app.profile = profile
        return proposal
