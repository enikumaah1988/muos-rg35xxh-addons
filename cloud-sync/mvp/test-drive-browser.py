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
        self.custom_pages = {}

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
        if (parent, token) in self.custom_pages:
            return self.custom_pages[(parent, token)]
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
    assert first.excluded_only is False
    child = folder_page(app, "same-00000001", identity=first.identity)
    assert child.trail == (Folder("same-00000001", "同名"),) and child.folders[0].id == "leaf"
    assert len(child.files) == 3 and child.files[0].name == child.files[1].name == "pickles.tar"
    assert child.files[0].id != child.files[1].id and child.files[2].size is None
    empty = folder_page(app, "leaf", identity=first.identity)
    assert empty.folders == () and empty.files == () and empty.next_token is None and empty.excluded_only is False
    # IMP01-M01: 除外対象のみのページは通常空フォルダと区別する（追加 API なし）
    app.elements["excluded-only"] = entry("excluded-only", "除外のみ", "my-drive")
    app.custom_pages[("excluded-only", None)] = {
        "files": [
            entry("tr-1", "削除", "excluded-only", trashed=True),
            entry("sc-1", "近道", "excluded-only", mimeType=SHORTCUT_MIME),
            entry("sh-1", "共有", "excluded-only", driveId="sd-1"),
        ]
    }
    excluded_page = folder_page(app, "excluded-only", identity=first.identity)
    assert excluded_page.folders == () and excluded_page.files == () and excluded_page.excluded_only is True
    # IMP01-M01: 必須項目欠損・不正型・重複 ID を正常な空フォルダとして扱わず拒否する
    bad_payloads = [
        None,
        {},
        {"files": "not-a-list"},
        {"files": [123]},
        {"files": [{"name": "no-id", "mimeType": FOLDER_MIME, "trashed": False, "parents": ["leaf"]}]},
        {"files": [entry("bad/id", "BadId", "leaf")]},
        {"files": [entry("bad-name", "", "leaf")]},
        {"files": [{"id": "no-mime", "name": "NoMime", "trashed": False, "parents": ["leaf"]}]},
        {"files": [entry("bad-trash", "BadTrash", "leaf", trashed="false")]},
        {"files": [{"id": "no-par", "name": "NoParents", "mimeType": FOLDER_MIME, "trashed": False}]},
        {"files": [entry("bad-drv", "BadDrive", "leaf", driveId=123)]},
        {"files": [file_entry("bad-size", "bad.bin", "leaf", size="abc")]},
        {"files": [file_entry("neg-size", "neg.bin", "leaf", size="-1")]},
        {"files": [file_entry("bad-mtime", "badtime.bin", "leaf", modifiedTime="")]},
        {"files": [entry("dup-01", "A", "leaf"), file_entry("dup-01", "A", "leaf")]},
    ]
    for payload in bad_payloads:
        app.custom_pages[("leaf", None)] = payload
        blocked(lambda: folder_page(app, "leaf", identity=first.identity))
    app.custom_pages.pop(("leaf", None), None)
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
    fb_views = [v for v in views if "ファイルブラウザ" in str(v.get("title", "")) or "マイドライブ /" in str(v.get("title", ""))]
    assert any("同名" in r and v.get("row_icons") and v["row_icons"][0] == "folder" for v in fb_views for r in v.get("rows", [])[:1])
    assert any("[id-00001] pickles.tar" in r and "file" in (v.get("row_icons") or []) for v in fb_views for r in v.get("rows", []))
    assert any("このフォルダは空です" in r for v in fb_views for r in v.get("rows", []))
    assert any("マイドライブ / 同名" in str(v.get("title", "")) for v in fb_views)
    # IMP01-M01 + #44: 次ページ空・除外のみ空ページ識別と Google ドキュメント系一覧タグ（Google文書）表示
    f_gdoc = DriveFile("file-id-00003", "メモ", "application/vnd.google-apps.document", None, "2026-12-26T12:00:00Z")
    page1_next = FolderPage(ident, (), (Folder("folder-id-1", "同名"),), "p2", (f_gdoc,))
    page2_empty = FolderPage(ident, (), (), None, (), False)
    excluded_empty = FolderPage(ident, (), (), None, (), True)
    for extra_replies in ([page1_next, page2_empty], [excluded_empty]):
        ex_views = []
        class _ExScreen:
            def __init__(self):
                self.api = Mock()
                self.api.SDL_PollEvent.side_effect = [True, False] * 40
            def draw_view(self, view):
                ex_views.append(view)
        if len(extra_replies) == 2:
            ex_controls = ("down", "right", "accept", "down", "down", "accept", "accept", "down", "down", "accept", "back", "back", "back", "back")
        else:
            ex_controls = ("down", "right", "accept", "down", "down", "accept", "accept", "back", "back", "back", "back")
        with patch("drive_browser.folder_page", side_effect=extra_replies), \
             patch("drive_gui.Thread") as thread, patch("drive_gui.sleep"), \
             patch("drive_gui.command", side_effect=ex_controls):
            thread.side_effect = lambda target, args: Mock(start=lambda: target(*args))
            run(_ExScreen(), app)
        ex_fb = [v for v in ex_views if "ファイルブラウザ" in str(v.get("title", ""))]
        if len(extra_replies) == 2:
            assert any(("Google文書", "muted") in (v.get("right_tags") or []) for v in ex_fb), ex_fb
        assert any("このページに表示できる項目はありません" in r for v in ex_fb for r in v.get("rows", []))
        assert not any("このフォルダは空です" in r for v in ex_fb for r in v.get("rows", []))

    # #44 追加要望: 現在の同期先/旧同期先は接頭辞なしで右タグ「同期先」(緑)/「旧同期先」(黄)、通常フォルダはアイコンのみ・同名ID維持
    dest_prof = {"production_root_id": "cur-root", "previous_folder_ids": ["old-root"]}
    (gui_root / "profile.json").write_text(__import__("json").dumps(dest_prof), encoding="utf-8")
    dest_app = SimpleNamespace(
        root=gui_root, lab=None, scopes=[],
        profile=dest_prof,
    )
    dest_page = FolderPage(
        ident, (),
        (
            Folder("cur-root", "現在のメイン"),
            Folder("old-root", "過去の保存先"),
            Folder("norm-dup-11111111", "同名"),
            Folder("norm-dup-22222222", "同名"),
            Folder("norm-single", "通常"),
        ),
        None, (),
    )
    dest_views = []
    class _DestScreen:
        def __init__(self):
            self.api = Mock()
            self.api.SDL_PollEvent.side_effect = [True, False] * 20
        def draw_view(self, view):
            dest_views.append(view)
    with patch("drive_browser.folder_page", return_value=dest_page), \
         patch("drive_gui.Thread") as thread, patch("drive_gui.sleep"), \
         patch("drive_gui.command", side_effect=("down", "right", "accept", "down", "down", "accept", "accept", "back", "back", "back", "back")):
        thread.side_effect = lambda target, args: Mock(start=lambda: target(*args))
        run(_DestScreen(), dest_app)
    dfb = next(v for v in dest_views if v.get("row_icons"))
    assert dfb["rows"][:5] == ["現在のメイン", "過去の保存先", "[11111111]  同名", "[22222222]  同名", "通常"], dfb["rows"]
    assert dfb["right_tags"][:5] == [("同期先", "ok"), ("旧同期先", "warn"), None, None, None], dfb["right_tags"]
    assert dfb["row_icons"][:5] == ["folder"] * 5
    assert not any("(同期先)" in r or "(以前の同期先)" in r for r in dfb["rows"])
    assert "マイドライブの先頭に戻る" not in dfb["rows"]
    assert "ページ目" not in dfb["title"] and "[" not in dfb["title"]

    # #44 残課題修正: 初期表示を現在の同期先へ、単一ページ番号省略、取得不能明示、重複導線非表示、操作案内切替
    emu_id = "emu-prod-0001"
    emu_prof = {"production_root_id": emu_id, "previous_folder_ids": []}
    (gui_root / "profile.json").write_text(__import__("json").dumps(emu_prof), encoding="utf-8")
    emu_app = SimpleNamespace(root=gui_root, lab=None, scopes=[], profile=emu_prof)
    emu_home = FolderPage(
        ident,
        (Folder(emu_id, "Emulator"),),
        (Folder("sub-roms", "roms"),),
        None,
        (DriveFile("fi-1", "案内.txt", "text/plain", 1200, "2027-01-01T10:00:00Z"),),
    )
    root_p1 = FolderPage(
        ident,
        (),
        (Folder(emu_id, "Emulator"),),
        "p2",
        (),
    )
    init_views = []

    class _InitScreen:
        def __init__(self):
            self.api = Mock()
            self.api.SDL_PollEvent.side_effect = [True, False] * 40

        def draw_view(self, view):
            init_views.append(view)

    emu_sub = FolderPage(
        ident,
        (Folder(emu_id, "Emulator"), Folder("sub-roms", "roms")),
        (),
        None,
        (),
    )
    init_cmds = (
        "down", "right", "accept", "down", "down", "accept", "accept",  # 初期表示 -> Emulator
        "accept",                                                       # 別フォルダ (roms) を開く
        "back",                                                         # Emulator へ戻る
        "down",                                                         # ファイル行へ (A 詳細)
        "down", "down", "down", "accept",                               # マイドライブの先頭に戻る (page 1 multi-page)
        "back", "back", "back", "back",
    )
    with patch("drive_browser.folder_page", side_effect=[emu_home, emu_sub, emu_home, root_p1]) as init_pages, \
         patch("drive_gui.Thread") as thread, patch("drive_gui.sleep"), \
         patch("drive_gui.command", side_effect=init_cmds):
        thread.side_effect = lambda target, args: Mock(start=lambda: target(*args))
        run(_InitScreen(), emu_app)
    assert [call.args[1:3] for call in init_pages.call_args_list] == [(emu_id, None), ("sub-roms", None), (emu_id, None), (None, None)]
    emu_v = next(v for v in init_views if v.get("title") == "マイドライブ / Emulator")
    assert "読み取り専用 · フォルダ1件／ファイル1件" in emu_v["list_lead"], emu_v["list_lead"]
    assert "現在の同期先を開く" not in emu_v["rows"]
    assert "このフォルダを同期先にする" not in emu_v["rows"]
    assert "マイドライブの先頭に戻る" in emu_v["rows"]
    assert "A 開く" in str(emu_v["controls"])
    sub_v = next(v for v in init_views if v.get("title") == "マイドライブ / Emulator / roms")
    assert "このフォルダを同期先にする" in sub_v["rows"]
    assert "現在の同期先を開く" in sub_v["rows"]
    file_sel_v = next(v for v in init_views if "A 詳細" in str(v.get("controls", "")))
    assert "読み取り専用ファイル" in str(file_sel_v.get("hint", ""))
    root_p1_v = next(v for v in init_views if "1ページ目" in str(v.get("title", "")))
    assert root_p1_v["title"] == "Google Drive  ·  ファイルブラウザ · 1ページ目"
    assert "現在の同期先を開く" in root_p1_v["rows"]

    # 初期表示失敗時に読み込み中ではなく取得不能を明示し、再試行で初期設定IDを再参照すること
    fail_views = []

    class _FailScreen:
        def __init__(self):
            self.api = Mock()
            self.api.SDL_PollEvent.side_effect = [True, False] * 30

        def draw_view(self, view):
            fail_views.append(view)

    fail_cmds = (
        "down", "right", "accept", "down", "down", "accept", "accept",  # 初期取得失敗
        "accept",                                                       # 一覧を再取得 -> 成功
        "back", "back", "back", "back", "back",
    )
    with patch("drive_browser.folder_page", side_effect=[Stop("通信異常"), emu_home, root_p1]) as fail_pages, \
         patch("drive_gui.Thread") as thread, patch("drive_gui.sleep"), \
         patch("drive_gui.command", side_effect=fail_cmds):
        thread.side_effect = lambda target, args: Mock(start=lambda: target(*args))
        run(_FailScreen(), emu_app)
    assert [call.args[1] for call in fail_pages.call_args_list[:2]] == [emu_id, emu_id]
    fail_v = next(v for v in fail_views if "取得不能" in str(v.get("title", "")))
    assert "指定されたフォルダを取得できません（取得不能）" in fail_v["rows"]
    assert "読み込み中" not in str(fail_v["rows"])
    assert "マイドライブの先頭に戻る" in fail_v["rows"]
    gd_menu_v = next(v for v in init_views if v.get("title") == "Google Drive")
    assert "フォルダのみ表示" not in str(gd_menu_v.get("menu_items", ""))
    print("PASS フォルダ/ファイル識別・詳細表示・空フォルダ/空ページ・不正応答拒否・同期先非選択・フォーカス保持（SDL 模擬）")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        root = Path(temp)
        api_test(root)
        gui_test(root)
