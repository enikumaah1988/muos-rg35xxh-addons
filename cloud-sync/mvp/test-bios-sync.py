"""Issue #30 共通 BIOS 同期対応の PC 隔離単体・結合試験（実機アクセス・実 BIOS 不要）。"""
import argparse
import itertools
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import Mock, patch

from destination_settings import _legacy_fingerprint, _verify_unsynced_pair
from drive_gui import (
    build_confirm_v2_view,
    home_dashboard_data,
    home_v2_view,
    run as run_gui,
    scope_groups,
    system_folder_labels,
    upgrade_default_profile,
)
from drive_sync import App, Stop, durable, read
from home_status import collect_home_snapshot, observe_targets
from muos_catalog import discover_platform_state, resolve_bios_location, upgrade_discovered_scopes


def blocked(action, reason):
    try:
        action()
    except (Stop, FileExistsError) as error:
        assert reason in str(error), str(error)
    else:
        raise AssertionError(f"期待した安全停止になりませんでした: {reason}")


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def setup_bindmap(lab, *, tag="SDCARD", rel="MUOS/bios", extra_lines=()):
    bios_dir = lab / "local" / rel
    bios_dir.mkdir(parents=True, exist_ok=True)
    lines = ["application|SDCARD|/mnt/sdcard/MUOS/application", f"bios|{tag}|{bios_dir}", *extra_lines]
    bm = lab / "muos" / "bindmap"
    bm.parent.mkdir(parents=True, exist_ok=True)
    bm.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return bios_dir


def resolve_contract_test():
    with tempfile.TemporaryDirectory(prefix="bios-res-") as temp:
        root = Path(temp)
        sd1 = root / "sd1"
        sd2 = root / "sd2"
        sd1_bios = sd1 / "MUOS" / "bios"
        sd2_bios = sd2 / "MUOS" / "bios"
        sd1_bios.mkdir(parents=True)
        sd2_bios.mkdir(parents=True)
        bm = root / "bindmap"
        roots = {"SDCARD": sd2, "ROM": sd1}

        def check(paths_dict, mounted=("SDCARD", "ROM")):
            return resolve_bios_location(
                lab=None,
                paths=paths_dict,
                mount_check=lambda p: any(Path(p) == roots[k] for k in mounted),
                mount_roots=roots,
            )

        # 1. bindmap 正常 (SDCARD) + 実参照先一致 -> 解決可（両SDに物理フォルダがあっても一意）
        bm.write_text(f"bios|SDCARD|{sd2_bios}\n", encoding="utf-8")
        got, err = check({"bindmap": bm, "bios_ref": sd2_bios})
        assert got == sd2_bios and err == "", (got, err)

        # 2. ROM タグ (SD1) へ切替
        bm.write_text(f"bios|ROM|{sd1_bios}\n", encoding="utf-8")
        got, err = check({"bindmap": bm, "bios_ref": sd1_bios})
        assert got == sd1_bios and err == "", (got, err)

        # 3. INTERNAL など未対応タグ拒否
        internal_dir = root / "internal" / "MUOS" / "bios"
        internal_dir.mkdir(parents=True)
        bm.write_text(f"bios|INTERNAL|{internal_dir}\n", encoding="utf-8")
        got, err = check({"bindmap": bm, "bios_ref": internal_dir})
        assert got is None and "マウント種別" in err, (got, err)

        # 4. 未マウント時は拒否
        bm.write_text(f"bios|SDCARD|{sd2_bios}\n", encoding="utf-8")
        got, err = check({"bindmap": bm, "bios_ref": sd2_bios}, mounted=("ROM",))
        assert got is None and "マウント" in err, (got, err)

        # 5. 実参照先欠落・不一致時は拒否
        got, err = check({"bindmap": bm, "bios_ref": root / "missing_ref"})
        assert got is None and "実参照先" in err, (got, err)
        got, err = check({"bindmap": bm, "bios_ref": sd1_bios})
        assert got is None and "異なります" in err, (got, err)

        # 6. bindmap 欠落・破損・重複・フォーマット不正・物理保存先パス不正は拒否
        got, err = check({"bindmap": root / "no-bindmap", "bios_ref": sd2_bios})
        assert got is None, err
        for bad_bm in ("application|SDCARD|/mnt/sdcard/MUOS/app\n",
                       f"bios|SDCARD|{sd2_bios}\nbios|ROM|{sd1_bios}\n",
                       "bios=SDCARD=/mnt/sdcard/MUOS/bios\n",
                       f"bios|SDCARD|{sd2 / 'bios'}\n"):
            bm.write_text(bad_bm, encoding="utf-8")
            got, err = check({"bindmap": bm, "bios_ref": sd2_bios})
            assert got is None, (bad_bm, err)

        # 7. symlink の bindmap / 物理フォルダー拒否（作成可能環境のみ）
        sym_dir = sd2 / "MUOS" / "bios-link"
        try:
            os.symlink(sd2_bios, sym_dir, target_is_directory=True)
        except OSError:
            pass
        else:
            bm.write_text(f"bios|SDCARD|{sym_dir}\n", encoding="utf-8")
            got, err = check({"bindmap": bm, "bios_ref": sd2_bios})
            assert got is None, err
    print("PASS bindmap・マウント・実参照先の厳密解決と異常時抑止")


