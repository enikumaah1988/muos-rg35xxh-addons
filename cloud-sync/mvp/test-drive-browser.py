"""Drive API を模擬してファイルブラウザ（フォルダ・ファイル両表示）と安全契約を確認する。"""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from drive_browser import FOLDER_MIME, SHORTCUT_MIME, DriveFile, Folder, FolderPage, folder_page, folder_trail
from drive_gui import run
from drive_sync import Stop


def entry(folder_id, name, parent, **changes):
    return {"id": folder_id, "name": name, "parents": [parent], "mimeType": FOLDER_MIME,
            "trashed": False} | changes


def file_entry(file_id, name, parent, mime="application/octet-stream", size="1024", **changes):
    item = {"id": file_id, "name": name, "parents": [parent], "mimeType": mime,
            "trashed": False, "modifiedTime": "2026-12-26T12:00:00Z"}
    if size is not None:
        item["size"] = size
    return item | changes


class FakeDrive:
    lab = None

    def __init__(self, root):
        self.root = root
        self.account = "fixture-account"
        self.elements = {
            "same-00000001": entry("same-00000001", "同名", "my-drive"),
            "same-00000002": entry("same-00000002", "同名", "my-drive"),
            "moved-parent": entry("moved-parent", "移動先", "my-drive"),
            "leaf": entry("leaf", "子フォルダー", "same-00000001"),
            "rom-a": file_entry("rom-00000001", "Alpha.gba", "my-drive", size="4194304"),
            "dup-f1": file_entry("dupfile-0001", "pickles.tar", "same-00000001", mime="application/x-tar", size="2048"),
            "dup-f2": file_entry("dupfile-0002", "pickles.tar", "same-00000001", mime="application/x-tar", size="4096"),
            "gdoc-1": file_entry("gdoc-000001", "メモ", "same-00000001",
                                 mime="application/vnd.google-apps.document", size=None),
        }
        self.calls = []

    @contextmanager
    def drive_metadata(self):
        yield self.get, {}

    def get(self, url):
        self.calls.append(url)
        url = urlsplit(url)
        query = parse_qs(url.query)
        if url.path == "/drive/v2/about":
            return {"permissionId": self.account, "rootFolderId": "my-drive"}
        if url.path != "/drive/v3/files":
            item = self.elements.get(url.path.rsplit("/", 1)[-1])
            if item is None:
                raise Stop("Drive の接続先を確認できません")
            return item
        assert query["corpora"] == ["user"] and query["includeItemsFromAllDrives"] == ["false"]
        assert "trashed = false" in query["q"][0] and SHORTCUT_MIME in query["q"][0]
        assert query["orderBy"] == ["folder,name_natural"]
        parent = query["q"][0].split("'")[1]
        token = query.get("pageToken", [None])[0]
        if parent == "my-drive" and token is None:
            return {"files": [self.elements["same-00000001"],
                              self.elements["rom-a"],
                              entry("trashed", "ゴミ箱", parent, trashed=True),
                              entry("shortcut", "ショートカット", parent, mimeType=SHORTCUT_MIME),
                              entry("shared", "共有ドライブ", parent, driveId="shared-drive"),
                              file_entry("trashed-f", "deleted.srm", parent, trashed=True),
                              entry("unrelated", "別の親", "not-my-drive")],
                    "nextPageToken": "opaque +/token"}
        if parent == "my-drive" and token == "opaque +/token":
            return {"files": [self.elements["same-00000002"], self.elements["moved-parent"]]}
        if token == "expired":
            raise Stop("Drive の接続先を確認できません")
        return {"files": [item for item in self.elements.values() if item["parents"] == [parent]]}


def blocked(action):
    try:
        action()
    except Stop:
        return
    raise AssertionError("不正な一覧を取得しました")


