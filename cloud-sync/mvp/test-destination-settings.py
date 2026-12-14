"""架空の Drive フォルダーとローカル状態で、同期先変更の境界を検証する。"""
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

import account_settings
from destination_settings import destination_change
from drive_sync import App, Stop, endpoint_fingerprint, read
from local_bisync import exclusive

fixtures = runpy.run_path(str(Path(__file__).with_name("test-account-settings.py")))
write_credentials = fixtures["write_credentials"]
OLD, NEW, OTHER, TRIAL = "folder-old-0001", "folder-new-0001", "folder-other-01", "folder-trial-01"
IDENTITY = ("my-account", "my-drive")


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
             patch("destination_settings.temporary", side_effect=lambda app: TemporaryDirectory(dir=app.root)), \
             patch("destination_settings.credential_bytes", side_effect=lambda path: path.read_bytes()):
            yield
    return windows()


class Drive(App):
    def __init__(self, root):
        self.root, self.lab, self.device = root, None, "fixture-device"
        self.profile = read(root / "profile.json")
        self.scopes = self.profile["scopes"]
        self.config = root / "rclone.conf"
        self.folders = {}
        self.account = IDENTITY[0]
        for key, label in ((OLD, "同名"), (NEW, "同名"), (OTHER, "別フォルダー"), (TRIAL, "試験")):
            self.folders[key] = {"id": key, "name": label, "parents": [IDENTITY[1]], "trashed": False,
                                 "mimeType": "application/vnd.google-apps.folder",
                                 "capabilities": dict.fromkeys(
                                     ("canListChildren", "canAddChildren", "canRemoveChildren"), True)}

    @contextmanager
    def drive_metadata(self):
        yield self.get, {"root_folder_id": OLD}

    def get(self, url):
        path = urlsplit(url).path
        if path.endswith("/about"):
            return {"permissionId": self.account, "rootFolderId": IDENTITY[1]}
        key = path.rsplit("/", 1)[-1]
        if key not in self.folders:
            raise Stop("Drive の接続先を確認できません")
        response = self.folders[key]
        if response.get("unreachable"):
            raise Stop("Drive の接続先を確認できません")
        return response


def prepare(directory):
    root = directory / "google-drive-sync-production"
    root.mkdir(mode=0o700)
    profile = {"production_root_id": OLD, "device": "fixture-device",
               "scopes": [{"id": f"scope-{index}", "enabled": index % 2 == 0} for index in range(17)]}
    (root / "profile.json").write_text(json.dumps(profile))
    app = Drive(root)
    write_credentials(app.config, folder=OLD)
    for scope in app.scopes:
        pair = app.state_root / scope["id"]
        pair.mkdir(parents=True)
        (pair / "baseline.json").write_text(json.dumps(
            {"drive": endpoint_fingerprint(IDENTITY[0], OLD), "files": {}}))
    (directory / "sample.rom").write_bytes(b"untouched")
    return app


def reject(action, reason):
    try:
        action()
    except Stop as error:
        assert reason in str(error), str(error)
    else:
        raise AssertionError("不正な同期先変更を停止しませんでした")


def protection(app):
    baseline = app.state_root / "scope-0"
    raw_profile = (app.root / "profile.json").read_bytes()
    current = destination_change(app, OLD, IDENTITY)
    assert current.before == current.after
    destination_change(app, OLD, IDENTITY, current)
    assert (app.root / "profile.json").read_bytes() == raw_profile
    for held in ("delete-edit.json", "pickles-received.json", "pickles-apply.json"):
        marker = baseline / held
        marker.touch()
        reject(lambda: destination_change(app, NEW, IDENTITY), "未解決")
        marker.unlink()
    (app.root / "pending.json").touch()
    reject(lambda: destination_change(app, NEW, IDENTITY), "未完了")
    (app.root / "pending.json").unlink()

    candidate = app.folders[NEW]
    for key, invalid, reason in (
            ("capabilities", {}, "権限"),
            ("trashed", True, "マイドライブ内"),
            ("mimeType", "application/vnd.google-apps.shortcut", "マイドライブ内"),
            ("driveId", "shared", "マイドライブ内"),
            ("unreachable", True, "接続先"),
            ("parents", [OLD], "親子関係")):
        original = candidate.get(key)
        candidate[key] = invalid
        reject(lambda: destination_change(app, NEW, IDENTITY), reason)
        if original is None:
            candidate.pop(key)
        else:
            candidate[key] = original

    old = app.folders[OLD]
    old["parents"] = [NEW]
    reject(lambda: destination_change(app, NEW, IDENTITY), "親子関係")
    old["parents"] = [IDENTITY[1]]
    reject(lambda: destination_change(app, IDENTITY[1], IDENTITY), "専用フォルダー")
    reject(lambda: destination_change(app, "missing-folder", IDENTITY), "接続先")
    app.account = "another-account"
    reject(lambda: destination_change(app, NEW, IDENTITY), "アカウント")
    app.account = IDENTITY[0]

    trial = app.root.with_name("google-drive-sync")
    trial.mkdir(mode=0o700)
    write_credentials(trial / "rclone.conf", folder=NEW)
    reject(lambda: destination_change(app, NEW, IDENTITY), "包含")
    write_credentials(trial / "rclone.conf", folder=TRIAL)
    app.folders[TRIAL]["parents"] = [NEW]
    reject(lambda: destination_change(app, NEW, IDENTITY), "包含")
    app.folders[TRIAL]["parents"] = [IDENTITY[1]]
    candidate["parents"] = [TRIAL]
    reject(lambda: destination_change(app, NEW, IDENTITY), "包含")
    candidate["parents"] = [IDENTITY[1]]
    assert (app.root / "profile.json").read_bytes() == raw_profile


