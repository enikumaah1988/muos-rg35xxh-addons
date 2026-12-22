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
        assert got is None and "一致" in err, (got, err)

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
        assert not any(c["id"] == "bios" for c in cands)

        # bindmap 作成後は core.json 不在でも共通 BIOS 範囲のみ既定 OFF で検出
        bios_dir = setup_bindmap(lab, tag="SDCARD")
        cands, _, sys_names = discover_platform_state(app.scopes, lab=lab, production=True)
        bios_cands = [c for c in cands if c["id"] == "bios"]
        assert len(bios_cands) == 1
        assert bios_cands[0]["enabled"] is False
        assert bios_cands[0]["remote"] == "bios"
        assert bios_cands[0]["local"] == str(bios_dir)
        assert sys_names["other"] == "共通"

        # upgrade_discovered_scopes で追加（既存範囲維持）＋重複登録防止
        app = upgrade_discovered_scopes(app)
        assert len(app.scopes) == 1 and app.scopes[0]["id"] == "bios" and app.scopes[0]["enabled"] is False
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
        assert by_id["bios"]["enabled"] is False
        assert by_id["bios"]["remote"] == "Gaming/bios"

        # 実参照先不一致 (lab/muos/bios が別ディレクトリ) では登録抑止
        wrong_ref = lab / "muos" / "bios"
        wrong_ref.mkdir(parents=True)
        cands_bad, _, _ = discover_platform_state([], lab=lab, production=True)
        assert not any(c["id"] == "bios" for c in cands_bad)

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

        # 正しい bindmap でも scope["local"] と別場所なら安全停止
        other_bios = setup_bindmap(lab, tag="SDCARD", rel="sd2/MUOS/bios")
        assert other_bios.is_dir()
        blocked(app.sync, "一致しません")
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
        # 除外対象
        (bios_local / "readme.txt").write_bytes(b"ignore-txt")
        (bios_local / "save.srm").write_bytes(b"ignore-srm")
        (bios_local / "retroarch.cfg").write_bytes(b"ignore-cfg")
        (bios_local / "sub" / "logs").mkdir(parents=True, exist_ok=True)
        (bios_local / "sub" / "logs" / "trace.bin").write_bytes(b"ignore-logs-dir")

        app.sync()
        for rel in valid_exts:
            assert (bios_remote / rel).read_bytes() == f"bios:{rel}".encode(), rel
        assert not (bios_remote / "readme.txt").exists()
        assert not (bios_remote / "save.srm").exists()
        assert not (bios_remote / "retroarch.cfg").exists()
        assert not (bios_remote / "sub" / "logs" / "trace.bin").exists()

        # S1 変更なし省略
        app.sync()
        assert read(app.report_root / "result.json").get("skipped") is True

        # 双方向変更反映
        (bios_local / "c.rom").write_bytes(b"local-updated-rom")
        (bios_remote / "sub" / "neogeo_remote.ZIP").parent.mkdir(parents=True, exist_ok=True)
        (bios_remote / "sub" / "neogeo_remote.ZIP").write_bytes(b"remote-added-zip")
        app.sync()
        assert (bios_remote / "c.rom").read_bytes() == b"local-updated-rom"
        assert (bios_local / "sub" / "neogeo_remote.ZIP").read_bytes() == b"remote-added-zip"

        # 同時編集時の競合停止＋両版保全確認後に再開
        (bios_local / "a.bin").write_bytes(b"bios-local-edit")
        (bios_remote / "a.bin").write_bytes(b"bios-remote-edit")
        blocked(app.sync, "競合版を両端に保全しました")
        rep = read(app.report_root / "result.json")
        assert len(rep["conflicts"]) == 2
        archive = Path(rep["conflict_archive"])
        archive.mkdir(parents=True)
        for cname in rep["conflicts"]:
            (archive / cname).write_bytes((bios_local / cname).read_bytes())
        for ep in (bios_local, bios_remote):
            (ep / "a.bin").write_bytes(b"bios-local-edit")
        app.sync()
        assert (bios_remote / "a.bin").read_bytes() == b"bios-local-edit"

        # 削除対編集の競合停止＋復元後に再開
        (bios_local / "g.img").unlink()
        (bios_remote / "g.img").write_bytes(b"bios-remote-img-edit")
        blocked(app.sync, "競合を検出しました")
        (bios_remote / "g.img").unlink()
        blocked(app.sync, "削除と編集の競合")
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", type=Path, required=True)
    executable = parser.parse_args().rclone.resolve(strict=True)
    resolve_contract_test()
    discovery_and_isolation_test(executable)
    off_non_interference_and_on_stop_test(executable)
    rclone_sync_flows_test(executable)
    gui_home_and_destination_test(executable)
    print("ALL PASSED test-bios-sync")


if __name__ == "__main__":
    main()