def discovery_and_isolation_test(executable):
    with tempfile.TemporaryDirectory(prefix="bios-disc-") as temp:
        lab = Path(temp)
        private = lab / "google-drive-sync-production"
        private.mkdir(parents=True)
        (private / "rclone.conf").touch()
        # bindmap が無い段階では物理フォルダーがあっても登録しない
        (lab / "local" / "MUOS" / "bios").mkdir(parents=True)
        durable(private / "profile.json", {"model": "rg35xxh", "device": "test", "rclone": str(executable), "scopes": []})
        app = App(private, lab=lab, guard=lambda: None)
        cands, _, _ = discover_platform_state(app.scopes, lab=lab, production=True)
        assert not any(c["id"] in ("bios", "system") for c in cands)

        # bindmap 作成後は core.json 不在でも共通 BIOS 範囲のみ既定 OFF で検出（v0.4: id=system, remote=system）
        bios_dir = setup_bindmap(lab, tag="SDCARD")
        cands, _, sys_names = discover_platform_state(app.scopes, lab=lab, production=True)
        bios_cands = [c for c in cands if c["id"] == "system"]
        assert len(bios_cands) == 1
        assert bios_cands[0]["enabled"] is False
        assert bios_cands[0]["remote"] == "system"
        assert bios_cands[0]["local"] == str(bios_dir)
        assert sys_names["other"] == "共通"

        # upgrade_discovered_scopes で追加（既存範囲維持）＋重複登録防止
        app = upgrade_discovered_scopes(app)
        assert len(app.scopes) == 1 and app.scopes[0]["id"] == "system" and app.scopes[0]["enabled"] is False
        app = upgrade_discovered_scopes(app)
        assert len(app.scopes) == 1

        # 有効化後に再起動・再検出しても ON 維持・重複なし
        app.set_scopes_enabled([0], True)
        app = App(private, lab=lab, guard=lambda: None)
        app = upgrade_discovered_scopes(app)
        assert len(app.scopes) == 1 and app.scopes[0]["enabled"] is True

        # upgrade_default_profile + upgrade_discovered_scopes でも新規導入時は既定 OFF
        fresh_priv = lab / "fresh" / "google-drive-sync"
        fresh_priv.mkdir(parents=True)
        (fresh_priv / "rclone.conf").touch()
        sfc_dir = lab / "local" / "saves" / "sfc"
        sfc_dir.mkdir(parents=True)
        legacy = {
            "model": "rg35xxh", "device": "test", "rclone": str(executable),
            "scopes": [{"id": "sfc-saves", "enabled": True, "local": str(sfc_dir), "remote": "Gaming/saves/sfc"}],
        }
        durable(fresh_priv / "profile.json", legacy)
        fresh_app = App(fresh_priv, lab=lab, guard=lambda: None)
        # profile.production.example.json の 17 範囲契約が維持されていることを確認
        assert len(read(Path(__file__).resolve().parent / "profile.production.example.json")["scopes"]) == 17
        fresh_app = upgrade_discovered_scopes(fresh_app)
        by_id = {s["id"]: s for s in fresh_app.scopes}
        assert by_id["sfc-saves"]["enabled"] is True
        assert by_id["system"]["enabled"] is False
        assert by_id["system"]["remote"] == "Gaming/system"

        # 実参照先不一致 (lab/muos/bios が別ディレクトリ) では登録抑止
        wrong_ref = lab / "muos" / "bios"
        wrong_ref.mkdir(parents=True)
        cands_bad, _, _ = discover_platform_state([], lab=lab, production=True)
        assert not any(c["id"] in ("bios", "system") for c in cands_bad)

        # upgrade_default_profile 契約が非本番・改変済みで無干渉かつ 17 範囲維持であること
        assert upgrade_default_profile(fresh_app) is fresh_app
    print("PASS core.json 非依存の BIOS 検出・既定 OFF・重複防止・ON/OFF 設定維持")


def off_non_interference_and_on_stop_test(executable):
    with tempfile.TemporaryDirectory(prefix="") as temp:
        lab = Path(temp)
        private = lab / "google-drive-sync-production"
        private.mkdir()
        (private / "rclone.conf").touch()
        save_local = lab / "local" / "saves" / "mgba"
        save_remote = lab / "remote" / "saves" / "mgba"
        save_local.mkdir(parents=True)
        save_remote.mkdir(parents=True)
        (save_local / "hero.srm").write_bytes(b"save-ok")
        bios_local = setup_bindmap(lab, tag="SDCARD")
        (bios_local / "gba_bios.bin").write_bytes(b"dummy-bios")
        bios_remote = lab / "remote" / "bios"
        bios_remote.mkdir(parents=True)
        (bios_remote / "remote_bios.rom").write_bytes(b"remote-bios")

        durable(private / "profile.json", {
            "model": "rg35xxh", "device": "test", "rclone": str(executable),
            "scopes": [
                {"id": "mgba-saves", "enabled": True, "local": str(save_local), "remote": "saves/mgba"},
                {"id": "bios", "enabled": False, "local": str(bios_local), "remote": "bios", "label": "共通 BIOS"},
            ],
        })
        app = App(private, lab=lab, guard=lambda: None)

        # BIOS が OFF なら bindmap 削除や物理フォルダー異常でも通常同期を妨げない
        (lab / "muos" / "bindmap").unlink()
        (bios_local / "gba_bios.bin").unlink()
        bios_local.rmdir()
        app.sync()
        assert (save_remote / "hero.srm").read_bytes() == b"save-ok"
        assert (bios_remote / "remote_bios.rom").read_bytes() == b"remote-bios"

        # BIOS を ON にしたら bindmap 不在・不一致・参照先不一致で安全停止（データ削除なし）
        app.set_scopes_enabled([1], True)
        blocked(app.sync, "bindmap")
        setup_bindmap(lab, tag="SDCARD", rel="sd1/MUOS/bios")
        blocked(app.sync, "タグ")
        assert (bios_remote / "remote_bios.rom").read_bytes() == b"remote-bios"

        # 正しい bindmap でも scope["local"] が不在なら照合不能停止、実在する別場所なら不一致停止
        other_bios = setup_bindmap(lab, tag="SDCARD", rel="sd2/MUOS/bios")
        assert other_bios.is_dir()
        blocked(app.sync, "安全に照合できないため同期を停止しました")
        bios_local.mkdir(parents=True, exist_ok=True)
        blocked(app.sync, "有効参照先と異なるため同期を停止しました")
    print("PASS BIOS OFF 時の他範囲非阻害・ON 時のマウント/bindmap 異常安全停止")


