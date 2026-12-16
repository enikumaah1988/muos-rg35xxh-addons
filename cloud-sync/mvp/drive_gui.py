"""640×480 の SDL2 アプリ。方向キーと A/B/X で操作する。"""
import argparse
from collections import Counter
import ctypes as c
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import shutil
import subprocess
from threading import Thread
from time import sleep

from drive_sync import (
    App, classify_scope_outcome, durable, exclusive, message, normalize_run_record,
    plain_chain, read, require, safe_slug, summarize_scope_counts, sync_lock_active,
)
from muos_catalog import SYSTEM_LABELS, discover_platform_state, upgrade_discovered_scopes
from ui_theme import Color, HEIGHT, Rect, Screen, Surface, WIDTH, find_fonts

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
        return {11: "up", 12: "down", 13: "left", 14: "right", 0: "accept", 1: "back", 2: "details"}.get(
            event.controller.button)
    if event.kind == KEY_DOWN and not event.key.repeat:
        return {
            82: "up", 81: "down", 80: "left", 79: "right",
            4: "accept", 5: "back", 27: "details", 40: "accept", 41: "back",
        }.get(event.key.scancode)
    return None


MENU = ["同期開始", "同期対象", "同期結果", "セーブデータの反映待ち", "設定"]
ERRORS = (RuntimeError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError)
SYSTEMS = SYSTEM_LABELS
CATEGORIES = {"roms": "ROM", "saves": "ゲーム内セーブ", "states": "セーブステート",
              "artwork": "ゲーム画像", "metadata": "ゲーム説明"}
OTHER_CATEGORIES = {"bios": "BIOS", "configs": "ゲーム個別設定"}
LEGACY_VF_FONT = "/usr/share/fonts/truetype/noto/NotoSansJP-VF.ttf"


def resolve_app_font(custom_font, reg_font):
    """旧VFテンプレート既定値の互換回避を行いつつ有効な日本語フォントを返す。"""
    if custom_font and Path(custom_font).is_file():
        custom = Path(custom_font)
        if str(custom) != LEGACY_VF_FONT and custom.name.lower() != "notosansjp-vf.ttf":
            return custom
        if "vf" in reg_font.name.lower():
            return custom
    return reg_font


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


def wrap_text(value, width=36):
    text = str(value)
    if not text:
        return [""]
    chunks = [text[index:index+width] for index in range(0, len(text), width)]
    if len(chunks) >= 2 and len(chunks[-1]) == 1 and len(chunks[-2]) >= 4:
        chunks[-1] = chunks[-2][-1] + chunks[-1]
        chunks[-2] = chunks[-2][:-1]
    return chunks


def format_report_detail(report, skip_status=False):
    lines = [] if skip_status else [report["status"], "対象  " + report["scope"]]
    lines.extend("競合  " + name for name in report.get("conflicts", []))
    locations = [("端末", "local"), ("Drive", "remote"),
                 ("端末の退避先", "local_backup"), ("Drive の退避先", "drive_backup")]
    if "conflict_archive" in report:
        locations.insert(0, ("競合版の保全先", "conflict_archive"))
    for label, key in locations:
        if key not in report or report[key] in (None, "", "-"):
            continue
        lines.extend([label, *wrap_text(str(report[key]), 36)])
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


OUTCOME_DISPLAY = {
    "synced": ("通常同期完了", "●"),
    "unchanged": ("変更なし（同期省略）", "－"),
    "pending_apply": ("反映待ち", "◆"),
    "stopped": ("停止", "▲"),
    "failed": ("失敗", "×"),
    "not_run": ("未実施", "○"),
    "running": ("処理中", "◎"),
    "queued": ("処理待ち", "○"),
}


def format_scope_badge(entry):
    """範囲の内部分類から UI 表示用のアイコンとバッジ文言を返す。"""
    outcome = classify_scope_outcome(entry)
    label, icon = OUTCOME_DISPLAY.get(outcome, ("-", "·"))
    stage = entry.get("stage", "") if isinstance(entry, dict) else ""
    if outcome == "unchanged":
        return icon, "変更なし: 同期省略"
    if outcome == "not_run":
        return icon, f"未実施: {stage}" if stage == "未実施で停止" else "未実施"
    if outcome == "pending_apply":
        return icon, "反映待ち"
    if outcome == "queued":
        return icon, "処理待ち"
    if outcome == "running":
        return icon, f"処理中: {stage}" if stage else "処理中"
    state = entry.get("state") if isinstance(entry, dict) else None
    return icon, (label if not stage or stage in (label, state, "成功") else f"{label}: {stage}")


