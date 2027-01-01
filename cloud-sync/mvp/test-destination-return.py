"""第3段階C（以前の接続先への復帰）を実 rclone・架空 Drive・SDL 模擬で検証する。"""
import argparse
from contextlib import contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlsplit
import zlib

import account_settings
from destination_settings import destination_change
from drive_browser import Folder, FolderPage
from drive_gui import run as run_gui
from drive_sync import App, MARKER, Stop, digest, durable, endpoint_fingerprint, read
from local_bisync import exclusive
from pickles_apply import apply
from pickles_bundle import BUNDLE, prepare

fixtures = runpy.run_path(str(Path(__file__).with_name("test-account-settings.py")))
write_credentials = fixtures["write_credentials"]
IDENTITY = ("my-account", "my-drive")
FOLDER_A, FOLDER_B, FOLDER_C = "folder-a-01", "folder-b-01", "folder-c-01"


@contextmanager
def simulate_lock(root):
    with exclusive(root):
        yield None


def environment():
    if os.name == "posix":
        return nullcontext()

    @contextmanager
    def windows():
        with patch("destination_settings.auth_transaction", simulate_lock), \
             patch("account_settings.auth_transaction", simulate_lock), \
             patch("destination_settings.temporary", side_effect=lambda app: TemporaryDirectory(dir=app.root)), \
             patch("destination_settings.credential_bytes", side_effect=lambda path: path.read_bytes()), \
             patch("account_settings.temporary", side_effect=lambda app: TemporaryDirectory(dir=app.root)), \
             patch("account_settings.credential_bytes", side_effect=lambda path: path.read_bytes()):
            yield
    return windows()


def write_save(directory, name, payload):
    directory.mkdir(parents=True, exist_ok=True)
    save = directory / f"{name}.srm"
    save.write_bytes(payload)
    (directory / f"{name}.srm.sum").write_text(f"{zlib.crc32(payload):08X} {len(payload)}", encoding="ascii")
    return save


class ReturnApp(App):
    def __init__(self, root, drive_dir=None, *, folders=None, calls=None):
        self.drive_dir = drive_dir or (root.parent / "d")
        self.calls = calls if calls is not None else []
        self.account = IDENTITY[0]
        self.folders = folders if folders is not None else {
            key: {"id": key, "name": label, "parents": [IDENTITY[1]], "trashed": False,
                  "mimeType": "application/vnd.google-apps.folder",
                  "capabilities": dict.fromkeys(("canListChildren", "canAddChildren", "canRemoveChildren"), True)}
            for key, label in ((FOLDER_A, "初期フォルダ"), (FOLDER_B, "移動先B"), (FOLDER_C, "移動先C"))
        }
        self._empty_rc = root.parent / "empty-rclone.conf"
        if not self._empty_rc.exists():
            self._empty_rc.write_text("", encoding="utf-8")
        super().__init__(root, lab=None if os.name == "posix" else root.parent, guard=lambda: None)
        self.lab = None

    @property
    def production(self):
        return True

    def sync(self, progress=lambda message: None):
        with patch("drive_sync.App", lambda r, *, lab=None, guard=None: ReturnApp(
                r, self.drive_dir, folders=self.folders, calls=self.calls)):
            return super().sync(progress)

    def endpoints(self, scope):
        return Path(scope["local"]), "drive:" + scope["remote"]

    def authenticate(self, config_path=None, *, exact_destination=False):
        if os.name == "posix":
            return super().authenticate(config_path, exact_destination=exact_destination)
        with patch("os.geteuid", return_value=0, create=True), \
             patch("drive_sync.assert_plain", side_effect=lambda p: type(
                 "PrivateStatus", (), {"st_mode": p.stat().st_mode & ~0o077, "st_uid": 0})()):
            return super().authenticate(config_path, exact_destination=exact_destination)

    @contextmanager
    def drive_metadata(self):
        config = self.authenticate()
        token = json.loads(config["token"])["access_token"]

        def get(url):
            path = urlsplit(url).path
            if path.endswith("/about") and "/v3/" in path:
                return {"user": {"emailAddress": "fixture@example.invalid"}}
            if path.endswith("/about"):
                return {"permissionId": "other-account" if token == "other" else self.account,
                        "rootFolderId": IDENTITY[1]}
            key = path.rsplit("/", 1)[-1]
            response = self.folders.get(key)
            if response is None or response.get("unreachable"):
                raise Stop("Drive の接続先を確認できません")
            return response

        yield get, config

    def call(self, *args, output=False, missing=False, timeout=60):
        self.calls.append(tuple(args))
        if args == ("about", "drive:", "--json"):
            return json.dumps({"free": 10 * 1024**3}).encode("utf-8")
        config = self.authenticate()
        active_id = self.profile["production_root_id"] if self.profile.get("state_partition") else config["root_folder_id"]
        if args and args[0] in ("lsjson", "copyto") and len(args) > 1 and str(args[1]).startswith("drive:"):
            target_dir = self.drive_dir / active_id / str(args[1])[6:]
            if not target_dir.exists() and missing:
                return None
        mapped = []
        for item in args:
            text = str(item)
            if text.startswith("drive:"):
                path = self.drive_dir / active_id / text[6:]
                if args[0] == "copyto" and item is args[2]:
                    path.parent.mkdir(parents=True, exist_ok=True)
                mapped.append(str(path))
            else:
                mapped.append(text)
        if args[0] == "bisync" and len(mapped) > 2 and mapped[1] != "--help":
            for pair_dir in (mapped[1], mapped[2]):
                Path(pair_dir).mkdir(parents=True, exist_ok=True)
        result = subprocess.run([str(self.rc), "--config", str(self._empty_rc), "--cache-dir",
                                 str(self.root / "cache"), "--low-level-retries", "2", "--retries", "1",
                                 "--contimeout", "10s", "--timeout", "30s", "--log-level", "ERROR",
                                 *mapped], env=self.env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE if output else subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=timeout)
        if missing and result.returncode == 3:
            return None
        if result.returncode != 0:
            raise Stop(f"rclone が停止しました（終了コード {result.returncode}）")
        return result.stdout


