"""既存の ui_theme.Screen.draw_view / home_status / drive_gui を再利用し、640×480 PNG を出力する最小検証スクリプト。"""
import argparse
import ctypes as c
import json
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import zlib

import drive_gui
from drive_sync import SCOPE_OUTCOMES, endpoint_fingerprint
import home_status
import ui_theme


class _SDLSurface(c.Structure):
    _fields_ = [
        ("flags", c.c_uint32),
        ("format", c.c_void_p),
        ("w", c.c_int),
        ("h", c.c_int),
        ("pitch", c.c_int),
        ("pixels", c.c_void_p),
    ]


def _default_runtime():
    local_root = Path.home() / ".local" / "sdl2"
    sdl = local_root / "usr/lib/x86_64-linux-gnu/libSDL2-2.0.so.0"
    ttf = local_root / "usr/lib/x86_64-linux-gnu/libSDL2_ttf-2.0.so.0"
    reg = local_root / "usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
    med = local_root / "usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc"
    return (
        str(sdl) if sdl.is_file() else "libSDL2-2.0.so.0",
        str(ttf) if ttf.is_file() else "libSDL2_ttf-2.0.so.0",
        reg if reg.is_file() else None,
        med if med.is_file() else None,
    )


def _save_surface_png(surface_ptr, output: Path):
    s = c.cast(surface_ptr, c.POINTER(_SDLSurface)).contents
    raw_rows = bytearray()
    buf = (c.c_uint8 * (s.h * s.pitch)).from_address(s.pixels)
    for y in range(s.h):
        raw_rows.append(0)
        off = y * s.pitch
        for x in range(s.w):
            p = off + x * 4
            raw_rows.extend((buf[p + 2], buf[p + 1], buf[p]))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", s.w, s.h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(raw_rows), 6))
        + chunk(b"IEND", b"")
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(png)


