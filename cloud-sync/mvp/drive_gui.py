"""640×480 の SDL2 アプリ。方向キーと A/B で操作する。"""
import argparse
import ctypes as c
import os
from pathlib import Path
from queue import Empty, SimpleQueue
from collections import Counter
import shutil
import subprocess
from threading import Thread
from time import sleep

from drive_sync import App, durable, exclusive, message, plain_chain, read, require, safe_slug, sync_lock_active
from muos_catalog import SYSTEM_LABELS, discover_platform_state, upgrade_discovered_scopes

WIDTH, HEIGHT = 640, 480
CONTROLLER_DOWN = 0x651
KEY_DOWN = 0x300


class ControllerEvent(c.Structure):
    _fields_ = [("kind", c.c_uint32), ("timestamp", c.c_uint32), ("device", c.c_int32),
                ("button", c.c_uint8), ("state", c.c_uint8), ("padding", c.c_uint16)]


class KeyboardEvent(c.Structure):
    _fields_ = [("kind", c.c_uint32), ("timestamp", c.c_uint32), ("window", c.c_uint32),
                ("state", c.c_uint8), ("repeat", c.c_uint8), ("padding", c.c_uint16),
                ("scancode", c.c_int32)]


class Event(c.Union):
    _fields_ = [("kind", c.c_uint32), ("controller", ControllerEvent), ("key", KeyboardEvent),
                ("padding", c.c_uint8 * 56), ("alignment", c.c_void_p)]


def sdl_api(path):
    api = c.CDLL(path)
    pointer, number = c.c_void_p, c.c_int
    specs = {
        "SDL_Init": (number, [c.c_uint32]),
        "SDL_Quit": (None, []),
        "SDL_GetError": (c.c_char_p, []),
        "SDL_CreateWindow": (pointer, [c.c_char_p, number, number, number, number, c.c_uint32]),
        "SDL_DestroyWindow": (None, [pointer]),
        "SDL_GetWindowSurface": (pointer, [pointer]),
        "SDL_FreeSurface": (None, [pointer]),
        "SDL_UpperBlit": (number, [pointer, pointer, pointer, pointer]),
        "SDL_UpdateWindowSurface": (number, [pointer]),
        "SDL_NumJoysticks": (number, []),
        "SDL_IsGameController": (number, [number]),
        "SDL_GameControllerOpen": (pointer, [number]),
        "SDL_GameControllerClose": (None, [pointer]),
        "SDL_MapRGB": (c.c_uint32, [pointer, c.c_uint8, c.c_uint8, c.c_uint8]),
        "SDL_FillRect": (number, [pointer, pointer, c.c_uint32]),
        "SDL_PollEvent": (number, [c.POINTER(Event)]),
    }
    for name, (returns, arguments) in specs.items():
        method = getattr(api, name)
        method.restype, method.argtypes = returns, arguments
    return api


def check(api, valid):
    if not valid:
        raise RuntimeError(api.SDL_GetError().decode(errors="replace"))


def command(event):
    if event.kind == CONTROLLER_DOWN:
        return {11: "up", 12: "down", 0: "accept", 1: "back"}.get(event.controller.button)
    if event.kind == KEY_DOWN and not event.key.repeat:
        return {82: "up", 81: "down", 4: "accept", 5: "back", 40: "accept", 41: "back"}.get(event.key.scancode)
    return None



class Rect(c.Structure):
    _fields_ = [(name, c.c_int) for name in ("x", "y", "w", "h")]


class Color(c.Structure):
    _fields_ = [(name, c.c_uint8) for name in ("r", "g", "b", "a")]


class Surface(c.Structure):
    _fields_ = [("flags", c.c_uint32), ("format", c.c_void_p)]


class Screen:
    def __init__(self, api, window, library, font):
        self.api, self.window = api, window
        self.ttf = c.CDLL(library)
        for name, returns, args in (
            ("TTF_Init", c.c_int, []),
            ("TTF_Quit", None, []),
            ("TTF_OpenFont", c.c_void_p, [c.c_char_p, c.c_int]),
            ("TTF_CloseFont", None, [c.c_void_p]),
            ("TTF_RenderUTF8_Blended", c.c_void_p, [c.c_void_p, c.c_char_p, Color]),
            ("TTF_SizeUTF8", c.c_int, [c.c_void_p, c.c_char_p, c.POINTER(c.c_int), c.POINTER(c.c_int)]),
        ):
            function = getattr(self.ttf, name)
            function.restype, function.argtypes = returns, args
        check(api, self.ttf.TTF_Init() == 0)
        self.fonts = {}
        for size in (18, 23, 31):
            self.fonts[size] = self.ttf.TTF_OpenFont(str(font).encode(), size)
            check(api, self.fonts[size])

    def close(self):
        for font in self.fonts.values():
            self.ttf.TTF_CloseFont(font)
        self.ttf.TTF_Quit()

    def rect(self, x, y, w, h, color):
        format_ = c.cast(self.surface, c.POINTER(Surface)).contents.format
        pixel = self.api.SDL_MapRGB(format_, *color)
        self.api.SDL_FillRect(self.surface, c.byref(Rect(x, y, w, h)), pixel)

    def text(self, x, y, text, size=23, color=(234, 242, 248)):
        text = "".join(ch if ch.isprintable() else " " for ch in text)
        font = self.fonts[size]
        width, height = c.c_int(), c.c_int()
        line = text
        while line:
            if self.ttf.TTF_SizeUTF8(font, line.encode(), c.byref(width), c.byref(height)) != 0:
                return
            if width.value <= WIDTH - x - 22:
                break
            text = text[:-1]
            line = text + "…" if text else ""
        if not line:
            return
        image = self.ttf.TTF_RenderUTF8_Blended(font, line.encode(), Color(*color, 255))
        check(self.api, image)
        try:
            self.api.SDL_UpperBlit(image, None, self.surface, c.byref(Rect(x, y, 0, 0)))
        finally:
            self.api.SDL_FreeSurface(image)

    def draw(self, title, rows, focus, status, busy):
        self.surface = self.api.SDL_GetWindowSurface(self.window)
        check(self.api, self.surface)
        self.rect(0, 0, WIDTH, HEIGHT, (19, 31, 42))
        self.text(26, 21, "Google Drive Sync", 31)
        self.text(27, 75, title, 18, (154, 240, 200))
        start = max(0, focus - 5)
        for index, label in enumerate(rows[start:start+6], start=start):
            y = 111 + (index - start) * 44
            self.rect(25, y, 590, 39, (37, 83, 68) if focus == index else (40, 56, 73))
            self.text(41, y + 5, label, 18)
        self.text(26, 389, status, 18, (154, 240, 200))
        controls = "処理中…" if busy else "↑↓ 選択      A 決定      B 戻る"
        self.text(26, 432, controls, 18, (179, 199, 213))
        check(self.api, self.api.SDL_UpdateWindowSurface(self.window) == 0)