def build_scopes(base, *, extra_count=12):
    rom_gba = base / "l" / "g"
    rom_sfc = base / "l" / "s"
    art_gba = base / "l" / "a"
    sav_gba = base / "l" / "p" / "mgba"
    scopes = [
        {"id": "roms-gba", "enabled": True, "local": str(rom_gba), "remote": "roms/gba", "label": "GBA ROM"},
        {"id": "roms-sfc", "enabled": True, "local": str(rom_sfc), "remote": "roms/sfc", "label": "SFC ROM"},
        {"id": "artwork-gba-box", "enabled": True, "local": str(art_gba),
         "remote": "artwork/muos/gba/box", "label": "GBA 画像"},
        {"id": "pickles-mgba-saves", "enabled": True, "format": "pickles", "rom_scope": "roms-gba",
         "local": str(sav_gba), "remote": "saves/mgba/pickles", "label": "GBA セーブ"},
    ]
    for idx in range(extra_count):
        scopes.append({"id": f"extra-{idx}", "enabled": False,
                       "local": str(base / "l" / f"x{idx}"),
                       "remote": f"roms/sys{idx}", "label": f"追加{idx}"})
    for scope in scopes:
        Path(scope["local"]).mkdir(parents=True, exist_ok=True)
    return scopes


def setup_app(base, rclone, *, root_id=FOLDER_A, extra_count=12):
    root = base / "p"
    root.mkdir(mode=0o700)
    scopes = build_scopes(base, extra_count=extra_count)
    profile = {"model": "rg35xxh", "device": "d", "device_verified": True,
               "rclone": str(rclone), "production_root_id": root_id, "scopes": scopes}
    durable(root / "profile.json", profile)
    write_credentials(root / "rclone.conf", folder=root_id)
    for folder_id in (FOLDER_A, FOLDER_B, FOLDER_C):
        (base / "d" / folder_id).mkdir(parents=True, exist_ok=True)
    return ReturnApp(root, base / "d")


def reject(action, reason):
    try:
        action()
    except Stop as error:
        assert reason in str(error), str(error)
    else:
        raise AssertionError("安全停止しませんでした")


@contextmanager
def mock_cores(base):
    cores = base / "cores"
    cores.mkdir(exist_ok=True)
    (cores / "mgba_libretro.so").write_bytes(b"mgba-core")
    real_path = Path

    def pathed(arg, *rest):
        if arg == "/opt/muos/share/core" and not rest:
            return cores
        return real_path(arg, *rest)

    with patch("pickles_apply.Path", side_effect=pathed):
        yield