def _write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _build_case_views(tmp: Path):
    views = []
    fp = endpoint_fingerprint("acc", "folder_prod_12345678")
    gib = 1024 ** 3
    tib = 1024 ** 4
    sd_normal = home_status.observe_storage()  # fallback mock below
    def mk_storage(sd1_free_g, sd1_tot_g, sd2_free_g, sd2_tot_g, unit=gib):
        items = []
        low_labels = []
        for lbl, f, t in (("SD1", sd1_free_g * unit, sd1_tot_g * unit), ("SD2", sd2_free_g * unit, sd2_tot_g * unit)):
            low = (f * 100) < (t * 15)
            if low:
                low_labels.append(lbl)
            items.append({
                "label": lbl, "status": "ok",
                "text": f"{f / unit:.1f} / {t / unit:.1f} {'TiB' if unit == tib else 'GiB'}",
                "ratio": f / t, "low": low, "free": int(f), "total": int(t),
            })
        return {"items": items, "any_unavailable": False, "low_labels": low_labels}

    normal_sd = mk_storage(47.5, 49.5, 110.8, 115.3)
    low_sd = mk_storage(47.5, 49.5, 0.2, 115.3)
    long_sd = mk_storage(1.2, 2.0, 3.8, 4.0, unit=tib)

    def mk_app(case_id, *, prod=True, auth=True, root_id="folder_prod_12345678", scopes_on=True):
        root = tmp / case_id / ("google-drive-sync-production" if prod else "google-drive-sync")
        root.mkdir(parents=True, exist_ok=True)
        scopes = [
            {"id": "roms-gba", "local": "/mnt/mmc/roms/GBA", "remote": "roms/gba", "enabled": scopes_on, "label": "GBA ROM"},
            {"id": "roms-sfc", "local": "/mnt/mmc/roms/SFC", "remote": "roms/sfc", "enabled": scopes_on, "label": "SFC ROM"},
            {"id": "pk-gba-s", "local": "/mnt/mmc/muos/pickles/sram/mgba", "remote": "saves/mgba/p",
             "format": "pickles", "rom_scope": "roms-gba", "enabled": False, "label": "GBA セーブ"},
            {"id": "pk-sfc-t", "local": "/mnt/mmc/muos/pickles/state/snes9x", "remote": "states/snes9x/p",
             "format": "pickles", "rom_scope": "roms-sfc", "enabled": scopes_on, "label": "SFC ステート"},
            {"id": "art-gba", "local": "/mnt/mmc/muos/info/catalogue/GBA/box", "remote": "artwork/muos/gba/box",
             "enabled": False, "label": "GBA 画像"},
            {"id": "meta-gba", "local": "/mnt/mmc/muos/info/catalogue/GBA/text", "remote": "metadata/muos/gba/text",
             "enabled": scopes_on, "label": "GBA 説明"},
        ]
        if not prod:
            for sc in scopes:
                sc["remote"] = "Gaming/" + sc["remote"]
        prof = {"model": "rg35xxh", "device": "rg35xxh-pc", "rclone": "/usr/bin/rclone", "scopes": scopes}
        if prod and root_id:
            prof["production_root_id"] = root_id
        _write_json(root / "profile.json", prof)
        if auth:
            (root / "rclone.conf").write_text(
                '[drive]\ntype = drive\nscope = drive\nclient_id = 123-abc.apps.googleusercontent.com\n'
                'client_secret = sec\ntoken = {"access_token":"at","refresh_token":"rt"}\n'
                f'root_folder_id = {root_id or "root"}\n',
                encoding="utf-8",
            )
            if os.name == "posix":
                (root / "rclone.conf").chmod(0o600)
        return SimpleNamespace(root=root, lab=(None if prod else tmp / "lab"), scopes=scopes,
                               profile=prof, device="rg35xxh-pc", production=prod,
                               state_root=root / "rg35xxh-pc", report_root=root)

    def render_case(fname, app, *, diag=None, sd=normal_sd, focus_id="home.primary",
                    local_act=None, tel="Wi-Fi OFF · 電池 82% · 19:30", sync_prog="", ext_pid=False):
        snap = home_status.collect_home_snapshot(
            app, local_activity=local_act, connection_diag=diag, storage_cache=sd,
        )
        v = drive_gui.home_v2_view(app, snap, focus_id=focus_id, sync_progress=sync_prog)
        v["telemetry"] = tel
        views.append((fname, v))

    # 1. phase1-normal
    app_n = mk_app("c1")
    app_n.state_root.mkdir(parents=True, exist_ok=True)
    _write_json(app_n.report_root / "sync-status.json", {
        "current": {"run_id": "n1", "state": "完了", "started_at": "2026-12-16 15:39",
                    "finished_at": "2026-12-16 15:40", "duration_sec": 42, "scopes": []},
        "last_success_at": "2026-12-16 15:40",
    })
    render_case("phase1-normal.png", app_n, diag={"status": "ok", "checked_at": "2026-12-16 15:40",
                                                  "root_id": "folder_prod_12345678", "folder_name": "Emulator"})

    # 2. phase1-first (履歴なし)
    app_f = mk_app("c2")
    render_case("phase1-first.png", app_f)

    # 3. phase1-auth (認証未設定)
    app_a = mk_app("c3", auth=False)
    render_case("phase1-auth.png", app_a)

    # 4. phase1-offline (Wi-Fi OFF・接続未確認)
    app_o = mk_app("c4")
    app_o.state_root.mkdir(parents=True, exist_ok=True)
    _write_json(app_o.report_root / "sync-status.json", {
        "current": {"run_id": "o1", "state": "完了", "started_at": "2026-12-16 12:00",
                    "finished_at": "2026-12-16 12:01", "duration_sec": 14,
                    "scopes": [{"id": "roms-gba", "outcome": "unchanged", "state": "変更なし", "stage": "同期省略", "skipped": True}]},
        "last_success_at": "2026-12-16 12:01",
    })
    render_case("phase1-offline.png", app_o, tel="Wi-Fi OFF · 電池 82% · 19:30")

    # 5. phase1-failed (再試行可能な通信失敗)
    app_fl = mk_app("c5")
    app_fl.state_root.mkdir(parents=True, exist_ok=True)
    _write_json(app_fl.report_root / "sync-status.json", {
        "current": {"run_id": "f1", "state": "失敗", "started_at": "2026-12-16 15:40",
                    "finished_at": "2026-12-16 15:40", "duration_sec": 18, "summary": "Drive 接続失敗", "scopes": []},
        "last_success_at": "2026-12-15 21:30",
    })
    render_case("phase1-failed.png", app_fl, tel="Wi-Fi ON · 電池 82% · 19:30")

    # 6. phase1-blocked (安全停止・pending.json)
    app_b = mk_app("c6")
    app_b.state_root.mkdir(parents=True, exist_ok=True)
    _write_json(app_b.root / "pending.json", {"status": "停止"})
    _write_json(app_b.report_root / "sync-status.json", {
        "current": {"run_id": "b1", "state": "停止", "started_at": "2026-12-16 15:40",
                    "finished_at": "2026-12-16 15:41", "duration_sec": 42, "summary": "安全停止", "scopes": []},
        "last_success_at": "2026-12-15 21:30",
    })
    render_case("phase1-blocked.png", app_b)

    # 7. phase1-pending (反映待ち)
    app_p = mk_app("c7")
    _write_json(app_p.state_root / "pk-gba-s" / "pickles-received.json", {"drive": fp, "sha256": "a" * 64})
    _write_json(app_p.state_root / "pk-sfc-t" / "pickles-received.json", {"drive": fp, "sha256": "b" * 64})
    _write_json(app_p.report_root / "sync-status.json", {
        "current": {"run_id": "p1", "state": "完了", "finished_at": "2026-12-16 15:40", "duration_sec": 42, "scopes": []},
        "last_success_at": "2026-12-16 15:40",
    })
    render_case("phase1-pending.png", app_p, focus_id="home.receipts")

    # 8. phase1-receipt-error (反映待ち取得不能)
    app_re = mk_app("c8")
    (app_re.state_root / "pk-gba-s").mkdir(parents=True, exist_ok=True)
    (app_re.state_root / "pk-gba-s" / "pickles-received.json").write_text("{corrupt", encoding="utf-8")
    render_case("phase1-receipt-error.png", app_re, focus_id="home.receipts")

    # 9. phase1-unknown (結果未確認)
    app_u = mk_app("c9")
    app_u.state_root.mkdir(parents=True, exist_ok=True)
    _write_json(app_u.report_root / "sync-status-unconfirmed.json", {
        "run_id": "u1", "started_at": "2026-12-16 15:40", "recorded_at": "2026-12-16 15:41",
        "sync_state": "完了", "last_success_at": "2026-12-15 21:30",
    })
    render_case("phase1-unknown.png", app_u)

    # 10. phase1-multi (複合異常: pending + 診断失敗 + SD低容量 + 反映待ち)
    app_m = mk_app("c10")
    _write_json(app_m.root / "pending.json", {"status": "停止"})
    _write_json(app_m.state_root / "pk-gba-s" / "pickles-received.json", {"drive": fp, "sha256": "c" * 64})
    _write_json(app_m.state_root / "pk-sfc-t" / "pickles-received.json", {"drive": fp, "sha256": "d" * 64})
    _write_json(app_m.report_root / "sync-status.json", {
        "current": {"run_id": "m1", "state": "停止", "finished_at": "2026-12-16 15:40", "duration_sec": 42, "scopes": []},
        "last_success_at": "2026-12-15 21:30",
    })
    render_case("phase1-multi.png", app_m,
                diag={"status": "failed", "checked_at": "2026-12-16 15:35", "root_id": "folder_prod_12345678", "folder_name": "Emulator"},
                sd=low_sd)

    # 11. phase1-trial (試験環境)
    app_t = mk_app("c11", prod=False)
    app_t.state_root.mkdir(parents=True, exist_ok=True)
    _write_json(app_t.report_root / "sync-status.json", {
        "current": {"run_id": "t1", "state": "完了", "finished_at": "2026-12-16 15:40", "duration_sec": 42, "scopes": []},
        "last_success_at": "2026-12-16 15:40",
    })
    render_case("phase1-trial.png", app_t, tel="Wi-Fi ON · 電池 82% · 19:30")

    # 12. phase1-long (長い名称・大数値 TiB)
    app_l = mk_app("c12")
    render_case("phase1-long.png", app_l,
                diag={"status": "ok", "checked_at": "2026-12-16 15:40", "root_id": "folder_prod_12345678",
                      "folder_name": "RG35XXH_MAIN_SYNC_SHARED_FOLDER_LONG_NAME_2026"},
                sd=long_sd)

    # 13. phase1-gui-syncing (GUI自身の同期中 -> B終了不可・フッター非表示)
    app_gs = mk_app("c13")
    render_case("phase1-gui-syncing.png", app_gs, local_act="sync", sync_prog="2/6 SFC ROM  双方向同期中")

    # 14. phase1-ext-active (外部プロセス実行中 -> B終了可・状態確認へ)
    app_ea = mk_app("c14")
    (app_ea.root / "sync.lock").write_text("987654\n", encoding="ascii")
    with patch("home_status._pid_running", return_value=True):
        render_case("phase1-ext-active.png", app_ea)

    # 15. phase1-ext-unknown (排他種別不明・認証残存候補)
    app_eu = mk_app("c15")
    (app_eu.root / ".auth.lock").write_bytes(b"")
    if os.name == "posix":
        (app_eu.root / ".auth.lock").chmod(0o600)
    os.link(app_eu.root / ".auth.lock", app_eu.root / "sync.lock")
    with patch("home_status._probe_proc_flock", return_value="unknown"):
        render_case("phase1-ext-unknown.png", app_eu)

    # 16. prefs-normal (既存下位画面の代表非干渉確認)
    views.append(("prefs-normal.png", {
        "layout": "prefs-grid", "title": "設定", "mode": "", "badge": "",
        "hint": "", "controls": "↑↓←→ カテゴリ選択   A 決定   X アプリ詳細   B 戻る",
        "cards": [
            ("Google Drive", "認証状態・取り込み・解除"),
            ("ストレージ", "SD1 / SD2 容量と保存先"),
            ("接続診断", "Drive 接続確認を実行"),
            ("同期先", "マイドライブ参照・変更・復帰"),
        ],
        "info_lines": [
            "アプリ  GoogleDriveSync",
            "管理領域  /root/.config/google-drive-sync-production",
            "エンジン  Python / SDL2 / SDL2_ttf / rclone",
            "フォント  R: NotoSansCJK-Regular.ttc / M: NotoSansCJK-Medium.ttc",
        ],
        "rows": ["Google Drive", "ストレージ", "接続診断", "同期先"], "focus": 2, "busy": False,
    }))

    # 17. v3 P1 代表画面（同期確認・進捗・結果確認中・結果・タブ履歴・反映）
    snap_n = home_status.collect_home_snapshot(app_n, storage_cache=normal_sd)
    _, cf_btns, _ = drive_gui.build_confirm_v2_view(snap_n, app_n)
    cf_btns[1]["focused"] = True
    views.append(("v3-confirm-ready.png", {
        "layout": "confirm-v3", "title": "同期内容の確認", "mode": "", "badge": "", "hint": "",
        "v3_confirm": drive_gui.build_confirm_v3_meta(snap_n, app_n),
        "buttons": cf_btns, "focus": 1, "controls": ("↑↓ 選択", "A 決定   X 対象詳細   B 戻る"),
    }))

    _, cf_blk_btns, _ = drive_gui.build_confirm_v2_view(snap_n, app_n, allow_err="別の処理が実行中のため開始できません")
    cf_blk_btns[2]["focused"] = True
    views.append(("v3-confirm-blocked.png", {
        "layout": "confirm-v3", "title": "同期内容の確認", "mode": "", "badge": "", "hint": "",
        "v3_confirm": drive_gui.build_confirm_v3_meta(snap_n, app_n, allow_err="別の処理が実行中のため開始できません"),
        "buttons": cf_blk_btns, "focus": 2, "controls": ("↑↓ 選択", "A 決定   X 対象詳細   B 戻る"),
    }))

    views.append(("v3-progress.png", {
        "layout": "dashboard-list", "title": "同期状況", "mode": "", "badge": "同期中", "hint": "",
        "v3_confirming": False,
        "summary_lines": ["正常処理済（項目）: 4/6", "完了 2  省略 2  中 1  待 1", "SFC ステート  双方向同期中"],
        "progress_head": "正常処理済（項目）: 4/6", "progress_ratio_text": "4 / 6",
        "progress_level": "ok", "progress_elapsed": "経過 00:28",
        "progress_chips": [("同期完了", 2, "ok"), ("変更なし", 2, "ok"), ("同期中", 1, "ok"), ("同期待ち", 1, "info")],
        "progress_detail": "SFC ステート  端末と Google Drive を照合中…",
        "progress_bar": 4 / 6,
        "rows": ["● GBA ROM  [同期完了]", "－ SFC ROM  [変更なし: 同期省略]", "◎ SFC ステート  [同期中: 双方向同期中]", "○ GBA 説明  [同期待ち]"],
        "actionable": [True, True, True, True], "focus": 2,
        "controls": ("同期中は終了できません", "A 詳細   B 戻る"),
    }))

    views.append(("v3-confirming.png", {
        "layout": "dashboard-list", "title": "同期状況", "mode": "", "badge": "", "hint": "結果確認中…",
        "hint_level": "warn", "v3_confirming": True,
        "rows": ["項目結果を確認しています…"], "focus": 0,
        "controls": ("結果を照合しています", ""),
    }))

    app_v3r = mk_app("c17")
    app_v3r.state_root.mkdir(parents=True, exist_ok=True)
    fp_v3r = home_status.expected_destination_id(app_v3r)
    _write_json(app_v3r.report_root / "sync-status.json", {
        "current": {
            "run_id": "v3r1", "destination_id": fp_v3r, "state": "完了",
            "started_at": "2026-12-26 10:29", "finished_at": "2026-12-26 10:30", "duration_sec": 42,
            "summary": "全対象の同期処理が終了しました。",
            "scopes": [
                {"id": "roms-gba", "label": "GBA ROM", "outcome": "synced", "state": "完了"},
                {"id": "roms-sfc", "label": "SFC ROM", "outcome": "unchanged", "state": "変更なし", "skipped": True},
            ],
        },
        "previous": {
            "run_id": "v3r0", "destination_id": fp_v3r, "state": "完了",
            "started_at": "2026-12-25 09:12", "finished_at": "2026-12-25 09:12", "duration_sec": 15,
            "summary": "変更なし", "scopes": [{"id": "roms-gba", "label": "GBA ROM", "outcome": "unchanged", "state": "変更なし", "skipped": True}],
        },
        "last_success_at": "2026-12-26 10:30",
    })
    snap_v3r = home_status.collect_home_snapshot(app_v3r, storage_cache=normal_sd)
    views.append(("v3-result-ok.png", drive_gui.build_result_v2_view(snap_v3r, app_v3r, context="current", can_exit=True)))
    views.append(("v3-result-browse-tabs.png", drive_gui.build_result_v2_view(snap_v3r, app_v3r, context="browse")))
    views.append(("v3-history-tabs.png", drive_gui.build_history_v2_view(snap_v3r, app_v3r, tabbed=True)))

    app_v3s = mk_app("c18")
    app_v3s.state_root.mkdir(parents=True, exist_ok=True)
    fp_v3s = home_status.expected_destination_id(app_v3s)
    _write_json(app_v3s.report_root / "sync-status.json", {
        "current": {
            "run_id": "v3s1", "destination_id": fp_v3s, "state": "停止", "stop_phase": "during_sync",
            "started_at": "2026-12-26 11:00", "finished_at": "2026-12-26 11:01", "duration_sec": 18,
            "summary": "共有コア・保存先を使用する別機種（PCECD）と競合するため同期を停止しました。" + ("詳細を確認してください。" * 4),
            "scopes": [
                {"id": "roms-gba", "label": "GBA ROM", "outcome": "synced", "state": "完了"},
                {"id": "roms-sfc", "label": "SFC ROM", "outcome": "unchanged", "state": "変更なし", "skipped": True},
                {"id": "pk-gba-s", "label": "GBA セーブ", "outcome": "pending_apply", "state": "反映待ち"},
                {"id": "roms-fc", "label": "FC ROM", "outcome": "stopped", "state": "停止", "stage": "共有コア競合"},
                {"id": "roms-ps", "label": "PS ROM", "outcome": "not_run", "state": "未実施"},
            ],
        },
        "last_success_at": "2026-12-25 09:12",
    })
    snap_v3s = home_status.collect_home_snapshot(app_v3s, storage_cache=normal_sd)
    views.append(("v3-result-stopped.png", drive_gui.build_result_v2_view(snap_v3s, app_v3s, context="current", can_exit=True)))

    views.append(("v3-receive-list.png", {
        "layout": "list", "title": "反映待ちのゲーム内セーブ", "mode": "", "badge": "", "hint": "",
        "list_lead": "2項目の受信データがあります", "list_lead_color": ui_theme.WARN,
        "rows": ["GBA ゲーム内セーブ", "SFC セーブステート"],
        "row_colors": [ui_theme.WARN, ui_theme.WARN], "focus": 0,
        "controls": ("↑↓ 選択", "A 内容確認   B 戻る"),
    }))
    views.append(("v3-apply-confirm.png", {
        "layout": "apply-confirm-v3", "title": "ゲーム内セーブの反映確認", "mode": "", "badge": "", "hint": "",
        "rows": ["戻る", "このゲーム内セーブを反映する"],
        "v3_apply": {
            "scope_label": "GBA / mGBA ゲーム内セーブ", "noun": "ゲーム内セーブ",
            "games": ("GBA/Game_A_Long_Title_2026.srm", "GBA/Game_B.srm"),
            "warn1": "現在のゲーム内セーブは退避してから上書き反映します",
            "warn2": "Drive から同期済みの受信データです。誤上書き防止のため確認後に反映します",
        },
        "focus": 0, "controls": ("↑↓ 選択", "A 決定   B 戻る"),
    }))
    views.append(("v3-apply-result.png", {
        "layout": "scroll-text", "title": "反映結果", "mode": "", "badge": "", "hint": "",
        "body_blocks": drive_gui.build_apply_result_blocks({
            "verified": True, "scope_label": "GBA ゲーム内セーブ",
            "games": ("GBA/Game_A.srm",), "backup": "/mnt/mmc/MUOS/backup/pickles/2026-12-26/mgba-long-backup-dir",
        }),
        "buttons": [], "scroll": 0, "controls": ("", "B 戻る"),
    }))

    # 18. v3 P2 管理・設定 / 同期対象 / Google Drive / ストレージ / アプリ情報
    views.append(("p2-prefs-menu.png", {
        "layout": "v3-menu", "title": "管理・設定", "mode": "", "badge": "", "hint": "",
        "menu_items": [
            {"key": "scopes", "label": "同期対象", "desc": "機種別・種別一括の同期設定", "tag": "有効 4/12", "tag_level": "ok", "actionable": True},
            {"key": "folders", "label": "同期フォルダ", "desc": "有効な同期対象の対応一覧（P3拡張予定）", "tag": "4 件", "tag_level": "text", "actionable": True},
            {"key": "gdrive", "label": "Google Drive", "desc": "ファイルブラウザ・アカウント設定・接続診断", "actionable": True},
            {"key": "storage", "label": "ストレージ", "desc": "SD1 / SD2 マウント状態・空き容量", "actionable": True},
            {"key": "app_info", "label": "アプリ情報", "desc": "管理領域・動作環境・フォント情報", "actionable": True},
        ],
        "focus": 0, "controls": ("↑↓ 選択", "A 決定   B ホーム"),
    }))

    views.append(("p2-gdrive-menu.png", {
        "layout": "v3-menu", "title": "Google Drive", "mode": "", "badge": "", "hint": "",
        "menu_banner": [
            ("認証設定: 端末内設定済み（未接続）", "text"),
            ("同期先: Emulator  [接続未診断]", "muted"),
        ],
        "menu_items": [
            {"key": "browser", "label": "ファイルブラウザ", "desc": "マイドライブのフォルダ参照・同期先設定（フォルダのみ表示）", "actionable": True},
            {"key": "account", "label": "アカウント設定", "desc": "ローカル設定状態・認証取り込み・解除", "actionable": True},
            {"key": "diag", "label": "接続診断", "desc": "現在の設定で Google Drive 接続を確認", "actionable": True},
        ],
        "focus": 0, "controls": ("↑↓ 選択", "A 決定   B 戻る"),
    }))

    views.append(("p2-scopes-split.png", {
        "layout": "scope-split-v3", "title": "同期対象", "mode": "", "badge": "", "hint": "",
        "tabs": [("機種別", True), ("種別一括", False)],
        "summary_left": "対象 4 機種 · 有効 4 / 12 項目",
        "summary_right": "共通BIOS: OFF (0/1)", "summary_right_level": "text",
        "pane": "right",
        "left_items": [
            {"id": "other", "label": "共通BIOS", "level": "text", "symbol": "○", "is_common": True},
            {"id": "gba", "label": "GBA", "level": "warn", "symbol": "◐", "is_common": False},
            {"id": "sfc", "label": "SFC_LONG_NAME_TEST", "level": "ok", "symbol": "●", "is_common": False},
            {"id": "ps1", "label": "PS", "level": "muted", "symbol": "－", "is_common": False},
            {"id": "pce", "label": "PCE", "level": "text", "symbol": "○", "is_common": False},
        ],
        "left_focus": 1,
        "right_header": "GBA",
        "right_rows": [
            {"id": "roms", "kind": "cat", "label": "ROM", "badge": "ON (1/1)", "level": "ok", "actionable": True},
            {"id": "saves", "kind": "cat", "label": "ゲーム内セーブ", "badge": "一部 (1/2)", "level": "warn", "actionable": True},
            {"id": "states", "kind": "cat", "label": "セーブステート", "badge": "未対応", "level": "muted", "actionable": False},
            {"id": "artwork", "kind": "cat", "label": "ゲーム画像", "badge": "OFF (0/2)", "level": "text", "actionable": True},
            {"id": "metadata", "kind": "cat", "label": "ゲーム説明", "badge": "未認定", "level": "muted", "actionable": False},
            {"id": "__bulk_on__", "kind": "action", "label": "この機種を一括 ON (5 件)", "badge": "確認へ", "level": "ok", "actionable": True},
        ],
        "right_focus": 1,
        "controls": ("↑↓ 項目   ← 機種へ", "A 内訳   X 内訳   R 一括   B 戻る"),
    }))

    views.append(("p2-scopes-all-types.png", {
        "layout": "list", "title": "同期対象", "mode": "", "badge": "", "hint": "",
        "tabs": [("機種別", False), ("種別一括", True)],
        "summary_left": "認定 12 項目 · 有効 4 項目",
        "summary_right": "共通BIOS: OFF (0/1)", "summary_right_level": "text",
        "rows": ["ROM", "ゲーム内セーブ", "セーブステート", "ゲーム画像", "ゲーム説明", "BIOS", "有効な同期対象一覧 (4 件)"],
        "right_tags": [
            ("ON (3/3)", "ok"), ("一部 (1/4)", "warn"), ("OFF (0/2)", "text"),
            ("OFF (0/2)", "text"), ("未対応", "muted"), ("OFF (0/1)", "text"), ("一覧へ", "info"),
        ],
        "row_colors": [ui_theme.TEXT, ui_theme.TEXT, ui_theme.TEXT, ui_theme.TEXT, ui_theme.MUTED, ui_theme.TEXT, ui_theme.TEXT],
        "actionable": [True, True, True, True, False, True, True],
        "focus": 0, "controls": ("↑↓ 選択", "A 一括設定   L 機種別   B 戻る"),
    }))

    bulk_blocks, bulk_btns = drive_gui._scope_bulk_confirm_view(
        "all_types", "全機種 · ゲーム内セーブ",
        [{"enabled": True}, {"enabled": False}, {"enabled": False}, {"enabled": True}],
        [0, 1, 2, 3],
    )
    bulk_btns[0]["focused"] = True
    views.append(("p2-scope-bulk-confirm.png", {
        "layout": "scroll-text", "title": "全機種の「ゲーム内セーブ」を一括設定", "mode": "", "badge": "", "hint": "",
        "body_blocks": bulk_blocks, "buttons": bulk_btns, "focus": 0, "scroll": 0,
        "controls": ("↓ 選択", "A 決定   B 戻る"),
    }))

    views.append(("p2-scope-path-long.png", {
        "layout": "scroll-text", "title": "範囲の対応付け", "mode": "", "badge": "", "hint": "",
        "body_blocks": drive_gui.build_scope_path_blocks({
            "id": "pickles-mednafen_pce_fast-saves",
            "label": "PCエンジンCD（長名称コア保存テスト用）ゲーム内セーブ",
            "enabled": True,
            "format": "pickles",
            "rom_scope": "roms-pce",
            "local": "/mnt/sdcard/MUOS/save/file/Beetle_PCE_Fast_Very_Long_Folder_Name_2026/saves",
            "remote": "Gaming/saves/mednafen_pce_fast/pickles",
        }),
        "buttons": [], "scroll": 0, "controls": ("↑↓ スクロール", "B 戻る"),
    }))

    views.append(("p2-folder-browser.png", {
        "layout": "list", "title": "マイドライブ / Backup / RG35XXH  [1]", "mode": "", "badge": "",
        "hint": "選択中のID末尾  lder_prod_123", "hint_level": "info",
        "list_lead": "フォルダのみ表示  ·  現在地: …/Backup/RG35XXH",
        "list_lead_color": ui_theme.ACCENT,
        "rows": [
            "(同期先)  Emulator",
            "(以前の同期先)  Old_Emulator_Backup_Folder",
            "[9f8e7d6c]  同名テストフォルダー（長名称省略表示の確認サンプル）",
            "次のページ",
            "このフォルダーの詳細",
            "このフォルダーを同期先にする",
        ],
        "right_tags": [
            ("現在の同期先", "ok"), ("以前の同期先", "warn"), ("ID:8e7d6c", "muted"),
            ("続きあり", "info"), ("全文・ID", "info"), ("要確認", "warn"),
        ],
        "focus": 0, "controls": ("↑↓ 選択", "A 開く   B 親へ"),
    }))

    dest_blocks, dest_btns = drive_gui.build_destination_preview_v3(SimpleNamespace(
        returning=False,
        before=("acc", "old"),
        after=("acc", "new"),
        verified_scopes=12,
        current=(SimpleNamespace(id="old-root-00001111", name="Emulator_Old_Root"),),
        selected=(
            SimpleNamespace(id="dir-parent", name="Games"),
            SimpleNamespace(id="new-root-99998888", name="muOS_Sync_Very_Long_Target_Directory_2026"),
        ),
    ))
    dest_btns[0]["focused"] = True
    views.append(("p2-destination-preview.png", {
        "layout": "scroll-text", "title": "同期先の変更を確認", "mode": "", "badge": "", "hint": "",
        "body_blocks": dest_blocks, "buttons": dest_btns, "focus": 0, "scroll": 0,
        "controls": ("↓ 選択   → 本文", "A 決定   B 戻る"),
    }))

    views.append(("p2-storage-cards.png", {
        "layout": "storage-v3", "title": "ストレージ容量", "mode": "", "badge": "", "hint": "",
        "storage_cards": drive_gui.build_storage_v3_cards({
            "items": [
                {"label": "SD1", "status": "ok", "text": "2.1 / 16.0 GiB", "ratio": 0.13, "low": True,
                 "free": int(2.1 * 1024**3), "total": 16 * 1024**3},
                {"label": "SD2", "status": "unavailable", "text": "容量異常", "ratio": None, "low": False},
            ],
        }, app=SimpleNamespace(scopes=[
            {"local": "/mnt/mmc/ROMS/GBA", "remote": "roms/gba"},
            {"local": "/mnt/sdcard/MUOS/bios", "remote": "system"},
        ])),
        "rows": [], "focus": 0, "controls": ("", "B 戻る"),
    }))

    views.append(("p2-app-info.png", {
        "layout": "scroll-text", "title": "アプリ情報", "mode": "", "badge": "", "hint": "",
        "body_blocks": drive_gui.build_app_info_blocks(app_n),
        "buttons": [], "scroll": 0, "controls": ("↑↓ スクロール", "B 戻る"),
    }))

    # 19. v3 P3 同期フォルダ（全体集約・機種/混在・Pickles詳細・未確認）
    app_p3 = mk_app("c19")
    app_p3.scopes = [
        {"id": "bios", "local": "/mnt/sdcard/MUOS/bios", "remote": "system", "enabled": True, "label": "共通BIOS"},
        {"id": "roms-gba", "local": "/mnt/mmc/ROMS/GBA", "remote": "roms/gba", "enabled": True, "label": "GBA ROM"},
        {"id": "roms-sfc", "local": "/mnt/mmc/ROMS/SFC", "remote": "roms/sfc", "enabled": False, "label": "SFC ROM"},
        {"id": "pk-gba-s", "local": "/mnt/sdcard/MUOS/save/file/mGBA_Long_Core_Directory", "remote": "saves/mgba/pickles",
         "format": "pickles", "rom_scope": "roms-gba", "enabled": True, "label": "GBA ゲーム内セーブ"},
        {"id": "pk-gba-t", "local": "/mnt/sdcard/MUOS/save/state/mGBA", "remote": "states/mgba/pickles",
         "format": "pickles", "rom_scope": "roms-gba", "enabled": True, "label": "GBA セーブステート"},
        {"id": "art-gba-box", "local": "/mnt/sdcard/MUOS/info/catalogue/GBA/box", "remote": "muos/catalogue/gba/box",
         "enabled": True, "label": "GBA 画像 (box)"},
    ]
    app_p3.profile["scopes"] = app_p3.scopes
    app_p3.endpoints = lambda sc: (Path(sc["local"]), "drive:" + sc["remote"])
    _write_json(app_p3.root / "profile.json", app_p3.profile)
    app_p3.state_root.mkdir(parents=True, exist_ok=True)
    fp_p3 = home_status.expected_destination_id(app_p3)
    _write_json(app_p3.state_root / "pk-gba-s" / "pickles-received.json", {"drive": fp_p3, "sha256": "e" * 64})
    _write_json(app_p3.report_root / "sync-status.json", {
        "current": {
            "run_id": "p3r1", "destination_id": fp_p3, "state": "停止", "stop_phase": "during_sync",
            "started_at": "2026-12-26 19:55", "finished_at": "2026-12-26 19:56", "duration_sec": 19,
            "scopes": [
                {"id": "bios", "outcome": "synced", "state": "完了",
                 "detail": {"local": "/mnt/sdcard/MUOS/bios", "remote": "drive:system"}},
                {"id": "roms-gba", "outcome": "unchanged", "state": "変更なし", "skipped": True,
                 "detail": {"local": "/mnt/mmc/ROMS/GBA", "remote": "drive:roms/gba"}},
                {"id": "pk-gba-s", "outcome": "pending_apply", "state": "完了",
                 "detail": {"local": "/mnt/sdcard/MUOS/save/file/mGBA_Long_Core_Directory", "remote": "drive:saves/mgba/pickles"}},
                {"id": "pk-gba-t", "outcome": "failed", "state": "失敗", "error": "アーカイブ転送失敗"},
                {"id": "art-gba-box", "outcome": "synced", "state": "完了",
                 "detail": {"local": "/mnt/sdcard/MUOS/info/catalogue/GBA/box", "remote": "drive:muos/catalogue/gba/box"}},
            ],
        },
        "previous": {
            "run_id": "p3r0", "destination_id": fp_p3, "state": "完了",
            "started_at": "2026-12-25 10:00", "finished_at": "2026-12-25 10:01", "duration_sec": 8,
            "scopes": [
                {"id": "roms-sfc", "outcome": "synced", "state": "完了",
                 "detail": {"local": "/mnt/mmc/ROMS/SFC", "remote": "drive:roms/sfc"}},
            ],
        },
        "last_success_at": "2026-12-25 10:01",
    })
    snap_p3 = home_status.collect_home_snapshot(app_p3, storage_cache=normal_sd)
    p3_all_v = drive_gui.build_sync_folders_all_view(app_p3, snap_p3)
    views.append(("p3-folders-all.png", p3_all_v))

    p3_grp_v = drive_gui.build_sync_folders_group_view(
        app_p3, snap_p3, "sys", "gba", "GBA", focus_scope_id="pk-gba-s",
    )
    views.append(("p3-folders-group-mixed.png", p3_grp_v))

    pk_item = next(it for it in p3_grp_v["_group_items"] if it["scope_id"] == "pk-gba-s")
    views.append(("p3-folders-detail-pickles.png", {
        "layout": "scroll-text", "title": "同期フォルダ詳細", "mode": "", "badge": "", "hint": "",
        "body_blocks": drive_gui.build_sync_folder_detail_blocks(pk_item, snap_p3),
        "buttons": [], "scroll": 0, "controls": ("↑↓ スクロール", "B 戻る"),
    }))

    snap_p3_unc = dict(snap_p3, execution_result={
        **snap_p3["execution_result"], "key": "unconfirmed", "reason": "最新の同期結果ファイルを確認できません",
    })
    views.append(("p3-folders-unconfirmed.png", drive_gui.build_sync_folders_all_view(app_p3, snap_p3_unc)))
    return views


