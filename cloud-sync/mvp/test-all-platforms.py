"""muOS 標準メタデータを用いた全対応機種拡張（Issue #19）の検証。"""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from drive_gui import scope_groups, scope_status
from drive_sync import App
from muos_catalog import discover_platform_state, upgrade_discovered_scopes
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
            "libretro": {"Gambatte": {"core": "gambatte_libretro.so"}},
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

    for core in ("mgba", "fceumm", "gambatte", "mupen64plus_next", "yabasanshiro"):
        p = lab / "cores" / f"{core}_libretro.so"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"core-" + core.encode("ascii"))

    # ROM フォルダー配置（SS は意図的に ROM 実フォルダーなし・未配置として確認）
    for folder in ("GBA", "FC", "GB", "NGP", "NGPC", "N64", "Ports"):
        (lab / "local" / "roms" / folder).mkdir(parents=True, exist_ok=True)
    for cat in ("Nintendo NES - Famicom", "Nintendo Game Boy", "SNK Neo Geo Pocket - Color"):
        for sub in ("box", "preview", "text"):
            (lab / "local" / "catalogue" / cat / sub).mkdir(parents=True, exist_ok=True)
    for core in ("mgba", "fceumm", "gambatte", "mupen64plus_next"):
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
    # 検証済み Pickles コアのみ追加され、N64 (mupen64plus_next) は除外
    assert "pickles-fceumm-saves" in by_id and not by_id["pickles-fceumm-saves"]["enabled"]
    assert "pickles-gambatte-saves" in by_id and not by_id["pickles-gambatte-saves"]["enabled"]
    assert "pickles-mupen64plus_next-saves" not in by_id

    _, unsupported, _ = discover_platform_state(upgraded.scopes, lab=lab, production=upgraded.production)
    assert unsupported["n64"]["saves"].startswith("未対応")
    assert unsupported["ports"]["roms"].startswith("未対応")
    assert unsupported["ss"]["roms"].startswith("未対応")

    # 新規 Pickles コア (gambatte) のマニフェスト照合も動作する
    (lab / "local" / "roms" / "GB" / "test.gb").write_bytes(b"gb-rom")
    gb_save_scope = by_id["pickles-gambatte-saves"]
    m = manifest(upgraded, gb_save_scope, {"GB/test.srm": [4, "0" * 64, 1]})
    assert m["core"] == "gambatte" and "GB/test" in m["games"]

    groups = scope_groups(upgraded.scopes)
    assert scope_status(upgraded.scopes, [idx for idx in groups["gba"]["roms"]]) == "ON"
    assert scope_status(upgraded.scopes, [idx for idx in groups["fc"]["roms"]]) == "OFF"
    print("PASS muOS 全機種拡張・共有Catalogue重複排除・未検証セーブ非対応識別")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="ap-") as temp:
        discovery_test(Path(temp), args.rclone.resolve(strict=True))


if __name__ == "__main__":
    main()
