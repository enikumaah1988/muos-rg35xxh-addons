"""共通ストレージ構成 v0.4 対応の PC 隔離試験（新旧パス対応・非混在・同期・安全停止・GUI整合・レビュー回帰）。"""
import argparse
from copy import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from destination_settings import _legacy_fingerprint, _verify_return_destination, _verify_unsynced_pair
from drive_gui import (
    home_dashboard_data,
    scope_groups,
    system_folder_labels,
    upgrade_default_profile,
)
from drive_sync import App, MARKER, Stop, classify_remote_category, destination_state, digest, durable, read
from home_status import observe_targets
from muos_catalog import discover_platform_state, upgrade_discovered_scopes


def snapshot_tree(paths):
    """指定パス配下の全ディレクトリ・ファイル内容ハッシュを採取し、停止時の不変性を検証する。"""
    snap = {}
    for root in paths:
        root = Path(root)
        key_prefix = str(root)
        if not root.exists():
            snap[key_prefix] = "<MISSING>"
            continue
        if root.is_file():
            snap[key_prefix] = hashlib.sha256(root.read_bytes()).hexdigest()
            continue
        snap[key_prefix] = "<DIR>"
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort()
            for name in sorted(dirnames):
                snap[str(Path(dirpath) / name)] = "<DIR>"
            for name in sorted(filenames):
                fp = Path(dirpath) / name
                snap[str(fp)] = digest(fp)
    return snap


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

        # V04-m02: 上書き退避・削除退避の中身（元ファイルの内容）まで照合
        st_bidi = read(app.report_root / "sync-status.json")
        by_scope_rep = {sc["id"]: sc.get("detail") or {} for sc in st_bidi["current"]["scopes"]}
        box_local_bak = Path(by_scope_rep["catalogue-sfc-box"]["local_backup"])
        text_drive_bak = Path(by_scope_rep["catalogue-sfc-text"]["drive_backup"])
        prev_drive_bak = Path(by_scope_rep["catalogue-sfc-preview"]["drive_backup"])
        assert (box_local_bak / "Chrono.png").read_bytes() == b"box-png"
        assert (text_drive_bak / "Chrono.txt").read_bytes() == b"text-desc"
        assert (prev_drive_bak / "Chrono.png").read_bytes() == b"prev-png"

        # 競合検知（box 同名ファイル同時更新）+ V04-m02 競合保全版の実内容検証
        (sfc_box / "Chrono.png").write_bytes(b"box-local-conflict")
        (remote / "muos" / "catalogue" / "sfc" / "box" / "Chrono.png").write_bytes(b"box-remote-conflict")
        blocked(app.sync, "競合版を両端に保全しました")
        rep = read(app.report_root / "result.json")
        assert len(rep["conflicts"]) == 2
        conflict_contents = {(sfc_box / cname).read_bytes() for cname in rep["conflicts"]}
        assert conflict_contents == {b"box-local-conflict", b"box-remote-conflict"}
        archive = Path(rep["conflict_archive"])
        archive.mkdir(parents=True)
        for cname in rep["conflicts"]:
            (archive / cname).write_bytes((sfc_box / cname).read_bytes())
        assert {(archive / cname).read_bytes() for cname in rep["conflicts"]} == {
            b"box-local-conflict", b"box-remote-conflict",
        }
        for ep in (sfc_box, remote / "muos" / "catalogue" / "sfc" / "box"):
            (ep / "Chrono.png").write_bytes(b"box-resolved")
        app.sync()

        # backups/ が通常同期から除外（v0.4 同期で remote/system 等へ混入しない）
        assert not (remote / "system" / "backups").exists()
    print("PASS v0.4 検出・GUI集計・初回/双方向/S1省略/競合/退避(内容一致)")


