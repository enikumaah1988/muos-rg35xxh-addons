"""反映前にゲームと形式を照合し、現行データを残して Pickles の受信版を適用する。"""
from pathlib import Path, PurePosixPath
import json
import os
import re
import shutil
import struct
import tarfile
import uuid
import zlib

from drive_sync import (CONFLICT, Stop, digest, durable, exclusive, flush_directory,
                        plain_chain, read, require, validate_name)
from pickles_bundle import BUNDLE, KINDS, MANIFEST, restore, signature


def core_and_kind(app, scope):
    source, _ = app.endpoints(scope)
    return source.name, app.remote_category(scope)


def game_groups(contents, kind):
    paths = [PurePosixPath(name) for name in contents]
    anchors = {p.parent for p in paths if p.name == "states.ini"}
    if kind == "states":
        anchors |= {p.parent for p in paths if p.suffix == ".state"
                    and not any(p.is_relative_to(anchor) for anchor in anchors)}
    groups = {}
    for p in paths:
        if kind == "saves":
            suffix = KINDS[kind].search(p.name)
            require(suffix is not None, "Pickles SRAM の拡張子を確認してください")
            game = p.with_name(p.name[:suffix.start()])
        else:
            candidates = [anchor for anchor in anchors if p.is_relative_to(anchor)]
            require(len(candidates) == 1 and candidates[0] != PurePosixPath("."), "Pickles ステートのゲームを特定できません")
            game = candidates[0]
        groups.setdefault(game.as_posix(), []).append(p.as_posix())
    return groups


def manifest(app, scope, contents):
    core, kind = core_and_kind(app, scope)
    rom_scope = next((entry for entry in app.scopes if entry["id"] == scope.get("rom_scope")), None)
    require(rom_scope and app.remote_category(rom_scope) == "roms",
            "Pickles の対応 ROM 範囲を設定してください")
    rom_home, _ = app.endpoints(rom_scope)
    plain_chain(Path(rom_home.anchor), rom_home)
    groups = game_groups(contents, kind)
    extensions = {"mgba": {".gba"}, "mednafen_pce": {".pce"}, "mednafen_pce_fast": {".pce"},
                  "snes9x": {".sfc", ".smc"}}
    require(core in extensions, "Pickles の検証対象コアではありません")
    matches = {}
    stems = {Path(game).name.casefold() for game in groups}
    for path in rom_home.rglob("*"):
        if path.suffix.lower() in extensions[core] and path.stem.casefold() in stems and path.is_file():
            plain_chain(rom_home, path)
            matches.setdefault(path.stem.casefold(), []).append(path)
    games = {}
    for game in groups:
        roms = matches.get(Path(game).name.casefold(), [])
        require(len(roms) == 1, "Pickles の保存名に対応する ROM を一意に確認できません")
        rom = roms[0]
        relative = (rom.parent.relative_to(rom_home.parent) / rom.stem).as_posix()
        require(relative == game, "Pickles のゲーム相対パスが ROM の配置と一致しません")
        games[game] = digest(rom)
    core_dir = Path("/opt/muos/share/core") if app.lab is None else app.lab / "cores"
    library = core_dir / (core + "_libretro.so")
    require(library.is_file(), "Pickles のコアを確認できません")
    return {"version": 1, "core": core, "kind": kind, "core_sha256": digest(library),
            "games": games, "files": contents}


def _archive_manifest(archive):
    try:
        with tarfile.open(archive, "r:") as tar:
            item = tar.next()
            require(item is not None and item.name == MANIFEST and item.isfile() and item.size <= 2 * 1024**2,
                    "受信版に照合用の情報がありません。送信端末を更新してください")
            result = json.load(tar.extractfile(item))
            files = result.get("files") if isinstance(result, dict) else None
            require(isinstance(files, dict) and bool(files) and isinstance(result.get("games"), dict),
                    "受信版の照合情報が不正です")
            for name, value in files.items():
                validate_name(name)
                require(isinstance(value, list) and len(value) == 3
                        and type(value[0]) is int and value[0] >= 0
                        and isinstance(value[1], str) and re.fullmatch("[0-9a-f]{64}", value[1])
                        and type(value[2]) is int, "受信版のファイル情報が不正です")
            return result
    except (tarfile.TarError, UnicodeError, ValueError):
        raise Stop("受信版の照合用情報を確認できません") from None