def progress_summary(cur):
    """正規化済み実行レコードの counts（正本: scopes）から進捗表示値を計算する。"""
    scopes_list = (cur or {}).get("scopes", []) if isinstance(cur, dict) else []
    counts = (cur.get("counts") if isinstance(cur, dict) and isinstance(cur.get("counts"), dict)
              else summarize_scope_counts(scopes_list))
    total = counts.get("total", len(scopes_list))
    done = counts.get("synced", 0) + counts.get("unchanged", 0) + counts.get("pending_apply", 0)
    stopped = counts.get("stopped", 0) + counts.get("failed", 0) + counts.get("not_run", 0)
    ratio = (done / total) if total > 0 else 0.0
    line = (
        f"完了 {counts.get('synced', 0)}  省略 {counts.get('unchanged', 0)}  "
        f"待 {counts.get('queued', 0)}  反映 {counts.get('pending_apply', 0)}  止 {stopped}"
    )
    return total, done, ratio, line


def result_detail_rows(entry):
    if not entry:
        return ["詳細は記録されていません"]
    outcome_label = OUTCOME_DISPLAY.get(classify_scope_outcome(entry), (entry.get("state", "-"), ""))[0]
    lines = [f"状態  {outcome_label}"]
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
    return normalize_run_record(run_data, active, pending_exists)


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
        rows.extend(wrap_text("状態ファイル（sync-status.json）を更新できなかったため最新の同期結果を確定表示できません", 34))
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
                for chunk in wrap_text(str(run_data["summary"]), 34):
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
                _, badge = format_scope_badge(entry)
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


def storage_metrics():
    """SD1 / SD2 の表示行と使用率 (0.0..1.0 または None) を返す。"""
    metrics = []
    for label, location in (("SD1", "/mnt/mmc"), ("SD2", "/mnt/sdcard")):
        try:
            if not os.path.ismount(location):
                metrics.append((f"{label}: 未マウント", None))
                continue
            usage = shutil.disk_usage(location)
        except OSError:
            metrics.append((f"{label}: 未確認", None))
        else:
            gib = 1024 ** 3
            used = max(0, usage.total - usage.free)
            ratio = (used / usage.total) if usage.total > 0 else 0.0
            metrics.append((f"{label}: 空き {usage.free / gib:.1f} / {usage.total / gib:.1f} GiB", ratio))
    return metrics


def system_folder_labels(scopes):
    """各システムキーに対する表示名（実 ROM 同期フォルダ末尾名）を返す。"""
    labels = {}
    for scope in scopes or ():
        parts = scope.get("remote", "").removeprefix("Gaming/").split("/")
        if parts and parts[0] == "roms" and len(parts) > 1:
            local = scope.get("local")
            if isinstance(local, str) and local:
                labels[parts[1]] = Path(local).name or "未確認"
    return labels


def receipt_kind(app, scope):
    """反映待ち範囲がゲーム内セーブかセーブステートかを返す。"""
    cat = ""
    if app and callable(getattr(app, "remote_category", None)):
        try:
            cat = app.remote_category(scope)
        except ERRORS:
            cat = ""
    if not cat:
        remote = scope.get("remote", "") if isinstance(scope, dict) else ""
        cat = remote.removeprefix("Gaming/").split("/")[0] if remote else ""
    if cat == "states" or (isinstance(scope, dict) and str(scope.get("id", "")).endswith("-states")):
        return "states"
    return "saves"


def receipt_counts(app, receipts):
    """反映待ちリストをゲーム内セーブ件数とセーブステート件数に分けて集計する。"""
    if isinstance(receipts, int):
        return max(0, receipts), 0
    save_n = sum(1 for scope, _ in (receipts or ()) if receipt_kind(app, scope) != "states")
    state_n = sum(1 for scope, _ in (receipts or ()) if receipt_kind(app, scope) == "states")
    return save_n, state_n