def rclone_sync_flows_test(executable):
    with tempfile.TemporaryDirectory(prefix="") as temp:
        lab = Path(temp)
        private = lab / "google-drive-sync-production"
        private.mkdir()
        (private / "rclone.conf").touch()
        bios_local = setup_bindmap(lab, tag="SDCARD")
        bios_remote = lab / "remote" / "bios"
        durable(private / "profile.json", {
            "model": "rg35xxh", "device": "test", "rclone": str(executable),
            "scopes": [
                {"id": "bios", "enabled": True, "local": str(bios_local), "remote": "bios", "label": "共通 BIOS"},
            ],
        })
        app = App(private, lab=lab, guard=lambda: None)

        # 全8拡張子（大文字・小文字混在＋サブディレクトリ）＋非対象除外
        valid_exts = ("a.bin", "B.BIN", "c.rom", "D.ROM", "e.bios", "F.BIOS",
                      "g.img", "H.IMG", "i.pce", "J.PCE", "k.dat", "L.DAT",
                      "m.fd", "N.FD", "sub/neogeo.zip", "sub/PANAFZ10.BIN")
        for rel in valid_exts:
            p = bios_local / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(f"bios:{rel}".encode())
        # 除外対象（直下およびサブディレクトリの隠しファイル・logs/log/cache・設定・非対象拡張子）
        excluded_rels = (
            "readme.txt", "save.srm", "rclone.conf", "retroarch.cfg", "core.json", "config.json",
            ".hidden.bin", ".hidden/a.bin", ".hidden/sub/b.bin",
            "logs/root.bin", "log/root.bin", "cache/root.rom",
            "sub/.hidden.bin", "sub/.hidden/e.bin",
            "sub/logs/trace.bin", "sub/log/old.bin", "sub/cache/tmp.rom",
        )
        for erel in excluded_rels:
            ep = bios_local / erel
            ep.parent.mkdir(parents=True, exist_ok=True)
            ep.write_bytes(f"ignore:{erel}".encode())

        app.sync()
        for rel in valid_exts:
            assert (bios_remote / rel).read_bytes() == f"bios:{rel}".encode(), rel
        for erel in excluded_rels:
            assert not (bios_remote / erel).exists(), erel

        # S1 変更なし省略
        app.sync()
        assert read(app.report_root / "result.json").get("skipped") is True

        # 双方向変更＋通常削除・上書き時の退避ファイル内容照合
        (bios_local / "D.ROM").unlink()
        (bios_remote / "F.BIOS").unlink()
        (bios_remote / "c.rom").write_bytes(b"remote-overwrite-rom")
        (bios_local / "e.bios").write_bytes(b"local-overwrite-bios")
        (bios_remote / "sub" / "neogeo_remote.ZIP").parent.mkdir(parents=True, exist_ok=True)
        (bios_remote / "sub" / "neogeo_remote.ZIP").write_bytes(b"remote-added-zip")
        app.sync()
        assert not (bios_local / "D.ROM").exists() and not (bios_remote / "D.ROM").exists()
        assert not (bios_local / "F.BIOS").exists() and not (bios_remote / "F.BIOS").exists()
        assert (bios_local / "c.rom").read_bytes() == b"remote-overwrite-rom"
        assert (bios_remote / "e.bios").read_bytes() == b"local-overwrite-bios"
        assert (bios_local / "sub" / "neogeo_remote.ZIP").read_bytes() == b"remote-added-zip"
        rep_bk = read(app.report_root / "result.json")
        local_bk_dir = Path(rep_bk["local_backup"])
        drive_bk_dir = Path(rep_bk["drive_backup"])
        assert (local_bk_dir / "c.rom").read_bytes() == b"bios:c.rom"
        assert (local_bk_dir / "F.BIOS").read_bytes() == b"bios:F.BIOS"
        assert (drive_bk_dir / "D.ROM").read_bytes() == b"bios:D.ROM"
        assert (drive_bk_dir / "e.bios").read_bytes() == b"bios:e.bios"

        # 同時編集時の競合停止＋両版および退避版の内容照合後に再開
        (bios_local / "a.bin").write_bytes(b"bios-local-edit")
        (bios_remote / "a.bin").write_bytes(b"bios-remote-edit")
        blocked(app.sync, "競合版を両端に保全しました")
        rep = read(app.report_root / "result.json")
        assert len(rep["conflicts"]) == 2
        assert {(bios_local / cname).read_bytes() for cname in rep["conflicts"]} == {
            b"bios-local-edit", b"bios-remote-edit",
        }
        assert {(bios_remote / cname).read_bytes() for cname in rep["conflicts"]} == {
            b"bios-local-edit", b"bios-remote-edit",
        }
        archive = Path(rep["conflict_archive"])
        archive.mkdir(parents=True)
        for cname in rep["conflicts"]:
            (archive / cname).write_bytes((bios_local / cname).read_bytes())
        for ep in (bios_local, bios_remote):
            (ep / "a.bin").write_bytes(b"bios-local-edit")
        app.sync()
        assert (bios_remote / "a.bin").read_bytes() == b"bios-local-edit"
        assert {p.read_bytes() for p in archive.iterdir()} == {b"bios-local-edit", b"bios-remote-edit"}

        # 削除対編集による停止時の両端データおよび baseline 不変性確認＋復元後に再開
        baseline_path = app.state_root / "bios" / "baseline.json"
        pre_baseline = baseline_path.read_bytes()
        pre_untouched_local = (bios_local / "B.BIN").read_bytes()
        pre_untouched_remote = (bios_remote / "B.BIN").read_bytes()
        (bios_local / "g.img").unlink()
        (bios_remote / "g.img").write_bytes(b"bios-remote-img-edit")
        blocked(app.sync, "競合を検出しました")
        assert baseline_path.read_bytes() == pre_baseline
        assert not (bios_local / "g.img").exists()
        assert (bios_remote / "g.img").read_bytes() == b"bios-remote-img-edit"
        assert (bios_local / "B.BIN").read_bytes() == pre_untouched_local
        assert (bios_remote / "B.BIN").read_bytes() == pre_untouched_remote
        (bios_remote / "g.img").unlink()
        blocked(app.sync, "削除と編集の競合")
        assert baseline_path.read_bytes() == pre_baseline
        for ep in (bios_local, bios_remote):
            (ep / "g.img").write_bytes(b"bios-remote-img-edit")
        app.sync()

        # 大文字・小文字名衝突検知（check_spelling 契約）
        fake_lsjson = json.dumps([
            {"Path": "scph5501.bin", "Size": 4, "IsDir": False, "Hashes": {"MD5": "0" * 32}},
            {"Path": "SCPH5501.BIN", "Size": 4, "IsDir": False, "Hashes": {"MD5": "1" * 32}},
        ]).encode()
        with patch.object(app, "call", return_value=fake_lsjson):
            blocked(lambda: app.inventory(str(bios_remote), None), "大文字・小文字")

    # 初回同名・異内容衝突の上書き防止
    with tempfile.TemporaryDirectory(prefix="") as temp2:
        lab2 = Path(temp2)
        priv2 = lab2 / "google-drive-sync"
        priv2.mkdir()
        (priv2 / "rclone.conf").touch()
        bl = setup_bindmap(lab2, tag="SDCARD")
        br = lab2 / "remote" / "Gaming" / "bios"
        br.mkdir(parents=True)
        (bl / "disksys.rom").write_bytes(b"local-rom")
        (br / "disksys.rom").write_bytes(b"remote-rom")
        durable(priv2 / "profile.json", {
            "model": "rg35xxh", "device": "test", "rclone": str(executable),
            "scopes": [{"id": "bios", "enabled": True, "local": str(bl), "remote": "Gaming/bios", "label": "共通 BIOS"}],
        })
        app2 = App(priv2, lab=lab2, guard=lambda: None)
        blocked(app2.sync, "競合")
        assert (bl / "disksys.rom").read_bytes() == b"local-rom"
        assert (br / "disksys.rom").read_bytes() == b"remote-rom"
    print("PASS 8拡張子大小文字対応・除外・S1・双方向・競合保全・削除対編集・大小文字衝突停止")


