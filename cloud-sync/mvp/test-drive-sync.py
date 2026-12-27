"""実 rclone とローカルの架空データだけを使う MVP の回帰試験。"""
import argparse
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

from drive_gui import (
    build_connection_blocks, build_reason_detail_blocks, classify_connection_error, run as run_gui, scope_details,
    scope_groups, scope_status, upgrade_default_profile,
)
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


def fingerprint_test():
    app = App.__new__(App)
    app.lab, app.call = None, Mock()
    app.profile = {}

    def fingerprint(token, account, root, configured="", name="Emulator", parent="my-drive"):
        app.authenticate = Mock(return_value={"token": json.dumps({"access_token": token}),
                                              "root_folder_id": configured})
        info = {"permissionId": account, "rootFolderId": root}
        folder = {"id": configured, "mimeType": "application/vnd.google-apps.folder", "trashed": False,
                  "name": name, "parents": [parent]}
        with patch("drive_sync.HTTPSConnection") as https:
            connection = https.return_value
            connection.getresponse.side_effect = [
                Mock(status=200, read=Mock(return_value=json.dumps(item).encode()))
                for item in (info, folder)
            ]
            result = app.drive_fingerprint()
            https.assert_called_once_with("www.googleapis.com", timeout=10)
            connection.request.assert_any_call("GET", "/drive/v2/about?fields=permissionId,rootFolderId",
                                               headers={"Authorization": "Bearer " + token})
            return result

    initial = fingerprint("dummy-token-1", "fake-account", "fake-root")
    assert initial == fingerprint("dummy-token-2", "fake-account", "fake-root")
    assert initial != fingerprint("dummy-token-1", "other-account", "fake-root")
    assert initial != fingerprint("dummy-token-1", "fake-account", "another-root")
    shared = fingerprint("dummy-token-1", "fake-account", "fake-root", "test-folder")
    assert shared == fingerprint("dummy-token-1", "fake-account", "fake-root", "test-folder", "Renamed", "my-drive")
    assert shared == fingerprint("dummy-token-1", "fake-account", "fake-root", "test-folder", "Renamed", "another-parent")
    assert shared != fingerprint("dummy-token-1", "fake-account", "fake-root", "different-folder")
    assert shared != initial
    assert shared != fingerprint("dummy-token-1", "other-account", "another-root", "test-folder")
    with patch("drive_sync.HTTPSConnection") as https:
        https.return_value.getresponse.return_value.status = 401
        blocked(app.drive_fingerprint, "接続先を確認できません")
    print("PASS 同一 ID でのルート名・親変更、別 ID・アカウントへの変更、トークン更新、照会失敗（Drive API 模擬）")
    with tempfile.TemporaryDirectory() as temp:
        private = App.__new__(App)
        private.lab = None
        private.config = Path(temp) / "rclone.conf"
        private.config.write_text("dummy-auth-value-without-section", encoding="utf-8")
        with patch("drive_sync.assert_plain", return_value=Mock(st_mode=0o100600, st_uid=1)), \
             patch("drive_sync.os.geteuid", return_value=1, create=True):
            try:
                private.authenticate()
            except Stop as error:
                assert str(error) == "rclone 設定の形式を確認してください"
                assert error.__suppress_context__
            else:
                raise AssertionError("不正な設定を受理しました")
    print("PASS 不正な認証設定の内容をエラーに出さない")