def pending_wait_label(app, receipts, menu=False):
    """反映待ちがある場合のみホームの案内文・メニュー項目を返し、ない場合は空文字を返す。"""
    save_n, state_n = receipt_counts(app, receipts)
    total = save_n + state_n
    if total == 0:
        return ""
    if state_n == 0:
        return f"セーブデータの反映待ち ({total} 件)" if menu else f"反映待ち: ゲーム内セーブ {save_n} 件"
    if save_n == 0:
        return f"セーブステートの反映待ち ({total} 件)" if menu else f"反映待ち: セーブステート {state_n} 件"
    return f"セーブ・ステートの反映待ち ({total} 件)" if menu else f"反映待ち: セーブ {save_n} / ステート {state_n} 件"


def pending_post_sync_hint(app, receipts):
    """同期直後の反映待ち通知文をセーブ／ステートの別に応じて返す。"""
    save_n, state_n = receipt_counts(app, receipts)
    if save_n and state_n:
        return "セーブデータ・ステートの反映待ちがあります"
    if state_n:
        return "セーブステートの反映待ちがあります"
    return "セーブデータの反映待ちがあります"


def app_info_rows(app):
    """設定画面および詳細で表示するアプリ情報を返す。"""
    is_prod = bool(app and getattr(app, "root", None) and app.root.name == "google-drive-sync-production")
    cfg = str(app.root) if app and getattr(app, "root", None) else "未指定"
    font_label = "Noto Sans JP (OFL)"
    try:
        reg, med = find_fonts()
        custom_font = app.profile.get("font") if app and isinstance(getattr(app, "profile", None), dict) else None
        effective = resolve_app_font(custom_font, reg)
        med_info = f" / M: {med.name}" if med != effective else " / M: Regular共用"
        font_label = f"R: {effective.name}{med_info}"
    except FileNotFoundError:
        pass
    rows = ["アプリ  GoogleDriveSync"]
    if not is_prod:
        rows.append("実行モード  試験環境")
    rows.extend([
        f"管理領域  {cfg}",
        "エンジン  Python / SDL2 / SDL2_ttf / rclone",
        f"フォント  {font_label}",
        "アイコン  gdrivesync (クラウド＋双方向矢印)",
    ])
    return rows