MENU = ["同期する", "同期対象", "同期結果", "受信版を反映", "設定"]
ERRORS = (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError)
SYSTEMS = SYSTEM_LABELS
CATEGORIES = {"roms": "ROM", "saves": "ゲーム内セーブ", "states": "セーブステート",
              "artwork": "ゲーム画像", "metadata": "ゲーム説明"}
OTHER_CATEGORIES = {"bios": "BIOS", "configs": "ゲーム個別設定"}


def scope_groups(scopes):
    groups = {}
    for index, scope in enumerate(scopes):
        parts = scope["remote"].removeprefix("Gaming/").split("/")
        category = parts[0]
        system = "other"
        if category == "roms":
            system = parts[1]
        elif category in ("artwork", "metadata") and len(parts) > 2 and parts[1] == "muos":
            system = parts[2]
        elif scope.get("rom_scope", "").startswith("roms-"):
            system = scope["rom_scope"][5:]
        groups.setdefault(system, {}).setdefault(category, []).append(index)
    return groups


def scope_status(scopes, indices):
    count = sum(scopes[index]["enabled"] for index in indices)
    if not indices:
        return "未対応"
    if count == len(indices):
        return "ON"
    return "一部有効" if count else "OFF"


def scope_details(scope):
    rows = [scope.get("label", scope["id"])]
    if scope.get("rom_scope"):
        rows.append("コア  " + Path(scope["local"]).name)
    for label, key in (("端末", "local"), ("Drive", "remote")):
        value = scope[key]
        rows.extend([label, *[value[i:i+28] for i in range(0, len(value), 28)]])
    return rows


def storage_rows():
    rows = []
    for label, location in (("SD1", "/mnt/mmc"), ("SD2", "/mnt/sdcard")):
        rows.append(label + "  " + location)
        try:
            if not os.path.ismount(location):
                rows.append("未マウント")
                continue
            usage = shutil.disk_usage(location)
        except OSError:
            rows.append("容量を確認できません")
        else:
            gib = 1024 ** 3
            rows.append(f"空き {usage.free/gib:.1f} GiB / 全体 {usage.total/gib:.1f} GiB")
    return rows


def wrap_text(value, width=43):
    return [value[index:index+width] for index in range(0, len(value), width)] or [""]


def format_report_detail(report, skip_status=False):
    lines = [] if skip_status else [report["status"], "対象  " + report["scope"]]
    lines.extend("競合  " + name for name in report.get("conflicts", []))
    locations = [("端末", "local"), ("Drive", "remote"),
                 ("端末の退避先", "local_backup"), ("Drive の退避先", "drive_backup")]
    if "conflict_archive" in report:
        locations.insert(0, ("競合版の保全先", "conflict_archive"))
    for label, key in locations:
        if key not in report:
            continue
        lines.extend([label, *wrap_text(str(report[key]), 43)])
    if "bundle_sha256" in report:
        lines.append("アーカイブ照合用 SHA-256")
        value = report["bundle_sha256"]
        lines.extend((value[:32], value[32:]))
    return lines


def read_status_unconfirmed(report_root):
    path = report_root / "sync-status-unconfirmed.json"
    try:
        data = read(path)
        return data if isinstance(data, dict) else None
    except (FileNotFoundError, OSError, ValueError):
        return None


def read_sync_status(report_root):
    import time

    path = report_root / "sync-status.json"
    for attempt in range(4):
        try:
            data = read(path)
            return data if isinstance(data, dict) else None
        except PermissionError:
            if attempt == 3:
                return None
            time.sleep(0.005)
        except (FileNotFoundError, OSError, ValueError):
            return None


def result_detail_rows(entry):
    if not entry:
        return ["詳細は記録されていません"]
    lines = [f"状態  {entry.get('state', '-')}"]
    if entry.get("stage"):
        lines.append(f"状況  {entry['stage']}")
    lines.append(f"開始  {entry.get('started_at') or '不明'}")
    lines.append(f"終了  {entry.get('finished_at') or '不明'}")
    if entry.get("error"):
        lines.append("理由")
        lines.extend(wrap_text(str(entry["error"]), 28))
    if isinstance(entry.get("detail"), dict):
        lines.extend(format_report_detail(entry["detail"], skip_status=True))
    return lines