def legacy_and_resync_test(base, rclone):
    with mock_cores(base):
        app = setup_app(base, rclone)
        (Path(app.scopes[0]["local"]) / "game.gba").write_bytes(b"rom-a")
        (Path(app.scopes[1]["local"]) / "mario.sfc").write_bytes(b"sfc-a")
        (Path(app.scopes[2]["local"]) / "game.png").write_bytes(b"png-a")
        write_save(Path(app.scopes[3]["local"]) / "g", "game", b"save-a")
        app.sync()
        # 無効化した範囲にも同期履歴を残す
        app.toggle(1)
        legacy_state = app.root / app.device
        assert (legacy_state / "roms-sfc" / "baseline.json").is_file()
        assert (app.root / "result.json").is_file()

        ticket_b = destination_change(app, FOLDER_B, IDENTITY)
        assert not ticket_b.returning
        destination_change(app, FOLDER_B, IDENTITY, ticket_b)
        assert app.profile["legacy_destination"] == endpoint_fingerprint(* (IDENTITY[0], FOLDER_A))
        assert app.profile["state_partition"] == endpoint_fingerprint(IDENTITY[0], FOLDER_B)

        # B で別範囲を同期しても、A のローカル内容が一致していれば復帰できる
        b_state = app.state_root
        (Path(app.scopes[4]["local"]) / "extra.gba").write_bytes(b"b-only")
        app.toggle(4)
        for idx in (0, 2, 3):
            app.toggle(idx)
        app.sync()
        assert (b_state / "extra-0" / "baseline.json").is_file()
        # A の設定（0,2,3有効、1無効で履歴あり、4無効）に揃えて復帰
        for idx in (0, 2, 3, 4):
            app.toggle(idx)

        progress_log = []
        ticket_a = destination_change(app, FOLDER_A, IDENTITY, progress=progress_log.append)
        assert ticket_a.returning and ticket_a.verified_scopes == 4
        assert any("照合中" in line for line in progress_log)
        destination_change(app, FOLDER_A, IDENTITY, ticket_a, progress=progress_log.append)

        reloaded = ReturnApp(app.root, base / "d", folders=app.folders)
        assert reloaded.is_legacy_state and reloaded.state_root == legacy_state and reloaded.report_root == app.root
        assert reloaded.profile["previous_folder_ids"] == [FOLDER_B]
        assert b_state.exists() and (b_state / "extra-0" / "baseline.json").is_file()

        # 復帰後の通常同期は --resync なしで成立し、無効化中だった範囲を再有効化しても --resync しない
        reloaded.calls.clear()
        (Path(reloaded.scopes[0]["local"]) / "new.gba").write_bytes(b"rom-a2")
        reloaded.toggle(1)
        (base / "d" / FOLDER_A / "roms" / "sfc" / "remote.sfc").write_bytes(b"sfc-a2")
        reloaded.sync()
        bisyncs = [call for call in reloaded.calls if call and call[0] == "bisync"]
        assert bisyncs and all("--resync" not in call for call in bisyncs)
        assert (Path(reloaded.scopes[1]["local"]) / "remote.sfc").read_bytes() == b"sfc-a2"
        assert (base / "d" / FOLDER_A / "roms" / "gba" / "new.gba").read_bytes() == b"rom-a2"
    print("PASS 初期接続先のlegacy状態領域への復帰・無効化履歴照合・自動resyncなし通常同期")


def multihop_and_reauth_test(base, rclone):
    with mock_cores(base):
        app = setup_app(base, rclone, extra_count=0)
        app.toggle(1); app.toggle(2); app.toggle(3)
        gba_local = Path(app.scopes[0]["local"])
        (gba_local / "shared.gba").write_bytes(b"same-content")
        for idx in range(4):
            (gba_local / f"shared-{idx}.gba").write_bytes(f"same-{idx}".encode("ascii"))
        app.sync()

        # A -> B
        t_b = destination_change(app, FOLDER_B, IDENTITY)
        destination_change(app, FOLDER_B, IDENTITY, t_b)
        app.sync()
        assert (app.state_root / "roms-gba" / "baseline.json").is_file()

        # B 利用中に再認証（rclone.conf の root_folder_id が FOLDER_B に変わる）
        inbox = app.root / account_settings.INBOX
        write_credentials(inbox, name="reauth-b", folder=FOLDER_B, client="otherclient")
        account_settings.import_settings(app, account_settings.import_settings(app))
        assert FOLDER_B in app.config.read_text(encoding="utf-8")

        # B -> C
        t_c = destination_change(app, FOLDER_C, IDENTITY)
        destination_change(app, FOLDER_C, IDENTITY, t_c)
        app.sync()
        assert app.profile["credential_root_id"] == FOLDER_B

        # C -> B（partition 状態領域への復帰）
        t_ret_b = destination_change(app, FOLDER_B, IDENTITY)
        assert t_ret_b.returning and t_ret_b.verified_scopes == 1
        destination_change(app, FOLDER_B, IDENTITY, t_ret_b)
        assert not app.is_legacy_state and app.profile["production_root_id"] == FOLDER_B
        assert app.drive_fingerprint() == endpoint_fingerprint(IDENTITY[0], FOLDER_B)

        # B -> A（再認証後でも legacy_destination の A へ復帰でき、--drive-root-folder-id A で同期できる）
        t_ret_a = destination_change(app, FOLDER_A, IDENTITY)
        assert t_ret_a.returning and t_ret_a.verified_scopes == 1
        destination_change(app, FOLDER_A, IDENTITY, t_ret_a)
        reloaded = ReturnApp(app.root, base / "d", folders=app.folders)
        fp_a = endpoint_fingerprint(IDENTITY[0], FOLDER_A)
        fp_b = endpoint_fingerprint(IDENTITY[0], FOLDER_B)
        fp_c = endpoint_fingerprint(IDENTITY[0], FOLDER_C)
        assert reloaded.profile["synced_scopes"] == {
            fp_a: ["roms-gba"], fp_b: ["roms-gba"], fp_c: ["roms-gba"]}
        assert reloaded.is_legacy_state and reloaded.profile["production_root_id"] == FOLDER_A
        assert reloaded.drive_fingerprint() == fp_a
        reloaded.calls.clear()
        (gba_local / "after-reauth.gba").write_bytes(b"post-return")
        reloaded.sync()
        assert (base / "d" / FOLDER_A / "roms" / "gba" / "after-reauth.gba").read_bytes() == b"post-return"
        assert not (base / "d" / FOLDER_B / "roms" / "gba" / "after-reauth.gba").exists()

        # 復帰後の認証解除と再取り込み（production_root_id = FOLDER_A を要求）
        account_settings.disconnect(reloaded)
        assert not reloaded.config.exists()
        write_credentials(inbox, name="reauth-a", folder=FOLDER_A)
        account_settings.import_settings(reloaded, account_settings.import_settings(reloaded))
        assert reloaded.drive_fingerprint() == fp_a

        # 複数回切替後に A で別範囲を同期して B へ切り替えても、A/B/C すべての履歴が維持・更新される
        (gba_local / "after-reauth.gba").unlink()
        reloaded.toggle(1)
        (Path(reloaded.scopes[1]["local"]) / "added.sfc").write_bytes(b"sfc-after")
        reloaded.sync()
        t_b2 = destination_change(reloaded, FOLDER_B, IDENTITY)
        destination_change(reloaded, FOLDER_B, IDENTITY, t_b2)
        assert reloaded.profile["synced_scopes"][fp_a] == ["roms-gba", "roms-sfc"]
        assert reloaded.profile["synced_scopes"][fp_b] == ["roms-gba"]
        assert reloaded.profile["synced_scopes"][fp_c] == ["roms-gba"]
        shutil.rmtree(reloaded.root / reloaded.device / "roms-sfc")
        shutil.rmtree(base / "d" / FOLDER_A / "roms" / "sfc")
        reject(lambda: destination_change(reloaded, FOLDER_A, IDENTITY), "同期履歴がある範囲")
    print("PASS 複数接続先経由の復帰と別フォルダー利用中の再認証後の復帰・同期・再認証")