def home_dashboard_data(app, status_data, sync_active, sync_progress, receipts, disk_metrics, folder_labels):
    """UI-01 ホーム画面の左右情報カードおよび同期中サマリーを構築する。"""
    profile = app.profile if app and isinstance(getattr(app, "profile", None), dict) else {}
    root = getattr(app, "root", None)
    pending_exists = isinstance(root, Path) and (root / "pending.json").exists()
    cur = _normalize_run(status_data.get("current"), sync_active, pending_exists) if isinstance(status_data, dict) else None
    prev = _normalize_run(status_data.get("previous"), False, pending_exists) if isinstance(status_data, dict) else None

    if sync_active:
        total, done, ratio, count_line = progress_summary(cur)
        left_lines = [
            f"同期実行中  ({done}/{total})" if total else "同期実行中",
            sync_progress or (cur or {}).get("summary", "処理中…"),
            f"開始: {(cur or {}).get('started_at') or '記録中'}",
            count_line,
        ]
        right_lines = ["同期対象・容量"]
        bars = [None, None, ratio]
        right_lines.append(f"有効範囲: {sum(1 for s in app.scopes if s.get('enabled'))} 件" if app else "有効範囲: 0 件")
        right_lines.append("進行状況（範囲数基準）")
        right_lines.append(disk_metrics[1][0] if len(disk_metrics) > 1 else "SD2: 未確認")
        bars.append(disk_metrics[1][1] if len(disk_metrics) > 1 else None)
        return left_lines, right_lines, bars

    if app and getattr(app, "lab", None) is not None:
        dest_text = "ローカル試験"
    elif profile.get("production_root_id"):
        dest_text = f"同期先 ID …{str(profile['production_root_id'])[-8:]}"
    else:
        dest_text = "同期先 未設定"

    if app and getattr(app, "lab", None) is not None:
        auth_text = "認証: ローカル試験"
    elif isinstance(root, Path) and (root / "rclone.conf").is_file() and (root / "rclone.conf").stat().st_size > 0:
        auth_text = "認証: 設定済み"
    else:
        auth_text = "認証: 未設定"

    report_root = getattr(app, "report_root", None)
    unconfirmed = read_status_unconfirmed(report_root) if isinstance(report_root, Path) else None
    if (isinstance(unconfirmed, dict) or (app and getattr(app, "_status_recording_failed", False))):
        stamp = (unconfirmed.get("recorded_at") or unconfirmed.get("started_at")) if isinstance(unconfirmed, dict) else None
        exec_text = f"最終実行: 結果未確認 ({stamp})" if stamp else "最終実行: 結果未確認"
        last_success = _preserved_last_success(status_data, cur, prev, unconfirmed)
        succ_text = f"最終成功: {last_success or '未成功'}"
    elif isinstance(cur, dict):
        exec_text = f"最終実行: {cur.get('state', '-')} ({_run_time_label(cur)})"
        last_success = _preserved_last_success(status_data, cur, prev, unconfirmed)
        succ_text = f"最終成功: {last_success or '未成功'}"
    else:
        exec_text = "最終実行: 未実行"
        succ_text = "最終成功: 未成功"

    left_lines = [f"{dest_text}  ({auth_text.replace('認証: ', '')})", exec_text, succ_text]
    wait_line = pending_wait_label(app, receipts, menu=False)
    if wait_line:
        left_lines.append(wait_line)

    scopes = app.scopes if app else []
    groups = scope_groups(scopes)
    active_systems = sum(1 for cats in groups.values() if any(scopes[i].get("enabled") for idxs in cats.values() for i in idxs))
    counts = {"roms": 0, "saves": 0, "artwork": 0, "metadata": 0}
    for s in scopes:
        if not s.get("enabled"):
            continue
        cat = s.get("remote", "").removeprefix("Gaming/").split("/")[0]
        if cat in ("saves", "states"):
            counts["saves"] += 1
        elif cat in counts:
            counts[cat] += 1
    right_lines = [
        f"対象機種: {active_systems} / {len(groups)} 機種",
        f"ROM {counts['roms']} · 保存 {counts['saves']} · 画像 {counts['artwork']} · 説明 {counts['metadata']}",
        disk_metrics[0][0] if disk_metrics else "SD1: 未確認",
        disk_metrics[1][0] if len(disk_metrics) > 1 else "SD2: 未確認",
    ]
    bars = [None, None, disk_metrics[0][1] if disk_metrics else None, disk_metrics[1][1] if len(disk_metrics) > 1 else None]
    return left_lines, right_lines, bars


def matrix_cell(scopes, indices, unsupported_reason=None):
    """UI-03 マトリクス 1 セル分の (表示テキスト, 種別) を返す。"""
    if not indices:
        return ("－", "unsupported") if not unsupported_reason else ("－ 非対応", "unsupported")
    count = sum(1 for i in indices if scopes[i].get("enabled"))
    if count == len(indices):
        return ("● ON", "on")
    if count > 0:
        return ("◐ 一部", "partial")
    return ("○ OFF", "off")


