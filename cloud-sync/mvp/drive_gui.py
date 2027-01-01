"""640×480 の SDL2 アプリ。方向キーと A/B/X で操作する。"""
import argparse
from collections import Counter
import ctypes as c
from http.client import HTTPException
import inspect
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import re
import shutil
import socket
import subprocess
from threading import Thread
import time
from time import sleep
from types import SimpleNamespace
import uuid

from drive_sync import (
    App, FINGERPRINT, SCOPE_OUTCOMES, Stop, SyncLifecycleTracker, classify_remote_category, classify_scope_outcome,
    durable, exclusive, message, normalize_run_record, plain_chain, read, require, safe_slug, safe_sync_reason,
    summarize_scope_counts, sync_lock_active,
)
from home_status import (
    _dest_id_state,
    _evaluate_access_and_notices,
    _has_prior_sync_evidence,
    _inspect_run_counts,
    _invalidate_setting_dependent_parts,
    _safe_state_root,
    _sanitize_notice_line,
    _select_last_success,
    _validate_run_record,
    _valid_timestamp,
    collect_home_snapshot,
    describe_run_record,
    expected_destination_id,
    format_duration,
    format_short_time,
    lightweight_probe,
    observe_json_file,
    observe_path_state,
    observe_receipts,
    observe_storage,
    resolve_execution_result,
)
from muos_catalog import SYSTEM_LABELS, discover_platform_state, upgrade_discovered_scopes
from ui_theme import (
    ACCENT, BODY_TOP, Color, ERR, FOOTER_TOP, HEIGHT, HINT_TOP, LEVEL_COLORS, MUTED, Rect, Screen, Surface, TEXT,
    WARN, WIDTH, find_fonts, layout_scroll_lines,
)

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
    """SDL イベントから実ボタン／キーの (kind, action, code) を抽出する（十字キーのみ連続入力可、決定/戻る等の repeat は無視）。"""
    if event.kind in (CONTROLLER_DOWN, CONTROLLER_UP):
        action = {
            11: "up", 12: "down", 13: "left", 14: "right",
            0: "accept", 1: "back", 2: "details",
            9: "tab_prev", 10: "tab_next",
        }.get(event.controller.button)
        if action:
            return ("down" if event.kind == CONTROLLER_DOWN else "up", action, ("pad", int(event.controller.button)))
    elif event.kind in (KEY_DOWN, KEY_UP):
        action = {
            82: "up", 81: "down", 80: "left", 79: "right",
            4: "accept", 5: "back", 27: "details", 40: "accept", 41: "back",
            75: "tab_prev", 78: "tab_next", 47: "tab_prev", 48: "tab_next",
        }.get(event.key.scancode)
        if event.kind == KEY_DOWN and event.key.repeat and action not in ("up", "down", "left", "right"):
            return None
        if action:
            return ("down" if event.kind == KEY_DOWN else "up", action, ("key", int(event.key.scancode)))
    return None


def command(event):
    if event.kind == CONTROLLER_DOWN:
        return {
            11: "up", 12: "down", 13: "left", 14: "right",
            0: "accept", 1: "back", 2: "details",
            9: "tab_prev", 10: "tab_next",
        }.get(event.controller.button)
    if event.kind == KEY_DOWN:
        action = {
            82: "up", 81: "down", 80: "left", 79: "right",
            4: "accept", 5: "back", 27: "details", 40: "accept", 41: "back",
            75: "tab_prev", 78: "tab_next", 47: "tab_prev", 48: "tab_next",
        }.get(event.key.scancode)
        if event.key.repeat and action not in ("up", "down", "left", "right"):
            return None
        return action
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


def _scope_category_fallback(remote):
    try:
        return classify_remote_category(remote.removeprefix("Gaming/"))
    except (Stop, ValueError):
        parts = remote.removeprefix("Gaming/").split("/")
        return parts[0] if parts else ""


def scope_groups(scopes):
    groups = {}
    for index, scope in enumerate(scopes):
        remote = scope.get("remote", "")
        parts = remote.removeprefix("Gaming/").split("/")
        category = _scope_category_fallback(remote)
        system = "other"
        if parts[0] == "roms" and len(parts) > 1:
            system = parts[1]
        elif parts[0] == "muos" and len(parts) >= 4 and parts[1] == "catalogue":
            system = parts[2]
        elif parts[0] in ("artwork", "metadata") and len(parts) > 2 and parts[1] == "muos":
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
    "synced": ("同期完了", "●"),
    "unchanged": ("変更なし", "－"),
    "pending_apply": ("反映待ち", "◆"),
    "stopped": ("停止", "▲"),
    "failed": ("失敗", "×"),
    "not_run": ("今回未実施", "○"),
    "running": ("同期中", "◎"),
    "queued": ("同期待ち", "○"),
}

OUTCOME_LEVELS = {
    "synced": "ok",
    "unchanged": "ok",
    "pending_apply": "warn",
    "stopped": "warn",
    "failed": "err",
    "not_run": "info",
    "running": "ok",
    "queued": "info",
}


def format_scope_badge(entry):
    """範囲の内部分類から UI 表示用のアイコンとバッジ文言を返す。"""
    outcome = classify_scope_outcome(entry)
    label, icon = OUTCOME_DISPLAY.get(outcome, ("-", "·"))
    stage = entry.get("stage", "") if isinstance(entry, dict) else ""
    if outcome == "unchanged":
        return icon, "変更なし: 同期省略"
    if outcome == "not_run":
        return icon, f"今回未実施 ({stage})" if stage == "未実施で停止" else "今回未実施"
    if outcome == "pending_apply":
        return icon, "反映待ち"
    if outcome == "queued":
        return icon, "同期待ち"
    if outcome == "running":
        return icon, f"同期中: {stage}" if stage else "同期中"
    state = entry.get("state") if isinstance(entry, dict) else None
    return icon, (label if not stage or stage in (label, state, "成功", "完了") else f"{label}: {stage}")


def progress_chips(cur):
    """正規化済み実行レコードの 8 分類非ゼロ件数チップ [(ラベル, 件数, level), ...] を返す。"""
    scopes_list = (cur or {}).get("scopes", []) if isinstance(cur, dict) else []
    counts = (cur.get("counts") if isinstance(cur, dict) and isinstance(cur.get("counts"), dict)
              else summarize_scope_counts(scopes_list))
    chips = []
    for key in SCOPE_OUTCOMES:
        cnt = counts.get(key, 0)
        if cnt > 0:
            chips.append((OUTCOME_DISPLAY[key][0], cnt, OUTCOME_LEVELS[key]))
    return chips