def test_template_upgrade_regression():
    """V04-M01: 旧10/16範囲、既存17範囲、カスタム、94範囲/28有効における upgrade_default_profile 非退行。"""
    template = read(Path(__file__).with_name("profile.production.example.json"))
    legacy_overrides = {
        "catalogue-pce-box": {"id": "artwork-pce-box", "remote": "artwork/muos/pce/box"},
        "catalogue-gba-box": {"id": "artwork-gba-box", "remote": "artwork/muos/gba/box"},
        "catalogue-sfc-box": {"id": "artwork-sfc-box", "remote": "artwork/muos/sfc/box"},
        "catalogue-sfc-preview": {"id": "artwork-sfc-preview", "remote": "artwork/muos/sfc/preview"},
        "catalogue-sfc-text": {"id": "metadata-sfc", "remote": "metadata/muos/sfc"},
    }
    legacy_template = [sc | legacy_overrides.get(sc["id"], {}) for sc in template["scopes"]]
    assert len(legacy_template) == 17

    with TemporaryDirectory(prefix="", ignore_cleanup_errors=(os.name == "nt")) as td:
        base = Path(td)
        priv = base / "google-drive-sync-production"
        priv.mkdir()
        (priv / "rclone.conf").write_bytes(b"existing-auth")
        (priv / "sync-status.json").write_bytes(b"existing-status")

        # 1. 旧10範囲 -> 既存ID/パス/enabled・状態類を保持しつつ旧世代17範囲へ拡張
        legacy10 = [
            sc | {"enabled": sc["id"] in ("roms-gba", "artwork-sfc-box")}
            for sc in legacy_template
            if sc.get("format") != "pickles" and sc["id"] != "roms-ps1"
            or sc["id"] in ("pickles-mgba-saves", "pickles-mgba-states")
        ]
        assert len(legacy10) == 10
        state_files = []
        for sc in legacy10:
            sdir = priv / template["device"] / sc["id"]
            (sdir / "state").mkdir(parents=True)
            bf = sdir / "baseline.json"
            ff = sdir / "filters.txt"
            sf = sdir / "state" / "x.lst"
            bf.write_bytes(b"keep-baseline")
            ff.write_bytes(b"keep-filters")
            sf.write_bytes(b"keep-state")
            state_files.extend([bf, ff, sf])
        state_files.extend([priv / "rclone.conf", priv / "sync-status.json"])
        before_state = snapshot_tree(state_files)

        prof10 = template | {"scopes": legacy10}
        durable(priv / "profile.json", prof10)
        app10 = Mock(root=priv, scopes=legacy10, profile=prof10)
        with patch("drive_gui.App") as reopen:
            assert upgrade_default_profile(app10) is reopen.return_value
            reopen.assert_called_once_with(priv)
        migrated10 = read(priv / "profile.json")["scopes"]
        assert len(migrated10) == 17
        assert migrated10[:10] == legacy10
        assert all(not sc["id"].startswith("catalogue-") for sc in migrated10)
        assert all(sc["enabled"] is False for sc in migrated10[10:])
        assert snapshot_tree(state_files) == before_state

        # 2. 旧16範囲 -> roms-ps1(OFF) のみ追加し既存16範囲を一切変更しない
        legacy16 = [sc | {"enabled": True} for sc in legacy_template if sc["id"] != "roms-ps1"]
        assert len(legacy16) == 16
        prof16 = template | {"scopes": legacy16}
        durable(priv / "profile.json", prof16)
        app16 = Mock(root=priv, scopes=legacy16, profile=prof16)
        with patch("drive_gui.App") as reopen:
            assert upgrade_default_profile(app16) is reopen.return_value
        migrated16 = read(priv / "profile.json")["scopes"]
        assert len(migrated16) == 17
        assert migrated16[:16] == legacy16
        assert migrated16[16]["id"] == "roms-ps1" and migrated16[16]["enabled"] is False
        assert snapshot_tree(state_files) == before_state

        # 3. 既存17範囲（旧世代 / v0.4 双方）は無変更、v0.4 16範囲は v0.4 17範囲へ
        for intact_scopes in (legacy_template, template["scopes"]):
            prof17 = template | {"scopes": intact_scopes}
            durable(priv / "profile.json", prof17)
            app17 = Mock(root=priv, scopes=intact_scopes, profile=prof17)
            assert upgrade_default_profile(app17) is app17
            assert read(priv / "profile.json")["scopes"] == intact_scopes

        # 4. カスタマイズ済み（remote 変更 / 旧新混在 / 94範囲・28有効相当）は不干渉
        custom16 = list(legacy16)
        custom16[0] = custom16[0] | {"remote": "roms/custom-gba"}
        durable(priv / "profile.json", template | {"scopes": custom16})
        app_custom = Mock(root=priv, scopes=custom16, profile=read(priv / "profile.json"))
        assert upgrade_default_profile(app_custom) is app_custom
        assert read(priv / "profile.json")["scopes"] == custom16

        # 94範囲・28有効プロファイル
        scopes94 = list(legacy_template)
        idx = 0
        while len(scopes94) < 94:
            idx += 1
            scopes94.append({
                "id": f"roms-extra-{idx}",
                "local": f"/mnt/sdcard/ROMS/EXT{idx}",
                "remote": f"roms/ext{idx}",
                "enabled": False,
                "label": f"拡張 {idx}",
            })
        for i in range(28):
            scopes94[i] = scopes94[i] | {"enabled": True}
        assert len(scopes94) == 94 and sum(s["enabled"] for s in scopes94) == 28
        prof94 = template | {"scopes": scopes94}
        durable(priv / "profile.json", prof94)
        app94 = Mock(root=priv, scopes=scopes94, profile=prof94)
        assert upgrade_default_profile(app94) is app94
        assert read(priv / "profile.json")["scopes"] == scopes94
    print("PASS V04-M01: 旧10/16/17範囲・v0.4 17範囲・カスタム/94範囲28有効のテンプレート移行非退行")


