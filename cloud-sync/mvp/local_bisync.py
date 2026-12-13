"""保全ブランチのローカル bisync 試験から再利用したパス検査と排他。"""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat


def safe_slug(value):
    if not re.fullmatch("[a-z0-9][a-z0-9_-]{0,39}", value) or re.fullmatch(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])", value):
        raise ValueError("英小文字の機種・コア識別子を指定してください")
    return value


def assert_plain(path):
    # rcloneの状態一覧名には両端の絶対パスが入る。
    if os.name == "nt" and len(str(path)) >= 240:
        path = Path(chr(92)*2 + "?" + chr(92) + str(path))
    status = path.lstat()
    if stat.S_ISLNK(status.st_mode) or getattr(status, "st_file_attributes", 0) & 0x400:
        raise ValueError("リンクまたは再解析ポイントは使用できません")
    return status


def plain_chain(root, path):
    relative = path.relative_to(root)
    for item in (root, *(root.joinpath(*relative.parts[:i]) for i in range(1, len(relative.parts)+1))):
        assert_plain(item)


@contextmanager
def exclusive(pair):
    lock = pair / "sync.lock"
    with lock.open("x", encoding="ascii") as handle:
        handle.write(f"{os.getpid()}\n")
    try:
        yield
    finally:
        lock.unlink()


