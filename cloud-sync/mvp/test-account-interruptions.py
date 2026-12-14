"""認証処理を実プロセスで中断し、起動時の回収と有効な設定を確認する。"""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch

import account_settings as auth
from drive_sync import App, Stop

fixtures = runpy.run_path(str(Path(__file__).with_name("test-account-settings.py")))
write_credentials = fixtures["write_credentials"]
fake_fingerprint = fixtures["fake_fingerprint"]
fingerprint = fixtures["fingerprint"]
CRASH = 78
CASES = {
    "import": ("verify-before", "staged-after", "verify-after", "inbox-before", "inbox-after",
               "rename-before", "rename-after", "fsync-before", "fsync-after"),
    "revoke": ("staged-after", "verify-before", "verify-after", "inbox-before", "inbox-after",
               "rename-before", "rename-after", "fsync-before", "fsync-after"),
}


def application(directory):
    app = App.__new__(App)
    app.root, app.lab = directory / "google-drive-sync-production", None
    app.config = app.root / "rclone.conf"
    app.device = "test"
    app.profile = {"production_root_id": "dummy-folder"}
    app.scopes = [{"id": "scope-" + str(n)} for n in range(17)]
    return app


def prepare(directory, *, baselines=True):
    app = application(directory)
    app.root.mkdir(mode=0o700)
    (app.root / "profile.json").write_text(json.dumps(app.profile))
    before = write_credentials(app.config)
    inbox = app.root / auth.INBOX
    candidate = write_credentials(inbox, name="renewed", client="anotherclient")
    (directory / "untouched.rom").write_bytes(b"dummy game data")
    if baselines:
        for s in app.scopes:
            pair = app.root / app.device / s["id"]
            pair.mkdir(parents=True)
            (pair / "baseline.json").write_text(
                json.dumps({"files": {}, "drive": fingerprint("same", "dummy-folder")}))
    return app, before, candidate


