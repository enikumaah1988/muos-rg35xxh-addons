"""muOS 標準メタデータを用いた全対応機種拡張（Issue #19）の検証。"""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from drive_gui import scope_groups, scope_status
from drive_sync import App, Stop
from muos_catalog import VERIFIED_PICKLES_CORES, discover_platform_state, upgrade_discovered_scopes
from pickles_apply import manifest


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def setup_mock_muos(lab):
    core_json = {
        "Nintendo Game Boy Advance": {
            "name": "Nintendo Game Boy Advance",
            "catalogue": "Nintendo Game Boy Advance",
            "friendly": ["gba"],
            "libretro": {"mGBA": {"core": "mgba_libretro.so"}},
        },
        "Nintendo NES - Famicom": {
            "name": "Nintendo NES - Famicom",
            "catalogue": "Nintendo NES - Famicom",
            "friendly": ["fc", "nes"],
            "libretro": {"FCEUmm": {"core": "fceumm_libretro.so"}},
        },
        "Nintendo Game Boy": {
            "name": "Nintendo Game Boy",
            "catalogue": "Nintendo Game Boy",
            "friendly": ["gb"],
            "libretro": {"Gambatte": {"core": "gambatte_libretro.so"}, "mGBA": {"core": "mgba_libretro.so"}},
        },
        "Nintendo SNES - SFC": {
            "name": "Nintendo SNES - SFC",
            "catalogue": "Nintendo SNES - SFC",
            "friendly": ["sfc"],
            "libretro": {"Snes9x": {"core": "snes9x_libretro.so"}},
        },
        "NEC PC Engine": {
            "name": "NEC PC Engine",
            "catalogue": "NEC PC Engine",
            "friendly": ["pce"],
            "libretro": {"Beetle PCE Fast": {"core": "mednafen_pce_fast_libretro.so"}},
        },
        "NEC PC Engine CD": {
            "name": "NEC PC Engine CD",
            "catalogue": "NEC PC Engine CD",
            "friendly": ["pcecd"],
            "libretro": {"Beetle PCE Fast": {"core": "mednafen_pce_fast_libretro.so"}},
        },
        "SNK Neo Geo Pocket - Color": {
            "name": "SNK Neo Geo Pocket - Color",
            "catalogue": "SNK Neo Geo Pocket - Color",
            "friendly": ["ngp", "ngpc"],
            "libretro": {"Beetle NeoPop": {"core": "mednafen_ngp_libretro.so"}},
        },
        "Nintendo N64": {
            "name": "Nintendo N64",
            "catalogue": "Nintendo N64",
            "friendly": ["n64"],
            "libretro": {"Mupen64Plus-Next": {"core": "mupen64plus_next_libretro.so"}},
        },
        "External - Ports": {
            "name": "External - Ports",
            "catalogue": "External - Ports",
            "friendly": ["ports"],
            "libretro": {},
        },
        "Sega Saturn": {
            "name": "Sega Saturn",
            "catalogue": "Sega Saturn",
            "friendly": ["ss"],
            "libretro": {"YabaSanshiro": {"core": "yabasanshiro_libretro.so"}},
        },
    }
    folder_json = {
        "gba": "Nintendo Game Boy Advance",
        "fc": "Nintendo NES - Famicom",
        "gb": "Nintendo Game Boy",
        "sfc": "Nintendo SNES - SFC",
        "pce": "NEC PC Engine",
        "pcecd": "NEC PC Engine CD",
        "ngp": "SNK Neo Geo Pocket - Color",
        "ngpc": "SNK Neo Geo Pocket - Color",
        "n64": "Nintendo N64",
        "ports": "External - Ports",
        "ss": "Sega Saturn",
    }
    write_json(lab / "muos" / "manifest" / "core.json", core_json)
    write_json(lab / "muos" / "name" / "folder.json", folder_json)
    (lab / "muos" / "content" / "SS").mkdir(parents=True, exist_ok=True)
    (lab / "muos" / "content" / "SS" / "core.cfg").write_text("yabasanshiro_libretro.so\nSega Saturn\n", encoding="utf-8")
    (lab / "muos" / "content" / "PCE").mkdir(parents=True, exist_ok=True)
    (lab / "muos" / "content" / "PCE" / "core.cfg").write_text("mednafen_pce_fast_libretro.so\nNEC PC Engine\n", encoding="utf-8")
    (lab / "muos" / "content" / "PCECD").mkdir(parents=True, exist_ok=True)
    (lab / "muos" / "content" / "PCECD" / "core.cfg").write_text("mednafen_pce_fast_libretro.so\nNEC PC Engine CD\n", encoding="utf-8")

    for core in ("mgba", "snes9x", "mednafen_pce_fast", "fceumm", "gambatte", "mupen64plus_next", "yabasanshiro"):
        p = lab / "cores" / f"{core}_libretro.so"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"core-" + core.encode("ascii"))

    # ROM フォルダー配置（SS は意図的に ROM 実フォルダーなし・未配置として確認）
    for folder in ("GBA", "FC", "GB", "SFC", "PCE", "PCECD", "NGP", "NGPC", "N64", "Ports"):
        (lab / "local" / "roms" / folder).mkdir(parents=True, exist_ok=True)
    for cat in ("Nintendo NES - Famicom", "Nintendo Game Boy", "SNK Neo Geo Pocket - Color"):
        for sub in ("box", "preview", "text"):
            (lab / "local" / "catalogue" / cat / sub).mkdir(parents=True, exist_ok=True)
    for core in ("mgba", "snes9x", "mednafen_pce_fast", "fceumm", "gambatte", "mupen64plus_next"):
        for sub in ("sram", "state"):
            (lab / "local" / "pickles" / sub / core).mkdir(parents=True, exist_ok=True)


