"""4コアの対応付けと受信保護・反映・失敗時復旧の回帰。"""
import argparse
import shutil
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import PropertyMock, patch
import zlib

from drive_sync import App, Stop, digest, durable, read
from pickles_apply import apply, manifest, preview, received
from pickles_bundle import BUNDLE, prepare


CORES = {"mgba": ".gba", "mednafen_pce": ".pce", "mednafen_pce_fast": ".pce", "snes9x": ".sfc"}


def generate(path, prefix, tag, kind):
    home = path / prefix
    home.mkdir(parents=True, exist_ok=True)
    if kind == "saves":
        sram = home / "dummy.srm"
        sram.write_bytes(tag)
        (home / "dummy.srm.sum").write_text(f"{zlib.crc32(tag):08X} {len(tag)}")
        return sram
    game = home / "dummy"
    game.mkdir(exist_ok=True)
    state = game / "quicksave.state"
    header = struct.pack("<4sHHIIII8x", b"PKST", 1, 0, len(tag), 0, zlib.crc32(tag), 0)
    state.write_bytes(header + tag)
    (game / "quicksave.png").write_bytes(b"preview")
    (game / "states.ini").write_text("[quicksave]")
    return state


def exercise(root, core, kind, rclone):
    source, private = root / "local" / core, root / "p"
    rom_dir = root / "local" / "ROM"
    for name in (source, private, root / "cores", rom_dir):
        name.mkdir(parents=True, exist_ok=True)
    rom = rom_dir / ("dummy" + CORES[core])
    rom.write_bytes(b"dummy rom")
    (root / "cores" / (core + "_libretro.so")).write_bytes(b"dummy compatible core")
    (private / "rclone.conf").touch()
    remote = f"{kind}/{core}/pickles"
    target = {"id": "t", "enabled": True, "format": "pickles", "local": str(source),
              "remote": remote, "rom_scope": "rom"}
    durable(private / "profile.json",
            {"model": "rg35xxh", "device": "t", "rclone": str(rclone),
             "scopes": [target, {"id": "rom", "enabled": False, "local": str(rom_dir),
                                 "remote": "roms/dummy"}]})
    app = App(private, lab=root, guard=lambda: None)
    path = generate(source, "ROM", b"local", kind)
    original = path.read_bytes()
    app.sync()
    staging, donor = root / "donor-bundle", root / "donor"
    staging.mkdir()
    wanted = generate(donor, "ROM", b"remote", kind).read_bytes()
    prepare(donor, staging, kind, read, durable, lambda files: manifest(app, target, files))
    remote_archive = root / "remote" / remote / BUNDLE
    shutil.copyfile(staging / BUNDLE, remote_archive)
    incoming_sha = digest(remote_archive)
    app.sync()
    assert path.read_bytes() == original
    choice, receipt = received(app)[0]
    assert preview(app, choice, receipt) == ["ROM/dummy"]

    path = generate(source, "ROM", b"local-play-more", kind)
    newer_local = path.read_bytes()
    app.sync()
    assert digest(remote_archive) == incoming_sha and receipt == received(app)[0][1]
    rom.write_bytes(b"wrong rom")
    try:
        apply(app, choice, receipt)
    except Stop as error:
        assert "ゲーム ROM" in str(error)
    else:
        raise AssertionError("異なる ROM に適用された")
    rom.write_bytes(b"dummy rom")

    rename = Path.rename
    def fail_install(path, dest):
        if path.name == "staged" and dest == source:
            raise OSError("simulated installation failure")
        return rename(path, dest)

    with patch.object(type(source), "rename", fail_install):
        try:
            apply(app, choice, receipt)
        except OSError:
            pass
        else:
            raise AssertionError("失敗を検出しなかった")
    assert path.read_bytes() == newer_local and received(app)[0][1] == receipt
    apply(app, choice, receipt)
    assert path.read_bytes() == wanted and received(app) == []
    backup = Path(read(private / "pickles-last-apply.json")["backup"])
    assert (backup / path.relative_to(source)).read_bytes() == newer_local
    app.sync()
    assert digest(remote_archive) == incoming_sha


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rclone", required=True, type=Path)
    args = parser.parse_args()
    # Windows の rclone 作業ファイル名を短く保ちつつ、本番ルートの分岐を通す。
    with patch.object(App, "production", new_callable=PropertyMock, return_value=True):
        for core in CORES:
            for kind in ("saves", "states"):
                with TemporaryDirectory(prefix="a-") as temp:
                    exercise(Path(temp), core, kind, args.rclone.resolve())
                    print("PASS", core, kind)


if __name__ == "__main__":
    main()