def render_samples(out_dir: Path, *, sdl=None, ttf=None, font_regular=None, font_medium=None):
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    def_sdl, def_ttf, def_reg, def_med = _default_runtime()
    sdl_path = sdl or def_sdl
    ttf_path = ttf or def_ttf
    reg = Path(font_regular) if font_regular else (def_reg or ui_theme.find_fonts()[0])
    med = Path(font_medium) if font_medium else (def_med or reg)

    api = drive_gui.sdl_api(sdl_path)
    drive_gui.check(api, api.SDL_Init(0x20) == 0)
    win = api.SDL_CreateWindow(b"GoogleDriveSync PC Render", 0, 0, ui_theme.WIDTH, ui_theme.HEIGHT, 0)
    drive_gui.check(api, win)
    outputs = []
    try:
        screen = ui_theme.Screen(api, win, ttf_path, reg, med)
        try:
            with TemporaryDirectory(prefix="pcrender-") as tmp:
                for name, view in _build_case_views(Path(tmp)):
                    screen.draw_view(view)
                    out_path = out_dir / name
                    _save_surface_png(screen.surface, out_path)
                    outputs.append(out_path)
        finally:
            screen.close()
    finally:
        api.SDL_DestroyWindow(win)
        api.SDL_Quit()
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--sdl", default=None)
    parser.add_argument("--ttf", default=None)
    parser.add_argument("--font-regular", type=Path, default=None)
    parser.add_argument("--font-medium", type=Path, default=None)
    args = parser.parse_args()
    outputs = render_samples(
        args.out_dir, sdl=args.sdl, ttf=args.ttf,
        font_regular=args.font_regular, font_medium=args.font_medium,
    )
    print(f"PASS pc_render_check ({len(outputs)} screens):", ", ".join(p.name for p in outputs))


if __name__ == "__main__":
    main()