def _normalize_run(run_data, active, pending_exists):
    if not isinstance(run_data, dict):
        return None
    raw_scopes = run_data.get("scopes") if isinstance(run_data.get("scopes"), list) else []
    clean_scopes = [item for item in raw_scopes if isinstance(item, dict)]
    if run_data.get("state") != "同期中" or active:
        return {**run_data, "scopes": clean_scopes}
    scopes = [
        {
            **item,
            "state": "停止",
            "stage": ("異常終了・未完了" if item.get("state") == "同期中" else "未実施で停止"),
        }
        if item.get("state") in ("同期中", "待機中") else item
        for item in clean_scopes
    ]
    return {
        **run_data,
        "state": "停止",
        "summary": ("前回の同期が異常終了しました（pending.json を確認してください）"
                    if pending_exists else "前回の同期は完了せずに終了しました"),
        "finished_at": run_data.get("finished_at"),
        "scopes": scopes,
    }


def _run_time_label(run_data):
    if run_data.get("finished_at"):
        return run_data["finished_at"]
    if run_data.get("started_at"):
        if run_data.get("state") == "同期中":
            return f"{run_data['started_at']} 開始"
        return f"{run_data['started_at']} 開始・終了時刻不明"
    return "日時不明"


def _preserved_last_success(status_data, cur, prev, unconfirmed=None):
    candidates = []
    if isinstance(status_data, dict) and isinstance(status_data.get("last_success_at"), str):
        candidates.append(status_data["last_success_at"])
    for run in (cur, prev):
        if isinstance(run, dict) and run.get("state") == "完了" and isinstance(run.get("finished_at"), str):
            candidates.append(run["finished_at"])
    if isinstance(unconfirmed, dict) and isinstance(unconfirmed.get("last_success_at"), str):
        candidates.append(unconfirmed["last_success_at"])
    return candidates[0] if candidates else None


def result_view(root, report_root, previous_only=False, sync_active=None, status_failed=False):
    pending = root / "pending.json"
    pending_exists = pending.exists()
    active = sync_lock_active(root) if sync_active is None else bool(sync_active)
    status_data = read_sync_status(report_root)
    unconfirmed = read_status_unconfirmed(report_root)
    cur = _normalize_run(status_data.get("current"), active, pending_exists) if isinstance(status_data, dict) else None
    prev = _normalize_run(status_data.get("previous"), False, pending_exists) if isinstance(status_data, dict) else None
    record_unconfirmed = (not active) and (isinstance(unconfirmed, dict) or bool(status_failed))
    if not previous_only and record_unconfirmed:
        rows, actions = [], []
        if pending_exists:
            rows.append("確認が必要です（pending.json）")
            actions.append(None)
        stamp = (unconfirmed.get("recorded_at") or unconfirmed.get("started_at")) if isinstance(unconfirmed, dict) else None
        rows.append(f"今回  結果未確認  ({stamp or '状態記録に失敗'})")
        actions.append(None)
        rows.extend(wrap_text("状態ファイル（sync-status.json）を更新できなかったため最新の同期結果を確定表示できません", 28))
        actions.extend([None] * (len(rows) - len(actions)))
        rows.append("最終実行日時  未確認（状態記録失敗）")
        actions.append(None)
        last_success = _preserved_last_success(status_data, cur, prev, unconfirmed)
        rows.append(f"最終成功日時  {last_success or '未成功'}")
        actions.append(None)
        prior_entry = prev if (isinstance(cur, dict) and cur.get("state") == "停止"
                               and cur.get("finished_at") is None and isinstance(prev, dict)) else cur
        if isinstance(prior_entry, dict):
            rows.append(f"前回  {prior_entry.get('state', '-')}  ({_run_time_label(prior_entry)})")
            actions.append(None)
            if prior_entry.get("scopes"):
                rows.append("前回の範囲結果を見る")
                actions.append(("previous", None))
        else:
            rows.append("前回  なし")
            actions.append(None)
        return rows, actions
    if isinstance(status_data, dict):
        if previous_only and record_unconfirmed:
            run_data = prev if (isinstance(cur, dict) and cur.get("state") == "停止"
                                and cur.get("finished_at") is None and isinstance(prev, dict)) else cur
        else:
            run_data = prev if previous_only else cur
        if isinstance(run_data, dict):
            rows, actions = [], []
            if not previous_only and pending_exists:
                rows.append("確認が必要です（pending.json）")
                actions.append(None)
            prefix = "前回" if previous_only else "今回"
            rows.append(f"{prefix}  {run_data.get('state', '-')}  ({_run_time_label(run_data)})")
            actions.append(None)
            if run_data.get("summary"):
                for chunk in wrap_text(str(run_data["summary"]), 28):
                    rows.append(chunk)
                    actions.append(None)
            if not previous_only:
                if run_data.get("state") != "同期中":
                    last_exec = _run_time_label(run_data)
                elif isinstance(prev, dict):
                    last_exec = _run_time_label(prev)
                else:
                    last_exec = "実行中（完了履歴なし）"
                rows.append(f"最終実行日時  {last_exec}")
                actions.append(None)

                last_success = _preserved_last_success(status_data, cur, prev, unconfirmed)
                rows.append(f"最終成功日時  {last_success or '未成功'}")
                actions.append(None)

                if isinstance(prev, dict):
                    rows.append(f"前回  {prev.get('state', '-')}  ({_run_time_label(prev)})")
                else:
                    rows.append("前回  なし")
                actions.append(None)
            for entry in run_data.get("scopes", []):
                stage = entry.get("stage")
                state = entry.get("state", "-")
                badge = state if not stage or state == "待機中" or stage == state else f"{state}: {stage}"
                rows.append(f"{entry.get('label', entry.get('id', '-'))}  [{badge}]")
                actions.append(("detail", entry))
            if not previous_only and isinstance(prev, dict) and prev.get("scopes"):
                rows.append("前回の範囲結果を見る")
                actions.append(("previous", None))
            return rows, actions
    try:
        report = read(pending if pending_exists else report_root / "result.json")
    except FileNotFoundError:
        rows = ["今回  未実行", "最終実行日時  未実行", "最終成功日時  未成功", "前回  なし"]
        return rows, [None] * len(rows)
    lines = format_report_detail(report)
    if pending_exists:
        lines[0] = "確認が必要です"
    return lines, [None] * len(lines)