def gui_home_and_destination_test(executable):
    with tempfile.TemporaryDirectory(prefix="") as temp:
        lab = Path(temp)
        priv = lab / "google-drive-sync"
        priv.mkdir()
        (priv / "rclone.conf").touch()
        gba_dir = lab / "local" / "roms" / "gba"
        gba_dir.mkdir(parents=True)
        bios_dir = setup_bindmap(lab, tag="SDCARD")
        cfg_dir = lab / "local" / "config"
        cfg_dir.mkdir(parents=True)

        durable(priv / "profile.json", {
            "model": "rg35xxh", "device": "test", "rclone": str(executable),
            "scopes": [
                {"id": "roms-gba", "enabled": True, "local": str(gba_dir), "remote": "Gaming/roms/gba", "label": "GBA ROM"},
                {"id": "bios", "enabled": False, "local": str(bios_dir), "remote": "Gaming/bios", "label": "共通 BIOS"},
            ],
        })
        app = App(priv, lab=lab, guard=lambda: None)

        # ホーム集計: BIOS は機種数 (active_systems / total_systems) に含めない
        tg_off = observe_targets(app, "consistent")
        assert (tg_off["active_systems"], tg_off["total_systems"], tg_off["enabled_count"]) == (1, 1, 1), tg_off
        assert tg_off["categories"]["bios"] == "無効"

        # 他の共通カテゴリ (configs) が混在しても機種数に含めない
        groups_multi = scope_groups([
            *app.scopes,
            {"id": "cfg-common", "enabled": False, "local": str(cfg_dir), "remote": "Gaming/configs/ra.cfg", "files": ["ra.cfg"]},
        ])
        assert "other" in groups_multi and set(groups_multi["other"]) == {"bios", "configs"}
        labels_multi = system_folder_labels(app.scopes)
        assert labels_multi["gba"] == "gba" and labels_multi["other"] == "共通"

        # v1 / v2 ホームおよび確認画面の機種数表示確認
        _, right_off, _ = home_dashboard_data(app, None, False, "", 0, [], labels_multi)
        assert right_off[0] == "対象機種: 1 / 1 機種", right_off
        snap_off = collect_home_snapshot(app, local_activity="idle")
        home_v2_off = home_v2_view(app, snap_off)
        assert home_v2_off["data_card"]["title"] == "同期するデータ  1機種"

        # BIOS ON 時の集計・確認画面・ホームタイトル
        app.set_scopes_enabled([1], True)
        tg_on = observe_targets(app, "consistent")
        assert (tg_on["active_systems"], tg_on["total_systems"], tg_on["enabled_count"]) == (1, 1, 2), tg_on
        assert tg_on["categories"]["bios"] == "有効"
        snap_on = collect_home_snapshot(app, local_activity="idle")
        home_v2_on = home_v2_view(app, snap_on)
        assert "+ BIOS" in home_v2_on["data_card"]["title"]
        blocks_cf, _, _ = build_confirm_v2_view(snap_on, app)
        assert ("kv", "今回の同期対象", "1 機種・2 範囲", "text") in blocks_cf
        assert any("対象機種:" in str(b[1]) and "共通" in str(b[1]) for b in blocks_cf if b[0] == "text")

        # 同期先変更・復帰機構の互換照合（bios スコープが識別・未同期検証を通過する）
        app.set_scopes_enabled([1], False)
        bios_scope = app.scopes[1]
        _verify_unsynced_pair(app, bios_scope, app.state_root / "bios", require_empty=True)
        assert _legacy_fingerprint(app.root, app.device, app.scopes) is None
        app_new = App(priv, lab=lab, guard=lambda: None)
        assert {s["id"]: s["enabled"] for s in app_new.scopes} == {"roms-gba": True, "bios": False}

        class InteractiveStub:
            def __init__(self):
                self.api = Mock()
                self.api.SDL_PollEvent.side_effect = itertools.cycle([True, False])
                self.views = []
                self.step = 0
                self.ticks = 0

            def draw_view(self, view):
                self.views.append(view)

            def next_command(self, _ev):
                self.ticks += 1
                assert self.ticks < 60, f"GUI 遷移が停滞: step={self.step}, last={self.views[-1] if self.views else None}"
                cur = self.views[-1] if self.views else {}
                layout = cur.get("layout")
                title = cur.get("title", "")
                if self.step == 0 and layout == "home-v2":
                    self.step = 1
                    return "down"
                if self.step == 1 and layout == "home-v2":
                    focused_bottom = [b.get("id") for b in cur.get("bottom_btns", []) if b.get("focused")]
                    if "home.data" not in focused_bottom:
                        return "left"
                    self.step = 2
                    return "accept"
                if self.step == 2 and layout == "matrix":
                    focus = cur.get("focus", 0)
                    target = len(cur.get("top_actions", [])) + len(cur.get("matrix_rows", [])) - 1
                    if focus < target:
                        return "down"
                    assert cur["matrix_rows"][-1]["key"] == "other"
                    assert "共通 (OFF)" in cur["matrix_rows"][-1]["cells"][0][0]
                    self.step = 3
                    return "accept"
                if self.step == 3 and title == "共通":
                    assert cur.get("rows") == ["BIOS  OFF", "詳細設定"], cur.get("rows")
                    self.step = 4
                    return "accept"
                if self.step == 4 and title == "共通":
                    assert cur.get("rows") == ["BIOS  ON", "詳細設定"], cur.get("rows")
                    self.step = 5
                    return "back"
                if self.step == 5 and layout == "matrix":
                    assert "共通 (ON)" in cur["matrix_rows"][-1]["cells"][0][0]
                    self.step = 6
                    return "up"
                if self.step == 6 and layout == "matrix":
                    if cur.get("focus", 0) > 0:
                        return "up"
                    self.step = 7
                    return "accept"
                if self.step == 7 and "種別一括設定" in title:
                    assert any("BIOS  ON" in row for row in cur.get("rows", [])), cur.get("rows")
                    self.step = 8
                    return "back"
                return "back"

        stub = InteractiveStub()
        with patch("drive_gui.command", side_effect=stub.next_command), patch("drive_gui.sleep"):
            run_gui(stub, app_new)
        assert stub.step == 8, f"GUI フロー未完: step={stub.step}"
        assert App(priv, lab=lab, guard=lambda: None).scopes[1]["enabled"] is True
    print("PASS ホーム集計非誤算・UI遷移(共通/BIOS)・同期先変更非退行")