def migration_and_safety_stops_test(base, rclone):
    with mock_cores(base):
        app = setup_app(base, rclone, extra_count=1)
        (Path(app.scopes[0]["local"]) / "a.gba").write_bytes(b"a")
        (Path(app.scopes[1]["local"]) / "b.sfc").write_bytes(b"b")
        (Path(app.scopes[2]["local"]) / "c.png").write_bytes(b"c")
        write_save(Path(app.scopes[3]["local"]) / "g", "a", b"s-a")
        app.sync()
        app.toggle(1)  # 無効化中範囲に履歴を残す

        # 第3段階B由来のプロファイル（legacy_destination 未記録、配列先頭も A ではない）を模擬
        fp_a = endpoint_fingerprint(IDENTITY[0], FOLDER_A)
        fp_b = endpoint_fingerprint(IDENTITY[0], FOLDER_B)
        fp_c = endpoint_fingerprint(IDENTITY[0], FOLDER_C)
        durable(app.root / "profile.json", app.profile | {
            "production_root_id": FOLDER_B,
            "credential_root_id": FOLDER_A,
            "state_partition": fp_b,
            "previous_destinations": [fp_c, fp_a],
            "previous_folder_ids": [FOLDER_C, FOLDER_A],
        })
        app = ReturnApp(app.root, base / "d", folders=app.folders)

        # 1. ローカル変更（無効化中の範囲も含む）で安全停止
        sfc = Path(app.scopes[1]["local"]) / "b.sfc"
        sfc.write_bytes(b"mutated-while-disabled")
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "ローカル内容")
        sfc.write_bytes(b"b")

        # 2. Drive 変更（無効化中の範囲も含む）で安全停止
        drive_sfc = base / "d" / FOLDER_A / "roms" / "sfc" / "b.sfc"
        drive_sfc.write_bytes(b"drive-mutated")
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "Drive 内容")
        drive_sfc.write_bytes(b"b")

        # 3. RCLONE_TEST マーカー欠損で安全停止
        marker = Path(app.scopes[0]["local"]) / MARKER
        saved_marker = marker.read_bytes()
        marker.unlink()
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "ローカル内容")
        marker.write_bytes(saved_marker)

        # 4. Pickles 実セーブ改変・.sum 破損・アーカイブ改変で安全停止
        save_dir = Path(app.scopes[3]["local"]) / "g"
        bak_dir = base / "bak"
        shutil.copytree(save_dir, bak_dir)
        save_path = save_dir / "a.srm"
        save_path.write_bytes(b"tampered")
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "チェックサム")
        write_save(save_dir, "a", b"other-valid-crc")
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "Pickles 実データ")
        shutil.rmtree(save_dir)
        shutil.copytree(bak_dir, save_dir, copy_function=shutil.copy2)
        source_json = app.root / app.device / "pickles-mgba-saves" / "pickles-source.json"
        orig_journal = source_json.read_bytes()
        tar_path = app.root / app.device / "pickles-mgba-saves" / "bundle" / BUNDLE
        orig_tar = tar_path.read_bytes()
        tar_path.write_bytes(b"corrupt-tar")
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "Pickles アーカイブ")
        tar_path.write_bytes(orig_tar)
        source_json.write_bytes(orig_journal)

        # 5. 未同期範囲と状態破損の区別（baseline.json なしで filters.txt 残存）
        unsynced = app.root / app.device / "extra-0"
        unsynced.mkdir()
        (unsynced / "filters.txt").write_text("stray", encoding="utf-8")
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "破損")
        shutil.rmtree(unsynced)

        # 6. 未解決状態・競合・重複状態領域の検出で安全停止
        de = app.root / app.device / "roms-gba" / "delete-edit.json"
        de.write_text(json.dumps({"drive": fp_a}), encoding="utf-8")
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "未解決")
        de.unlink()

        dup = app.root / "destinations" / fp_a[:24]
        dup.mkdir(parents=True)
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "重複")
        shutil.rmtree(dup)

        # 7. プレビューと確定間の変更検出（Drive 変更・ローカル変更・Pickles 実データ変更）
        ticket = destination_change(app, FOLDER_A, IDENTITY)
        drive_gba = base / "d" / FOLDER_A / "roms" / "gba" / "extra-remote.gba"
        drive_gba.write_bytes(b"external-device-edit")
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY, ticket), "Drive 内容")
        drive_gba.unlink()
        write_save(save_dir, "a", b"during-preview")
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY, ticket), "Pickles 実データ")
        shutil.rmtree(save_dir)
        shutil.copytree(bak_dir, save_dir, copy_function=shutil.copy2)
        # 8. 状態領域の取り違え防止（現在Bにいる状態で、legacy_dir に別接続先Cの履歴が混在）
        orig_gba_base = (app.root / app.device / "roms-gba" / "baseline.json").read_bytes()
        (app.root / app.device / "roms-gba" / "baseline.json").write_text(
            json.dumps({"drive": fp_c, "files": {}}), encoding="utf-8")
        reject(lambda: destination_change(app, FOLDER_C, IDENTITY), "初期接続先の状態領域")
        (app.root / app.device / "roms-gba" / "baseline.json").write_bytes(orig_gba_base)

        # 正常な復帰（配列先頭が C でも A の legacy_dir 識別で復帰成功）
        destination_change(app, FOLDER_A, IDENTITY, ticket)
        assert ReturnApp(app.root, base / "d", folders=app.folders).profile["legacy_destination"] == fp_a
    print("PASS 移行時legacy識別・全停止条件・Pickles実データ照合・プレビュー後変更検出")