def received(app):
    rows = []
    for scope in app.scopes:
        if scope.get("format") != "pickles":
            continue
        pair = app.state_root / scope["id"]
        receipt = pair / "pickles-received.json"
        if receipt.exists():
            rows.append((scope, read(receipt)))
    return rows


def record_receipt(pair, archive, drive, local_origin):
    key = digest(archive)
    receipt = pair / "pickles-received.json"
    if key == local_origin:
        return False
    durable(receipt, {"sha256": key, "drive": drive})
    return True


def _format_check(staged, kind, groups):
    if kind != "states":
        return
    for names in groups.values():
        states = {name for name in names if Path(name).suffix == ".state"}
        require(bool(states), "ステート本体が見つからないゲームがあります")
        for name in names:
            path = staged / name
            if path.suffix == ".png":
                require(PurePosixPath(name).with_suffix(".state").as_posix() in states,
                        "画像に対応するステートがありません")
            if name not in states:
                continue
            with path.open("rb") as stream:
                header = stream.read(32)
                require(len(header) == 32, "Pickles ステートが途中で切れています")
                magic, version, flags, core_size, cheevo, core_crc, cheevo_crc = struct.unpack_from("<4sHHIIII", header)
                require(magic == b"PKST" and version == 1 and flags in (0, 1) and core_size > 0
                        and bool(flags) == bool(cheevo) and path.stat().st_size == 32 + core_size + cheevo,
                        "未対応または破損した Pickles ステート形式です")
                for size, expected in ((core_size, core_crc), (cheevo, cheevo_crc)):
                    checksum = 0
                    remaining = size
                    while remaining:
                        block = stream.read(min(remaining, 1024 * 1024))
                        require(bool(block), "Pickles ステートが途中で切れています")
                        checksum = zlib.crc32(block, checksum)
                        remaining -= len(block)
                    require(not size or checksum == expected, "Pickles ステートのチェックサムが一致しません")


def _recover(app, scope, pair):
    transaction = pair / "pickles-apply.json"
    if not transaction.exists():
        return
    info = read(transaction)
    source, _ = app.endpoints(scope)
    token = info["run"]
    require(info["source"] == str(source) and source.parent.stat().st_dev == info["media"],
            "中断時と異なる保存先です。元の媒体を取り付けてください")
    require(re.fullmatch(r"[0-9a-f]{32}", token), "反映の復旧情報が不正です")
    folder = source.parent / (".gds-apply-" + token)
    plain_chain(Path(folder.anchor), folder)
    old = folder / "previous"
    staged = folder / "staged"
    _, kind = core_and_kind(app, scope)
    app.guard()
    if info.get("committed"):
        durable(pair / "pickles-source.json", info["after"])
        durable(pair / "pickles-origin.json", info["sha256"])
        (pair / "pickles-received.json").unlink(missing_ok=True)
    elif old.exists():
        require(signature(old, kind) == info["before"], "反映前の保全と一致しません")
        if source.exists():
            require(signature(source, kind) == info["after"],
                    "中断後にゲームデータが変わりました。保全先を維持して停止します")
            require(not staged.exists(), "反映の復旧先を確認してください")
            source.rename(staged)
        old.rename(source)
        flush_directory(source.parent)
        require(signature(source, kind) == info["before"], "反映前の復元照合に失敗しました")
    transaction.unlink()
    flush_directory(pair)


def recover(app):
    for scope in app.scopes:
        if scope.get("format") == "pickles":
            _recover(app, scope, app.state_root / scope["id"])


def preview(app, scope, receipt):
    pair = app.state_root / scope["id"]
    archive = pair / "bundle" / BUNDLE
    data = _archive_manifest(archive)
    require(isinstance(data.get("games"), dict), "ゲームの照合情報がありません")
    return sorted(data["games"])


