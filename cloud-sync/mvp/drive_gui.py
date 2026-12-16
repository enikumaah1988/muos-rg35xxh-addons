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
import time
from time import sleep
from types import SimpleNamespace

from drive_sync import (
    App, classify_scope_outcome, durable, exclusive, message, normalize_run_record,
    plain_chain, read, require, safe_slug, summarize_scope_counts, sync_lock_active,
)
from home_status import (
    _evaluate_access_and_notices,
    _has_prior_sync_evidence,
    _invalidate_setting_dependent_parts,
    _safe_state_root,
    _select_last_success,
    _validate_run_record,
    _valid_timestamp,
    collect_home_snapshot,
    format_duration,
    format_short_time,
    lightweight_probe,
    observe_json_file,
    observe_path_state,
    observe_receipts,
    observe_storage,
)
from muos_catalog import SYSTEM_LABELS, discover_platform_state, upgrade_discovered_scopes
from ui_theme import ACCENT, Color, ERR, HEIGHT, MUTED, Rect, Screen, Surface, TEXT, WARN, WIDTH, find_fonts

CONTROLLER_DOWN = 0x651
CONTROLLER_UP = 0x652
KEY_DOWN = 0x300
KEY_UP = 0x301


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


def raw_input_event(event):
    """SDL イベントから実ボタン／キーの (kind, action, code) を抽出する（repeat は無視）。"""
    if event.kind in (CONTROLLER_DOWN, CONTROLLER_UP):
        action = {11: "up", 12: "down", 13: "left", 14: "right", 0: "accept", 1: "back", 2: "details"}.get(
            event.controller.button
        )
        if action:
            return ("down" if event.kind == CONTROLLER_DOWN else "up", action, ("pad", int(event.controller.button)))
    elif event.kind in (KEY_DOWN, KEY_UP):
        if event.kind == KEY_DOWN and event.key.repeat:
            return None
        action = {
            82: "up", 81: "down", 80: "left", 79: "right",
            4: "accept", 5: "back", 27: "details", 40: "accept", 41: "back",
        }.get(event.key.scancode)
        if action:
            return ("down" if event.kind == KEY_DOWN else "up", action, ("key", int(event.key.scancode)))
    return None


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
    started = entry.get("started_at")
    finished = entry.get("finished_at")
    lines.append(f"開始  {started if _valid_timestamp(started) else '不明'}")
    lines.append(f"終了  {finished if _valid_timestamp(finished) else '不明'}")
    if entry.get("error"):
        lines.append("理由")
        lines.extend(wrap_text(str(entry["error"]), 28))
    if isinstance(entry.get("detail"), dict):
        lines.extend(format_report_detail(entry["detail"], skip_status=True))
    return lines


def _normalize_run(run_data, active, pending_exists):
    return normalize_run_record(run_data, active, pending_exists)


def _run_time_label(run_data):
    fin = run_data.get("finished_at")
    if fin is not None:
        return fin if _valid_timestamp(fin) else "日時不明"
    st = run_data.get("started_at")
    if st is not None:
        if not _valid_timestamp(st):
            return "開始時刻不明"
        if run_data.get("state") == "同期中":
            return f"{st} 開始"
        return f"{st} 開始・終了時刻不明"
    return "日時不明"


def _preserved_last_success(status_data, cur, prev, unconfirmed=None, is_unconfirmed=False):
    sel = _select_last_success(status_data, cur, prev, unconfirmed, is_unconfirmed)
    return sel


def _last_success_line(last_success):
    st = last_success.get("status") if isinstance(last_success, dict) else "unknown"
    if st == "confirmed":
        return f"最終成功日時  {last_success.get('at')}"
    if st == "none":
        return "最終成功日時  確認済み成功記録なし"
    return "最終成功日時  不明"


def result_view(root, report_root, previous_only=False, sync_active=None, status_failed=False, *, history=None):
    pending = root / "pending.json"
    plain_root = root if isinstance(root, Path) and root.is_absolute() else None
    pending_st, _, _, _ = observe_path_state(pending, expect="file", plain_root=plain_root)
    pending_exists = pending_st == "present"
    pending_unavailable = pending_st == "unavailable"
    active = sync_lock_active(root) if sync_active is None else bool(sync_active)

    if history is not None:
        h_st = history.get("status")
        cur = history.get("current")
        prev = history.get("previous")
        last_success_obs = history.get("last_success")
        record_unconfirmed = h_st == "unconfirmed"
        unconf_stamp = history.get("unconfirmed_stamp")
        hist_unavailable = h_st == "unavailable"
        hist_unrecorded = h_st == "unrecorded"
        hist_empty = h_st == "empty"
        hist_error = history.get("error") or ""
        status_data_present = (h_st in ("available", "unconfirmed") or isinstance(prev, dict)) and not (hist_unrecorded or hist_empty)
    else:
        unconf_st, unconfirmed, unconf_err = observe_json_file(
            report_root / "sync-status-unconfirmed.json", expect_type=dict, plain_root=plain_root,
        )
        st_state, status_data, st_err = observe_json_file(
            report_root / "sync-status.json", expect_type=dict, plain_root=plain_root,
        )
        cur = prev = None
        hist_unavailable = False
        hist_unrecorded = False
        hist_empty = False
        hist_error = st_err or unconf_err or ""
        record_unconfirmed = (not active) and (unconf_st != "absent" or bool(status_failed))
        unconf_stamp = None
        if isinstance(unconfirmed, dict):
            raw_stamp = unconfirmed.get("recorded_at") or unconfirmed.get("started_at")
            if _valid_timestamp(raw_stamp):
                unconf_stamp = raw_stamp
        status_data_present = False
        if st_state == "present":
            raw_cur = status_data.get("current")
            raw_prev = status_data.get("previous")
            cur_ok, cur_err = _validate_run_record(raw_cur, "current")
            prev_ok, prev_err = _validate_run_record(raw_prev, "previous")
            if not cur_ok or not prev_ok:
                hist_unavailable = True
                hist_error = cur_err or prev_err or "履歴データの形式が不正です"
                last_success_obs = _select_last_success(status_data, None, None, unconfirmed, True)
            else:
                status_data_present = True
                cur = _normalize_run(raw_cur, active, pending_exists) if isinstance(raw_cur, dict) else None
                prev = _normalize_run(raw_prev, False, pending_exists) if isinstance(raw_prev, dict) else None
                last_success_obs = _select_last_success(status_data, cur, prev, unconfirmed, record_unconfirmed)
                if cur is None and not record_unconfirmed:
                    status_data_present = False
                    ev_prof_st, ev_prof, _ = observe_json_file(root / "profile.json", expect_type=dict, plain_root=plain_root)
                    ev_app = SimpleNamespace(
                        root=root,
                        profile=ev_prof if ev_prof_st == "present" else {},
                        scopes=(ev_prof.get("scopes", ()) if isinstance(ev_prof, dict) else ()),
                    )
                    ev = _has_prior_sync_evidence(ev_app, report_root, _safe_state_root(ev_app))
                    if ev is None:
                        hist_unavailable = True
                    elif ev:
                        hist_unrecorded = True
                    else:
                        hist_empty = True
        elif st_state == "unavailable":
            hist_unavailable = True
            if unconf_st == "present" and isinstance(unconfirmed, dict):
                raw_pres = unconfirmed.get("last_success_at")
                if raw_pres is None and "last_success_at" in unconfirmed:
                    last_success_obs = {"status": "none", "at": None, "source": "unconfirmed_explicit_none"}
                elif _valid_timestamp(raw_pres):
                    last_success_obs = {"status": "confirmed", "at": raw_pres, "source": "unconfirmed_preserved"}
                else:
                    last_success_obs = {"status": "unknown", "at": None, "source": "unavailable"}
            else:
                last_success_obs = {"status": "unknown", "at": None, "source": "unavailable"}
        else:
            if unconf_st == "present" and isinstance(unconfirmed, dict):
                raw_pres = unconfirmed.get("last_success_at")
                if raw_pres is None and "last_success_at" in unconfirmed:
                    last_success_obs = {"status": "none", "at": None, "source": "unconfirmed_explicit_none"}
                elif _valid_timestamp(raw_pres):
                    last_success_obs = {"status": "confirmed", "at": raw_pres, "source": "unconfirmed_preserved"}
                else:
                    last_success_obs = {"status": "unknown", "at": None, "source": "unconfirmed"}
            elif record_unconfirmed:
                last_success_obs = {"status": "unknown", "at": None, "source": "unconfirmed"}
            else:
                last_success_obs = {"status": "none", "at": None, "source": "no_history"}

    if not previous_only and (record_unconfirmed or hist_unavailable):
        rows, actions = [], []
        if pending_exists:
            rows.append("確認が必要です")
            actions.append(None)
        elif pending_unavailable:
            rows.append("pending.json を確認できません")
            actions.append(None)
        if record_unconfirmed:
            rows.append(f"今回  結果未確認  ({unconf_stamp or '状態記録に失敗'})")
            actions.append(None)
            msg = hist_error or "状態ファイル（sync-status.json）を更新できなかったため最新の同期結果を確定表示できません"
        else:
            rows.append("今回  結果未確認（履歴取得不能）")
            actions.append(None)
            msg = hist_error or "状態ファイル（sync-status.json）を読み取れないため最新結果を確認できません"
        for chunk in wrap_text(msg, 34):
            rows.append(chunk)
            actions.append(None)
        rows.append("最終実行日時  未確認（状態記録を確認してください）")
        actions.append(None)
        rows.append(_last_success_line(last_success_obs))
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

    if status_data_present:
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

                rows.append(_last_success_line(last_success_obs))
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

    # sync-status.json が確定的に不在または current なしのとき、旧 result.json / pending / 証拠を厳密確認
    legacy_path = pending if pending_exists else report_root / "result.json"
    leg_st, report, leg_err = observe_json_file(legacy_path, expect_type=dict, plain_root=plain_root)
    if leg_st == "unavailable":
        rows = ["今回  結果未確認（履歴取得不能）", "最終実行日時  未確認（状態記録を確認してください）",
                "最終成功日時  不明", *(wrap_text(str(leg_err or ""), 34))]
        return rows, [None] * len(rows)
    if leg_st == "present":
        try:
            lines = format_report_detail(report)
        except (KeyError, TypeError, ValueError):
            rows = ["今回  結果未確認（履歴取得不能）", "最終成功日時  不明", "旧形式の結果ファイル形式が不正です"]
            return rows, [None] * len(rows)
        if pending_exists:
            lines[0] = "確認が必要です"
        else:
            lines = ["今回  履歴未記録（sync-status.json なし）", "最終成功日時  不明（履歴未記録）",
                     "旧形式の範囲結果（result.json）", *lines]
        return lines, [None] * len(lines)

    # result.json / pending.json も不在のとき: 実行履歴なし vs 履歴未記録 vs 確認不能を厳密に区別
    if not (hist_unrecorded or hist_empty):
        ev_prof_st, ev_prof, _ = observe_json_file(root / "profile.json", expect_type=dict, plain_root=plain_root)
        if ev_prof_st == "unavailable":
            rows = ["今回  結果未確認（履歴取得不能）", "最終実行日時  未確認（状態記録を確認してください）",
                    "最終成功日時  不明", "前回  なし"]
            return rows, [None] * len(rows)
        ev_app = SimpleNamespace(
            root=root,
            profile=ev_prof if ev_prof_st == "present" else {},
            scopes=(ev_prof.get("scopes", ()) if isinstance(ev_prof, dict) else ()),
        )
        ev = _has_prior_sync_evidence(ev_app, report_root, _safe_state_root(ev_app))
        if ev is None:
            rows = ["今回  結果未確認（履歴取得不能）", "最終実行日時  未確認（状態記録を確認してください）",
                    "最終成功日時  不明", "前回  なし"]
            return rows, [None] * len(rows)
        hist_unrecorded = bool(ev)
        hist_empty = not bool(ev)

    if hist_unrecorded:
        rows = ["今回  履歴未記録（sync-status.json なし）", "最終実行日時  記録なし",
                _last_success_line(last_success_obs if (history and history.get("last_success", {}).get("status") == "confirmed")
                                   else {"status": "unknown"}),
                "前回  なし"]
        return rows, [None] * len(rows)

    rows = ["今回  実行履歴なし", "最終実行日時  実行履歴なし", "最終成功日時  確認済み成功記録なし", "前回  なし"]
    return rows, [None] * len(rows)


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


