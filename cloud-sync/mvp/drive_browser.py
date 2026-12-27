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
    excluded_only: bool = False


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
        require(isinstance(info, dict), "マイドライブを確認できません")
        account, root_id = info.get("permissionId"), info.get("rootFolderId")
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
        require(isinstance(result, dict) and not result.get("incompleteSearch"), "一覧が不完全です。一覧を再取得してください")
        require("files" in result and isinstance(result["files"], list), "一覧を確認できません")
        files = result["files"]
        items = {}
        file_items = {}
        seen_ids = set()
        for item in files:
            require(isinstance(item, dict), "一覧の項目形式を確認できません")
            item_id = item.get("id")
            require(valid_id(item_id), "一覧の項目 ID が不正です")
            require(item_id not in seen_ids, "一覧に重複した項目 ID が含まれています")
            seen_ids.add(item_id)
            name = item.get("name")
            mime = item.get("mimeType")
            trashed = item.get("trashed")
            parents = item.get("parents")
            drive_id = item.get("driveId")
            require(isinstance(name, str) and bool(name), "一覧の項目名が不正です")
            require(isinstance(mime, str) and bool(mime), "一覧の種別情報が不正です")
            require(isinstance(trashed, bool), "一覧の削除状態が不正です")
            require(isinstance(parents, list) and all(valid_id(p) for p in parents), "一覧の親フォルダー情報が不正です")
            require(drive_id is None or isinstance(drive_id, str), "一覧のドライブ識別子が不正です")
            if trashed or mime == SHORTCUT_MIME or drive_id not in (None, "") or parents != [current] or item_id == root_id:
                continue
            if mime == FOLDER_MIME:
                items[item_id] = Folder(item_id, name)
            else:
                if "size" in item and item["size"] is not None:
                    parsed_size = _parse_file_size(item["size"])
                    require(parsed_size is not None, "ファイルサイズの形式が不正です")
                else:
                    parsed_size = None
                if "modifiedTime" in item and item["modifiedTime"] is not None:
                    mod = item["modifiedTime"]
                    require(isinstance(mod, str) and bool(mod), "更新日時の形式が不正です")
                else:
                    mod = ""
                file_items[item_id] = DriveFile(
                    id=item_id, name=name, mime_type=mime, size=parsed_size, modified_time=mod,
                )
        next_token = result.get("nextPageToken")
        require(next_token is None or (isinstance(next_token, str) and bool(next_token)
                                        and next_token != page_token),
                "次のページを確認できません。一覧を再取得してください")
        excluded_only = bool(files) and not items and not file_items
        return FolderPage(
            current_identity, trail, tuple(items.values()), next_token, tuple(file_items.values()), excluded_only,
        )