def progress_summary(cur):
    """正規化済み実行レコードの counts（正本: scopes）から互換サマリー行を計算する。"""
    scopes_list = (cur or {}).get("scopes", []) if isinstance(cur, dict) else []
    counts = (cur.get("counts") if isinstance(cur, dict) and isinstance(cur.get("counts"), dict)
              else summarize_scope_counts(scopes_list))
    total = counts.get("total", len(scopes_list))
    done = counts.get("synced", 0) + counts.get("unchanged", 0) + counts.get("pending_apply", 0)
    ratio = (done / total) if total > 0 else 0.0
    parts = []
    if counts.get("synced"):
        parts.append(f"完了 {counts['synced']}")
    if counts.get("unchanged"):
        parts.append(f"省略 {counts['unchanged']}")
    if counts.get("running"):
        parts.append(f"中 {counts['running']}")
    if counts.get("queued"):
        parts.append(f"待 {counts['queued']}")
    if counts.get("pending_apply"):
        parts.append(f"反映 {counts['pending_apply']}")
    stop_n = counts.get("stopped", 0) + counts.get("failed", 0) + counts.get("not_run", 0)
    if stop_n:
        parts.append(f"止 {stop_n}")
    line = "  ".join(parts) if parts else "対象範囲を準備中"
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
            if not previous_only and pending_exists and not (active and sync_active is True):
                rows.append("確認が必要です")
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
        remote = scope.get("remote", "")
        parts = remote.removeprefix("Gaming/").split("/")
        if parts and parts[0] == "roms" and len(parts) > 1:
            local = scope.get("local")
            if isinstance(local, str) and local:
                labels[parts[1]] = Path(local).name or "未確認"
        elif _scope_category_fallback(remote) in OTHER_CATEGORIES:
            labels.setdefault("other", "共通")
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
        cat = _scope_category_fallback(remote) if remote else ""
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
        return "受信データ（セーブ・ステート）の反映待ちがあります"
    if state_n:
        return "受信データ（セーブステート）の反映待ちがあります"
    return "受信データ（ゲーム内セーブ）の反映待ちがあります"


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
                "warn": rwarn, "title_color": WARN, "sub_color": rcol, "target": rtarget,
            }

    bottom_defs = [
        {"id": "home.data", "label": "同期対象", "target": "scopes", "enabled": profile_ok},
        {"id": "home.history", "label": "同期結果・履歴", "target": "result", "enabled": profile_ok},
        {"id": "home.settings", "label": "管理・設定", "target": "prefs", "enabled": profile_ok},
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


def _scope_display_name(entry, folder_labels=None):
    """D09-01: 範囲エントリの表示名を返す（機種識別名を保持）。"""
    if not isinstance(entry, dict):
        return "範囲不明"
    return str(entry.get("label") or entry.get("id") or "範囲不明")


def _build_counts_chips(res_desc):
    counts_known = bool(res_desc.get("counts_known"))
    counts = res_desc.get("counts") or {}
    if not counts_known:
        return False, []
    chips = []
    for key in SCOPE_OUTCOMES:
        cnt = counts.get(key, 0)
        if cnt > 0:
            chips.append((OUTCOME_DISPLAY[key][0], str(cnt), OUTCOME_LEVELS[key]))
    return True, chips


_CONN_GUIDES = {
    "wifi_disconnected": (
        "Wi-Fi 未接続",
        "端末の Wi-Fi が接続されていません。",
        "RG35XX H の Wi-Fi 設定を有効にして接続先を確認してからやり直してください（自動では有効化しません）。",
    ),
    "dns_error": (
        "DNS 名前解決異常",
        "Google Drive 接続先の名前解決（DNS）に失敗しました。",
        "Wi-Fi の再接続、ルーター・DNS 設定、および端末時刻を確認してからやり直してください。",
    ),
    "network_error": (
        "ネットワーク通信異常",
        "Google Drive との通信が途中で失敗またはタイムアウトしました。",
        "Wi-Fi の電波状態・端末時刻・通信環境を確認し、時間をおいてやり直してください。",
    ),
    "auth_error": (
        "Google Drive 認証異常",
        "Google Drive の認証設定またはトークンを確認できません。",
        "Google Drive 設定（アカウント設定）で認証状態の確認や認証設定の取り込みを行ってください（自動再認証は行いません）。",
    ),
    "drive_service_error": (
        "Google Drive 側の権限・サービス異常",
        "Google Drive 側のアクセス権限・利用制限またはサービス側の一時障害が発生しました。",
        "対象フォルダの共有・アクセス権限や Google 側の障害状況を確認し、時間をおいてやり直してください。",
    ),
    "unknown": (
        "原因未確認",
        "記録された情報だけでは故障箇所を断定できませんでした。",
        "Wi-Fi 状態・端末時刻・アカウント設定・同期先フォルダ・技術詳細を順に確認してください。",
    ),
}


def _read_wifi_state():
    """実機 Wi-Fi 状態の非破壊読取（PC 等で判別不能時は 'unknown'）。"""
    try:
        wlan = Path("/sys/class/net/wlan0/operstate")
        if wlan.is_file():
            state = wlan.read_text(encoding="ascii", errors="replace").strip().lower()
            return "connected" if state == "up" else "disconnected"
    except OSError:
        pass
    return "unknown"


def classify_connection_error(reason_text="", *, wifi_state="unknown", for_diag=False):
    """#7: 確認できる HTTP 応答・例外種別等の根拠に基づき接続エラー 6 分類と固定非機密メッセージを返す。"""
    low = str(reason_text or "").casefold()
    if re.search(r"\bhttp(?:/\d(?:\.\d)?)?[:\s]+401\b", low) or any(k in low for k in (
        "google drive 認証異常", "google drive の認証", "googleapi: error 401", "401 unauthorized",
        "invalid_grant", "invalid_client", "unauthorized_client",
        "drive の認証を確認できません", "認証設定がありません", "利用者自身の drive 認証",
    )):
        return ("auth_error", *_CONN_GUIDES["auth_error"])
    if re.search(r"\bhttp(?:/\d(?:\.\d)?)?[:\s]+(?:403|429|500|502|503|504)\b", low) or any(k in low for k in (
        "google drive 側の権限・サービス異常", "権限・サービス異常",
        "403 forbidden", "429 too many requests", "500 internal server error",
        "502 bad gateway", "503 service unavailable", "504 gateway timeout",
        "googleapi: error 403", "googleapi: error 429", "googleapi: error 500",
        "googleapi: error 502", "googleapi: error 503", "googleapi: error 504",
        "insufficientpermissions", "ratelimitexceeded", "userratelimitexceeded",
        "dailylimitexceeded", "storagequotaexceeded", "backenderror",
        "一覧・作成・ゴミ箱の権限がありません",
    )):
        return ("drive_service_error", *_CONN_GUIDES["drive_service_error"])
    if any(k in low for k in ("wi-fi 未接続", "wi-fi off", "wi-fiがoff", "wlan0")):
        return ("wifi_disconnected", *_CONN_GUIDES["wifi_disconnected"])
    is_dns = any(k in low for k in (
        "dns 名前解決異常", "名前解決", "no such host", "temporary failure in name resolution",
        "name or service not known", "could not resolve host", "gaierror",
        "nodename nor servname", "dial tcp: lookup",
    ))
    is_net = any(k in low for k in (
        "ネットワーク通信異常", "network is unreachable", "connection refused",
        "connection reset", "connection timed out", "i/o timeout", "tls handshake",
        "no route to host", "dial tcp", "unexpected eof",
    ))
    if is_dns or is_net:
        if for_diag and wifi_state == "disconnected":
            return ("wifi_disconnected", *_CONN_GUIDES["wifi_disconnected"])
        if is_dns:
            return ("dns_error", *_CONN_GUIDES["dns_error"])
        return ("network_error", *_CONN_GUIDES["network_error"])
    return ("unknown", *_CONN_GUIDES["unknown"])


def _classify_diag_exception(err, *, wifi_state="unknown"):
    """#7: 接続診断で例外型・固定接続文言から分類キーのみを決定する（一般例外の原文は参照しない）。"""
    if isinstance(err, socket.gaierror):
        return "wifi_disconnected" if wifi_state == "disconnected" else "dns_error"
    if isinstance(err, (TimeoutError, ConnectionError, HTTPException)):
        return "wifi_disconnected" if wifi_state == "disconnected" else "network_error"
    if isinstance(err, Stop):
        return classify_connection_error(str(err), wifi_state=wifi_state, for_diag=True)[0]
    return "unknown"


def _is_connection_reason_text(txt):
    low = str(txt or "").casefold()
    return (
        classify_connection_error(txt, wifi_state="unknown", for_diag=False)[0] != "unknown"
        or "drive の接続先を確認できません" in low
        or "rclone が停止" in low
    )


def _classify_cause_hint(reason_text, res_key, run_data, pending_present=False, has_pending_apply=False, context="current",
                         receipts_available=True):
    """P2-D04 / #7: 根拠のある範囲で原因・影響・確認先・安全な誘導ターゲットを組み立てる。"""
    txt = _sanitize_notice_line(reason_text)
    cause_heading = "原因"
    cause_body = txt or "詳細な理由を確認できませんでした。技術詳細を確認してください。"
    impact_lines = []
    next_lines = []
    target_btn = None  # (action_key, label, op_needed)

    if res_key == "unconfirmed":
        cause_heading = "記録状態"
        if context == "past":
            cause_body = "この記録の結果は確定できませんでした。"
            impact_lines.append("この記録の同期結果は確定できなかったため、完了結果として扱っていません。")
            next_lines.append("必要に応じて技術詳細を確認してください。")
        else:
            impact_lines.append("最新の同期結果を確定できないため、過去の完了結果を最新結果として表示していません。")
            next_lines.append("状態確認から管理領域・残存状態を確認してください。")
            target_btn = ("status-detail", "状態を確認", None)
    elif res_key == "pending_apply":
        if context == "past":
            cause_heading = "反映待ちの記録"
            cause_body = "当時は受信データが端末に反映されていませんでした。"
            impact_lines.append("この記録の実行時点では受信データの手動反映が保留されていました。")
            next_lines.append("現在の反映可否はメニューの「受信データの反映」から確認できます。")
        elif context == "browse":
            cause_heading = "反映待ちの受信データ"
            if receipts_available:
                cause_body = "受信データはまだ端末に反映されていません。"
                impact_lines.append("反映待ちの受信データがあります。「状態を確認」から現在の反映可否と反映待ち一覧を確認できます。")
                next_lines.append("状態確認から現在の反映可否と受信状態を確認してください。")
            else:
                cause_body = "最新の実行記録には反映待ちが記録されていますが、現在の受信状態を確認できませんでした。"
                impact_lines.append("現在の受信待ち一覧を取得できないため、端末への反映可否を判断できません。")
                next_lines.append("状態確認から現在の管理領域と受信待ち状態を確認してください。")
            target_btn = ("status-detail", "状態を確認", None)
        elif receipts_available:
            cause_heading = "反映待ちの受信データ"
            cause_body = "受信データはまだ端末に反映されていません。"
            impact_lines.append("セーブデータ保護のため自動上書きは行っていません。")
            next_lines.append("「受信データの反映」から内容を確認して手動で反映できます。")
            target_btn = ("receive", "受信データを確認", "receive_list")
        else:
            cause_heading = "反映待ちの記録（状態未確認）"
            cause_body = "同期結果には反映待ちが記録されていますが、現在の受信状態を確認できませんでした。"
            impact_lines.append("現在の受信待ち一覧を取得できないため、端末への反映可否を判断できません。")
            next_lines.append("状態確認から現在の管理領域と受信待ち状態を確認してください。")
            target_btn = ("status-detail", "状態を確認", None)
    elif res_key == "abnormal_ended":
        cause_heading = "中断・未完了"
        if context == "past":
            impact_lines.append("この記録の同期処理は完了前に終了しました。")
            next_lines.append("必要に応じて範囲別結果と技術詳細を確認してください。")
        else:
            impact_lines.append("前回の同期処理が完了前に終了しました。")
            if pending_present:
                next_lines.append("未完了の同期記録が残っているため、状態確認または同期内容の確認から再開・確認してください。")
            else:
                next_lines.append("必要に応じて範囲別結果と技術詳細を確認してください。")
            target_btn = ("status-detail", "状態を確認", None)
    elif "共有コア・保存先" in txt:
        cause_heading = "共有コア・保存先の競合"
        impact_lines.append("競合の恐れがあるため該当範囲で同期を停止しました。")
        if context == "past":
            next_lines.append("当時の共有コア・対象範囲設定の競合による停止記録です。現在の設定はデータ選択で確認できます。")
        else:
            next_lines.append("データ選択画面で競合する機種・対象範囲の設定を確認してください。")
            target_btn = ("scopes", "データ選択を確認", None)
    elif _is_connection_reason_text(txt):
        c_kind, c_heading, c_summary, c_next = classify_connection_error(txt, wifi_state="unknown", for_diag=False)
        cause_heading = c_heading
        cause_body = c_summary if context == "current" else f"当時の状態分類: {c_heading}"
        if c_kind == "auth_error":
            if context == "past":
                impact_lines.append("この同期では Google Drive の認証確認が完了せず同期できませんでした。")
                next_lines.append("当時の認証異常の記録です。現在の認証状態は Google Drive 設定で確認できます。")
            else:
                impact_lines.append("Google Drive の認証確認が完了しないため同期できません。")
                next_lines.append(c_next)
                target_btn = ("account", "Google Drive 設定を開く", "account_enter")
        else:
            if context == "past":
                impact_lines.append(f"当時の記録に基づき「{c_heading}」として記録されています。")
                next_lines.append("技術詳細や現在の接続診断から状態を確認できます。")
            else:
                impact_lines.append("Google Drive との接続または接続先確認を完了できませんでした。")
                next_lines.append(c_next)
                target_btn = ("connection", "接続診断を確認", "diag")
    elif "空き容量" in txt:
        cause_heading = "空き容量不足"
        if context == "past":
            impact_lines.append("この同期では必要な端末または Drive の空き容量が不足していました。")
            next_lines.append("当時の容量不足の記録です。現在の空き容量はストレージ画面で確認できます。")
        else:
            impact_lines.append("同期に必要な端末または Drive の空き容量が不足しています。")
            next_lines.append("ストレージ画面で SD1 / SD2 の空き容量を確認してください。")
            target_btn = ("storage", "ストレージ容量を確認", None)
    elif "競合" in txt:
        cause_heading = "ファイルの競合"
        impact_lines.append("両端の変更または削除が競合したため上書きせず停止しました。")
        if context == "past":
            next_lines.append("範囲別結果や技術詳細から当時の退避先・対象記録を確認できます。")
        else:
            next_lines.append("範囲別結果から対象範囲の退避先を確認し、ファイルを整理してください。")
            target_btn = ("result-scopes", "範囲別結果を見る", None)
    elif "ゲーム" in txt:
        cause_heading = "ゲーム実行中のため停止"
        if context == "past":
            impact_lines.append("この同期ではセーブデータ保護のためゲーム起動中は同期を行いませんでした。")
            next_lines.append("当時の保護停止記録です。")
        else:
            impact_lines.append("セーブデータ保護のためゲーム起動中は同期を行いません。")
            next_lines.append("ゲームを終了してから手動で同期を開始してください。")
    elif "pending" in txt or (context == "current" and pending_present):
        cause_heading = "未完了の同期処理"
        if context == "past":
            impact_lines.append("この実行記録の時点では未完了の同期処理がありました。")
            next_lines.append("必要に応じて現在の状態確認や同期履歴を確認してください。")
        else:
            impact_lines.append("未完了の同期記録が残っているため通常の変更操作を制限しています。")
            next_lines.append("状態確認から現在の状態を確認してください。")
            target_btn = ("status-detail", "状態を確認", None)

    scopes = (run_data or {}).get("scopes") if isinstance(run_data, dict) else []
    if isinstance(scopes, list) and any(classify_scope_outcome(s) == "not_run" for s in scopes):
        impact_lines.append(
            "後続の未開始範囲は「今回未実施」として記録されました。"
            if context == "past" else "後続の未開始範囲は「今回未実施」となっています。"
        )
    if has_pending_apply and res_key != "pending_apply":
        if context == "past":
            impact_lines.append("この記録の実行時点では反映待ちがありました（現在の反映可否はメニューで確認できます）。")
        else:
            impact_lines.append("反映待ちの受信データがあります。「状態を確認」から現在の反映可否と反映待ち一覧を確認できます。")
            if target_btn is None or target_btn[0] not in ("status-detail",):
                target_btn = ("status-detail", "状態を確認", None)
    if not impact_lines:
        impact_lines.append("この結果の記録内容に基づき同期が終了しました。")
    if not next_lines:
        next_lines.append(
            "詳細は範囲別結果や技術詳細から確認できます。"
            if context == "past" else "詳細は技術詳細または範囲別結果を確認してください。"
        )
    return cause_heading, cause_body, impact_lines, next_lines, target_btn


def _edge_dir_guide(pos, count, neg_sym, pos_sym):
    """P2-M03: 端の位置では実際に移動可能な方向のみ案内する。"""
    if count <= 1:
        return ""
    parts = []
    if pos > 0:
        parts.append(neg_sym)
    if pos < count - 1:
        parts.append(pos_sym)
    return "".join(parts)


def build_result_v2_view(snapshot, app, *, context="current", past_run=None, focus_key="primary",
                         prev_bot_key="scopes", counts_known_override=None, abnormal_override=False,
                         can_exit=False):
    """P2-D01 / P2-D03 / UI v3 P1 準拠の同期結果画面ペイロードを構築する。"""
    exp_dest = expected_destination_id(app) if app is not None else None
    hist = snapshot["history"]
    is_past = context == "past"
    is_browse = context == "browse"

    if is_past:
        res_desc = describe_run_record(
            past_run,
            abnormal=bool(abnormal_override),
            expected_dest=exp_dest,
            counts_known=counts_known_override,
            unconfirmed=(past_run is None),
        )
        run = past_run if isinstance(past_run, dict) and res_desc["key"] != "unconfirmed" else None
    else:
        res_desc = snapshot.get("execution_result") or resolve_execution_result(snapshot, app=app)
        run = res_desc.get("run")

    when = format_short_time((run or {}).get("finished_at") or (run or {}).get("started_at")) if run else "日時未確認"
    if not run and not is_past and hist.get("unconfirmed_stamp"):
        when = format_short_time(hist["unconfirmed_stamp"])
    counts_known, chips = _build_counts_chips(res_desc)
    total = (res_desc.get("counts") or {}).get("total") if counts_known else None
    total_text = f"{total} 項目" if (counts_known and isinstance(total, int)) else "対象項目数 不明"
    subline = f"{when}  ·  {total_text}"
    if res_desc["key"] in ("empty", "empty_history", "unrecorded"):
        subline = "記録済み項目なし"

    pending_apply_cnt = (res_desc.get("counts") or {}).get("pending_apply", 0) if counts_known else 0
    reason_lvl = res_desc.get("level", "text")
    if res_desc["key"] in ("stopped", "failed", "abnormal_ended"):
        reason_title = "共有コア・保存先の競合" if "共有コア" in str(res_desc.get("reason", "")) else "中断・停止理由"
        if res_desc["key"] == "failed":
            reason_title = "エラー概要"
        reason_text = _sanitize_notice_line(res_desc.get("reason"), "理由を確認できません。")
        if _is_connection_reason_text(reason_text):
            _, c_heading, _, _ = classify_connection_error(reason_text, wifi_state="unknown", for_diag=False)
            reason_text = f"接続・確認異常（{c_heading}）"
        if pending_apply_cnt > 0:
            reason_text = (reason_text + "  実行時点では反映待ちがありました（現在の反映可否はメニューで確認）。") if is_past else (
                reason_text + "  反映待ちもあります。原因詳細から状態確認へ進めます。"
            )
    elif res_desc["key"] == "pending_apply":
        reason_title = "当時の結果" if is_past else "今回の結果"
        rec_avail = (snapshot.get("receipts", {}).get("status") == "available") if isinstance(snapshot, dict) else False
        if is_past:
            reason_text = "実行時点では反映待ちの受信データがありました（現在の可否はメニューで確認）。"
        elif is_browse:
            reason_text = (
                "受信データがあります。ホームまたはメニューから反映待ちを確認できます。"
                if rec_avail
                else "記録上は反映待ちがありますが、現在の受信状態を確認できません。状態確認から確認してください。"
            )
        elif rec_avail:
            reason_text = "受信データはまだ端末に反映されていません。「受信データを確認」から進めます。"
        else:
            reason_text = "記録上は反映待ちがありますが、現在の受信状態を確認できません。「状態を確認」から確認してください。"
    elif res_desc["key"] == "unconfirmed":
        reason_title = "記録状態"
        reason_text = _sanitize_notice_line(res_desc.get("reason"), "最新の同期結果を確定できません。")
    else:
        reason_title = "当時の結果" if is_past else "今回の結果"
        reason_text = _sanitize_notice_line(res_desc.get("reason") or res_desc.get("headline", ""))

    scopes_list = (run or {}).get("scopes") if isinstance(run, dict) else None
    has_scopes = isinstance(scopes_list, list) and len(scopes_list) > 0

    if is_past:
        p_action = ("reason", "原因詳細", True) if res_desc["key"] in ("stopped", "failed", "abnormal_ended", "unconfirmed") else (
            ("reason", "結果詳細", True) if run is not None else ("back", "履歴へ戻る", True)
        )
        bot_btns = [{"key": "scopes", "label": "項目別結果", "enabled": has_scopes}] if has_scopes else []
    elif is_browse:
        # 閲覧文脈（ホームの「同期結果・履歴」入口）では実行操作を出さない
        if res_desc["key"] in ("stopped", "failed", "abnormal_ended"):
            p_action = ("reason", "原因詳細", True)
        elif res_desc["key"] in ("unconfirmed", "unrecorded", "confirming"):
            p_action = ("status", "状態を確認", True)
        elif run is not None:
            p_action = ("reason", "結果詳細", True)
        else:
            p_action = ("home", "ホームへ戻る", True)
        bot_btns = [
            {"key": "scopes", "label": "項目別結果" if has_scopes else "項目結果未確認", "enabled": has_scopes},
            {"key": "history", "label": "同期履歴", "enabled": True},
        ]
    else:
        if res_desc["key"] in ("stopped", "failed", "abnormal_ended"):
            p_action = ("reason", "原因を確認", True)
        elif res_desc["key"] == "pending_apply":
            rec_avail = (snapshot.get("receipts", {}).get("status") == "available") if isinstance(snapshot, dict) else False
            p_action = ("receive", "受信データを確認", True) if rec_avail else ("status", "状態を確認", True)
        elif res_desc["key"] in ("unconfirmed", "unrecorded", "confirming"):
            p_action = ("status", "記録状態を確認", True)
        elif can_exit and res_desc["key"] in ("synced", "unchanged"):
            p_action = ("exit", "終了", True)
        else:
            p_action = ("home", "ホームへ戻る", True)
        hist_ok = hist["status"] != "unavailable"
        bot_btns = [
            {"key": "scopes", "label": "項目別結果" if has_scopes else "項目結果未確認", "enabled": has_scopes},
            {"key": "history", "label": "同期履歴", "enabled": hist_ok},
        ]

    # 有効なボタン集合を決定しフォーカス修復
    valid_bot = [b["key"] for b in bot_btns if b["enabled"]]
    if focus_key == "primary":
        eff_focus = "primary"
    elif focus_key in valid_bot:
        eff_focus = focus_key
    elif valid_bot:
        eff_focus = prev_bot_key if prev_bot_key in valid_bot else valid_bot[0]
    else:
        eff_focus = "primary"

    primary_btn = {"key": p_action[0], "label": p_action[1], "enabled": p_action[2], "focused": (eff_focus == "primary")}
    bottom_render = [{**b, "focused": (eff_focus == b["key"])} for b in bot_btns]

    if not valid_bot:
        f_left = ""
    elif eff_focus == "primary":
        f_left = "↓ 選択"
    elif len(valid_bot) == 1:
        f_left = "↑ 選択"
    else:
        bpos = valid_bot.index(eff_focus)
        lr_dir = _edge_dir_guide(bpos, len(valid_bot), "←", "→")
        f_left = f"↑ {lr_dir} 選択".strip()
    if is_browse:
        f_left = f"{f_left}   R 履歴".strip() if f_left else "R 履歴"
        f_right = "A 決定   B 戻る"
    elif can_exit:
        f_right = "A 決定   B ホーム"
    else:
        f_right = "A 決定   B 戻る"

    main_headline = "反映待ちがありました" if (is_past and res_desc["key"] == "pending_apply") else res_desc["headline"]
    rows_compat = [f"結果  {main_headline}"]
    if res_desc.get("reason"):
        rows_compat.append(res_desc["reason"])
    rows_compat.append(primary_btn["label"])
    rows_compat.extend(b["label"] for b in bot_btns if b["enabled"])

    out = {
        "layout": "result-v2",
        "title": "同期結果",
        "status_badge": "過去の結果" if is_past else "",
        "result_summary": {
            "headline": f"{res_desc['icon']} {main_headline}",
            "level": res_desc["level"],
            "subline": subline,
            "duration_text": res_desc.get("duration_text", "—"),
        },
        "counts_known": counts_known,
        "count_chips": chips,
        "counts_unknown_text": "項目別結果は未確認",
        "counts_empty_text": "項目集計なし" if not chips else "",
        "reason_title": reason_title,
        "reason_text": reason_text,
        "reason_level": reason_lvl,
        "primary_btn": primary_btn,
        "bottom_btns": bottom_render,
        "controls": (f_left, f_right),
        "rows": rows_compat,
        "focus": 0,
        "_eff_focus_key": eff_focus,
        "_valid_bot": valid_bot,
        "_primary_action": p_action[0],
        "_res_desc": res_desc,
        "_run": run,
    }
    if is_browse:
        out["tabs"] = [
            {"key": "result", "label": "最新結果", "active": True},
            {"key": "history", "label": "同期履歴", "active": False},
        ]
        out["last_success_inline"] = _last_success_display(snapshot["last_success"])
    return out


def build_history_v2_view(snapshot, app, *, focus_id=None, focus_idx=0, tabbed=False):
    """P2-D05 A案: 日時 → 所要時間 → 結果 列順の同期履歴一覧を構築する。"""
    hist = snapshot["history"]
    dest = snapshot["destination"]
    ls = snapshot["last_success"]
    exp_dest = expected_destination_id(app) if app is not None else None

    if ls.get("status") == "confirmed":
        ls_txt, ls_lvl = format_short_time(ls.get("at")), "ok"
    elif ls.get("status") == "none":
        ls_txt, ls_lvl = "確認済み成功記録なし", "info"
    else:
        ls_txt, ls_lvl = "不明", "warn"

    hrows = []
    res_cur = snapshot.get("execution_result") or resolve_execution_result(snapshot, app=app)
    cur_run = res_cur.get("run")
    if res_cur["key"] == "unconfirmed":
        stamp = format_short_time(hist.get("unconfirmed_stamp")) if hist.get("unconfirmed_stamp") else "日時未確認"
        hrows.append({
            "id": "cur-unconfirmed",
            "when": stamp,
            "duration": "—",
            "icon": "?",
            "result_text": "結果未確認",
            "level": "warn",
            "tag": "最新（未確定）",
            "actionable": False,
            "run": None,
            "abnormal": False,
            "counts_known": False,
        })
    elif isinstance(cur_run, dict):
        when = format_short_time(cur_run.get("finished_at") or cur_run.get("started_at"))
        hrows.append({
            "id": str(cur_run.get("run_id") or "current"),
            "when": when,
            "duration": res_cur.get("duration_text", "—"),
            "icon": res_cur["icon"],
            "result_text": res_cur["short"],
            "level": res_cur["level"],
            "tag": "最新",
            "actionable": True,
            "run": cur_run,
            "abnormal": bool(hist.get("abnormal_ended")),
            "counts_known": bool(hist.get("counts_known", True)),
        })

    prev = hist.get("previous")
    if isinstance(prev, dict):
        prev_bad = bool(hist.get("prev_corrupt"))
        pdesc = describe_run_record(
            prev,
            expected_dest=exp_dest,
            counts_known=hist.get("prev_counts_known"),
            unconfirmed=prev_bad,
        )
        p_unconf = bool(prev_bad or pdesc["key"] == "unconfirmed")
        pwhen = "日時未確認" if p_unconf else format_short_time(prev.get("finished_at") or prev.get("started_at"))
        hrows.append({
            "id": str(prev.get("run_id") or "previous"),
            "when": pwhen,
            "duration": pdesc.get("duration_text", "—"),
            "icon": pdesc["icon"],
            "result_text": pdesc["short"],
            "level": pdesc["level"],
            "tag": "過去",
            "actionable": (not p_unconf),
            "run": None if p_unconf else prev,
            "abnormal": (not p_unconf and pdesc["key"] == "abnormal_ended"),
            "counts_known": (not p_unconf and bool(hist.get("prev_counts_known", True))),
        })

    sel_idx = focus_idx
    if focus_id:
        for idx, r in enumerate(hrows):
            if r["id"] == focus_id:
                sel_idx = idx
                break
    elif hrows:
        # 初期フォーカスは閲覧可能な最新行
        first_act = next((i for i, r in enumerate(hrows) if r.get("actionable")), 0)
        sel_idx = first_act
    if hrows:
        sel_idx = max(0, min(sel_idx, len(hrows) - 1))

    empty_msg, empty_sub = "", ""
    if not hrows:
        if hist["status"] == "unavailable":
            empty_msg = "履歴を取得できません"
            empty_sub = _sanitize_notice_line(hist.get("error"), "同期履歴ファイルを読み取れません。")
        elif hist["status"] == "unrecorded":
            empty_msg = "履歴未記録"
            empty_sub = "同期済み記録はありますが詳細履歴がありません。"
        elif hist.get("never_synced_confirmed"):
            empty_msg = "まだ同期していません"
            empty_sub = "初回の同期を実行するとここに履歴が表示されます。"
        else:
            empty_msg = "同期履歴なし"
            empty_sub = "保存されている同期履歴はありません。"

    act_indices = [i for i, r in enumerate(hrows) if r.get("actionable")]
    any_act = bool(act_indices)
    cur_act = bool(hrows and hrows[sel_idx].get("actionable"))
    if sel_idx in act_indices and len(act_indices) >= 2:
        apos = act_indices.index(sel_idx)
        f_left = f"{_edge_dir_guide(apos, len(act_indices), '↑', '↓')} 選択"
    else:
        f_left = ""
    if tabbed:
        f_left = f"{f_left}   L 最新結果".strip() if f_left else "L 最新結果"
    f_right = "A 過去結果   B 戻る" if cur_act else "B 戻る"
    if not any_act and not hrows:
        f_right = "B 戻る"

    rows_compat = [f"{r['when']} {r['duration']} {r['result_text']}" for r in hrows] or [empty_msg]
    out = {
        "layout": "history-v2",
        "title": "同期結果" if tabbed else "同期履歴",
        "last_success_text": ls_txt,
        "last_success_level": ls_lvl,
        "dest_text": dest.get("display", "未設定"),
        "history_rows": hrows,
        "empty_message": empty_msg,
        "empty_sub": empty_sub,
        "controls": (f_left, f_right),
        "rows": rows_compat,
        "focus": sel_idx,
        "_hrows": hrows,
    }
    if tabbed:
        out["tabs"] = [
            {"key": "result", "label": "最新結果", "active": False},
            {"key": "history", "label": "同期履歴", "active": True},
        ]
    return out


def build_result_scopes_view(run_data, *, folder_labels=None, context="current", focus_scope_id=None):
    """P2-D06: 1項目=1安定IDで記録順の項目別結果リストを構築する。"""
    scopes = (run_data or {}).get("scopes") if isinstance(run_data, dict) else None
    if not isinstance(scopes, list) or not scopes:
        empty_row = "項目結果未確認" if run_data is None else "項目別の結果は記録されていません"
        return {
            "layout": "list",
            "title": "項目別結果",
            "status_badge": "過去の結果" if context == "past" else "",
            "rows": [empty_row],
            "actionable": [False],
            "row_colors": [WARN if run_data is None else MUTED],
            "controls": ("", "B 戻る"),
            "focus": 0,
            "_entries": [None],
            "_scope_ids": [None],
        }
    rows, actionable, entries, scope_ids, rcolors = [], [], [], [], []
    for entry in scopes:
        if not isinstance(entry, dict) or not entry.get("id"):
            rows.append("項目結果未確認")
            actionable.append(False)
            entries.append(None)
            scope_ids.append(None)
            rcolors.append(WARN)
            continue
        icon, badge = format_scope_badge(entry)
        outcome = classify_scope_outcome(entry)
        col = LEVEL_COLORS.get(OUTCOME_LEVELS.get(outcome, "info"), TEXT)
        rows.append(f"{icon} {_scope_display_name(entry, folder_labels)}  [{badge}]")
        actionable.append(True)
        entries.append(entry)
        scope_ids.append(entry["id"])
        rcolors.append(col)

    act_s_indices = [i for i, e in enumerate(entries) if e is not None]
    def_idx = act_s_indices[0] if act_s_indices else 0
    if focus_scope_id and focus_scope_id in scope_ids:
        def_idx = scope_ids.index(focus_scope_id)
    else:
        for i, e in enumerate(entries):
            if e and classify_scope_outcome(e) in ("stopped", "failed"):
                def_idx = i
                break
    if def_idx in act_s_indices and len(act_s_indices) >= 2:
        spos = act_s_indices.index(def_idx)
        f_left = f"{_edge_dir_guide(spos, len(act_s_indices), '↑', '↓')} 選択"
    else:
        f_left = ""
    f_right = "A 詳細   B 戻る" if any(actionable) else "B 戻る"
    return {
        "layout": "list",
        "title": "項目別結果",
        "status_badge": "過去の結果" if context == "past" else "",
        "rows": rows,
        "actionable": actionable,
        "row_colors": rcolors,
        "controls": (f_left, f_right),
        "focus": def_idx,
        "_entries": entries,
        "_scope_ids": scope_ids,
    }


def build_reason_detail_blocks(run_data, res_desc, app, snapshot, *, context="current", allow_fn=None):
    """P2-D04 / P2-M02: 原因詳細本文ブロックと安全な誘導ボタン一覧を構築する。"""
    pend_present = (snapshot["pending"]["sync_pending"] == "present") if context in ("current", "browse") else False
    receipts_avail = (snapshot.get("receipts", {}).get("status") == "available") if isinstance(snapshot, dict) else False
    has_pa = bool((res_desc.get("counts") or {}).get("pending_apply", 0) > 0 if res_desc.get("counts_known") else False)
    head, body, impacts, nexts, target_btn = _classify_cause_hint(
        res_desc.get("reason", ""), res_desc["key"], run_data,
        pending_present=pend_present, has_pending_apply=has_pa, context=context,
        receipts_available=receipts_avail,
    )
    blocks = [
        ("heading", head, res_desc.get("level", "warn")),
        ("text", body, "text"),
        ("spacer",),
        ("heading", "当時の同期への影響" if context == "past" else "今回の同期への影響", "info"),
    ]
    for imp in impacts:
        blocks.append(("text", imp, "text"))
    blocks.extend([("spacer",), ("heading", "確認の目安" if context == "past" else "次に確認すること", "info")])
    for nx in nexts:
        blocks.append(("text", nx, "text"))

    buttons = []
    if context in ("current", "browse") and target_btn is not None:
        t_page, t_label, op_need = target_btn
        can_go = True
        block_reason = ""
        if callable(allow_fn) and op_need:
            block_reason = allow_fn(op_need)
            if block_reason:
                can_go = False
        if can_go:
            buttons.append({"key": t_page, "label": t_label, "enabled": True})
        else:
            blocks.extend([("spacer",), ("text", f"操作制限中: {block_reason}", "warn")])
    buttons.append({"key": "tech-detail", "label": "技術詳細を見る", "enabled": True})
    return blocks, buttons


def build_tech_detail_blocks(run_data, scope_entry, res_desc, snapshot, *, context="current"):
    """P2-D04 / D09-04: 技術詳細（原文・内部ID・管理ファイル・パス）を構築する。"""
    blocks = [("heading", "実行・記録情報", "info")]
    if context == "past":
        blocks.append(("kv", "表示対象", "過去の同期記録（現在の待機・排他状態は含みません）", "info"))
    if isinstance(run_data, dict):
        blocks.append(("kv", "実行ID", run_data.get("run_id") or "不明", "text"))
        blocks.append(("kv", "接続先ID", run_data.get("destination_id") or "不明", "text"))
        blocks.append(("kv", "記録状態", run_data.get("state") or "不明", "text"))
        if run_data.get("stop_phase"):
            blocks.append(("kv", "停止段階", run_data["stop_phase"], "text"))
        blocks.append(("kv", "開始時刻", run_data.get("started_at") or "不明", "text"))
        blocks.append(("kv", "終了時刻", run_data.get("finished_at") or "不明", "text"))
        if run_data.get("summary"):
            blocks.append(("kv", "原文メッセージ", str(run_data["summary"]), "warn"))
    else:
        blocks.append(("text", f"実行結果レコード: {res_desc.get('reason') or '記録なし'}", "warn"))

    if context == "current":
        blocks.extend([("spacer",), ("heading", "管理状態ファイル", "info")])
        pend = snapshot.get("pending", {})
        blocks.append(("kv", "pending.json", f"{pend.get('sync_pending', 'unknown')} ({pend.get('sync_error') or '異常なし'})", "text"))
        blocks.append(("kv", "sync-status.json 観測", snapshot.get("history", {}).get("status", "unknown"), "text"))
        if snapshot.get("history", {}).get("error"):
            blocks.append(("kv", "履歴エラー原文", snapshot["history"]["error"], "warn"))
    if isinstance(scope_entry, dict):
        blocks.extend([("spacer",), ("heading", "対象範囲詳細", "info")])
        blocks.append(("kv", "範囲ID", scope_entry.get("id", "不明"), "text"))
        for line in result_detail_rows(scope_entry):
            blocks.append(("text", line, "text"))
    return blocks


def _scope_outcome_summary(outcome, context="current"):
    """R2-m03: 範囲別結果詳細向けの利用者向け説明を返す。"""
    if outcome == "synced":
        return "この範囲の同期処理が完了しました（更新がない場合も含みます）。"
    if outcome == "unchanged":
        return "前回の同期から変更がなかったため、双方向同期を省略しました。"
    if outcome == "pending_apply":
        return ("実行時点で端末への反映待ちがありました（現在の可否はメニューで確認できます）。"
                if context == "past" else "受信データがあります。メニューの「受信データの反映」から確認できます。")
    if outcome == "stopped":
        return ("この同期では安全のため該当範囲を停止しました。"
                if context == "past" else "安全のため該当範囲の同期を停止しました。設定や原因を確認してください。")
    if outcome == "failed":
        return ("この同期では該当範囲の処理が完了できませんでした。"
                if context == "past" else "該当範囲の同期処理に失敗しました。接続や状態を確認してください。")
    if outcome == "not_run":
        return ("前の範囲で停止したため、この記録では未実施となりました（設定は維持されます）。"
                if context == "past" else "前の範囲で停止したため、今回の同期では実行されませんでした（設定は有効のままです）。")
    if outcome == "running":
        return "現在この範囲を同期中です。"
    if outcome == "queued":
        return "前の範囲の完了後に処理されます。"
    return ""


def build_result_detail_blocks(entry, *, context="current"):
    """P2-2 / R2-m03: 範囲の結果詳細（利用者向け説明中心、技術情報は技術詳細へ分離）を構築する。"""
    if not isinstance(entry, dict):
        return [("text", "詳細は記録されていません", "warn")]
    outcome = classify_scope_outcome(entry)
    outcome_label = OUTCOME_DISPLAY.get(outcome, (entry.get("state", "-"), ""))[0]
    blocks = [
        ("kv", "状態", outcome_label, OUTCOME_LEVELS.get(outcome, "text")),
    ]
    if entry.get("stage"):
        blocks.append(("kv", "状況", _sanitize_notice_line(entry["stage"], outcome_label), "text"))
    started = entry.get("started_at")
    finished = entry.get("finished_at")
    blocks.append(("kv", "開始", started if _valid_timestamp(started) else "不明", "text"))
    blocks.append(("kv", "終了", finished if _valid_timestamp(finished) else "不明", "text"))
    blocks.append(("kv", "所要時間", format_duration(entry.get("duration_sec")), "text"))
    guide_text = _scope_outcome_summary(outcome, context=context)
    if guide_text:
        blocks.extend([("spacer",), ("heading", "説明", "info"), ("text", guide_text, "text")])
    if entry.get("error"):
        blocks.extend([
            ("spacer",),
            ("heading", "理由", "warn"),
            ("text", _sanitize_notice_line(entry["error"], "詳細は「X 技術詳細」から確認できます。"), "text"),
        ])
    detail = entry.get("detail")
    tech_keys = ("conflict_archive", "local", "remote", "local_backup", "drive_backup", "bundle_sha256")
    if isinstance(detail, dict) and detail.get("conflicts"):
        blocks.append(("spacer",))
        blocks.append(("heading", "競合ファイル（上書きせず保全）", "warn"))
        for c_name in detail["conflicts"]:
            blocks.append(("kv", "競合ファイル", str(c_name), "warn"))
    has_tech = bool(entry.get("id") or entry.get("error") or (
        isinstance(detail, dict) and any(detail.get(k) not in (None, "", "-") for k in tech_keys)
    ))
    if has_tech:
        blocks.extend([
            ("spacer",),
            ("kv", "技術情報", "原文・範囲ID・保存先パス・SHA-256 は X「技術詳細」で確認", "info"),
        ])
    return blocks


def build_status_detail_blocks(snapshot, app=None, init_error=""):
    """P2-2 / P2-M02: 状態確認（scroll-text）の本文ブロックと安全ボタンを構築する。"""
    blocks = []
    buttons = []
    if app is None:
        reason = _sanitize_notice_line(" ".join(str(init_error or "").split()), "アプリを初期化できませんでした")
        blocks.append(("heading", "初期化エラー", "err"))
        blocks.append(("text", reason, "text"))
    if snapshot["notices"]:
        for n in snapshot["notices"]:
            lv = n.get("level", "warn")
            blocks.append(("heading", n["short"], lv))
            for d in n.get("details", ()):
                blocks.append(("text", _sanitize_notice_line(d, "詳細は技術詳細をご確認ください"), "text"))
            if n["id"] == "I_RECEIPTS_WAIT" and n.get("action_page") is None and app is not None:
                if snapshot["activity"]["self_state"] == "sync":
                    blocks.append(("text", "現在は同期中のため反映操作を実行できません。", "warn"))
                elif snapshot["pending"]["sync_pending"] != "absent":
                    blocks.append(("text", "未完了の同期処理が残っているため、解消後に反映できます。", "warn"))
            blocks.append(("spacer",))
            if app is not None and n.get("action_page") and n.get("action_label"):
                if not any(b["key"] == n["action_page"] for b in buttons):
                    buttons.append({"key": n["action_page"], "label": n["action_label"], "enabled": True})
    elif app is not None:
        blocks.append(("heading", "正常", "ok"))
        blocks.append(("text", "現在の制限や異常はありません。", "text"))
        blocks.append(("spacer",))
    blocks.append(("heading", "ストレージ容量", "info"))
    for item in snapshot["storage"]["items"]:
        lv = "warn" if (item["low"] or item["status"] != "ok") else "text"
        lbl = f"{item['label']}（空き少）" if item["low"] else item["label"]
        blocks.append(("kv", lbl, item["text"], lv))
    return blocks, buttons


def scope_badge_info(scopes, indices, unsupported_reason=None, *, certified_ok=True):
    """P2: 同期対象の認定状態・ON数/総数・未対応/未認定/取得不能を統一フォーマットで返す。"""
    if not certified_ok:
        return ("unavailable", "取得不能", 0, 0, "warn", "？")
    if not indices:
        reason = str(unsupported_reason or "")
        if any(tok in reason for tok in ("未認定", "共有", "対象外", "競合")):
            return ("unrecognized", "未認定", 0, 0, "muted", "×")
        return ("unsupported", "未対応", 0, 0, "muted", "－")
    on_n = sum(1 for i in indices if scopes[i].get("enabled"))
    tot = len(indices)
    if on_n == tot:
        return ("on", f"ON ({on_n}/{tot})", on_n, tot, "ok", "●")
    if on_n == 0:
        return ("off", f"OFF (0/{tot})", 0, tot, "text", "○")
    return ("partial", f"一部 ({on_n}/{tot})", on_n, tot, "warn", "◐")


def build_storage_v3_cards(storage_cache, app=None):
    """P2: 既存5秒キャッシュのストレージ状態と確認済み保存先役割をカード構築する（走査なし）。"""
    obs = storage_cache if isinstance(storage_cache, dict) and "items" in storage_cache else observe_storage()
    gib = 1024 ** 3
    tib = 1024 ** 4
    role_names = {
        "roms": "ROM",
        "saves": "ゲーム内セーブ",
        "states": "ステート",
        "artwork": "画像",
        "metadata": "説明",
        "bios": "BIOS",
        "configs": "設定",
    }
    mounts = (("SD1", "/mnt/mmc"), ("SD2", "/mnt/sdcard"))
    items_by_lbl = {it.get("label"): it for it in obs.get("items", ())}
    scopes = getattr(app, "scopes", ()) if app else ()
    cards = []
    for lbl, mpath in mounts:
        it = items_by_lbl.get(lbl, {"label": lbl, "status": "unmounted", "text": "未マウント", "ratio": None, "low": False})
        st = it.get("status", "unmounted")
        roles = []
        prefix = mpath.rstrip("/") + "/"
        for sc in scopes or ():
            loc = sc.get("local")
            if isinstance(loc, str) and (loc == mpath or loc.startswith(prefix)):
                cat = _scope_category_fallback(sc.get("remote", ""))
                rname = role_names.get(cat)
                if rname and rname not in roles:
                    roles.append(rname)
        roles_text = ("確認済み保存先: " + " / ".join(roles)) if roles else "確認済み保存先: 割り当てなし"
        if st == "ok":
            total = int(it.get("total", 0) or 0)
            free = int(it.get("free", 0) or 0)
            used = max(0, total - free)
            unit = tib if total >= tib else gib
            u_lbl = "TiB" if total >= tib else "GiB"
            detail = f"使用 {used / unit:.1f} / {total / unit:.1f} {u_lbl}（空き {free / unit:.1f} {u_lbl}）"
            low = bool(it.get("low"))
            cards.append({
                "label": lbl,
                "mount_path": mpath,
                "status": "ok",
                "status_text": "空き少 (<15%)" if low else "マウント済み",
                "detail_text": detail,
                "used_ratio": (used / total) if total > 0 else 0.0,
                "low": low,
                "note": "空き容量 15% 未満です（表示のみで同期開始は禁止しません）" if low else "",
                "roles_text": roles_text,
            })
        elif st == "unmounted":
            cards.append({
                "label": lbl,
                "mount_path": mpath,
                "status": "unmounted",
                "status_text": "未マウント",
                "detail_text": "ストレージは未マウントです",
                "used_ratio": None,
                "low": False,
                "note": "容量取得は行いません",
                "roles_text": roles_text,
            })
        else:
            raw_t = it.get("text", "未確認")
            cards.append({
                "label": lbl,
                "mount_path": mpath,
                "status": "unavailable",
                "status_text": raw_t,
                "detail_text": "容量情報を取得できません（" + str(raw_t) + "）",
                "used_ratio": None,
                "low": False,
                "note": "容量値不正または取得エラーのため使用率バーを表示しません",
                "roles_text": roles_text,
            })
    return cards


def build_scope_path_blocks(scope):
    """P2: 個別同期範囲の詳細・完全パス表示ブロックを構築する。"""
    fmt = "Pickles (tar 書庫・手動反映)" if scope.get("format") == "pickles" else "通常 (rclone bisync)"
    blocks = [
        ("heading", scope.get("label", scope.get("id", "同期範囲")), "ok" if scope.get("enabled") else "text"),
        ("kv", "識別 ID", scope.get("id", "-"), "info"),
        ("kv", "現在の設定", "ON（有効）" if scope.get("enabled") else "OFF（無効）", "ok" if scope.get("enabled") else "muted"),
        ("kv", "同期方式", fmt, "text"),
    ]
    if scope.get("rom_scope"):
        blocks.append(("kv", "対象コア", Path(scope["local"]).name, "text"))
    blocks.extend([
        ("spacer",),
        ("kv", "端末パス", scope.get("local", "-"), "text"),
        ("kv", "Drive パス", scope.get("remote", "-"), "info"),
        ("spacer",),
        ("text", "※ 画面上の対応表示は設定値であり、両端一致や実ファイル存在の保証ではありません。", "muted"),
    ])
    return blocks


def _drive_file_kind_label(mime_type, name, *, short=False):
    """F1 (#61/#44): ファイル拡張子と MIME タイプから利用者向けの種別ラベルを返す。"""
    ext = Path(str(name or "")).suffix.lstrip(".").lower()
    mime = str(mime_type or "").lower()
    if ext in ("tar", "zip", "7z", "gz") or "tar" in mime or "zip" in mime:
        return "アーカイブ" if short else (f"アーカイブ ({ext})" if ext else "アーカイブ")
    if ext in ("gba", "sfc", "smc", "nes", "gb", "gbc", "md", "gen", "pce", "chd", "iso", "pbp", "nds", "n64", "bin", "rom", "cue"):
        return "ROM" if short else f"ROM ({ext})"
    if ext in ("srm", "sav", "eep", "fla", "sra", "mpk", "ram", "nv", "rtc", "mcr") or ext.startswith("state") or ext == "st0":
        return "セーブ/ステート" if short else f"セーブ/ステート ({ext})"
    if ext in ("png", "jpg", "jpeg", "webp", "svg", "gif") or mime.startswith("image/"):
        return "画像" if short else (f"画像 ({ext})" if ext else "画像")
    if ext in ("json", "cfg", "opt", "rmp", "ini", "txt") or mime.startswith("text/") or "json" in mime:
        return "テキスト/設定" if short else (f"テキスト/設定 ({ext})" if ext else "テキスト")
    if mime.startswith("application/vnd.google-apps."):
        if short:
            if mime.endswith(".spreadsheet"):
                return "Google表計算"
            if mime.endswith(".presentation"):
                return "Googleスライド"
            return "Google文書"
        return "Google ドキュメント"
    return "ファイル" if short else (f"ファイル ({ext})" if ext else "ファイル")


def _format_drive_size(size, *, include_bytes=False):
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        return "情報なし"
    if size < 1024:
        return f"{size} B"
    val = float(size)
    for unit in ("KB", "MB", "GB", "TB"):
        val /= 1024.0
        if val < 1024.0 or unit == "TB":
            short = f"{val:.1f} {unit}" if val < 100 else f"{int(round(val))} {unit}"
            return f"{short} ({size:,} B)" if include_bytes else short
    return f"{size:,} B"


def build_folder_details_blocks(browser, profile):
    """P2/F1: Google Drive フォルダ詳細の長階層・全文ID表示ブロックを構築する。"""
    trail = getattr(browser, "trail", ()) if browser else ()
    full_id = trail[-1].id if trail else "-"
    hier = "マイドライブ / " + " / ".join(f.name for f in trail) if trail else "マイドライブ"
    prev_ids = set((profile or {}).get("previous_folder_ids", []))
    prod_id = (profile or {}).get("production_root_id")
    if full_id == prod_id:
        st_lbl, st_lv = "現在の同期先", "ok"
    elif full_id in prev_ids:
        st_lbl, st_lv = "以前の同期先（復帰可能）", "warn"
    else:
        st_lbl, st_lv = "参照中のフォルダ", "info"
    f_cnt = len(getattr(browser, "folders", ()) or ()) if browser else 0
    file_cnt = len(getattr(browser, "files", ()) or ()) if browser else 0
    return [
        ("heading", trail[-1].name if trail else "マイドライブ", "ok"),
        ("kv", "状態", st_lbl, st_lv),
        ("kv", "現在ページ内訳", f"フォルダ {f_cnt} 件 / ファイル {file_cnt} 件", "text"),
        ("kv", "完全階層", hier, "text"),
        ("kv", "フォルダ ID", full_id, "info"),
        ("spacer",),
        ("text", "※ 読み取り専用参照（ファイルは同期先として選択できません）。", "muted"),
    ]


def _initial_browser_target(app):
    """設定済みの同期先フォルダ ID があればファイルブラウザの初期表示対象として返す。"""
    prof = getattr(app, "profile", None) or {}
    root_id = str(prof.get("production_root_id") or "").strip()
    if not root_id or root_id.lower() == "root":
        return None
    return root_id


def build_file_details_blocks(file_entry, browser=None):
    """F1 (#61): Google Drive ファイルの読み取り専用詳細ブロックを構築する。"""
    if file_entry is None:
        return [("heading", "ファイル情報を確認できません", "warn")]
    trail = getattr(browser, "trail", ()) if browser else ()
    hier = "マイドライブ / " + " / ".join(f.name for f in trail) if trail else "マイドライブ"
    name = getattr(file_entry, "name", "-")
    mime = getattr(file_entry, "mime_type", "") or "-"
    size = getattr(file_entry, "size", None)
    mod = getattr(file_entry, "modified_time", "") or ""
    mod_disp = mod.replace("T", " ").rstrip("Z")[:19] if mod else "情報なし"
    kind_lbl = _drive_file_kind_label(mime, name)
    size_disp = _format_drive_size(size, include_bytes=True)
    return [
        ("heading", name, "info"),
        ("kv", "種別", kind_lbl, "text"),
        ("kv", "サイズ", size_disp, "text"),
        ("kv", "更新日時", mod_disp, "text"),
        ("kv", "現在の階層", hier, "text"),
        ("kv", "ファイル ID", getattr(file_entry, "id", "-"), "info"),
        ("kv", "MIME タイプ", mime, "muted"),
        ("spacer",),
        ("text", "※ ファイルは読み取り専用参照のみ可能です（同期先指定・削除・移動・ダウンロード不可）。", "muted"),
    ]


def build_destination_preview_v3(destination):
    """P2: 同期先変更・復帰確認画面のスクロール本文と戻る初期ボタンを構築する。"""
    returning = destination is not None and bool(getattr(destination, "returning", False))
    buttons = [{"key": "back", "label": "戻る", "enabled": True}]
    if destination is None:
        return [("heading", "同期先候補を照合中…", "warn")], buttons
    cur_trail = destination.current or ()
    sel_trail = destination.selected or ()
    cur_hier = "マイドライブ / " + " / ".join(f.name for f in cur_trail) if cur_trail else "マイドライブ"
    sel_hier = "マイドライブ / " + " / ".join(f.name for f in sel_trail) if sel_trail else "マイドライブ"
    cur_tail = cur_trail[-1].id[-8:] if cur_trail else "-"
    sel_tail = sel_trail[-1].id[-8:] if sel_trail else "-"
    target_caption = "復帰先" if returning else "変更先"
    blocks = [
        ("kv", f"現在の同期先 [{cur_tail}]", cur_hier, "info"),
        ("kv", f"{target_caption} [{sel_tail}]", sel_hier, "ok" if destination.before != destination.after else "warn"),
    ]
    if returning:
        blocks.append(("kv", "照合済みの範囲", f"{destination.verified_scopes} 件", "ok"))
    blocks.append(("spacer",))
    if destination.before != destination.after:
        blocks.extend([
            ("heading", "変更前の注意", "warn"),
            ("text", "同期先の切替時に履歴や認証設定を自動移行しません。データ混在を防ぎます。", "text"),
            ("text", "変更完了後はホームに戻り、手動で同期を開始してください。", "muted"),
        ])
        buttons.append({"key": "confirm", "label": "この同期先に復帰する" if returning else "この同期先に変更する", "enabled": True})
    else:
        blocks.append(("text", "現在と同じ同期先のため変更は実行できません。", "warn"))
    return blocks, buttons


def build_connection_blocks(connection_rows, diag=None):
    """P2: 接続診断結果のスクロール表示ブロックを構築する。"""
    blocks = []
    if isinstance(diag, dict) and diag.get("checked_at"):
        ok_st = diag.get("status") == "ok"
        blocks.append(("heading", "接続診断完了" if ok_st else "接続診断失敗", "ok" if ok_st else "err"))
        blocks.append(("kv", "実施時刻", diag["checked_at"], "info"))
        if diag.get("folder_name"):
            blocks.append(("kv", "確認済み同期先", diag["folder_name"], "text"))
        if diag.get("root_id"):
            blocks.append(("kv", "同期先 ID 末尾", str(diag["root_id"])[-12:], "muted"))
        blocks.append(("spacer",))
    for line in connection_rows or ():
        s = str(line)
        if "  " in s:
            k, v = s.split("  ", 1)
            lv = "err" if ("失敗" in v or "確認できません" in v) else ("ok" if "接続済み" in v or "ローカル試験" in v else "text")
            blocks.append(("kv", k.strip(), v.strip(), lv))
        else:
            blocks.append(("text", s, "text"))
    if isinstance(diag, dict) and diag.get("status") == "failed":
        cat = diag.get("category")
        if cat in _CONN_GUIDES:
            c_kind = cat
            c_heading, c_summary, c_next = _CONN_GUIDES[cat]
        else:
            c_kind, c_heading, c_summary, c_next = classify_connection_error(
                diag.get("error", ""),
                wifi_state=diag.get("wifi_state", "unknown"),
                for_diag=True,
            )
        blocks.extend([
            ("spacer",),
            ("heading", f"判定分類: {c_heading}", "err" if c_kind in ("auth_error", "drive_service_error") else "warn"),
            ("text", c_summary, "text"),
            ("heading", "次の確認先", "warn"),
            ("text", c_next, "text"),
        ])
    return blocks or [("text", "接続確認を選んでください", "muted")]


def build_app_info_blocks(app):
    """P2: アプリ情報のスクロール対応ブロックを構築する（長パス折返し・秘密値なし）。"""
    blocks = []
    for line in app_info_rows(app):
        s = str(line)
        if "  " in s:
            k, v = s.split("  ", 1)
            lv = "warn" if "試験" in v else ("info" if k == "管理領域" else "text")
            blocks.append(("kv", k.strip(), v.strip(), lv))
        else:
            blocks.append(("text", s, "text"))
    return blocks


def build_local_gdrive_banner(snap, diag=None):
    """P2: 通信なしでローカル確認済みの Google Drive 設定状態を 2 行で返す（設定済み≠接続済み）。"""
    if not isinstance(snap, dict):
        return [("設定状態を確認できません", "warn")]
    auth_info = snap.get("auth", {})
    dest_info = snap.get("destination", {})
    conn_info = snap.get("connection", {})
    auth_st = auth_info.get("status", "unknown")
    if auth_st == "lab":
        a_txt, a_lv = "認証設定: ローカル試験設定（通信なし）", "info"
    elif auth_st == "configured":
        a_txt, a_lv = "認証設定: 端末内設定済み（未接続）", "text"
    elif auth_st == "missing":
        a_txt, a_lv = "認証設定: 未設定（取り込みが必要）", "warn"
    else:
        a_txt, a_lv = "認証設定: 状態未確認", "warn"

    root_id = dest_info.get("root_id")
    dest_disp = dest_info.get("display", "未設定")
    d_part = f"同期先: {dest_disp}"
    if isinstance(diag, dict) and diag.get("checked_at") and (diag.get("root_id") == root_id):
        if diag.get("status") == "ok":
            d_part += f"  [診断 OK {diag['checked_at']}]"
            d_lv = "ok"
        else:
            d_part += f"  [診断失敗 {diag['checked_at']}]"
            d_lv = "err"
    else:
        d_part += "  [接続未診断]" if auth_st == "configured" else ""
        d_lv = "ok" if conn_info.get("status") == "ok" else "muted"
    return [(a_txt, a_lv), (d_part, d_lv)]


def _scope_bulk_confirm_view(mode, label, scopes, targets, *, enable=None):
    """P2: 種別一括・機種一括・種別内一括で共有する安全側確認ビューを構築する。"""
    on_before = sum(1 for i in targets if scopes[i].get("enabled"))
    tot = len(targets)
    blocks = [
        ("heading", label, "text"),
        ("kv", "認定対象数", f"{tot} 項目", "info"),
        ("kv", "変更前の有効数", f"{on_before} / {tot} 項目", "text"),
    ]
    buttons = [{"key": "back", "label": "戻る", "enabled": True}]
    if mode == "all_types":
        blocks.append(("text", "一括操作を選ぶと認定済みの全機種項目を更新します。", "text"))
        buttons.append({"key": "on", "label": f"すべて ON にする ({tot} 件 → {tot}/{tot})", "enabled": bool(tot)})
        buttons.append({"key": "off", "label": f"すべて OFF にする ({tot} 件 → 0/{tot})", "enabled": bool(tot)})
    else:
        after_n = tot if enable else 0
        act_str = "ON にする" if enable else "OFF にする"
        blocks.append(("kv", "変更後の有効数", f"{after_n} / {tot} 項目", "ok" if enable else "warn"))
        buttons.append({"key": "confirm", "label": f"対象 {tot} 件を {act_str}", "enabled": bool(tot)})
    blocks.extend([
        ("spacer",),
        ("text", "※ 未対応・未認定の項目は変更対象から除外されます。", "muted"),
    ])
    return blocks, buttons


def _sync_folder_kind(scope):
    """P3: 同期項目を 共通BIOS / ROM / ゲーム内セーブ / セーブステート / Catalogue / その他 へ分類する。"""
    cat = _scope_category_fallback(scope.get("remote", ""))
    if cat == "bios":
        return ("bios", "共通BIOS", cat)
    if cat == "roms":
        return ("roms", "ROM", cat)
    if cat == "saves":
        return ("saves", "ゲーム内セーブ", cat)
    if cat == "states":
        return ("states", "セーブステート", cat)
    if cat in ("artwork", "metadata"):
        return ("catalogue", "Catalogue", cat)
    return ("other", "その他", cat)


def _sync_folder_method_label(scope):
    if scope.get("format") == "pickles":
        return "tar方式・手動反映"
    return "通常（双方向同期）"


def _local_display_short(scope):
    """P3: Pickles の管理 bundle パスではなく profile の実保存先パスを短縮表示する。"""
    loc = str(scope.get("local") or "-")
    parts = [p for p in loc.replace("\\", "/").split("/") if p]
    if not parts:
        return loc
    if parts[0] == "mnt" and len(parts) >= 3:
        parts = parts[2:]
    return "/".join(parts[-3:]) if len(parts) > 3 else "/".join(parts)


def _drive_display_remote(scope):
    remote = str(scope.get("remote") or "-")
    if scope.get("format") == "pickles" and not remote.endswith("pickles.tar"):
        return remote.rstrip("/") + "/pickles.tar"
    return remote


def _scope_remote_candidates(app, scope):
    rem_candidates = {str(scope.get("remote", ""))}
    if app is not None and callable(getattr(app, "endpoints", None)):
        try:
            _, ep_r = app.endpoints(scope)
            rem_candidates.add(str(ep_r))
        except ERRORS:
            pass
    return rem_candidates


def _current_endpoint_fingerprint(app):
    """M02: 既存設定から現在の端点 fingerprint を特定する（特定不能時は空文字）。"""
    if app is None:
        return ""
    if getattr(app, "lab", None) is not None:
        return "local-lab"
    profile = getattr(app, "profile", None)
    if not isinstance(profile, dict):
        return ""
    part = profile.get("state_partition")
    if part is not None and part != "":
        return part if isinstance(part, str) and FINGERPRINT.fullmatch(part) else ""
    leg = profile.get("legacy_destination")
    if isinstance(leg, str) and FINGERPRINT.fullmatch(leg):
        return leg
    return ""


def _observe_pickles_baseline(app, scope, state_root, rem_candidates=None):
    """UI3-IR-M01/M02: Pickles の baseline.json から現在の保存先・Drive対応・端点を確認する。"""
    sid = scope.get("id")
    if not (isinstance(state_root, Path) and isinstance(sid, str) and sid):
        return False, None, "Pickles の管理状態領域を確認できません"
    cur_fp = _current_endpoint_fingerprint(app)
    if not cur_fp:
        return False, None, "現在の端点 fingerprint を既存設定から特定できません"
    root = getattr(app, "root", None)
    plain_root = root if isinstance(root, Path) and root.is_absolute() else None
    b_st, b_data, b_err = observe_json_file(
        state_root / sid / "baseline.json", expect_type=dict, plain_root=plain_root,
    )
    if b_st != "present" or not isinstance(b_data, dict):
        return False, None, b_err or "Pickles の baseline.json を確認できません"
    ident = b_data.get("identity")
    loc_norm = os.path.normpath(str(scope.get("local", "")))
    if rem_candidates is None:
        rem_candidates = _scope_remote_candidates(app, scope)
    if (
        not isinstance(ident, list) or len(ident) < 4
        or ident[3] != "pickles-bundle-v1"
        or os.path.normpath(str(ident[0])) != loc_norm
        or str(ident[1]) not in rem_candidates
    ):
        return False, None, "baseline.json の保存先または Drive パスが現在の設定と一致しません"
    b_drive = b_data.get("drive")
    if not isinstance(b_drive, str) or b_drive != cur_fp:
        return False, None, "baseline.json の端点が現在の接続先と一致しません"
    return True, b_data, ""


def _verify_pickles_receipt(app, scope, receipt, state_root):
    """UI3-IR-M02: 現在の端点・baseline・受信待ち記録の一致を検証する。"""
    if not isinstance(receipt, dict):
        return False, "受信待ち記録の形式を確認できません"
    cur_fp = _current_endpoint_fingerprint(app)
    if not cur_fp:
        return False, "現在の端点 fingerprint を特定できないため未確認です"
    r_drive = receipt.get("drive")
    r_sha = receipt.get("sha256")
    if not isinstance(r_drive, str) or not r_drive or not isinstance(r_sha, str) or not r_sha:
        return False, "受信待ち記録の同期先またはハッシュ情報が不足しています"
    if r_drive != cur_fp:
        return False, "受信待ち記録の同期先が現在の端点と一致しません"
    b_ok, b_data, b_err = _observe_pickles_baseline(app, scope, state_root)
    if not b_ok or not isinstance(b_data, dict):
        return False, b_err or "baseline.json で受信待ち記録の対応関係を確定できません"
    if r_drive != b_data.get("drive"):
        return False, "受信待ち記録の同期先が基準記録（baseline.json）と一致しません"
    b_sha = b_data.get("bundle_sha256")
    if not isinstance(b_sha, str) or not b_sha or r_sha != b_sha:
        return False, "受信待ち記録のアーカイブ照合値が baseline.json と一致しません"
    return True, ""


def _detail_matches_scope(app, scope, detail, state_root):
    """P3: 記録内 detail.local / detail.remote が現在の物理設定と厳密一致するか検証する。"""
    if not isinstance(detail, dict):
        return False
    d_loc = detail.get("local")
    d_rem = detail.get("remote")
    if not (isinstance(d_loc, str) and d_loc and isinstance(d_rem, str) and d_rem):
        return False
    rem_candidates = _scope_remote_candidates(app, scope)
    if d_rem not in rem_candidates:
        return False
    d_loc_norm = os.path.normpath(d_loc)
    loc_norm = os.path.normpath(str(scope.get("local", "")))
    if d_loc_norm != loc_norm:
        return False
    if scope.get("format") == "pickles":
        b_ok, _, _ = _observe_pickles_baseline(app, scope, state_root, rem_candidates)
        return b_ok
    return True


def _match_run_scope_evidence(app, scope, run_data, exp_dest, state_root):
    """P3: 実行記録の destination_id・scopes.id・detail.local/remote を照合し、一致根拠のみ返す。"""
    if not isinstance(run_data, dict):
        return None
    dest_id = run_data.get("destination_id")
    if not (isinstance(dest_id, str) and dest_id):
        return None
    if exp_dest and dest_id != exp_dest:
        return None
    if not _dest_id_state(run_data, exp_dest, required=True)[0]:
        return None
    sid = scope.get("id")
    if not (isinstance(sid, str) and sid):
        return None
    entry = next(
        (e for e in (run_data.get("scopes") or ()) if isinstance(e, dict) and e.get("id") == sid),
        None,
    )
    if entry is None:
        return None
    detail = entry.get("detail")
    return {
        "outcome": classify_scope_outcome(entry),
        "entry": entry,
        "detail_matches": _detail_matches_scope(app, scope, detail, state_root),
        "run_id": run_data.get("run_id"),
        "destination_id": dest_id,
    }


def _aggregate_sync_folder_items(sub_items):
    """P3/#44: 複数項目の状態色・混在判定と内訳テキストを集計する（状態混在時は中性色、重大状態を優先表示）。"""
    if not sub_items:
        return "muted", "対象なし", "0 項目"
    levels = {it["level"] for it in sub_items}
    counts = Counter(it["level"] for it in sub_items)
    synced_n = sum(1 for it in sub_items if it["level"] == "ok" and it.get("status_key") != "unchanged")
    unchanged_n = sum(1 for it in sub_items if it["level"] == "ok" and it.get("status_key") == "unchanged")
    unconf_n = sum(1 for it in sub_items if it["level"] == "muted" and it.get("status_key") in ("unconfirmed", "mismatch"))
    notsync_n = sum(1 for it in sub_items if it["level"] == "muted" and it.get("status_key") in ("not_synced", "not_run", "queued"))
    running_n = sum(1 for it in sub_items if it["level"] == "muted" and it.get("status_key") == "running")
    off_n = sum(1 for it in sub_items if it["level"] == "muted" and it.get("status_key") == "off_synced")
    parts = []
    if counts.get("err"):
        parts.append(f"同期失敗 {counts['err']}")
    if counts.get("warn"):
        parts.append(f"要確認 {counts['warn']}")
    if running_n:
        parts.append(f"同期実行中 {running_n}")
    if unconf_n:
        parts.append(f"未確認 {unconf_n}")
    if notsync_n:
        parts.append(f"未実行 {notsync_n}")
    if synced_n:
        parts.append(f"同期完了 {synced_n}")
    if unchanged_n:
        parts.append(f"変更なし {unchanged_n}")
    if off_n:
        parts.append(f"現在対象外 {off_n}")
    rem_muted = counts.get("muted", 0) - unconf_n - notsync_n - running_n - off_n
    if rem_muted > 0:
        parts.append(f"他 {rem_muted}")
    breakdown = " · ".join(parts)
    if len(levels) == 1:
        only_lv = next(iter(levels))
        skeys = {it.get("status_key") for it in sub_items}
        if only_lv == "ok":
            txt = "変更なし" if skeys == {"unchanged"} else "同期完了"
        elif only_lv == "warn":
            if skeys == {"pending_apply"}:
                txt = "反映待ち"
            elif skeys == {"stopped"}:
                txt = "安全停止"
            else:
                txt = "要確認"
        elif only_lv == "err":
            txt = "同期失敗"
        elif only_lv == "muted":
            if skeys == {"off_synced"}:
                txt = "現在対象外"
            elif skeys == {"not_synced"}:
                txt = "未実行"
            elif skeys <= {"unconfirmed", "mismatch"}:
                txt = "未確認"
            elif skeys <= {"not_run", "queued"}:
                txt = "今回未実施"
            elif skeys == {"running"}:
                txt = "同期実行中"
            elif unconf_n > 0:
                txt = "未確認含む"
            elif notsync_n > 0 and off_n == 0 and running_n == 0:
                txt = "未実行"
            else:
                txt = f"状態混在 ({len(sub_items)}件)"
        else:
            txt = "未確認"
        return only_lv, txt, breakdown
    return "neutral", f"状態混在 ({len(sub_items)}件)", breakdown


def evaluate_sync_folders(app, snapshot, *, folder_labels=None):
    """P3: 既存 profile・sync-status.json・受信待ち情報から同期フォルダ対応一覧を評価する（通信/走査なし）。"""
    if app is None or not isinstance(snapshot, dict) or snapshot["profile_consistency"]["status"] != "consistent":
        reason = (snapshot or {}).get("profile_consistency", {}).get("reason") if isinstance(snapshot, dict) else ""
        return {
            "ok": False,
            "items": [],
            "device_label": str(getattr(app, "device", "") or "RG35XX H") if app else "RG35XX H",
            "dest_label": "未確認",
            "error": reason or "設定状態を確認できないため対応一覧を表示できません",
        }

    exp_dest = expected_destination_id(app)
    dest_info = snapshot.get("destination", {})
    dest_disp = dest_info.get("display", "未設定")
    if getattr(app, "lab", None) is None and dest_disp not in ("未設定", "設定を確認できません") and not dest_disp.startswith("マイドライブ"):
        dest_disp = f"マイドライブ / {dest_disp}"
    dest_configured = ((dest_info.get("status") == "configured") or (getattr(app, "lab", None) is not None)) and bool(exp_dest)
    dev_lbl = str(getattr(app, "device", "") or "").strip() or "RG35XX H"

    res_cur = snapshot.get("execution_result") or resolve_execution_result(snapshot, app=app)
    hist = snapshot.get("history", {})
    h_status = hist.get("status", "unavailable")
    latest_unconfirmed = (
        res_cur.get("key") in ("unconfirmed", "confirming")
        or h_status in ("unavailable", "unconfirmed", "unrecorded")
    )
    cur_run = res_cur.get("run") if not latest_unconfirmed else None
    prev_run = hist.get("previous") if not hist.get("prev_corrupt") else None

    rec_obs = snapshot.get("receipts", {})
    receipts_unavail = rec_obs.get("status") != "available"
    live_receipts = {
        sc.get("id"): rc for sc, rc in (rec_obs.get("items") or ())
        if isinstance(sc, dict) and sc.get("id")
    } if not receipts_unavail else {}

    scopes = getattr(app, "scopes", ()) or ()
    labels = folder_labels or system_folder_labels(scopes)
    groups = scope_groups(scopes)
    scope_to_sys = {idx: sys_key for sys_key, cats in groups.items() for idxs in cats.values() for idx in idxs}
    state_root = _safe_state_root(app)

    items = []
    for idx, scope in enumerate(scopes):
        sid = scope.get("id", f"scope-{idx}")
        enabled = bool(scope.get("enabled"))
        kind, kind_label, cat_raw = _sync_folder_kind(scope)
        sys_key = scope_to_sys.get(idx, "other")
        sys_label = "共通BIOS" if sys_key == "other" else labels.get(sys_key, SYSTEM_LABELS.get(sys_key, sys_key))
        is_pickles = (scope.get("format") == "pickles")
        method_label = _sync_folder_method_label(scope)
        local_full = str(scope.get("local") or "-")
        local_short = _local_display_short(scope)
        remote_full = _drive_display_remote(scope)
        evidence_run = ""
        evidence_note = ""

        if not enabled:
            matched_past = None
            if dest_configured:
                for cand_run in (cur_run, prev_run):
                    ev = _match_run_scope_evidence(app, scope, cand_run, exp_dest, state_root)
                    if ev is not None and ev["outcome"] in ("synced", "unchanged") and ev["detail_matches"]:
                        matched_past = ev
                        break
            if matched_past is None:
                continue
            level = "muted"
            status_key = "off_synced"
            status_text = "現在対象外"
            reason = "現在は対象 OFF です（同一同期先・同一対応パスでの過去同期実績あり）"
            evidence_run = str(matched_past.get("run_id") or "-")
            evidence_note = f"照合済み実行 {evidence_run} / 項目ID・実パス一致"
        else:
            if not dest_configured:
                level, status_key, status_text = "muted", "unconfirmed", "未確認"
                reason = "同期先が未設定または確認できないため状態を確定できません"
            elif is_pickles and receipts_unavail:
                level, status_key, status_text = "muted", "unconfirmed", "未確認"
                reason = str(rec_obs.get("error") or "受信待ち記録の取得品質を確認できません")
                evidence_note = "pickles-received.json の読取結果が未確認のため安全側表示"
            elif is_pickles and sid in live_receipts:
                rec_ok, rec_err = _verify_pickles_receipt(app, scope, live_receipts[sid], state_root)
                if rec_ok:
                    level, status_key, status_text = "warn", "pending_apply", "反映待ち"
                    reason = "受信済み tar アーカイブが端末への手動反映待ちです"
                    evidence_note = "照合済み受信待ち記録（pickles-received.json / baseline.json）を検出"
                else:
                    level, status_key, status_text = "muted", "unconfirmed", "未確認"
                    reason = rec_err or "受信待ち記録の同期先または整合性を確認できません"
                    evidence_note = "pickles-received.json が現行設定・baseline.json と一致しません"
            elif latest_unconfirmed:
                level, status_key, status_text = "muted", "unconfirmed", "未確認"
                reason = res_cur.get("reason") or "最新の同期結果が未確認のため過去の成功を流用しません"
            elif h_status in ("empty", "empty_history") or cur_run is None:
                level, status_key, status_text = "muted", "not_synced", "未実行"
                reason = "この同期先ではまだ同期が実行されていません"
            else:
                ev = _match_run_scope_evidence(app, scope, cur_run, exp_dest, state_root)
                if ev is None:
                    level, status_key, status_text = "muted", "not_synced", "未実行"
                    reason = "直近の同期実行（同一同期先）にこの項目の記録がありません"
                else:
                    outcome = ev["outcome"]
                    evidence_run = str(ev.get("run_id") or "-")
                    det_ok = ev["detail_matches"]
                    raw_det = ev["entry"].get("detail")
                    if outcome == "failed":
                        if raw_det is None or det_ok:
                            level, status_key, status_text = "err", "failed", "同期失敗"
                            reason = str(ev["entry"].get("error") or "確認済みの同期失敗があります")
                        else:
                            level, status_key, status_text = "muted", "mismatch", "未確認"
                            reason = "記録パスと現在の設定が一致しません"
                    elif outcome == "stopped":
                        if raw_det is None or det_ok:
                            level, status_key, status_text = "warn", "stopped", "安全停止"
                            reason = str(ev["entry"].get("error") or "安全のため同期を停止しました")
                        else:
                            level, status_key, status_text = "muted", "mismatch", "未確認"
                            reason = "記録パスと現在の設定が一致しません"
                    elif outcome in ("not_run", "queued", "running"):
                        level, status_key = "muted", outcome
                        status_text = "同期実行中" if outcome == "running" else "未実施"
                        reason = "同期完了前または前段停止による未実施のため確定していません"
                    elif outcome == "pending_apply":
                        level, status_key, status_text = "muted", "unconfirmed", "未確認"
                        reason = (
                            "受信状態を確認できません" if receipts_unavail
                            else "履歴上は反映待ちですが現在の受信データがありません"
                        )
                    elif outcome in ("synced", "unchanged"):
                        if det_ok:
                            level, status_key = "ok", outcome
                            status_text = "変更なし" if outcome == "unchanged" else "同期完了"
                            reason = (
                                "同一同期先・同一対応パスで変更なし（S1省略）"
                                if outcome == "unchanged"
                                else "同一同期先・同一対応パスで同期完了を確認しました"
                            )
                            evidence_note = f"照合済み実行 {evidence_run} / destination_id・detail 一致"
                        else:
                            level, status_key, status_text = "muted", "mismatch", "未確認"
                            reason = "記録内の保存先・Driveパスまたは詳細が現在の設定と一致しません"
                    else:
                        level, status_key, status_text = "muted", "unconfirmed", "未確認"
                        reason = "状態を確定できません"

        items.append({
            "scope_index": idx,
            "scope_id": sid,
            "label": str(scope.get("label") or sid),
            "enabled": enabled,
            "kind": kind,
            "kind_label": kind_label,
            "cat_raw": cat_raw,
            "system_key": sys_key,
            "system_label": sys_label,
            "is_pickles": is_pickles,
            "method_label": method_label,
            "local_full": local_full,
            "local_short": local_short,
            "remote_full": remote_full,
            "level": level,
            "status_key": status_key,
            "status_text": status_text,
            "reason": reason,
            "evidence_run": evidence_run,
            "evidence_note": evidence_note,
        })

    return {
        "ok": True,
        "items": items,
        "device_label": dev_lbl,
        "dest_label": dest_disp,
        "error": "",
    }


def build_sync_folders_all_view(app, snapshot, *, folder_labels=None, focus_key=None):
    """P3: 同期フォルダの全体対応画面ビューを構築する（分類・機種集約 → 機種/分類詳細へ）。"""
    ev = evaluate_sync_folders(app, snapshot, folder_labels=folder_labels)
    if not ev["ok"]:
        return {
            "layout": "sync-folders-v3",
            "title": "同期フォルダ",
            "endpoints": {"device_label": ev["device_label"], "dest_label": ev["dest_label"]},
            "folder_lead": "設定上の対応関係と確認済み状態",
            "folder_items": [],
            "empty_title": "同期フォルダを確認できません",
            "empty_sub": ev["error"],
            "rows": [],
            "focus": 0,
            "controls": ("", "B 戻る"),
            "_targets": [],
            "_focus_keys": [],
            "_items": [],
        }

    items = ev["items"]
    cat_order = (
        ("bios", "共通BIOS", "MUOS/bios", "system/"),
        ("roms", "ROM", "ROMS/<機種>", "roms/<機種>"),
        ("saves", "ゲーム内セーブ", "MUOS/save/file (Pickles)", "saves/<コア>/pickles.tar"),
        ("states", "セーブステート", "MUOS/save/state (Pickles)", "states/<コア>/pickles.tar"),
        ("catalogue", "Catalogue (画像・説明)", "MUOS/info/catalogue", "muos/catalogue/<機種>"),
    )
    folder_items = []
    targets = []
    focus_keys = []
    for ckey, clbl, c_loc, c_rem in cat_order:
        sub = [it for it in items if it["kind"] == ckey]
        if not sub:
            continue
        lv, st_txt, brk = _aggregate_sync_folder_items(sub)
        has_pickles = any(it["is_pickles"] for it in sub)
        method_s = "tar方式・手動反映" if has_pickles else "通常（双方向同期）"
        folder_items.append({
            "left_text": clbl,
            "right_text": c_rem,
            "status_text": st_txt,
            "level": lv,
            "sub_left": f"{c_loc}  ·  {method_s}",
            "sub_right": brk,
            "actionable": True,
        })
        targets.append(("cat", ckey, clbl))
        focus_keys.append(f"cat:{ckey}")

    seen_sys = []
    for it in items:
        sk = it["system_key"]
        if sk != "other" and sk not in seen_sys:
            seen_sys.append(sk)
    for sk in seen_sys:
        sub = [it for it in items if it["system_key"] == sk]
        lv, st_txt, brk = _aggregate_sync_folder_items(sub)
        slbl = sub[0]["system_label"]
        folder_items.append({
            "left_text": f"{slbl} ({len(sub)}件)",
            "right_text": f"機種別 ({sk})",
            "status_text": st_txt,
            "level": lv,
            "sub_left": "機種内の全カテゴリー対応を表示",
            "sub_right": brk,
            "actionable": True,
        })
        targets.append(("sys", sk, slbl))
        focus_keys.append(f"sys:{sk}")

    focus = focus_keys.index(focus_key) if focus_key in focus_keys else 0
    return {
        "layout": "sync-folders-v3",
        "title": "同期フォルダ",
        "endpoints": {"device_label": ev["device_label"], "dest_label": ev["dest_label"]},
        "folder_lead": "設定・確認済み記録の対応関係（両端一致・実ファイル存在の保証ではありません）",
        "folder_items": folder_items,
        "empty_title": "表示可能な同期項目はありません",
        "empty_sub": "同期対象 ON または同一同期先の過去同期実績がある項目のみ表示します",
        "rows": [fi["left_text"] for fi in folder_items] or ["表示可能な同期項目はありません"],
        "focus": focus,
        "controls": ("↑↓ 選択" if len(folder_items) > 1 else "", "A 一覧   B 戻る" if folder_items else "B 戻る"),
        "_targets": targets,
        "_focus_keys": focus_keys,
        "_items": items,
    }


def build_sync_folders_group_view(app, snapshot, group_mode, group_key, group_label, *,
                                  folder_labels=None, focus_scope_id=None):
    """P3: 選択された分類または機種配下の個別同期フォルダ一覧を構築する。"""
    ev = evaluate_sync_folders(app, snapshot, folder_labels=folder_labels)
    if not ev["ok"]:
        return {
            "layout": "sync-folders-v3",
            "title": f"同期フォルダ  ·  {group_label}",
            "endpoints": {"device_label": ev["device_label"], "dest_label": ev["dest_label"]},
            "folder_lead": "",
            "folder_items": [],
            "empty_title": "同期フォルダを確認できません",
            "empty_sub": ev["error"],
            "rows": [],
            "focus": 0,
            "controls": ("", "B 戻る"),
            "_group_items": [],
            "_focus_ids": [],
        }

    if group_mode == "cat":
        sub = [it for it in ev["items"] if it["kind"] == group_key]
    else:
        sub = [it for it in ev["items"] if it["system_key"] == group_key]

    folder_items = []
    focus_ids = []
    for it in sub:
        cat_tag = ""
        if it["cat_raw"] == "artwork":
            cat_tag = " [画像]"
        elif it["cat_raw"] == "metadata":
            cat_tag = " [説明]"
        folder_items.append({
            "left_text": it["label"],
            "right_text": it["remote_full"],
            "status_text": it["status_text"],
            "level": it["level"],
            "sub_left": f"{it['local_short']}{cat_tag}  ·  {it['method_label']}",
            "sub_right": "同期対象" if it["enabled"] else "現在対象外 (過去同期)",
            "actionable": True,
        })
        focus_ids.append(it["scope_id"])

    focus = focus_ids.index(focus_scope_id) if focus_scope_id in focus_ids else 0
    return {
        "layout": "sync-folders-v3",
        "title": f"同期フォルダ  ·  {group_label}",
        "endpoints": {"device_label": ev["device_label"], "dest_label": ev["dest_label"]},
        "folder_lead": "選択すると端末・Drive の完全パスと確認根拠を表示します",
        "folder_items": folder_items,
        "empty_title": "表示可能な項目はありません",
        "empty_sub": "同期対象が変更されたため前の画面に戻って確認してください",
        "rows": [fi["left_text"] for fi in folder_items] or ["表示可能な項目はありません"],
        "focus": focus,
        "controls": ("↑↓ 選択" if len(folder_items) > 1 else "", "A 詳細パス   B 戻る" if folder_items else "B 戻る"),
        "_group_items": sub,
        "_focus_ids": focus_ids,
    }


def build_sync_folder_detail_blocks(item, snapshot=None):
    """P3: 同期フォルダ個別詳細（完全パス・方式差・状態根拠・日時追加なし）を構築する。"""
    if not isinstance(item, dict):
        return [("heading", "対応情報を確認できません", "warn")]
    dest_lbl = (snapshot or {}).get("destination", {}).get("display", "未設定") if isinstance(snapshot, dict) else "未設定"
    st_lvl = "text" if item["level"] == "neutral" else item["level"]
    blocks = [
        ("heading", item["label"], st_lvl),
        ("kv", "分類 / 対象", f"{item['kind_label']}  ({item['system_label']})", "info"),
        ("kv", "同期方式", "Pickles（tar方式・手動反映）" if item["is_pickles"] else "通常（rclone bisync 双方向同期）",
         "warn" if item["is_pickles"] else "text"),
        ("kv", "設定状態", "現在 ON" if item["enabled"] else "現在 OFF（同一同期先の過去同期実績により表示）",
         "ok" if item["enabled"] else "muted"),
        ("kv", "確認済み状態", item["status_text"], st_lvl),
        ("text", item["reason"], "text"),
        ("spacer",),
        ("kv", "端末保存先（完全パス）", item["local_full"], "text"),
        ("kv", "Drive 論理パス", item["remote_full"], "info"),
        ("kv", "確認済み同期先", dest_lbl, "muted"),
    ]
    if item.get("evidence_note"):
        blocks.append(("kv", "照合根拠", item["evidence_note"], "muted"))
    if item["is_pickles"]:
        blocks.extend([
            ("spacer",),
            ("text", "※ Pickles 方式は一時書庫 (pickles.tar) 経由で同期し、端末への適用は「反映待ち」から手動実行します。", "warn"),
        ])
    blocks.append(("text", "※ 設定・記録上の対応表示です。リアルタイム両端一致やファイル実在は保証しません。", "muted"))
    return blocks


def build_confirm_targets_blocks(app, folder_labels=None):
    """R12: 同期内容の確認から開く読み取り専用・同期対象詳細リストを構築する。"""
    active = [s for s in getattr(app, "scopes", ()) if s.get("enabled")] if app else []
    if not active:
        return [("heading", "有効な同期対象はありません", "warn")]
    blocks = [("heading", f"今回の有効対象（{len(active)} 範囲・読み取り専用）", "ok"), ("spacer",)]
    for idx, s in enumerate(active, 1):
        lbl = s.get("label", s["id"])
        blocks.append(("text", f"{idx}. {lbl}", "text"))
        blocks.append(("kv", "  端末", s.get("local", "-"), "info"))
        blocks.append(("kv", "  Drive", s.get("remote", "-"), "info"))
    return blocks


def build_confirm_v3_meta(snapshot, app, *, folder_labels=None, allow_err=""):
    """UI v3 同期内容確認画面のカード表示用メタデータを構築する。"""
    active = [s for s in getattr(app, "scopes", ()) if s.get("enabled")] if app else []
    groups = scope_groups(active)
    sys_groups = {k: v for k, v in groups.items() if k != "other"}
    labels = folder_labels or system_folder_labels(getattr(app, "scopes", ()) if app else ())
    sys_names = [labels.get(k, "共通" if k == "other" else "未確認") for k in groups]
    dest_name = snapshot["destination"].get("display", "未設定")
    if getattr(app, "lab", None) is None and dest_name not in ("未設定", "設定を確認できません") and not dest_name.startswith("マイドライブ"):
        dest_disp = f"マイドライブ / {dest_name}"
    else:
        dest_disp = dest_name
    has_bios = any(s.get("id") == "bios" or "bios" in str(s.get("remote", "")).lower() for s in active)
    dev_lbl = str(getattr(app, "device", "") or "").strip() or "RG35XX H"
    return {
        "device_label": dev_lbl,
        "dest_label": dest_disp,
        "target_summary": f"{len(sys_groups)} 機種" + (" ＋ BIOS" if has_bios else ""),
        "target_count_text": f"{len(active)} 項目",
        "sys_names_text": " / ".join(sys_names),
        "warning_text": "ゲームを終了してから同期してください。",
        "allow_err": allow_err,
    }


def build_confirm_v2_view(snapshot, app, *, folder_labels=None, allow_err="", focus=1, scroll=0):
    """P2-4 / R12: 同期内容の確認画面ペイロードと照合用ターゲットキーを構築する。"""
    active = [s for s in getattr(app, "scopes", ()) if s.get("enabled")] if app else []
    groups = scope_groups(active)
    sys_groups = {k: v for k, v in groups.items() if k != "other"}
    labels = folder_labels or system_folder_labels(getattr(app, "scopes", ()) if app else ())
    sys_names = [labels.get(k, "共通" if k == "other" else "未確認") for k in groups]
    dest_name = snapshot["destination"].get("display", "未設定")
    if getattr(app, "lab", None) is None and dest_name not in ("未設定", "設定を確認できません") and not dest_name.startswith("マイドライブ"):
        dest_disp = f"マイドライブ / {dest_name}"
    else:
        dest_disp = dest_name

    blocks = [
        ("kv", "同期先", dest_disp, "ok" if not allow_err else "warn"),
        ("text", "端末 ⇄ Google Drive（双方向同期）", "text"),
        ("kv", "今回の同期対象", f"{len(sys_groups)} 機種・{len(active)} 範囲", "text"),
    ]
    if sys_names:
        blocks.append(("text", "対象機種: " + " / ".join(sys_names), "info"))
    blocks.extend([
        ("spacer",),
        ("heading", "注意", "warn"),
        ("text", "ゲームを終了してから同期してください。", "text"),
    ])
    if allow_err:
        blocks.append(("text", f"開始できません: {allow_err}", "err"))

    buttons = [
        {"key": "targets", "label": "同期対象を確認", "enabled": bool(active)},
        {"key": "start", "label": "同期開始", "enabled": (not allow_err and bool(active))},
        {"key": "back", "label": "戻る", "enabled": True},
    ]
    guard_key = (expected_destination_id(app), tuple(s["id"] for s in active))
    return blocks, buttons, guard_key


def build_apply_result_blocks(apply_info):
    """P2-m04 / R04: 反映と照合が正常完了した場合のみ「反映済」表示ブロックを構築する。"""
    if not isinstance(apply_info, dict) or not apply_info.get("verified"):
        return [("heading", "反映結果を確認できません", "warn"),
                ("text", str((apply_info or {}).get("error") or "反映後の照合が完了していません。"), "text")]
    blocks = [
        ("heading", "反映済", "ok"),
        ("text", str(apply_info.get("scope_label", "")), "text"),
        ("text", "端末への反映と照合が完了しました。", "ok"),
        ("text", "反映前の端末データをバックアップ済みです。", "info"),
    ]
    for g in apply_info.get("games", ()):
        blocks.append(("kv", "対象ゲーム", str(g).rsplit("/", 1)[-1], "text"))
    if apply_info.get("backup"):
        blocks.append(("kv", "保全先", str(apply_info["backup"]), "info"))
    return blocks


def home_v2_view(app, snapshot, *, focus_id="home.primary", last_bottom_id="home.history",
                 status_hint="", hint_level=None, sync_progress="", sync_started_mono=0.0):
    """UI-DESIGN-V2-PHASE1-REVIEW + Phase 2 共通結果判定に準拠した home-v2 描画ペイロードを構築する。"""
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
        res_live = snapshot.get("execution_result") or resolve_execution_result(snapshot, app=app)
        live_run = res_live.get("run")
        elapsed = int(max(0, time.monotonic() - sync_started_mono)) if sync_started_mono else 0
        rcap, rhead, rcol = "同期中の状況", "◎ 同期実行中", ACCENT
        rsub1 = sync_progress or ((live_run or {}).get("summary") or "準備中…")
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
    else:
        rcap = "最終実行結果"
        res_desc = snapshot.get("execution_result") or resolve_execution_result(snapshot, app=app)
        rhead = f"{res_desc['icon']} {res_desc['short']}"
        rcol = LEVEL_COLORS.get(res_desc.get("level"), TEXT)
        ls_txt = _last_success_display(snapshot["last_success"])
        if res_desc["key"] == "confirming":
            rsub1, rsub2 = "最新結果を確認しています…", ls_txt
        elif res_desc["key"] == "unconfirmed":
            rsub1 = (format_short_time(hist["unconfirmed_stamp"])
                     if hist.get("unconfirmed_stamp") else "結果を確認できません")
            rsub2 = ls_txt
        elif res_desc["key"] in ("empty", "empty_history"):
            rsub1 = "まだ同期していません" if res_desc["key"] == "empty" else "同期履歴なし"
            rsub2 = "確認済み成功記録なし"
        elif res_desc["key"] == "unrecorded":
            rsub1 = "詳細履歴が未記録です"
            rsub2 = ls_txt if snapshot["last_success"].get("status") == "confirmed" else "同期済みの記録を確認済み"
        else:
            r_run = res_desc.get("run") or cur or {}
            when = format_short_time(r_run.get("finished_at") or r_run.get("started_at"))
            rsub1 = f"{when}  {res_desc.get('duration_text', '—')}"
            if res_desc["key"] in ("synced", "unchanged", "pending_apply"):
                rsub2 = ls_txt if snapshot["last_success"].get("at") != r_run.get("finished_at") else ""
            else:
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
        bios_on = cats.get("bios") == "有効"
        data_card = {
            "title": f"同期するデータ  {tg['active_systems']}機種" + (" + BIOS" if bios_on else ""),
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

    if act["self_state"] == "sync":
        v3_hero = {"level": "running", "icon": "◎", "headline": "同期実行中", "subline": rsub1, "subline2": rsub2}
    elif act["self_state"] == "modal":
        v3_hero = {"level": "warn", "icon": "◎", "headline": "確認・設定中", "subline": rsub1, "subline2": ""}
    elif act["external_state"] != "idle":
        v3_hero = {
            "level": "err" if act["external_state"] == "unknown" else "warn",
            "icon": "×" if act["external_state"] == "unknown" else "!",
            "headline": "排他状態を確認できません" if act["external_state"] == "unknown" else "同期を開始できません",
            "subline": act["detail"] or "他のプロセスまたは残存ロックを確認してください",
            "subline2": rsub2,
        }
    elif ban_line:
        b_err = any(n["level"] == "err" and (n["id"].startswith("P_") or n["id"] == "S_AUTH_INVALID") for n in snapshot["notices"])
        v3_hero = {
            "level": "err" if b_err else "warn",
            "icon": "×" if b_err else "!",
            "headline": "同期を開始できません",
            "subline": ban_line,
            "subline2": rsub2,
        }
    else:
        res_desc_h = snapshot.get("execution_result") or resolve_execution_result(snapshot, app=app)
        rk = res_desc_h["key"]
        if receipt_card is not None and snapshot["receipts"]["status"] == "available" and snapshot["receipts"]["count"] > 0 and rk in ("synced", "unchanged", "pending_apply"):
            v3_hero = {
                "level": "warn", "icon": "!",
                "headline": "受信データの反映待ち",
                "subline": receipt_card["subtitle"],
                "subline2": "",
            }
        elif rk == "synced":
            v3_hero = {"level": "ok", "icon": "✓", "headline": "前回の同期完了", "subline": rsub1, "subline2": ""}
        elif rk == "unchanged":
            v3_hero = {"level": "ok", "icon": "✓", "headline": "前回の同期 変更なし", "subline": rsub1, "subline2": ""}
        elif rk == "pending_apply":
            v3_hero = {"level": "warn", "icon": "!", "headline": "受信データの反映待ち", "subline": rsub1, "subline2": ""}
        elif rk == "empty":
            v3_hero = {"level": "warn", "icon": "!", "headline": "まだ同期していません", "subline": "設定済みの同期対象を確認してください", "subline2": ""}
        elif rk in ("empty_history", "unrecorded"):
            v3_hero = {"level": "warn", "icon": "!", "headline": rhead.lstrip("✓!×◎?△ "), "subline": rsub1, "subline2": rsub2}
        elif rk == "unconfirmed":
            v3_hero = {"level": "warn", "icon": "!", "headline": "前回の結果を確認できません", "subline": "完了記録として扱っていません", "subline2": rsub2}
        else:
            v3_hero = {
                "level": res_desc_h.get("level", "warn"),
                "icon": "×" if res_desc_h.get("level") == "err" else "!",
                "headline": f"前回の同期：{res_desc_h['short']}",
                "subline": rsub1,
                "subline2": rsub2,
            }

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
        "v3_hero": v3_hero,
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
    sys_groups = {k: cats for k, cats in groups.items() if k != "other"}
    active_systems = sum(1 for cats in sys_groups.values() if any(scopes[i].get("enabled") for idxs in cats.values() for i in idxs))
    counts = {"roms": 0, "saves": 0, "artwork": 0, "metadata": 0}
    for s in scopes:
        if not s.get("enabled"):
            continue
        cat = _scope_category_fallback(s.get("remote", ""))
        if cat in ("saves", "states"):
            counts["saves"] += 1
        elif cat in counts:
            counts[cat] += 1
    right_lines = [
        f"対象機種: {active_systems} / {len(sys_groups)} 機種",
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
    scope_pane = "left"
    scope_sys_id = None
    scope_right_id = None
    scope_right_items = []
    all_type_id = None
    all_type_keys = []
    prefs_focus_id = "scopes"
    prefs_keys = []
    gdrive_focus_id = "browser"
    gdrive_keys = []
    folder_focus_id = None
    sf_all_key = None
    sf_targets = []
    sf_focus_keys = []
    sf_group_mode = None
    sf_group_key = None
    sf_group_label = ""
    sf_group_items = []
    sf_group_ids = []
    sf_scope_id = None
    sf_selected_item = None
    bulk_mode = "all_types"
    bulk_sys = None
    bulk_enable = None
    bulk_targets_snap = ()
    bulk_guard_sig = None
    connection_rows = ["接続確認を選んでください"]
    import_ticket = None
    storage = []
    browser = None
    browser_target = None
    selected_file = None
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
    systems = [
        *(["other"] if "other" in groups else []),
        *(key for key in system_names if key != "other" and key in groups),
        *(key for key in groups if key not in system_names and key != "other"),
    ]
    if systems:
        scope_sys_id = systems[0]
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

    sync_lifecycle = SyncLifecycleTracker(on_event=lambda k, _s: sync_queue.put(("lifecycle", k)))
    confirming_result = False
    confirming_error = ""
    active_attempt = None
    body_scroll = 0
    result_context = "current"
    result_past_entry = None
    result_focus_key = "primary"
    result_bot_key = "scopes"
    result_tabs = False
    auto_sync_flow = False
    auto_sync_result = False
    history_focus_id = None
    result_scope_focus_id = None
    reason_run = None
    reason_desc = None
    reason_buttons = []
    tech_scope_entry = None
    confirm_guard_key = None
    confirm_buttons = []
    apply_pending_verify = None
    apply_result_info = None
    history_rows_cache = []
    result_scope_entries = []
    result_scope_ids = []
    scroll_buttons = []
    scroll_btn_id = None
    scroll_btn_page = None
    scroll_btn_keys = ()
    attempt_reset_pending = False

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
        "confirm", "confirm-targets", "sync-progress",
        "scopes", "scope-all-types", "scope-bulk-confirm", "scope-active",
        "scope-types", "scope-items", "scope-details", "scope-path",
        "sync-folders-all", "sync-folders-group", "sync-folder-detail",
        "receive", "apply-confirm", "apply-result",
        "result", "result-previous", "result-detail", "result-scopes",
        "reason-detail", "tech-detail", "history",
        "gdrive-menu", "connection", "account", "auth-import-confirm", "auth-disconnect-confirm",
        "folder-browser", "folder-details", "file-details", "destination-preview",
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

    def _pending_matches_probe(snap_pending, p_pend):
        if not isinstance(p_pend, tuple) or not p_pend:
            return True
        s_st = snap_pending.get("sync_pending") if isinstance(snap_pending, dict) else None
        p_kind = p_pend[0]
        if p_kind == "present":
            p_stat4 = p_pend[1:5] if len(p_pend) >= 5 else None
            if not (p_stat4 and all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in p_stat4)):
                return False
            if s_st == "present":
                return snap_pending.get("pending_stat") == p_stat4
            if s_st == "unavailable" and snap_pending.get("pending_lstat") == p_stat4:
                return True
            return False
        if p_kind == "absent":
            return s_st == "absent"
        if p_kind in ("unavailable", "invalid"):
            return s_st == "unavailable"
        return True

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
        if not _pending_matches_probe(snap.get("pending"), probe.get("pending_sig")):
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
        p_pend = probe.get("pending_sig")
        pend_changed = not _pending_matches_probe(snap.get("pending"), p_pend)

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
        if pend_changed:
            pending["pending_data"] = None
            pending["pending_stat"] = None
            pending["pending_lstat"] = None
            if isinstance(p_pend, tuple) and p_pend[0] == "absent":
                pending["sync_pending"] = "absent"
                pending["sync_error"] = None
            elif isinstance(p_pend, tuple) and p_pend[0] == "present":
                pending["sync_pending"] = "present"
                pending["sync_error"] = None
            else:
                pending["sync_pending"] = "unavailable"
                pending["sync_error"] = "再照合中に待機状態が変化しました"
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
        out = {
            "sync_access": sync_access,
            "apply_access": apply_access,
            "activity": activity,
            "profile_consistency": consistency,
            "pending": pending,
            "owned_active_pending": False,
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
        out["execution_result"] = resolve_execution_result(
            out, confirming=False, active_attempt=active_attempt, app=app,
        )
        return out

    def refresh_snapshot():
        nonlocal sticky_mismatch, cached_snap, snap_dirty, last_probe_sig, last_probe_mono, full_recheck_mono
        local_act = "sync" if sync_busy else ("modal" if modal_busy else None)
        lc_snap = sync_lifecycle.snapshot() if sync_busy else None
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
                lifecycle=lc_snap,
                confirming=confirming_result,
                active_attempt=active_attempt,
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
                return "未完了の同期状態を確認できません"
            if snap["pending"]["apply_interrupted"] == "unavailable":
                return "反映状態の保存領域を確認できません"
        if op_kind in ("receive_list", "apply_preview", "apply_confirm"):
            if snap["pending"]["sync_pending"] != "absent":
                return "前回の同期が未完了です。状態を確認してください"
            if snap["pending"]["apply_interrupted"] == "unavailable":
                return "反映状態の保存領域を確認できません"
            if snap["receipts"]["status"] != "available":
                return _sanitize_notice_line(snap["receipts"]["error"], "反映待ち情報を確認できません")
        return ""

    def enter(target):
        nonlocal body_scroll, scroll_btn_id, scroll_btn_page, scroll_btn_keys
        extra = {
            "col": scope_col if page == "scopes" else None,
            "scope_pane": scope_pane,
            "scope_sys_id": scope_sys_id,
            "scope_right_id": scope_right_id,
            "all_type_id": all_type_id,
            "prefs_id": prefs_focus_id,
            "gdrive_id": gdrive_focus_id,
            "folder_id": folder_focus_id,
            "sf_all_key": sf_all_key,
            "sf_group_mode": sf_group_mode,
            "sf_group_key": sf_group_key,
            "sf_group_label": sf_group_label,
            "sf_scope_id": sf_scope_id,
            "bulk_mode": bulk_mode,
            "bulk_sys": bulk_sys,
            "bulk_enable": bulk_enable,
            "bulk_targets": bulk_targets_snap,
            "bulk_guard": bulk_guard_sig,
            "scroll": body_scroll,
            "res_key": result_focus_key,
            "res_bot": result_bot_key,
            "res_tabs": result_tabs,
            "auto_res": auto_sync_result,
            "ctx": result_context,
            "past": result_past_entry,
            "hist_id": history_focus_id,
            "scope_id": result_scope_focus_id,
            "guard": confirm_guard_key,
            "scroll_btn_id": scroll_btn_id,
            "scroll_btn_page": scroll_btn_page,
            "scroll_btn_keys": scroll_btn_keys,
        }
        if page == "home":
            navigation.append(("home", home_focus_id, {"bot": home_bottom_id}))
        else:
            navigation.append((page, focus, extra))
        body_scroll = 0
        scroll_btn_id = None
        scroll_btn_page = None
        scroll_btn_keys = ()
        return target, 0

    def pop_nav():
        nonlocal scope_col, scope_pane, scope_sys_id, scope_right_id, all_type_id
        nonlocal prefs_focus_id, gdrive_focus_id, folder_focus_id
        nonlocal sf_all_key, sf_group_mode, sf_group_key, sf_group_label, sf_scope_id
        nonlocal bulk_mode, bulk_sys, bulk_enable, bulk_targets_snap, bulk_guard_sig
        nonlocal home_focus_id, home_bottom_id, snap_dirty, body_scroll
        nonlocal result_focus_key, result_bot_key, result_tabs, auto_sync_result, result_context, result_past_entry
        nonlocal history_focus_id, result_scope_focus_id, confirm_guard_key
        nonlocal scroll_btn_id, scroll_btn_page, scroll_btn_keys
        if not navigation:
            snap_dirty = True
            body_scroll = 0
            scroll_btn_id = None
            scroll_btn_page = None
            scroll_btn_keys = ()
            result_tabs = False
            auto_sync_result = False
            return "home", 0
        prev_page_nav, prev_focus, prev_extra = navigation.pop()
        if prev_page_nav == "home":
            home_focus_id = prev_focus or "home.primary"
            if isinstance(prev_extra, dict) and prev_extra.get("bot"):
                home_bottom_id = prev_extra["bot"]
            elif isinstance(prev_extra, str) and prev_extra:
                home_bottom_id = prev_extra
            snap_dirty = True
            body_scroll = 0
            scroll_btn_id = None
            scroll_btn_page = None
            scroll_btn_keys = ()
            result_tabs = False
            auto_sync_result = False
            return "home", 0
        if isinstance(prev_extra, dict):
            if prev_page_nav == "scopes":
                if prev_extra.get("col") is not None:
                    scope_col = prev_extra["col"]
                if prev_extra.get("scope_pane"):
                    scope_pane = prev_extra["scope_pane"]
                if prev_extra.get("scope_sys_id") is not None:
                    scope_sys_id = prev_extra["scope_sys_id"]
                scope_right_id = prev_extra.get("scope_right_id")
            if prev_extra.get("all_type_id") is not None:
                all_type_id = prev_extra["all_type_id"]
            if prev_extra.get("prefs_id") is not None:
                prefs_focus_id = prev_extra["prefs_id"]
            if prev_extra.get("gdrive_id") is not None:
                gdrive_focus_id = prev_extra["gdrive_id"]
            if prev_extra.get("folder_id") is not None:
                folder_focus_id = prev_extra["folder_id"]
            if prev_extra.get("sf_all_key") is not None:
                sf_all_key = prev_extra["sf_all_key"]
            if prev_extra.get("sf_group_mode") is not None:
                sf_group_mode = prev_extra["sf_group_mode"]
            if prev_extra.get("sf_group_key") is not None:
                sf_group_key = prev_extra["sf_group_key"]
            if prev_extra.get("sf_group_label"):
                sf_group_label = prev_extra["sf_group_label"]
            if prev_extra.get("sf_scope_id") is not None:
                sf_scope_id = prev_extra["sf_scope_id"]
            if prev_extra.get("bulk_mode"):
                bulk_mode = prev_extra["bulk_mode"]
            bulk_sys = prev_extra.get("bulk_sys")
            bulk_enable = prev_extra.get("bulk_enable")
            bulk_targets_snap = tuple(prev_extra.get("bulk_targets") or ())
            bulk_guard_sig = prev_extra.get("bulk_guard")
            body_scroll = int(prev_extra.get("scroll", 0))
            scroll_btn_id = prev_extra.get("scroll_btn_id")
            scroll_btn_page = prev_extra.get("scroll_btn_page")
            scroll_btn_keys = tuple(prev_extra.get("scroll_btn_keys") or ())
            if prev_extra.get("res_key"):
                result_focus_key = prev_extra["res_key"]
            if prev_extra.get("res_bot"):
                result_bot_key = prev_extra["res_bot"]
            if "res_tabs" in prev_extra:
                result_tabs = bool(prev_extra["res_tabs"])
            if "auto_res" in prev_extra:
                auto_sync_result = bool(prev_extra["auto_res"])
            if prev_extra.get("ctx"):
                result_context = prev_extra["ctx"]
            result_past_entry = prev_extra.get("past")
            if prev_extra.get("hist_id") is not None:
                history_focus_id = prev_extra["hist_id"]
            if prev_extra.get("scope_id") is not None:
                result_scope_focus_id = prev_extra["scope_id"]
            if prev_extra.get("guard") is not None:
                confirm_guard_key = prev_extra["guard"]
        elif prev_page_nav == "scopes" and prev_extra is not None:
            scope_col = prev_extra
        return prev_page_nav, prev_focus

    def check_connection(progress):
        nonlocal connection_rows, connection_diag
        root_id = app.profile.get("production_root_id") if app and isinstance(getattr(app, "profile", None), dict) else None
        checked_at = time.strftime("%Y-%m-%d %H:%M")
        wifi_st = _read_wifi_state()
        try:
            connection_rows = app.connection_details()
        except Exception as err:
            c_kind = _classify_diag_exception(err, wifi_state=wifi_st)
            connection_rows = ["認証状態  接続を確認できません"]
            connection_diag = {
                "status": "failed",
                "checked_at": checked_at,
                "root_id": root_id,
                "folder_name": None,
                "category": c_kind,
                "wifi_state": wifi_st,
            }
            raise Stop(f"接続診断に失敗しました（{_CONN_GUIDES[c_kind][0]}）") from None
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
        nonlocal modal_busy, status, focus, browser_target

        def load(progress):
            nonlocal browser, selected_file, page_tokens
            loaded = folder_page(app, target, tokens[-1], identity)
            browser, selected_file, page_tokens = loaded, None, tokens

        browser_target = target
        modal_busy, status, focus = True, "フォルダ一覧を取得中…", 0
        work(load, "")

    def perform(action, success, invalidate_conn=False, reset_attempt=False):
        nonlocal connection_diag, browser, destination, import_ticket, apply_result_info, apply_pending_verify
        nonlocal attempt_reset_pending
        before_dest = expected_destination_id(app)
        try:
            action(lambda text: queue.put((text, False)))
            if invalidate_conn:
                connection_diag = None
                browser = None
                selected_file = None
                destination = None
                import_ticket = None
            dest_changed = (
                active_attempt is not None
                and expected_destination_id(app) != (active_attempt.get("expected_dest_id") or before_dest)
            )
            if reset_attempt or (invalidate_conn and dest_changed):
                attempt_reset_pending = True
            if apply_pending_verify is not None and app is not None:
                info_v = apply_pending_verify
                apply_pending_verify = None
                sid = info_v["scope_id"]
                sr = getattr(app, "state_root", None)
                rr = getattr(app, "report_root", None)
                rec_gone = isinstance(sr, Path) and not (sr / sid / "pickles-received.json").exists()
                ap_gone = isinstance(sr, Path) and not (sr / sid / "pickles-apply.json").exists()
                last_ap = None
                if isinstance(rr, Path) and (rr / "pickles-last-apply.json").is_file():
                    try:
                        last_ap = read(rr / "pickles-last-apply.json")
                    except (OSError, ValueError):
                        last_ap = None
                scope_ok = isinstance(last_ap, dict) and last_ap.get("scope") == info_v.get("scope_label")
                bk_val = last_ap.get("backup") if isinstance(last_ap, dict) else None
                bk_ok = isinstance(bk_val, str) and bool(bk_val) and Path(bk_val).is_dir()
                raw_games = last_ap.get("games") if isinstance(last_ap, dict) else None
                exp_games = list(info_v.get("games") or ())
                games_ok = (
                    isinstance(raw_games, list)
                    and all(isinstance(g, str) and bool(g) for g in raw_games)
                    and (not exp_games or set(raw_games) == set(exp_games))
                )
                if rec_gone and ap_gone and scope_ok and bk_ok and games_ok:
                    apply_result_info = {
                        "verified": True,
                        "scope_label": info_v["scope_label"],
                        "games": raw_games,
                        "backup": bk_val,
                    }
                else:
                    apply_result_info = {
                        "verified": False,
                        "error": "反映後の照合状態または記録ファイルを確認できません。",
                    }
            result = success() if callable(success) else success
        except ERRORS as error:
            apply_pending_verify = None
            apply_result_info = None
            attempt_reset_pending = False
            queue.put((message(error), True))
        else:
            queue.put((result, True))

    def work(action, success, invalidate_conn=False, reset_attempt=False):
        Thread(target=perform, args=(action, success, invalidate_conn, reset_attempt)).start()

    def start_sync():
        nonlocal sync_busy, sync_thread, sync_progress, sync_started_mono, status, snap_dirty
        nonlocal active_attempt, confirming_result, confirming_error
        if sync_busy:
            status = "現在は同期中です。完了後に再実行してください"
            return
        sync_busy, sync_progress, sync_started_mono, status = True, "準備中…", time.monotonic(), ""
        confirming_result = False
        confirming_error = ""
        sync_lifecycle.reset()
        active_attempt = {
            "attempt_id": uuid.uuid4().hex,
            "expected_dest_id": expected_destination_id(app),
            "expects_lifecycle": bool(app is not None and "lifecycle" in inspect.signature(app.sync).parameters),
            "emitted_run_id": None,
            "recording_failed": False,
            "completed": False,
            "error": "",
        }
        snap_dirty = True

        def run_sync():
            err_msg = ""
            try:
                if app is not None and "lifecycle" in inspect.signature(app.sync).parameters:
                    app.sync(lambda text: sync_queue.put(("progress", text)), lifecycle=sync_lifecycle)
                else:
                    app.sync(lambda text: sync_queue.put(("progress", text)))
            except ERRORS as error:
                err_msg = safe_sync_reason(error)
            except Exception:
                err_msg = "同期中に予期しないエラーが発生しました"
            finally:
                sync_queue.put(("worker_done", (sync_lifecycle.snapshot(), err_msg)))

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
                    if attempt_reset_pending:
                        attempt_reset_pending = False
                        if not sync_busy:
                            active_attempt = None
                            confirming_result = False
                            confirming_error = ""
                    snap_dirty = True
                    if apply_result_info is not None:
                        page, focus = enter("apply-result")
                        status = ""
                    arm_release("accept", "back")
        except Empty:
            pass
        if confirming_result:
            # 終了直後の 1 フレームを「結果確認中」として描写した後、実記録・一致照合で最終結果を確定する
            confirming_result = False
            if active_attempt is not None:
                active_attempt["completed"] = True
                active_attempt["error"] = confirming_error
            snap_dirty = True
            snap_resolved = refresh_snapshot()
            res_final = snap_resolved["execution_result"]
            status = res_final["headline"]
            status_hint_level = res_final["level"]
            if auto_sync_flow:
                auto_sync_flow = False
                if page == "sync-progress":
                    result_context = "current"
                    result_past_entry = None
                    result_tabs = False
                    auto_sync_result = True
                    result_focus_key = "primary"
                    result_bot_key = "scopes"
                    result_scope_focus_id = None
                    page, focus = "result", 0
                elif page in ("result-scopes", "result-detail", "tech-detail") and any(
                    nav_item[0] == "sync-progress" for nav_item in navigation
                ):
                    result_context = "current"
                    result_past_entry = None
                    result_tabs = False
                    auto_sync_result = True
                    result_focus_key = "primary"
                    result_bot_key = "scopes"
                    navigation[:] = [
                        ("result", 0, {"res_key": "primary", "res_bot": "scopes", "res_tabs": False,
                                       "auto_res": True, "ctx": "current"})
                        if nav_item[0] == "sync-progress" else nav_item
                        for nav_item in navigation
                    ]
            arm_release("accept", "back")
        try:
            while True:
                kind, payload = sync_queue.get_nowait()
                if kind == "progress":
                    sync_progress = payload
                elif kind == "lifecycle":
                    snap_dirty = True
                    lc_cur = sync_lifecycle.snapshot()
                    if active_attempt is not None and lc_cur.get("run_id"):
                        active_attempt["emitted_run_id"] = lc_cur["run_id"]
                elif kind == "worker_done":
                    lc_snap, err_msg = payload
                    sync_busy, sync_progress, sync_thread = False, "", None
                    if active_attempt is not None:
                        active_attempt["emitted_run_id"] = lc_snap.get("run_id") or active_attempt.get("emitted_run_id")
                        active_attempt["recording_failed"] = bool(lc_snap.get("recording_failed"))
                    confirming_error = err_msg
                    confirming_result = True
                    status = "結果確認中…"
                    status_hint_level = "warn"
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
            selected_file = None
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
                    status = "受信データの状態が変わったため再確認へ戻りました"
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
            sd_blocks, scroll_buttons = build_status_detail_blocks(snap, app=app, init_error=init_error)
            view.update({
                "layout": "scroll-text",
                "body_blocks": sd_blocks,
                "buttons": scroll_buttons,
            })
        elif page == "confirm":
            title = "同期内容の確認"
            allow_err = allow_op("sync", snap)
            cf_blocks, scroll_buttons, cur_guard = build_confirm_v2_view(
                snap, app, folder_labels=folder_labels, allow_err=allow_err, focus=focus, scroll=body_scroll,
            )
            start_enabled = any(b["key"] == "start" and b.get("enabled", True) for b in scroll_buttons)
            if confirm_guard_key is not None and cur_guard != confirm_guard_key:
                confirm_guard_key = cur_guard
                scroll_btn_id = "back"
                focus = 2
                arm_release("accept")
                if not status:
                    status = "同期先または有効対象が変化したため設定を再確認してください"
                    status_hint_level = "warn"
            elif confirm_guard_key is None:
                confirm_guard_key = cur_guard
                scroll_btn_id = "start" if start_enabled else "back"
                focus = 1 if start_enabled else 2
            elif not start_enabled and scroll_btn_id in (None, "start"):
                scroll_btn_id = "back"
                focus = 2
                arm_release("accept")
            confirm_buttons = scroll_buttons
            view.update({
                "layout": "confirm-v3",
                "v3_confirm": build_confirm_v3_meta(snap, app, folder_labels=folder_labels, allow_err=allow_err),
                "body_blocks": cf_blocks,
                "buttons": scroll_buttons,
            })
        elif page == "confirm-targets":
            title = "同期対象の詳細"
            scroll_buttons = []
            view.update({
                "layout": "scroll-text",
                "body_blocks": build_confirm_targets_blocks(app, folder_labels=folder_labels),
                "buttons": [],
            })
        elif page == "app-info":
            title = "アプリ情報"
            scroll_buttons = []
            view.update({
                "layout": "scroll-text",
                "body_blocks": build_app_info_blocks(app),
                "buttons": [],
            })
        elif page == "prefs":
            title = "管理・設定"
            scopes_all = getattr(app, "scopes", ()) if app else ()
            active_n = sum(1 for sc in scopes_all if sc.get("enabled"))
            cert_n = len(scopes_all)
            t_tag = f"有効 {active_n}/{cert_n}" if cert_n else "対象なし"
            menu_items = [
                {
                    "key": "scopes",
                    "label": "同期対象",
                    "desc": "機種別・種別一括の同期設定",
                    "tag": t_tag,
                    "tag_level": "ok" if active_n else "muted",
                    "actionable": True,
                },
                {
                    "key": "folders",
                    "label": "同期フォルダ",
                    "desc": "muOS と Google Drive の対応関係・状態一覧",
                    "tag": f"{active_n} 件",
                    "tag_level": "text" if active_n else "muted",
                    "actionable": True,
                },
                {
                    "key": "gdrive",
                    "label": "Google Drive",
                    "desc": "ファイルブラウザ・アカウント設定・接続診断",
                    "actionable": True,
                },
                {
                    "key": "storage",
                    "label": "ストレージ",
                    "desc": "SD1 / SD2 マウント状態・空き容量",
                    "actionable": True,
                },
                {
                    "key": "app_info",
                    "label": "アプリ情報",
                    "desc": "管理領域・動作環境・フォント情報",
                    "actionable": True,
                },
            ]
            prefs_keys = [it["key"] for it in menu_items]
            if prefs_focus_id in prefs_keys:
                focus = prefs_keys.index(prefs_focus_id)
            else:
                focus = max(0, min(focus, len(menu_items) - 1))
                prefs_focus_id = prefs_keys[focus]
            rows = [it["label"] for it in menu_items]
            view.update({
                "layout": "v3-menu",
                "menu_items": menu_items,
                "controls": ("↑↓ 選択", "A 決定   B ホーム"),
            })
        elif page == "gdrive-menu":
            title = "Google Drive"
            menu_items = [
                {
                    "key": "browser",
                    "label": "ファイルブラウザ",
                    "desc": "マイドライブ内のフォルダ・ファイル参照・同期先設定",
                    "actionable": True,
                },
                {
                    "key": "account",
                    "label": "アカウント設定",
                    "desc": "ローカル設定状態・認証取り込み・解除",
                    "actionable": True,
                },
                {
                    "key": "diag",
                    "label": "接続診断",
                    "desc": "現在の設定で Google Drive 接続を確認",
                    "actionable": True,
                },
            ]
            gdrive_keys = [it["key"] for it in menu_items]
            if gdrive_focus_id in gdrive_keys:
                focus = gdrive_keys.index(gdrive_focus_id)
            else:
                focus = max(0, min(focus, len(menu_items) - 1))
                gdrive_focus_id = gdrive_keys[focus]
            rows = [it["label"] for it in menu_items]
            view.update({
                "layout": "v3-menu",
                "menu_banner": build_local_gdrive_banner(snap, connection_diag),
                "menu_items": menu_items,
                "controls": ("↑↓ 選択", "A 決定   B 戻る"),
            })
        elif page == "sync-progress":
            title = "同期状況"
            res_live = snap.get("execution_result") or resolve_execution_result(snap, app=app)
            if (not sync_active_now) and res_live["key"] in ("confirming", "unconfirmed"):
                is_conf_frame = confirming_result or res_live["key"] == "confirming"
                p_head = "結果確認中…" if is_conf_frame else "結果未確認"
                p_level = "warn"
                p_chips = [("確認中" if is_conf_frame else "未確認", "-", "warn")]
                p_detail = _sanitize_notice_line(
                    res_live.get("reason"),
                    "未確認のため完了・変更なしの集計を確定できません",
                )
                p_elapsed = "—"
                p_ratio_text = "確認中" if is_conf_frame else "未確認"
                summary_lines = [p_head, p_detail]
                rows = ["項目結果を確認しています…" if is_conf_frame else "項目結果未確認"]
                result_actions = [None]
                rcolors = [WARN]
                ratio = 0.0
            else:
                cur = res_live.get("run")
                if sync_active_now and not isinstance(cur, dict) and isinstance(getattr(app, "report_root", None), Path):
                    st_live, live_data, _ = observe_json_file(
                        app.report_root / "sync-status.json", expect_type=dict,
                        plain_root=root_path if isinstance(root_path, Path) and root_path.is_absolute() else None,
                    )
                    live_cur = live_data.get("current") if (st_live == "present" and isinstance(live_data, dict)) else None
                    att_id = active_attempt.get("emitted_run_id") if isinstance(active_attempt, dict) else None
                    att_dest = (active_attempt.get("expected_dest_id") if isinstance(active_attempt, dict) else None) or expected_destination_id(app)
                    expects_lc = active_attempt.get("expects_lifecycle", True) if isinstance(active_attempt, dict) else False
                    if (
                        isinstance(live_cur, dict)
                        and live_cur.get("state") == "同期中"
                        and ((live_cur.get("run_id") == att_id) if att_id else (not expects_lc))
                        and _dest_id_state(live_cur, att_dest, required=bool(expects_lc and att_dest))[0]
                        and not _inspect_run_counts(live_cur)[1]
                    ):
                        cur = _normalize_run(live_cur, True, snap["pending"]["sync_pending"] == "present")
                scopes_list = (cur or {}).get("scopes", []) if isinstance(cur, dict) else []
                total, done, ratio, count_line = progress_summary(cur)
                p_chips = progress_chips(cur)
                pa_cnt = int((cur or {}).get("counts", {}).get("pending_apply", 0) or 0) if isinstance(cur, dict) else 0
                if sync_active_now:
                    elapsed_sec = int(max(0, time.monotonic() - sync_started_mono)) if sync_started_mono else 0
                    elapsed_text = f"{elapsed_sec // 60:02d}:{elapsed_sec % 60:02d}" if sync_started_mono else "00:00"
                    if cur is not None and total:
                        p_head = f"正常処理済（項目）: {done}/{total}"
                        p_ratio_text = f"{done} / {total}"
                    else:
                        cfg_active = sum(1 for s in getattr(app, "scopes", ()) if s.get("enabled")) if app else 0
                        p_ratio_text = f"— / {cfg_active}" if cfg_active else "準備中"
                        p_head = sync_progress or "同期対象を準備中…"
                        count_line = "同期対象を準備しています…"
                    p_level = "ok"
                    p_detail = sync_progress or (
                        (cur or {}).get("summary") if cur is not None else "今回の処理記録を確認しています（前回の結果は表示しません）"
                    )
                else:
                    elapsed_text = res_live.get("duration_text", "—")
                    p_head = f"正常処理済（項目）: {done}/{total}" if total else res_live.get("short", "同期状況")
                    p_ratio_text = f"{done} / {total}" if total else res_live.get("short", "同期状況")
                    p_level = res_live.get("level", "text")
                    p_detail = _sanitize_notice_line(res_live.get("reason") or count_line)
                if pa_cnt > 0 and "反映待ち" not in p_detail:
                    p_detail = f"反映待ち {pa_cnt}件を含みます · {p_detail}" if p_detail else f"反映待ち {pa_cnt}件を含みます"
                p_elapsed = f"経過 {elapsed_text}"
                summary_lines = [p_head, count_line, p_detail]
                rows, result_actions, rcolors = [], [], []
                for entry in scopes_list:
                    icon, badge = format_scope_badge(entry)
                    outcome = classify_scope_outcome(entry)
                    rcolors.append(LEVEL_COLORS.get(OUTCOME_LEVELS.get(outcome, "text"), TEXT))
                    rows.append(f"{icon} {_scope_display_name(entry, folder_labels)}  [{badge}]")
                    result_actions.append(("detail", entry))
                if not rows:
                    rows = [sync_progress or "同期対象を準備しています…"] if sync_active_now else ["項目結果未確認"]
                    result_actions = [None]
                    rcolors = [MUTED if sync_active_now else WARN]
            if confirming_result:
                sp_controls = ("結果を照合しています", "")
            else:
                sp_left = "同期中は終了できません" if sync_active_now else ("↑↓ 選択" if len(rows) > 1 else "")
                sp_right = "A 詳細   B 戻る" if any(a is not None for a in result_actions) else "B 戻る"
                sp_controls = (sp_left, sp_right)
            view.update({
                "layout": "dashboard-list",
                "v3_confirming": bool(confirming_result),
                "summary_lines": summary_lines,
                "progress_head": p_head,
                "progress_ratio_text": p_ratio_text,
                "progress_level": p_level,
                "progress_elapsed": p_elapsed,
                "progress_chips": p_chips,
                "progress_detail": p_detail,
                "progress_bar": ratio,
                "row_colors": rcolors,
                "actionable": [a is not None for a in result_actions],
                "controls": sp_controls,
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
            view.update({
                "list_lead": f"{len(current_receipts)}項目の受信データがあります" if current_receipts else "",
                "list_lead_color": WARN,
                "row_colors": [WARN] * len(current_receipts) if current_receipts else None,
                "controls": (
                    "↑↓ 選択" if len(current_receipts) > 1 else "",
                    "A 内容確認   B 戻る" if current_receipts else "B 戻る",
                ),
            })
        elif page == "apply-confirm":
            noun = "セーブステート" if receipt_kind(app, selected[0]) == "states" else "ゲーム内セーブ"
            title = f"{noun}の反映確認"
            rows = [
                "戻る",
                f"この{noun}を反映する",
                "Drive から同期済みの受信データです。誤上書き防止のため確認後に反映します",
                f"現在の{noun}は退避してから上書き反映します",
                selected[0].get("label", selected[0]["id"]),
                *["対象ゲーム  " + name.rsplit("/", 1)[-1] for name in games],
            ]
            view.update({
                "layout": "apply-confirm-v3",
                "v3_apply": {
                    "scope_label": selected[0].get("label", selected[0]["id"]),
                    "noun": noun,
                    "games": tuple(games),
                    "warn1": f"現在の{noun}は退避してから上書き反映します",
                    "warn2": "Drive から同期済みの受信データです。誤上書き防止のため確認後に反映します",
                },
                "actionable": [True, True] + [False] * (len(rows) - 2),
                "controls": ("↑↓ 選択", "A 決定   B 戻る"),
            })
        elif page == "apply-result":
            title = "反映結果"
            scroll_buttons = []
            view.update({
                "layout": "scroll-text",
                "body_blocks": build_apply_result_blocks(apply_result_info),
                "buttons": [],
            })
        elif page == "scopes":
            title = "同期対象"
            cert_ok = (app is not None) and (snap["profile_consistency"]["status"] == "consistent")
            scopes_all = getattr(app, "scopes", ()) if app else ()
            active_total = sum(1 for sc in scopes_all if sc.get("enabled"))
            cert_total = len(scopes_all)
            con_count = sum(1 for k in systems if k != "other")
            sum_left = (
                f"対象 {con_count} 機種 · 有効 {active_total} / {cert_total} 項目"
                if cert_ok else "同期対象を取得できません"
            )
            sum_right, sum_rlvl = "", "muted"
            left_items = []
            for key in systems:
                indices = [idx for indices in groups[key].values() for idx in indices]
                unsup_map = unsupported.get(key, {})
                _, badge_t, _, _, lvl, sym = scope_badge_info(
                    scopes_all, indices, next(iter(unsup_map.values()), ""), certified_ok=cert_ok,
                )
                is_common = (key == "other")
                lbl = "共通BIOS" if is_common else folder_labels.get(key, system_names.get(key, "未確認"))
                if is_common:
                    sum_right = f"共通BIOS: {badge_t}"
                    sum_rlvl = lvl
                left_items.append({
                    "id": key,
                    "label": lbl,
                    "level": lvl,
                    "symbol": sym,
                    "is_common": is_common,
                    "badge": badge_t,
                })
            if not left_items:
                scope_sys_id = None
                left_focus = 0
                scope_right_items = []
            else:
                sys_ids = [it["id"] for it in left_items]
                if scope_sys_id not in sys_ids:
                    scope_sys_id = sys_ids[0]
                left_focus = sys_ids.index(scope_sys_id)
                system = scope_sys_id
                if system == "other":
                    avail_cats = {
                        k: lb for k, lb in (CATEGORIES | OTHER_CATEGORIES).items()
                        if (k in groups[system]) or (k in unsupported.get(system, {}))
                    } or {"bios": "BIOS"}
                else:
                    avail_cats = CATEGORIES | {
                        k: lb for k, lb in OTHER_CATEGORIES.items()
                        if (k in groups[system]) or (k in unsupported.get(system, {}))
                    }
                scope_right_items = []
                for cat_k, cat_lbl in avail_cats.items():
                    c_idxs = groups[system].get(cat_k, [])
                    unsup_msg = unsupported.get(system, {}).get(cat_k, "")
                    st_k, bd_t, _, _, c_lvl, _ = scope_badge_info(
                        scopes_all, c_idxs, unsup_msg, certified_ok=cert_ok,
                    )
                    scope_right_items.append({
                        "id": cat_k,
                        "kind": "cat",
                        "label": cat_lbl,
                        "badge": bd_t,
                        "level": c_lvl,
                        "status_key": st_k,
                        "indices": list(c_idxs),
                        "reason": unsup_msg,
                        "actionable": bool(c_idxs) and cert_ok,
                    })
                sys_indices = [idx for vals in groups[system].values() for idx in vals]
                has_bulk = bool(sys_indices) and not (system == "other" and len(sys_indices) == 1) and cert_ok
                if has_bulk:
                    scope_right_items.append({
                        "id": "__bulk_on__",
                        "kind": "action",
                        "label": f"この機種を一括 ON ({len(sys_indices)} 件)",
                        "badge": "確認へ",
                        "level": "ok",
                        "status_key": "action",
                        "indices": list(sys_indices),
                        "reason": "",
                        "actionable": True,
                    })
                    scope_right_items.append({
                        "id": "__bulk_off__",
                        "kind": "action",
                        "label": f"この機種を一括 OFF ({len(sys_indices)} 件)",
                        "badge": "確認へ",
                        "level": "warn",
                        "status_key": "action",
                        "indices": list(sys_indices),
                        "reason": "",
                        "actionable": True,
                    })
                if sys_indices and cert_ok:
                    scope_right_items.append({
                        "id": "__details__",
                        "kind": "action",
                        "label": "詳細設定（コア・同期先）",
                        "badge": f"{len(sys_indices)} 項目",
                        "level": "info",
                        "status_key": "action",
                        "indices": list(sys_indices),
                        "reason": "",
                        "actionable": True,
                    })
                scope_right_items.append({
                    "id": "__active__",
                    "kind": "action",
                    "label": f"有効な同期対象一覧 ({active_total} 件)",
                    "badge": "一覧へ",
                    "level": "text",
                    "status_key": "action",
                    "indices": [],
                    "reason": "",
                    "actionable": cert_ok,
                })
            right_ids = [it["id"] for it in scope_right_items]
            if scope_right_id in right_ids:
                right_focus = right_ids.index(scope_right_id)
            else:
                right_focus = 0
                scope_right_id = right_ids[0] if right_ids else None
            if not scope_right_items and scope_pane == "right":
                scope_pane = "left"
            focus = left_focus if scope_pane == "left" else right_focus
            rows = [it["label"] for it in (left_items if scope_pane == "left" else scope_right_items)]
            if scope_pane == "left":
                sc_left = "↑↓ 機種   → 種別へ" if scope_right_items else "↑↓ 機種"
                sc_right = "A/→ 種別   X 詳細   R 一括   B 戻る"
            else:
                cur_rit = scope_right_items[right_focus] if scope_right_items else {}
                c_idxs = cur_rit.get("indices", ())
                sc_left = "↑↓ 項目   ← 機種へ"
                if cur_rit.get("kind") == "cat":
                    if not cur_rit.get("actionable"):
                        sc_right = "R 一括   B 戻る"
                    elif len(c_idxs) == 1:
                        sc_right = "A 切替   X パス   R 一括   B 戻る"
                    else:
                        sc_right = "A 内訳   X 内訳   R 一括   B 戻る"
                else:
                    sc_right = "A 決定   R 一括   B 戻る"
            right_hdr = left_items[left_focus]["label"] if left_items else "データ種別"
            view.update({
                "layout": "scope-split-v3",
                "tabs": [("機種別", True), ("種別一括", False)],
                "summary_left": sum_left,
                "summary_right": sum_right,
                "summary_right_level": sum_rlvl,
                "pane": scope_pane,
                "left_items": left_items,
                "left_focus": left_focus,
                "right_header": right_hdr,
                "right_rows": scope_right_items,
                "right_focus": right_focus,
                "controls": (sc_left, sc_right),
            })
        elif page == "scope-all-types":
            title = "同期対象"
            cert_ok = (app is not None) and (snap["profile_consistency"]["status"] == "consistent")
            scopes_all = getattr(app, "scopes", ()) if app else ()
            active_total = sum(1 for sc in scopes_all if sc.get("enabled"))
            cert_total = len(scopes_all)
            all_categories = CATEGORIES | {
                key: label for key, label in OTHER_CATEGORIES.items()
                if any((key in groups[sys_key]) or (key in unsupported.get(sys_key, {})) for sys_key in groups)
            }
            all_cat_keys = list(all_categories) + ["__active__"]
            rows = []
            right_tags = []
            row_colors = []
            actionable_flags = []
            for key, label in all_categories.items():
                idxs = [idx for sys_key in groups for idx in groups[sys_key].get(key, [])]
                unsup_reason = next(
                    (unsupported.get(sys_key, {}).get(key, "") for sys_key in groups if unsupported.get(sys_key, {}).get(key)),
                    "",
                )
                _, bd_t, _, _, lvl, _ = scope_badge_info(scopes_all, idxs, unsup_reason, certified_ok=cert_ok)
                rows.append(label)
                right_tags.append((bd_t, lvl))
                row_colors.append(TEXT if (idxs and cert_ok) else MUTED)
                actionable_flags.append(bool(idxs) and cert_ok)
            rows.append(f"有効な同期対象一覧 ({active_total} 件)")
            right_tags.append(("一覧へ", "info"))
            row_colors.append(TEXT if cert_ok else MUTED)
            actionable_flags.append(cert_ok)
            if all_type_id in all_cat_keys:
                focus = all_cat_keys.index(all_type_id)
            else:
                focus = max(0, min(focus, len(rows) - 1))
                all_type_id = all_cat_keys[focus] if all_cat_keys else None
            other_idxs = [idx for indices in groups.get("other", {}).values() for idx in indices]
            sum_r, sum_rlvl = "", "muted"
            if other_idxs:
                _, obd, _, _, olvl, _ = scope_badge_info(scopes_all, other_idxs, certified_ok=cert_ok)
                sum_r, sum_rlvl = f"共通BIOS: {obd}", olvl
            can_bulk_cur = 0 <= focus < len(actionable_flags) and actionable_flags[focus]
            at_right = ("A 一括設定   L 機種別   B 戻る" if focus < len(all_categories) else "A 一覧へ   L 機種別   B 戻る") if can_bulk_cur else "L 機種別   B 戻る"
            view.update({
                "tabs": [("機種別", False), ("種別一括", True)],
                "summary_left": f"認定 {cert_total} 項目 · 有効 {active_total} 項目" if cert_ok else "同期対象を取得できません",
                "summary_right": sum_r,
                "summary_right_level": sum_rlvl,
                "right_tags": right_tags,
                "row_colors": row_colors,
                "actionable": actionable_flags,
                "controls": ("↑↓ 選択", at_right),
            })
        elif page == "scope-bulk-confirm":
            scopes_all = getattr(app, "scopes", ()) if app else ()
            if bulk_mode == "all_types":
                cat_label = (CATEGORIES | OTHER_CATEGORIES)[bulk_category]
                targets_now = [idx for sys_key in groups for idx in groups[sys_key].get(bulk_category, [])]
                title = f"全機種の「{cat_label}」を一括設定"
                lbl_confirm = f"全機種 · {cat_label}"
                en_arg = None
            elif bulk_mode == "system":
                targets_now = [idx for vals in groups.get(bulk_sys, {}).values() for idx in vals]
                sys_lbl = "共通BIOS" if bulk_sys == "other" else folder_labels.get(bulk_sys, system_names.get(bulk_sys, str(bulk_sys)))
                title = f"{sys_lbl} を一括 {'ON' if bulk_enable else 'OFF'}"
                lbl_confirm = f"{sys_lbl}（全カテゴリー）"
                en_arg = bool(bulk_enable)
            else:
                cat_label = (CATEGORIES | OTHER_CATEGORIES)[bulk_category]
                targets_now = list(groups.get(bulk_sys, {}).get(bulk_category, []))
                sys_lbl = "共通BIOS" if bulk_sys == "other" else folder_labels.get(bulk_sys, system_names.get(bulk_sys, str(bulk_sys)))
                title = f"{sys_lbl} · {cat_label} を一括 {'ON' if bulk_enable else 'OFF'}"
                lbl_confirm = f"{sys_lbl} / {cat_label}"
                en_arg = bool(bulk_enable)
            bulk_targets_snap = tuple(targets_now)
            sb_blocks, scroll_buttons = _scope_bulk_confirm_view(
                bulk_mode, lbl_confirm, scopes_all, targets_now, enable=en_arg,
            )
            view.update({
                "layout": "scroll-text",
                "body_blocks": sb_blocks,
                "buttons": scroll_buttons,
            })
        elif page == "sync-folders-all":
            sf_v = build_sync_folders_all_view(app, snap, folder_labels=folder_labels, focus_key=sf_all_key)
            sf_targets = sf_v["_targets"]
            sf_focus_keys = sf_v["_focus_keys"]
            if sf_focus_keys and (sf_all_key not in sf_focus_keys):
                sf_all_key = sf_focus_keys[sf_v["focus"]]
            title = sf_v["title"]
            rows = sf_v["rows"]
            focus = sf_v["focus"]
            view.update(sf_v)
        elif page == "sync-folders-group":
            sf_gv = build_sync_folders_group_view(
                app, snap, sf_group_mode, sf_group_key, sf_group_label,
                folder_labels=folder_labels, focus_scope_id=sf_scope_id,
            )
            sf_group_items = sf_gv["_group_items"]
            sf_group_ids = sf_gv["_focus_ids"]
            if sf_group_ids and (sf_scope_id not in sf_group_ids):
                sf_scope_id = sf_group_ids[sf_gv["focus"]]
            if sf_group_items:
                sf_selected_item = next(
                    (it for it in sf_group_items if it["scope_id"] == sf_scope_id),
                    sf_group_items[0],
                )
            title = sf_gv["title"]
            rows = sf_gv["rows"]
            focus = sf_gv["focus"]
            view.update(sf_gv)
        elif page == "sync-folder-detail":
            live_item = None
            if sf_scope_id:
                live_item = next(
                    (it for it in evaluate_sync_folders(app, snap, folder_labels=folder_labels)["items"]
                     if it["scope_id"] == sf_scope_id),
                    None,
                )
            det_item = live_item or sf_selected_item
            title = "同期フォルダ詳細"
            scroll_buttons = []
            view.update({
                "layout": "scroll-text",
                "body_blocks": build_sync_folder_detail_blocks(det_item, snap),
                "buttons": [],
            })
        elif page == "scope-active":
            active_scope_indices = [idx for idx, scope in enumerate(app.scopes) if scope["enabled"]]
            title = f"有効な同期対象 ({len(active_scope_indices)} 件)"
            rows = [
                f"{'共通BIOS' if scope_to_system.get(idx) == 'other' else system_names.get(scope_to_system.get(idx, 'other'), 'other')} / {app.scopes[idx].get('label', app.scopes[idx]['id'])}"
                for idx in active_scope_indices
            ] or ["有効な同期対象はありません"]
            view.update({
                "list_lead": "現在の設定上の有効対象（A 詳細パス確認 · 実ファイル同期済みの保証ではありません）",
                "list_lead_color": MUTED,
                "actionable": [bool(active_scope_indices)] * len(rows),
                "controls": ("↑↓ 選択" if len(active_scope_indices) > 1 else "", "A 詳細   B 戻る" if active_scope_indices else "B 戻る"),
            })
        elif page == "scope-types":
            title = "共通BIOS" if system == "other" else system_names.get(system, system)
            if system == "other":
                available = {key: label for key, label in (CATEGORIES | OTHER_CATEGORIES).items()
                             if key in groups[system]} or CATEGORIES
            else:
                available = CATEGORIES | {key: label for key, label in OTHER_CATEGORIES.items()
                                          if key in groups[system]}
            def _cat_status(key):
                indices = groups[system].get(key, [])
                if not indices and key in unsupported.get(system, {}):
                    return unsupported[system][key]
                return scope_status(app.scopes, indices)
            sys_indices = [idx for values in groups[system].values() for idx in values]
            rows = [label + "  " + _cat_status(key) for key, label in available.items()]
            has_bulk = bool(sys_indices) and not (system == "other" and len(sys_indices) == 1)
            if has_bulk:
                rows += [f"この機種を一括 ON ({len(sys_indices)} 件)", f"この機種を一括 OFF ({len(sys_indices)} 件)"]
            rows.append("詳細設定")
        elif page in ("scope-items", "scope-details"):
            if page == "scope-items":
                title, indices = (CATEGORIES | OTHER_CATEGORIES)[category], groups[system][category]
            else:
                title = "詳細設定  ·  コアと同期先"
                indices = [idx for values in groups[system].values() for idx in values]
            rows = [app.scopes[idx].get("label", app.scopes[idx]["id"]) for idx in indices]
            right_tags = [
                ("ON" if app.scopes[idx].get("enabled") else "OFF", "ok" if app.scopes[idx].get("enabled") else "text")
                for idx in indices
            ]
            row_colors = [TEXT for _ in indices]
            if page == "scope-items" and indices:
                rows += [f"この種別をすべて ON ({len(indices)} 件)", f"この種別をすべて OFF ({len(indices)} 件)"]
                right_tags += [("確認へ", "ok"), ("確認へ", "warn")]
                row_colors += [ACCENT, WARN]
            view.update({
                "list_lead": "項目ごとに個別の ON/OFF を切替または詳細を確認できます" if page == "scope-items" else "項目を選択すると実設定パスと同期方式を確認できます",
                "list_lead_color": MUTED,
                "right_tags": right_tags,
                "row_colors": row_colors,
                "controls": ("↑↓ 選択" if len(rows) > 1 else "", "A 切替/確認   X パス   B 戻る" if page == "scope-items" else "A パス詳細   B 戻る"),
            })
        elif page == "scope-path":
            title = "範囲の対応付け"
            scroll_buttons = []
            view.update({
                "layout": "scroll-text",
                "body_blocks": build_scope_path_blocks(app.scopes[scope_path]),
                "buttons": [],
            })
        elif page == "connection":
            title = "接続診断"
            scroll_buttons = []
            view.update({
                "layout": "scroll-text",
                "body_blocks": build_connection_blocks(connection_rows, connection_diag),
                "buttons": [],
            })
        elif page == "account":
            title = "アカウント設定"
            auth_info = snap.get("auth", {}) if isinstance(snap, dict) else {}
            a_st = auth_info.get("status", "unknown")
            lead_txt = {
                "lab": "ローカル試験設定を使用中（外部アカウント切替なし）",
                "configured": "端末内に認証設定あり（取り込み・解除時は変更制限に従います）",
                "missing": "認証設定なし（同一アカウントの認証設定を取り込めます）",
            }.get(a_st, "認証設定の状態を確認できません")
            rows = ["接続診断", "認証設定の取り込み", "認証解除"]
            view.update({
                "list_lead": lead_txt,
                "list_lead_color": MUTED if a_st != "missing" else WARN,
                "right_tags": [("診断実行", "info"), ("T-M01", "warn"), ("端末内のみ", "muted")],
                "controls": ("↑↓ 選択", "A 決定   B 戻る"),
            })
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
            title, rows = "ストレージ容量", storage_rows()
            view.update({
                "layout": "storage-v3",
                "storage_cards": build_storage_v3_cards(storage_cache, app=app),
                "controls": ("", "B 戻る"),
            })
        elif page == "folder-browser":
            title = "Google Drive  ·  ファイルブラウザ"
            rows, folder_actions, f_tags, f_icons = [], [], [], []
            loc_str = "マイドライブ"
            active_id = _initial_browser_target(app)
            cur_id = None
            at_root_p1 = False
            at_active = False
            if browser is not None:
                names = [folder.name for folder in browser.trail]
                loc_str = "マイドライブ / " + " / ".join(names) if names else "マイドライブ"
                cur_id = browser.trail[-1].id if browser.trail else None
                at_root_p1 = (not browser.trail) and len(page_tokens) == 1
                at_active = bool(active_id and cur_id == active_id)
                parts = (["…"] if len(names) > 2 else []) + [
                    "…" + name[-10:] if len(name) > 11 else name for name in names[-2:]]
                is_multi_page = len(page_tokens) > 1 or bool(browser.next_token)
                page_suffix = f" · {len(page_tokens)}ページ目" if is_multi_page else ""
                if parts:
                    title = "マイドライブ / " + " / ".join(parts)
                title += page_suffix
                files_list = getattr(browser, "files", ()) or ()
                if not browser.folders and not files_list:
                    empty_msg = (
                        "このページに表示できる項目はありません"
                        if (len(page_tokens) > 1 or bool(browser.next_token) or getattr(browser, "excluded_only", False))
                        else "このフォルダは空です"
                    )
                    rows.append(empty_msg)
                    folder_actions.append(None)
                    f_tags.append(None)
                    f_icons.append(None)
                previous_ids = set(app.profile.get("previous_folder_ids", []))
                counts = Counter(folder.name for folder in browser.folders)
                for folder in browser.folders:
                    if folder.id == app.profile.get("production_root_id"):
                        ftag = ("同期先", "ok")
                    elif folder.id in previous_ids:
                        ftag = ("旧同期先", "warn")
                    else:
                        ftag = None
                    suffix = f"[{folder.id[-8:]}]  " if counts[folder.name] > 1 else ""
                    rows.append(f"{suffix}{folder.name}".strip())
                    folder_actions.append(("open", folder.id))
                    f_tags.append(ftag)
                    f_icons.append("folder")
                fcounts = Counter(f.name for f in files_list)
                for fobj in files_list:
                    fsuf = f"[{fobj.id[-8:]}] " if fcounts[fobj.name] > 1 else ""
                    kind_s = _drive_file_kind_label(getattr(fobj, "mime_type", ""), fobj.name, short=True)
                    size_s = _format_drive_size(getattr(fobj, "size", None))
                    right_txt = f"{kind_s} · {size_s}" if size_s != "情報なし" else kind_s
                    rows.append(f"{fsuf}{fobj.name}".strip())
                    folder_actions.append(("file-details", fobj.id))
                    f_tags.append((right_txt, "muted"))
                    f_icons.append("file")
                if len(page_tokens) > 1:
                    rows.append("前のページ")
                    folder_actions.append(("previous", None))
                    f_tags.append(("ページ戻", "muted"))
                    f_icons.append(None)
                if browser.next_token:
                    rows.append("次のページ")
                    folder_actions.append(("next", None))
                    f_tags.append(("続きあり", "info"))
                    f_icons.append(None)
                if browser.trail:
                    rows.append("このフォルダの詳細")
                    folder_actions.append(("details", None))
                    f_tags.append(("全文・ID", "info"))
                    f_icons.append(None)
                if app.root.name == "google-drive-sync-production" and browser.trail and not at_active:
                    is_prev = browser.trail[-1].id in previous_ids
                    label = "このフォルダに復帰する" if is_prev else "このフォルダを同期先にする"
                    rows.append(label)
                    folder_actions.append(("destination", None))
                    f_tags.append(("要確認", "warn"))
                    f_icons.append(None)
                if active_id and not at_active:
                    rows.append("現在の同期先を開く")
                    folder_actions.append(("open", active_id))
                    f_tags.append(("同期先へ", "ok"))
                    f_icons.append(None)
                rows.append("一覧を再取得")
                folder_actions.append(("refresh", None))
                f_tags.append(("更新", "muted"))
                f_icons.append(None)
                if not at_root_p1:
                    rows.append("マイドライブの先頭に戻る")
                    folder_actions.append(("root", None))
                    f_tags.append(("先頭", "muted"))
                    f_icons.append(None)
            elif modal_busy:
                rows.append("フォルダ・ファイル一覧を読み込み中です…")
                folder_actions.append(None)
                f_tags.append(None)
                f_icons.append(None)
                rows.append("一覧を再取得")
                folder_actions.append(("refresh", None))
                f_tags.append(("更新", "muted"))
                f_icons.append(None)
            else:
                title = "Google Drive  ·  ファイルブラウザ（取得不能）"
                rows.append("指定されたフォルダを取得できません（取得不能）")
                folder_actions.append(None)
                f_tags.append(("取得不能", "err"))
                f_icons.append(None)
                rows.append("一覧を再取得")
                folder_actions.append(("refresh", None))
                f_tags.append(("再試行", "info"))
                f_icons.append(None)
                if browser_target is not None:
                    rows.append("マイドライブの先頭に戻る")
                    folder_actions.append(("root", None))
                    f_tags.append(("先頭", "muted"))
                    f_icons.append(None)
            f_keys = [
                f"{a[0]}:{a[1]}" if a else None for a in folder_actions
            ]
            if folder_focus_id in f_keys and f_keys[f_keys.index(folder_focus_id)] is not None:
                focus = f_keys.index(folder_focus_id)
            else:
                first_act = next((fi for fi, fk in enumerate(f_keys) if fk is not None), 0)
                focus = first_act
                folder_focus_id = f_keys[focus] if focus < len(f_keys) else None
            lead_loc = loc_str if len(loc_str) <= 22 else ("…/" + loc_str[-18:])
            if browser is not None:
                files_cnt = len(getattr(browser, "files", ()) or ())
                lead_text = f"読み取り専用 · フォルダ{len(browser.folders)}件／ファイル{files_cnt}件 · {lead_loc}"
                lead_color = ACCENT
            elif modal_busy:
                lead_text = "読み取り専用 · フォルダ一覧を読み込み中…"
                lead_color = ACCENT
            else:
                lead_text = "読み取り専用 · 取得不能（再取得またはマイドライブへ）"
                lead_color = ERR
            view.update({
                "list_lead": lead_text,
                "list_lead_color": lead_color,
                "right_tags": f_tags,
                "row_icons": f_icons,
                "actionable": [a is not None for a in folder_actions],
            })
        elif page == "folder-details":
            title = "フォルダの詳細"
            scroll_buttons = []
            view.update({
                "layout": "scroll-text",
                "body_blocks": build_folder_details_blocks(browser, app.profile if app else {}),
                "buttons": [],
            })
        elif page == "file-details":
            title = "ファイルの詳細"
            scroll_buttons = []
            view.update({
                "layout": "scroll-text",
                "body_blocks": build_file_details_blocks(selected_file, browser),
                "buttons": [],
            })
        elif page == "destination-preview":
            returning = destination is not None and destination.returning
            title = "以前の同期先への復帰を確認" if returning else "同期先の変更を確認"
            dp_blocks, scroll_buttons = build_destination_preview_v3(destination)
            view.update({
                "layout": "scroll-text",
                "body_blocks": dp_blocks,
                "buttons": scroll_buttons,
            })
        elif page in ("history", "result-previous"):
            hv = build_history_v2_view(
                snap, app, focus_id=history_focus_id, focus_idx=focus,
                tabbed=(page == "history" and result_tabs),
            )
            history_rows_cache = hv["_hrows"]
            view.update(hv)
            title, rows, focus = hv["title"], hv["rows"], hv["focus"]
            if history_rows_cache and 0 <= focus < len(history_rows_cache):
                history_focus_id = history_rows_cache[focus]["id"]
        elif page == "result-scopes":
            if result_context == "past" and isinstance(result_past_entry, dict):
                r_obj = result_past_entry.get("run")
            else:
                res_cur_s = snap.get("execution_result") or resolve_execution_result(snap, app=app)
                r_obj = res_cur_s.get("run")
            sv = build_result_scopes_view(
                r_obj, folder_labels=folder_labels, context=result_context, focus_scope_id=result_scope_focus_id,
            )
            result_scope_entries = sv["_entries"]
            result_scope_ids = sv["_scope_ids"]
            view.update(sv)
            title, rows, focus = sv["title"], sv["rows"], sv["focus"]
            if 0 <= focus < len(result_scope_ids) and result_scope_ids[focus] is not None:
                result_scope_focus_id = result_scope_ids[focus]
        elif page == "result-detail":
            title = (_scope_display_name(selected_result_scope, folder_labels)
                     if isinstance(selected_result_scope, dict) else "範囲の結果詳細")
            scroll_buttons = []
            view.update({
                "layout": "scroll-text",
                "status_badge": "過去の結果" if result_context == "past" else "",
                "body_blocks": build_result_detail_blocks(selected_result_scope, context=result_context),
                "buttons": [],
            })
        elif page == "reason-detail":
            if result_context == "past" and isinstance(result_past_entry, dict):
                r_run = result_past_entry.get("run")
                r_desc = describe_run_record(
                    r_run, abnormal=bool(result_past_entry.get("abnormal")),
                    expected_dest=expected_destination_id(app) if app is not None else None,
                    counts_known=result_past_entry.get("counts_known"),
                    unconfirmed=(r_run is None),
                )
            else:
                r_desc = snap.get("execution_result") or resolve_execution_result(snap, app=app)
                r_run = r_desc.get("run")
            reason_run, reason_desc = r_run, r_desc
            title = ("結果詳細" if (result_context == "past" and r_desc["key"] not in ("stopped", "failed", "abnormal_ended", "unconfirmed"))
                     else "原因詳細")
            rd_ctx = "past" if result_context == "past" else ("browse" if result_tabs else "current")
            rd_blocks, scroll_buttons = build_reason_detail_blocks(
                r_run, r_desc, app, snap, context=rd_ctx,
                allow_fn=(lambda op: allow_op(op, snap)),
            )
            reason_buttons = scroll_buttons
            view.update({
                "layout": "scroll-text",
                "status_badge": "過去の結果" if result_context == "past" else "",
                "body_blocks": rd_blocks,
                "buttons": scroll_buttons,
            })
        elif page == "tech-detail":
            if result_context == "past" and isinstance(result_past_entry, dict):
                t_run = result_past_entry.get("run")
                t_desc = describe_run_record(
                    t_run, abnormal=bool(result_past_entry.get("abnormal")),
                    expected_dest=expected_destination_id(app) if app is not None else None,
                    counts_known=result_past_entry.get("counts_known"),
                    unconfirmed=(t_run is None),
                )
            else:
                t_desc = snap.get("execution_result") or resolve_execution_result(snap, app=app)
                t_run = t_desc.get("run")
            t_scope = tech_scope_entry
            if t_scope is None and isinstance(t_run, dict):
                t_scope = next(
                    (e for e in (t_run.get("scopes") or ()) if classify_scope_outcome(e) in ("stopped", "failed")),
                    None,
                )
            title = "技術詳細"
            scroll_buttons = []
            view.update({
                "layout": "scroll-text",
                "status_badge": "過去の結果" if result_context == "past" else "",
                "body_blocks": build_tech_detail_blocks(t_run, t_scope, t_desc, snap, context=result_context),
                "buttons": [],
            })
        else:
            title = "同期結果"
            if app:
                past_run = result_past_entry.get("run") if (result_context == "past" and isinstance(result_past_entry, dict)) else None
                ck_ov = result_past_entry.get("counts_known") if (result_context == "past" and isinstance(result_past_entry, dict)) else None
                ab_ov = bool(result_past_entry.get("abnormal")) if (result_context == "past" and isinstance(result_past_entry, dict)) else False
                eff_ctx = "past" if result_context == "past" else ("browse" if result_tabs else "current")
                rv = build_result_v2_view(
                    snap, app, context=eff_ctx, past_run=past_run,
                    focus_key=result_focus_key, prev_bot_key=result_bot_key,
                    counts_known_override=ck_ov, abnormal_override=ab_ov,
                    can_exit=(auto_sync_result and eff_ctx == "current" and not sync_busy and not modal_busy),
                )
                result_focus_key = rv["_eff_focus_key"]
                if result_focus_key in rv["_valid_bot"]:
                    result_bot_key = result_focus_key
                view.update(rv)
                title = rv["title"]
                rows = rv["rows"]
                focus = rv["focus"]
            else:
                rows, result_actions = ["設定ファイルを確認してください"], [None]
        if page != "home":
            if view.get("layout") in ("scroll-text", "confirm-v3"):
                s_btns = view.get("buttons") or []
                hint = status or (f"同期中  {sync_progress}" if sync_busy else "")
                hint_level = status_hint_level if status else None
                has_hint = bool(hint)
                btn_h = (len(s_btns) * 36 + 6) if s_btns else 0
                avail_bottom = (HINT_TOP - 6) if has_hint else (FOOTER_TOP - 6)
                body_h = max(84, avail_bottom - (BODY_TOP - 4) - btn_h)
                raw_wrap = getattr(screen, "wrap", None)
                if isinstance(screen, Screen) or (
                    callable(raw_wrap) and not getattr(type(raw_wrap), "__module__", "").startswith("unittest.mock")
                ):
                    wrap_fn = raw_wrap
                else:
                    wrap_fn = lambda txt, mw, sz=16, m=False: wrap_text(txt, max(20, mw // max(8, sz // 2)))
                visual = layout_scroll_lines(wrap_fn, view.get("body_blocks", ()), WIDTH - 72)
                vis_lines = max(1, (body_h - 14) // 22)
                scroll_max = max(0, len(visual) - vis_lines)
                body_scroll = max(0, min(body_scroll, scroll_max))
                en_idxs = [bi for bi, bb in enumerate(s_btns) if bb.get("enabled", True)]
                en_keys = tuple(s_btns[bi]["key"] for bi in en_idxs)
                same_page = (scroll_btn_page == page)
                keys_changed = same_page and (en_keys != scroll_btn_keys)
                if en_idxs:
                    if same_page and scroll_btn_id in en_keys:
                        focus = next(bi for bi in en_idxs if s_btns[bi]["key"] == scroll_btn_id)
                        if keys_changed:
                            arm_release("accept")
                    else:
                        if same_page and scroll_btn_id is not None:
                            arm_release("accept")
                        if page == "confirm" and "back" in en_keys and ("start" not in en_keys or same_page):
                            focus = next(bi for bi in en_idxs if s_btns[bi]["key"] == "back")
                        elif page == "confirm" and "start" in en_keys:
                            focus = next(bi for bi in en_idxs if s_btns[bi]["key"] == "start")
                        else:
                            focus = en_idxs[0]
                    scroll_btn_id = s_btns[focus]["key"]
                    for bi, bb in enumerate(s_btns):
                        bb["focused"] = (bi == focus and bb.get("enabled", True))
                    dirs = []
                    if len(en_idxs) > 1 and focus in en_idxs:
                        ud = _edge_dir_guide(en_idxs.index(focus), len(en_idxs), "↑", "↓")
                        if ud:
                            dirs.append(f"{ud} 選択")
                    if scroll_max > 0:
                        lr = _edge_dir_guide(body_scroll, scroll_max + 1, "←", "→")
                        if lr:
                            dirs.append(f"{lr} 本文")
                    s_ctrl = ("   ".join(dirs), "A 決定   B 戻る")
                else:
                    if same_page and scroll_btn_id is not None:
                        arm_release("accept")
                    scroll_btn_id = None
                    focus = 0
                    for bb in s_btns:
                        bb["focused"] = False
                    ud = _edge_dir_guide(body_scroll, scroll_max + 1, "↑", "↓") if scroll_max > 0 else ""
                    s_ctrl = (f"{ud} スクロール" if ud else "", "B 戻る")
                if page == "result-detail" and isinstance(selected_result_scope, dict):
                    s_ctrl = (s_ctrl[0], "X 技術詳細   B 戻る")
                elif page == "confirm":
                    has_act = any(b["key"] == "targets" and b.get("enabled", True) for b in s_btns)
                    s_ctrl = (s_ctrl[0], "A 決定   X 対象詳細   B 戻る" if has_act else "A 決定   B 戻る")
                scroll_btn_page = page
                scroll_btn_keys = en_keys
                btn_rows = [f"→ {bb['label']}" for bb in s_btns]
                body_rows = [v[0] for v in visual if v[0]]
                rows = (btn_rows + body_rows) if s_btns else (body_rows or [title])
                view.update({
                    "scroll": body_scroll,
                    "controls": s_ctrl,
                    "actionable": [bb.get("enabled", True) for bb in s_btns],
                    "rows": rows,
                    "focus": focus,
                    "_scroll_max": scroll_max,
                    "_en_idxs": en_idxs,
                })
            elif rows and focus >= len(rows):
                focus = len(rows) - 1
            hint = status or (f"同期中  {sync_progress}" if sync_busy else "")
            hint_level = status_hint_level if status else None
            if page == "folder-browser":
                act_fb = folder_actions[focus] if 0 <= focus < len(folder_actions) else None
                fb_back = "B 親へ" if (browser and browser.trail) else "B 戻る"
                if act_fb is None:
                    fb_right = fb_back
                elif act_fb[0] == "open":
                    fb_right = f"A 開く   {fb_back}"
                elif act_fb[0] == "file-details":
                    fb_right = f"A 詳細   {fb_back}"
                else:
                    fb_right = f"A 決定   {fb_back}"
                fb_act_cnt = sum(1 for a in folder_actions if a is not None)
                view["controls"] = ("↑↓ 選択" if fb_act_cnt > 1 else "", fb_right)
                if not hint and act_fb is not None:
                    kind, entry_id = act_fb
                    if kind == "open":
                        hint = "選択中のフォルダID末尾  " + entry_id[-12:]
                        hint_level = "info"
                    elif kind == "file-details":
                        hint = "読み取り専用ファイル · ID末尾 " + entry_id[-12:]
                        hint_level = "muted"
            if page == "result" and hint_level == "ok":
                hint, hint_level = "", None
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
            is_sdl_quit = (event.kind == 0x100)
            value = "back" if is_sdl_quit else command(event)
            if value is not None:
                had_input = True
            if not is_sdl_quit and value in await_release and pressed_raw.get(value):
                continue
            if is_sdl_quit and (sync_busy or confirming_result):
                status = "同期完了までアプリを終了できません"
                status_hint_level = "warn"
                arm_release("back")
                break
            if value in ("up", "down", "left", "right") and page == "home":
                status = ""
                next_id, next_bot = move_home_focus(
                    home_focus_id, value, view["_rows_2d"], home_bottom_id,
                )
                if next_id is not None:
                    home_focus_id, home_bottom_id = next_id, next_bot
                continue
            if value in ("tab_prev", "tab_next"):
                if page == "result" and result_tabs and value == "tab_next":
                    page, focus = "history", 0
                    arm_release("tab_prev", "tab_next")
                    break
                if page == "history" and result_tabs and value == "tab_prev":
                    result_context = "current"
                    page, focus = "result", 0
                    arm_release("tab_prev", "tab_next")
                    break
                if page == "scopes" and value == "tab_next":
                    page, focus = "scope-all-types", 0
                    arm_release("tab_prev", "tab_next")
                    break
                if page == "scope-all-types" and value == "tab_prev":
                    page, focus = "scopes", 0
                    arm_release("tab_prev", "tab_next")
                    break
                continue
            if value in ("up", "down"):
                if page == "prefs" and prefs_keys:
                    pos = prefs_keys.index(prefs_focus_id) if prefs_focus_id in prefs_keys else 0
                    nxt = max(0, pos - 1) if value == "up" else min(len(prefs_keys) - 1, pos + 1)
                    focus = nxt
                    prefs_focus_id = prefs_keys[focus]
                elif page == "gdrive-menu" and gdrive_keys:
                    pos = gdrive_keys.index(gdrive_focus_id) if gdrive_focus_id in gdrive_keys else 0
                    nxt = max(0, pos - 1) if value == "up" else min(len(gdrive_keys) - 1, pos + 1)
                    focus = nxt
                    gdrive_focus_id = gdrive_keys[focus]
                elif page == "scopes":
                    if scope_pane == "left" and systems:
                        pos = systems.index(scope_sys_id) if scope_sys_id in systems else 0
                        nxt = max(0, pos - 1) if value == "up" else min(len(systems) - 1, pos + 1)
                        if nxt != pos:
                            scope_sys_id = systems[nxt]
                            scope_right_id = None
                    elif scope_pane == "right" and scope_right_items:
                        r_ids = [it["id"] for it in scope_right_items]
                        pos = r_ids.index(scope_right_id) if scope_right_id in r_ids else 0
                        nxt = max(0, pos - 1) if value == "up" else min(len(r_ids) - 1, pos + 1)
                        scope_right_id = r_ids[nxt]
                elif page == "scope-all-types" and all_cat_keys:
                    pos = all_cat_keys.index(all_type_id) if all_type_id in all_cat_keys else 0
                    nxt = max(0, pos - 1) if value == "up" else min(len(all_cat_keys) - 1, pos + 1)
                    focus = nxt
                    all_type_id = all_cat_keys[focus]
                elif page == "sync-folders-all" and sf_focus_keys:
                    pos = sf_focus_keys.index(sf_all_key) if sf_all_key in sf_focus_keys else 0
                    nxt = max(0, pos - 1) if value == "up" else min(len(sf_focus_keys) - 1, pos + 1)
                    focus = nxt
                    sf_all_key = sf_focus_keys[focus]
                elif page == "sync-folders-group" and sf_group_ids:
                    pos = sf_group_ids.index(sf_scope_id) if sf_scope_id in sf_group_ids else 0
                    nxt = max(0, pos - 1) if value == "up" else min(len(sf_group_ids) - 1, pos + 1)
                    focus = nxt
                    sf_scope_id = sf_group_ids[focus]
                elif page == "folder-browser" and folder_actions:
                    act_fb = [fi for fi, fa in enumerate(folder_actions) if fa is not None]
                    if act_fb:
                        pos = act_fb.index(focus) if focus in act_fb else 0
                        nxt = max(0, pos - 1) if value == "up" else min(len(act_fb) - 1, pos + 1)
                        focus = act_fb[nxt]
                        fa = folder_actions[focus]
                        folder_focus_id = f"{fa[0]}:{fa[1]}" if fa else None
                elif view.get("layout") in ("scroll-text", "confirm-v3"):
                    en_idxs = view.get("_en_idxs", [])
                    if en_idxs:
                        pos = en_idxs.index(focus) if focus in en_idxs else 0
                        nxt = max(0, pos - 1) if value == "up" else min(len(en_idxs) - 1, pos + 1)
                        focus = en_idxs[nxt]
                        s_btns_now = view.get("buttons") or []
                        if 0 <= focus < len(s_btns_now):
                            scroll_btn_id = s_btns_now[focus]["key"]
                    else:
                        smax = int(view.get("_scroll_max", 0))
                        body_scroll = max(0, min(smax, body_scroll + (1 if value == "down" else -1)))
                elif page == "result":
                    valid_bot = view.get("_valid_bot", [])
                    if value == "up" and result_focus_key != "primary":
                        result_focus_key = "primary"
                    elif value == "down" and result_focus_key == "primary" and valid_bot:
                        result_focus_key = result_bot_key if result_bot_key in valid_bot else valid_bot[0]
                elif page in ("history", "result-previous"):
                    act_h = [hi for hi, hr in enumerate(history_rows_cache) if hr.get("actionable", True)]
                    if act_h:
                        pos = act_h.index(focus) if focus in act_h else 0
                        nxt = max(0, pos - 1) if value == "up" else min(len(act_h) - 1, pos + 1)
                        focus = act_h[nxt]
                        history_focus_id = history_rows_cache[focus]["id"]
                elif page == "result-scopes":
                    act_s = [si for si, se in enumerate(result_scope_entries) if se is not None]
                    if act_s:
                        pos = act_s.index(focus) if focus in act_s else 0
                        nxt = max(0, pos - 1) if value == "up" else min(len(act_s) - 1, pos + 1)
                        focus = act_s[nxt]
                        if 0 <= focus < len(result_scope_ids) and result_scope_ids[focus] is not None:
                            result_scope_focus_id = result_scope_ids[focus]
                elif page == "sync-progress":
                    act_sp = [si for si, sa in enumerate(result_actions) if sa is not None]
                    if act_sp:
                        pos = act_sp.index(focus) if focus in act_sp else 0
                        nxt = max(0, pos - 1) if value == "up" else min(len(act_sp) - 1, pos + 1)
                        focus = act_sp[nxt]
                elif rows:
                    focus = max(0, min(len(rows) - 1, focus + (1 if value == "down" else -1)))
            elif value in ("left", "right"):
                if view.get("layout") == "scroll-text" and view.get("_en_idxs"):
                    smax = int(view.get("_scroll_max", 0))
                    body_scroll = max(0, min(smax, body_scroll + (1 if value == "right" else -1)))
                elif page == "result":
                    valid_bot = view.get("_valid_bot", [])
                    if result_focus_key in valid_bot and len(valid_bot) >= 2:
                        ci = valid_bot.index(result_focus_key)
                        nxt = max(0, ci - 1) if value == "left" else min(len(valid_bot) - 1, ci + 1)
                        result_focus_key = valid_bot[nxt]
                        result_bot_key = result_focus_key
                elif page == "scopes":
                    if value == "right" and scope_pane == "left" and scope_right_items:
                        scope_pane = "right"
                        if scope_right_id not in [it["id"] for it in scope_right_items]:
                            scope_right_id = scope_right_items[0]["id"]
                    elif value == "left" and scope_pane == "right":
                        scope_pane = "left"
            elif value == "details" and page == "confirm" and app:
                fresh_snap = refresh_snapshot()
                allow_err_now = allow_op("sync", fresh_snap)
                _, fresh_btns, cur_guard = build_confirm_v2_view(
                    fresh_snap, app, folder_labels=folder_labels, allow_err=allow_err_now,
                )
                if (not any(b["key"] == "targets" and b.get("enabled", True) for b in fresh_btns)
                        or (confirm_guard_key is not None and cur_guard != confirm_guard_key)):
                    confirm_guard_key = cur_guard
                    scroll_btn_id = "back"
                    focus = 2
                    status = "状態または対象設定が変化したため再確認してください"
                    status_hint_level = "warn"
                    arm_release("details", "accept")
                    break
                page, focus = enter("confirm-targets")
                arm_release("details")
                break
            elif value == "details" and page == "result-detail" and isinstance(selected_result_scope, dict):
                tech_scope_entry = selected_result_scope
                page, focus = enter("tech-detail")
                arm_release("details")
                break
            elif value == "details" and app:
                if page == "prefs":
                    page, focus = enter("app-info")
                    break
                if page == "scopes" and systems:
                    system = scope_sys_id or systems[0]
                    if scope_pane == "left":
                        sys_idxs = [idx for vals in groups[system].values() for idx in vals]
                        if not sys_idxs:
                            status = next(iter(unsupported.get(system, {}).values()), "設定済みの範囲はありません")
                        else:
                            page, focus = enter("scope-details")
                    elif scope_right_items:
                        rit = next((it for it in scope_right_items if it["id"] == scope_right_id), scope_right_items[0])
                        if rit.get("kind") == "cat":
                            c_idxs = rit.get("indices", [])
                            if not c_idxs:
                                status = rit.get("reason") or "未対応の範囲です"
                            elif len(c_idxs) == 1:
                                scope_path = c_idxs[0]
                                page, focus = enter("scope-path")
                            else:
                                category = rit["id"]
                                page, focus = enter("scope-items")
                        elif rit["id"] == "__details__":
                            page, focus = enter("scope-details")
                        elif rit["id"] == "__active__":
                            page, focus = enter("scope-active")
                    break
                if page == "scope-items" and focus < len(indices):
                    scope_path = indices[focus]
                    page, focus = enter("scope-path")
                    break
            elif value == "back":
                if page == "home":
                    if sync_busy or confirming_result:
                        status = "同期完了までアプリを終了できません"
                        arm_release("back")
                        break
                    return
                if page == "sync-progress" and (sync_busy or confirming_result) and not navigation:
                    if confirming_result:
                        status = "結果を照合しています。完了までお待ちください"
                        arm_release("back")
                        break
                    home_focus_id = "home.primary"
                    page, focus = "home", 0
                    snap_dirty = True
                    arm_release("back")
                    break
                if page == "result" and (auto_sync_result or not navigation):
                    auto_sync_result = False
                    result_tabs = False
                    navigation.clear()
                    home_focus_id = "home.primary"
                    page, focus = "home", 0
                    snap_dirty = True
                    arm_release("back")
                    break
                if page == "folder-browser" and browser and browser.trail:
                    if allow_op("drive_browse"):
                        browser = None
                        selected_file = None
                        page, focus = pop_nav()
                        arm_release("back")
                        break
                    parent = browser.trail[-2].id if len(browser.trail) > 1 else None
                    folder_focus_id = None
                    open_folder(parent, (None,), browser.identity)
                    arm_release("back")
                    break
                if page == "apply-result":
                    apply_result_info = None
                    navigation.clear()
                    home_focus_id = "home.primary"
                    page, focus = "home", 0
                    snap_dirty = True
                    arm_release("back")
                    break
                if page == "confirm":
                    confirm_guard_key = None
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
                    confirm_guard_key = None
                    page, focus = enter("confirm")
                    arm_release("accept")
                    break
                if target_page == "result":
                    result_context = "current"
                    result_past_entry = None
                    result_tabs = True
                    auto_sync_result = False
                    result_focus_key = "primary"
                    result_bot_key = "scopes"
                    result_scope_focus_id = None
                if target_page == "scopes":
                    scope_pane = "left"
                    scope_sys_id = systems[0] if systems else None
                    scope_right_id = None
                    all_type_id = None
                if target_page == "prefs":
                    prefs_focus_id = "scopes"
                if target_page == "folder-browser":
                    browser, browser_target, selected_file, page_tokens = None, None, None, (None,)
                    folder_focus_id = None
                    page, focus = enter("folder-browser")
                    open_folder(_initial_browser_target(app), (None,), None)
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
                def jump_to_target(dest_page):
                    nonlocal page, focus, status, home_return_id, confirm_guard_key
                    nonlocal storage, connection_rows, modal_busy, browser, page_tokens, current_receipts
                    fresh_snap = refresh_snapshot()
                    op_needed = {
                        "receive": "receive_list",
                        "account": "account_enter",
                        "folder-browser": "drive_browse",
                        "connection": "diag",
                        "confirm": "sync",
                    }.get(dest_page)
                    if op_needed:
                        err_msg = allow_op(op_needed, fresh_snap)
                        if err_msg:
                            status = err_msg
                            arm_release("accept")
                            return False
                    if dest_page == "confirm":
                        home_return_id = "home.primary"
                        confirm_guard_key = None
                        page, focus = enter("confirm")
                    elif dest_page == "storage":
                        storage = storage_rows()
                        page, focus = enter("storage")
                    elif dest_page == "connection":
                        connection_rows = ["確認中…"]
                        page, focus = enter("connection")
                        modal_busy, status = True, "接続確認中…"
                        work(check_connection, "ローカル試験の設定を確認しました" if app.lab is not None
                             else "Google Drive に接続できました")
                    elif dest_page == "folder-browser":
                        browser, browser_target, selected_file, page_tokens = None, None, None, (None,)
                        folder_focus_id = None
                        page, focus = enter("folder-browser")
                        open_folder(_initial_browser_target(app), (None,), None)
                    elif dest_page == "scopes":
                        scope_pane = "left"
                        scope_sys_id = systems[0] if systems else None
                        scope_right_id = None
                        all_type_id = None
                        page, focus = enter("scopes")
                    elif dest_page == "prefs":
                        prefs_focus_id = "scopes"
                        page, focus = enter("prefs")
                    elif dest_page == "gdrive-menu":
                        gdrive_focus_id = "browser"
                        page, focus = enter("gdrive-menu")
                    elif dest_page == "receive":
                        current_receipts = list(fresh_snap["receipts"]["items"])
                        page, focus = enter("receive")
                    else:
                        page, focus = enter(dest_page)
                    arm_release("accept")
                    return True

                if page == "apply-result":
                    apply_result_info = None
                    navigation.clear()
                    home_focus_id = "home.primary"
                    page, focus = "home", 0
                    snap_dirty = True
                    arm_release("accept")
                    break
                if page == "status-detail":
                    if 0 <= focus < len(scroll_buttons) and scroll_buttons[focus].get("enabled", True):
                        disp_key = scroll_buttons[focus]["key"]
                        if scroll_btn_id is not None and disp_key != scroll_btn_id:
                            status = "状態が変化したため操作先を更新しました"
                            status_hint_level = "warn"
                            arm_release("accept")
                            break
                        fresh_snap = refresh_snapshot()
                        _, fresh_btns = build_status_detail_blocks(fresh_snap, app=app, init_error=init_error)
                        fresh_enabled = [b["key"] for b in fresh_btns if b.get("enabled", True)]
                        if disp_key not in fresh_enabled:
                            scroll_buttons = fresh_btns
                            scroll_btn_id = fresh_enabled[0] if fresh_enabled else None
                            status = "状態が変化したため操作先を更新しました"
                            status_hint_level = "warn"
                            snap_dirty = True
                            arm_release("accept")
                            break
                        jump_to_target(disp_key)
                    arm_release("accept")
                    break
                if page == "reason-detail":
                    if 0 <= focus < len(scroll_buttons) and scroll_buttons[focus].get("enabled", True):
                        bkey = scroll_buttons[focus]["key"]
                        if scroll_btn_id is not None and bkey != scroll_btn_id:
                            status = "状態が変化したため操作先を更新しました"
                            status_hint_level = "warn"
                            arm_release("accept")
                            break
                        if bkey == "tech-detail":
                            tech_scope_entry = None
                            page, focus = enter("tech-detail")
                            arm_release("accept")
                        elif result_context == "current":
                            fresh_snap = refresh_snapshot()
                            f_desc = fresh_snap.get("execution_result") or resolve_execution_result(fresh_snap, app=app)
                            f_run = f_desc.get("run")
                            rd_ctx = "browse" if result_tabs else "current"
                            _, fresh_btns = build_reason_detail_blocks(
                                f_run, f_desc, app, fresh_snap, context=rd_ctx,
                                allow_fn=(lambda op: allow_op(op, fresh_snap)),
                            )
                            fresh_enabled = [b["key"] for b in fresh_btns if b.get("enabled", True)]
                            if bkey not in fresh_enabled:
                                scroll_buttons = fresh_btns
                                scroll_btn_id = fresh_enabled[0] if fresh_enabled else None
                                status = "状態が変化したため操作先を更新しました"
                                status_hint_level = "warn"
                                snap_dirty = True
                                arm_release("accept")
                                break
                            jump_to_target(bkey)
                        else:
                            arm_release("accept")
                    break
                if page == "scopes":
                    if snap["profile_consistency"]["status"] != "consistent":
                        status = snap["profile_consistency"]["reason"] or "設定ファイルを確認できません"
                    elif scope_pane == "left":
                        if scope_right_items:
                            scope_pane = "right"
                            if scope_right_id not in [it["id"] for it in scope_right_items]:
                                scope_right_id = scope_right_items[0]["id"]
                    elif scope_right_items:
                        system = scope_sys_id or systems[0]
                        rit = next((it for it in scope_right_items if it["id"] == scope_right_id), scope_right_items[0])
                        rkind, rid = rit.get("kind"), rit.get("id")
                        if rid == "__active__":
                            page, focus = enter("scope-active")
                        elif rid == "__details__":
                            page, focus = enter("scope-details")
                        elif rid in ("__bulk_on__", "__bulk_off__"):
                            sys_targets = tuple(rit.get("indices", ()))
                            if not sys_targets:
                                status = "変更可能な同期対象がありません"
                            else:
                                err_msg = allow_op("scope_edit")
                                if err_msg:
                                    status = err_msg
                                else:
                                    bulk_mode = "system"
                                    bulk_sys = system
                                    bulk_enable = (rid == "__bulk_on__")
                                    bulk_targets_snap = sys_targets
                                    bulk_guard_sig = (
                                        expected_destination_id(app),
                                        tuple((i, app.scopes[i]["id"], bool(app.scopes[i].get("enabled"))) for i in sys_targets),
                                    )
                                    page, focus = enter("scope-bulk-confirm")
                        elif rkind == "cat":
                            cat_idxs = rit.get("indices", [])
                            if not cat_idxs:
                                status = rit.get("reason") or "未対応の範囲は有効化できません"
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
                                category = rid
                                page, focus = enter("scope-items")
                    arm_release("accept")
                    break
                if page == "scope-all-types" and all_cat_keys:
                    sel_k = all_cat_keys[focus]
                    if sel_k == "__active__":
                        page, focus = enter("scope-active")
                    else:
                        bulk_category = sel_k
                        bulk_targets = tuple(idx for sys_key in groups for idx in groups[sys_key].get(bulk_category, []))
                        if not bulk_targets:
                            status = "未対応の範囲は有効化できません"
                        else:
                            err_msg = allow_op("scope_edit")
                            if err_msg:
                                status = err_msg
                            else:
                                bulk_mode = "all_types"
                                bulk_sys = None
                                bulk_enable = None
                                bulk_targets_snap = bulk_targets
                                bulk_guard_sig = (
                                    expected_destination_id(app),
                                    tuple((i, app.scopes[i]["id"], bool(app.scopes[i].get("enabled"))) for i in bulk_targets),
                                )
                                page, focus = enter("scope-bulk-confirm")
                    arm_release("accept")
                    break
                if page == "scope-bulk-confirm":
                    if 0 <= focus < len(scroll_buttons) and scroll_buttons[focus].get("enabled", True):
                        bkey = scroll_buttons[focus]["key"]
                        if bkey in ("on", "off", "confirm"):
                            err_msg = allow_op("scope_edit")
                            if err_msg:
                                status = err_msg
                                page, focus = pop_nav() if navigation else ("scope-all-types", 0)
                                arm_release("accept")
                                break
                            if bulk_mode == "all_types":
                                fresh_targets = tuple(idx for sys_key in groups for idx in groups[sys_key].get(bulk_category, []))
                                target_en = (bkey == "on")
                            elif bulk_mode == "system":
                                fresh_targets = tuple(idx for vals in groups.get(bulk_sys, {}).values() for idx in vals)
                                target_en = bool(bulk_enable)
                            else:
                                fresh_targets = tuple(groups.get(bulk_sys, {}).get(bulk_category, []))
                                target_en = bool(bulk_enable)
                            fresh_sig = (
                                expected_destination_id(app),
                                tuple((i, app.scopes[i]["id"], bool(app.scopes[i].get("enabled"))) for i in fresh_targets),
                            )
                            if (bulk_guard_sig is not None and fresh_sig != bulk_guard_sig) or not fresh_targets:
                                bulk_targets_snap = fresh_targets
                                bulk_guard_sig = fresh_sig
                                scroll_btn_id = "back"
                                focus = 0
                                status = "状態または対象設定が変化したため再確認してください"
                                status_hint_level = "warn"
                                arm_release("accept")
                                break
                            try:
                                app.set_scopes_enabled(list(fresh_targets), target_en)
                                snap_dirty = True
                                status = f"{len(fresh_targets)} 件を {'ON' if target_en else 'OFF'} にしました"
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
                    has_bulk = bool(sys_indices) and not (system == "other" and len(sys_indices) == 1)
                    if has_bulk and focus in (len(available), len(available) + 1):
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
                            cat_targets = tuple(indices)
                            bulk_mode = "category"
                            bulk_sys = system
                            bulk_category = category
                            bulk_enable = (focus == len(indices))
                            bulk_targets_snap = cat_targets
                            bulk_guard_sig = (
                                expected_destination_id(app),
                                tuple((i, app.scopes[i]["id"], bool(app.scopes[i].get("enabled"))) for i in cat_targets),
                            )
                            page, focus = enter("scope-bulk-confirm")
                    arm_release("accept")
                    break
                if page == "scope-details":
                    scope_path = indices[focus]
                    page, focus = enter("scope-path")
                    arm_release("accept")
                    break
                if page == "result":
                    if result_focus_key == "scopes":
                        result_scope_focus_id = None
                        page, focus = enter("result-scopes")
                    elif result_focus_key == "history":
                        history_focus_id = None
                        page, focus = enter("history")
                    elif result_focus_key == "primary":
                        pact = view.get("_primary_action")
                        if pact == "exit":
                            if sync_busy or modal_busy or confirming_result:
                                status = "同期完了までアプリを終了できません"
                                status_hint_level = "warn"
                                arm_release("accept")
                                break
                            fresh_snap = refresh_snapshot()
                            fresh_res = fresh_snap.get("execution_result") or resolve_execution_result(fresh_snap, app=app)
                            if (fresh_snap["activity"]["self_state"] == "idle"
                                    and fresh_snap["profile_consistency"]["status"] == "consistent"
                                    and fresh_res["key"] in ("synced", "unchanged")):
                                return
                            status = "状態が変化したため操作先を更新しました"
                            status_hint_level = "warn"
                            snap_dirty = True
                            arm_release("accept")
                            break
                        elif pact == "reason":
                            page, focus = enter("reason-detail")
                        elif pact == "receive":
                            if result_tabs or result_context == "past":
                                status = "閲覧中は反映操作を開始できません"
                                arm_release("accept")
                                break
                            jump_to_target("receive")
                            break
                        elif pact == "status":
                            page, focus = enter("status-detail")
                        elif pact == "back":
                            page, focus = pop_nav()
                        else:
                            auto_sync_result = False
                            result_tabs = False
                            navigation.clear()
                            home_focus_id = "home.primary"
                            page, focus = "home", 0
                            snap_dirty = True
                    arm_release("accept")
                    break
                if page in ("history", "result-previous"):
                    if 0 <= focus < len(history_rows_cache) and history_rows_cache[focus].get("actionable"):
                        sel_h = history_rows_cache[focus]
                        history_focus_id = sel_h["id"]
                        page, focus = enter("result")
                        result_context = "past"
                        result_tabs = False
                        auto_sync_result = False
                        result_past_entry = sel_h
                        result_focus_key = "primary"
                        result_bot_key = "scopes"
                        result_scope_focus_id = None
                    arm_release("accept")
                    break
                if page == "result-scopes":
                    if 0 <= focus < len(result_scope_entries) and result_scope_entries[focus] is not None:
                        result_scope_focus_id = result_scope_ids[focus]
                        selected_result_scope = result_scope_entries[focus]
                        page, focus = enter("result-detail")
                    arm_release("accept")
                    break
                if page == "sync-progress" and result_actions:
                    action = result_actions[focus]
                    if action is not None:
                        kind, payload = action
                        if kind == "detail":
                            selected_result_scope = payload
                            page, focus = enter("result-detail")
                        arm_release("accept")
                        break
                if page == "confirm":
                    if 0 <= focus < len(scroll_buttons) and scroll_buttons[focus].get("enabled", True):
                        bkey = scroll_buttons[focus]["key"]
                        if scroll_btn_id is not None and bkey != scroll_btn_id:
                            status = "状態が変化したため操作先を更新しました"
                            status_hint_level = "warn"
                            arm_release("accept")
                            break
                        if bkey == "targets":
                            fresh_snap = refresh_snapshot()
                            allow_err_now = allow_op("sync", fresh_snap)
                            _, fresh_btns, cur_guard = build_confirm_v2_view(
                                fresh_snap, app, folder_labels=folder_labels, allow_err=allow_err_now,
                            )
                            if (not any(b["key"] == "targets" and b.get("enabled", True) for b in fresh_btns)
                                    or (confirm_guard_key is not None and cur_guard != confirm_guard_key)):
                                confirm_guard_key = cur_guard
                                scroll_btn_id = "back"
                                focus = 2
                                status = "状態または対象設定が変化したため再確認してください"
                                status_hint_level = "warn"
                                arm_release("accept")
                                break
                            page, focus = enter("confirm-targets")
                            arm_release("accept")
                            break
                        if bkey == "back":
                            confirm_guard_key = None
                            page, focus = pop_nav()
                            arm_release("accept")
                            break
                        if bkey == "start":
                            fresh_snap = refresh_snapshot()
                            err_msg = allow_op("sync", fresh_snap)
                            _, _, cur_guard = build_confirm_v2_view(
                                fresh_snap, app, folder_labels=folder_labels, allow_err=err_msg,
                            )
                            if err_msg or (confirm_guard_key is not None and cur_guard != confirm_guard_key):
                                confirm_guard_key = cur_guard
                                scroll_btn_id = "back"
                                focus = 2
                                status = err_msg or "同期先または有効対象が変化したため開始を停止しました"
                                status_hint_level = "err" if err_msg else "warn"
                                arm_release("accept")
                                break
                            confirm_guard_key = None
                            start_sync()
                            auto_sync_flow = True
                            auto_sync_result = False
                            result_tabs = False
                            page, focus = "sync-progress", 0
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
                        status = "受信データの状態が変わったため確認し直してください"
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
                            status = "受信データが変更または削除されたため再確認へ戻りました"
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
                        apply_pending_verify = {
                            "scope_id": scope["id"],
                            "scope_label": scope.get("label", scope["id"]),
                            "games": tuple(games),
                        }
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
                if page == "prefs" and prefs_keys:
                    pkey = prefs_keys[focus]
                    prefs_focus_id = pkey
                    if pkey == "scopes":
                        scope_pane = "left"
                        scope_sys_id = systems[0] if systems else None
                        scope_right_id = None
                        all_type_id = None
                        page, focus = enter("scopes")
                    elif pkey == "folders":
                        sf_all_key = None
                        page, focus = enter("sync-folders-all")
                    elif pkey == "gdrive":
                        gdrive_focus_id = "browser"
                        page, focus = enter("gdrive-menu")
                    elif pkey == "storage":
                        storage = storage_rows()
                        page, focus = enter("storage")
                    else:
                        page, focus = enter("app-info")
                    arm_release("accept")
                    break
                if page == "sync-folders-all" and sf_targets:
                    if 0 <= focus < len(sf_targets):
                        sf_group_mode, sf_group_key, sf_group_label = sf_targets[focus]
                        sf_all_key = sf_focus_keys[focus]
                        sf_scope_id = None
                        page, focus = enter("sync-folders-group")
                    arm_release("accept")
                    break
                if page == "sync-folders-group" and sf_group_items:
                    if 0 <= focus < len(sf_group_items):
                        sf_selected_item = sf_group_items[focus]
                        sf_scope_id = sf_selected_item["scope_id"]
                        page, focus = enter("sync-folder-detail")
                    arm_release("accept")
                    break
                if page == "gdrive-menu" and gdrive_keys:
                    gkey = gdrive_keys[focus]
                    gdrive_focus_id = gkey
                    if gkey == "browser":
                        err_msg = allow_op("drive_browse")
                        if err_msg:
                            status = err_msg
                        else:
                            browser, browser_target, selected_file, page_tokens = None, None, None, (None,)
                            folder_focus_id = None
                            page, focus = enter("folder-browser")
                            open_folder(_initial_browser_target(app), (None,), None)
                    elif gkey == "account":
                        err_msg = allow_op("account_enter")
                        if err_msg:
                            status = err_msg
                        else:
                            page, focus = enter("account")
                    else:
                        err_msg = allow_op("diag")
                        if err_msg:
                            status = err_msg
                        else:
                            connection_rows = ["確認中…"]
                            page, focus = enter("connection")
                            modal_busy, status = True, "接続確認中…"
                            work(check_connection, "ローカル試験の設定を確認しました" if app.lab is not None
                                 else "Google Drive に接続できました")
                    arm_release("accept")
                    break
                if page == "folder-browser":
                    action = folder_actions[focus]
                    if action is None:
                        continue
                    kind, selected_id = action
                    folder_focus_id = f"{kind}:{selected_id}"
                    target = (browser.trail[-1].id if browser.trail else None) if browser is not None else browser_target
                    identity = browser.identity if browser else None
                    if kind == "details":
                        page, focus = enter("folder-details")
                    elif kind == "file-details":
                        files_now = getattr(browser, "files", ()) or ()
                        selected_file = next((f for f in files_now if f.id == selected_id), None)
                        if selected_file is not None:
                            page, focus = enter("file-details")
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
                        folder_focus_id = None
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
                    if 0 <= focus < len(scroll_buttons) and scroll_buttons[focus].get("enabled", True):
                        dkey = scroll_buttons[focus]["key"]
                        if dkey == "back":
                            page, focus = pop_nav()
                        elif dkey == "confirm" and destination is not None and destination.before != destination.after:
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
                                 done_message, invalidate_conn=True, reset_attempt=(accepted.before != accepted.after))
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


_LEGACY_CATALOGUE_OVERRIDES = {
    "catalogue-pce-box": {"id": "artwork-pce-box", "remote": "artwork/muos/pce/box"},
    "catalogue-gba-box": {"id": "artwork-gba-box", "remote": "artwork/muos/gba/box"},
    "catalogue-sfc-box": {"id": "artwork-sfc-box", "remote": "artwork/muos/sfc/box"},
    "catalogue-sfc-preview": {"id": "artwork-sfc-preview", "remote": "artwork/muos/sfc/preview"},
    "catalogue-sfc-text": {"id": "metadata-sfc", "remote": "metadata/muos/sfc"},
}


def upgrade_default_profile(app):
    """既定 10 / 16 範囲プロファイル（旧生成・v0.4 双方）を現行 17 範囲へ安全に拡張する。"""
    if app.root.name != "google-drive-sync-production":
        return app
    template_path = Path(__file__).with_name("profile.production.example.json")
    template = read(template_path)
    if app.profile.get("device") != template["device"]:
        return app
    v04_scopes = template["scopes"]
    legacy_scopes = [scope | _LEGACY_CATALOGUE_OVERRIDES.get(scope["id"], {}) for scope in v04_scopes]
    for generation in (v04_scopes, legacy_scopes):
        candidate = {s["id"]: s for s in generation}
        previous = candidate.keys() - {"roms-ps1"}
        legacy = {key for key in previous if candidate[key].get("format") != "pickles"}
        legacy.update(("pickles-mgba-saves", "pickles-mgba-states"))
        current = {s["id"] for s in app.scopes}
        if (current in (previous, legacy, legacy | {"roms-ps1"})
                and all(all(scope.get(key) == candidate[scope["id"]][key] for key in ("local", "remote"))
                        for scope in app.scopes)):
            scopes = app.scopes + [scope for scope in generation if scope["id"] not in current]
            with exclusive(app.root):
                profile = read(app.root / "profile.json")
                if profile == app.profile:
                    durable(app.root / "profile.json", profile | {"scopes": scopes})
            return App(app.root)
    return app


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