def _last_success_display(last_success):
    status = last_success.get("status")
    if status == "confirmed":
        return f"最終成功 {format_short_time(last_success.get('at'))}"
    if status == "none":
        return "確認済み成功記録なし"
    if status == "unknown":
        return "最終成功 不明"
    return ""


def home_focus_layout(snapshot, app, *, status_hint="", hint_level=None):
    """HomeSnapshot から有効項目・UI v2 ホーム要素・遷移対象辞書を構築する。"""
    profile_ok = snapshot["profile_consistency"]["status"] == "consistent"
    detail_notices = [n for n in snapshot["notices"] if n["id"] != "I_RECEIPTS_WAIT"]
    primary = snapshot["primary"]

    receipts = snapshot["receipts"]
    only_receipt_err = (
        profile_ok
        and receipts["status"] == "unavailable"
        and len(detail_notices) == 1
        and detail_notices[0]["id"] == "U_RECEIPTS"
    )
    notice_item = None
    if only_receipt_err:
        # UX-m07 / IMP-m03: 反映待ち取得不能カードと「! 状態詳細」の重複導線を回避し、非選択表示とする
        notice_item = {
            "id": "home.notice", "text": "状態詳細：反映情報未取得", "level": "warn",
            "selectable": False, "target": None,
        }
    elif detail_notices and (primary["target"] != "status-detail" or len(detail_notices) >= 2):
        ntxt = f"! 状態詳細 ({len(detail_notices)}件)" if len(detail_notices) > 1 else "! 状態詳細"
        notice_item = {
            "id": "home.notice", "text": ntxt, "level": detail_notices[0]["level"],
            "selectable": True, "target": "status-detail",
        }
    elif status_hint:
        notice_item = {
            "id": "home.notice", "text": status_hint,
            "level": hint_level or ("warn" if any(k in status_hint for k in ("できません", "失敗", "停止", "変わり", "確認")) else "ok"),
            "selectable": False, "target": None,
        }

    receipt_card = None
    if profile_ok:
        if receipts["status"] == "unavailable":
            receipt_card = {
                "id": "home.receipts",
                "title": "反映待ち情報を確認できません",
                "subtitle": "状態確認から受信記録を確認してください",
                "warn": True,
                "title_color": WARN,
                "sub_color": WARN,
                "target": "status-detail",
            }
        elif receipts["status"] == "available" and receipts["count"] > 0:
            cnt, sn, stn = receipts["count"], receipts["save_count"], receipts["state_count"]
            if stn == 0:
                rtitle = f"ゲーム内セーブの反映待ち  {cnt}件"
            elif sn == 0:
                rtitle = f"セーブステートの反映待ち  {cnt}件"
            else:
                rtitle = f"セーブ・ステートの反映待ち  {cnt}件"
            if snapshot["activity"]["self_state"] == "sync":
                rsub, rcol, rwarn, rtarget = "同期中は詳細・反映を実行できません", WARN, False, "blocked-sync"
            elif snapshot["apply_access"] != "no_known_block":
                rsub, rcol, rwarn, rtarget = "現在は反映不可・状態確認へ", WARN, True, "status-detail"
            else:
                rsub = f"ゲーム内セーブ {sn}件 / ステート {stn}件" if (sn and stn) else "反映確認へ進む"
                rcol, rwarn, rtarget = MUTED, False, "receive"
            receipt_card = {
                "id": "home.receipts", "title": rtitle, "subtitle": rsub,
                "warn": rwarn, "title_color": ACCENT, "sub_color": rcol, "target": rtarget,
            }

    bottom_defs = [
        {"id": "home.data", "label": "データ選択", "target": "scopes", "enabled": profile_ok},
        {"id": "home.history", "label": "同期履歴", "target": "result", "enabled": profile_ok},
        {"id": "home.settings", "label": "設定", "target": "prefs", "enabled": profile_ok},
    ]

    rows_2d = []
    targets = {}
    if notice_item and notice_item["selectable"]:
        rows_2d.append(["home.notice"])
        targets["home.notice"] = ("status-detail", notice_item["text"])
    if receipt_card is not None:
        rows_2d.append(["home.receipts"])
        targets["home.receipts"] = (receipt_card["target"], receipt_card["title"])
    rows_2d.append(["home.primary"])
    targets["home.primary"] = (primary["target"], primary["label"])
    enabled_bottom = [b["id"] for b in bottom_defs if b["enabled"]]
    if enabled_bottom:
        rows_2d.append(enabled_bottom)
        for b in bottom_defs:
            if b["enabled"]:
                targets[b["id"]] = (b["target"], b["label"])

    return rows_2d, targets, notice_item, receipt_card, bottom_defs