def api_test(root):
    app = FakeDrive(root)
    original = root / "profile.json"
    original.write_bytes(b"fixture-profile")
    calls_before = len(app.calls)
    first = folder_page(app)
    assert len(app.calls) - calls_before == 2, "ルート参照の API 呼び出しは about + files 一覧の 2 回に限定"
    assert first.trail == () and [item.id for item in first.folders] == ["same-00000001"]
    assert [f.id for f in first.files] == ["rom-00000001"] and first.files[0].size == 4194304
    assert first.next_token == "opaque +/token"
    second = folder_page(app, page_token=first.next_token, identity=first.identity)
    assert second.folders[0].name == first.folders[0].name and second.folders[0].id != first.folders[0].id
    assert second.files == ()
    assert not any(item.id == first.identity[1] for item in first.folders + second.folders)
    child = folder_page(app, "same-00000001", identity=first.identity)
    assert child.trail == (Folder("same-00000001", "同名"),) and child.folders[0].id == "leaf"
    assert len(child.files) == 3 and child.files[0].name == child.files[1].name == "pickles.tar"
    assert child.files[0].id != child.files[1].id and child.files[2].size is None
    empty = folder_page(app, "leaf", identity=first.identity)
    assert empty.folders == () and empty.files == () and empty.next_token is None
    blocked(lambda: folder_trail(app.get, "my-drive", "rom-00000001", for_sync=True))
    app.elements["same-00000001"]["name"] = "改名したフォルダー"
    app.elements["same-00000001"]["parents"] = ["moved-parent"]
    moved = folder_page(app, "same-00000001", identity=first.identity)
    assert [item.name for item in moved.trail] == ["移動先", "改名したフォルダー"]
    blocked(lambda: folder_page(app, "missing", identity=first.identity))
    blocked(lambda: folder_page(app, page_token="expired", identity=first.identity))
    app.elements["moved-parent"]["parents"] = ["same-00000001"]
    blocked(lambda: folder_page(app, "same-00000001", identity=first.identity))
    app.account = "other"
    blocked(lambda: folder_page(app, identity=first.identity))
    assert original.read_bytes() == b"fixture-profile" and not (root / "sync.lock").exists()
    print("PASS ページング・フォルダ/ファイル両表示・同名ID・空フォルダ・ファイル同期先拒否・読み取り専用")


def gui_test(root):
    gui_root = root / "google-drive-sync-production"
    gui_root.mkdir(exist_ok=True)
    (gui_root / "profile.json").write_text("{}", encoding="utf-8")
    app = SimpleNamespace(root=gui_root, lab=None, scopes=[], profile={})
    ident = ("fixture", "my-drive")
    f_dup1 = DriveFile("file-id-00001", "pickles.tar", "application/x-tar", 2048, "2026-12-26T10:00:00Z")
    f_dup2 = DriveFile("file-id-00002", "pickles.tar", "application/x-tar", 4096, "2026-12-26T11:00:00Z")
    first = FolderPage(ident, (), (Folder("folder-id-1", "同名"),), "next", (f_dup1, f_dup2))
    second = FolderPage(ident, (), (Folder("folder-id-2", "同名"),), None, ())
    child = FolderPage(ident, (Folder("folder-id-2", "同名"),), (), None, ())
    replies = [first, Stop("通信エラー"), second, child, first]
    views = []
    class _RecScreen:
        def __init__(self):
            self.api = Mock()
            self.api.SDL_PollEvent.side_effect = [True, False] * 50
        def draw_view(self, view):
            views.append(view)
    screen = _RecScreen()
    controls = (
        "down", "right", "accept", "down", "down", "accept", "accept",  # 管理・設定 -> Google Drive -> ファイルブラウザ
        "down", "accept", "back",                                       # ファイル行 -> file-details -> 戻る（フォーカス保持）
        "down", "down", "accept",                                       # 次のページ -> 通信エラー（focus=0へ）
        "down", "down", "down", "accept",                               # 次のページを再試行
        "accept",                                                       # 空の子フォルダーを開く
        "back", "back", "back", "back", "back",                         # 親・Google Drive・管理・終了へ戻る
    )
    with patch("drive_browser.folder_page", side_effect=replies) as pages, \
         patch("drive_gui.Thread") as thread, patch("drive_gui.sleep"), \
         patch("drive_gui.command", side_effect=controls):
        thread.side_effect = lambda target, args: Mock(start=lambda: target(*args))
        run(screen, app)
    assert [call.args[1:3] for call in pages.call_args_list] == [
        (None, None), (None, "next"), (None, "next"), ("folder-id-2", None), (None, None)]
    assert any(v.get("hint") == "通信エラー" for v in views)
    assert any(v.get("title") == "ファイルの詳細" for v in views)
    file_det_v = next(v for v in views if v.get("title") == "ファイルの詳細")
    assert file_det_v["buttons"] == [], "ファイル詳細に同期先選択や変更ボタンを出してはいけません"
    fb_views = [v for v in views if "ファイル参照" in str(v.get("title", "")) or "マイドライブ /" in str(v.get("title", ""))]
    assert any("同名" in r and v.get("row_icons") and v["row_icons"][0] == "folder" for v in fb_views for r in v.get("rows", [])[:1])
    assert any("[id-00001] pickles.tar" in r and "file" in (v.get("row_icons") or []) for v in fb_views for r in v.get("rows", []))
    assert any("このフォルダは空です" in r for v in fb_views for r in v.get("rows", []))
    assert any("マイドライブ / 同名" in str(v.get("title", "")) for v in fb_views)
    print("PASS フォルダ/ファイル識別・詳細表示・空フォルダ・同期先非選択・フォーカス保持（SDL 模擬）")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        root = Path(temp)
        api_test(root)
        gui_test(root)