def worker(directory, mode, target):
    app = application(directory)
    if mode == "hold":
        with auth.auth_transaction(app.root) as fd:
            stage = app.root / auth.STAGING
            stage.mkdir(mode=0o700)
            auth.private_write(stage / "transient.conf", b"dummy-private-value")
            snippet = (
                "import sys,time; from pathlib import Path; p=Path(sys.argv[1]); "
                "(p/'child-started').touch(); "
                "exec(\"while not (p/'release-child').exists():\\n time.sleep(0.05)\"); "
                "(p/'child-done').touch()")
            subprocess.Popen([sys.executable, "-c", snippet, str(directory)], pass_fds=(fd,),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            os._exit(CRASH)

    def hit(point):
        if point == target:
            os._exit(CRASH)

    verify, write, unlink, replace, fsync = (
        auth.verify, auth.private_write, Path.unlink, Path.replace, auth.flush_directory)
    renamed = False

    def inspect(*args, **kwargs):
        hit("verify-before")
        result = verify(*args, **kwargs)
        hit("verify-after")
        return result

    def stage(path, data):
        write(path, data)
        if path.name == "rclone.conf":
            hit("staged-after")

    def remove(path, *args, **kwargs):
        if path == app.root / auth.INBOX:
            hit("inbox-before")
        result = unlink(path, *args, **kwargs)
        if path == app.root / auth.INBOX:
            hit("inbox-after")
        return result

    def move(path, dest):
        nonlocal renamed
        live_auth = dest == app.config or path == app.config
        if live_auth:
            hit("rename-before")
        result = replace(path, dest)
        if live_auth:
            renamed = True
            hit("rename-after")
        return result

    def flush(path):
        if renamed and path == app.root:
            hit("fsync-before")
        fsync(path)
        if renamed and path == app.root:
            hit("fsync-after")

    with patch.object(App, "drive_fingerprint", fake_fingerprint):
        approved = auth.import_settings(app) if mode == "import" else None
        with patch.object(auth, "verify", inspect), patch.object(auth, "private_write", stage), \
             patch.object(Path, "unlink", remove), patch.object(Path, "replace", move), \
             patch.object(auth, "flush_directory", flush):
            if mode == "import":
                auth.import_settings(app, approved)
            else:
                auth.disconnect(app)
    raise AssertionError("異常注入位置に到達しませんでした")


def checkpoint_test(directory, mode, checkpoint):
    # 認証解除の直前検証も通すため、解除の検証境界では同期履歴なしの設定を使う。
    app, old, new = prepare(directory, baselines=mode == "import" or checkpoint not in
                            {"verify-before", "staged-after", "verify-after"})
    expected_state = {f: f.read_bytes() for f in (app.root / app.device).rglob("baseline.json")}
    result = subprocess.run([sys.executable, __file__, str(directory), mode, checkpoint],
                            check=False, timeout=20)
    assert result.returncode == CRASH, (mode, checkpoint, result.returncode)
    assert (app.root / auth.STAGING).is_dir() and (app.root / "sync.lock").exists()
    auth.recover_on_startup(app.root)
    assert not (app.root / auth.STAGING).exists() and not (app.root / "sync.lock").exists()
    switched = checkpoint in ("rename-after", "fsync-before", "fsync-after")
    if mode == "revoke" and switched:
        assert not app.config.exists()
        assert json.loads((app.root / auth.IDENTITY).read_text()) == fingerprint("same", "dummy-folder")
    else:
        assert auth.credential_bytes(app.config) == (new if switched else old)
    assert (app.root / auth.INBOX).exists() == (checkpoint in
                                               ("verify-before", "staged-after", "verify-after", "inbox-before"))
    assert all(f.read_bytes() == original for f, original in expected_state.items())
    assert (directory / "untouched.rom").read_bytes() == b"dummy game data"
    print(f"PASS {mode} {checkpoint}", flush=True)


def wait_for(path):
    deadline = monotonic() + 5
    while not path.exists() and monotonic() < deadline:
        sleep(0.05)
    assert path.exists()


def guard_test(directory):
    app, old, _ = prepare(directory)
    stage = app.root / auth.STAGING
    lock = app.root / "sync.lock"
    # 親が強制終了しても rclone 相当の子が持つ FD が生きている間は回収しない。
    result = subprocess.run([sys.executable, __file__, str(directory), "hold", "unused"],
                            check=False, timeout=20)
    assert result.returncode == CRASH
    try:
        wait_for(directory / "child-started")
        auth.recover_on_startup(app.root)
        assert stage.is_dir() and lock.is_file()
    finally:
        (directory / "release-child").touch()
    wait_for(directory / "child-done")
    deadline = monotonic() + 5
    while stage.exists() and monotonic() < deadline:
        auth.recover_on_startup(app.root)
        sleep(0.05)
    assert not stage.exists() and not lock.exists()

    stage.mkdir(mode=0o700)
    lock.write_text("another synchronization process")
    auth.recover_on_startup(app.root)
    assert stage.is_dir() and lock.read_text() == "another synchronization process"
    lock.unlink()
    stage.rmdir()

    outside = directory / "outside"
    outside.mkdir()
    (outside / "keep").write_text("outside")
    for bad_stage in ("symlink", "permission"):
        if bad_stage == "symlink":
            stage.symlink_to(outside, target_is_directory=True)
        else:
            stage.mkdir(mode=0o755)
        try:
            auth.recover_on_startup(app.root)
        except Stop:
            pass
        else:
            raise AssertionError("安全でない一時領域を回収しました")
        assert not lock.exists() and (outside / "keep").read_text() == "outside"
        if bad_stage == "symlink":
            stage.unlink()
        else:
            stage.rmdir()
    stage.mkdir(mode=0o700)
    (stage / "child-link").symlink_to(outside, target_is_directory=True)
    auth.recover_on_startup(app.root)
    assert not stage.exists() and (outside / "keep").read_text() == "outside"
    assert auth.credential_bytes(app.config) == old
    print("PASS 子プロセスの排他、同期中の回収抑止、リンク・権限と回収範囲", flush=True)


def main():
    if len(sys.argv) > 1:
        worker(Path(sys.argv[1]), *sys.argv[2:])
        return
    if os.name != "posix":
        raise SystemExit("POSIX の実プロセスとファイルシステムで実行してください")
    os.umask(0o022)
    for mode, checkpoints in CASES.items():
        for checkpoint in checkpoints:
            with TemporaryDirectory(prefix="gds-auth-crash-") as temp:
                checkpoint_test(Path(temp), mode, checkpoint)
    with TemporaryDirectory(prefix="gds-auth-guard-") as temp:
        guard_test(Path(temp))


if __name__ == "__main__":
    main()