def _find_pos_2d(rows_2d, item_id):
    for r_idx, row in enumerate(rows_2d):
        if item_id in row:
            return r_idx, row.index(item_id)
    return None, None


def repair_home_focus(cur_id, rows_2d, last_bottom_id="home.history"):
    """UX-M02: フォーカス消失時に確定優先順で修復する。"""
    flat = [item for row in rows_2d for item in row]
    if not flat:
        return None
    if cur_id in flat:
        return cur_id
    bottom_all = ("home.data", "home.history", "home.settings")
    bottom_row = next((r for r in rows_2d if any(x in bottom_all for x in r)), [])
    if cur_id in bottom_all and bottom_row:
        idx = bottom_all.index(cur_id)
        return min(bottom_row, key=lambda bid: (abs(bottom_all.index(bid) - idx), bottom_all.index(bid)))
    if "home.primary" in flat:
        return "home.primary"
    if bottom_row:
        if last_bottom_id in bottom_row:
            return last_bottom_id
        for cand in ("home.history", "home.data", "home.settings"):
            if cand in bottom_row:
                return cand
    if "home.receipts" in flat:
        return "home.receipts"
    if "home.notice" in flat:
        return "home.notice"
    return flat[0]


def move_home_focus(cur_id, cmd, rows_2d, last_bottom_id="home.history"):
    """UX-M02: 確定 2D 遷移表に従って移動し、(next_id, next_bottom_id) を返す。"""
    cur_id = repair_home_focus(cur_id, rows_2d, last_bottom_id)
    if cur_id is None:
        return None, last_bottom_id
    r_idx, c_idx = _find_pos_2d(rows_2d, cur_id)
    bottom_all = ("home.data", "home.history", "home.settings")
    if cmd in ("left", "right"):
        row = rows_2d[r_idx]
        if len(row) <= 1:
            return cur_id, last_bottom_id
        next_c = c_idx + (1 if cmd == "right" else -1)
        if 0 <= next_c < len(row):
            nid = row[next_c]
            return nid, (nid if nid in bottom_all else last_bottom_id)
        return cur_id, last_bottom_id
    if cmd in ("up", "down"):
        next_r = r_idx + (-1 if cmd == "up" else 1)
        if not (0 <= next_r < len(rows_2d)):
            return cur_id, last_bottom_id
        target_row = rows_2d[next_r]
        if any(x in bottom_all for x in target_row):
            if last_bottom_id in target_row:
                return last_bottom_id, last_bottom_id
            for cand in ("home.history", "home.data", "home.settings"):
                if cand in target_row:
                    return cand, cand
        return target_row[0], last_bottom_id
    return cur_id, last_bottom_id


def status_detail_rows(snapshot, app=None, init_error=""):
    """状態確認（list レイアウト再利用）向けの (rows, actions, actionable) を構築する。"""
    rows, actions, actionable = [], [], []
    if app is None:
        reason = " ".join(str(init_error or "").split()) or "アプリを初期化できませんでした"
        for chunk in wrap_text("× 初期化エラー: " + reason, 36):
            rows.append(chunk)
            actions.append(None)
            actionable.append(False)
    if snapshot["notices"]:
        for n in snapshot["notices"]:
            prefix = "× " if n["level"] == "err" else ("△ " if n["level"] == "warn" else "· ")
            for chunk in wrap_text(prefix + n["short"], 36):
                rows.append(chunk)
                actions.append(None)
                actionable.append(False)
            for detail in n["details"]:
                for chunk in wrap_text("  " + detail, 36):
                    rows.append(chunk)
                    actions.append(None)
                    actionable.append(False)
            if app is not None and n.get("action_page"):
                rows.append(f"→ {n['action_label']}")
                actions.append(n["action_page"])
                actionable.append(True)
    elif app is not None:
        rows.append("現在の制限や異常はありません")
        actions.append(None)
        actionable.append(False)
    for item in snapshot["storage"]["items"]:
        rows.append(f"{item['label']}  {item['text']}" + ("  (空き少)" if item["low"] else ""))
        actions.append(None)
        actionable.append(False)
    return rows, actions, actionable