def successful(app):
    config = app.config.read_bytes()
    scopes = app.scopes
    original = app.state_root
    prior = {p: p.read_bytes() for p in original.rglob("baseline.json")}
    ticket = destination_change(app, NEW, IDENTITY)
    assert ticket.current[-1].name == ticket.selected[-1].name
    app.folders[NEW]["parents"] = [OTHER]
    reject(lambda: destination_change(app, NEW, IDENTITY, ticket), "承認後")
    app.folders[NEW]["name"] = "改名したフォルダー"
    ticket = destination_change(app, NEW, IDENTITY)
    assert [folder.id for folder in ticket.selected] == [OTHER, NEW]
    destination_change(app, NEW, IDENTITY, ticket)
    assert app.profile["scopes"] == scopes and app.config.read_bytes() == config
    assert app.state_root != original and not app.state_root.exists()
    assert all(p.read_bytes() == data for p, data in prior.items())
    reject(lambda: destination_change(app, OLD, IDENTITY), "以前の接続先")
    app.folders[NEW]["name"] = "移動後も同じID"
    app.folders[NEW]["parents"] = [IDENTITY[1]]
    current = destination_change(app, NEW, IDENTITY)
    profile = app.profile.copy()
    destination_change(app, NEW, IDENTITY, current)
    assert app.profile == profile
    # すべてのrclone呼び出しは現行プロファイルのIDで制限する。
    app.rc, app.env = Path("rclone"), {}
    with patch("drive_sync.subprocess.run", return_value=Mock(returncode=0, stdout=b"")) as runner:
        app.call("lsjson", "drive:roms/ps1")
    argv = runner.call_args.args[0]
    assert argv[argv.index("--drive-root-folder-id") + 1] == NEW


def worker(root, when):
    app = Drive(root)
    ticket = destination_change(app, NEW, IDENTITY)
    original = Path.replace

    def interrupt(source, target):
        if target != app.root / "profile.json":
            return original(source, target)
        if when == "after":
            original(source, target)
        os._exit(75)

    with patch.object(Path, "replace", interrupt):
        destination_change(app, NEW, IDENTITY, ticket)


def crash_test(directory, when):
    app = prepare(directory)
    before = app.profile
    original = app.config.read_bytes()
    baselines = {p: p.read_bytes() for p in app.state_root.rglob("baseline.json")}
    child = subprocess.run([sys.executable, __file__, str(app.root), when], timeout=20)
    assert child.returncode == 75
    if os.name == "posix":
        account_settings.recover_on_startup(app.root)
        assert not (app.root / account_settings.STAGING).exists()
        assert not (app.root / "sync.lock").exists()
    active = Drive(app.root)
    if when == "before":
        assert active.profile == before
    else:
        assert active.profile["production_root_id"] == NEW
        assert active.profile["scopes"] == before["scopes"]
        assert active.profile["state_partition"] == endpoint_fingerprint(IDENTITY[0], NEW)
        assert not active.state_root.exists()
    assert active.config.read_bytes() == original
    assert all(p.read_bytes() == value for p, value in baselines.items())
    assert (directory / "sample.rom").read_bytes() == b"untouched"


def main():
    with environment():
        if len(sys.argv) > 1:
            worker(Path(sys.argv[1]), sys.argv[2])
            return
        with TemporaryDirectory() as path:
            app = prepare(Path(path))
            protection(app)
            successful(app)
        for when in ("before", "after"):
            with TemporaryDirectory() as path:
                crash_test(Path(path), when)
    print("PASS 同期先変更・再選択・改名移動・権限/重複/親子/競合の拒否・17範囲の状態分離・強制終了")


if __name__ == "__main__":
    main()