def discovery_test(base, rclone):
    lab = base / "lab"
    root = base / "cfg"
    root.mkdir(parents=True)
    setup_mock_muos(lab)
    existing_gba = {
        "id": "roms-gba",
        "local": str(lab / "local" / "roms" / "GBA"),
        "remote": "Gaming/roms/gba",
        "enabled": True,
        "label": "GBA の ROM",
    }
    write_json(root / "profile.json", {
        "model": "rg35xxh",
        "device": "rg35xxh-test",
        "rclone": str(rclone),
        "scopes": [existing_gba],
    })
    app = App(root, lab=lab, guard=lambda: None)
    upgraded = upgrade_discovered_scopes(app)

    # 既存範囲の設定値は一切変更されない
    assert upgraded.scopes[0] == existing_gba
    by_id = {s["id"]: s for s in upgraded.scopes}
    assert "roms-fc" in by_id and not by_id["roms-fc"]["enabled"]
    assert "roms-gb" in by_id and not by_id["roms-gb"]["enabled"]
    assert "roms-n64" in by_id and not by_id["roms-n64"]["enabled"]
    assert "roms-ngp" in by_id and "roms-ngpc" in by_id
    # 共有 Catalogue (NGP/NGPC) が重複せず 1 件だけ安全に登録される
    ngp_cats = [s for s in upgraded.scopes if "Neo Geo Pocket" in s["local"]]
    assert len(ngp_cats) == 3  # box, preview, text 各1件
    # Ports は ROM/セーブ対象に含まれない、未配置 SS は勝手にフォルダーを作らない
    assert "roms-ports" not in by_id
    assert "roms-ss" not in by_id and not (lab / "local" / "roms" / "SS").exists()
    # R01: 検証済み Pickles コアは実証済み4コアのみ。未検証コア (fceumm/gambatte/mupen64plus_next) は除外
    assert set(VERIFIED_PICKLES_CORES) == {"mgba", "mednafen_pce", "mednafen_pce_fast", "snes9x"}
    assert "pickles-snes9x-saves" in by_id and not by_id["pickles-snes9x-saves"]["enabled"]
    assert "pickles-fceumm-saves" not in by_id
    assert "pickles-gambatte-saves" not in by_id
    assert "pickles-mupen64plus_next-saves" not in by_id
    # R02: 共有コア (GB に mgba、PCE/PCECD が mednafen_pce_fast を共有) は勝手に有効化・登録しない
    assert "pickles-mednafen_pce_fast-saves" not in by_id
    assert not any(s.get("rom_scope") == "roms-gb" for s in upgraded.scopes if s.get("format") == "pickles")
    assert not any(s.get("rom_scope") == "roms-pcecd" for s in upgraded.scopes if s.get("format") == "pickles")

    _, unsupported, _ = discover_platform_state(upgraded.scopes, lab=lab, production=upgraded.production)
    assert "未検証" in unsupported["fc"]["saves"]
    assert "共有保存先" in unsupported["gb"]["saves"]
    assert "共有保存先" in unsupported["pcecd"]["saves"]
    assert unsupported["n64"]["saves"].startswith("未対応")
    assert unsupported["ports"]["roms"].startswith("未対応")
    assert unsupported["ss"]["roms"].startswith("未対応")

    # 検証済み4コア (snes9x) は manifest 照合が通り、未検証コア (gambatte) は安全停止する
    (lab / "local" / "roms" / "SFC" / "mario.sfc").write_bytes(b"sfc-rom")
    sfc_save_scope = by_id["pickles-snes9x-saves"]
    m = manifest(upgraded, sfc_save_scope, {"SFC/mario.srm": [4, "0" * 64, 1]})
    assert m["core"] == "snes9x" and "SFC/mario" in m["games"]

    (lab / "local" / "roms" / "GB" / "test.gb").write_bytes(b"gb-rom")
    fake_gb_scope = {"id": "pickles-gambatte-saves", "local": str(lab / "local" / "pickles" / "sram" / "gambatte"),
                     "remote": "Gaming/saves/gambatte/pickles", "rom_scope": "roms-gb", "enabled": False}
    try:
        manifest(upgraded, fake_gb_scope, {"GB/test.srm": [4, "0" * 64, 1]})
    except Stop as err:
        assert "検証対象コアではありません" in str(err)
    else:
        raise AssertionError("未検証コアの manifest が停止しませんでした")

    groups = scope_groups(upgraded.scopes)
    assert scope_status(upgraded.scopes, [idx for idx in groups["gba"]["roms"]]) == "ON"
    assert scope_status(upgraded.scopes, [idx for idx in groups["fc"]["roms"]]) == "OFF"

    # R06: 既存の有効 Pickles 範囲に対し、別機種が共有コアを使う場合（無効なら許可、有効なら安全停止）
    pce_profile = base / "r6"
    pce_profile.mkdir(parents=True)
    (pce_profile / "rclone.conf").touch()
    (lab / "local" / "roms" / "PCE" / "pc.pce").write_bytes(b"pce-rom")
    (lab / "local" / "pickles" / "sram" / "mednafen_pce_fast" / "PCE").mkdir(parents=True, exist_ok=True)
    (lab / "local" / "pickles" / "sram" / "mednafen_pce_fast" / "PCE" / "pc.srm").write_bytes(b"sram")
    (lab / "remote" / "Gaming" / "roms" / "pce").mkdir(parents=True, exist_ok=True)
    (lab / "remote" / "Gaming" / "roms" / "pcecd").mkdir(parents=True, exist_ok=True)
    (lab / "remote" / "Gaming" / "saves" / "pfast").mkdir(parents=True, exist_ok=True)
    r06_scopes = [
        {"id": "roms-pce", "local": str(lab / "local" / "roms" / "PCE"), "remote": "Gaming/roms/pce", "enabled": True, "label": "PCE ROM"},
        {"id": "roms-pcecd", "local": str(lab / "local" / "roms" / "PCECD"), "remote": "Gaming/roms/pcecd", "enabled": False, "label": "PCECD ROM"},
        {"id": "pfast-s", "local": str(lab / "local" / "pickles" / "sram" / "mednafen_pce_fast"),
         "remote": "Gaming/saves/pfast", "format": "pickles", "rom_scope": "roms-pce", "enabled": True, "label": "PCE セーブ"},
    ]
    write_json(pce_profile / "profile.json", {"model": "rg35xxh", "device": "t", "rclone": str(rclone), "scopes": r06_scopes})
    r06_app = App(pce_profile, lab=lab, guard=lambda: None)
    r06_app.sync()
    # 後から別機種 (PCECD) を有効化すると、共有コア (mednafen_pce_fast) 検出により同期が安全停止する
    r06_app.toggle(1)
    try:
        r06_app.sync()
    except Stop as err:
        assert "共有コア・保存先" in str(err) and "PCECD" in str(err)
    else:
        raise AssertionError("共有コア有効化時に同期が停止しませんでした")

    # R06 追補: OFF の別機種でも実 ROM と共有コア割り当てがある場合は競合として安全停止する
    r06_app.toggle(1)  # PCECD を OFF に戻す
    pcecd_rom = lab / "local" / "roms" / "PCECD" / "dracula.chd"
    pcecd_rom.write_bytes(b"pcecd-rom")
    try:
        r06_app.sync()
    except Stop as err:
        assert "共有コア・保存先" in str(err) and "PCECD" in str(err)
    else:
        raise AssertionError("OFF 機種の共有コア・実 ROM 競合で停止しませんでした")
    # 別コアへ切り替えれば競合せず同期できる
    (lab / "muos" / "content" / "PCECD" / "core.cfg").write_text("beetle_supergrafx_libretro.so\nNEC PC Engine CD\n", encoding="utf-8")
    r06_app.sync()
    pcecd_rom.unlink()

    # R06 追補: 未登録フォルダに共有コアと実 ROM がある場合も安全停止する
    sgx_rom_dir = lab / "local" / "roms" / "SGX"
    sgx_rom_dir.mkdir(parents=True, exist_ok=True)
    (sgx_rom_dir / "daimakaimura.sgx").write_bytes(b"sgx-rom")
    (lab / "muos" / "content" / "SGX").mkdir(parents=True, exist_ok=True)
    (lab / "muos" / "content" / "SGX" / "core.cfg").write_text("mednafen_pce_fast_libretro.so\nNEC SuperGrafx\n", encoding="utf-8")
    try:
        r06_app.sync()
    except Stop as err:
        assert "共有コア・保存先" in str(err) and "SGX" in str(err)
    else:
        raise AssertionError("未登録機種の共有コア・実 ROM 競合で停止しませんでした")
    (sgx_rom_dir / "daimakaimura.sgx").unlink()

    # R06 追補: 単に複数候補コアに含まれるだけ（GB 等で mGBA が候補にあるが未割り当て）では過剰停止しない
    gb_profile = base / "r6-gb"
    gb_profile.mkdir(parents=True)
    (gb_profile / "rclone.conf").touch()
    (lab / "local" / "roms" / "GBA" / "sample.gba").write_bytes(b"gba-rom")
    (lab / "local" / "roms" / "GB" / "tetris.gb").write_bytes(b"gb-rom")
    (lab / "local" / "pickles" / "sram" / "mgba" / "GBA").mkdir(parents=True, exist_ok=True)
    (lab / "local" / "pickles" / "sram" / "mgba" / "GBA" / "sample.srm").write_bytes(b"gba-sram")
    (lab / "remote" / "Gaming" / "roms" / "gba").mkdir(parents=True, exist_ok=True)
    (lab / "remote" / "Gaming" / "saves" / "mgba").mkdir(parents=True, exist_ok=True)
    write_json(gb_profile / "profile.json", {
        "model": "rg35xxh", "device": "t", "rclone": str(rclone),
        "scopes": [
            {"id": "roms-gba", "local": str(lab / "local" / "roms" / "GBA"), "remote": "Gaming/roms/gba", "enabled": True, "label": "GBA ROM"},
            {"id": "mgba-s", "local": str(lab / "local" / "pickles" / "sram" / "mgba"), "remote": "Gaming/saves/mgba",
             "format": "pickles", "rom_scope": "roms-gba", "enabled": True, "label": "GBA セーブ"},
        ],
    })
    App(gb_profile, lab=lab, guard=lambda: None).sync()

    print("PASS muOS 全機種拡張・実証済み4コア限定・共有コア保護・未検証セーブ非対応識別")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="ap-") as temp:
        discovery_test(Path(temp), args.rclone.resolve(strict=True))


if __name__ == "__main__":
    main()
