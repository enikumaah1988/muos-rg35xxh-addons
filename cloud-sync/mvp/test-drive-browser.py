"""Drive API を模擬してフォルダー参照とGUIの復帰を確認する。"""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from drive_browser import FOLDER_MIME, Folder, FolderPage, folder_page
from drive_gui import run
from drive_sync import Stop


def entry(folder_id, name, parent, **changes):
    return {"id": folder_id, "name": name, "parents": [parent], "mimeType": FOLDER_MIME,
            "trashed": False} | changes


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
        assert "trashed = false" in query["q"][0] and FOLDER_MIME in query["q"][0]
        parent = query["q"][0].split("'")[1]
        token = query.get("pageToken", [None])[0]
        if parent == "my-drive" and token is None:
            return {"files": [self.elements["same-00000001"],
                              entry("trashed", "ゴミ箱", parent, trashed=True),
                              entry("shortcut", "ショートカット", parent,
                                    mimeType="application/vnd.google-apps.shortcut"),
                              entry("shared", "共有ドライブ", parent, driveId="shared-drive"),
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
    first = folder_page(app)
    assert first.trail == () and [item.id for item in first.folders] == ["same-00000001"]
    assert first.next_token == "opaque +/token"
    second = folder_page(app, page_token=first.next_token, identity=first.identity)
    assert second.folders[0].name == first.folders[0].name and second.folders[0].id != first.folders[0].id
    assert not any(item.id == first.identity[1] for item in first.folders + second.folders)
    child = folder_page(app, "same-00000001", identity=first.identity)
    assert child.trail == (Folder("same-00000001", "同名"),) and child.folders[0].id == "leaf"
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
    print("PASS ページング・同名ID・除外・改名と移動・消失・認証変更・読み取り専用")


def gui_test(root):
    gui_root = root / "gui"
    gui_root.mkdir(exist_ok=True)
    (gui_root / "profile.json").write_text("{}", encoding="utf-8")
    app = SimpleNamespace(root=gui_root, lab=None, scopes=[], profile={})
    ident = ("fixture", "my-drive")
    first = FolderPage(ident, (), (Folder("folder-id-1", "同名"),), "next")
    second = FolderPage(ident, (), (Folder("folder-id-2", "同名"),), None)
    child = FolderPage(ident, (Folder("folder-id-2", "同名"),), (), None)
    replies = [first, Stop("通信エラー"), second, child, first]
    screen = Mock()
    screen.api.SDL_PollEvent.side_effect = [True, False] * 40
    controls = ("down", "right", "accept", "down", "down", "accept", "accept",  # 管理・設定 -> Google Drive -> ファイルブラウザ
                "down", "accept", "down", "accept",                            # エラー後に同じ次ページを再試行
                "accept", "back", "back", "back", "back", "back")              # フォルダーを開き親・Google Drive・管理・終了へ戻る
    with patch("drive_browser.folder_page", side_effect=replies) as pages, \
         patch("drive_gui.Thread") as thread, patch("drive_gui.sleep"), \
         patch("drive_gui.command", side_effect=controls):
        thread.side_effect = lambda target, args: Mock(start=lambda: target(*args))
        run(screen, app)
    assert [call.args[1:3] for call in pages.call_args_list] == [
        (None, None), (None, "next"), (None, "next"), ("folder-id-2", None), (None, None)]
    assert any(call.args[3] == "通信エラー" for call in screen.draw.call_args_list)
    assert any("マイドライブ / 同名" in call.args[0] for call in screen.draw.call_args_list)
    print("PASS 十字キーとA/B、通信失敗からの再試行、階層表示（SDL 模擬）")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        root = Path(temp)
        api_test(root)
        gui_test(root)
