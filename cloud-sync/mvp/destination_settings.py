"""同一アカウント内で同期先と状態の選択を一つのプロファイル変更として確定する。"""
import configparser
from contextlib import ExitStack
from copy import copy
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tarfile

from account_settings import IDENTITY, auth_transaction, credential_bytes, snapshot, temporary
from drive_browser import Folder, folder_trail
from drive_sync import (CONFLICT, FINGERPRINT, MARKER, Stop, assert_plain, destination_state, digest,
                        durable, endpoint_fingerprint, flush_directory, plain_chain, read, require)
from pickles_bundle import BUNDLE, MANIFEST, signature


@dataclass(frozen=True)
class Destination:
    identity: tuple[str, str]
    current: tuple[Folder, ...]
    selected: tuple[Folder, ...]
    trial: tuple[Folder, ...]
    before: str
    after: str
    returning: bool = False
    verified_scopes: int = 0
    verification_digest: str = ""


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


def check_archives(profile, get, account, root_id, selected, *, skip=None):
    ids = profile.get("previous_folder_ids", [])
    hashes = profile.get("previous_destinations", [])
    require(isinstance(ids, list) and all(isinstance(value, str) for value in ids)
            and len(set(ids)) == len(ids) and len(set(hashes)) == len(hashes)
            and [endpoint_fingerprint(account, key) for key in ids] == hashes,
            "保全済み接続先の配置を照合できません")
    for key in ids:
        if key == skip:
            continue
        trail = folder_trail(get, root_id, key)
        require(bool(trail) and not overlaps(trail, selected), "保全済みの旧接続先と重複または包含しています")


def _verify_unsynced_disk(root, pair):
    if not os.path.lexists(pair):
        return
    plain_chain(root, pair)
    require(stat.S_ISDIR(assert_plain(pair).st_mode), "復帰先の状態領域を確認してください")
    for entry in pair.iterdir():
        info = assert_plain(entry)
        require(entry.name == "state" and stat.S_ISDIR(info.st_mode) and not any(entry.iterdir()),
                "復帰先に未完了または破損した同期状態があります")


def _verify_unsynced_pair(probe, scope, pair, *, require_empty=False):
    _verify_unsynced_disk(probe.root, pair)
    _, remote = probe.endpoints(scope)
    right = probe.inventory(remote, missing=True)
    if right is not None:
        if require_empty:
            require(not right, "復帰先の同期履歴の有無を確認できないため停止しました")
        require(MARKER not in right and (scope.get("format") != "pickles" or BUNDLE not in right),
                "復帰先の Drive に同期履歴マーカーがあるため、同期状態を確認できません")


def _legacy_fingerprint(root, device, scopes):
    drives = set()
    identity = root / IDENTITY
    if os.path.lexists(identity):
        plain_chain(root, identity)
        value = read(identity)
        require(isinstance(value, str) and FINGERPRINT.fullmatch(value), "初期接続先の識別情報が不正です")
        drives.add(value)
    legacy_dir = root / device
    if os.path.lexists(legacy_dir):
        plain_chain(root, legacy_dir)
        require(stat.S_ISDIR(assert_plain(legacy_dir).st_mode), "初期接続先の状態領域を確認してください")
        scope_ids = {scope["id"] for scope in scopes}
        for entry in legacy_dir.iterdir():
            require(stat.S_ISDIR(assert_plain(entry).st_mode) and entry.name in scope_ids,
                    "初期接続先の状態領域が不正です")
            baseline = entry / "baseline.json"
            if os.path.lexists(baseline):
                saved = read(baseline)
                drive = saved.get("drive") if isinstance(saved, dict) else None
                require(isinstance(drive, str) and FINGERPRINT.fullmatch(drive), "初期接続先の同期状態が不正です")
                drives.add(drive)
            else:
                _verify_unsynced_disk(root, entry)
            for marker in ("delete-edit.json", "pickles-received.json"):
                path = entry / marker
                if os.path.lexists(path):
                    held = read(path)
                    drive = held.get("drive") if isinstance(held, dict) else None
                    require(isinstance(drive, str) and FINGERPRINT.fullmatch(drive), "初期接続先の保留状態が不正です")
                    drives.add(drive)
    require(len(drives) <= 1, "初期接続先の状態領域に複数の接続先が混在しています")
    return next(iter(drives), None)


def _resolve_legacy_destination(app, known):
    recorded = app.profile.get("legacy_destination")
    observed = _legacy_fingerprint(app.root, app.device, app.scopes)
    if recorded is not None:
        require(isinstance(recorded, str) and FINGERPRINT.fullmatch(recorded) and recorded in known,
                "初期接続先の識別情報が不正です")
        require(observed is None or observed == recorded, "初期接続先の状態領域と識別情報が一致しません")
        return recorded
    if observed is not None:
        require(observed in known, "初期接続先の状態領域が既知の接続先と一致しません")
        return observed
    return None