def bios_m01_samefile_test(executable):
    # Linux の大小文字区別環境で MUOS/bios と MUOS/BIOS が別実体の場合は拒否
    with tempfile.TemporaryDirectory(prefix="") as temp:
        lab = Path(temp)
        priv = lab / "google-drive-sync-production"
        priv.mkdir()
        (priv / "rclone.conf").touch()
        bios_lower = setup_bindmap(lab, tag="SDCARD", rel="MUOS/bios")
        (bios_lower / "ok.bin").write_bytes(b"lower")
        bios_upper = lab / "local" / "MUOS" / "BIOS"
        if not bios_upper.exists():
            bios_upper.mkdir(parents=True)
        (bios_upper / "other.bin").write_bytes(b"upper")
        distinct = not os.path.samefile(bios_lower, bios_upper)
        if os.name == "posix":
            assert distinct, "POSIX 環境で MUOS/bios と MUOS/BIOS が同一視されています"
        if distinct:
            durable(priv / "profile.json", {
                "model": "rg35xxh", "device": "test", "rclone": str(executable),
                "scopes": [{"id": "bios", "enabled": True, "local": str(bios_upper), "remote": "bios", "label": "共通 BIOS"}],
            })
            app = App(priv, lab=lab, guard=lambda: None)
            blocked(app.sync, "異なるため同期を停止しました")
            assert not (bios_upper / "RCLONE_TEST").exists()
            assert not (bios_lower / "RCLONE_TEST").exists()
            assert not (lab / "remote" / "bios").exists()
    print("PASS BIOS-M01: samefile 実体照合・大小文字別ディレクトリ拒否")