def test_catalogue_and_bios_boundaries(executable):
    """V04-M02: 旧新 Catalogue 包含重複・leaf境界(box/preview)・system/extra拒否・失敗時不変性。"""
    for bad_bios in ("system/extra", "system/sub/item", "bios/extra"):
        blocked(lambda p=bad_bios: classify_remote_category(p), "対応付け")
    blocked(lambda: classify_remote_category("Gaming/system/extra", require_gaming=True), "対応付け")

    with TemporaryDirectory(prefix="", ignore_cleanup_errors=(os.name == "nt")) as td:
        base = Path(td)
        lab = base / "lab"
        priv = base / "google-drive-sync-production"
        priv.mkdir()
        (priv / "rclone.conf").touch()
        setup_v04_muos(lab)

        # 1. artwork/muos/sfc + muos/catalogue/sfc/box の論理包含衝突（異なるローカルパスでも停止）
        (lab / "local" / "alt_box").mkdir(parents=True)
        bad_parent_overlap = [
            {"id": "art-sfc", "enabled": False, "local": str(lab / "local" / "alt_box"),
             "remote": "artwork/muos/sfc", "label": "SFC Art"},
            {"id": "cat-sfc-box", "enabled": False,
             "local": str(lab / "local" / "catalogue" / "Nintendo SNES - SFC" / "box"),
             "remote": "muos/catalogue/sfc/box", "label": "SFC Box"},
        ]
        durable(priv / "profile.json", {"model": "rg35xxh", "device": "d", "rclone": str(executable), "scopes": bad_parent_overlap})
        blocked(lambda: App(priv, lab=lab, guard=lambda: None), "競合")

        # 2. ローカル preview <-> Drive box 等の葉境界不一致（v0.4 & 旧 artwork 双方）
        bad_leaf_pairs = [
            (lab / "local" / "catalogue" / "Nintendo SNES - SFC" / "preview", "muos/catalogue/sfc/box"),
            (lab / "local" / "catalogue" / "Nintendo SNES - SFC" / "box", "muos/catalogue/sfc/preview"),
            (lab / "local" / "catalogue" / "Nintendo SNES - SFC" / "preview", "artwork/muos/sfc/box"),
        ]
        for loc, rem in bad_leaf_pairs:
            durable(priv / "profile.json", {
                "model": "rg35xxh", "device": "d", "rclone": str(executable),
                "scopes": [{"id": "bad-leaf", "enabled": False, "local": str(loc), "remote": rem, "label": "Bad"}],
            })
            blocked(lambda: App(priv, lab=lab, guard=lambda: None), "種別")

        # 本番パス境界（POSIX/実機同等パスで MUOS/info/catalogue/.../preview -> muos/catalogue/sfc/box を拒否）
        if os.name == "posix":
            prod_probe = App.__new__(App)
            prod_probe.root, prod_probe.lab = priv, None
            blocked(lambda: prod_probe.endpoints({
                "id": "bad-prod-leaf", "enabled": False,
                "local": "/mnt/sdcard/MUOS/info/catalogue/Nintendo SNES - SFC/preview",
                "remote": "muos/catalogue/sfc/box",
            }), "種別")
            assert prod_probe.endpoints({
                "id": "ok-prod-leaf", "enabled": False,
                "local": "/mnt/sdcard/MUOS/info/catalogue/Nintendo SNES - SFC/box",
                "remote": "muos/catalogue/sfc/box",
            }) == (Path("/mnt/sdcard/MUOS/info/catalogue/Nintendo SNES - SFC/box"), "drive:muos/catalogue/sfc/box")

        # 3. 純旧構成（bios + artwork/muos/sfc/box + metadata/muos/sfc）は引き続き同期可能 + 失敗時不変性
        bios_dir = lab / "local" / "MUOS" / "bios"
        sfc_box = lab / "local" / "catalogue" / "Nintendo SNES - SFC" / "box"
        sfc_txt = lab / "local" / "catalogue" / "Nintendo SNES - SFC" / "text"
        (bios_dir / "scph5501.BIN").write_bytes(b"bios-legacy")
        (sfc_box / "Chrono.png").write_bytes(b"box-legacy")
        (sfc_txt / "Chrono.txt").write_bytes(b"text-legacy")
        legacy_ok = [
            {"id": "bios", "enabled": True, "local": str(bios_dir), "remote": "bios", "label": "旧 BIOS"},
            {"id": "artwork-sfc-box", "enabled": True, "local": str(sfc_box), "remote": "artwork/muos/sfc/box", "label": "SFC Box"},
            {"id": "metadata-sfc", "enabled": True, "local": str(sfc_txt), "remote": "metadata/muos/sfc", "catalogue_text": True, "label": "SFC Text"},
        ]
        durable(priv / "profile.json", {"model": "rg35xxh", "device": "d", "rclone": str(executable), "scopes": legacy_ok})
        app_leg = App(priv, lab=lab, guard=lambda: None)
        app_leg.sync()
        assert (lab / "remote" / "bios" / "scph5501.BIN").read_bytes() == b"bios-legacy"

        # 失敗時 8 資産完全不変（system/extra での異常読み込み試行）
        watch = [priv, lab / "local", lab / "remote"]
        before = snapshot_tree(watch)
        probe_fail = App.__new__(App)
        probe_fail.root, probe_fail.lab = priv, lab
        blocked(lambda: probe_fail.endpoints({"id": "x", "enabled": True, "local": str(bios_dir), "remote": "system/extra"}), "対応付け")
        assert snapshot_tree(watch) == before
    print("PASS V04-M02: Catalogue 包含/葉境界・system/extra 拒否・旧互換・失敗時不変")


