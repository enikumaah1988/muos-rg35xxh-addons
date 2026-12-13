"""Google Drive Sync の手動同期。rclone が転送と退避を担当する。"""
import argparse
import configparser
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import unicodedata
import uuid

from local_bisync import assert_plain, exclusive, plain_chain, safe_slug

MARKER = "RCLONE_TEST"
CATEGORIES = {
    "roms": ("roms",),
    "bios": ("muos/bios",),
    "saves": ("muos/save/file", "muos/pickles/sram"),
    "states": ("muos/save/state", "muos/pickles/state"),
    "artwork": ("muos/info/catalogue",),
    "metadata": ("muos/info/catalogue", "muos/info/name"),
    "configs": ("muos/info/config",),
}
EXTENSIONS = {
    "roms": "zip 7z nes sfc smc gb gbc gba md gen sms gg pce bin cue chd iso pbp nds n64 z64 v64 m3u",
    "bios": "bin rom bios img pce dat fd zip",
    "saves": "srm sav eep fla sra mpk ram nv rtc mcr",
    "states": "state st0",
    "artwork": "png jpg jpeg webp svg gif mp4",
    "metadata": "txt json",
    "configs": "cfg opt rmp",
}
CONFLICT = re.compile(r"\.gds-conflict[0-9]+$")


class Stop(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise Stop(message)


def durable(path, value):
    temp = path.with_name(path.name + ".tmp")
    with temp.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    temp.replace(path)
    flush_directory(path.parent)


def flush_directory(path):
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def read(path):
    assert_plain(path)
    return json.loads(path.read_text(encoding="utf-8"))


def validate_name(name):
    path = PurePosixPath(name)
    require(path.parts and path.as_posix() == name and not path.is_absolute()
            and all(part not in (".", "..") and not part.endswith((".", " ")) for part in path.parts)
            and not any(c in '\\:*?"<>|' or ord(c) < 32 for c in name),
            "端点に扱えない名前があります")


def check_spelling(name, spellings):
    path = PurePosixPath(name)
    for part in (path, *path.parents):
        key = unicodedata.normalize("NFC", str(part)).casefold()
        require(spellings.setdefault(key, part) == part, "大文字・小文字または文字表記が衝突しています")


def digest(path, algorithm="sha256"):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, algorithm).hexdigest()


def has_overlap(paths):
    for index, path in enumerate(paths):
        for other in paths[:index]:
            if path == other or path in other.parents or other in path.parents:
                return True
    return False


def game_idle():
    # 外部エミュレータも含め、既存の mux アプリ専用起動境界を前提とする。
    launched = False
    pid = os.getppid()
    while pid > 1:
        status = Path(f"/proc/{pid}/status").read_text()
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        launched |= any(arg.endswith(b"/google-drive-sync/mux_launch.sh") for arg in argv[:2])
        pid = int(re.search(r"^PPid:\s+(\d+)", status, re.M)[1])
    require(launched, "muOS アプリメニューから起動してください")
    for comm in Path("/proc").glob("[0-9]*/comm"):
        try:
            name = comm.read_text().strip().lower()
        except FileNotFoundError:
            continue
        require(not re.search(r"retroarch|pickles|drastic|ppsspp|scummvm|flycast|mupen|mgba|portmaster",
                              name), "ゲームを終了してから同期してください")