def bios_m02_mid_sync_swap_test(executable):
    # タイミング1: 初回マーカー生成直前に保存先を別 inode ディレクトリへ差し替え
    with tempfile.TemporaryDirectory(prefix="") as temp1:
        lab = Path(temp1)
        priv = lab / "google-drive-sync-production"
        priv.mkdir()
        (priv / "rclone.conf").touch()
        bios_local = setup_bindmap(lab, tag="SDCARD")
        (bios_local / "seed.bin").write_bytes(b"seed")
        durable(priv / "profile.json", {
            "model": "rg35xxh", "device": "test", "rclone": str(executable),
            "scopes": [{"id": "bios", "enabled": True, "local": str(bios_local), "remote": "bios", "label": "共通 BIOS"}],
        })
        app = App(priv, lab=lab, guard=lambda: None)
        orig_inv = App.inventory
        orig_call = App.call
        inv_cnt = {"n": 0}
        called_cmds = []

        def swap_after_pre_inv(self, endpoint, filters=None, missing=False):
            res = orig_inv(self, endpoint, filters, missing=missing)
            inv_cnt["n"] += 1
            if inv_cnt["n"] == 2:
                moved = lab / "local" / "MUOS" / "bios_old"
                bios_local.rename(moved)
                bios_local.mkdir()
                (bios_local / "seed.bin").write_bytes(b"swapped")
            return res

        def track_call(self, *args, **kwargs):
            if not (args and args[0] == "bisync" and "--help" in args):
                called_cmds.append(str(args[0]) if args else "")
            return orig_call(self, *args, **kwargs)

        with patch.object(App, "inventory", swap_after_pre_inv), patch.object(App, "call", track_call):
            blocked(app.sync, "変更されたため")
        assert "bisync" not in called_cmds and "copyto" not in called_cmds
        assert not (bios_local / "RCLONE_TEST").exists()
        assert not (lab / "local" / "MUOS" / "bios_old" / "RCLONE_TEST").exists()
        assert not (lab / "remote" / "bios").exists()
        assert not (app.state_root / "bios" / "baseline.json").exists()
        assert (priv / "pending.json").is_file()
        assert read(priv / "sync-status.json")["current"]["state"] == "停止"

    # タイミング2: bisync 実行直前 / タイミング3: baseline 確定直前の差し替え
    with tempfile.TemporaryDirectory(prefix="") as temp2:
        lab = Path(temp2)
        priv = lab / "google-drive-sync-production"
        priv.mkdir()
        (priv / "rclone.conf").touch()
        bios_local = setup_bindmap(lab, tag="SDCARD")
        (bios_local / "seed.bin").write_bytes(b"seed-1")
        durable(priv / "profile.json", {
            "model": "rg35xxh", "device": "test", "rclone": str(executable),
            "scopes": [{"id": "bios", "enabled": True, "local": str(bios_local), "remote": "bios", "label": "共通 BIOS"}],
        })
        app = App(priv, lab=lab, guard=lambda: None)
        app.sync()
        baseline_file = app.state_root / "bios" / "baseline.json"
        snap_baseline = baseline_file.read_bytes()

        # タイミング2 (bisync 実行直前に bindmap を別実体へ差し替え)
        (bios_local / "seed.bin").write_bytes(b"seed-2")
        orig_call = App.call
        bisync_blocked_cmds = []

        def swap_before_bisync(self, *args, **kwargs):
            cmd = str(args[0]) if args else ""
            if cmd == "bisync" and "--help" in args:
                res = orig_call(self, *args, **kwargs)
                alt_bios = setup_bindmap(lab, tag="SDCARD", rel="sd2/MUOS/bios")
                assert alt_bios.is_dir()
                return res
            if cmd == "bisync":
                bisync_blocked_cmds.append(cmd)
            return orig_call(self, *args, **kwargs)

        with patch.object(App, "call", swap_before_bisync):
            blocked(app.sync, "異なるため同期を停止しました")
        assert bisync_blocked_cmds == []
        assert (lab / "remote" / "bios" / "seed.bin").read_bytes() == b"seed-1"
        assert baseline_file.read_bytes() == snap_baseline
        assert (priv / "pending.json").is_file()
        assert read(priv / "sync-status.json")["current"]["state"] == "停止"

        # 回復後、タイミング3 (事後 inventory 完了後、baseline 確定直前でディレクトリ差し替え)
        (priv / "pending.json").unlink()
        setup_bindmap(lab, tag="SDCARD")
        (bios_local / "seed.bin").write_bytes(b"seed-3")
        orig_inv = App.inventory
        inv_post = {"n": 0}

        def swap_before_baseline(self, endpoint, filters=None, missing=False):
            res = orig_inv(self, endpoint, filters, missing=missing)
            inv_post["n"] += 1
            if inv_post["n"] == 4:
                alt = lab / "local" / "MUOS" / "bios_swapped"
                bios_local.rename(alt)
                bios_local.mkdir()
            return res

        with patch.object(App, "inventory", swap_before_baseline):
            blocked(app.sync, "変更されたため")
        assert baseline_file.read_bytes() == snap_baseline
        assert (priv / "pending.json").is_file()
        assert read(priv / "sync-status.json")["current"]["state"] == "停止"
    print("PASS BIOS-M02: マーカー生成前・bisync直前・baseline直前の保存先差し替え検知と保留維持")