def layout_test():
    app = App.__new__(App)
    app.device, app.lab = "test", None
    app.root = Path("google-drive-sync-production")
    for directory, path in (
            ("roms", "roms/gba"), ("bios", "bios"), ("bios", "system"), ("saves", "saves/mgba"),
            ("states", "states/mgba"), ("artwork", "artwork/gba"),
            ("artwork", "muos/catalogue/gba/box"), ("artwork", "muos/catalogue/gba/preview"),
            ("metadata", "metadata/gba"), ("metadata", "muos/catalogue/gba/text"),
            ("configs", "configs/gba"), ("configs", "config/retroarch/muos/mgba")):
        assert app.remote_category({"remote": path}) == directory
    for rejected in ("backups/test", "thumbnails/snes", "playlists/retroarch", "screenshots/ra", "cheats/snes", "muos/theme/dark"):
        blocked(lambda p=rejected: app.remote_category({"remote": p}), "対応付け")
    blocked(lambda: app.remote_category({"remote": "Gaming/saves/mgba"}), "対応付け")
    assert app.drive_backup("run") == "drive:backups/test/run"
    app.root = Path("google-drive-sync")
    assert app.remote_category({"remote": "Gaming/saves/mgba"}) == "saves"
    blocked(lambda: app.remote_category({"remote": "saves/mgba"}), "Gaming/")
    assert app.drive_backup("run") == "drive:Google Drive Sync Backups/test/run"
    print("PASS 本番ルート直下、backups の同期除外、既存試験パスの互換性")


def settings_test():
    scopes = read(Path(__file__).with_name("profile.production.example.json"))["scopes"]
    groups = scope_groups(scopes)
    assert set(groups) == {"gba", "pce", "sfc", "ps1"}
    assert sorted(idx for system in groups.values() for indices in system.values() for idx in indices) == list(range(17))
    saves, images = groups["pce"]["saves"], groups["sfc"]["artwork"]
    assert len(saves) == len(images) == 2
    assert "saves" not in groups["ps1"] and scope_status(scopes, []) == "未対応"
    for indices in (saves, images):
        assert scope_status(scopes, indices) == "OFF"
        scopes[indices[0]]["enabled"] = True
        assert scope_status(scopes, indices) == "一部有効"
        scopes[indices[1]]["enabled"] = True
        assert scope_status(scopes, indices) == "ON"
    assert "コア  mednafen_pce" in scope_details(scopes[saves[0]])
    print("PASS 17範囲の機種分類、複数コアと画像、4種類の有効表示")

    # SDL の入力・描画境界だけを差し替え、起動画面から機種、種類、内訳を操作する。
    with tempfile.TemporaryDirectory() as gdir:
        groot = Path(gdir) / "google-drive-sync-production"
        groot.mkdir(parents=True)
        (groot / "profile.json").write_text(json.dumps({"scopes": scopes}), encoding="utf-8")
        def toggle(index):
            scopes[index]["enabled"] = not scopes[index]["enabled"]
        gui = SimpleNamespace(
            root=groot, report_root=groot, state_root=groot / "rg35xxh", device="rg35xxh",
            scopes=scopes, profile={"scopes": scopes}, toggle=Mock(side_effect=toggle),
        )
        screen = Mock()
        screen.api.SDL_PollEvent.side_effect = [True, False] * 35
        commands = ("down", "left", "accept", "down", "right", "down", "accept", "accept",
                    "back", "back", "back")
        with patch("drive_gui.command", side_effect=commands), patch("drive_gui.sleep"):
            run_gui(screen, gui)
        gui.toggle.assert_called_once_with(saves[0])
        assert scope_status(scopes, saves) == "一部有効"
        titles = [call.args[0] for call in screen.draw.call_args_list]
        assert "同期対象" in titles and "ゲーム内セーブ" in titles
    print("PASS 十字キー・A/B の入力経路と個別切替（SDL 模擬）")

    app = App.__new__(App)
    app.lab, app.call = None, Mock()
    app.profile = {}
    app.authenticate = Mock(return_value={"client_id": "1234-private.apps.googleusercontent.com",
                                          "token": '{"access_token":"never-display"}',
                                          "root_folder_id": "selected-id"})
    folder_type = "application/vnd.google-apps.folder"
    responses = [
        {"permissionId": "account-id", "rootFolderId": "my-drive"},
        {"id": "selected-id", "mimeType": folder_type, "trashed": False, "name": "Emulator",
         "parents": ["parent-id"]},
        {"user": {"emailAddress": "dummy@example.invalid"}},
        {"name": "Games", "parents": ["my-drive"]},
    ]
    with patch("drive_sync.HTTPSConnection") as https:
        https.return_value.getresponse.side_effect = [
            Mock(status=200, read=Mock(return_value=json.dumps(value).encode())) for value in responses
        ]
        rows = app.drive_fingerprint(details=True)
    assert rows == ["認証状態  接続済み", "Google アカウント  dummy@example.invalid",
                    "OAuth クライアント ID  ****1234", "同期フォルダー  Emulator",
                    "配置  マイドライブ", "Games"]
    print("PASS 接続表示、クライアントIDのマスク、Drive上の配置（API 模擬）")


