"""架空の rclone 設定と接続応答で認証変更の境界を試験する。"""
from contextlib import contextmanager, nullcontext
import configparser
import hashlib
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest.mock import patch

from account_settings import IDENTITY, INBOX, STAGING, credential_bytes, disconnect, import_settings
from drive_sync import App, Stop, durable, read
from local_bisync import exclusive


@contextmanager
def simulate_auth_transaction(root):
    with exclusive(root):
        yield None


def write_credentials(path, name="same", folder="dummy-folder", client="dummyclient", malformed=False):
    config = configparser.ConfigParser()
    config["drive"] = {"type": "drive", "scope": "drive", "root_folder_id": folder,
                       "client_id": f"123456789-{client}.apps.googleusercontent.com",
                       "client_secret": "dummy-never-display",
                       "token": "INVALID" if malformed else json.dumps(
                           {"access_token": name, "refresh_token": "dummy-never-display"})}
    with path.open("w", encoding="utf-8") as stream:
        config.write(stream)
    path.chmod(0o600)
    return path.read_bytes()


def fingerprint(account, folder):
    return hashlib.sha256(json.dumps([account, folder]).encode()).hexdigest()


def fake_fingerprint(app, **kwargs):
    values = app.authenticate()
    token = json.loads(values["token"])["access_token"]
    if token == "unreachable":
        raise Stop("Drive の接続先を確認できません")
    return fingerprint("other" if token == "other" else "same", values["root_folder_id"])


def rejected(action, explanation):
    try:
        action()
    except Stop as error:
        assert explanation in str(error), str(error)
        assert "dummy-never-display" not in str(error)
    else:
        raise AssertionError("認証変更を停止しませんでした")


def main():
    with TemporaryDirectory() as path:
        temp = Path(path)
        root = temp / "google-drive-sync-production"
        root.mkdir(mode=0o700)
        app = App.__new__(App)
        app.root, app.lab, app.config = root, None, root / "rclone.conf"
        app.device = "test"
        app.profile = {"production_root_id": "dummy-folder"}
        durable(root / "profile.json", app.profile)
        app.scopes = [{"id": "roms-ps1"}]
        scope = root / app.device / "roms-ps1"
        scope.mkdir(parents=True)
        baseline = scope / "baseline.json"
        state = {"files": {"example.cue": [1, "fake-hash"]}, "drive": fingerprint("same", "dummy-folder")}
        durable(baseline, state)
        original = write_credentials(app.config)
        inbox = root / INBOX
        owner_override = patch("os.geteuid", return_value=app.config.stat().st_uid, create=True)
        # Windows のファイルモード表現は異なる。POSIX 側では実際の所有者・権限・リンクを検査する。
        reader_override = patch("account_settings.credential_bytes", side_effect=lambda p: p.read_bytes()) \
            if os.name != "posix" else nullcontext()
        mode_override = patch("drive_sync.assert_plain", side_effect=lambda p: type(
            "PrivateStatus", (), {"st_mode": 0o100600, "st_uid": p.stat().st_uid})()) \
            if os.name != "posix" else nullcontext()
        auth_override = patch("account_settings.auth_transaction", simulate_auth_transaction) \
            if os.name != "posix" else nullcontext()
        cleanup_override = patch("account_settings.clear_staging",
                                 side_effect=lambda p: shutil.rmtree(p / STAGING, ignore_errors=True)) \
            if os.name != "posix" else nullcontext()
        with owner_override, reader_override, mode_override, auth_override, cleanup_override, \
             patch.object(App, "drive_fingerprint", fake_fingerprint):
            if os.name == "posix":
                inbox.write_bytes(b"auth")
                inbox.chmod(0o644)
                rejected(lambda: credential_bytes(inbox), "600")
                inbox.unlink()
                inbox.symlink_to(app.config)
                rejected(lambda: credential_bytes(inbox), "配置・権限")
                inbox.unlink()
            for opts, reason in (
                    ({"name": "other"}, "アカウント"),
                    ({"folder": "different-folder"}, "専用ルート ID"),
                    ({"malformed": True}, "トークンの形式"),
                    ({"name": "unreachable"}, "接続先を確認"),
            ):
                write_credentials(inbox, **opts)
                rejected(lambda: import_settings(app), reason)
                assert app.config.read_bytes() == original and read(baseline) == state
            inbox.write_text("dummy-never-display")
            inbox.chmod(0o600)
            rejected(lambda: import_settings(app), "設定の形式")
            assert app.config.read_bytes() == original

            renewed = write_credentials(inbox, name="renewed")
            ticket = import_settings(app)
            assert app.config.read_bytes() == original and inbox.exists()
            write_credentials(inbox, client="changed-after-preview")
            rejected(lambda: import_settings(app, ticket), "承認後")
            assert app.config.read_bytes() == original
            inbox.write_bytes(renewed)
            ticket = import_settings(app)
            with patch.object(Path, "replace", side_effect=KeyboardInterrupt):
                try:
                    import_settings(app, ticket)
                except KeyboardInterrupt:
                    pass
                else:
                    raise AssertionError("中断を試行できませんでした")
            assert app.config.read_bytes() == original and not (root / "sync.lock").exists()
            stale = root / STAGING / "abandoned"
            stale.mkdir()
            (stale / "transient").write_text("dummy-never-display")
            write_credentials(inbox, name="renewed")
            import_settings(app, import_settings(app))
            assert app.config.read_bytes() == renewed and not inbox.exists() and not stale.exists()

            another_client = write_credentials(inbox, name="renewed", client="anotherclient")
            ticket = import_settings(app)
            def fail_after_replacement(directory):
                if directory == root and app.config.read_bytes() == another_client:
                    raise OSError("disk")
            with patch("account_settings.flush_directory", side_effect=fail_after_replacement):
                try:
                    import_settings(app, ticket)
                except OSError:
                    pass
                else:
                    raise AssertionError("保存の失敗を試行できませんでした")
            assert app.config.read_bytes() == renewed
            write_credentials(inbox, name="renewed", client="anotherclient")
            import_settings(app, import_settings(app))
            assert app.config.read_bytes() == another_client and not inbox.exists()
            for marker in ("pickles-received.json", "delete-edit.json", "pickles-apply.json"):
                (scope / marker).touch()
                rejected(lambda: disconnect(app), "未解決")
                (scope / marker).unlink()
            state_with_conflict = state | {"files": {"foo.cue.gds-conflict1": [1, "fake-hash"]}}
            durable(baseline, state_with_conflict)
            write_credentials(inbox)
            rejected(lambda: import_settings(app), "未解決")
            assert app.config.read_bytes() == another_client
            durable(baseline, state)

            disconnect(app)
            assert not app.config.exists() and not inbox.exists() and read(baseline) == state
            assert read(root / IDENTITY) == state["drive"]
            write_credentials(inbox, name="other")
            rejected(lambda: import_settings(app), "アカウント")
            restored = write_credentials(inbox, name="renewed")
            import_settings(app, import_settings(app))
            assert app.config.read_bytes() == restored and read(baseline) == state
            assert not inbox.exists() and not (root / "sync.lock").exists()
    print("PASS 取り込み・再認証・クライアント変更、誤接続拒否、失敗と中断、認証解除・再認証、状態保全")


if __name__ == "__main__":
    main()