def result_rows(root, report_root):
    return result_view(root, report_root)[0]


def run(screen, app, initial_status=""):
    page, focus, status, modal_busy = "home", 0, initial_status, False
    from account_settings import INBOX, disconnect, import_settings
    from destination_settings import destination_change
    from drive_browser import folder_page
    from pickles_apply import apply, preview, received

    queue = SimpleQueue()
    sync_queue = SimpleQueue()
    sync_busy, sync_thread, sync_progress = False, None, ""
    current_receipts = []
    selected = None
    games = []
    system, category = None, None
    scope_path = None
    connection_rows = ["接続確認を選んでください"]
    import_ticket = None
    storage = []
    browser = None
    page_tokens = (None,)
    destination = None
    navigation = []
    bulk_category = None
    active_scope_indices = []
    result_actions = []
    selected_result_scope = None
    groups = scope_groups(app.scopes) if app else {}
    scope_to_system = {idx: sys_key for sys_key, cats in groups.items() for idxs in cats.values() for idx in idxs}
    _, unsupported, discovered_names = (
        discover_platform_state(app.scopes, lab=getattr(app, "lab", None),
                                production=getattr(app, "production", True)) if app else ([], {}, {})
    )
    system_names = SYSTEMS | discovered_names
    for sys_key in unsupported:
        groups.setdefault(sys_key, {})
    systems = [*filter(groups.__contains__, system_names), *filter(lambda key: key not in system_names, groups)]

    def enter(target):
        navigation.append((page, focus))
        return target, 0

    def check_connection(progress):
        nonlocal connection_rows
        try:
            connection_rows = app.connection_details()
        except ERRORS:
            connection_rows = ["認証状態  接続を確認できません"]
            raise

    def inspect_import(progress):
        nonlocal import_ticket
        import_ticket = import_settings(app)

    def open_folder(target, tokens, identity):
        nonlocal modal_busy, status, focus

        def load(progress):
            nonlocal browser, page_tokens
            loaded = folder_page(app, target, tokens[-1], identity)
            browser, page_tokens = loaded, tokens

        modal_busy, status, focus = True, "フォルダー一覧を取得中…", 0
        work(load, "")

    def perform(action, success):
        try:
            action(lambda text: queue.put((text, False)))
            result = success() if callable(success) else success
        except ERRORS as error:
            queue.put((message(error), True))
        else:
            queue.put((result, True))

    def work(action, success):
        Thread(target=perform, args=(action, success)).start()

    def start_sync():
        nonlocal sync_busy, sync_thread, sync_progress, status
        if sync_busy:
            status = "現在は同期中です。完了後に再実行してください"
            return
        sync_busy, sync_progress, status = True, "準備中…", ""

        def run_sync():
            try:
                app.sync(lambda text: sync_queue.put(("progress", text)))
                msg = "受信版が反映待ちです" if received(app) else "同期が完了しました"
                sync_queue.put(("done", msg))
            except ERRORS as error:
                sync_queue.put(("done", message(error)))
            except Exception:
                sync_queue.put(("done", "同期中に予期しないエラーが発生しました"))

        sync_thread = Thread(target=run_sync)
        sync_thread.start()

    event = Event()
    try:
      while True:
        try:
            while True:
                status, done = queue.get_nowait()
                if done:
                    modal_busy = False
        except Empty:
            pass
        try:
            while True:
                kind, payload = sync_queue.get_nowait()
                if kind == "progress":
                    sync_progress = payload
                elif kind == "done":
                    sync_busy, sync_progress, sync_thread, status = False, "", None, payload
        except Empty:
            pass
        if page in ("home", "confirm", "prefs"):
            title, rows = {
                "home": ("本番用メニュー" if app and app.root.name == "google-drive-sync-production" else "試験用メニュー", MENU),
                "confirm": ("ゲーム終了と同期対象を確認してください", ["同期を開始", "戻る"]),
                "prefs": ("設定", ["アカウント設定", "ストレージ容量", "マイドライブを参照"]),
            }[page]
        elif page == "receive":
            title = "反映待ちの Pickles 受信版"
            rows = [scope.get("label", scope["id"]) for scope, _ in current_receipts]
            if not rows:
                rows = ["未反映の受信版はありません"]
                if app:
                    try:
                        last = read(app.report_root / "pickles-last-apply.json")
                    except FileNotFoundError:
                        pass
                    else:
                        rows += ["前回の保全先", *[last["backup"][i:i+43] for i in range(0, len(last["backup"]), 43)]]
        elif page == "apply-confirm":
            title = "受信版を反映しますか？ 今の進行は退避します"
            rows = ["戻る", "この受信版を反映する", selected[0].get("label", selected[0]["id"])]
            rows += ["対象ゲーム  " + name.rsplit("/", 1)[-1] for name in games]
        elif page == "scopes":
            title = "同期対象  ·  機種一覧"
            def _sys_status(key):
                indices = [idx for indices in groups[key].values() for idx in indices]
                if not indices and unsupported.get(key):
                    return "未対応"
                return scope_status(app.scopes, indices)
            active_total = sum(1 for scope in app.scopes if scope["enabled"]) if app else 0
            rows = [system_names.get(key, key) + "  " + _sys_status(key) for key in systems]
            rows += ["全機種を種別ごとに一括設定", f"有効な同期対象を確認 ({active_total} 件)"]
        elif page == "scope-all-types":
            title = "全機種  ·  種別一括設定"
            all_categories = CATEGORIES | {
                key: label for key, label in OTHER_CATEGORIES.items()
                if any(key in groups[sys_key] for sys_key in groups)
            }
            all_cat_keys = list(all_categories)
            rows = [
                label + "  " + scope_status(
                    app.scopes, [idx for sys_key in groups for idx in groups[sys_key].get(key, [])])
                for key, label in all_categories.items()
            ]
        elif page == "scope-bulk-confirm":
            cat_label = (CATEGORIES | OTHER_CATEGORIES)[bulk_category]
            bulk_indices = [idx for sys_key in groups for idx in groups[sys_key].get(bulk_category, [])]
            title = f"全機種の「{cat_label}」を一括設定 ({len(bulk_indices)} 件)"
            rows = ["戻る", f"すべて ON にする ({len(bulk_indices)} 件)", f"すべて OFF にする ({len(bulk_indices)} 件)"]
        elif page == "scope-active":
            active_scope_indices = [idx for idx, scope in enumerate(app.scopes) if scope["enabled"]]
            title = f"有効な同期対象 ({len(active_scope_indices)} 件)"
            rows = [
                f"{system_names.get(scope_to_system.get(idx, 'other'), 'other')} / {app.scopes[idx].get('label', app.scopes[idx]['id'])}"
                for idx in active_scope_indices
            ] or ["有効な同期対象はありません"]
        elif page == "scope-types":
            title = system_names.get(system, system)
            available = CATEGORIES | {key: label for key, label in OTHER_CATEGORIES.items()
                                      if key in groups[system]}
            def _cat_status(key):
                indices = groups[system].get(key, [])
                if not indices and key in unsupported.get(system, {}):
                    return unsupported[system][key]
                return scope_status(app.scopes, indices)
            sys_indices = [idx for values in groups[system].values() for idx in values]
            rows = [label + "  " + _cat_status(key) for key, label in available.items()]
            if sys_indices:
                rows += [f"この機種を一括 ON ({len(sys_indices)} 件)", f"この機種を一括 OFF ({len(sys_indices)} 件)"]
            rows.append("詳細設定")
        elif page in ("scope-items", "scope-details"):
            if page == "scope-items":
                title, indices = (CATEGORIES | OTHER_CATEGORIES)[category], groups[system][category]
            else:
                title = "詳細設定  ·  コアと同期先"
                indices = [idx for values in groups[system].values() for idx in values]
            rows = [scope_status(app.scopes, [idx]) + "  " + app.scopes[idx].get("label", app.scopes[idx]["id"])
                    for idx in indices]
            if page == "scope-items" and indices:
                rows += [f"この種別をすべて ON ({len(indices)} 件)", f"この種別をすべて OFF ({len(indices)} 件)"]
        elif page == "scope-path":
            title, rows = "範囲の対応付け", scope_details(app.scopes[scope_path])
        elif page == "connection":
            title, rows = "Google Drive", connection_rows
        elif page == "account":
            title, rows = "アカウント設定", ["接続確認", "認証設定の取り込み", "OAuth情報の確認", "認証解除"]
        elif page == "auth-import-confirm":
            title = "同じアカウントと同期先の認証設定を取り込む"
            rows = ["戻る", "認証設定を切り替える"] if import_ticket is not None else ["戻る", INBOX]
        elif page == "auth-disconnect-confirm":
            title = "端末内の認証情報を解除しますか？"
            rows = ["戻る", "この端末の認証を解除", "同期状態とゲームデータは保持されます",
                    "Google側の権限取り消しは別途行います"]
        elif page == "storage":
            title, rows = "ストレージ容量", storage
        elif page == "folder-browser":
            title = "マイドライブ  ·  フォルダー参照"
            rows, folder_actions = [], []
            if browser is not None:
                names = [folder.name for folder in browser.trail]
                parts = (["…"] if len(names) > 2 else []) + [
                    "…" + name[-10:] if len(name) > 11 else name for name in names[-2:]]
                if parts:
                    title = "マイドライブ / " + " / ".join(parts)
                title += f"  [{len(page_tokens)}]"
                if not browser.folders and not browser.next_token:
                    rows.append("フォルダーはありません")
                    folder_actions.append(None)
                previous_ids = set(app.profile.get("previous_folder_ids", []))
                counts = Counter(folder.name for folder in browser.folders)
                for folder in browser.folders:
                    if folder.id == app.profile.get("production_root_id"):
                        current = "(同期先)  "
                    elif folder.id in previous_ids:
                        current = "(以前の同期先)  "
                    else:
                        current = ""
                    suffix = f"[{folder.id[-8:]}]  " if counts[folder.name] > 1 else ""
                    rows.append(f"{current}{suffix}{folder.name}".strip())
                    folder_actions.append(("open", folder.id))
                if len(page_tokens) > 1:
                    rows.append("前のページ")
                    folder_actions.append(("previous", None))
                if browser.next_token:
                    rows.append("次のページ")
                    folder_actions.append(("next", None))
                if browser.trail:
                    rows.append("このフォルダーの詳細")
                    folder_actions.append(("details", None))
                if app.root.name == "google-drive-sync-production" and browser.trail:
                    label = "このフォルダーに復帰する" if browser.trail[-1].id in previous_ids else "このフォルダーを同期先にする"
                    rows.append(label)
                    folder_actions.append(("destination", None))
                active_id = app.profile.get("production_root_id")
                if not browser.trail and active_id:
                    rows.append("現在の同期先を開く")
                    folder_actions.append(("open", active_id))
            rows += ["一覧を再取得", "マイドライブの先頭に戻る"]
            folder_actions += [("refresh", None), ("root", None)]
        elif page == "folder-details":
            title = "フォルダーの詳細"
            rows = ["マイドライブ"]
            for folder in browser.trail:
                rows.extend(folder.name[i:i+28] for i in range(0, len(folder.name), 28))
            full_id = browser.trail[-1].id
            if full_id == app.profile.get("production_root_id"):
                rows.append("状態  現在の同期先")
            elif full_id in set(app.profile.get("previous_folder_ids", [])):
                rows.append("状態  以前の同期先")
            rows += ["フォルダー ID", *[full_id[i:i+35] for i in range(0, len(full_id), 35)]]
        elif page == "destination-preview":
            returning = destination is not None and destination.returning
            title = "以前の同期先への復帰を確認" if returning else "同期先の変更を確認"
            rows = ["戻る"]
            if destination is not None:
                target_caption = "復帰先" if returning else "変更先"
                for caption, trail in (("現在の同期先", destination.current), (target_caption, destination.selected)):
                    rows.append(caption + "  [" + trail[-1].id[-8:] + "]")
                    label = "マイドライブ / " + " / ".join(folder.name for folder in trail)
                    rows.extend(label[i:i+28] for i in range(0, len(label), 28))
                if returning:
                    rows.append(f"照合済みの範囲  {destination.verified_scopes} 件")
                if destination.before != destination.after:
                    rows.append("この同期先に復帰する" if returning else "この同期先に変更する")
                else:
                    rows.append("現在と同じ同期先です")
        elif page == "result-previous":
            title = "前回の同期結果"
            if app:
                rows, result_actions = result_view(
                    app.root, app.report_root, previous_only=True,
                    sync_active=sync_busy or sync_lock_active(app.root),
                    status_failed=getattr(app, "_status_recording_failed", False))
            else:
                rows, result_actions = ["設定ファイルを確認してください"], [None]
        elif page == "result-detail":
            title = (selected_result_scope.get("label", selected_result_scope.get("id", "範囲の結果詳細"))
                     if selected_result_scope else "範囲の結果詳細")
            rows = result_detail_rows(selected_result_scope)
            result_actions = [None] * len(rows)
        else:
            title = "同期結果"
            if app:
                rows, result_actions = result_view(
                    app.root, app.report_root,
                    sync_active=sync_busy or sync_lock_active(app.root),
                    status_failed=getattr(app, "_status_recording_failed", False))
            else:
                rows, result_actions = ["設定ファイルを確認してください"], [None]
        if rows and focus >= len(rows):
            focus = len(rows) - 1
        hint = status or (f"同期中  {sync_progress}" if sync_busy else "")
        if page == "folder-browser" and not hint and folder_actions[focus] is not None:
            kind, folder_id = folder_actions[focus]
            if kind == "open":
                hint = "選択中のID末尾  " + folder_id[-12:]
        screen.draw(title, rows, focus, hint, modal_busy)
        while screen.api.SDL_PollEvent(c.byref(event)):
            if modal_busy:
                continue
            value = "back" if event.kind == 0x100 else command(event)
            if value in ("up", "down"):
                focus = (focus + (1 if value == "down" else -1)) % len(rows)
            elif value == "back":
                if page == "home":
                    if sync_busy:
                        status = "同期完了までアプリを終了できません"
                        break
                    return
                if page == "folder-browser" and browser and browser.trail:
                    parent = browser.trail[-2].id if len(browser.trail) > 1 else None
                    open_folder(parent, (None,), browser.identity)
                    break
                page, focus = navigation.pop() if navigation else ("home", 0)
                break
            elif value == "accept" and app:
                if page == "home":
                    target_page = ("confirm", "scopes", "result", "receive", "prefs")[focus]
                    if sync_busy and target_page == "receive":
                        status = "同期中は受信版を反映できません"
                        break
                    if sync_busy and target_page == "confirm":
                        status = "現在は同期中です。完了後に再実行してください"
                        break
                    page, focus = target_page, 0
                    navigation.clear()
                    if page == "receive":
                        try:
                            current_receipts = received(app)
                        except ERRORS as error:
                            page, status = "home", message(error)
                    break
                if page == "scopes":
                    if focus < len(systems):
                        system = systems[focus]
                        page, focus = enter("scope-types")
                    elif focus == len(systems):
                        page, focus = enter("scope-all-types")
                    else:
                        page, focus = enter("scope-active")
                    break
                if page == "scope-all-types":
                    bulk_category = all_cat_keys[focus]
                    bulk_targets = [idx for sys_key in groups for idx in groups[sys_key].get(bulk_category, [])]
                    if not bulk_targets:
                        status = "未対応の範囲は有効化できません"
                    elif sync_busy:
                        status = "同期中は同期対象を変更できません"
                    else:
                        page, focus = enter("scope-bulk-confirm")
                    break
                if page == "scope-bulk-confirm":
                    if focus in (1, 2):
                        if sync_busy:
                            status = "同期中は同期対象を変更できません"
                        else:
                            try:
                                targets = [idx for sys_key in groups for idx in groups[sys_key].get(bulk_category, [])]
                                app.set_scopes_enabled(targets, focus == 1)
                                status = f"{len(targets)} 件を {'ON' if focus == 1 else 'OFF'} にしました"
                            except ERRORS as error:
                                status = message(error)
                    page, focus = navigation.pop() if navigation else ("scope-all-types", 0)
                    break
                if page == "scope-active" and active_scope_indices:
                    scope_path = active_scope_indices[focus]
                    page, focus = enter("scope-path")
                    break
                if page == "scope-types":
                    if focus == len(rows) - 1:
                        page, focus = enter("scope-details")
                        break
                    if sys_indices and focus in (len(available), len(available) + 1):
                        if sync_busy:
                            status = "同期中は同期対象を変更できません"
                        else:
                            try:
                                enable = focus == len(available)
                                app.set_scopes_enabled(sys_indices, enable)
                                status = f"{len(sys_indices)} 件を {'ON' if enable else 'OFF'} にしました"
                            except ERRORS as error:
                                status = message(error)
                        break
                    category = tuple(available)[focus]
                    category_indices = groups[system].get(category, [])
                    if not category_indices:
                        status = "未対応の範囲は有効化できません"
                    elif len(category_indices) == 1:
                        if sync_busy:
                            status = "同期中は同期対象を変更できません"
                        else:
                            try:
                                app.toggle(category_indices[0])
                            except ERRORS as error:
                                status = message(error)
                    else:
                        page, focus = enter("scope-items")
                        break
                if page == "scope-items":
                    if focus < len(indices):
                        if sync_busy:
                            status = "同期中は同期対象を変更できません"
                        else:
                            try:
                                app.toggle(indices[focus])
                            except ERRORS as error:
                                status = message(error)
                    elif indices and focus in (len(indices), len(indices) + 1):
                        if sync_busy:
                            status = "同期中は同期対象を変更できません"
                        else:
                            try:
                                enable = focus == len(indices)
                                app.set_scopes_enabled(indices, enable)
                                status = f"{len(indices)} 件を {'ON' if enable else 'OFF'} にしました"
                            except ERRORS as error:
                                status = message(error)
                        break
                if page == "scope-details":
                    scope_path = indices[focus]
                    page, focus = enter("scope-path")
                    break
                if page in ("result", "result-previous") and result_actions:
                    action = result_actions[focus]
                    if action is not None:
                        kind, payload = action
                        if kind == "detail":
                            selected_result_scope = payload
                            page, focus = enter("result-detail")
                        elif kind == "previous":
                            page, focus = enter("result-previous")
                        break
                if page == "confirm":
                    if focus == 0:
                        start_sync()
                    page, focus = "home", 0
                    break
                if page == "receive" and current_receipts:
                    if sync_busy:
                        status = "同期中は受信版を反映できません"
                        break
                    selected = current_receipts[focus]
                    try:
                        games = preview(app, *selected)
                    except ERRORS as error:
                        status = message(error)
                    else:
                        page, focus = "apply-confirm", 0
                    break
                if page == "apply-confirm" and focus in (0, 1):
                    if focus == 1:
                        if sync_busy:
                            status = "同期中は受信版を反映できません"
                        else:
                            scope, receipt = selected
                            modal_busy, status = True, "セーブを保全して照合中…"
                            work(lambda progress: apply(app, scope, receipt), "反映と照合が完了しました")
                    page, focus = "home", 0
                    break
                if page == "prefs":
                    if focus == 0:
                        if sync_busy:
                            status = "同期中はアカウント設定を変更・参照できません"
                        else:
                            page, focus = enter("account")
                    elif focus == 1:
                        storage = storage_rows()
                        page, focus = enter("storage")
                    else:
                        if sync_busy:
                            status = "同期中はドライブ参照・接続先変更を行えません"
                        else:
                            browser, page_tokens = None, (None,)
                            page, focus = enter("folder-browser")
                            open_folder(None, (None,), None)
                    break
                if page == "folder-browser":
                    action = folder_actions[focus]
                    if action is None:
                        continue
                    kind, selected_id = action
                    target = browser.trail[-1].id if browser and browser.trail else None
                    identity = browser.identity if browser else None
                    if kind == "root":
                        open_folder(None, (None,), None)
                    elif kind == "open":
                        open_folder(selected_id, (None,), identity)
                    elif kind == "next":
                        open_folder(target, (*page_tokens, browser.next_token), identity)
                    elif kind == "previous":
                        open_folder(target, page_tokens[:-1], identity)
                    elif kind == "details":
                        page, focus = enter("folder-details")
                    elif kind == "destination":
                        if sync_busy:
                            status = "同期中は同期先を変更できません"
                            break
                        destination = None
                        page, focus = enter("destination-preview")
                        modal_busy, status = True, "同期先の配置と権限を照合中…"

                        def preview_destination(progress):
                            nonlocal destination
                            destination = destination_change(app, target, identity, progress=progress)

                        work(preview_destination, "")
                    else:
                        open_folder(target, (None,), identity)
                    break
                if page == "destination-preview":
                    if focus == 0:
                        page, focus = navigation.pop()
                        break
                    if destination is not None and focus == len(rows) - 1 and destination.before != destination.after:
                        if sync_busy:
                            status = "同期中は同期先を変更できません"
                            break
                        accepted = destination
                        page, focus = navigation.pop()
                        modal_busy = True
                        status = "復帰先を再照合中…" if accepted.returning else "同期先を再照合中…"
                        done_message = (
                            "以前の同期先に復帰しました。同期は手動で開始してください"
                            if accepted.returning
                            else "同期先を変更しました。同期は手動で開始してください"
                        )
                        work(lambda progress: destination_change(app, accepted.selected[-1].id,
                                                                 accepted.identity, accepted, progress=progress),
                             done_message)
                        break
                if page == "account":
                    if sync_busy:
                        status = "同期中は認証設定を変更できません"
                        break
                    if focus in (0, 2):
                        connection_rows = ["確認中…"]
                        page, focus = enter("connection")
                        modal_busy, status = True, "接続確認中…"
                        work(check_connection, "ローカル試験の設定を確認しました" if app.lab is not None
                             else "Google Drive に接続できました")
                    elif focus == 1:
                        import_ticket = None
                        page, focus = enter("auth-import-confirm")
                        modal_busy, status = True, "取り込み前の照合中…"
                        work(inspect_import, "アカウントと同期先が一致しました")
                    else:
                        page, focus = enter("auth-disconnect-confirm")
                        status = ""
                    break
                if page in ("auth-import-confirm", "auth-disconnect-confirm"):
                    if focus == 0 or (focus == 1 and (page == "auth-disconnect-confirm" or import_ticket is not None)):
                        if focus == 1:
                            if sync_busy:
                                status = "同期中は認証設定を変更できません"
                            else:
                                modal_busy, status = True, "認証設定を確認中…"
                                if page == "auth-import-confirm":
                                    ticket = import_ticket
                                    work(lambda progress: import_settings(app, ticket), "認証設定を取り込みました")
                                else:
                                    work(lambda progress: disconnect(app), "この端末の認証を解除しました")
                        import_ticket = None
                        page, focus = navigation.pop()
                        break
        sleep(0.05)
    finally:
        if sync_thread is not None:
            sync_thread.join()