def symlink_enforcement_test(executable):
    with tempfile.TemporaryDirectory(prefix="") as temp:
        lab = Path(temp)
        priv = lab / "google-drive-sync-production"
        priv.mkdir()
        (priv / "rclone.conf").touch()
        real_bios = lab / "local" / "MUOS" / "bios_real"
        real_bios.mkdir(parents=True)
        probe_link = lab / "probe_symlink"
        try:
            os.symlink(real_bios, probe_link, target_is_directory=True)
        except OSError:
            if os.name == "posix":
                raise
            return
        probe_link.unlink()

        # 1. bindmap 自体が symlink の場合
        bm_target = lab / "bm_target"
        bm_target.write_text(f"bios|SDCARD|{lab / 'local' / 'MUOS' / 'bios'}\n", encoding="utf-8")
        (lab / "muos").mkdir(parents=True)
        (lab / "local" / "MUOS" / "bios").mkdir(parents=True)
        os.symlink(bm_target, lab / "muos" / "bindmap")
        got, _ = resolve_bios_location(lab=lab)
        assert got is None
        (lab / "muos" / "bindmap").unlink()

        # 2. 物理 MUOS/bios が symlink の場合（作成済み symlink -> real_bios）
        (lab / "local" / "MUOS" / "bios").rmdir()
        os.symlink(real_bios, lab / "local" / "MUOS" / "bios", target_is_directory=True)
        (lab / "muos" / "bindmap").write_text(f"bios|SDCARD|{lab / 'local' / 'MUOS' / 'bios'}\n", encoding="utf-8")
        got, _ = resolve_bios_location(lab=lab)
        assert got is None
        (lab / "local" / "MUOS" / "bios").unlink()

        # 3. 実参照先 (lab/muos/bios) が symlink の場合
        bios_local = setup_bindmap(lab, tag="SDCARD")
        os.symlink(bios_local, lab / "muos" / "bios", target_is_directory=True)
        got, _ = resolve_bios_location(lab=lab)
        assert got is None
        (lab / "muos" / "bios").unlink()

        # 4. BIOS フォルダー内の対象ファイルが symlink の場合、同期開始前に安全停止
        secret_file = lab / "secret.bin"
        secret_file.write_bytes(b"secret")
        os.symlink(secret_file, bios_local / "sym.bin")
        durable(priv / "profile.json", {
            "model": "rg35xxh", "device": "test", "rclone": str(executable),
            "scopes": [{"id": "bios", "enabled": True, "local": str(bios_local), "remote": "bios", "label": "共通 BIOS"}],
        })
        app = App(priv, lab=lab, guard=lambda: None)
        try:
            app.sync()
        except (Stop, ValueError) as exc:
            assert "リンク" in str(exc) or "symlink" in str(exc).lower()
            assert not (lab / "remote" / "bios").exists()
        else:
            raise AssertionError("BIOS 内 symlink ファイルが拒否されませんでした")
    print("PASS BIOS-M03(symlink): bindmap/保存先/実参照先/内部ファイルの symlink 拒否確認")


def upgrade_94_to_95_preservation_test(executable):
    with tempfile.TemporaryDirectory(prefix="bios-94to95-") as temp:
        lab = Path(temp)
        priv = lab / "google-drive-sync-production"
        priv.mkdir(parents=True)
        auth_bytes = b"[drive]\ntype = drive\ntoken = {\"access_token\":\"preserve-tok\"}\nroot_folder_id = PRODROOT\n"
        (priv / "rclone.conf").write_bytes(auth_bytes)
        bios_dir = setup_bindmap(lab, tag="SDCARD")

        scopes_94 = []
        for idx in range(94):
            sid = f"sys-{idx:02d}"
            ep = lab / "local" / "roms" / sid
            ep.mkdir(parents=True)
            scopes_94.append({
                "id": sid,
                "enabled": idx < 28,
                "local": str(ep),
                "remote": f"roms/{sid}",
                "label": f"機種 {idx:02d} ROM",
            })
        profile_before = {
            "model": "rg35xxh", "device": "rg35xxh-main", "rclone": str(executable),
            "production_root_id": "PRODROOT",
            "state_partition": "a" * 64,
            "previous_destinations": ["b" * 64],
            "legacy_destination": "b" * 64,
            "synced_scopes": {"a" * 64: ["sys-00"]},
            "scopes": scopes_94,
        }
        durable(priv / "profile.json", profile_before)
        app = App(priv, lab=lab, guard=lambda: None)
        status_bytes = json.dumps({"destination_id": "a" * 64, "current": {"state": "完了"}, "previous": None, "last_success_at": "2026-12-23 00:00"}, ensure_ascii=False).encode()
        status_file = app.report_root / "sync-status.json"
        status_file.parent.mkdir(parents=True, exist_ok=True)
        status_file.write_bytes(status_bytes)
        existing_bl = app.state_root / "sys-00" / "baseline.json"
        existing_bl.parent.mkdir(parents=True, exist_ok=True)
        bl_bytes = b'{"drive":"preserve","files":{"a.gba":[1,"00000000000000000000000000000000"]}}'
        existing_bl.write_bytes(bl_bytes)

        assert len(app.scopes) == 94 and sum(1 for s in app.scopes if s["enabled"]) == 28
        upgraded = upgrade_discovered_scopes(app)
        assert len(upgraded.scopes) == 95
        assert sum(1 for s in upgraded.scopes if s["enabled"]) == 28
        assert upgraded.scopes[:94] == scopes_94
        assert upgraded.scopes[94]["id"] == "system"
        assert upgraded.scopes[94]["enabled"] is False
        assert upgraded.scopes[94]["local"] == str(bios_dir)
        assert upgraded.scopes[94]["remote"] == "system"
        assert upgraded.profile["state_partition"] == "a" * 64
        assert upgraded.profile["previous_destinations"] == ["b" * 64]
        assert upgraded.profile["synced_scopes"] == {"a" * 64: ["sys-00"]}
        assert (priv / "rclone.conf").read_bytes() == auth_bytes
        assert status_file.read_bytes() == status_bytes
        assert existing_bl.read_bytes() == bl_bytes
    print("PASS BIOS-M03(94->95): 28有効のまま95範囲へ安全追加・認証/履歴/既存baseline不変")