def _verify_archive_contents(archive, local_name, kind, real_contents):
    archived, manifest_data = {}, None
    try:
        with tarfile.open(archive, "r:") as tar:
            for index, member in enumerate(tar):
                if index == 0 and member.name == MANIFEST and member.isfile():
                    manifest_data = json.load(tar.extractfile(member))
                    require(isinstance(manifest_data, dict)
                            and isinstance(manifest_data.get("files"), dict)
                            and manifest_data.get("core") == local_name
                            and manifest_data.get("kind") == kind,
                            "復帰先の Pickles 照合情報が一致しません")
                    continue
                require(member.isfile() and member.name not in archived,
                        "復帰先の Pickles アーカイブ項目が不正です")
                with tar.extractfile(member) as payload:
                    sha = hashlib.file_digest(payload, "sha256").hexdigest()
                archived[member.name] = [member.size, sha]
    except (tarfile.TarError, UnicodeError, ValueError):
        raise Stop("復帰先の Pickles アーカイブを確認できません") from None
    require(bool(archived) and set(archived) <= set(real_contents)
            and all(archived[name] == real_contents[name][:2] for name in archived),
            "復帰先の Pickles アーカイブ内容と実データが一致しません")
    if manifest_data is not None:
        require({name: value[:2] for name, value in manifest_data["files"].items()} == archived,
                "復帰先の Pickles 照合情報とアーカイブが一致しません")
    else:
        require(archived == {name: value[:2] for name, value in real_contents.items()},
                "復帰先の Pickles アーカイブと実データが一致しません")


def _verify_pickles_return(probe, scope, pair, saved, filters):
    local, _ = probe.endpoints(scope)
    kind = probe.remote_category(scope)
    real_contents = signature(local, kind)
    work = pair / "bundle"
    plain_chain(probe.root, work)
    require(stat.S_ISDIR(assert_plain(work).st_mode), "復帰先の Pickles 作業領域を確認してください")
    accepted = saved.get("accepted_conflicts", {})
    require(not any(CONFLICT.search(item.name) and item.name not in accepted for item in work.iterdir()),
            "復帰先に未解決の競合版があります")
    require(probe.inventory(work, filters) == saved["files"], "復帰先の Pickles アーカイブ一覧が一致しません")
    archive, journal, origin = work / BUNDLE, pair / "pickles-source.json", pair / "pickles-origin.json"
    if BUNDLE in saved["files"]:
        require(archive.is_file() and stat.S_ISREG(assert_plain(archive).st_mode),
                "復帰先の Pickles アーカイブがありません")
        require(saved.get("bundle_sha256") == digest(archive), "復帰先の Pickles アーカイブが一致しません")
        require(origin.is_file() and read(origin) == saved["bundle_sha256"],
                "復帰先の Pickles 由来情報が一致しません")
        require(journal.is_file() and read(journal) == real_contents,
                "ローカルの Pickles 実データが前回の同期状態と一致しません")
        _verify_archive_contents(archive, local.name, kind, real_contents)
        return local, kind, real_contents
    else:
        require(not real_contents, "ローカルの Pickles 実データが前回の同期状態と一致しません")
        require(not os.path.lexists(archive) and not os.path.lexists(origin)
                and (not journal.exists() or not read(journal)),
                "復帰先の Pickles 状態が一致しません")
        return local, kind, real_contents


def _verify_local_tree(local):
    plain_chain(Path(local.anchor), local)
    require(stat.S_ISDIR(assert_plain(local).st_mode), "復帰先のローカル保存先を確認してください")

    def walk_error(error):
        raise error

    for base, dirs, files in os.walk(local, onerror=walk_error):
        for name in [*dirs, *files]:
            info = assert_plain(Path(base) / name)
            require(stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode), "通常ファイルのみ同期できます")