def test_config_isolation_and_blocking(executable):
    """V04-M03: config/ と configs/ の併用拒否、keychain/実行設定除外、未認定 config 実行抑止。"""
    example = read(Path(__file__).with_name("profile.example.json"))
    cfg_ex = next(s for s in example["scopes"] if s["id"] == "gba-game-config")
    assert cfg_ex["enabled"] is False and cfg_ex["remote"] == "Gaming/config/retroarch/muos/mgba"

    with TemporaryDirectory(prefix="", ignore_cleanup_errors=(os.name == "nt")) as td:
        base = Path(td)
        lab = base / "lab"
        priv = base / "google-drive-sync-production"
        priv.mkdir()
        (priv / "rclone.conf").touch()
        setup_v04_muos(lab)
        c1 = lab / "local" / "cfg1"
        c2 = lab / "local" / "cfg2"
        c1.mkdir(parents=True)
        c2.mkdir(parents=True)
        (c1 / "Chrono.cfg").write_bytes(b"cfg-1")

        # 1. configs/ と config/ の論理併用拒否
        coexist_cfg = [
            {"id": "cfg-old", "enabled": False, "local": str(c1), "remote": "configs/mgba", "files": ["Chrono.cfg"], "label": "旧"},
            {"id": "cfg-new", "enabled": False, "local": str(c2), "remote": "config/retroarch/muos/mgba", "files": ["Chrono.cfg"], "label": "新"},
        ]
        durable(priv / "profile.json", {"model": "rg35xxh", "device": "d", "rclone": str(executable), "scopes": coexist_cfg})
        blocked(lambda: App(priv, lab=lab, guard=lambda: None), "競合")

        # 2. retroarch-keychain.cfg / 実行設定 / 認証ファイルの指定拒否と filter 除外
        for bad_file in ("retroarch-keychain.cfg", "RETROARCH-KEYCHAIN.CFG", "retroarch.cfg", "config.json", "core.json", "rclone.conf", "auth-import.conf"):
            durable(priv / "profile.json", {
                "model": "rg35xxh", "device": "d", "rclone": str(executable),
                "scopes": [{"id": "cfg-bad", "enabled": False, "local": str(c1),
                            "remote": "config/retroarch/muos/mgba", "files": [bad_file], "label": "BadCfg"}],
            })
            blocked(lambda: App(priv, lab=lab, guard=lambda: None), "不正")

        # 3. 保管定義は読込可能だが有効化・同期実行は #48 認定まで安全停止・全資産不変
        cfg_scope = {
            "id": "gba-game-config", "enabled": False, "local": str(c1),
            "remote": "config/retroarch/muos/mgba", "files": ["Chrono.cfg"], "label": "設定保管",
        }
        durable(priv / "profile.json", {"model": "rg35xxh", "device": "d", "rclone": str(executable), "scopes": [cfg_scope]})
        app_off = App(priv, lab=lab, guard=lambda: None)
        ft = app_off.filter_text(app_off.scopes[0])
        assert "- **/retroarch-keychain.cfg" in ft and "- **/auth-import.conf" in ft and "- **/*.key" in ft
        watch = [priv, lab / "local", lab / "remote"]
        before_off = snapshot_tree(watch)
        blocked(lambda: app_off.set_scopes_enabled([0], True), "#48")
        blocked(lambda: app_off.toggle(0), "#48")
        assert snapshot_tree(watch) == before_off

        # profile.json で強制 enabled=True にしても sync()/sync_scope() の双方で転送前に停止し不変
        durable(priv / "profile.json", {
            "model": "rg35xxh", "device": "d", "rclone": str(executable),
            "scopes": [cfg_scope | {"enabled": True}],
        })
        app_on = App(priv, lab=lab, guard=lambda: None)
        before_scope = snapshot_tree(watch)
        blocked(lambda: app_on.sync_scope(app_on.scopes[0], "local-lab", lambda _msg: None), "#48")
        assert snapshot_tree(watch) == before_scope
        watch_core = [priv / "profile.json", priv / "rclone.conf", lab / "local", lab / "remote"]
        before_sync = snapshot_tree(watch_core)
        blocked(app_on.sync, "#48")
        assert snapshot_tree(watch_core) == before_sync
        assert not (priv / "d" / "gba-game-config").exists()
        assert not (priv / "pending.json").exists()
        st_cfg = read(priv / "sync-status.json")
        assert st_cfg["current"]["state"] == "停止" and st_cfg.get("last_success_at") is None
        # 既定有効だった旧 configs/ でも OFF へ戻す操作だけは許可
        app_on.toggle(0)
        assert read(priv / "profile.json")["scopes"][0]["enabled"] is False
    print("PASS V04-M03: config/configs 非併用・keychain/認証除外・未認定 config 実行抑止")