def pickles_apply_and_return_test(base, rclone):
    with mock_cores(base):
        app = setup_app(base, rclone, extra_count=0)
        for idx in (1, 2):
            app.toggle(idx)
        (Path(app.scopes[0]["local"]) / "game.gba").write_bytes(b"gba-rom")
        sav_dir = Path(app.scopes[3]["local"])
        write_save(sav_dir / "g", "game", b"local-v1")
        app.sync()

        # 反映待ち・反映中断が残る接続先への復帰は停止する
        t_b = destination_change(app, FOLDER_B, IDENTITY)
        destination_change(app, FOLDER_B, IDENTITY, t_b)
        receipt_path = app.root / app.device / "pickles-mgba-saves" / "pickles-received.json"
        durable(receipt_path, {"sha256": "0" * 64, "drive": endpoint_fingerprint(IDENTITY[0], FOLDER_A)})
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "未反映")
        receipt_path.unlink()
        apply_path = app.root / app.device / "pickles-mgba-saves" / "pickles-apply.json"
        durable(apply_path, {"run": "0" * 32})
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "中断した反映")
        apply_path.unlink()

    with TemporaryDirectory(prefix="pa-") as sub:
        sub_base = Path(sub)
        with mock_cores(sub_base):
            app2 = setup_app(sub_base, rclone, extra_count=0)
            for idx in (1, 2):
                app2.toggle(idx)
            (Path(app2.scopes[0]["local"]) / "game.gba").write_bytes(b"gba-rom")
            sav2 = Path(app2.scopes[3]["local"])
            write_save(sav2 / "g", "game", b"v1")
            app2.sync()
            donor2, staging2 = sub_base / "donor", sub_base / "staging"
            staging2.mkdir()
            write_save(donor2 / "g", "game", b"v2")
            prepare(donor2, staging2, "saves", read, durable,
                    lambda files: __import__("pickles_apply").manifest(app2, app2.scopes[3], files))
            shutil.copyfile(staging2 / BUNDLE, sub_base / "d" / FOLDER_A / "saves" / "mgba" / "pickles" / BUNDLE)
            app2.sync()
            receipt2 = read(app2.state_root / "pickles-mgba-saves" / "pickles-received.json")
            with patch("drive_sync.App", lambda r, *, lab=None, guard=None: ReturnApp(
                    r, app2.drive_dir, folders=app2.folders)):
                apply(app2, app2.scopes[3], receipt2)
            app2.sync()
            t_b2 = destination_change(app2, FOLDER_B, IDENTITY)
            destination_change(app2, FOLDER_B, IDENTITY, t_b2)
            t_a2 = destination_change(app2, FOLDER_A, IDENTITY)
            destination_change(app2, FOLDER_A, IDENTITY, t_a2)
            assert (sav2 / "g" / "game.srm").read_bytes() == b"v2"
    print("PASS Pickles 受信反映待ち停止および反映完了後の安全復帰")