def _verify_return_destination(app, descriptor, target, candidate, legacy_fp, credential_root, recorded_scopes, progress):
    guard = getattr(app, "guard", None)
    if callable(guard):
        guard()
    part_dir = destination_state(app.root, candidate)
    legacy_dir = app.root / app.device
    if legacy_fp is not None and candidate == legacy_fp:
        require(not os.path.lexists(part_dir), "復帰先の状態領域が重複しています")
        target_state_root, target_report_root = legacy_dir, app.root
        if not os.path.lexists(legacy_dir):
            require(not any(os.path.lexists(app.root / name)
                            for name in ("result.json", IDENTITY, "pickles-last-apply.json")),
                    "初期接続先の状態ディレクトリが見つかりません")
    else:
        target_state_root = target_report_root = part_dir
    for path in (target_state_root, target_report_root):
        if os.path.lexists(path):
            plain_chain(app.root, path)
            require(stat.S_ISDIR(assert_plain(path).st_mode), "復帰先の状態領域を確認してください")
    report = target_report_root / "result.json"
    if os.path.lexists(report):
        result = read(report)
        require(result.get("status") not in ("停止", "来歴未確認の競合") or not result.get("conflicts"),
                "復帰先に未解決の競合があります")
    identity_path = target_report_root / IDENTITY
    if os.path.lexists(identity_path):
        require(read(identity_path) == candidate, "復帰先の接続先識別が一致しません")
    if target_state_root.exists():
        allowed = {scope["id"] for scope in app.scopes}
        if target_state_root == target_report_root:
            allowed |= {"result.json", IDENTITY, "pickles-last-apply.json", "sync-status.json",
                        "sync-status-unconfirmed.json"}
        for entry in target_state_root.iterdir():
            assert_plain(entry)
            require(entry.name in allowed, "復帰先の状態領域に未知の項目があります")

    if recorded_scopes is not None:
        require(set(recorded_scopes) <= {scope["id"] for scope in app.scopes},
                "復帰先の同期履歴に含まれる範囲が現在の設定にありません")

    probe = copy(app)
    probe.profile = app.profile | {
        "production_root_id": target,
        "credential_root_id": credential_root,
        "state_partition": candidate,
    }
    if legacy_fp is not None:
        probe.profile["legacy_destination"] = legacy_fp
    if descriptor is not None:
        probe.auth_guard_fd = descriptor

    summary = hashlib.sha256()
    summary.update(json.dumps([candidate, str(target_state_root)]).encode("utf-8"))
    verified_ids = []
    pickles_checks = []
    recorded_set = set(recorded_scopes) if recorded_scopes is not None else None
    for index, scope in enumerate(app.scopes, 1):
        progress(f"復帰先を照合中 ({index}/{len(app.scopes)}) {scope.get('label', scope['id'])}")
        pair = target_state_root / scope["id"]
        baseline = pair / "baseline.json"
        if not os.path.lexists(baseline):
            if recorded_set is not None:
                require(scope["id"] not in recorded_set, "復帰先の同期履歴がある範囲の状態が消失しています")
            _verify_unsynced_pair(probe, scope, pair, require_empty=recorded_set is None)
            continue
        verified_ids.append(scope["id"])
        plain_chain(app.root, pair)
        require(not any((pair / name).exists() for name in ("delete-edit.json", "pickles-received.json",
                                                           "pickles-apply.json")),
                "復帰先に未解決の競合・未反映の受信版・中断した反映があります")
        filters, state = pair / "filters.txt", pair / "state"
        require(filters.is_file() and state.is_dir(), "復帰先の同期状態が不足しています")
        assert_plain(filters)
        assert_plain(state)
        saved = read(baseline)
        require(isinstance(saved, dict) and saved.get("drive") == candidate, "復帰先の状態領域が一致しません")
        local, remote = probe.endpoints(scope)
        settings = probe.filter_text(scope)
        pickles = scope.get("format") == "pickles"
        expected_identity = [str(local), remote, local.stat().st_dev, *(["pickles-bundle-v1"] if pickles else [])]
        require(filters.read_text(encoding="utf-8") == settings and saved.get("filters") == settings
                and saved.get("identity") == expected_identity and saved.get("state") == probe.state_hashes(state),
                "復帰先の端点または同期設定が一致しません")
        files = saved.get("files")
        accepted = saved.get("accepted_conflicts", {})
        require(isinstance(files, dict) and isinstance(accepted, dict) and MARKER in files
                and saved.get("conflict_archive") is None
                and not any(CONFLICT.search(name) and name not in accepted for name in files),
                "復帰先に未解決の競合があります")
        _verify_local_tree(local)
        if pickles:
            pickles_checks.append(_verify_pickles_return(probe, scope, pair, saved, filters))
        else:
            require(probe.inventory(local, filters) == files,
                    "復帰先のローカル内容が前回の同期状態と一致しません")
        right = probe.inventory(remote, filters, missing=True)
        require(right is not None and right == files, "復帰先の Drive 内容が前回の同期状態と一致しません")
        summary.update(json.dumps([scope["id"], digest(baseline), files], sort_keys=True).encode("utf-8"))
    require(target_state_root.is_dir() and bool(verified_ids), "復帰先の同期履歴を確認できないため停止しました")
    return len(verified_ids), summary.hexdigest(), pickles_checks, sorted(verified_ids)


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