def local_connection_test(root, executable):
    app, _, _ = fixture(root, executable)
    rows = app.connection_details()
    assert isinstance(rows, list) and all(isinstance(row, str) for row in rows)
    assert rows[0] == "認証状態  ローカル試験"
    assert app.drive_fingerprint() == "local-lab"
    screen = Mock()
    screen.api.SDL_PollEvent.side_effect = [True, False] * 14
    with patch("drive_gui.Thread") as thread, patch("drive_gui.sleep"), \
         patch("drive_gui.command", side_effect=("down", "right", "accept", "down", "down", "accept",
                                               "down", "down", "accept",
                                               "back", "back", "back", "back")):
        thread.side_effect = lambda target, args: Mock(start=lambda: target(*args))
        run_gui(screen, app)
    assert any(call.args[0] == "接続診断" and any("認証状態: ローカル試験" in r for r in call.args[1])
               for call in screen.draw.call_args_list)
    print("PASS ローカル試験の接続情報を行の一覧として表示")


def ps1_test(root, executable):
    template = read(Path(__file__).with_name("profile.production.example.json"))
    ps1 = next(scope for scope in template["scopes"] if scope["id"] == "roms-ps1")
    assert ps1["local"] == "/mnt/sdcard/ROMS/PS" and ps1["remote"] == "roms/ps1"
    previous = [scope | {"enabled": True} for scope in template["scopes"] if scope != ps1]
    assert len(previous) == 16
    private = root / "google-drive-sync-production"
    private.mkdir()
    path = private / "profile.json"
    profile = template | {"scopes": previous, "device_verified": True, "production_root_id": "dummy-folder"}
    durable(path, profile)
    baselines = [private / template["device"] / scope["id"] / "baseline.json" for scope in previous]
    for baseline in baselines:
        baseline.parent.mkdir(parents=True)
        baseline.write_bytes(b"existing baseline")
    app = Mock(root=private, scopes=previous, profile=profile)
    with patch("drive_gui.App") as reopen:
        assert upgrade_default_profile(app) is reopen.return_value
        reopen.assert_called_once_with(private)
    migrated = read(path)
    assert migrated == profile | {"scopes": [*previous, ps1]}
    assert ps1["enabled"] is False
    assert all(baseline.read_bytes() == b"existing baseline" for baseline in baselines)
    app.scopes, app.profile = migrated["scopes"], migrated
    assert upgrade_default_profile(app) is app
    customised = previous.copy()
    customised[0] = customised[0] | {"remote": "roms/custom-gba"}
    app.scopes = customised
    assert upgrade_default_profile(app) is app and read(path) == migrated

    left, right = root / "local" / "PS", root / "remote" / "roms" / "ps1"
    left.mkdir(parents=True)
    (right / "disc").mkdir(parents=True)
    (private / "rclone.conf").touch()
    legacy_baseline = private / "ps-test" / "roms-ps1" / "baseline.json"
    legacy_baseline.parent.mkdir(parents=True)
    legacy_baseline.write_bytes(b"old destination baseline")
    durable(path, {"model": "rg35xxh", "device": "ps-test", "rclone": str(executable),
                   "state_partition": "2" * 64, "previous_destinations": ["1" * 64],
                   "production_root_id": "new-folder", "credential_root_id": "old-folder",
                   "scopes": [ps1 | {"local": str(left)}]})
    app = App(private, lab=root, guard=lambda: None)
    blocked(app.sync, "同期対象を選択")
    app.toggle(0)
    (left / "old.CHD").write_bytes(b"local")
    (right / "old.CHD").write_bytes(b"remote")
    fixtures = {"disc/Disc.BIN": b"data", "disc/Disc.CUE": b'FILE "Disc.BIN" BINARY\n',
                "Game.pbp": b"dummy", "List.M3U": b"disc/Disc.CUE\n", "Image.ISO": b"iso"}
    for name, content in fixtures.items():
        (right / name).write_bytes(content)
    (right / "excluded.txt").write_bytes(b"excluded")
    blocked(app.sync, "競合を検出")
    assert (left / "old.CHD").read_bytes() == b"local" and (right / "old.CHD").read_bytes() == b"remote"
    assert not (left / "disc").exists()
    (right / "old.CHD").rename(right / "incoming.CHD")
    app.sync()
    assert (right / "old.CHD").read_bytes() == b"local" and (left / "incoming.CHD").read_bytes() == b"remote"
    assert all((left / name).read_bytes() == content for name, content in fixtures.items())
    assert not (left / "excluded.txt").exists()
    assert legacy_baseline.read_bytes() == b"old destination baseline"
    assert (app.state_root / "roms-ps1" / "baseline.json").is_file()
    print("PASS PS1 初回同期・衝突停止、新規接続先の状態分離と旧一覧の保全")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", type=Path, required=True)
    executable = parser.parse_args().rclone.resolve(strict=True)
    fingerprint_test()
    layout_test()
    settings_test()
    with tempfile.TemporaryDirectory(prefix="gds-local-connection-") as temp:
        local_connection_test(Path(temp), executable)
    # bisync の一覧名は両端の絶対パスから生成されるため、Windows の試験パスを短く保つ。
    with tempfile.TemporaryDirectory(prefix="") as temp:
        ps1_test(Path(temp), executable)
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
        state = app.root / "test/gba/baseline.json"
        previous = state.read_bytes()
        with patch.object(App, "drive_fingerprint", return_value="other-destination"):
            blocked(app.sync, "Drive の接続先が未記録か変わりました")
        assert state.read_bytes() == previous and (right / "d0.srm").read_bytes() == b"dummy-0"
        legacy = read(state)
        legacy.pop("drive")
        durable(state, legacy)
        blocked(app.sync, "Drive の接続先が未記録か変わりました")
        state.write_bytes(previous)
        print("PASS マーカー一致時の接続先変更と、旧状態の流用を拒否")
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
        (left / "unrelated.srm").write_bytes(b"pending")
        blocked(app.sync, "競合の保全コピーを確認できません")
        assert not (right / "unrelated.srm").exists()
        archive = Path(result["conflict_archive"])
        archive.mkdir(parents=True)
        for name in result["conflicts"]:
            (archive / name).write_bytes((left / name).read_bytes())
        removed = right / result["conflicts"][0]
        removed.unlink()
        blocked(app.sync, "両端の競合版を保全時の内容に戻してください")
        removed.write_bytes((archive / removed.name).read_bytes())
        first = archive / result["conflicts"][0]
        version = first.read_bytes()
        first.write_bytes(b"corrupted")
        blocked(app.sync, "保全コピーが一致しません")
        first.write_bytes(version)
        blocked(app.sync, "元の名前のファイルを両端で一致")
        (left / "d4.srm").write_bytes(b"local edit")
        (right / "d4.srm").write_bytes(b"remote edit")
        blocked(app.sync, "元の名前のファイルを両端で一致")
        (right / "d4.srm").write_bytes(b"local edit")
        app.sync()
        app.sync()
        assert (right / "unrelated.srm").read_bytes() == b"pending"
        assert {p.read_bytes() for p in archive.iterdir()} == {b"local edit", b"remote edit"}
        print("PASS 競合中は保留、両版の保全と両端一致を確認後に再開")
        (left / "d5.srm").unlink()
        (right / "d5.srm").write_bytes(b"edit versus delete")
        blocked(app.sync, "競合を検出しました")
        (right / "d5.srm").unlink()
        blocked(app.sync, "削除と編集の競合")
        for endpoint in (left, right):
            (endpoint / "d5.srm").write_bytes(b"edit versus delete")
        app.sync()
        print("PASS 削除対編集の競合が消えただけでは再開せず、編集版の復元後に再開")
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
    issue7_connection_guidance_test()


