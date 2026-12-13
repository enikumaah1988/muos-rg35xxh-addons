"""実 rclone とローカルの架空データだけを使う MVP の回帰試験。"""
import argparse
from pathlib import Path
import tempfile
from unittest.mock import patch

from drive_sync import App, Stop, durable, read


def blocked(action, reason):
    try:
        action()
    except (Stop, FileExistsError) as error:
        assert reason in str(error), str(error)
    else:
        raise AssertionError("安全停止しませんでした")


def fixture(root, executable):
    left, right, private = root / "local" / "saves", root / "remote" / "Gaming" / "saves" / "mgba", root / "private"
    left.mkdir(parents=True)
    private.mkdir()
    (private / "rclone.conf").touch()
    durable(private / "profile.json", {"model": "rg35xxh", "device": "test", "rclone": str(executable),
                                       "scopes": [{"id": "gba", "enabled": True,
                                                   "local": str(left), "remote": "Gaming/saves/mgba"}]})
    return App(private, lab=root, guard=lambda: None), left, right


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", type=Path, required=True)
    executable = parser.parse_args().rclone.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="gds-") as temp:
        app, left, right = fixture(Path(temp), executable)
        for index in range(8):
            (left / f"d{index}.srm").write_bytes(f"dummy-{index}".encode())
        (left / "rclone.conf").write_text("placeholder")
        (left / "game.log").write_text("placeholder")
        with patch("drive_sync.shutil.disk_usage") as space:
            space.return_value.free = 1
            blocked(app.sync, "空き容量")
        assert not right.exists()
        app.sync()
        assert (right / "d0.srm").read_bytes() == b"dummy-0"
        assert not (right / "rclone.conf").exists() and not (right / "game.log").exists()
        print("PASS 初回、容量不足、認証設定とログの除外")
        (left / "d0.srm").write_bytes(b"device edit")
        (right / "d1.srm").write_bytes(b"shared edit")
        app.sync()
        assert (right / "d0.srm").read_bytes() == b"device edit"
        assert (left / "d1.srm").read_bytes() == b"shared edit"
        (right / "d2.srm").unlink()
        app.sync()
        result = read(app.root / "result.json")
        assert not (left / "d2.srm").exists()
        assert (Path(result["local_backup"]) / "d2.srm").read_bytes() == b"dummy-2"
        (left / "d3.srm").unlink()
        app.sync()
        assert not (right / "d3.srm").exists()
        assert (Path(read(app.root / "result.json")["drive_backup"]) / "d3.srm").read_bytes() == b"dummy-3"
        print("PASS 双方向変更と両方向の削除退避")
        app.toggle(0)
        (left / "disabled.srm").write_bytes(b"skip")
        blocked(app.sync, "選択")
        assert not (right / "disabled.srm").exists()
        app.toggle(0)
        (left / "d4.srm").write_bytes(b"local edit")
        (right / "d4.srm").write_bytes(b"remote edit")
        blocked(app.sync, "競合")
        result = read(app.root / "result.json")
        assert len(result["conflicts"]) == 2, result
        for endpoint in (left, right):
            assert {(endpoint / name).read_bytes() for name in result["conflicts"]} == {b"local edit", b"remote edit"}
        print("PASS 無効化と競合の両版保全")
        (app.root / "sync.lock").touch()
        blocked(app.sync, "sync.lock")
        (app.root / "sync.lock").unlink()
        durable(app.root / "pending.json", {})
        blocked(app.sync, "pending.json")
        (app.root / "pending.json").unlink()
        listing = next(app.root.glob("test/gba/state/*.lst"))
        listing.write_bytes(b"corrupted")
        blocked(app.sync, "同期状態")
        print("PASS 多重起動・前回未完了・状態破損で停止")
    with tempfile.TemporaryDirectory(prefix="gds-") as temp:
        app, left, right = fixture(Path(temp), executable)
        right.mkdir(parents=True)
        (left / "collision.srm").write_bytes(b"local only")
        (right / "collision.srm").write_bytes(b"remote only")
        blocked(app.sync, "競合")
        assert (left / "collision.srm").read_bytes() == b"local only"
        assert (right / "collision.srm").read_bytes() == b"remote only"
        assert not (left / "RCLONE_TEST").exists() and not (right / "RCLONE_TEST").exists()
        assert read(app.root / "result.json")["conflicts"] == ["collision.srm"]
        (right / "collision.srm").rename(right / "other.srm")
        app.sync()
        for endpoint in (left, right):
            assert (endpoint / "collision.srm").read_bytes() == b"local only"
            assert (endpoint / "other.srm").read_bytes() == b"remote only"
        print("PASS 初回の同名・異内容を上書きせず停止、仕分け後に両端の和集合")


if __name__ == "__main__":
    main()