def test_migration_state_and_rollback_contract(executable):
    """V04-M04: 旧状態が state_root に残る場合の安全停止＋探索範囲外退避後の切替・復帰整合。"""
    fp_a = "1" * 64
    fp_b = "2" * 64
    with TemporaryDirectory(prefix="", ignore_cleanup_errors=(os.name == "nt")) as td:
        base = Path(td)
        priv = base / "google-drive-sync-production"
        priv.mkdir()
        (priv / "rclone.conf").touch()
        bios_dir = base / "local" / "bios"
        rom_dir = base / "local" / "roms" / "SFC"
        bios_dir.mkdir(parents=True)
        rom_dir.mkdir(parents=True)
        (rom_dir / "Chrono.sfc").write_bytes(b"rom")

        # 移行前: 接続先 A(destinations/<fp_a[:24]>) と legacy 状態(device/bios) が存在し roms-sfc + bios が記録済み
        part_a = destination_state(priv, fp_a)
        for sid in ("roms-sfc", "bios"):
            sdir = part_a / sid
            (sdir / "state").mkdir(parents=True)
            (sdir / "filters.txt").write_text("+ /RCLONE_TEST\n", encoding="utf-8")
            (sdir / "baseline.json").write_text(json.dumps({"drive": fp_a, "files": {MARKER: [4, "a" * 32]}}), encoding="utf-8")
        destination_state(priv, fp_b).mkdir(parents=True)
        v04_scopes = [
            {"id": "roms-sfc", "enabled": True, "local": str(rom_dir), "remote": "roms/sfc", "label": "SFC"},
            {"id": "system", "enabled": False, "local": str(bios_dir), "remote": "system", "label": "BIOS"},
        ]
        legacy_scopes = [
            {"id": "roms-sfc", "enabled": True, "local": str(rom_dir), "remote": "roms/sfc", "label": "SFC"},
            {"id": "bios", "enabled": True, "local": str(bios_dir), "remote": "bios", "label": "旧BIOS"},
        ]

        # 1. 手順違反: profile を v0.4 (system) へ変えたのに state_root 配下に旧 bios/ や synced_scopes["bios"] を残すと停止
        app = App.__new__(App)
        app.root, app.lab, app.device, app.guard = priv, None, "rg35xxh-main", lambda: None
        app.scopes = v04_scopes
        app.profile = {
            "model": "rg35xxh", "device": "rg35xxh-main", "production_root_id": "folderB",
            "state_partition": fp_b, "previous_destinations": [fp_a],
            "synced_scopes": {fp_a: ["roms-sfc", "bios"]}, "scopes": v04_scopes,
        }
        blocked(
            lambda: _verify_return_destination(app, None, "folderA", fp_a, None, "folderA", ["roms-sfc", "bios"], lambda _: None),
            "未知の項目",
        )
        # ディレクトリだけ消しても synced_scopes に旧 ID が残っていれば停止（安全検査を緩和しない）
        archive_root = base / "migration-archive" / ".gds-migration-before-v04"
        archive_root.mkdir(parents=True)
        shutil.move(str(part_a / "bios"), str(archive_root / "fp_a_bios"))
        blocked(
            lambda: _verify_return_destination(app, None, "folderA", fp_a, None, "folderA", ["roms-sfc", "bios"], lambda _: None),
            "現在の設定にありません",
        )

        # 2. 手順5・6・7準拠: synced_scopes から移行済み旧 ID を外した上で既存範囲(roms-sfc)照合・未同期 system 空確認が成立
        app.profile["synced_scopes"] = {fp_a: ["roms-sfc"]}
        # local/bios が未同期初期状態空であることを含め、_verify_return_destination のローカル状態・履歴検査を実データで通過させる
        probe_files = {MARKER: [4, "a" * 32], "Chrono.sfc": [3, hashlib.md5(b"rom").hexdigest()]}
        with patch.object(App, "endpoints", side_effect=[
            (rom_dir, "drive:roms/sfc"),
            (bios_dir, "drive:system"),
        ]), patch.object(App, "filter_text", side_effect=[
            "+ /RCLONE_TEST\n",
            "+ /RCLONE_TEST\n",
        ]), patch.object(App, "state_hashes", return_value={}), \
             patch.object(App, "inventory", side_effect=[probe_files, probe_files, None]):
            # roms-sfc baseline の identity/filters/state/files を現在端点に一致させて照合
            (part_a / "roms-sfc" / "baseline.json").write_text(json.dumps({
                "drive": fp_a, "filters": "+ /RCLONE_TEST\n", "state": {},
                "identity": [str(rom_dir), "drive:roms/sfc", rom_dir.stat().st_dev], "files": probe_files,
            }), encoding="utf-8")
            verified_count, _, _, verified_ids = _verify_return_destination(
                app, None, "folderA", fp_a, None, "folderA", ["roms-sfc"], lambda _: None
            )
            assert verified_count == 1 and verified_ids == ["roms-sfc"]

        # legacy <root>/<device> 検査でも旧領域外退避後は整合、残存時は停止を確認
        leg_dir = priv / "rg35xxh-main"
        (leg_dir / "bios").mkdir(parents=True)
        assert _legacy_fingerprint(priv, "rg35xxh-main", legacy_scopes) is None
        blocked(lambda: _legacy_fingerprint(priv, "rg35xxh-main", v04_scopes), "状態領域が不正です")
        shutil.move(str(leg_dir / "bios"), str(archive_root / "legacy_bios"))
        assert _legacy_fingerprint(priv, "rg35xxh-main", v04_scopes) is None
    print("PASS V04-M04: 旧状態残存時の安全停止・探索範囲外退避後の synced_scopes/復帰照合整合")