def gui_lock(root):
    import fcntl

    descriptor = os.open(root / "gui.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(descriptor)
        raise
    return descriptor


def upgrade_unstarted_layout(root):
    if root.name != "google-drive-sync-production":
        return
    plain_chain(Path(root.anchor), root)
    require(os.name == "posix" and root.stat().st_mode & 0o077 == 0,
            "管理フォルダーの権限を 700 にしてください")
    path = root / "profile.json"

    def uses_legacy_layout(profile):
        require(all(isinstance(scope.get("remote"), str) for scope in profile["scopes"]),
                "Drive 側の対応付けを確認してください")
        return any(scope["remote"].startswith("Gaming/") for scope in profile["scopes"])

    if not uses_legacy_layout(read(path)):
        return
    with exclusive(root):
        profile = read(path)
        if not uses_legacy_layout(profile):
            return
        device = safe_slug(profile["device"])
        require(not (root / device).exists() and not (root / "pending.json").exists(),
                "旧本番の同期状態を保全し、新しい管理領域で設定してください")
        scopes = [scope | {"remote": scope["remote"].removeprefix("Gaming/")} for scope in profile["scopes"]]
        durable(path, profile | {"scopes": scopes})


def upgrade_default_profile(app):
    if app.root.name != "google-drive-sync-production":
        return app
    template_path = Path(__file__).with_name("profile.production.example.json")
    template = read(template_path)
    candidate = {s["id"]: s for s in template["scopes"]}
    previous = candidate.keys() - {"roms-ps1"}
    legacy = {key for key in previous if candidate[key].get("format") != "pickles"}
    legacy.update(("pickles-mgba-saves", "pickles-mgba-states"))
    current = {s["id"] for s in app.scopes}
    if (current not in (previous, legacy, legacy | {"roms-ps1"}) or
            app.profile["device"] != template["device"] or any(
            any(scope[key] != candidate[scope["id"]][key] for key in ("local", "remote"))
            for scope in app.scopes)):
        return app
    scopes = app.scopes + [scope for scope in template["scopes"] if scope["id"] not in current]
    with exclusive(app.root):
        profile = read(app.root / "profile.json")
        if profile == app.profile:
            durable(app.root / "profile.json", profile | {"scopes": scopes})
    return App(app.root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--sdl", default="libSDL2-2.0.so.0")
    parser.add_argument("--ttf", default="libSDL2_ttf-2.0.so.0")
    args = parser.parse_args()
    try:
        root = args.root.absolute()
        upgrade_unstarted_layout(root)
        app = upgrade_default_profile(App(root))
        app = upgrade_discovered_scopes(app)
    except ERRORS as error:
        app, status = None, message(error)
    else:
        status = ""
    try:
        descriptor = gui_lock(app.root) if app else None
    except (OSError, ImportError):
        parser.exit(1, "別の画面が実行中か、管理フォルダーを使用できません\n")
    try:
        if app:
            from account_settings import recover_on_startup

            try:
                recover_on_startup(app.root)
            except ERRORS as error:
                status = message(error)
        fallback = "/usr/share/fonts/truetype/noto/NotoSansJP-VF.ttf"
        font = app.profile.get("font", fallback) if app else fallback
        api = sdl_api(args.sdl)
        check(api, api.SDL_Init(0x20 | 0x2000) == 0)
        window = api.SDL_CreateWindow(b"Google Drive Sync", 0, 0, WIDTH, HEIGHT, 0)
        check(api, window)
        controllers = [api.SDL_GameControllerOpen(i) for i in range(api.SDL_NumJoysticks())
                       if api.SDL_IsGameController(i)]
        try:
            screen = Screen(api, window, args.ttf, font)
            try:
                run(screen, app, status)
            finally:
                screen.close()
        finally:
            for controller in filter(None, controllers):
                api.SDL_GameControllerClose(controller)
            api.SDL_DestroyWindow(window)
            api.SDL_Quit()
    except ERRORS:
        parser.exit(1, "SDL2・SDL2_ttf・日本語フォントを確認してください\n")
    finally:
        if descriptor is not None:
            os.close(descriptor)


if __name__ == "__main__":
    main()
