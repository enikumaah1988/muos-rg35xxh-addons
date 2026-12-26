"""マイドライブ内のフォルダーとファイルを読み取り専用で参照する。"""
from dataclasses import dataclass
import re
from urllib.parse import quote, urlencode

from drive_sync import exclusive, require

FOLDER_MIME = "application/vnd.google-apps.folder"
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"
FOLDER_FIELDS = "id,name,mimeType,trashed,parents,driveId"
FILE_FIELDS = FOLDER_FIELDS + ",size,modifiedTime"


@dataclass(frozen=True)
class Folder:
    id: str
    name: str


@dataclass(frozen=True)
class DriveFile:
    id: str
    name: str
    mime_type: str = ""
    size: int | None = None
    modified_time: str = ""


@dataclass(frozen=True)
class FolderPage:
    identity: tuple[str, str]
    trail: tuple[Folder, ...]
    folders: tuple[Folder, ...]
    next_token: str | None
    files: tuple[DriveFile, ...] = ()


def valid_id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,256}", value) is not None


def visible_folder(entry):
    return (isinstance(entry, dict) and valid_id(entry.get("id")) and isinstance(entry.get("name"), str)
            and entry.get("mimeType") == FOLDER_MIME and entry.get("trashed") is False
            and entry.get("driveId") in (None, ""))


def visible_file(entry):
    return (isinstance(entry, dict) and valid_id(entry.get("id")) and isinstance(entry.get("name"), str)
            and isinstance(entry.get("mimeType"), str) and bool(entry.get("mimeType"))
            and entry.get("mimeType") not in (FOLDER_MIME, SHORTCUT_MIME)
            and entry.get("trashed") is False and entry.get("driveId") in (None, ""))


def _parse_file_size(value):
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def folder_trail(get, root_id, target, *, for_sync=False):
    require(valid_id(root_id), "マイドライブを確認できません")
    if for_sync:
        require(target != root_id, "マイドライブ直下は同期先にできません")
    trail = []
    visited = set()
    folder_id = target
    while folder_id != root_id:
        require(valid_id(folder_id) and folder_id not in visited and len(visited) < 20,
                "フォルダーの配置を確認できません")
        visited.add(folder_id)
        item = get("/drive/v3/files/" + quote(folder_id, safe="")
                   + "?" + urlencode({"fields": FOLDER_FIELDS + ",capabilities(canListChildren,canAddChildren,canRemoveChildren)", "supportsAllDrives": "false"}))
        require(visible_folder(item) and item["id"] == folder_id
                and isinstance(item.get("parents"), list) and len(item["parents"]) == 1,
                "マイドライブ内のフォルダーを参照できません")
        if for_sync and folder_id == target:
            capabilities = item.get("capabilities", {})
            require(isinstance(capabilities, dict) and all(capabilities.get(key) is True
                        for key in ("canListChildren", "canAddChildren", "canRemoveChildren")),
                    "同期に必要な一覧・作成・ゴミ箱の権限がありません")
        trail.append(Folder(folder_id, item["name"]))
        folder_id = item["parents"][0]
    return tuple(reversed(trail))


def folder_page(app, target=None, page_token=None, identity=None):
    require(app.lab is None, "ローカル試験ではマイドライブを参照できません")
    with exclusive(app.root), app.drive_metadata() as (get, _):
        info = get("/drive/v2/about?fields=permissionId,rootFolderId")
        account, root_id = info["permissionId"], info["rootFolderId"]
        require(isinstance(account, str) and bool(account) and valid_id(root_id),
                "マイドライブを確認できません")
        current_identity = account, root_id
        require(identity is None or identity == current_identity,
                "Googleアカウントが変わりました。マイドライブから開き直してください")
        current = root_id if target is None else target
        trail = folder_trail(get, root_id, current)
        query = {
            "q": f"'{current}' in parents and trashed = false and mimeType != '{SHORTCUT_MIME}'",
            "fields": f"nextPageToken,incompleteSearch,files({FILE_FIELDS})",
            "spaces": "drive", "corpora": "user", "supportsAllDrives": "false",
            "includeItemsFromAllDrives": "false", "orderBy": "folder,name_natural", "pageSize": "20",
        }
        if page_token is not None:
            query["pageToken"] = page_token
        result = get("/drive/v3/files?" + urlencode(query))
        require(not result.get("incompleteSearch"), "一覧が不完全です。一覧を再取得してください")
        items = {}
        file_items = {}
        files = result.get("files", [])
        require(isinstance(files, list), "一覧を確認できません")
        for item in files:
            if not (isinstance(item, dict) and item.get("parents") == [current] and item.get("id") != root_id):
                continue
            if visible_folder(item):
                items[item["id"]] = Folder(item["id"], item["name"])
            elif visible_file(item):
                mod = item.get("modifiedTime")
                file_items[item["id"]] = DriveFile(
                    id=item["id"],
                    name=item["name"],
                    mime_type=item["mimeType"],
                    size=_parse_file_size(item.get("size")),
                    modified_time=mod if isinstance(mod, str) else "",
                )
        next_token = result.get("nextPageToken")
        require(next_token is None or (isinstance(next_token, str) and bool(next_token)
                                        and next_token != page_token),
                "次のページを確認できません。一覧を再取得してください")
        return FolderPage(current_identity, trail, tuple(items.values()), next_token, tuple(file_items.values()))