def worker(root, when):
    app = ReturnApp(root, root.parent / "d")
    ticket = destination_change(app, FOLDER_A, IDENTITY)
    original = Path.replace

    def interrupt(source, target):
        if target != app.root / "profile.json":
            return original(source, target)
        if when == "after":
            original(source, target)
        os._exit(76)

    with patch.object(Path, "replace", interrupt):
        destination_change(app, FOLDER_A, IDENTITY, ticket)


def crash_test(base, rclone, when):
    with mock_cores(base):
        app = setup_app(base, rclone, extra_count=0)
        for idx in (1, 2, 3):
            app.toggle(idx)
        (Path(app.scopes[0]["local"]) / "c.gba").write_bytes(b"crash-rom")
        app.sync()
        t_b = destination_change(app, FOLDER_B, IDENTITY)
        destination_change(app, FOLDER_B, IDENTITY, t_b)
        before_profile = read(app.root / "profile.json")
        baselines = {p: p.read_bytes() for p in (app.root / app.device).rglob("baseline.json")}
        child = subprocess.run([sys.executable, __file__, "--worker", str(app.root), when], timeout=30)
        assert child.returncode == 76
        if os.name == "posix":
            account_settings.recover_on_startup(app.root)
            assert not (app.root / account_settings.STAGING).exists()
            assert not (app.root / "sync.lock").exists()
        after = ReturnApp(app.root, base / "d")
        if when == "before":
            assert after.profile == before_profile
        else:
            assert after.profile["production_root_id"] == FOLDER_A
            assert after.is_legacy_state
        assert all(p.read_bytes() == val for p, val in baselines.items())


def gui_return_test(base):
    root = base / "google-drive-sync-production"
    root.mkdir()
    profile_data = {"production_root_id": FOLDER_B, "previous_folder_ids": [FOLDER_A], "scopes": []}
    (root / "profile.json").write_text(json.dumps(profile_data, ensure_ascii=False, indent=2), encoding="utf-8")
    (root / "rclone.conf").write_text(
        '[drive]\ntype = drive\nscope = drive\nclient_id = cid\nclient_secret = sec\n'
        'token = {"access_token":"a","refresh_token":"r"}\nroot_folder_id = ' + FOLDER_B + '\n',
        encoding="utf-8",
    )
    app = SimpleNamespace(root=root, lab=None, scopes=[], profile=profile_data)
    cur_page = FolderPage(IDENTITY, (Folder(FOLDER_B, "現在"),), (), None)
    page = FolderPage(IDENTITY, (), (Folder(FOLDER_A, "初期"), Folder(FOLDER_B, "現在")), None)
    selected = FolderPage(IDENTITY, (Folder(FOLDER_A, "初期"),), (), None)
    proposal = SimpleNamespace(
        identity=IDENTITY,
        current=(Folder(FOLDER_B, "現在"),),
        selected=(Folder(FOLDER_A, "初期"),),
        trial=(),
        before=endpoint_fingerprint(IDENTITY[0], FOLDER_B),
        after=endpoint_fingerprint(IDENTITY[0], FOLDER_A),
        returning=True,
        verified_scopes=3,
        verification_digest="0" * 64,
    )
    screen = Mock()
    screen.api.SDL_PollEvent.side_effect = [True, False] * 45
    controls = (
        "down", "right", "accept",       # 管理・設定 (home.primary -> home.history -> home.settings -> prefs)
        "down", "down", "accept",        # Google Drive メニュー
        "accept",                        # ファイルブラウザ（初期表示は現在の同期先 FOLDER_B）
        "back",                          # 親のマイドライブ直下へ移動
        "accept",                        # FOLDER_A を開く
        "accept", "back",                # このフォルダの詳細を確認して戻る
        "down", "accept",                # このフォルダに復帰する（プレビュー＋進捗）
        "down", "accept",                # この同期先に復帰する（戻る初期から確定へ）
        "back", "back", "back", "back", "back",  # ルート -> Google Drive -> 管理・設定 -> ホーム -> 終了
    )
    with patch("drive_browser.folder_page", side_effect=[cur_page, page, selected, page]) as fb_pages, \
         patch("destination_settings.destination_change", side_effect=[proposal, proposal]) as changer, \
         patch("drive_gui.Thread") as thread, patch("drive_gui.sleep"), \
         patch("drive_gui.command", side_effect=controls):
        thread.side_effect = lambda target, args: Mock(start=lambda: target(*args))
        run_gui(screen, app)
    assert fb_pages.call_args_list[0].args[1] == FOLDER_B
    drawn_titles = [call.args[0] for call in screen.draw.call_args_list]
    drawn_rows = [row for call in screen.draw.call_args_list for row in call.args[1]]
    assert "初期" in drawn_rows and "現在" in drawn_rows
    assert not any("(同期先)" in r or "(以前の同期先)" in r for r in drawn_rows), drawn_rows
    assert "状態: 以前の同期先（復帰可能）" in drawn_rows
    assert "このフォルダに復帰する" in drawn_rows
    assert "以前の同期先への復帰を確認" in drawn_titles
    assert "照合済みの範囲: 3 件" in drawn_rows
    assert "→ この同期先に復帰する" in drawn_rows
    assert len(changer.call_args_list) == 2
    assert "progress" in changer.call_args_list[0].kwargs
    assert "progress" in changer.call_args_list[1].kwargs
    assert changer.call_args_list[1].args[3] is proposal
    print("PASS フォルダーブラウザー復帰表示・進捗・プレビュー確定の GUI 遷移（SDL 模擬）")


