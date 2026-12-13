"""Pickles のファイル群を、ゲームフォルダーへ自動上書きせずに保全する。"""
import argparse
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tarfile
import zlib
from tempfile import TemporaryDirectory

from drive_sync import Stop, assert_plain, check_spelling, digest, flush_directory, plain_chain, require, validate_name

BUNDLE = "pickles.tar"
MANIFEST = ".gds-pickles-manifest.json"
KINDS = {
    "saves": re.compile(r"\.(?:srm|sav|rtc|eep|fla|sra|mpk|ram|nv|mcr|mcd|dsv|brm|bkr|vmu|vms|gme|pak|sgm)(?:\.bk[0-9]+)?(?:\.sum)?$", re.I),
    "states": re.compile(r"\.(?:state(?:[0-9]+)?|png|ini)$", re.I),
}


def signature(source, kind):
    items, spellings = {}, {}

    def unreadable(error):
        raise error

    plain_chain(Path(source.anchor), source)
    for base, dirs, names in os.walk(source, onerror=unreadable):
        for name in sorted(dirs + names):
            path = Path(base) / name
            rel = path.relative_to(source).as_posix()
            validate_name(rel)
            info = assert_plain(path)
            if kind == "states" and name == ".pending.png" and stat.S_ISREG(info.st_mode):
                continue
            check_spelling(rel, spellings)
            require(not any(part.startswith(".") for part in Path(rel).parts),
                    "Pickles の隠しファイルまたは一時データを確認してください")
            if stat.S_ISDIR(info.st_mode):
                continue
            require(stat.S_ISREG(info.st_mode) and KINDS[kind].search(name),
                    "Pickles に未対応のファイルがあります。元データを維持して停止しました")
            items[rel] = [info.st_size, digest(path), info.st_mtime_ns]
    if kind == "saves":
        for name in items:
            if not name.lower().endswith(".sum"):
                continue
            original = name[:-4]
            require(original in items, "Pickles のチェックサムに対応するセーブがありません")
            try:
                with (source / name).open("rb") as checksum_file:
                    fields = checksum_file.read(1024).decode("ascii").split()
                expected = int(fields[0], 16)
                size = int(fields[1]) if len(fields) > 1 else items[original][0]
            except (ValueError, IndexError, UnicodeError):
                raise Stop("Pickles のチェックサムを解釈できません") from None
            crc = 0
            with (source / original).open("rb") as payload:
                for chunk in iter(lambda: payload.read(1024 * 1024), b""):
                    crc = zlib.crc32(chunk, crc)
            require(crc == expected and size == items[original][0],
                    "Pickles のセーブとチェックサムが一致しません")
    return items


def prepare(source, work, kind, read, durable, describe=None):
    """前回取り込んだ実データと変わった場合だけ、同期対象のアーカイブを置き換える。"""
    archive = work / BUNDLE
    journal = work.parent / "pickles-source.json"
    contents = signature(source, kind)
    if not contents:
        require(not journal.exists() or not read(journal), "Pickles の元データが空になりました。端末を確認してください")
        return
    if journal.exists() and read(journal) == contents:
        return
    total = sum(info[0] for info in contents.values())
    require(shutil.disk_usage(work).free >= total + (len(contents) * 2048) + 64 * 1024**2,
            "Pickles の保全に必要な空き容量がありません")
    with TemporaryDirectory(prefix=".capture-", dir=work.parent) as scratch:
        temp = Path(scratch) / BUNDLE
        with tarfile.open(temp, "w", format=tarfile.PAX_FORMAT) as tar:
            if describe is not None:
                encoded = json.dumps(describe(contents), ensure_ascii=False, sort_keys=True).encode("utf-8")
                info = tarfile.TarInfo(MANIFEST)
                info.size = len(encoded)
                tar.addfile(info, io.BytesIO(encoded))
            for name, (size, _, modified) in sorted(contents.items()):
                info = tarfile.TarInfo(name)
                info.size, info.mode = size, 0o600
                info.pax_headers["mtime"] = format(Decimal(modified).scaleb(-9), "f")
                with (source / name).open("rb") as handle:
                    tar.addfile(info, handle)
        require(signature(source, kind) == contents, "読取中に Pickles のデータが変化しました")
        with tarfile.open(temp, "r:") as tar:
            for member in tar:
                if member.name == MANIFEST:
                    continue
                with tar.extractfile(member) as payload:
                    require(hashlib.file_digest(payload, "sha256").hexdigest() == contents[member.name][1],
                            "Pickles の保全内容が一致しません")
        with temp.open("r+b") as handle:
            os.fsync(handle.fileno())
        temp.replace(archive)
        durable(journal, contents)
        return True


def restore(archive, destination, expected):
    """確認済みの単一アーカイブを、新規ディレクトリーへ復元する。"""
    require(re.fullmatch("[0-9a-f]{64}", expected), "照合用 SHA-256 を指定してください")
    require(not destination.exists() and not destination.is_symlink(), "復元先は未作成の場所を指定してください")
    plain_chain(Path(destination.anchor), destination.parent)
    with TemporaryDirectory(prefix=".restore-", dir=destination.parent) as scratch:
        stage = Path(scratch) / "files"
        stage.mkdir(mode=0o700)
        require(stat.S_ISREG(assert_plain(archive).st_mode), "通常のアーカイブを指定してください")
        with archive.open("rb") as source:
            require(hashlib.file_digest(source, "sha256").hexdigest() == expected, "アーカイブの SHA-256 が一致しません")
            source.seek(0)
            names, paths, spellings = set(), {}, {}
            with tarfile.open(fileobj=source, mode="r:") as tar:
                for index, item in enumerate(tar):
                    if index == 0 and item.name == MANIFEST and item.isfile():
                        names.add(MANIFEST)
                        continue
                    validate_name(item.name)
                    check_spelling(item.name, spellings)
                    require(item.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and item.name not in names,
                            "復元できないアーカイブ項目があります")
                    path = stage / item.name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with tar.extractfile(item) as src, path.open("xb") as dst:
                        shutil.copyfileobj(src, dst)
                        dst.flush()
                        os.fsync(dst.fileno())
                    try:
                        modified = int(Decimal(item.pax_headers.get("mtime", str(item.mtime))).scaleb(9))
                    except (InvalidOperation, OverflowError, ValueError):
                        raise Stop("アーカイブの更新時刻が不正です") from None
                    os.utime(path, ns=(modified, modified))
                    names.add(item.name)
                    paths[path] = digest(path)
            require(bool(paths) and all(digest(path) == value for path, value in paths.items()),
                    "復元ファイルの照合に失敗しました")
            source.seek(0)
            require(hashlib.file_digest(source, "sha256").hexdigest() == expected, "復元中にアーカイブが変化しました")
        require(not destination.exists() and not destination.is_symlink(), "復元先が作成されています")
        for directory, _, _ in os.walk(stage, topdown=False):
            flush_directory(Path(directory))
        stage.rename(destination)
        flush_directory(destination.parent)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    try:
        restore(args.archive, args.destination.absolute(), args.sha256)
    except Stop as error:
        parser.exit(1, str(error) + "\n")
    except (ValueError, OSError, tarfile.TarError):
        parser.exit(1, "復元元と復元先を確認してください\n")
    print("新規ディレクトリーに復元しました")


if __name__ == "__main__":
    main()