def test_legacy_filter_compatibility(executable):
    """V04-M05: 非設定資産カテゴリの filter_text が変更前(origin/main)と完全一致し、既存S1・復帰が壊れないこと。"""
    expected_common = (
        "+ /RCLONE_TEST\n+ **.gds-conflict[0-9]*\n"
        "- **/rclone.conf\n- **/retroarch.cfg\n- **/core.json\n- **/config.json\n"
        "- **/.*\n- **/.*/**\n- **/cache/**\n- **/logs/**\n- **/log/**\n"
    )
    expected_roms = (
        expected_common
        + "+ **.zip\n+ **.7z\n+ **.nes\n+ **.sfc\n+ **.smc\n+ **.gb\n+ **.gbc\n+ **.gba\n"
        + "+ **.md\n+ **.gen\n+ **.sms\n+ **.gg\n+ **.pce\n+ **.bin\n+ **.cue\n+ **.chd\n"
        + "+ **.iso\n+ **.pbp\n+ **.nds\n+ **.n64\n+ **.z64\n+ **.v64\n+ **.m3u\n- **\n"
    )
    expected_artwork = expected_common + "+ **.png\n+ **.jpg\n+ **.jpeg\n+ **.webp\n+ **.svg\n+ **.gif\n+ **.mp4\n- **\n"
    expected_meta_text = expected_common + "+ /*.txt\n- **\n"
    expected_bios = (
        expected_common
        + "- /rclone.conf\n- /retroarch.cfg\n- /core.json\n- /config.json\n"
        + "- /.*\n- /.*/**\n- /cache/**\n- /logs/**\n- /log/**\n"
        + "+ **.[bB][iI][nN]\n+ **.[rR][oO][mM]\n+ **.[bB][iI][oO][sS]\n+ **.[iI][mM][gG]\n"
        + "+ **.[pP][cC][eE]\n+ **.[dD][aA][tT]\n+ **.[fF][dD]\n+ **.[zZ][iI][pP]\n- **\n"
    )
    expected_pickles = "+ /RCLONE_TEST\n+ /pickles.tar\n+ /pickles.tar.gds-conflict[0-9]*\n- **\n"

    with TemporaryDirectory(prefix="", ignore_cleanup_errors=(os.name == "nt")) as td:
        base = Path(td)
        lab = base / "lab"
        priv = base / "google-drive-sync-production"
        priv.mkdir()
        (priv / "rclone.conf").touch()
        setup_v04_muos(lab)

        bios_dir = lab / "local" / "MUOS" / "bios"
        sfc_rom = lab / "local" / "roms" / "SFC"
        sfc_box = lab / "local" / "catalogue" / "Nintendo SNES - SFC" / "box"
        sfc_txt = lab / "local" / "catalogue" / "Nintendo SNES - SFC" / "text"
        cfg_dir = lab / "local" / "cfg"
        cfg_dir.mkdir(parents=True)
        (bios_dir / "scph5501.BIN").write_bytes(b"bios-bin")
        (sfc_rom / "Chrono.sfc").write_bytes(b"sfc-rom")
        (sfc_box / "Chrono.png").write_bytes(b"box-png")
        (sfc_txt / "Chrono.txt").write_bytes(b"text-desc")
        (cfg_dir / "Chrono.cfg").write_bytes(b"cfg")

        legacy_scopes = [
            {"id": "roms-sfc", "enabled": True, "local": str(sfc_rom), "remote": "roms/sfc", "label": "SFC ROM"},
            {"id": "artwork-sfc-box", "enabled": True, "local": str(sfc_box), "remote": "artwork/muos/sfc/box", "label": "SFC Box"},
            {"id": "metadata-sfc", "enabled": True, "local": str(sfc_txt), "remote": "metadata/muos/sfc", "catalogue_text": True, "label": "SFC Text"},
            {"id": "bios", "enabled": True, "local": str(bios_dir), "remote": "bios", "label": "旧 BIOS"},
        ]
        durable(priv / "profile.json", {"model": "rg35xxh", "device": "d", "rclone": str(executable), "scopes": legacy_scopes})
        app = App(priv, lab=lab, guard=lambda: None)

        # カテゴリ別 filter_text 完全一致 + Pickles + configs 限定除外
        assert app.filter_text(legacy_scopes[0]) == expected_roms
        assert app.filter_text(legacy_scopes[1]) == expected_artwork
        assert app.filter_text(legacy_scopes[2]) == expected_meta_text
        assert app.filter_text(legacy_scopes[3]) == expected_bios
        assert app.filter_text({"id": "pk", "enabled": False, "format": "pickles", "local": str(cfg_dir), "remote": "saves/snes9x/pickles"}) == expected_pickles
        cfg_ft = app.filter_text({"id": "cfg", "enabled": False, "local": str(cfg_dir), "remote": "config/retroarch/muos/mgba", "files": ["Chrono.cfg"]})
        assert "- **/retroarch-keychain.cfg" in cfg_ft and "- **/auth-import.conf" in cfg_ft and "- **/*.key" in cfg_ft

        # 変更前 filters.txt と同じ既存状態での初回 -> 旧filters.txt維持・S1省略成立・不変性確認
        app.sync()
        for sc, legacy_ft in zip(legacy_scopes, (expected_roms, expected_artwork, expected_meta_text, expected_bios)):
            ft_path = priv / "d" / sc["id"] / "filters.txt"
            assert ft_path.read_text(encoding="utf-8") == legacy_ft
        state_paths = [priv / "d" / sc["id"] / name for sc in legacy_scopes for name in ("filters.txt", "baseline.json", "state")]
        data_paths = [sfc_rom, sfc_box, sfc_txt, bios_dir, lab / "remote"]
        before_s1 = snapshot_tree([*state_paths, *data_paths])
        app.sync()
        st = read(app.report_root / "sync-status.json")
        assert [sc["outcome"] for sc in st["current"]["scopes"]] == ["unchanged"] * 4
        assert snapshot_tree([*state_paths, *data_paths]) == before_s1
    print("PASS V04-M05: 非設定資産フィルター変更前完全一致・既存S1無変更省略維持・不変性")