def state_loss_and_unsynced_test(base, rclone):
    with mock_cores(base):
        app = setup_app(base, rclone, extra_count=1)
        for idx in (2, 3):
            app.toggle(idx)
        # roms-gba と roms-sfc を同期し、extra-0 は真正な未同期範囲として残す
        (Path(app.scopes[0]["local"]) / "g.gba").write_bytes(b"g1")
        (Path(app.scopes[1]["local"]) / "s.sfc").write_bytes(b"s1")
        app.sync()

        # 真正な未同期範囲（空の state/ のみ作成、Drive にマーカーなし）でも他範囲が健全なら復帰可
        t_b = destination_change(app, FOLDER_B, IDENTITY)
        destination_change(app, FOLDER_B, IDENTITY, t_b)
        app.sync()
        empty_unsynced = app.root / app.device / "extra-0" / "state"
        empty_unsynced.mkdir(parents=True)
        t_ok = destination_change(app, FOLDER_A, IDENTITY)
        assert t_ok.returning and t_ok.verified_scopes == 2
        shutil.rmtree(app.root / app.device / "extra-0")

        # 1. 複数の同期済み範囲のうち 1 範囲（roms-sfc）の状態ディレクトリと Drive マーカーが同時消失した場合の停止
        sfc_pair = app.root / app.device / "roms-sfc"
        sfc_bak = base / "sfc-pair-bak"
        sfc_drive = base / "d" / FOLDER_A / "roms" / "sfc"
        sfc_drive_bak = base / "sfc-drive-bak"
        shutil.copytree(sfc_pair, sfc_bak, copy_function=shutil.copy2)
        shutil.copytree(sfc_drive, sfc_drive_bak, copy_function=shutil.copy2)
        shutil.rmtree(sfc_pair)
        shutil.rmtree(sfc_drive)
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "同期履歴がある範囲")
        # baseline.json のみ欠損して filters/state が残る場合も停止
        shutil.copytree(sfc_bak, sfc_pair, copy_function=shutil.copy2)
        shutil.copytree(sfc_drive_bak, sfc_drive, copy_function=shutil.copy2)
        (sfc_pair / "baseline.json").unlink()
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "破損")
        shutil.rmtree(sfc_pair)
        shutil.copytree(sfc_bak, sfc_pair, copy_function=shutil.copy2)

        # 1b. 旧バージョン（synced_scopes なし）で 1 範囲の状態ディレクトリと RCLONE_TEST が消失しつつ Drive 実ファイルが残る場合も停止
        fp_a = endpoint_fingerprint(IDENTITY[0], FOLDER_A)
        fp_b = endpoint_fingerprint(IDENTITY[0], FOLDER_B)
        v3b_profile = {k: v for k, v in app.profile.items() if k not in ("synced_scopes", "legacy_destination")}
        durable(app.root / "profile.json", v3b_profile)
        app_v3b = ReturnApp(app.root, base / "d", folders=app.folders)
        # extra-0 が空 Drive の真正未同期なら旧バージョンからの復帰は成功する
        t_v3b = destination_change(app_v3b, FOLDER_A, IDENTITY)
        assert t_v3b.returning and t_v3b.verified_scopes == 2
        # roms-sfc の状態と RCLONE_TEST が消え、s.sfc だけ残る場合は判定不能として停止する
        shutil.rmtree(sfc_pair)
        (sfc_drive / MARKER).unlink()
        reject(lambda: destination_change(app_v3b, FOLDER_A, IDENTITY), "同期履歴の有無を確認できない")
        shutil.copytree(sfc_bak, sfc_pair, copy_function=shutil.copy2)
        shutil.rmtree(sfc_drive)
        shutil.copytree(sfc_drive_bak, sfc_drive, copy_function=shutil.copy2)
        # synced_scopes を復元して残りの試験へ
        durable(app.root / "profile.json", app.profile)
        app = ReturnApp(app.root, base / "d", folders=app.folders)

        # 2. legacy 状態ディレクトリ全体の完全消失（Drive マーカーあり / なし両方）
        legacy_dir = app.root / app.device
        legacy_bak = base / "legacy-bak"
        drive_a_bak = base / "drive-a-bak"
        shutil.copytree(legacy_dir, legacy_bak, copy_function=shutil.copy2)
        shutil.copytree(base / "d" / FOLDER_A, drive_a_bak, copy_function=shutil.copy2)
        shutil.rmtree(legacy_dir)
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "状態ディレクトリ")
        # result.json と Drive 側まで空にしても状態ディレクトリ消失は復帰停止し初回 resync を防ぐ
        result_bak = (app.root / "result.json").read_bytes()
        (app.root / "result.json").unlink()
        shutil.rmtree(base / "d" / FOLDER_A)
        (base / "d" / FOLDER_A).mkdir()
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "同期履歴がある範囲")
        shutil.copytree(legacy_bak, legacy_dir, copy_function=shutil.copy2)
        shutil.rmtree(base / "d" / FOLDER_A)
        shutil.copytree(drive_a_bak, base / "d" / FOLDER_A, copy_function=shutil.copy2)
        (app.root / "result.json").write_bytes(result_bak)

        # 3. partition 状態ディレクトリ（B）全体の完全消失（C へ切替後に B を削除）
        t_c = destination_change(app, FOLDER_C, IDENTITY)
        destination_change(app, FOLDER_C, IDENTITY, t_c)
        b_state = app.root / "destinations" / fp_b[:24]
        assert b_state.is_dir()
        shutil.rmtree(b_state)
        reject(lambda: destination_change(app, FOLDER_B, IDENTITY), "同期履歴がある範囲")
        shutil.rmtree(base / "d" / FOLDER_B)
        (base / "d" / FOLDER_B).mkdir()
        reject(lambda: destination_change(app, FOLDER_B, IDENTITY), "同期履歴がある範囲")
    print("PASS R01: 状態ディレクトリ完全消失・baseline欠損・旧版移行・真正な未同期範囲の識別")