def destination_change(app, target, identity, approved=None, progress=lambda text: None):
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
            previous_ids = app.profile.get("previous_folder_ids", [])
            previous_hashes = app.profile.get("previous_destinations", [])
            known = (*previous_hashes, previous_fingerprint)
            require(old_id not in previous_ids and previous_fingerprint not in previous_hashes,
                    "保全済み接続先の記録が不正です")
            storage = root / "destinations"
            if os.path.lexists(storage):
                require(stat.S_ISDIR(assert_plain(storage).st_mode), "接続先の状態領域を確認してください")
            check_archives(app.profile, get, account, root_id, selected, skip=target if target in previous_ids else None)
            legacy_fp = _resolve_legacy_destination(inspected, known)
            returning = candidate != previous_fingerprint and candidate in previous_hashes
            require(returning == (target in previous_ids), "以前の接続先の識別情報が一致しません")
            if old_id != target:
                require(not overlaps(current, selected), "現在の同期先と親子関係にあるフォルダーは選べません")
                if not returning:
                    require(all(destination_state(root, candidate) != destination_state(root, old) for old in known)
                            and not os.path.lexists(destination_state(root, candidate)),
                            "新しい接続先の状態領域を確認してください")
            synced_scopes = app.profile.get("synced_scopes", {})
            require(isinstance(synced_scopes, dict) and set(synced_scopes) <= set(known)
                    and all(isinstance(k, str) and FINGERPRINT.fullmatch(k)
                            and isinstance(v, list) and len(set(v)) == len(v)
                            and all(isinstance(s, str) and bool(s) for s in v)
                            for k, v in synced_scopes.items()),
                    "接続先の同期履歴記録が不正です")
            current_synced_ids = sorted(
                scope["id"] for scope in app.scopes if (app.state_root / scope["id"] / "baseline.json").exists())
            require(set(synced_scopes.get(previous_fingerprint, ())) <= set(current_synced_ids),
                    "現在の接続先で同期履歴のある範囲の状態が失われています")
            trial = ()
            if trial_configured:
                trial_id = trial_folder(trial_root)
                require(bool(trial_id) and trial_id not in (root_id, "root"),
                        "試験用Driveの専用フォルダーを確認してください")
                trial = folder_trail(get, root_id, trial_id)
                require(bool(trial) and not overlaps(trial, selected),
                        "本番用と試験用の同期先が重複または包含しています")
            if returning:
                verified_scopes, verification_digest, pickles_checks, verified_ids = _verify_return_destination(
                    inspected, descriptor, target, candidate, legacy_fp,
                    config["root_folder_id"], synced_scopes.get(candidate), progress)
            else:
                verified_scopes, verification_digest, pickles_checks, verified_ids = 0, "", [], []
            proposal = Destination(identity, current, selected, trial, previous_fingerprint, candidate,
                                   returning, verified_scopes, verification_digest)
            if approved is None:
                return proposal
            folder_fields = lambda item: (item.identity, item.current, item.selected,
                                          item.trial, item.before, item.after)
            require(folder_fields(approved) == folder_fields(proposal),
                    "承認後にフォルダーの配置または表示名が変わりました。確認し直してください")
            require(approved == proposal,
                    "承認後に復帰先の同期状態または照合結果が変わりました。確認し直してください")
            if candidate == previous_fingerprint:
                return proposal
            next_previous_ids = [key for key in previous_ids if key != target] + [old_id]
            next_previous_hashes = [key for key in previous_hashes if key != candidate] + [previous_fingerprint]
            effective_legacy = legacy_fp if legacy_fp is not None else (
                previous_fingerprint if app.profile.get("state_partition") is None else None)
            next_synced = {key: list(value) for key, value in synced_scopes.items() if key in known}
            next_synced[previous_fingerprint] = current_synced_ids
            if returning:
                next_synced[candidate] = verified_ids
            profile = app.profile | {
                "production_root_id": target,
                "credential_root_id": config["root_folder_id"],
                "state_partition": candidate,
                "previous_destinations": next_previous_hashes,
                "previous_folder_ids": next_previous_ids,
                "synced_scopes": next_synced,
            }
            if effective_legacy is not None:
                profile["legacy_destination"] = effective_legacy
        # 認証ファイルと旧状態には書き込まず、有効な組み合わせを一度の置換で選ぶ。
        with temporary(app) as work:
            next_profile = Path(work) / "profile.json"
            durable(next_profile, profile)
            if returning:
                guard = getattr(app, "guard", None)
                if callable(guard):
                    guard()
                for local_path, kind, recorded in pickles_checks:
                    require(signature(local_path, kind) == recorded,
                            "照合中にローカルの Pickles 実データが変化しました")
            next_profile.replace(root / "profile.json")
            try:
                flush_directory(root)
            except OSError:
                raise Stop("変更の保存を確認できません。同期せずアプリを開き直し、表示された同期先を確認してください") from None
            app.profile = profile
        return proposal
