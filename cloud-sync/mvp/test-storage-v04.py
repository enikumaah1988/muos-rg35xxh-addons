"""共通ストレージ構成 v0.4 対応の PC 隔離試験（新旧パス対応・非混在・同期・安全停止・GUI整合）。"""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from drive_gui import (
    home_dashboard_data,
    scope_groups,
    system_folder_labels,
    upgrade_default_profile,
)
from drive_sync import App, Stop, classify_remote_category, durable, read
from home_status import observe_targets
from muos_catalog import discover_platform_state, upgrade_discovered_scopes


def blocked(action, reason):
    try:
        action()
    except Stop as err:
        assert reason in str(err), str(err)
    else:
        raise AssertionError(f"安全停止しませんでした: {reason}")


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def setup_v04_muos(lab):
    core_json = {
        "Nintendo SNES - SFC": {
            "name": "Nintendo SNES - SFC",
            "catalogue": "Nintendo SNES - SFC",
            "friendly": ["sfc"],
            "libretro": {"Snes9x": {"core": "snes9x_libretro.so"}},
        },
        "Nintendo Game Boy Advance": {
            "name": "Nintendo Game Boy Advance",
            "catalogue": "Nintendo Game Boy Advance",
            "friendly": ["gba"],
            "libretro": {"mGBA": {"core": "mgba_libretro.so"}},
        },
    }
    folder_json = {"sfc": "Nintendo SNES - SFC", "gba": "Nintendo Game Boy Advance"}
    write_json(lab / "muos" / "manifest" / "core.json", core_json)
    write_json(lab / "muos" / "name" / "folder.json", folder_json)
    (lab / "cores").mkdir(parents=True, exist_ok=True)
    (lab / "cores" / "snes9x_libretro.so").write_bytes(b"snes9x")
    (lab / "local" / "roms" / "SFC").mkdir(parents=True, exist_ok=True)
    (lab / "local" / "roms" / "GBA").mkdir(parents=True, exist_ok=True)
    for sub in ("box", "preview", "text"):
        (lab / "local" / "catalogue" / "Nintendo SNES - SFC" / sub).mkdir(parents=True, exist_ok=True)
        (lab / "local" / "catalogue" / "Nintendo Game Boy Advance" / sub).mkdir(parents=True, exist_ok=True)
    bios_dir = lab / "local" / "MUOS" / "bios"
    bios_dir.mkdir(parents=True, exist_ok=True)
    (lab / "muos" / "bindmap").write_text(f"bios|SDCARD|{bios_dir}\n", encoding="utf-8")