def guard_and_message_test(base, rclone):
    with mock_cores(base):
        app = setup_app(base, rclone, extra_count=0)
        for idx in (1, 2):
            app.toggle(idx)
        (Path(app.scopes[0]["local"]) / "g.gba").write_bytes(b"g-rom")
        sav_dir = Path(app.scopes[3]["local"]) / "g"
        write_save(sav_dir, "g", b"s-v1")
        app.sync()

        t_b = destination_change(app, FOLDER_B, IDENTITY)
        destination_change(app, FOLDER_B, IDENTITY, t_b)
        before_profile = (app.root / "profile.json").read_bytes()

        # 1. R02: 照合開始前のゲーム起動検出（Drive 走査前に停止）
        app.calls.clear()
        app.guard = lambda: (_ for _ in ()).throw(Stop("ゲームを終了してから同期してください"))
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY), "ゲームを終了")
        assert not any(c and c[0] == "lsjson" for c in app.calls)

        # 2. R02: 確定直前のゲーム起動検出（プレビュー・再照合通過後、置換直前で停止）
        calls = [0]

        def stop_before_commit():
            calls[0] += 1
            if calls[0] == 3:
                raise Stop("ゲームを終了してから同期してください")

        app.guard = stop_before_commit
        ticket = destination_change(app, FOLDER_A, IDENTITY)
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY, ticket), "ゲームを終了")
        assert (app.root / "profile.json").read_bytes() == before_profile

        # 3. R02: 照合途中の Pickles 実データ変更検出（確定直前再検証で停止）
        calls[0] = 0

        def mutate_pickles_before_commit():
            calls[0] += 1
            if calls[0] == 3:
                write_save(sav_dir, "g", b"s-modified-mid-flight")

        app.guard = mutate_pickles_before_commit
        sav_bak = base / "sav-bak"
        shutil.copytree(sav_dir, sav_bak, copy_function=shutil.copy2)
        ticket2 = destination_change(app, FOLDER_A, IDENTITY)
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY, ticket2), "Pickles 実データ")
        assert (app.root / "profile.json").read_bytes() == before_profile
        shutil.rmtree(sav_dir)
        shutil.copytree(sav_bak, sav_dir, copy_function=shutil.copy2)

        # 4. R03: プレビュー後に照合結果が変化した場合のエラーメッセージ確認
        app.guard = lambda: None
        ticket3 = destination_change(app, FOLDER_A, IDENTITY)
        gba_base = app.root / app.device / "roms-gba" / "baseline.json"
        gba_base.write_text(json.dumps(read(gba_base), ensure_ascii=False, indent=2), encoding="utf-8")
        reject(lambda: destination_change(app, FOLDER_A, IDENTITY, ticket3), "同期状態または照合結果")
        assert (app.root / "profile.json").read_bytes() == before_profile
    print("PASS R02/R03: 照合前後guard・Pickles直前変化停止・照合変化メッセージ")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", type=Path)
    parser.add_argument("--worker", nargs=2)
    args = parser.parse_args()
    with environment():
        if args.worker:
            worker(Path(args.worker[0]), args.worker[1])
            return
        if not args.rclone:
            parser.error("--rclone を指定してください")
        rclone = args.rclone.resolve(strict=True)
        for fn in (legacy_and_resync_test, multihop_and_reauth_test,
                   migration_and_safety_stops_test, pickles_apply_and_return_test,
                   state_loss_and_unsynced_test, guard_and_message_test):
            with TemporaryDirectory(prefix="r-") as temp:
                fn(Path(temp), rclone)
        for when in ("before", "after"):
            with TemporaryDirectory(prefix="rc-") as temp:
                crash_test(Path(temp), rclone, when)
        print("PASS 復帰処理中断時の状態保全と起動時回収")
        with TemporaryDirectory(prefix="rg-") as temp:
            gui_return_test(Path(temp))


if __name__ == "__main__":
    main()