def bios_m02_r1_s1_swap_test(executable):
    # BIOS-M02-R1: S1 無変更省略分岐（両端一覧取得後・skip_report 確定前）での保存先差し替え検知＋正常系維持
    with tempfile.TemporaryDirectory(prefix="") as temp:
        lab = Path(temp)
        priv = lab / "google-drive-sync-production"
        priv.mkdir()
        (priv / "rclone.conf").touch()
        bios_local = setup_bindmap(lab, tag="SDCARD")
        (bios_local / "seed.bin").write_bytes(b"s1-bios-orig")
        save_local = lab / "local" / "saves" / "mgba"
        save_local.mkdir(parents=True)
        (save_local / "s1.srm").write_bytes(b"s1-save-orig")
        durable(priv / "profile.json", {
            "model": "rg35xxh", "device": "test", "rclone": str(executable),
            "scopes": [
                {"id": "mgba-saves", "enabled": True, "local": str(save_local), "remote": "saves/mgba"},
                {"id": "bios", "enabled": True, "local": str(bios_local), "remote": "bios", "label": "共通 BIOS"},
            ],
        })
        app = App(priv, lab=lab, guard=lambda: None)

        # 初回同期成功（09:00）
        with patch("drive_sync.timestamp_text", return_value="2026-12-23 09:00"):
            app.sync()
        status_before = read(priv / "sync-status.json")
        assert status_before["current"]["state"] == "完了"
        assert status_before["last_success_at"] == "2026-12-23 09:00"
        bios_baseline = app.state_root / "bios" / "baseline.json"
        snap_baseline = bios_baseline.read_bytes()
        remote_bios = lab / "remote" / "bios"

        # 正常系: 無変更時に BIOS と既存 non-BIOS 範囲の双方が S1 省略される
        orig_call = App.call
        s1_calls = []

        def record_s1_calls(self, *args, **kwargs):
            if not (args and args[0] == "bisync" and "--help" in args):
                s1_calls.append(str(args[0]) if args else "")
            return orig_call(self, *args, **kwargs)

        with patch.object(App, "call", record_s1_calls), patch("drive_sync.timestamp_text", return_value="2026-12-23 09:30"):
            app.sync()
        assert "bisync" not in s1_calls and "copyto" not in s1_calls
        s1_status = read(priv / "sync-status.json")
        assert s1_status["current"]["state"] == "完了"
        assert all(sc.get("outcome") == "unchanged" for sc in s1_status["current"]["scopes"])

        # 異常系: 両端の一覧取得完了後、S1 省略確定前にローカル BIOS ディレクトリを別実体へ差し替える
        (priv / "pending.json").unlink(missing_ok=True)
        orig_inv = App.inventory
        inv_cnt = {"n": 0}
        swap_calls = []
        moved_dir = lab / "local" / "MUOS" / "bios_orig_moved"

        def swap_after_s1_inventories(self, endpoint, filters=None, missing=False):
            res = orig_inv(self, endpoint, filters, missing=missing)
            inv_cnt["n"] += 1
            # 1: saves-local, 2: saves-remote, 3: bios-local, 4: bios-remote
            if inv_cnt["n"] == 4:
                bios_local.rename(moved_dir)
                bios_local.mkdir()
                (bios_local / "seed.bin").write_bytes(b"s1-bios-swapped")
            return res

        def track_swap_calls(self, *args, **kwargs):
            if not (args and args[0] == "bisync" and "--help" in args):
                swap_calls.append(str(args[0]) if args else "")
            return orig_call(self, *args, **kwargs)

        with patch.object(App, "inventory", swap_after_s1_inventories), \
             patch.object(App, "call", track_swap_calls), \
             patch("drive_sync.timestamp_text", return_value="2026-12-23 10:00"):
            blocked(app.sync, "変更されたため")

        status_after = read(priv / "sync-status.json")
        assert status_after["current"]["state"] == "停止"
        assert status_after["last_success_at"] == "2026-12-23 09:30"
        assert status_after["current"]["scopes"][0]["outcome"] == "unchanged"
        assert status_after["current"]["scopes"][1]["outcome"] == "stopped"
        assert bios_baseline.read_bytes() == snap_baseline
        assert (moved_dir / "seed.bin").read_bytes() == b"s1-bios-orig"
        assert (bios_local / "seed.bin").read_bytes() == b"s1-bios-swapped"
        assert (remote_bios / "seed.bin").read_bytes() == b"s1-bios-orig"
        assert "bisync" not in swap_calls and "copyto" not in swap_calls
        assert not (priv / "pending.json").exists()
    print("PASS BIOS-M02-R1: S1省略直前の保存先差し替え検知・不変性・未完了停止・正常S1維持")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", type=Path, required=True)
    executable = parser.parse_args().rclone.resolve(strict=True)
    resolve_contract_test()
    discovery_and_isolation_test(executable)
    off_non_interference_and_on_stop_test(executable)
    rclone_sync_flows_test(executable)
    gui_home_and_destination_test(executable)
    bios_m01_samefile_test(executable)
    bios_m02_mid_sync_swap_test(executable)
    bios_m02_r1_s1_swap_test(executable)
    symlink_enforcement_test(executable)
    upgrade_94_to_95_preservation_test(executable)
    print("ALL PASSED test-bios-sync")


if __name__ == "__main__":
    main()