def test_autodiscovery_overlap_prevention(executable):
    """V04-M02-R1: 旧Catalogue親範囲とv0.4子範囲の自動検出衝突防止（別ローカル・両方OFF含む）と異常時不変性。"""
    with TemporaryDirectory(prefix="", ignore_cleanup_errors=(os.name == "nt")) as td:
        base = Path(td)
        lab = base / "lab"
        priv = base / "google-drive-sync-production"
        priv.mkdir()
        (priv / "rclone.conf").touch()
        setup_v04_muos(lab)

        other_local = lab / "local" / "legacy_sfc_art"
        other_local.mkdir(parents=True)
        # 別ローカル・OFF同士・親 artwork/muos/sfc を持つ既存プロファイル
        parent_scopes = [
            {"id": "roms-sfc", "enabled": False, "local": str(lab / "local" / "roms" / "SFC"), "remote": "roms/sfc", "label": "SFC ROM"},
            {"id": "artwork-sfc-parent", "enabled": False, "local": str(other_local), "remote": "artwork/muos/sfc", "label": "SFC 画像親"},
        ]
        durable(priv / "profile.json", {"model": "rg35xxh", "device": "d", "rclone": str(executable), "scopes": parent_scopes})
        app = App(priv, lab=lab, guard=lambda: None)

        candidates, _, _ = discover_platform_state(app.scopes, lab=lab, production=app.production)
        cand_ids = {c["id"] for c in candidates}
        assert "catalogue-sfc-box" not in cand_ids and "catalogue-sfc-preview" not in cand_ids
        assert "catalogue-sfc-text" in cand_ids and "catalogue-gba-box" in cand_ids
        sys_cand = next(c for c in candidates if c["id"] == "system")
        assert sys_cand["enabled"] is False

        upgraded = upgrade_discovered_scopes(app)
        up_ids = {s["id"] for s in upgraded.scopes}
        assert "catalogue-sfc-box" not in up_ids and "catalogue-sfc-preview" not in up_ids
        assert "system" in up_ids and not next(s for s in upgraded.scopes if s["id"] == "system")["enabled"]
        assert upgraded.scopes[:2] == parent_scopes
        # 再起動（App 再初期化）が停止せず正常成立すること
        restarted = App(priv, lab=lab, guard=lambda: None)
        assert {s["id"] for s in restarted.scopes} == up_ids

        # 万一競合候補のみが返された場合も、永続化前検証で弾かれ profile.json / 管理状態が不変・再起動成功
        (priv / "d" / "roms-sfc").mkdir(parents=True)
        (priv / "d" / "roms-sfc" / "baseline.json").write_bytes(b"keep")
        before_fail = snapshot_tree([priv / "profile.json", priv / "d", lab / "local", lab / "remote"])
        bad_cand = [{
            "id": "catalogue-sfc-box",
            "local": str(lab / "local" / "catalogue" / "Nintendo SNES - SFC" / "box"),
            "remote": "muos/catalogue/sfc/box",
            "enabled": False,
            "label": "SFC Box",
        }]
        with patch("muos_catalog.discover_platform_state", return_value=(bad_cand, {}, {})):
            same_app = upgrade_discovered_scopes(restarted)
        assert snapshot_tree([priv / "profile.json", priv / "d", lab / "local", lab / "remote"]) == before_fail
        assert same_app.scopes == restarted.scopes
        App(priv, lab=lab, guard=lambda: None)
    print("PASS V04-M02-R1: 自動検出の旧親vs新子衝突防止・全体検証後の永続化・異常時不変と再起動成功")


