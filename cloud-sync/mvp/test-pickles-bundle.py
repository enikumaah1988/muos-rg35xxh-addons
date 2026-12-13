"""Pickles のアーカイブ同期と上書き禁止の回帰試験。"""
import argparse
import os
from pathlib import Path
import shutil
import zlib
from tempfile import TemporaryDirectory

from drive_sync import App, Stop, digest, durable, read
from pickles_bundle import BUNDLE, prepare, restore


def assert_stops(action, expected):
    try:
        action()
    except Stop as error:
        assert expected in str(error)
    else:
        raise AssertionError("安全停止しませんでした")


def checksum(data):
    return f"{zlib.crc32(data):08X} {len(data)}".encode("ascii")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rclone", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="gds-p-") as temp:
        root = Path(temp)
        source, private = root / "local" / "mgba", root / "private"
        source.mkdir(parents=True)
        private.mkdir()
        (private / "rclone.conf").touch()
        remote = "Gaming/saves/mgba/pickles"
        durable(private / "profile.json", {"model": "rg35xxh", "device": "test", "rclone": str(args.rclone.resolve()),
                                            "scopes": [{"id": "sram", "enabled": True, "format": "pickles",
                                                        "local": str(source), "remote": remote}]})
        local_set = {"dummy.srm": b"sram-a", "dummy.srm.sum": checksum(b"sram-a"),
                     "dummy.srm.bk0": b"older-a", "dummy.srm.bk0.sum": checksum(b"older-a")}
        for name, value in local_set.items():
            (source / name).write_bytes(value)
        app = App(private, lab=root, guard=lambda: None)
        app.sync()
        found = root / "remote" / remote / BUNDLE
        assert found.is_file()
        restored = root / "restored"
        expected = digest(found)
        restore(found, restored, expected)
        assert {p.name: p.read_bytes() for p in restored.iterdir()} == local_set
        assert_stops(lambda: restore(found, restored, expected), "未作成")
        assert_stops(lambda: restore(found, root / "wrong", "0" * 64), "一致")
        stage = root / "remote-update"
        stage.mkdir()
        (restored / "dummy.srm").write_bytes(b"remote-new")
        (restored / "dummy.srm.sum").write_bytes(b"broken")
        assert_stops(lambda: prepare(restored, stage, "saves", read, durable), "解釈できません")
        (restored / "dummy.srm.sum").write_bytes(checksum(b"remote-new"))
        prepare(restored, stage, "saves", read, durable)
        shutil.copyfile(stage / BUNDLE, found)
        app.sync()
        assert (source / "dummy.srm").read_bytes() == local_set["dummy.srm"]
        local_archive = private / "test" / "sram" / "bundle" / BUNDLE
        assert local_archive.read_bytes() == found.read_bytes()
        app.sync()
        assert local_archive.read_bytes() == found.read_bytes()
        assert read(private / "result.json")["bundle_sha256"] == digest(found)
        for path in source.iterdir():
            path.unlink()
        app.sync()
        assert_stops(lambda: prepare(source, local_archive.parent, "saves", read, durable), "空になりました")
        assert local_archive.read_bytes() == found.read_bytes()

        states, work = root / "states", root / "state-archive"
        states.mkdir()
        work.mkdir()
        game = states / "dummy"
        game.mkdir()
        state_set = {"quicksave.state": b"emulated-state", "quicksave.png": b"thumbnail", "states.ini": b"index"}
        for name, data in state_set.items():
            (game / name).write_bytes(data)
        saved=game / "quicksave.state"
        os.utime(saved, ns=(1700000000123456700, 1700000000123456700))
        prepare(states, work, "states", read, durable)
        result = root / "state-restore"
        restore(work / BUNDLE, result, digest(work / BUNDLE))
        assert {p.name: p.read_bytes() for p in (result / "dummy").iterdir()} == state_set
        assert (result / "dummy" / saved.name).stat().st_mtime_ns == saved.stat().st_mtime_ns
        (game / "interrupted.pending").touch()
        assert_stops(lambda: prepare(states, work, "states", read, durable), "未対応")
        print("PASS Pickles SRAM/ステートと付随ファイル、双方向アーカイブ、実データ非上書き、復元と停止")


if __name__ == "__main__":
    main()