def issue7_connection_guidance_test():
    """#7: 接続診断・同期結果で 6 分類の接続エラー根拠識別と案内、秘密値非表示を検証する。"""
    import socket
    from drive_sync import _classify_rclone_stderr

    app = App.__new__(App)
    app.lab, app.call = None, Mock()
    app.profile = {}
    app.authenticate = Mock(return_value={"token": json.dumps({"access_token": "tok-secret"}), "root_folder_id": ""})
    app.root = Path(".")
    app.config = Path("rclone.conf")
    app.rc = Path("rclone")
    app.env = {}

    # 1. drive_fingerprint / drive_metadata 模擬障害（401 / 403 / gaierror / TimeoutError / Wi-Fi down / token破損 / authenticate OSError / parse不明）
    with patch("drive_sync.HTTPSConnection") as https:
        https.return_value.getresponse.return_value.status = 401
        blocked(app.drive_fingerprint, "Google Drive 認証異常")
    with patch("drive_sync.HTTPSConnection") as https:
        https.return_value.getresponse.return_value.status = 403
        blocked(app.drive_fingerprint, "権限・サービス異常")
    with patch.object(app, "authenticate", side_effect=[{"token": json.dumps({"access_token": "ok"}), "root_folder_id": ""}, OSError("local perm err")]):
        try:
            with app.drive_metadata():
                raise AssertionError("ローカル OSError が送出されるべきです")
        except OSError:
            pass
    with patch.object(app, "authenticate", return_value={"token": "{broken-json", "root_folder_id": ""}):
        try:
            with app.drive_metadata():
                raise AssertionError("不正な token JSON を許可しました")
        except Stop as exc:
            assert "Drive の認証を確認できません" in str(exc) and "broken-json" not in str(exc)
    with patch("drive_sync.HTTPSConnection") as https, patch("drive_sync._wifi_operstate", return_value="up"):
        https.return_value.getresponse.side_effect = socket.gaierror("Name or service not known")
        blocked(app.drive_fingerprint, "DNS 名前解決異常")
    with patch("drive_sync.HTTPSConnection") as https, patch("drive_sync._wifi_operstate", return_value="down"):
        https.return_value.getresponse.side_effect = socket.gaierror("Name or service not known")
        blocked(app.drive_fingerprint, "Wi-Fi 未接続")
    with patch("drive_sync.HTTPSConnection") as https, patch("drive_sync._wifi_operstate", return_value="up"):
        https.return_value.getresponse.side_effect = TimeoutError("timed out")
        blocked(app.drive_fingerprint, "ネットワーク通信異常")
    with patch("drive_sync.HTTPSConnection") as https:
        https.return_value.getresponse.return_value = Mock(status=200, read=Mock(return_value=b"not-json"))
        blocked(app.drive_fingerprint, "Drive の接続先を確認できません")

    # 2. App.call の rclone stderr 分類（OAuth通信異常優先・部分文字列誤分類禁止・ローカル誤認防止・Wi-Fi非断定）
    assert _classify_rclone_stderr(b"dial tcp: lookup www.googleapis.com: no such host") == "DNS 名前解決異常"
    assert _classify_rclone_stderr(b'oauth2: Post "https://oauth2.googleapis.com/token": dial tcp: i/o timeout') == "ネットワーク通信異常"
    assert _classify_rclone_stderr(b"couldn't refresh token: network is unreachable") == "ネットワーク通信異常"
    assert _classify_rclone_stderr(b"oauth2: dial tcp: lookup oauth2.googleapis.com: no such host") == "DNS 名前解決異常"
    assert _classify_rclone_stderr(b"oauth2: cannot fetch token: 401 Unauthorized Bearer supersecret123") == "Google Drive 認証異常"
    assert _classify_rclone_stderr(b'oauth2: {"error": "invalid_grant"}') == "Google Drive 認証異常"
    assert _classify_rclone_stderr(b"oauth2: local cache error 401") == ""
    assert _classify_rclone_stderr(b"open /sd1/oauth2-401/token.json: permission denied") == ""
    assert _classify_rclone_stderr(b"googleapi: Error 403: insufficientPermissions") == "Google Drive 側の権限・サービス異常"
    assert _classify_rclone_stderr(b"network is unreachable") == "ネットワーク通信異常"
    assert _classify_rclone_stderr(b"permission denied") == ""
    assert _classify_rclone_stderr(b"disk quota exceeded") == ""
    assert _classify_rclone_stderr(b"unexpected fatal error") == ""
    with patch("drive_sync.subprocess.run", return_value=Mock(returncode=1, stderr=b"dial tcp: lookup foo: no such host")), \
         patch("drive_sync._wifi_operstate", return_value="up"):
        blocked(lambda: App.call(app, "about", "drive:"), "DNS 名前解決異常")
    with patch("drive_sync.subprocess.run", return_value=Mock(returncode=1, stderr=b"unexpected fatal error")), \
         patch("drive_sync._wifi_operstate", return_value="down"):
        try:
            App.call(app, "about", "drive:")
            raise AssertionError("失敗すべき App.call が成功しました")
        except Stop as exc:
            assert str(exc) == "rclone が停止しました（終了コード 1）", str(exc)

    # 3. 接続診断と同期結果原因詳細で 6 分類が一致し、不明原因やローカルエラーを誤認せず、秘密情報を保存・表示しないこと
    from drive_gui import _classify_cause_hint, build_connection_blocks, build_reason_detail_blocks, classify_connection_error, run as gui_run
    cases = [
        ("Wi-Fi 未接続", "disconnected", True, "Wi-Fi 未接続", "Wi-Fi"),
        ("oauth2: cannot fetch token: dial tcp: i/o timeout", "disconnected", True, "Wi-Fi 未接続", "Wi-Fi"),
        ("oauth2: cannot fetch token: dial tcp: i/o timeout", "connected", True, "ネットワーク通信異常", "電波状態"),
        ("oauth2: dial tcp: lookup oauth2.googleapis.com: no such host", "connected", True, "DNS 名前解決異常", "DNS"),
        ("Drive の接続先を確認できません（ネットワーク通信異常）", "connected", True, "ネットワーク通信異常", "電波状態"),
        ("Drive の接続先を確認できません（DNS 名前解決異常）", "connected", True, "DNS 名前解決異常", "DNS"),
        ("Drive の接続先を確認できません（Google Drive 認証異常: HTTP 401）Bearer tok_xyz", "connected", True, "Google Drive 認証異常", "認証設定"),
        ("Drive の接続先を確認できません（Google Drive 側の権限・サービス異常: HTTP 403）", "connected", True, "Google Drive 側の権限・サービス異常", "アクセス権限"),
        ("Drive の接続先を確認できません", "unknown", True, "原因未確認", "断定できません"),
        ("Drive の接続先を確認できません", "disconnected", True, "原因未確認", "断定できません"),  # Wi-Fi状態のみで汎用失敗を断定しない
        ("Drive の接続先を確認できません", "disconnected", False, "原因未確認", "断定できません"),
    ]
    for err_txt, wifi_st, is_diag, exp_head, exp_guide in cases:
        kind, heading, summary, next_guide = classify_connection_error(err_txt, wifi_state=wifi_st, for_diag=is_diag)
        assert heading == exp_head and exp_guide in (summary + next_guide), (err_txt, heading, summary, next_guide)
        diag = {"status": "failed", "checked_at": "2026-12-27 05:50", "root_id": "folder_1234", "category": kind, "wifi_state": wifi_st}
        conn_txt = json.dumps(build_connection_blocks(["認証状態  接続を確認できません"], diag), ensure_ascii=False)
        if is_diag:
            assert exp_head in conn_txt and exp_guide in conn_txt, conn_txt
            assert "tok_xyz" not in conn_txt
        rd_blocks, _ = build_reason_detail_blocks(
            {"run_id": "r-err", "destination_id": "local-lab", "state": "失敗", "summary": err_txt},
            {"key": "failed", "reason": err_txt, "run": {"run_id": "r-err"}},
            None, {"pending": {"sync_pending": "absent"}, "receipts": {"status": "available", "count": 0}},
            context="current",
        )
        rd_txt = json.dumps(rd_blocks, ensure_ascii=False)
        if err_txt != "Wi-Fi 未接続" and is_diag and wifi_st == "disconnected" and exp_head == "Wi-Fi 未接続":
            assert "ネットワーク通信異常" in rd_txt or "DNS 名前解決異常" in rd_txt, rd_txt
        else:
            assert exp_head in rd_txt and exp_guide in rd_txt, rd_txt
        assert "tok_xyz" not in rd_txt

    # ローカル障害（oauth2 / 401 / 403 / 500 等の部分文字列を含む場合も）は誤分類せず原因未確認・通常原因とする
    for local_msg in (
        "oauth2 error 401",
        "ローカル設定 /sd1/oauth2/401/token.json 読込失敗",
        "管理フォルダー 403/500 の権限エラー",
        "ローカルファイル /sd1/dns/cache 破損",
        "管理フォルダーを作成できません: permission denied",
    ):
        lk, lhead, _, _ = classify_connection_error(local_msg, wifi_state="connected", for_diag=True)
        assert (lk, lhead) == ("unknown", "原因未確認"), (local_msg, lk, lhead)
        lhint = _classify_cause_hint(local_msg, {"key": "failed"}, None, None, "current")
        assert lhint[0] == "原因", (local_msg, lhint)

    # IMP01-M03: 既存 message(Stop) は維持しつつ、診断・結果記録経路では一般例外・Stop 双方の生文字列を保存・表示しない
    from drive_gui import build_result_v2_view
    from drive_sync import message as raw_message, safe_sync_reason
    assert raw_message(Stop("Stop原文テスト")) == "Stop原文テスト"
    assert safe_sync_reason(Stop("Stop原文 Bearer secret_001")) == "設定・保存領域・同期状態を確認してください"
    rd_secret, _ = build_reason_detail_blocks(
        {"run_id": "r-sec", "destination_id": "local-lab", "state": "失敗", "summary": "Drive の接続先を確認できません（ネットワーク通信異常）token=xyz_secret_000"},
        {"key": "failed", "reason": "Drive の接続先を確認できません（ネットワーク通信異常）Bearer xyz_secret_000", "run": {"run_id": "r-sec"}},
        None, {"pending": {"sync_pending": "absent"}, "receipts": {"status": "available", "count": 0}},
        context="current",
    )
    assert "xyz_secret_000" not in json.dumps(rd_secret, ensure_ascii=False)
    rv_secret = build_result_v2_view(
        {"history": {"status": "available"}, "last_success": {"status": "none"}, "execution_result": {
            "key": "failed", "headline": "失敗", "short": "失敗", "level": "err", "icon": "×",
            "reason": "Drive の接続先を確認できません（Google Drive 認証異常: HTTP 401）Bearer xyz_secret_000",
            "run": None, "counts": {}, "counts_known": False,
        }}, None, context="current",
    )
    assert "xyz_secret_000" not in rv_secret["reason_text"]
    with tempfile.TemporaryDirectory() as sec_dir:
        sec_root = Path(sec_dir)
        fake_rc = sec_root / "rclone"
        fake_rc.touch()
        sec_lab = sec_root / "lab"
        sec_lab.mkdir()
        durable(sec_root / "profile.json", {"model": "rg35xxh", "device": "test", "rclone": str(fake_rc), "scopes": []})
        sec_app = App(sec_root, lab=sec_lab, guard=lambda *_args: None)
        for sim_exc, exc_cls, exp_rec in (
            (RuntimeError("Bearer sync_secret_888 client_secret=top_secret_999"), RuntimeError, "設定・保存領域・同期状態を確認してください"),
            (Stop("Drive の接続先を確認できません（Google Drive 認証異常: HTTP 401）Bearer stop_secret_333"), Stop, "Drive の接続先を確認できません（Google Drive 認証異常）"),
            (Stop("raw internal crash Bearer stop_secret_444"), Stop, "設定・保存領域・同期状態を確認してください"),
        ):
            with patch.object(App, "authenticate", side_effect=sim_exc):
                try:
                    sec_app.sync()
                    raise AssertionError("例外が送出されるべきです")
                except exc_cls:
                    pass
            sync_status_txt = (sec_root / "sync-status.json").read_text(encoding="utf-8")
            for forbidden in ("sync_secret_888", "top_secret_999", "stop_secret_333", "stop_secret_444"):
                assert forbidden not in sync_status_txt, sync_status_txt
            assert exp_rec in sync_status_txt, sync_status_txt

        gui_root = sec_root / "google-drive-sync-production"
        gui_root.mkdir(parents=True, exist_ok=True)
        (gui_root / "profile.json").write_text("{}", encoding="utf-8")
        for diag_exc, exp_cat in (
            (RuntimeError("Bearer diag_secret_999 refresh_token=abc_xyz"), "原因未確認"),
            (Stop("Drive の接続先を確認できません（Google Drive 認証異常: HTTP 401）Bearer stop_diag_secret_555"), "Google Drive 認証異常"),
            (Stop("oauth2 failed 401 Bearer stop_diag_secret_666"), "原因未確認"),
            (socket.gaierror("secret-dns-host.internal"), "DNS 名前解決異常"),
        ):
            gui_app = SimpleNamespace(
                root=gui_root, lab=None, scopes=[], profile={},
                connection_details=Mock(side_effect=diag_exc),
            )
            gui_views = []
            class _DiagScreen:
                def __init__(self):
                    self.api = Mock()
                    self.api.SDL_PollEvent.side_effect = [True, False] * 30
                def draw_view(self, view):
                    gui_views.append(view)
            diag_controls = ("down", "right", "accept", "down", "down", "accept", "down", "down", "accept", "back", "back", "back", "back")
            with patch("drive_gui.Thread") as thread, patch("drive_gui.sleep"), \
                 patch("drive_gui.command", side_effect=diag_controls):
                thread.side_effect = lambda target, args: Mock(start=lambda: target(*args))
                gui_run(_DiagScreen(), gui_app)
            assert gui_app.connection_details.call_count == 1
            gui_dump = json.dumps(gui_views, ensure_ascii=False)
            for forbidden in ("diag_secret_999", "abc_xyz", "stop_diag_secret_555", "stop_diag_secret_666", "secret-dns-host"):
                assert forbidden not in gui_dump, (exp_cat, gui_dump)
            assert "接続診断失敗" in gui_dump and exp_cat in gui_dump, (exp_cat, gui_dump)
    print("PASS #7 接続エラー6分類・OAuth/401部分文字列非誤分類・ローカル誤認防止・Wi-Fi非断定・一般/Stop秘密情報非保持（接続診断／同期結果）")


if __name__ == "__main__":
    main()