def test_path_mapping_and_coexistence_block(executable):
    # 1. 新旧カテゴリの対応解決と未認定ディレクトリ拒否
    for expected, remote in (
        ("bios", "system"),
        ("bios", "bios"),
        ("artwork", "muos/catalogue/sfc/box"),
        ("artwork", "muos/catalogue/sfc/preview"),
        ("artwork", "artwork/muos/sfc/box"),
        ("metadata", "muos/catalogue/sfc/text"),
        ("metadata", "metadata/muos/sfc"),
        ("configs", "config/retroarch/muos/mgba"),
        ("configs", "configs/mgba"),
        ("roms", "roms/sfc"),
        ("saves", "saves/snes9x/pickles"),
        ("states", "states/snes9x/pickles"),
    ):
        assert classify_remote_category(remote) == expected

    for bad in (
        "thumbnails/sfc", "playlists/retroarch", "screenshots/ra", "cheats/snes",
        "muos/theme/retro", "muos/config/muos", "muos/catalogue/sfc/other", "backups/run1",
    ):
        blocked(lambda r=bad: classify_remote_category(r), "対応付け")

    # 2. 旧新スコープ混在・同時書込み防止・既存プロファイル保護・baseline 無断流用禁止
    with TemporaryDirectory(prefix="", ignore_cleanup_errors=(os.name == "nt")) as td:
        base = Path(td)
        lab = base / "lab"
        priv = base / "google-drive-sync-production"
        priv.mkdir()
        (priv / "rclone.conf").touch()
        setup_v04_muos(lab)

        # 既存旧構成のプロファイル（artwork/metadata/bios）を起動しても既存設定は壊れず、
        # upgrade_discovered_scopes は重複する v0.4 新範囲を自動追記しない
        legacy_scopes = [
            {"id": "roms-sfc", "enabled": True,
             "local": str(lab / "local" / "roms" / "SFC"), "remote": "roms/sfc", "label": "SFC ROM"},
            {"id": "bios", "enabled": True,
             "local": str(lab / "local" / "MUOS" / "bios"), "remote": "bios", "label": "旧 BIOS"},
            {"id": "artwork-sfc-box", "enabled": True,
             "local": str(lab / "local" / "catalogue" / "Nintendo SNES - SFC" / "box"),
             "remote": "artwork/muos/sfc/box", "label": "SFC Box"},
            {"id": "metadata-sfc", "enabled": True,
             "local": str(lab / "local" / "catalogue" / "Nintendo SNES - SFC" / "text"),
             "remote": "metadata/muos/sfc", "catalogue_text": True, "label": "SFC Text"},
        ]
        durable(priv / "profile.json", {
            "model": "rg35xxh", "device": "rg35xxh-main", "rclone": str(executable), "scopes": legacy_scopes,
        })
        app = App(priv, lab=lab, guard=lambda: None)
        # 旧プロファイルでは既存 4 範囲を維持したまま upgrade_default_profile は不干渉
        assert upgrade_default_profile(app) is app
        upgraded = upgrade_discovered_scopes(app)
        up_ids = {s["id"] for s in upgraded.scopes}
        assert "system" not in up_ids
        assert "catalogue-sfc-box" not in up_ids
        assert "catalogue-sfc-text" not in up_ids
        # 未登録だった preview と gba は v0.4 新パス（OFF）で安全に追加される
        assert "catalogue-sfc-preview" in up_ids and not next(s for s in upgraded.scopes if s["id"] == "catalogue-sfc-preview")["enabled"]
        assert "catalogue-gba-box" in up_ids

        # 旧と新を同じ論理資産に対して同時登録すると起動時に安全停止（同時書込み防止）
        bad_mix_bios = [
            {"id": "bios", "enabled": False,
             "local": str(lab / "local" / "MUOS" / "bios"), "remote": "bios", "label": "旧 BIOS"},
            {"id": "system", "enabled": False,
             "local": str(lab / "local" / "roms" / "SFC"), "remote": "system", "label": "新 BIOS"},
        ]
        # Note: use distinct dummy paths under lab/local so slot check itself (beyond local overlap) also rejects
        write_json(priv / "profile.json", {"model": "rg35xxh", "device": "d", "rclone": str(executable), "scopes": bad_mix_bios})
        blocked(lambda: App(priv, lab=lab, guard=lambda: None), "競合")

        # 旧 baseline を新範囲 (system) へそのままコピーして流用しようとすると停止
        (lab / "local" / "MUOS" / "bios" / "gba.bin").write_bytes(b"bios-v1")
        clean_legacy = [{"id": "bios", "enabled": True,
                         "local": str(lab / "local" / "MUOS" / "bios"), "remote": "bios", "label": "旧 BIOS"}]
        durable(priv / "profile.json", {"model": "rg35xxh", "device": "d", "rclone": str(executable), "scopes": clean_legacy})
        App(priv, lab=lab, guard=lambda: None).sync()
        old_state_dir = priv / "d" / "bios"
        new_state_dir = priv / "d" / "system"
        new_state_dir.mkdir(parents=True)
        for p in old_state_dir.iterdir():
            if p.is_file():
                (new_state_dir / p.name).write_bytes(p.read_bytes())
        (new_state_dir / "state").mkdir(exist_ok=True)
        for p in (old_state_dir / "state").iterdir():
            (new_state_dir / "state" / p.name).write_bytes(p.read_bytes())
        durable(priv / "profile.json", {
            "model": "rg35xxh", "device": "d", "rclone": str(executable),
            "scopes": [{"id": "system", "enabled": True,
                        "local": str(lab / "local" / "MUOS" / "bios"), "remote": "system", "label": "共通 BIOS"}],
        })
        app_reused = App(priv, lab=lab, guard=lambda: None)
        blocked(app_reused.sync, "変わりました")
    print("PASS v0.4 パス対応・未認定拒否・旧新併用抑止・旧baseline流用防止")