def test_migration_preconditions_and_marker_real_rclone(executable):
    """V04-M04-R1: 実ファイル＋実ローカルrclone端点での旧RCLONE_TEST誤コピー停止と正当移行通過。"""
    with TemporaryDirectory(prefix="", ignore_cleanup_errors=(os.name == "nt")) as td:
        base = Path(td)
        lab = base / "lab"
        priv = base / "google-drive-sync-production"
        priv.mkdir()
        (priv / "rclone.conf").touch()
        setup_v04_muos(lab)

        sfc_rom = lab / "local" / "roms" / "SFC"
        art_old = lab / "local" / "art_old"
        art_old.mkdir(parents=True)
        (sfc_rom / "Chrono.sfc").write_bytes(b"sfc-rom")
        (art_old / "Chrono.png").write_bytes(b"box-v1")

        # 1. 旧端点(roms-sfc + artwork-sfc-box)を実rcloneで初回同期し、旧RCLONE_TEST・baseline・stateを確立
        scopes_legacy = [
            {"id": "roms-sfc", "enabled": True, "local": str(sfc_rom), "remote": "roms/sfc", "label": "SFC ROM"},
            {"id": "artwork-sfc-box", "enabled": True, "local": str(art_old), "remote": "artwork/muos/sfc/box", "label": "旧SFC Box"},
        ]
        durable(priv / "profile.json", {"model": "rg35xxh", "device": "d", "rclone": str(executable), "scopes": scopes_legacy})
        App(priv, lab=lab, guard=lambda: None).sync()
        old_remote_art = lab / "remote" / "artwork" / "muos" / "sfc" / "box"
        old_marker_bytes = (old_remote_art / MARKER).read_bytes()
        roms_state_snap = snapshot_tree([priv / "d" / "roms-sfc", sfc_rom, lab / "remote" / "roms" / "sfc"])

        # 2. 実ファイルのみ新端点(muos/catalogue/sfc/box)へコピー。旧状態は探索外へ退避
        new_box_local = lab / "local" / "catalogue" / "Nintendo SNES - SFC" / "box"
        new_box_remote = lab / "remote" / "muos" / "catalogue" / "sfc" / "box"
        new_box_remote.mkdir(parents=True)
        (new_box_local / "Chrono.png").write_bytes(b"box-v1")
        (new_box_remote / "Chrono.png").write_bytes(b"box-v1")
        archive = base / "migration-archive" / ".gds-before-v04"
        archive.mkdir(parents=True)
        shutil.move(str(priv / "d" / "artwork-sfc-box"), str(archive / "artwork-sfc-box"))

        scopes_v04 = [
            {"id": "roms-sfc", "enabled": True, "local": str(sfc_rom), "remote": "roms/sfc", "label": "SFC ROM"},
            {"id": "catalogue-sfc-box", "enabled": True, "local": str(new_box_local), "remote": "muos/catalogue/sfc/box", "label": "SFC Box"},
        ]
        durable(priv / "profile.json", {"model": "rg35xxh", "device": "d", "rclone": str(executable), "scopes": scopes_v04})
        app_v04 = App(priv, lab=lab, guard=lambda: None)

        # 2a. 未同期検査(_verify_unsynced_pair): 旧 RCLONE_TEST を新Driveへ誤コピーすると停止、未コピーなら通過
        (new_box_remote / MARKER).write_bytes(old_marker_bytes)
        blocked(
            lambda: _verify_unsynced_pair(app_v04, scopes_v04[1], priv / "d" / "catalogue-sfc-box", require_empty=False),
            "同期履歴マーカー",
        )
        (new_box_remote / MARKER).unlink()
        _verify_unsynced_pair(app_v04, scopes_v04[1], priv / "d" / "catalogue-sfc-box", require_empty=False)

        # 2b. 不一致マーカーの誤初回同期は安全停止・未移行範囲不変。解消後に正常初回同期が成立
        (new_box_remote / MARKER).write_bytes(old_marker_bytes)
        (new_box_local / MARKER).write_bytes(b"different-local-marker-0123456789")
        blocked(app_v04.sync, "初回の端点マーカーが一致しません")
        assert snapshot_tree([priv / "d" / "roms-sfc", sfc_rom, lab / "remote" / "roms" / "sfc"]) == roms_state_snap
        (new_box_local / MARKER).unlink()
        (new_box_remote / MARKER).unlink()
        shutil.rmtree(priv / "d" / "catalogue-sfc-box")

        app_v04.sync()
        st = read(app_v04.report_root / "sync-status.json")
        outcomes = {sc["id"]: sc["outcome"] for sc in st["current"]["scopes"]}
        assert outcomes == {"roms-sfc": "unchanged", "catalogue-sfc-box": "synced"}
        assert (new_box_local / MARKER).is_file() and (new_box_remote / MARKER).is_file()
        assert (new_box_remote / MARKER).read_bytes() != old_marker_bytes
        assert (archive / "artwork-sfc-box" / "baseline.json").is_file()
        assert (old_remote_art / MARKER).read_bytes() == old_marker_bytes
    print("PASS V04-M04-R1: 実rclone端点の旧マーカー誤コピー停止・未同期検査通過・新マーカー確立/旧保全")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", type=Path, required=True)
    executable = parser.parse_args().rclone.resolve(strict=True)
    test_path_mapping_and_coexistence_block(executable)
    test_v04_sync_flows_and_gui(executable)
    test_template_upgrade_regression()
    test_catalogue_and_bios_boundaries(executable)
    test_config_isolation_and_blocking(executable)
    test_migration_state_and_rollback_contract(executable)
    test_legacy_filter_compatibility(executable)
    test_autodiscovery_overlap_prevention(executable)
    test_migration_preconditions_and_marker_real_rclone(executable)
    print("ALL PASSED test-storage-v04")


if __name__ == "__main__":
    main()