def run(screen, app, initial_status=""):
    page, focus, status, modal_busy = "home", 0, initial_status, False
    from account_settings import INBOX, disconnect, import_settings
    from destination_settings import destination_change
    from drive_browser import folder_page
    from pickles_apply import apply, preview, received
    import time

    queue = SimpleQueue()
    sync_queue = SimpleQueue()
    sync_busy, sync_thread, sync_progress, sync_started_mono = False, None, "", 0.0
    current_receipts = []
    selected = None
    games = []
    system, category = None, None
    scope_path = None
    scope_col = 0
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
    folder_labels = system_folder_labels(app.scopes if app else ())
    disk_at, disk_cache = 0.0, []
    receipts_cache = []

    def refresh_receipts():
        nonlocal receipts_cache
        if app and isinstance(getattr(app, "report_root", None), Path) and isinstance(getattr(app, "profile", None), dict):
            try:
                receipts_cache = received(app)
                return
            except ERRORS:
                pass
        receipts_cache = []

    refresh_receipts()

    def enter(target):
        navigation.append((page, focus, scope_col if page == "scopes" else None))
        return target, 0

    def pop_nav():
        nonlocal scope_col
        if not navigation:
            return "home", 0
        prev_page, prev_focus, prev_col = navigation.pop()
        if prev_page == "scopes" and prev_col is not None:
            scope_col = prev_col
        return prev_page, prev_focus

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
        nonlocal sync_busy, sync_thread, sync_progress, sync_started_mono, status
        if sync_busy:
            status = "現在は同期中です。完了後に再実行してください"
            return
        sync_busy, sync_progress, sync_started_mono, status = True, "準備中…", time.monotonic(), ""

        def run_sync():
            try:
                app.sync(lambda text: sync_queue.put(("progress", text)))
                pending_now = received(app)
                msg = pending_post_sync_hint(app, pending_now) if pending_now else "同期が完了しました"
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
                    refresh_receipts()
        except Empty:
            pass
        try:
            while True:
                kind, payload = sync_queue.get_nowait()
                if kind == "progress":
                    sync_progress = payload
                elif kind == "done":
                    sync_busy, sync_progress, sync_thread, status = False, "", None, payload
                    refresh_receipts()
        except Empty:
            pass
        now_mono = time.monotonic()
        if now_mono - disk_at >= 5.0 or not disk_cache:
            disk_cache = storage_metrics()
            disk_at = now_mono

        root_path = getattr(app, "root", None)
        report_path = getattr(app, "report_root", None)
        safe_status = read_sync_status(report_path) if isinstance(report_path, Path) else None
        sync_active_now = sync_busy or (isinstance(root_path, Path) and sync_lock_active(root_path))
        mode_text = "" if isinstance(root_path, Path) and root_path.name == "google-drive-sync-production" else "試験"
        view = {"layout": "list", "mode": mode_text, "busy": modal_busy, "badge": "同期中" if sync_active_now else ""}
        home_targets = ()

        if page == "home":
            title = "メニュー" if not mode_text else "試験用メニュー"
            left_lines, right_lines, bars = home_dashboard_data(
                app, safe_status, sync_active_now, sync_progress, receipts_cache, disk_cache, folder_labels
            )
            pending_row = pending_wait_label(app, receipts_cache, menu=True)
            if sync_busy:
                if receipts_cache:
                    home_targets = ("sync-progress", "scopes", "result", "receive", "prefs")
                    rows = ["同期状況", "同期対象", "同期結果", pending_row, "設定"]
                else:
                    home_targets = ("sync-progress", "scopes", "result", "prefs")
                    rows = ["同期状況", "同期対象", "同期結果", "設定"]
            else:
                if receipts_cache:
                    home_targets = ("confirm", "scopes", "result", "receive", "prefs")
                    rows = ["同期開始", "同期対象", "同期結果", pending_row, "設定"]
                else:
                    home_targets = ("confirm", "scopes", "result", "prefs")
                    rows = ["同期開始", "同期対象", "同期結果", "設定"]
            view.update({
                "layout": "home",
                "left_lines": left_lines,
                "right_lines": right_lines,
                "bars": bars,
                "controls": "↑↓ 選択   A 決定   B 終了" if not sync_busy else "↑↓ 選択   A 決定（同期中は終了不可）",
            })
        elif page in ("confirm", "app-info"):
            if page == "confirm":
                title, rows = "ゲーム終了と同期対象を確認してください", ["同期を開始", "戻る"]
                view.update({"layout": "list", "actionable": [True, True]})
            else:
                title, rows = "アプリ情報", app_info_rows(app)
                view.update({"layout": "list", "actionable": [False] * len(rows), "controls": "↑↓ スクロール   B 戻る"})
        elif page == "prefs":
            title = "設定"
            cards = [
                ("Google Drive", "認証状態・取り込み・解除"),
                ("ストレージ", "SD1 / SD2 容量と保存先"),
                ("接続診断", "Drive 接続確認を実行"),
                ("同期先", "マイドライブ参照・変更・復帰"),
            ]
            rows = [name for name, _ in cards]
            view.update({
                "layout": "prefs-grid",
                "cards": cards,
                "info_lines": app_info_rows(app)[:4],
                "controls": "↑↓←→ カテゴリ選択   A 決定   X アプリ詳細   B 戻る",
            })
        elif page == "sync-progress":
            title = "同期状況モニター"
            unconfirmed = read_status_unconfirmed(report_path) if isinstance(report_path, Path) else None
            unconfirmed_state = (not sync_active_now) and (
                isinstance(unconfirmed, dict) or bool(getattr(app, "_status_recording_failed", False))
            )
            if unconfirmed_state:
                summary_lines = [
                    "進捗: 結果未確認",
                    "未確認のため完了・変更なしの集計を確定できません",
                    "同期結果画面から状態を確認してください",
                ]
                rows = ["今回  結果未確認（sync-status.json の更新に失敗）"]
                result_actions = [None]
                ratio = 0.0
            else:
                cur = _normalize_run(
                    (safe_status or {}).get("current"), sync_active_now,
                    isinstance(root_path, Path) and (root_path / "pending.json").exists(),
                ) if isinstance(safe_status, dict) else None
                scopes_list = (cur or {}).get("scopes", []) if isinstance(cur, dict) else []
                total, done, ratio, count_line = progress_summary(cur)
                elapsed_sec = int(max(0, time.monotonic() - sync_started_mono)) if sync_busy and sync_started_mono else 0
                elapsed_text = f"{elapsed_sec // 60:02d}:{elapsed_sec % 60:02d}" if sync_busy else "-"
                summary_lines = [
                    f"進捗: {done}/{total} 範囲   経過: {elapsed_text}" if total else f"経過: {elapsed_text}   {sync_progress or '準備中'}",
                    count_line,
                    sync_progress or (cur or {}).get("summary", "同期状態を確認しています"),
                ]
                rows, result_actions = [], []
                for entry in scopes_list:
                    icon, badge = format_scope_badge(entry)
                    rows.append(f"{icon} {entry.get('label', entry.get('id', '-'))}  [{badge}]")
                    result_actions.append(("detail", entry))
                if not rows:
                    rows = [sync_progress or "同期対象を準備しています…"]
                    result_actions = [None]
            view.update({
                "layout": "dashboard-list",
                "summary_lines": summary_lines,
                "progress_bar": ratio,
                "actionable": [a is not None for a in result_actions],
                "controls": "↑↓ スクロール   A 詳細   B 戻る",
            })
        elif page == "receive":
            save_n, state_n = receipt_counts(app, current_receipts)
            if save_n and not state_n:
                title = "反映待ちのゲーム内セーブ"
            elif state_n and not save_n:
                title = "反映待ちのセーブステート"
            else:
                title = "セーブデータ等の反映待ち"
            rows = [scope.get("label", scope["id"]) for scope, _ in current_receipts]
            if not rows:
                rows = ["未反映のデータはありません"]
                if app:
                    try:
                        last = read(app.report_root / "pickles-last-apply.json")
                    except FileNotFoundError:
                        pass
                    else:
                        rows += ["前回の保全先", *[last["backup"][i:i+43] for i in range(0, len(last["backup"]), 43)]]
        elif page == "apply-confirm":
            noun = "セーブステート" if receipt_kind(app, selected[0]) == "states" else "ゲーム内セーブ"
            title = f"{noun}を端末へ反映しますか？"
            rows = [
                "戻る",
                f"この{noun}を反映する",
                "Drive から同期済みです。誤上書き防止のため確認後に反映します",
                f"現在の{noun}は退避してから上書き反映します",
                selected[0].get("label", selected[0]["id"]),
                *["対象ゲーム  " + name.rsplit("/", 1)[-1] for name in games],
            ]
            view["actionable"] = [True, True] + [False] * (len(rows) - 2)
        elif page == "scopes":
            title = "同期対象  ·  機種一覧"
            matrix_cols = ("roms", "saves", "states", "artwork", "metadata")
            def _sys_status(key):
                indices = [idx for indices in groups[key].values() for idx in indices]
                if not indices and unsupported.get(key):
                    return "未対応"
                return scope_status(app.scopes, indices)
            active_total = sum(1 for scope in app.scopes if scope["enabled"]) if app else 0
            top_actions = ["全機種を種別ごとに一括設定", f"有効な同期対象を確認 ({active_total} 件)"]
            matrix_rows = []
            rows = list(top_actions)
            for key in systems:
                fname = folder_labels.get(key, "未確認")
                rows.append(f"{fname}  {_sys_status(key)}")
                cells = [(fname, "sys")] + [
                    matrix_cell(app.scopes, groups[key].get(cat, []), unsupported.get(key, {}).get(cat))
                    for cat in matrix_cols
                ]
                matrix_rows.append({"key": key, "cells": cells})
            if focus < len(top_actions):
                scope_col = 0
            view.update({
                "layout": "matrix",
                "top_actions": top_actions,
                "matrix_rows": matrix_rows,
                "col": scope_col,
                "controls": "↑↓←→ 移動   A 切替/開く   X 詳細   B 戻る",
            })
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
            view.update({"actionable": [False] * len(rows), "controls": "↑↓ スクロール   B 戻る"})
        elif page == "connection":
            title, rows = "Google Drive", connection_rows
            view.update({"actionable": [False] * len(rows), "controls": "↑↓ スクロール   B 戻る"})
        elif page == "account":
            title, rows = "アカウント設定", ["接続・OAuth情報", "認証設定の取り込み", "認証解除"]
        elif page == "auth-import-confirm":
            title = "同じアカウントと同期先の認証設定を取り込む"
            rows = ["戻る", "認証設定を切り替える"] if import_ticket is not None else ["戻る", INBOX]
            view.update({"actionable": [True, import_ticket is not None]})
        elif page == "auth-disconnect-confirm":
            title = "端末内の認証情報を解除しますか？"
            rows = ["戻る", "この端末の認証を解除", "同期状態とゲームデータは保持されます",
                    "Google側の権限取り消しは別途行います"]
            view.update({"actionable": [True, True, False, False]})
        elif page == "storage":
            title, rows = "ストレージ容量", storage
            view.update({"actionable": [False] * len(rows), "controls": "↑↓ スクロール   B 戻る"})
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
            view.update({"actionable": [False] * len(rows), "controls": "↑↓ スクロール   B 戻る"})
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
                    sync_active=sync_active_now,
                    status_failed=getattr(app, "_status_recording_failed", False))
                view.update({
                    "layout": "dashboard-list",
                    "summary_lines": rows[:3],
                    "actionable": [a is not None for a in result_actions],
                    "controls": "↑↓ 選択   A 範囲詳細   B 戻る",
                })
            else:
                rows, result_actions = ["設定ファイルを確認してください"], [None]
        elif page == "result-detail":
            title = (selected_result_scope.get("label", selected_result_scope.get("id", "範囲の結果詳細"))
                     if selected_result_scope else "範囲の結果詳細")
            rows = result_detail_rows(selected_result_scope)
            result_actions = [None] * len(rows)
            view.update({"actionable": [False] * len(rows), "controls": "↑↓ スクロール   B 戻る"})
        else:
            title = "同期結果"
            if app:
                rows, result_actions = result_view(
                    app.root, app.report_root,
                    sync_active=sync_active_now,
                    status_failed=getattr(app, "_status_recording_failed", False))
                view.update({
                    "layout": "dashboard-list",
                    "summary_lines": rows[:4],
                    "actionable": [a is not None for a in result_actions],
                    "controls": "↑↓ 選択   A 詳細   B 戻る",
                })
            else:
                rows, result_actions = ["設定ファイルを確認してください"], [None]
        if rows and focus >= len(rows):
            focus = len(rows) - 1
        hint = status or (f"同期中  {sync_progress}" if sync_busy else "")
        hint_level = None
        if page == "folder-browser" and not hint and folder_actions[focus] is not None:
            kind, folder_id = folder_actions[focus]
            if kind == "open":
                hint = "選択中のID末尾  " + folder_id[-12:]
                hint_level = "info"
        view.update({
            "title": title,
            "rows": rows,
            "focus": focus,
            "hint": hint,
            "hint_level": hint_level,
        })
        if callable(getattr(type(screen), "draw_view", None)):
            screen.draw_view(view)
        else:
            screen.draw(title, rows, focus, hint, modal_busy)
        while screen.api.SDL_PollEvent(c.byref(event)):
            if modal_busy:
                continue
            value = "back" if event.kind == 0x100 else command(event)
            if value in ("up", "down"):
                if page == "prefs":
                    focus = focus ^ 2
                else:
                    focus = (focus + (1 if value == "down" else -1)) % len(rows)
                    if page == "scopes" and focus < 2:
                        scope_col = 0
            elif value in ("left", "right"):
                if page == "scopes":
                    if focus < 2:
                        focus = 1 - focus
                    else:
                        scope_col = (scope_col + (1 if value == "right" else -1)) % 6
                elif page == "prefs":
                    focus = focus ^ 1
            elif value == "details" and app:
                if page == "prefs":
                    page, focus = enter("app-info")
                    break
                if page == "scopes":
                    if focus < 2:
                        status = "下の機種行を選ぶと詳細を確認できます"
                    else:
                        system = systems[focus - 2]
                        if scope_col == 0:
                            page, focus = enter("scope-details")
                        else:
                            category = ("roms", "saves", "states", "artwork", "metadata")[scope_col - 1]
                            cat_idxs = groups[system].get(category, [])
                            if not cat_idxs:
                                status = unsupported.get(system, {}).get(category, "未対応の範囲です")
                            elif len(cat_idxs) == 1:
                                scope_path = cat_idxs[0]
                                page, focus = enter("scope-path")
                            else:
                                page, focus = enter("scope-items")
                    break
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
                page, focus = pop_nav()
                break
            elif value == "accept" and app:
                if page == "home":
                    target_page = home_targets[focus]
                    if sync_busy and target_page == "receive":
                        status = "同期中は反映操作を実行できません"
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
                    if focus == 0:
                        page, focus = enter("scope-all-types")
                    elif focus == 1:
                        page, focus = enter("scope-active")
                    else:
                        system = systems[focus - 2]
                        if scope_col == 0:
                            page, focus = enter("scope-types")
                        else:
                            category = ("roms", "saves", "states", "artwork", "metadata")[scope_col - 1]
                            cat_idxs = groups[system].get(category, [])
                            if not cat_idxs:
                                status = "未対応の範囲は有効化できません"
                            elif len(cat_idxs) == 1:
                                if sync_busy:
                                    status = "同期中は同期対象を変更できません"
                                else:
                                    try:
                                        app.toggle(cat_idxs[0])
                                    except ERRORS as error:
                                        status = message(error)
                            else:
                                page, focus = enter("scope-items")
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
                    page, focus = pop_nav() if navigation else ("scope-all-types", 0)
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
                if page in ("result", "result-previous", "sync-progress") and result_actions:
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
                        status = "同期中は反映操作を実行できません"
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
                            status = "同期中は反映操作を実行できません"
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
                    elif focus == 2:
                        if sync_busy:
                            status = "同期中は接続診断を実行できません"
                        else:
                            connection_rows = ["確認中…"]
                            page, focus = enter("connection")
                            modal_busy, status = True, "接続確認中…"
                            work(check_connection, "ローカル試験の設定を確認しました" if app.lab is not None
                                 else "Google Drive に接続できました")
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
                        page, focus = pop_nav()
                        break
                    if destination is not None and focus == len(rows) - 1 and destination.before != destination.after:
                        if sync_busy:
                            status = "同期中は同期先を変更できません"
                            break
                        accepted = destination
                        page, focus = pop_nav()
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
                    if focus == 0:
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
                        page, focus = pop_nav()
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
        reg_font, med_font = find_fonts()
        custom_font = app.profile.get("font") if app else None
        font = resolve_app_font(custom_font, reg_font)
        api = sdl_api(args.sdl)
        check(api, api.SDL_Init(0x20 | 0x2000) == 0)
        window = api.SDL_CreateWindow(b"Google Drive Sync", 0, 0, WIDTH, HEIGHT, 0)
        check(api, window)
        controllers = [api.SDL_GameControllerOpen(i) for i in range(api.SDL_NumJoysticks())
                       if api.SDL_IsGameController(i)]
        try:
            screen = Screen(api, window, args.ttf, font, med_font)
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