def apply(app, scope, receipt):
    from drive_sync import App

    app.guard()
    with exclusive(app.root):
        app.require_current_profile()
        app = App(app.root, lab=app.lab, guard=app.guard)
        scope = next((s for s in app.scopes if s["id"] == scope["id"]), None)
        require(scope and scope.get("format") == "pickles" and not (app.root / "pending.json").exists(),
                "同期が未完了です。反映できません")
        recover(app)
        pair = app.state_root / scope["id"]
        require(receipt == read(pair / "pickles-received.json"), "受信版が変わりました。確認し直してください")
        baseline = read(pair / "baseline.json")
        archive = pair / "bundle" / BUNDLE
        require(receipt["drive"] == baseline["drive"] and receipt["sha256"] == baseline.get("bundle_sha256"),
                "同期を照合済みの受信版ではありません")
        require(not any(CONFLICT.search(name) and name not in baseline.get("accepted_conflicts", {})
                        for name in baseline["files"]), "未解決の競合があります")
        source, _ = app.endpoints(scope)
        core, kind = core_and_kind(app, scope)
        before = signature(source, kind)
        run = uuid.uuid4().hex
        folder = source.parent / (".gds-apply-" + run)
        metadata = _archive_manifest(archive)
        files = metadata.get("files")
        require(isinstance(files, dict) and files and metadata.get("core") == core and metadata.get("kind") == kind,
                "受信版のコアまたは保存形式が一致しません")
        expected = manifest(app, scope, files)
        require(metadata == expected, "コアの版、ゲーム ROM、または保存形式が一致しません")
        need = sum(value[0] for value in before.values()) + 2 * sum(value[0] for value in files.values())
        require(shutil.disk_usage(source.parent).free >= need + 16 * 1024**2,
                "既存セーブの保全に必要な空き容量がありません")
        folder.mkdir(mode=0o700)
        transaction = pair / "pickles-apply.json"
        try:
            incoming, staged, previous = (folder / name for name in ("incoming", "staged", "previous"))
            restore(archive, incoming, receipt["sha256"])
            contents = signature(incoming, kind)
            require({p.relative_to(incoming).as_posix() for p in incoming.rglob("*") if p.is_file()} == set(contents),
                    "受信版に未承認のファイルがあります")
            require({k: v[:2] for k, v in contents.items()} == {k: v[:2] for k, v in files.items()},
                    "受信版のファイル一式が照合情報と一致しません")
            groups = game_groups(contents, kind)
            _format_check(incoming, kind, groups)
            shutil.copytree(source, staged, symlinks=True)
            if kind == "states":
                for game in groups:
                    if (staged / game).is_dir():
                        shutil.rmtree(staged / game)
            else:
                for game, names in game_groups(before, kind).items():
                    if game in groups:
                        for name in names:
                            (staged / name).unlink()
            shutil.copytree(incoming, staged, dirs_exist_ok=True)
            after = signature(staged, kind)
            require(all(after.get(k, [])[:2] == v[:2] for k, v in files.items()), "反映用データの検証に失敗しました")
            for path in staged.rglob("*"):
                if path.is_file():
                    with path.open("r+b") as handle:
                        os.fsync(handle.fileno())
            for directory, _, _ in os.walk(staged, topdown=False):
                flush_directory(Path(directory))
            app.guard()
            require(signature(source, kind) == before, "確認中にゲームの保存データが変わりました")
            info = {"run": run, "sha256": receipt["sha256"], "source": str(source),
                    "media": source.parent.stat().st_dev, "before": before, "after": after}
            durable(transaction, info)
            source.rename(previous)
            flush_directory(source.parent)
            flush_directory(folder)
            staged.rename(source)
            flush_directory(source.parent)
            require(signature(source, kind) == after and signature(previous, kind) == before,
                    "反映後または事前保全の照合に失敗しました")
            durable(transaction, info | {"committed": True})
            _recover(app, scope, pair)
            durable(app.report_root / "pickles-last-apply.json",
                    {"scope": scope.get("label", scope["id"]), "backup": str(previous), "games": sorted(groups)})
        except Exception:
            if transaction.exists():
                _recover(app, scope, pair)
            raise
        finally:
            if not transaction.exists():
                if (folder / "previous").exists():
                    shutil.rmtree(folder / "incoming", ignore_errors=True)
                else:
                    shutil.rmtree(folder, ignore_errors=True)