class App:
    def __init__(self, root, *, lab=None, guard=game_idle):
        plain_chain(Path(root.anchor), root)
        self.root, self.lab, self.guard = root, lab, guard
        if lab is None:
            require(os.name == "posix" and root.stat().st_mode & 0o077 == 0,
                    "管理フォルダーの権限を 700 にしてください")
        self.profile = read(root / "profile.json")
        require(self.profile["model"] == "rg35xxh", "端末機種が一致しません")
        self.device = safe_slug(self.profile["device"])
        self.scopes = self.profile["scopes"]
        self.rc = Path(self.profile["rclone"])
        require(self.rc.is_absolute() and self.rc.is_file(), "rclone を確認してください")
        self.config = root / "rclone.conf"
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("RCLONE_")}
        ids, locals_, remotes = [], [], []
        for scope in self.scopes:
            ids.append(safe_slug(scope["id"]))
            require(type(scope["enabled"]) is bool, "有効状態が不正です")
            local, remote = self.endpoints(scope)
            locals_.append(PurePosixPath(str(local).casefold()))
            remotes.append(PurePosixPath(scope["remote"].casefold()))
        require(len(ids) == len(set(ids)) and not has_overlap(locals_) and not has_overlap(remotes),
                "同期対象の範囲が重複しています")

    def endpoints(self, scope):
        parts = PurePosixPath(scope["remote"]).parts
        validate_name(scope["remote"])
        require(len(parts) >= 2 and parts[0] == "Gaming" and parts[1] in CATEGORIES
                and (parts[1] == "bios" or len(parts) >= 3), "Drive 側の対応付けが不正です")
        for part in parts[2:]:
            safe_slug(part)
        category = parts[1]
        local = Path(scope["local"])
        if self.lab is None:
            folded = PurePosixPath(local.as_posix().casefold())
            require(local.is_absolute() and ".." not in local.parts and
                    any(folded.is_relative_to(PurePosixPath(mount) / prefix) and
                        (folded != PurePosixPath(mount) / prefix or category == "bios")
                        for mount in ("/mnt/mmc", "/mnt/sdcard") for prefix in CATEGORIES[category]),
                    "端末側の対応付けが不正です")
        else:
            require(local.is_absolute() and local.is_relative_to(self.lab / "local"),
                    "試験用の端点が不正です")
        require(not has_overlap([PurePosixPath(str(local)), PurePosixPath(str(self.root))]),
                "同期範囲に管理フォルダーが含まれています")
        if category in ("configs", "metadata"):
            require(isinstance(scope.get("files"), list) and bool(scope["files"]),
                    "メタデータ・個別設定はファイルを明示してください")
            for name in scope["files"]:
                validate_name(name)
                require(not any(c in name for c in "[]{}") and
                        Path(name).suffix.lstrip(".") in EXTENSIONS[category].split() and
                        not re.search(r"(^|/)(retroarch\.cfg|config\.json|core\.json)$", name, re.I),
                        "個別ファイルの指定が不正です")
        return local, "drive:" + scope["remote"] if self.lab is None else str(self.lab / "remote" / scope["remote"])

    def authenticate(self):
        status = assert_plain(self.config)
        require(stat.S_ISREG(status.st_mode), "rclone 設定が不正です")
        if self.lab is not None:
            require(status.st_size == 0, "試験用 rclone 設定は空にしてください")
            return
        require(status.st_mode & 0o077 == 0 and status.st_uid == os.geteuid(),
                "認証ファイルの所有者と権限 600 を確認してください")
        config = configparser.ConfigParser(interpolation=None)
        config.read(self.config, encoding="utf-8")
        keys = {"type", "scope", "client_id", "client_secret", "token"}
        require(config.sections() == ["drive"] and not config.defaults()
                and keys <= config["drive"].keys() <= keys | {"root_folder_id"}
                and config["drive"]["type"] == "drive" and config["drive"]["scope"] == "drive"
                and all(config["drive"][key] for key in keys), "利用者自身の Drive 認証を設定してください")

    def call(self, *args, output=False, missing=False, timeout=60):
        result = subprocess.run([str(self.rc), "--config", str(self.config), "--cache-dir",
                                 str(self.root / "cache"), "--low-level-retries", "2", "--retries", "1",
                                 "--contimeout", "10s", "--timeout", "30s", "--log-level", "ERROR",
                                 *map(str, args)], env=self.env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE if output else subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=timeout)
        if missing and result.returncode == 3:
            return None
        require(result.returncode == 0, f"rclone が停止しました（終了コード {result.returncode}）")
        return result.stdout

    def connect(self):
        with exclusive(self.root):
            self.authenticate()
            self.call("lsjson", "drive:" if self.lab is None else self.lab / "remote", "--max-depth", 1)

    def inventory(self, endpoint, filters=None, missing=False):
        options = ["--filter-from", filters] if filters is not None else []
        raw = self.call("lsjson", endpoint, "-R", "--hash", "--hash-type", "MD5",
                        *options, output=True, missing=missing, timeout=900)
        if raw is None:
            return None
        entries, spellings, result = set(), {}, {}
        for item in json.loads(raw):
            name = item["Path"]
            validate_name(name)
            require(name not in entries, "Drive に同名の項目があります")
            entries.add(name)
            check_spelling(name, spellings)
            if not item["IsDir"]:
                md5 = {key.lower(): value for key, value in item.get("Hashes", {}).items()}.get("md5")
                require(isinstance(md5, str) and re.fullmatch("[0-9a-f]{32}", md5)
                        and item["Size"] >= 0, "MD5 を確認できない項目があります")
                result[name] = [item["Size"], md5]
        require(not any(str(parent) in result for name in entries for parent in PurePosixPath(name).parents),
                "ファイルとフォルダーの名前が衝突しています")
        return result

    def filter_text(self, scope):
        category = PurePosixPath(scope["remote"]).parts[1]
        rules = ["+ /" + MARKER, "+ **.gds-conflict[0-9]*",
                 "- **/rclone.conf", "- **/retroarch.cfg", "- **/core.json", "- **/config.json",
                 "- **/.*", "- **/.*/**", "- **/cache/**", "- **/logs/**", "- **/log/**"]
        if category in ("configs", "metadata"):
            rules += ["+ /" + file for file in sorted(set(scope["files"]))]
        else:
            rules += ["+ **." + ext for ext in EXTENSIONS[category].split()]
            if category == "states":
                rules.append("+ **.state[0-9]*")
        return "\n".join([*rules, "- **", ""])

    def state_hashes(self, state):
        hashes = {}
        for file in state.iterdir():
            info = assert_plain(file)
            require(stat.S_ISREG(info.st_mode), "同期一覧が不正です")
            hashes[file.name] = digest(file)
        require(sum(name.endswith(".lst") for name in hashes) == 2, "同期一覧が不足しています")
        return hashes

    def sync(self, progress=lambda message: None):
        self.guard()
        with exclusive(self.root):
            current = App(self.root, lab=self.lab, guard=self.guard)
            current.authenticate()
            require(self.lab is not None or current.profile.get("device_verified") is True,
                    "実機確認が済むまで同期を停止しています")
            require(not (self.root / "pending.json").exists(), "前回の処理を確認してください（pending.json）")
            active = [scope for scope in current.scopes if scope["enabled"]]
            require(bool(active), "同期対象を選択してください")
            for index, scope in enumerate(active, 1):
                prefix = f"{index}/{len(active)} {scope['id']}"
                self.guard()
                current.sync_scope(scope, lambda stage: progress(f"{prefix}  {stage}"))

    def sync_scope(self, scope, progress):
        progress("同期前の照合中")
        local, remote = self.endpoints(scope)
        plain_chain(Path(local.anchor), local)
        def walk_error(error):
            raise error

        for base, dirs, files in os.walk(local, onerror=walk_error):
            for name in [*dirs, *files]:
                info = assert_plain(Path(base) / name)
                require(stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode), "通常ファイルのみ同期できます")
        run = uuid.uuid4().hex
        pair = self.root / self.device / scope["id"]
        pair.mkdir(parents=True, exist_ok=True)
        plain_chain(self.root, pair)
        state, filters, baseline = (pair / name for name in ("state", "filters.txt", "baseline.json"))
        state.mkdir(exist_ok=True)
        assert_plain(state)
        settings = self.filter_text(scope)
        if not filters.exists():
            require(not baseline.exists() and not any(state.iterdir()), "フィルターを確認してください")
            with filters.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(settings)
        assert_plain(filters)
        require(filters.read_text(encoding="utf-8") == settings, "対象が変わりました。旧状態を保全して確認してください")
        identity = [str(local), remote, local.stat().st_dev]
        initial = not baseline.exists()
        if initial:
            require(not any(state.iterdir()), "初回として扱えない同期状態です")
            old = {}
        else:
            saved = read(baseline)
            require(saved["identity"] == identity and saved["filters"] == settings
                    and saved["state"] == self.state_hashes(state),
                    "端点または同期状態が変わりました")
            old = saved["files"]
        left = self.inventory(local, filters)
        right = self.inventory(remote, filters, missing=initial)
        if right is None:
            right = {}
        spellings = {}
        names = left.keys() | right.keys() | old.keys()
        for name in names:
            check_spelling(name, spellings)
            require(not any(parent.as_posix() in names for parent in PurePosixPath(name).parents),
                    "端点間でファイルとフォルダー名が衝突しています")
        # 初回衝突と、削除と編集が競合する場合は両端を変更せずに停止する。
        if initial:
            conflicts = sorted(name for name in left.keys() & right.keys()
                               if name != MARKER and left[name] != right[name])
        else:
            conflicts = sorted(name for name, previous in old.items() if name != MARKER
                               and ((name not in left and name in right and right[name] != previous)
                                    or (name not in right and name in left and left[name] != previous)))
        backup_local = self.root / "backups" / run
        backup_remote = (f"drive:Google Drive Sync Backups/{self.device}/{run}" if self.lab is None
                         else str(self.lab / "remote-backups" / run))
        report = {"scope": scope["id"], "status": "停止", "conflicts": conflicts,
                  "local": str(local), "remote": remote,
                  "local_backup": str(backup_local), "drive_backup": backup_remote}
        report_path = self.root / "result.json"
        if conflicts:
            durable(report_path, report)
            raise Stop("競合を検出しました。同期結果で元の保全先を確認してください")
        marker = left.get(MARKER) or right.get(MARKER)
        if not initial:
            require(marker and left.get(MARKER) == right.get(MARKER) == old.get(MARKER),
                    "端点マーカーを確認できません")
        else:
            require(not (MARKER in left and MARKER in right) or left[MARKER] == right[MARKER],
                    "初回の端点マーカーが一致しません")
        local_need = sum(size for size, _ in right.values()) + 64 * 1024**2
        drive_need = sum(size for size, _ in left.values()) + 64 * 1024**2
        require(shutil.disk_usage(local).free >= local_need and
                shutil.disk_usage(self.root).free >= local_need, "端末の空き容量が不足しています")
        free = (json.loads(self.call("about", "drive:", "--json", output=True)).get("free")
                if self.lab is None else shutil.disk_usage(self.lab).free)
        require(isinstance(free, int) and free >= drive_need, "Drive の空き容量を確認できません")
        help_text = self.call("bisync", "--help", output=True)
        require(all(flag in help_text for flag in
                    (b"--check-access", b"--backup-dir1", b"--backup-dir2", b"--conflict-suffix",
                     b"--max-delete", b"--compare")), "rclone の必須オプションが不足しています")
        self.guard()
        pending = self.root / "pending.json"
        durable(pending, report)
        durable(report_path, report)
        if initial:
            if MARKER not in left:
                if MARKER in right:
                    self.call("copyto", remote + "/" + MARKER, local / MARKER, "--immutable")
                else:
                    with (local / MARKER).open("xb") as handle:
                        handle.write(uuid.uuid4().hex.encode("ascii"))
            if MARKER not in right:
                self.call("copyto", local / MARKER, remote + "/" + MARKER, "--immutable")
        command = ["bisync", local, remote, "--workdir", state, "--filters-file", filters,
                   "--check-access", "--max-delete", "20", "--compare", "size,checksum",
                   "--conflict-resolve", "none", "--conflict-loser", "num", "--conflict-suffix", "gds-conflict",
                   "--backup-dir1", backup_local, "--backup-dir2", backup_remote,
                   "--transfers", "1", "--checkers", "2"]
        if initial:
            command.extend(("--resync", "--immutable"))
        progress("双方向同期中")
        self.call(*command, timeout=7200)
        progress("同期結果の照合中")
        current = self.inventory(local, filters)
        require(current == self.inventory(remote, filters), "同期後の内容が一致しません")
        if initial:
            require({k: v for k, v in current.items() if k != MARKER} ==
                    {k: v for k, v in (left | right).items() if k != MARKER},
                    "初回の結果が事前一覧と一致しません")
        report["conflicts"] = sorted(name for name in current if CONFLICT.search(name))
        report["status"] = "競合あり" if report["conflicts"] else "成功"
        durable(baseline, {"identity": identity, "filters": settings,
                           "state": self.state_hashes(state), "files": current})
        durable(report_path, report)
        pending.unlink()
        flush_directory(self.root)
        if report["conflicts"]:
            raise Stop("競合版を両端に保全しました")

    def toggle(self, index):
        with exclusive(self.root):
            profile = read(self.root / "profile.json")
            profile["scopes"][index]["enabled"] = not profile["scopes"][index]["enabled"]
            durable(self.root / "profile.json", profile)
            self.profile, self.scopes = profile, profile["scopes"]


def message(error):
    if isinstance(error, Stop):
        return str(error)
    if isinstance(error, FileExistsError):
        return "別の処理が実行中か、前回の状態が残っています"
    if isinstance(error, subprocess.TimeoutExpired):
        return "処理がタイムアウトしました"
    return "設定・保存領域・同期状態を確認してください"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("action", choices=["sync", "connect", "result"])
    args = parser.parse_args()
    try:
        app = App(args.root.absolute())
        if args.action == "sync":
            app.sync(print)
        elif args.action == "connect":
            app.connect()
        else:
            print(json.dumps(read(app.root / "result.json"), ensure_ascii=False, indent=2))
    except (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        parser.exit(1, message(error) + "\n")


if __name__ == "__main__":
    main()