def home_v2_view(app, snapshot, *, focus_id="home.primary", last_bottom_id="home.history",
                 status_hint="", hint_level=None, sync_progress="", sync_started_mono=0.0):
    """UI-DESIGN-V2-PHASE1-REVIEW 準拠の home-v2 描画ペイロードを構築する。"""
    rows_2d, targets, notice_item, receipt_card, bottom_defs = home_focus_layout(
        snapshot, app, status_hint=status_hint, hint_level=hint_level,
    )
    focus_id = repair_home_focus(focus_id, rows_2d, last_bottom_id)
    root = getattr(app, "root", None)
    is_prod = isinstance(root, Path) and root.name == "google-drive-sync-production"
    mode_text = "" if is_prod else "試験"
    title = "メニュー" if is_prod else "試験用メニュー"

    act = snapshot["activity"]
    hist = snapshot["history"]
    cur = hist["current"]
    auth = snapshot["authentication"]
    conn = snapshot["connection"]
    dest = snapshot["destination"]

    auth_color = ERR if auth["status"] == "unavailable" else (WARN if auth["status"] == "missing" else MUTED)
    conn_color = ERR if conn["status"] == "failed" else (ACCENT if conn["status"] == "ok" else MUTED)
    border_level = "err" if any(n["level"] == "err" for n in snapshot["notices"]) else (
        "warn" if any(n["level"] == "warn" for n in snapshot["notices"]) else None
    )

    if act["self_state"] == "sync":
        elapsed = int(max(0, time.monotonic() - sync_started_mono)) if sync_started_mono else 0
        rcap, rhead, rcol = "同期中の状況", "◎ 同期実行中", ACCENT
        rsub1 = sync_progress or ((cur or {}).get("summary") or "準備中…")
        rsub2 = f"経過 {elapsed // 60:02d}:{elapsed % 60:02d}"
    elif act["self_state"] == "modal":
        rcap, rhead, rcol = "処理中", "◎ 確認・設定中", WARN
        rsub1 = status_hint or "処理を実行しています…"
        rsub2 = ""
    elif act["external_state"] != "idle":
        rcap = "外部排他を検出"
        if act["auth_recovery_candidate"]:
            rhead = "! 認証残存候補"
        elif act["external_state"] == "active":
            rhead = "△ 外部認証を実行中" if act["kind_known"] else "△ 外部プロセス（種別不明）"
        elif act["external_state"] == "unknown":
            rhead = "× 排他状態を確認できません"
        else:
            rhead = "△ 排他確認が必要"
        rcol = ERR if act["external_state"] == "unknown" else WARN
        rsub1 = act["detail"] or "他のプロセスまたは残存ロックを確認してください"
        rsub2 = _last_success_display(snapshot["last_success"])
    elif hist["status"] == "unconfirmed":
        rcap, rhead, rcol = "最終実行結果", "? 結果未確認", WARN
        rsub1 = format_short_time(hist["unconfirmed_stamp"]) if hist["unconfirmed_stamp"] else "状態記録に失敗"
        rsub2 = _last_success_display(snapshot["last_success"])
    elif hist["status"] == "unavailable":
        rcap, rhead, rcol = "最終実行結果", "? 履歴取得不能", WARN
        rsub1 = "sync-status.json を読めません"
        rsub2 = _last_success_display(snapshot["last_success"])
    elif hist["status"] == "empty":
        rcap, rhead, rcol = "最終実行結果", "－ 実行履歴なし", MUTED
        rsub1 = "確認済み成功記録なし"
        rsub2 = "初回同期前の照合を行います"
    elif hist["status"] == "unrecorded":
        rcap, rhead, rcol = "最終実行結果", "－ 履歴未記録", MUTED
        rsub1 = "sync-status.json なし"
        rsub2 = (_last_success_display(snapshot["last_success"])
                 if snapshot["last_success"].get("status") == "confirmed" else "同期済みの記録を確認済み")
    else:
        rcap = "最終実行結果"
        cstate = (cur or {}).get("state", "-")
        counts = (cur or {}).get("counts", {})
        when = format_short_time((cur or {}).get("finished_at") or (cur or {}).get("started_at"))
        dur = format_duration((cur or {}).get("duration_sec"))
        rsub1 = f"{when}  {dur}"
        ls_txt = _last_success_display(snapshot["last_success"])
        if cstate == "完了":
            rcol = ACCENT
            if counts.get("total", 0) > 0 and counts.get("unchanged", 0) == counts.get("total"):
                rhead = "✓ 変更なし（省略）"
            elif counts.get("pending_apply", 0) > 0:
                rhead = "◆ 反映待ちあり"
            else:
                rhead = "✓ 同期完了"
            rsub2 = ls_txt if snapshot["last_success"].get("at") != (cur or {}).get("finished_at") else ""
        elif cstate == "停止":
            rcol = WARN
            rhead = "△ 異常終了" if hist["abnormal_ended"] else "△ 安全停止"
            rsub2 = ls_txt
        elif cstate == "失敗":
            rcol = ERR
            rhead = "× 同期失敗"
            rsub2 = ls_txt
        else:
            rcol = WARN
            rhead = f"· {cstate}"
            rsub2 = ls_txt

    ban_line = snapshot["ban_line"]
    ban_col = ERR if any(n["level"] == "err" and n["id"].startswith("P_") for n in snapshot["notices"]) else WARN
    status_card = {
        "border_level": border_level,
        "dest_name": dest["display"],
        "auth_line": auth["label"],
        "auth_color": auth_color,
        "conn_line": conn["label"],
        "conn_color": conn_color,
        "right_caption": rcap,
        "result_headline": rhead,
        "result_color": rcol,
        "result_sub1": rsub1,
        "result_sub2": rsub2,
        "ban_color": ban_col,
    }

    tg = snapshot["targets"]
    if tg["status"] != "available":
        data_card = {"title": "同期するデータ  確認不能", "rows": [("設定状態", "取得不能", ERR)]}
    else:
        cats = tg["categories"]
        def _ccol(v):
            return ACCENT if v == "有効" else (TEXT if v == "一部有効" else MUTED)
        data_card = {
            "title": f"同期するデータ  {tg['active_systems']}機種",
            "rows": [
                ("ROM", cats.get("roms", "非対応"), _ccol(cats.get("roms"))),
                ("セーブ・ステート", cats.get("save_state", "非対応"), _ccol(cats.get("save_state"))),
                ("画像・説明", cats.get("media", "非対応"), _ccol(cats.get("media"))),
            ],
        }

    st_items = [
        {
            **it,
            "label_text": f"{it['label']} ! 空き少" if it["low"] else it["label"],
            "value_text": it["text"],
        }
        for it in snapshot["storage"]["items"]
    ]
    storage_card = {
        "warn": bool(snapshot["storage"]["low_labels"] or snapshot["storage"]["any_unavailable"]),
        "items": st_items,
    }

    if notice_item is not None:
        notice_item = {**notice_item, "focused": (focus_id == "home.notice")}
    if receipt_card is not None:
        receipt_card = {**receipt_card, "focused": (focus_id == "home.receipts")}
    primary_btn = {**snapshot["primary"], "id": "home.primary", "focused": (focus_id == "home.primary")}
    bottom_btns = [{**b, "focused": (focus_id == b["id"])} for b in bottom_defs]

    flat_ids = [item for row in rows_2d for item in row]
    flat_labels = [targets[item][1] for item in flat_ids]
    focus_idx = flat_ids.index(focus_id) if focus_id in flat_ids else 0

    return {
        "layout": "home-v2",
        "title": title,
        "mode": mode_text,
        "badge": "",
        "busy": False,
        "notice": notice_item,
        "ban_line": ban_line,
        "status_card": status_card,
        "data_card": data_card,
        "storage_card": storage_card,
        "receipt_card": receipt_card,
        "primary_btn": primary_btn,
        "bottom_btns": bottom_btns,
        "footer_left": "↑↓←→ 選択",
        "footer_right": "A 決定" if act["self_state"] != "idle" else "A 決定　B 終了",
        "rows": flat_labels,
        "focus": focus_idx,
        "hint": status_hint or (f"同期中  {sync_progress}" if act["self_state"] == "sync" else ""),
        "_rows_2d": rows_2d,
        "_targets": targets,
        "_focus_id": focus_id,
    }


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
    init_error = initial_status if app is None else ""
    from account_settings import INBOX, disconnect, import_settings
    from destination_settings import destination_change
    from drive_browser import folder_page
    from pickles_apply import apply, preview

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
    storage_at, storage_cache = 0.0, None
    home_focus_id, home_bottom_id = "home.primary", "home.history"
    home_return_id = "home.primary"
    sticky_mismatch = False
    connection_diag = None
    status_hint_level = None
    pressed_raw = {}
    await_release = set()
    prev_home_sig = None

    cached_snap = None
    snap_dirty = True
    last_probe_sig = None
    last_probe_mono = 0.0
    full_recheck_mono = 0.0
    had_input = True
    prev_page = "home"
    PROBE_INTERVAL = 0.5
    FULL_RECHECK_INTERVAL = 5.0

    SETTING_DEPENDENT_PAGES = {
        "confirm", "sync-progress",
        "scopes", "scope-all-types", "scope-bulk-confirm", "scope-active",
        "scope-types", "scope-items", "scope-details", "scope-path",
        "receive", "apply-confirm", "result", "result-previous", "result-detail",
        "connection", "account", "auth-import-confirm", "auth-disconnect-confirm",
        "folder-browser", "folder-details", "destination-preview",
    }

    def arm_release(*actions):
        for act in actions:
            if pressed_raw.get(act):
                await_release.add(act)

    def refresh_storage(force=False):
        nonlocal storage_at, storage_cache, disk_at, disk_cache
        now_m = time.monotonic()
        if force or now_m - storage_at >= 5.0 or storage_cache is None:
            new_cache = observe_storage()
            changed = storage_cache is not None and new_cache != storage_cache
            storage_cache = new_cache
            storage_at = now_m
            disk_cache = [
                (
                    (f"{it['label']}: {it['text']}" if it["status"] == "ok" else f"{it['label']}: {it['text']}"),
                    (1.0 - it["ratio"]) if it["ratio"] is not None else None,
                )
                for it in storage_cache["items"]
            ]
            disk_at = now_m
            return changed
        return False

    refresh_storage(force=True)

    def _current_receipt_paths():
        if not app or page not in ("receive", "apply-confirm"):
            return ()
        sr = getattr(app, "state_root", None)
        if not isinstance(sr, Path):
            return ()
        if page == "apply-confirm" and selected is not None:
            return (sr / selected[0]["id"] / "pickles-received.json",)
        return tuple(sr / s["id"] / "pickles-received.json" for s, _ in current_receipts)

    def _probe_matches_snap(snap, probe):
        p_cons = probe["consistency"]
        s_cons = snap["profile_consistency"]
        if p_cons["status"] != s_cons["status"]:
            return False
        if s_cons["status"] == "consistent" and "disk_profile" in p_cons and "disk_profile" in s_cons:
            if p_cons["disk_profile"] != s_cons["disk_profile"]:
                return False
        p_act = probe["activity"]
        s_act = snap["activity"]
        if any(p_act[k] != s_act[k] for k in ("external_state", "auth_recovery_candidate", "same_inode", "holding_unknown", "kind_known")):
            return False
        return True

    def _safe_degraded_snapshot(snap, probe, local_act):
        """最終照合で不一致が出た場合、直前の旧スナップショットを確定値として返さず安全無効化する。"""
        p_cons = probe["consistency"]
        s_cons = snap["profile_consistency"]
        p_act = probe["activity"]
        s_act = snap["activity"]

        cons_changed = (
            p_cons["status"] != s_cons["status"]
            or (s_cons["status"] == "consistent" and p_cons.get("disk_profile") != s_cons.get("disk_profile"))
        )
        act_changed = any(
            p_act[k] != s_act[k]
            for k in ("external_state", "auth_recovery_candidate", "same_inode", "holding_unknown", "kind_known")
        )

        if cons_changed:
            if p_cons["status"] != "consistent":
                consistency = dict(p_cons)
            else:
                consistency = {
                    "status": "unavailable",
                    "sticky": bool(sticky_mismatch or p_cons.get("sticky") or s_cons.get("sticky")),
                    "reason": "再照合中に設定状態が変化しました。再確認してください",
                }
        else:
            consistency = dict(s_cons)

        if act_changed:
            activity = {
                **p_act,
                "external_state": "unknown",
                "auth_recovery_candidate": False,
                "detail": "再照合中に排他状態が変化しました",
            }
        else:
            activity = dict(s_act)

        pending = dict(snap["pending"])
        receipts = dict(snap["receipts"])
        history = dict(snap["history"])
        auth = dict(snap["authentication"])
        conn = dict(snap["connection"])
        dest = dict(snap["destination"])
        targets = dict(snap["targets"])
        storage_val = snap["storage"]

        if act_changed and history.get("status") not in ("empty", "unavailable"):
            history = {
                "status": "unavailable",
                "current": None,
                "previous": history.get("previous"),
                "last_success": history.get("last_success", {"status": "unknown", "at": None, "source": "unavailable"}),
                "abnormal_ended": False,
                "unconfirmed_stamp": history.get("unconfirmed_stamp"),
                "error": "再照合中に排他状態が変化したため履歴を確定できません",
            }

        if consistency["status"] != "consistent":
            pending, receipts, history, auth, conn, dest, targets = _invalidate_setting_dependent_parts(
                pending, consistency["reason"],
            )

        sync_access, apply_access, notices, primary, ban_line = _evaluate_access_and_notices(
            app, consistency, activity, pending, receipts, history, auth, dest, conn, targets, storage_val,
        )
        return {
            "sync_access": sync_access,
            "apply_access": apply_access,
            "activity": activity,
            "profile_consistency": consistency,
            "pending": pending,
            "receipts": receipts,
            "history": history,
            "last_success": history["last_success"],
            "authentication": auth,
            "connection": conn,
            "destination": dest,
            "targets": targets,
            "storage": storage_val,
            "notices": notices,
            "primary": primary,
            "ban_line": ban_line,
        }

    def refresh_snapshot():
        nonlocal sticky_mismatch, cached_snap, snap_dirty, last_probe_sig, last_probe_mono, full_recheck_mono
        local_act = "sync" if sync_busy else ("modal" if modal_busy else None)
        snap = probe = None
        matched = False
        for _ in range(2):
            snap = collect_home_snapshot(
                app,
                local_activity=local_act,
                sticky_mismatch=sticky_mismatch,
                status_failed=getattr(app, "_status_recording_failed", False),
                connection_diag=connection_diag,
                storage_cache=storage_cache,
            )
            if snap["profile_consistency"]["sticky"]:
                sticky_mismatch = True
            probe = lightweight_probe(
                app,
                local_activity=local_act,
                sticky_mismatch=sticky_mismatch,
                status_failed=getattr(app, "_status_recording_failed", False),
                receipt_paths=_current_receipt_paths(),
                include_pickles_lstat=(page in ("home", "receive", "apply-confirm")),
            )
            if probe["consistency"]["sticky"]:
                sticky_mismatch = True
            if _probe_matches_snap(snap, probe):
                matched = True
                break
        if not matched:
            snap = _safe_degraded_snapshot(snap, probe, local_act)
            snap_dirty = True
        else:
            snap_dirty = False
        if snap["profile_consistency"]["sticky"]:
            sticky_mismatch = True
        cached_snap = snap
        last_probe_sig = probe["signature"]
        now_done = time.monotonic()
        last_probe_mono = now_done
        full_recheck_mono = now_done
        return snap

    def get_snapshot():
        return refresh_snapshot()

    def allow_op(op_kind, snap=None):
        """操作直前に状態を再照合し、禁止理由メッセージを返す（許可時は空文字）。"""
        if sync_busy:
            return {
                "sync": "現在は同期中です。完了後に再実行してください",
                "receive_list": "同期中は反映操作を実行できません",
                "apply_preview": "同期中は反映操作を実行できません",
                "apply_confirm": "同期中は反映操作を実行できません",
                "scope_edit": "同期中は同期対象を変更できません",
                "account_enter": "同期中はアカウント設定を変更・参照できません",
                "auth_action": "同期中は認証設定を変更できません",
                "diag": "同期中は接続診断を実行できません",
                "drive_browse": "同期中はドライブ参照・接続先変更を行えません",
                "destination_change": "同期中は同期先を変更できません",
            }.get(op_kind, "現在は同期中です。完了後に再実行してください")
        if modal_busy:
            return "処理が完了するまでお待ちください"
        if snap is None:
            snap = refresh_snapshot()
        cons_st = snap["profile_consistency"]["status"]
        if cons_st != "consistent":
            return snap["profile_consistency"]["reason"] or "設定が変わりました。アプリを開き直してください"
        ext = snap["activity"]["external_state"]
        auth_cand = snap["activity"]["auth_recovery_candidate"]
        if ext != "idle":
            if op_kind in ("account_enter", "auth_action", "destination_change") and auth_cand and ext in ("occupied", "stale"):
                pass
            else:
                return snap["activity"]["detail"] or "他の処理が実行中、または排他状態を確認できません"
        if op_kind == "sync":
            if snap["pending"]["sync_pending"] == "unavailable":
                return "未完了状態（pending.json）を確認できません"
            if snap["pending"]["apply_interrupted"] == "unavailable":
                return "反映状態の保存領域を確認できません"
        if op_kind in ("receive_list", "apply_preview", "apply_confirm"):
            if snap["pending"]["sync_pending"] != "absent":
                return "前回の同期が未完了です。状態を確認してください"
            if snap["pending"]["apply_interrupted"] == "unavailable":
                return "反映状態の保存領域を確認できません"
            if snap["receipts"]["status"] != "available":
                return snap["receipts"]["error"] or "反映待ち情報を確認できません"
        return ""

    def enter(target):
        if page == "home":
            navigation.append(("home", home_focus_id, home_bottom_id))
        else:
            navigation.append((page, focus, scope_col if page == "scopes" else None))
        return target, 0

    def pop_nav():
        nonlocal scope_col, home_focus_id, home_bottom_id, snap_dirty
        if not navigation:
            snap_dirty = True
            return "home", 0
        prev_page_nav, prev_focus, prev_extra = navigation.pop()
        if prev_page_nav == "home":
            home_focus_id = prev_focus or "home.primary"
            if prev_extra:
                home_bottom_id = prev_extra
            snap_dirty = True
            return "home", 0
        if prev_page_nav == "scopes" and prev_extra is not None:
            scope_col = prev_extra
        return prev_page_nav, prev_focus

    def check_connection(progress):
        nonlocal connection_rows, connection_diag
        root_id = app.profile.get("production_root_id") if app and isinstance(getattr(app, "profile", None), dict) else None
        checked_at = time.strftime("%Y-%m-%d %H:%M")
        try:
            connection_rows = app.connection_details()
        except ERRORS:
            connection_rows = ["認証状態  接続を確認できません"]
            connection_diag = {"status": "failed", "checked_at": checked_at, "root_id": root_id, "folder_name": None}
            raise
        folder_name = None
        for line in connection_rows:
            if isinstance(line, str) and line.startswith("同期フォルダー  "):
                folder_name = line.split("  ", 1)[1].strip()
                break
        connection_diag = {"status": "ok", "checked_at": checked_at, "root_id": root_id, "folder_name": folder_name}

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

    def perform(action, success, invalidate_conn=False):
        nonlocal connection_diag, browser, destination, import_ticket
        try:
            action(lambda text: queue.put((text, False)))
            if invalidate_conn:
                connection_diag = None
                browser = None
                destination = None
                import_ticket = None
            result = success() if callable(success) else success
        except ERRORS as error:
            queue.put((message(error), True))
        else:
            queue.put((result, True))

    def work(action, success, invalidate_conn=False):
        Thread(target=perform, args=(action, success, invalidate_conn)).start()

    def start_sync():
        nonlocal sync_busy, sync_thread, sync_progress, sync_started_mono, status, snap_dirty
        if sync_busy:
            status = "現在は同期中です。完了後に再実行してください"
            return
        sync_busy, sync_progress, sync_started_mono, status = True, "準備中…", time.monotonic(), ""
        snap_dirty = True

        def run_sync():
            try:
                app.sync(lambda text: sync_queue.put(("progress", text)))
                rec_obs = observe_receipts(app, "consistent")
                if rec_obs["status"] == "unavailable":
                    msg = "同期完了（反映待ち情報の確認に失敗）"
                elif rec_obs["items"]:
                    msg = pending_post_sync_hint(app, rec_obs["items"])
                else:
                    msg = "同期が完了しました"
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
                    status_hint_level = None
                    snap_dirty = True
                    arm_release("accept", "back")
        except Empty:
            pass
        try:
            while True:
                kind, payload = sync_queue.get_nowait()
                if kind == "progress":
                    sync_progress = payload
                elif kind == "done":
                    sync_busy, sync_progress, sync_thread, status = False, "", None, payload
                    status_hint_level = None
                    snap_dirty = True
                    arm_release("accept", "back")
        except Empty:
            pass
        if refresh_storage() and cached_snap is not None:
            snap_dirty = True

        if page == "home" and prev_page != "home":
            snap_dirty = True
        prev_page = page

        now_m = time.monotonic()
        if page in ("home", "receive", "apply-confirm") and cached_snap is not None and (now_m - full_recheck_mono >= FULL_RECHECK_INTERVAL):
            snap_dirty = True

        if cached_snap is None or snap_dirty:
            snap = refresh_snapshot()
        else:
            need_probe = had_input or (now_m - last_probe_mono >= PROBE_INTERVAL)
            if need_probe:
                local_act = "sync" if sync_busy else ("modal" if modal_busy else None)
                probe = lightweight_probe(
                    app,
                    local_activity=local_act,
                    sticky_mismatch=sticky_mismatch,
                    status_failed=getattr(app, "_status_recording_failed", False),
                    receipt_paths=_current_receipt_paths(),
                    include_pickles_lstat=(page in ("home", "receive", "apply-confirm")),
                )
                last_probe_mono = now_m
                if probe["consistency"]["sticky"]:
                    sticky_mismatch = True
                if (probe["signature"] != last_probe_sig
                        or probe["consistency"]["status"] != cached_snap["profile_consistency"]["status"]):
                    last_probe_sig = probe["signature"]
                    snap = refresh_snapshot()
                else:
                    snap = cached_snap
            else:
                snap = cached_snap
        had_input = False

        cons_st_now = snap["profile_consistency"]["status"]
        if cons_st_now != "consistent":
            current_receipts = []
            selected = None
            games = []
            import_ticket = None
            browser = None
            destination = None
            selected_result_scope = None
            connection_diag = None
        if page in SETTING_DEPENDENT_PAGES and cons_st_now in ("mismatch", "unavailable"):
            navigation.clear()
            status = snap["profile_consistency"]["reason"]
            page, focus = "status-detail", 0
            snap_dirty = True

        # IMP-M05: receive / apply-confirm 滞在中に受信版が消失・変更・取得不能になったら即無効化・安全退避
        if page in ("receive", "apply-confirm"):
            rec_obs = snap["receipts"]
            if (rec_obs["status"] != "available"
                    or snap["pending"]["sync_pending"] != "absent"
                    or snap["pending"]["apply_interrupted"] == "unavailable"):
                current_receipts = []
                selected = None
                games = []
                navigation.clear()
                status = (rec_obs["error"] or snap["pending"].get("sync_error")
                          or "反映待ち状態が変化したため安全確認へ移動しました")
                page, focus = "status-detail", 0
                snap_dirty = True
            elif page == "receive":
                latest_items = list(rec_obs["items"])
                if latest_items != current_receipts:
                    current_receipts = latest_items
                    if focus >= len(current_receipts):
                        focus = max(0, len(current_receipts) - 1)
            elif page == "apply-confirm":
                if snap["activity"]["external_state"] != "idle":
                    current_receipts = []
                    selected = None
                    games = []
                    navigation.clear()
                    status = snap["activity"]["detail"] or "排他状態の変化により反映確認を中止しました"
                    page, focus = "status-detail", 0
                    snap_dirty = True
                elif selected is None or not any(
                    sc["id"] == selected[0]["id"] and rc == selected[1] for sc, rc in rec_obs["items"]
                ):
                    current_receipts = list(rec_obs["items"])
                    selected = None
                    games = []
                    status = "受信版の状態が変わったため再確認へ戻りました"
                    if current_receipts:
                        page, focus = "receive", 0
                    else:
                        navigation.clear()
                        home_focus_id = "home.primary"
                        page, focus = "home", 0
                    snap_dirty = True

        root_path = getattr(app, "root", None)
        sync_active_now = snap["activity"]["self_state"] == "sync"
        mode_text = "" if isinstance(root_path, Path) and root_path.name == "google-drive-sync-production" else "試験"
        view = {"layout": "list", "mode": mode_text, "busy": modal_busy, "badge": "同期中" if sync_busy else ""}
        status_detail_actions = []

        if page == "home":
            v2_view = home_v2_view(
                app, snap,
                focus_id=home_focus_id, last_bottom_id=home_bottom_id,
                status_hint=status, hint_level=status_hint_level,
                sync_progress=sync_progress, sync_started_mono=sync_started_mono,
            )
            repaired_id = v2_view["_focus_id"]
            if repaired_id != home_focus_id:
                home_focus_id = repaired_id
                arm_release("accept")
            cur_home_sig = (
                snap["primary"]["target"], snap["primary"]["label"],
                (v2_view.get("receipt_card") or {}).get("target"),
                (v2_view.get("receipt_card") or {}).get("title"),
            )
            if prev_home_sig is not None and cur_home_sig != prev_home_sig:
                arm_release("accept")
            prev_home_sig = cur_home_sig
            view.update(v2_view)
            title = v2_view["title"]
            rows = v2_view["rows"]
            focus = v2_view["focus"]
        elif page == "status-detail":
            title = "状態確認"
            rows, status_detail_actions, s_actionable = status_detail_rows(snap, app, init_error)
            view.update({
                "layout": "list",
                "actionable": s_actionable,
                "controls": "↑↓ スクロール   B 戻る" if app is None else "↑↓ 選択   A 対応画面へ   B 戻る",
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
            hist_obs = snap["history"]
            if (not sync_active_now) and hist_obs["status"] in ("unconfirmed", "unavailable"):
                summary_lines = [
                    "進捗: 結果未確認",
                    hist_obs["error"] or "未確認のため完了・変更なしの集計を確定できません",
                    "同期結果画面から状態を確認してください",
                ]
                rows = [f"今回  {hist_obs['error'] or '結果未確認（sync-status.json を確定できません）'}"]
                result_actions = [None]
                ratio = 0.0
            else:
                cur = hist_obs.get("current") if (not sync_active_now or isinstance(hist_obs.get("current"), dict)) else None
                if sync_active_now and not isinstance(cur, dict) and isinstance(getattr(app, "report_root", None), Path):
                    st_live, live_data, _ = observe_json_file(
                        app.report_root / "sync-status.json", expect_type=dict,
                        plain_root=root_path if isinstance(root_path, Path) and root_path.is_absolute() else None,
                    )
                    if st_live == "present" and isinstance(live_data.get("current"), dict):
                        cur = _normalize_run(live_data["current"], True, snap["pending"]["sync_pending"] == "present")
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
                    status_failed=getattr(app, "_status_recording_failed", False),
                    history=snap["history"],
                )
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
                    status_failed=getattr(app, "_status_recording_failed", False),
                    history=snap["history"],
                )
                view.update({
                    "layout": "dashboard-list",
                    "summary_lines": rows[:4],
                    "actionable": [a is not None for a in result_actions],
                    "controls": "↑↓ 選択   A 詳細   B 戻る",
                })
            else:
                rows, result_actions = ["設定ファイルを確認してください"], [None]
        if page != "home":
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
            screen.draw(title, rows, focus, view.get("hint", ""), modal_busy)
        while screen.api.SDL_PollEvent(c.byref(event)):
            raw_ev = raw_input_event(event)
            if raw_ev is not None:
                had_input = True
                rkind, ract, rcode = raw_ev
                if rkind == "down":
                    pressed_raw.setdefault(ract, set()).add(rcode)
                else:
                    if ract in pressed_raw:
                        pressed_raw[ract].discard(rcode)
                        if not pressed_raw[ract]:
                            await_release.discard(ract)
                    continue
            if modal_busy:
                continue
            value = "back" if event.kind == 0x100 else command(event)
            if value is not None:
                had_input = True
            if event.kind != 0x100 and value in await_release and pressed_raw.get(value):
                continue
            if value in ("up", "down", "left", "right") and page == "home":
                status = ""
                next_id, next_bot = move_home_focus(
                    home_focus_id, value, view["_rows_2d"], home_bottom_id,
                )
                if next_id is not None:
                    home_focus_id, home_bottom_id = next_id, next_bot
                continue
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
                        arm_release("back")
                        break
                    return
                if page == "folder-browser" and browser and browser.trail:
                    if allow_op("drive_browse"):
                        browser = None
                        page, focus = pop_nav()
                        arm_release("back")
                        break
                    parent = browser.trail[-2].id if len(browser.trail) > 1 else None
                    open_folder(parent, (None,), browser.identity)
                    arm_release("back")
                    break
                page, focus = pop_nav()
                arm_release("back")
                break
            elif value == "accept" and page == "home":
                status = ""
                if home_focus_id is None or home_focus_id not in view["_targets"]:
                    break
                displayed_target, _ = view["_targets"][home_focus_id]
                fresh_snap = get_snapshot()
                fresh_2d, fresh_targets, _, _, _ = home_focus_layout(
                    fresh_snap, app, status_hint="", hint_level=None,
                )
                repaired_now = repair_home_focus(home_focus_id, fresh_2d, home_bottom_id)
                if (repaired_now != home_focus_id or repaired_now not in fresh_targets
                        or fresh_targets[repaired_now][0] != displayed_target):
                    home_focus_id = repaired_now
                    status = "状態が変化したため操作先を更新しました"
                    arm_release("accept")
                    break
                target_page = displayed_target
                if app is None:
                    if target_page == "status-detail":
                        page, focus = enter("status-detail")
                    arm_release("accept")
                    break
                if target_page == "blocked-sync":
                    status = "同期中は反映操作を実行できません"
                    arm_release("accept")
                    break
                op_needed = {
                    "receive": "receive_list",
                    "confirm": "sync",
                    "account": "account_enter",
                    "folder-browser": "drive_browse",
                    "connection": "diag",
                }.get(target_page)
                if op_needed:
                    err_msg = allow_op(op_needed, fresh_snap)
                    if err_msg:
                        status = err_msg
                        arm_release("accept")
                        break
                if target_page == "confirm":
                    home_return_id = home_focus_id
                if target_page == "folder-browser":
                    browser, page_tokens = None, (None,)
                    page, focus = enter("folder-browser")
                    open_folder(None, (None,), None)
                    arm_release("accept")
                    break
                if target_page == "receive":
                    current_receipts = list(fresh_snap["receipts"]["items"])
                page, focus = enter(target_page)
                arm_release("accept")
                break
            elif value == "accept" and app is None and page == "status-detail":
                arm_release("accept")
                break
            elif value == "accept" and app:
                if page == "status-detail":
                    if 0 <= focus < len(status_detail_actions) and status_detail_actions[focus]:
                        dest_page = status_detail_actions[focus]
                        fresh_snap = refresh_snapshot()
                        op_needed = {
                            "receive": "receive_list",
                            "account": "account_enter",
                            "folder-browser": "drive_browse",
                            "connection": "diag",
                        }.get(dest_page)
                        if op_needed:
                            err_msg = allow_op(op_needed, fresh_snap)
                            if err_msg:
                                status = err_msg
                                arm_release("accept")
                                break
                        if dest_page == "confirm":
                            err_msg = allow_op("sync", fresh_snap)
                            if err_msg:
                                status = err_msg
                                arm_release("accept")
                                break
                            home_return_id = "home.primary"
                        if dest_page == "storage":
                            storage = storage_rows()
                            page, focus = enter("storage")
                        elif dest_page == "connection":
                            connection_rows = ["確認中…"]
                            page, focus = enter("connection")
                            modal_busy, status = True, "接続確認中…"
                            work(check_connection, "ローカル試験の設定を確認しました" if app.lab is not None
                                 else "Google Drive に接続できました")
                        elif dest_page == "folder-browser":
                            browser, page_tokens = None, (None,)
                            page, focus = enter("folder-browser")
                            open_folder(None, (None,), None)
                        elif dest_page == "receive":
                            current_receipts = list(fresh_snap["receipts"]["items"])
                            page, focus = enter("receive")
                        else:
                            page, focus = enter(dest_page)
                        arm_release("accept")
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
                                err_msg = allow_op("scope_edit")
                                if err_msg:
                                    status = err_msg
                                else:
                                    try:
                                        app.toggle(cat_idxs[0])
                                        snap_dirty = True
                                    except ERRORS as error:
                                        status = message(error)
                            else:
                                page, focus = enter("scope-items")
                    arm_release("accept")
                    break
                if page == "scope-all-types":
                    bulk_category = all_cat_keys[focus]
                    bulk_targets = [idx for sys_key in groups for idx in groups[sys_key].get(bulk_category, [])]
                    if not bulk_targets:
                        status = "未対応の範囲は有効化できません"
                    else:
                        err_msg = allow_op("scope_edit")
                        if err_msg:
                            status = err_msg
                        else:
                            page, focus = enter("scope-bulk-confirm")
                    arm_release("accept")
                    break
                if page == "scope-bulk-confirm":
                    if focus in (1, 2):
                        err_msg = allow_op("scope_edit")
                        if err_msg:
                            status = err_msg
                        else:
                            try:
                                targets = [idx for sys_key in groups for idx in groups[sys_key].get(bulk_category, [])]
                                app.set_scopes_enabled(targets, focus == 1)
                                snap_dirty = True
                                status = f"{len(targets)} 件を {'ON' if focus == 1 else 'OFF'} にしました"
                            except ERRORS as error:
                                status = message(error)
                    page, focus = pop_nav() if navigation else ("scope-all-types", 0)
                    arm_release("accept")
                    break
                if page == "scope-active" and active_scope_indices:
                    scope_path = active_scope_indices[focus]
                    page, focus = enter("scope-path")
                    arm_release("accept")
                    break
                if page == "scope-types":
                    if focus == len(rows) - 1:
                        page, focus = enter("scope-details")
                        arm_release("accept")
                        break
                    if sys_indices and focus in (len(available), len(available) + 1):
                        err_msg = allow_op("scope_edit")
                        if err_msg:
                            status = err_msg
                        else:
                            try:
                                enable = focus == len(available)
                                app.set_scopes_enabled(sys_indices, enable)
                                snap_dirty = True
                                status = f"{len(sys_indices)} 件を {'ON' if enable else 'OFF'} にしました"
                            except ERRORS as error:
                                status = message(error)
                        arm_release("accept")
                        break
                    category = tuple(available)[focus]
                    category_indices = groups[system].get(category, [])
                    if not category_indices:
                        status = "未対応の範囲は有効化できません"
                    elif len(category_indices) == 1:
                        err_msg = allow_op("scope_edit")
                        if err_msg:
                            status = err_msg
                        else:
                            try:
                                app.toggle(category_indices[0])
                                snap_dirty = True
                            except ERRORS as error:
                                status = message(error)
                    else:
                        page, focus = enter("scope-items")
                    arm_release("accept")
                    break
                if page == "scope-items":
                    if focus < len(indices):
                        err_msg = allow_op("scope_edit")
                        if err_msg:
                            status = err_msg
                        else:
                            try:
                                app.toggle(indices[focus])
                                snap_dirty = True
                            except ERRORS as error:
                                status = message(error)
                    elif indices and focus in (len(indices), len(indices) + 1):
                        err_msg = allow_op("scope_edit")
                        if err_msg:
                            status = err_msg
                        else:
                            try:
                                enable = focus == len(indices)
                                app.set_scopes_enabled(indices, enable)
                                snap_dirty = True
                                status = f"{len(indices)} 件を {'ON' if enable else 'OFF'} にしました"
                            except ERRORS as error:
                                status = message(error)
                    arm_release("accept")
                    break
                if page == "scope-details":
                    scope_path = indices[focus]
                    page, focus = enter("scope-path")
                    arm_release("accept")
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
                        arm_release("accept")
                        break
                if page == "confirm":
                    if focus == 0:
                        err_msg = allow_op("sync")
                        if err_msg:
                            status = err_msg
                        else:
                            start_sync()
                    page, focus = "home", 0
                    home_focus_id = home_return_id
                    navigation.clear()
                    snap_dirty = True
                    arm_release("accept")
                    break
                if page == "receive" and current_receipts:
                    displayed_item = current_receipts[focus]
                    fresh_snap = refresh_snapshot()
                    err_msg = allow_op("apply_preview", fresh_snap)
                    if err_msg:
                        current_receipts = []
                        selected = None
                        games = []
                        navigation.clear()
                        status = err_msg
                        page, focus = "status-detail", 0
                        arm_release("accept")
                        break
                    fresh_items = list(fresh_snap["receipts"]["items"])
                    disp_scope, disp_receipt = displayed_item
                    matched = next(
                        ((sc, rc) for sc, rc in fresh_items if sc["id"] == disp_scope["id"] and rc == disp_receipt),
                        None,
                    )
                    if matched is None:
                        current_receipts = fresh_items
                        selected = None
                        games = []
                        focus = min(focus, max(0, len(current_receipts) - 1))
                        status = "受信版の状態が変わったため確認し直してください"
                        if not current_receipts:
                            navigation.clear()
                            home_focus_id = "home.primary"
                            page, focus = "home", 0
                        arm_release("accept")
                        break
                    selected = matched
                    try:
                        games = preview(app, *selected)
                    except ERRORS as error:
                        selected = None
                        status = message(error)
                    else:
                        page, focus = "apply-confirm", 0
                    arm_release("accept")
                    break
                if page == "apply-confirm" and focus in (0, 1):
                    if focus == 1:
                        fresh_snap = refresh_snapshot()
                        err_msg = allow_op("apply_confirm", fresh_snap)
                        fresh_items = list(fresh_snap["receipts"]["items"])
                        matched = (
                            next(
                                ((sc, rc) for sc, rc in fresh_items
                                 if selected is not None and sc["id"] == selected[0]["id"] and rc == selected[1]),
                                None,
                            )
                            if fresh_snap["receipts"]["status"] == "available" else None
                        )
                        if err_msg:
                            current_receipts = []
                            selected = None
                            games = []
                            navigation.clear()
                            status = err_msg
                            page, focus = "status-detail", 0
                            snap_dirty = True
                            arm_release("accept")
                            break
                        if matched is None:
                            current_receipts = fresh_items
                            selected = None
                            games = []
                            status = "受信版が変更または削除されたため再確認へ戻りました"
                            if current_receipts:
                                page, focus = "receive", 0
                            else:
                                navigation.clear()
                                home_focus_id = "home.primary"
                                page, focus = "home", 0
                            snap_dirty = True
                            arm_release("accept")
                            break
                        scope, receipt = matched
                        modal_busy, status = True, "セーブを保全して照合中…"
                        work(lambda progress: apply(app, scope, receipt), "反映と照合が完了しました", invalidate_conn=True)
                    selected = None
                    games = []
                    page, focus = "home", 0
                    home_focus_id = "home.primary"
                    navigation.clear()
                    snap_dirty = True
                    arm_release("accept")
                    break
                if page == "prefs":
                    if focus == 0:
                        err_msg = allow_op("account_enter")
                        if err_msg:
                            status = err_msg
                        else:
                            page, focus = enter("account")
                    elif focus == 1:
                        storage = storage_rows()
                        page, focus = enter("storage")
                    elif focus == 2:
                        err_msg = allow_op("diag")
                        if err_msg:
                            status = err_msg
                        else:
                            connection_rows = ["確認中…"]
                            page, focus = enter("connection")
                            modal_busy, status = True, "接続確認中…"
                            work(check_connection, "ローカル試験の設定を確認しました" if app.lab is not None
                                 else "Google Drive に接続できました")
                    else:
                        err_msg = allow_op("drive_browse")
                        if err_msg:
                            status = err_msg
                        else:
                            browser, page_tokens = None, (None,)
                            page, focus = enter("folder-browser")
                            open_folder(None, (None,), None)
                    arm_release("accept")
                    break
                if page == "folder-browser":
                    action = folder_actions[focus]
                    if action is None:
                        continue
                    kind, selected_id = action
                    target = browser.trail[-1].id if browser and browser.trail else None
                    identity = browser.identity if browser else None
                    if kind == "details":
                        page, focus = enter("folder-details")
                    elif kind == "destination":
                        err_msg = allow_op("destination_change")
                        if err_msg:
                            status = err_msg
                            arm_release("accept")
                            break
                        destination = None
                        page, focus = enter("destination-preview")
                        modal_busy, status = True, "同期先の配置と権限を照合中…"

                        def preview_destination(progress):
                            nonlocal destination
                            destination = destination_change(app, target, identity, progress=progress)

                        work(preview_destination, "")
                    else:
                        err_msg = allow_op("drive_browse")
                        if err_msg:
                            status = err_msg
                            arm_release("accept")
                            break
                        if kind == "root":
                            open_folder(None, (None,), None)
                        elif kind == "open":
                            open_folder(selected_id, (None,), identity)
                        elif kind == "next":
                            open_folder(target, (*page_tokens, browser.next_token), identity)
                        elif kind == "previous":
                            open_folder(target, page_tokens[:-1], identity)
                        else:
                            open_folder(target, (None,), identity)
                    arm_release("accept")
                    break
                if page == "destination-preview":
                    if focus == 0:
                        page, focus = pop_nav()
                        arm_release("accept")
                        break
                    if destination is not None and focus == len(rows) - 1 and destination.before != destination.after:
                        err_msg = allow_op("destination_change")
                        if err_msg:
                            status = err_msg
                            arm_release("accept")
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
                             done_message, invalidate_conn=True)
                        arm_release("accept")
                        break
                if page == "account":
                    if focus == 0:
                        err_msg = allow_op("diag")
                        if err_msg:
                            status = err_msg
                        else:
                            connection_rows = ["確認中…"]
                            page, focus = enter("connection")
                            modal_busy, status = True, "接続確認中…"
                            work(check_connection, "ローカル試験の設定を確認しました" if app.lab is not None
                                 else "Google Drive に接続できました")
                    elif focus == 1:
                        err_msg = allow_op("auth_action")
                        if err_msg:
                            status = err_msg
                        else:
                            import_ticket = None
                            page, focus = enter("auth-import-confirm")
                            modal_busy, status = True, "取り込み前の照合中…"
                            work(inspect_import, "アカウントと同期先が一致しました")
                    else:
                        err_msg = allow_op("auth_action")
                        if err_msg:
                            status = err_msg
                        else:
                            page, focus = enter("auth-disconnect-confirm")
                            status = ""
                    arm_release("accept")
                    break
                if page in ("auth-import-confirm", "auth-disconnect-confirm"):
                    if focus == 0 or (focus == 1 and (page == "auth-disconnect-confirm" or import_ticket is not None)):
                        if focus == 1:
                            err_msg = allow_op("auth_action")
                            if err_msg:
                                status = err_msg
                            else:
                                modal_busy, status = True, "認証設定を確認中…"
                                if page == "auth-import-confirm":
                                    ticket = import_ticket
                                    work(lambda progress: import_settings(app, ticket), "認証設定を取り込みました", invalidate_conn=True)
                                else:
                                    work(lambda progress: disconnect(app), "この端末の認証を解除しました", invalidate_conn=True)
                        import_ticket = None
                        page, focus = pop_nav()
                        arm_release("accept")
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