def test_v04_sync_flows_and_gui(executable):
    with TemporaryDirectory(prefix="", ignore_cleanup_errors=(os.name == "nt")) as td:
        base = Path(td)
        lab = base / "lab"
        priv = base / "google-drive-sync-production"
        priv.mkdir()
        (priv / "rclone.conf").touch()
        setup_v04_muos(lab)

        durable(priv / "profile.json", {"model": "rg35xxh", "device": "rg35xxh-v04", "rclone": str(executable), "scopes": []})
        app = upgrade_discovered_scopes(App(priv, lab=lab, guard=lambda: None))
        by_id = {s["id"]: i for i, s in enumerate(app.scopes)}
        # 新規検出パスがすべて v0.4 であり既定 OFF
        assert app.scopes[by_id["system"]]["remote"] == "system" and not app.scopes[by_id["system"]]["enabled"]
        assert app.scopes[by_id["catalogue-sfc-box"]]["remote"] == "muos/catalogue/sfc/box"
        assert app.scopes[by_id["catalogue-sfc-preview"]]["remote"] == "muos/catalogue/sfc/preview"
        assert app.scopes[by_id["catalogue-sfc-text"]]["remote"] == "muos/catalogue/sfc/text"

        # UI / ホーム集計の確認
        app.set_scopes_enabled([
            by_id["system"], by_id["roms-sfc"],
            by_id["catalogue-sfc-box"], by_id["catalogue-sfc-preview"], by_id["catalogue-sfc-text"],
        ], True)
        tg = observe_targets(app, "consistent")
        assert (tg["active_systems"], tg["total_systems"], tg["enabled_count"]) == (1, 2, 5), tg
        assert tg["categories"]["bios"] == "有効"
        assert tg["categories"]["media"] == "一部有効"  # sfc 有効 + gba 無効
        groups = scope_groups(app.scopes)
        assert len(groups["sfc"]["artwork"]) == 2 and len(groups["sfc"]["metadata"]) == 1
        assert "bios" in groups["other"]
        labels = system_folder_labels(app.scopes)
        _, right, _ = home_dashboard_data(app, None, False, "", 0, [], labels)
        assert right[0] == "対象機種: 1 / 2 機種" and "画像 2 · 説明 1" in right[1], right

        # 実ファイル配置して初回同期 -> S1 無変更省略 -> 双方向 -> 競合 -> 削除退避
        bios_local = lab / "local" / "MUOS" / "bios"
        sfc_rom = lab / "local" / "roms" / "SFC"
        sfc_box = lab / "local" / "catalogue" / "Nintendo SNES - SFC" / "box"
        sfc_prev = lab / "local" / "catalogue" / "Nintendo SNES - SFC" / "preview"
        sfc_text = lab / "local" / "catalogue" / "Nintendo SNES - SFC" / "text"
        (bios_local / "scph5501.BIN").write_bytes(b"bios-bin")
        (sfc_rom / "Chrono.sfc").write_bytes(b"sfc-rom")
        (sfc_box / "Chrono.png").write_bytes(b"box-png")
        (sfc_prev / "Chrono.png").write_bytes(b"prev-png")
        for k in range(6):
            (sfc_prev / f"seed_{k}.png").write_bytes(f"seed-{k}".encode())
        (sfc_text / "Chrono.txt").write_bytes(b"text-desc")

        app.sync()
        remote = lab / "remote"
        assert (remote / "system" / "scph5501.BIN").read_bytes() == b"bios-bin"
        assert (remote / "roms" / "sfc" / "Chrono.sfc").read_bytes() == b"sfc-rom"
        assert (remote / "muos" / "catalogue" / "sfc" / "box" / "Chrono.png").read_bytes() == b"box-png"
        assert (remote / "muos" / "catalogue" / "sfc" / "preview" / "Chrono.png").read_bytes() == b"prev-png"
        assert (remote / "muos" / "catalogue" / "sfc" / "text" / "Chrono.txt").read_bytes() == b"text-desc"

        # S1 無変更省略
        app.sync()
        st_s1 = read(app.report_root / "sync-status.json")
        assert all(sc["outcome"] == "unchanged" for sc in st_s1["current"]["scopes"])

        # 双方向更新（box/preview/text は相互非干渉）+ 削除退避
        (sfc_text / "Chrono.txt").write_bytes(b"text-v2")
        (remote / "muos" / "catalogue" / "sfc" / "box" / "Chrono.png").write_bytes(b"box-v2")
        (sfc_prev / "Chrono.png").unlink()
        app.sync()
        assert (remote / "muos" / "catalogue" / "sfc" / "text" / "Chrono.txt").read_bytes() == b"text-v2"
        assert (sfc_box / "Chrono.png").read_bytes() == b"box-v2"
        assert not (remote / "muos" / "catalogue" / "sfc" / "preview" / "Chrono.png").exists()

        # 競合検知（box 同名ファイル同時更新）
        (sfc_box / "Chrono.png").write_bytes(b"box-local-conflict")
        (remote / "muos" / "catalogue" / "sfc" / "box" / "Chrono.png").write_bytes(b"box-remote-conflict")
        blocked(app.sync, "競合版を両端に保全しました")
        rep = read(app.report_root / "result.json")
        assert len(rep["conflicts"]) == 2
        archive = Path(rep["conflict_archive"])
        archive.mkdir(parents=True)
        for cname in rep["conflicts"]:
            (archive / cname).write_bytes((sfc_box / cname).read_bytes())
        for ep in (sfc_box, remote / "muos" / "catalogue" / "sfc" / "box"):
            (ep / "Chrono.png").write_bytes(b"box-resolved")
        app.sync()

        # backups/ が通常同期から除外（v0.4 同期で remote/system 等へ混入しない）
        assert not (remote / "system" / "backups").exists()
    print("PASS v0.4 検出・GUI集計・初回/双方向/S1省略/競合/退避")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", type=Path, required=True)
    executable = parser.parse_args().rclone.resolve(strict=True)
    test_path_mapping_and_coexistence_block(executable)
    test_v04_sync_flows_and_gui(executable)
    print("ALL PASSED test-storage-v04")


if __name__ == "__main__":
    main()
