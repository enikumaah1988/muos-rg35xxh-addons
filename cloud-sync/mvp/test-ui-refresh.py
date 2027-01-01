"""UI/UX 刷新（Issue #17 / UI-DESIGN-V1）の共通UI基盤・画面遷移・描画レイアウト検証。"""
import argparse
import ctypes as c
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event as ThreadEvent
from types import SimpleNamespace
from unittest.mock import Mock, patch

from drive_gui import (
    LEGACY_VF_FONT,
    app_info_rows,
    home_dashboard_data,
    matrix_cell,
    resolve_app_font,
    run as run_gui,
    system_folder_labels,
    wrap_text,
)
from drive_sync import App
import ui_theme


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def ui_theme_and_screen_test():
    # UI-02 カラーパレット定数および状態色判定
    assert ui_theme.BG == (16, 17, 20)
    assert ui_theme.PANEL == (27, 29, 34)
    assert ui_theme.BORDER == (48, 52, 59)
    assert ui_theme.TEXT == (244, 244, 245)
    assert ui_theme.MUTED == (161, 161, 170)
    assert ui_theme.ACCENT == (52, 211, 153)
    assert ui_theme.SEL_BG == (20, 56, 46)
    assert ui_theme.WARN == (251, 191, 36)
    assert ui_theme.ERR == (248, 113, 113)
    assert ui_theme.status_color("接続エラー") == ui_theme.ERR
    assert ui_theme.status_color("未解決の競合") == ui_theme.ERR
    assert ui_theme.status_color("認証設定がありません。アカウント設定から取り込んでください") == ui_theme.ERR
    assert ui_theme.status_color("今回  失敗  (2026-12-16 01:00)") == ui_theme.ERR
    assert ui_theme.status_color("今回  停止  (2026-12-16 01:00)") == ui_theme.WARN
    assert ui_theme.status_color("今回  結果未確認  (2026-12-16 01:00)") == ui_theme.WARN
    assert ui_theme.status_color("同期停止") == ui_theme.WARN
    assert ui_theme.status_color("未反映のデータはありません") == ui_theme.ACCENT
    assert ui_theme.status_color("有効な同期対象はありません") == ui_theme.ACCENT
    assert ui_theme.status_color("同期が完了しました") == ui_theme.ACCENT

    # U01: サンプル profile*.json に旧 VF 固定指定が残らないこと＋旧設定互換フォールバック
    mvp_dir = Path(__file__).resolve().parent
    for tpl_name in ("profile.example.json", "profile.production.example.json"):
        tpl = json.loads((mvp_dir / tpl_name).read_text(encoding="utf-8"))
        assert "font" not in tpl, tpl_name

    tel = ui_theme.read_telemetry()
    assert "Wi-Fi" in tel and "電池" in tel

    # R09: フォント選定（Medium 不在時は Bold/VF に逃げず Regular へフォールバック）
    assert all("Bold" not in p and "VF" not in p for p in ui_theme.MEDIUM_FONT_CANDIDATES)
    with TemporaryDirectory(prefix="fontpick-") as ftmp:
        fdir = Path(ftmp)
        reg_p = fdir / "NotoSansJP-Regular.ttf"
        med_p = fdir / "Noto Sans JP.ttf"
        vf_p = fdir / "NotoSansJP-VF.ttf"
        bold_p = fdir / "NotoSansJP-Bold.otf"
        for p in (reg_p, vf_p, bold_p):
            p.write_bytes(b"font")
        r_sel, m_sel = ui_theme.find_fonts(
            regular_candidates=(str(reg_p), str(vf_p)),
            medium_candidates=(str(fdir / "NotoSansJP-Medium.ttf"), str(med_p)),
        )
        assert r_sel == reg_p and m_sel == reg_p
        med_p.write_bytes(b"med")
        r_sel2, m_sel2 = ui_theme.find_fonts(
            regular_candidates=(str(reg_p), str(med_p), str(vf_p)),
            medium_candidates=(str(fdir / "NotoSansJP-Medium.ttf"), str(med_p)),
        )
        assert r_sel2 == reg_p and m_sel2 == med_p
        # 旧VF指定を保持した本番設定でも非VF Regular がある場合は Regular を優先し、明示的な非VF指定は尊重する
        assert resolve_app_font(str(vf_p), reg_p) == reg_p
        assert resolve_app_font(LEGACY_VF_FONT, reg_p) == reg_p
        custom_p = fdir / "CustomJP.ttf"
        custom_p.write_bytes(b"custom")
        assert resolve_app_font(str(custom_p), reg_p) == custom_p
        assert resolve_app_font(str(vf_p), vf_p) == vf_p

    # 擬似 SDL2 / SDL2_ttf 境界で Screen.draw_view 全レイアウト（home/matrix/prefs-grid/dashboard-list/list）を描画検証
    fake_api = Mock()
    fake_surface = ui_theme.Surface(0, c.c_void_p(1))
    fake_api.SDL_GetWindowSurface.return_value = c.pointer(fake_surface)
    fake_api.SDL_MapRGB.return_value = 1
    fake_api.SDL_FillRect.return_value = 0
    fake_api.SDL_UpperBlit.return_value = 0
    fake_api.SDL_UpdateWindowSurface.return_value = 0

    fake_ttf = Mock()
    fake_ttf.TTF_Init.return_value = 0
    fake_ttf.TTF_OpenFont.side_effect = [101 + i for i in range(20)]
    fake_ttf.TTF_RenderUTF8_Blended.return_value = 999

    def fake_size(_font, raw, w_ptr, h_ptr):
        # 1文字あたり 10px として幅計測と省略動作を検証
        text = raw.decode("utf-8", errors="replace")
        c.cast(w_ptr, c.POINTER(c.c_int)).contents.value = len(text) * 10
        c.cast(h_ptr, c.POINTER(c.c_int)).contents.value = 18
        return 0

    fake_ttf.TTF_SizeUTF8.side_effect = fake_size
    with patch("ui_theme.c.CDLL", return_value=fake_ttf):
        screen = ui_theme.Screen(fake_api, c.c_void_p(2), "dummy_ttf", Path("reg.ttf"), Path("med.ttf"))
        try:
            assert screen.font_regular == Path("reg.ttf") and screen.font_medium == Path("med.ttf")
            assert screen.truncate("あいうえおかきくけこ", 50, 18).endswith("…")
            # U05: ピクセル幅ベースの折り返しで末尾1文字孤立を防ぐ（1文字=10px -> max_width=50px で末尾1文字切り捨て回避）
            wrapped = screen.wrap("あいうえおか", 50, 18)
            assert wrapped == ["あいうえ", "おか"], wrapped
            assert all(len(chunk) != 1 for chunk in wrap_text("認証設定がありません。アカウント設定から取り込んでくださ", 28))

            # U03 / U04 / U05: list ヒント有/無で描画行数を調整し、dashboard-list 見出し色を status_color で判定
            with patch.object(screen, "draw_list_rows", wraps=screen.draw_list_rows) as spy_rows:
                screen.draw_view({"layout": "list", "title": "詳細", "rows": [f"行{i}" for i in range(15)],
                                  "focus": 0, "hint": "同期が完了しました", "controls": "B 戻る"})
                assert spy_rows.call_args.kwargs["max_rows"] == 7
                screen.draw_view({"layout": "list", "title": "詳細", "rows": [f"行{i}" for i in range(15)],
                                  "focus": 0, "hint": "", "controls": "B 戻る"})
                assert spy_rows.call_args.kwargs["max_rows"] == 8
                screen.draw_view({"layout": "dashboard-list", "title": "同期結果",
                                  "summary_lines": ["今回  失敗  (2026-12-16 01:00)", "端点マーカーを確認できません"],
                                  "rows": ["GBA [失敗]"], "actionable": [True], "focus": 0,
                                  "hint": "選択中のID末尾  abcd1234", "hint_level": "info", "controls": "B 戻る"})
            many_rows = [{"key": f"sys{i}", "cells": [(f"SYS{i}", "sys"), ("● ON", "on"), ("○ OFF", "off"),
                                                      ("○ OFF", "off"), ("－", "unsupported"), ("○ OFF", "off")]}
                         for i in range(9)]
            rendered = []
            orig_text = screen.text

            def spy_text(x, y, text, size=18, color=ui_theme.TEXT, max_width=None, medium=False):
                rendered.append((x, y, text, size))
                return orig_text(x, y, text, size, color, max_width, medium)

            with patch.object(screen, "text", side_effect=spy_text):
                for view in (
                    {
                        "layout": "home", "title": "メニュー", "mode": "", "badge": "",
                        "hint": "Google Drive に接続できました", "controls": "↑↓ 選択", "position": "1/4",
                        "left_lines": ["同期先 ID …12345678", "最終実行: 完了", "最終成功: 2026-12-15 08:00"],
                        "right_lines": ["対象機種: 2 / 4 機種", "ROM 2 · 保存 1", "SD1: 空き 10.0 / 30.0 GiB", "SD2: 空き 50.0 / 100.0 GiB"],
                        "bars": [None, None, 0.66, 0.5],
                        "rows": ["同期開始", "同期対象", "同期結果", "設定"], "focus": 0, "busy": False,
                    },
                    {
                        "layout": "matrix", "title": "同期対象", "mode": "試験", "badge": "", "hint": "",
                        "controls": "↑↓←→ 移動", "position": "9/11", "col": 2, "focus": 8, "busy": False,
                        "top_actions": ["全機種を種別ごとに一括設定", "有効な同期対象を確認 (2 件)"],
                        "matrix_rows": many_rows,
                        "rows": ["全機種を種別ごとに一括設定", "有効な同期対象を確認 (2 件)"] + [f"SYS{i}" for i in range(9)],
                    },
                    {
                        "layout": "prefs-grid", "title": "設定", "mode": "本番", "badge": "", "hint": "",
                        "controls": "↑↓←→", "position": "1/4", "focus": 0, "busy": False,
                        "cards": [("Google Drive", "認証"), ("ストレージ", "容量"), ("接続診断", "確認"), ("同期先", "参照")],
                        "info_lines": app_info_rows(None)[:4], "rows": ["Google Drive", "ストレージ", "接続診断", "同期先"],
                    },
                    {
                        "layout": "dashboard-list", "title": "同期状況モニター", "mode": "", "badge": "同期中",
                        "hint": "", "controls": "B 戻る", "position": "1/1", "focus": 0, "busy": False,
                        "summary_lines": ["進捗: 1/2 範囲", "完了 1 / 待機 1", "双方向同期中"], "progress_bar": 0.5,
                        "rows": ["● GBA [完了]"], "actionable": [True],
                    },
                ):
                    screen.draw_view(view)
            # Issue #31: ヘッダー表記・[本番]非表示・[試験]重複回避・右下位置カウンタ非表示
            header_titles = [item for item in rendered if item[2] == "GoogleDriveSync"]
            assert len(header_titles) == 4
            assert all(item[2] != "GDriveSync" for item in rendered)
            assert all(item[2] not in ("[本番]", "[通常]", "1/4", "9/11", "1/1") for item in rendered)
            test_badges = [item for item in rendered if item[2] == "[試験]"]
            assert len(test_badges) == 1 and test_badges[0][0] >= 46 + 150 + 10
            assert fake_api.SDL_UpdateWindowSurface.call_count == 7
        finally:
            screen.close()


def ui_states_and_matrix_test(base, rclone):
    lab = base / "lab"
    root = base / "cfg"
    root.mkdir(parents=True)
    (lab / "local" / "roms" / "GBA").mkdir(parents=True, exist_ok=True)
    (lab / "local" / "roms" / "MY_SUPER_LONG_SFC_FOLDER_NAME_2026").mkdir(parents=True, exist_ok=True)
    (lab / "local" / "pickles" / "sram" / "mgba").mkdir(parents=True, exist_ok=True)
    (lab / "local" / "pickles" / "sram" / "snes9x").mkdir(parents=True, exist_ok=True)

    scopes = [
        {"id": "roms-gba", "local": str(lab / "local" / "roms" / "GBA"),
         "remote": "Gaming/roms/gba", "enabled": True, "label": "GBA ROM"},
        {"id": "roms-sfc", "local": str(lab / "local" / "roms" / "MY_SUPER_LONG_SFC_FOLDER_NAME_2026"),
         "remote": "Gaming/roms/sfc", "enabled": False, "label": "SFC ROM"},
        {"id": "pickles-mgba-saves", "local": str(lab / "local" / "pickles" / "sram" / "mgba"),
         "remote": "Gaming/saves/mgba/pickles", "format": "pickles", "rom_scope": "roms-gba",
         "enabled": True, "label": "GBA セーブ"},
        {"id": "pickles-snes9x-saves", "local": str(lab / "local" / "pickles" / "sram" / "snes9x"),
         "remote": "Gaming/saves/snes9x/pickles", "format": "pickles", "rom_scope": "roms-sfc",
         "enabled": False, "label": "SFC セーブ"},
        # 未知機種（ROM 範囲なし）-> 実フォルダ名不明時は「未確認」
        {"id": "artwork-ngp-box", "local": str(lab / "local" / "roms" / "GBA"),
         "remote": "Gaming/artwork/muos/ngp/box", "enabled": False, "label": "NGP 画像"},
    ]
    # Note: keep local unique for App.__init__ overlap check
    (lab / "local" / "artwork" / "ngp").mkdir(parents=True, exist_ok=True)
    scopes[4]["local"] = str(lab / "local" / "artwork" / "ngp")

    write_json(root / "profile.json", {"model": "rg35xxh", "device": "rg35xxh-ui", "rclone": str(rclone), "scopes": scopes})
    app = App(root, lab=lab, guard=lambda: None)

    # 機種表示名は実 ROM 同期フォルダ末尾名、未登録時は「未確認」
    labels = system_folder_labels(app.scopes)
    assert labels["gba"] == "GBA"
    assert labels["sfc"] == "MY_SUPER_LONG_SFC_FOLDER_NAME_2026"
    assert "ngp" not in labels
    assert matrix_cell(app.scopes, [0]) == ("● ON", "on")
    assert matrix_cell(app.scopes, [1]) == ("○ OFF", "off")
    assert matrix_cell(app.scopes, [0, 1]) == ("◐ 一部", "partial")
    assert matrix_cell(app.scopes, [], "未対応") == ("－ 非対応", "unsupported")

    # Issue #33: Home ダッシュボードは反映待ちゼロ時、受信版行を省略する
    left_empty, right_empty, _ = home_dashboard_data(app, None, False, "", 0, [("SD1: 未確認", None)], labels)
    assert any("未実行" in ln for ln in left_empty)
    assert not any("受信版" in ln or "反映待ち" in ln for ln in left_empty)
    assert any("対象機種: 1 / 3 機種" in ln for ln in right_empty)

    # Issue #31: 通常版(google-drive-sync-production)と試験版のアプリ情報差別化
    prod_like = type("_ProdApp", (), {"root": Path("/tmp/google-drive-sync-production"), "profile": {}})()
    prod_info = app_info_rows(prod_like)
    test_info = app_info_rows(app)
    assert not any("本番" in row for row in prod_info), prod_info
    assert any("実行モード  試験環境" == row for row in test_info), test_info

    # UI-03 マトリクス操作 & Issue #32 設定 2x2 全方向操作（上下は列内移動・左右は行内移動）+ フォーカス復帰
    recorded = []

    class RecordingScreen:
        def __init__(self):
            self.api = Mock()

        def draw_view(self, view):
            recorded.append(view)

    screen = RecordingScreen()
    cmds = iter([
        "down", "left", "accept",          # 同期対象 (home -> bottom left -> scopes left GBA)
        "right",                           # 右ペイン (ROM)
        "down",                            # ゲーム内セーブ
        "accept",                          # GBA セーブ (True -> False)
        "details",                         # X -> 範囲の対応付け (scope-path)
        "back",                            # scopes へ戻る (pane=right, sys=gba, right=saves を復元!)
        "down",                            # セーブステート (未対応)
        "accept",                          # 未対応なので拒否
        "back",                            # home へ (data 維持)
        "right", "right", "accept",        # 管理・設定 (bottom: data -> history -> settings)
        "down",                            # 0 -> 1 (同期フォルダ)
        "down",                            # 1 -> 2 (Google Drive)
        "down",                            # 2 -> 3 (ストレージ)
        "accept",                          # ストレージ画面へ
        "back",                            # prefs へ戻る (focus=3 保持)
        "details",                         # X -> アプリ情報 (app-info)
        "back",                            # prefs へ戻る (focus=3 保持)
        "up", "up", "up",                  # 3 -> 0 (同期対象)
        "back",                            # home へ戻る
        "back",                            # 終了
    ])
    screen.api.SDL_PollEvent.side_effect = [True, False] * 60
    with patch("drive_gui.command", side_effect=cmds), patch("drive_gui.sleep"):
        run_gui(screen, app)

    assert app.scopes[2]["enabled"] is False
    titles = [v["title"] for v in recorded]
    layouts = {v["layout"] for v in recorded}
    assert {"home-v2", "scope-split-v3", "v3-menu", "storage-v3", "scroll-text"} <= layouts
    assert "範囲の対応付け" in titles and "アプリ情報" in titles
    assert any(v["hint"] == "未対応の範囲は有効化できません" for v in recorded)
    prefs_seq = [(v["title"], v["focus"]) for v in recorded if v["title"] in ("管理・設定", "ストレージ容量", "アプリ情報")]
    dedup_prefs = []
    for item in prefs_seq:
        if not dedup_prefs or dedup_prefs[-1] != item:
            dedup_prefs.append(item)
    assert dedup_prefs == [
        ("管理・設定", 0), ("管理・設定", 1), ("管理・設定", 2), ("管理・設定", 3),
        ("ストレージ容量", 0), ("管理・設定", 3),
        ("アプリ情報", 0), ("管理・設定", 3),
        ("管理・設定", 2), ("管理・設定", 1), ("管理・設定", 0),
    ], dedup_prefs
    scope_views = [v for v in recorded if v.get("layout") == "scope-split-v3"]
    assert scope_views
    assert any(v.get("pane") == "right" and v.get("right_rows")[v.get("right_focus")]["id"] == "states" for v in scope_views)
    # 反映待ちなし時は home-v2 の操作項目が 4 件、位置カウンターを出力しない
    home_views = [v for v in recorded if v["layout"] == "home-v2"]
    assert home_views[0]["rows"] == ["同期開始", "同期対象", "同期結果・履歴", "管理・設定"]
    assert all("position" not in v for v in recorded)

    # Issue #33: 反映待ちあり時（セーブのみ / ステートのみ / 混在）の表示区別
    save_scope = app.scopes[0] | {"id": "pickles-mgba-saves", "remote": "Gaming/saves/mgba/pickles",
                                 "format": "pickles", "label": "GBA ゲーム内セーブ"}
    state_scope = app.scopes[0] | {"id": "pickles-mgba-states", "remote": "Gaming/states/mgba/pickles",
                                  "format": "pickles", "label": "GBA セーブステート"}
    left_save, _, _ = home_dashboard_data(app, None, False, "", [(save_scope, "r1")], [("SD1: 未確認", None)], labels)
    left_state, _, _ = home_dashboard_data(app, None, False, "", [(state_scope, "r2")], [("SD1: 未確認", None)], labels)
    left_both, _, _ = home_dashboard_data(app, None, False, "", [(save_scope, "r1"), (state_scope, "r2")], [("SD1: 未確認", None)], labels)
    assert any("反映待ち: ゲーム内セーブ 1 件" == ln for ln in left_save), left_save
    assert any("反映待ち: セーブステート 1 件" == ln for ln in left_state), left_state
    assert any("反映待ち: セーブ 1 / ステート 1 件" == ln for ln in left_both), left_both

    write_json(root / "rg35xxh-ui" / "pickles-mgba-saves" / "pickles-received.json",
               {"drive": "local-lab", "sha256": "a" * 64})
    recorded.clear()
    screen2 = RecordingScreen()
    screen2.api.SDL_PollEvent.side_effect = [True, False] * 4
    with patch("drive_gui.command", side_effect=["back"]), patch("drive_gui.sleep"):
        run_gui(screen2, app)
    assert any(
        (v.get("receipt_card") or {}).get("title") == "ゲーム内セーブの反映待ち  1件"
        for v in recorded if v["layout"] == "home-v2"
    )


def sync_monitor_focus_preservation_test(base, rclone):
    lab = base / "lab-mon"
    root = base / "cfg-mon"
    root.mkdir(parents=True)
    (lab / "local" / "roms" / "GBA").mkdir(parents=True, exist_ok=True)
    write_json(root / "profile.json", {
        "model": "rg35xxh", "device": "rg35xxh-mon", "rclone": str(rclone),
        "scopes": [{"id": "roms-gba", "local": str(lab / "local" / "roms" / "GBA"),
                    "remote": "Gaming/roms/gba", "enabled": True, "label": "GBA ROM"}],
    })
    app = App(root, lab=lab, guard=lambda: None)
    write_json(app.report_root / "sync-status.json", {
        "current": {
            "run_id": "r1", "state": "同期中", "started_at": "2026-12-15 09:00", "finished_at": None,
            "summary": "1 件の対象を同期中",
            "scopes": [{"id": "roms-gba", "label": "GBA ROM", "state": "同期中", "stage": "双方向同期中",
                        "started_at": "2026-12-15 09:00", "finished_at": None, "detail": None, "error": None}],
        },
        "previous": None, "last_success_at": None,
    })

    started = ThreadEvent()
    release = ThreadEvent()
    finished = ThreadEvent()

    def slow_sync(progress=lambda text: None):
        progress("1/1 GBA ROM  双方向同期中")
        started.set()
        release.wait(timeout=5)
        finished.set()

    app.sync = slow_sync
    views = []

    class MonScreen:
        def __init__(self):
            self.api = Mock()

        def draw_view(self, view):
            views.append(view)

    screen = MonScreen()
    step = {"i": 0}
    polls = {"n": 0}
    cmds = iter(["accept", "accept", "__WAIT__", "accept", "accept", "back", "back"])

    def poll(_ev):
        polls["n"] += 1
        return polls["n"] % 2 == 1

    def next_cmd(_ev):
        c_val = next(cmds, None)
        if c_val == "__WAIT__":
            assert started.wait(timeout=2)
            return next(cmds)
        if c_val is None:
            if step["i"] == 0:
                release.set()
                assert finished.wait(timeout=2)
                step["i"] = 1
                return None
            if any(v["primary_btn"]["label"] == "同期開始" for v in views if v["layout"] == "home-v2"):
                return "back"
            return None
        return c_val

    screen.api.SDL_PollEvent.side_effect = poll
    with patch("drive_gui.command", side_effect=next_cmd), patch("drive_gui.sleep"):
        run_gui(screen, app)

    assert any(v["layout"] == "dashboard-list" and v["title"] == "同期状況" for v in views)
    # U02: 同期状況行は選択矢印 (draw_list_rows の ▶) と同期状態記号 (◎) を分離し ▶ で重複させない
    mon_views = [v for v in views if v["layout"] == "dashboard-list" and v["title"] == "同期状況"]
    assert mon_views and all(not row.startswith("▶") for row in mon_views[0]["rows"])
    assert any(row.startswith("◎ ") for row in mon_views[0]["rows"])
    assert any(v["title"] == "GBA ROM" for v in views)

    # U06 / Issue #33: Pickles 反映確認画面の簡潔タイトル・セーブ/ステート区別・反映理由説明・情報行区別
    apply_views = []
    class FakeReceipt:
        pass
    app.sync = lambda progress=(lambda text: None): None
    cmds_u6 = iter(["up", "accept", "accept", "back", "back", "back"])
    class _ApplyScreen:
        def __init__(self):
            self.api = Mock()

        def draw_view(self, view):
            apply_views.append(view)

    screen_u6 = _ApplyScreen()
    screen_u6.api.SDL_PollEvent.side_effect = [True, False] * 12
    dummy_scope = app.scopes[0] | {"id": "pickles-mgba-saves", "remote": "Gaming/saves/mgba/pickles",
                                   "format": "pickles", "label": "GBA ゲーム内セーブ"}
    orig_app_scopes = list(app.scopes)
    app.scopes = [dummy_scope]
    app.profile = {**app.profile, "scopes": app.scopes}
    write_json(root / "profile.json", app.profile)
    rec_path = root / "rg35xxh-mon" / "pickles-mgba-saves" / "pickles-received.json"
    write_json(rec_path, {"drive": "local-lab", "sha256": "b" * 64})
    try:
        with patch("drive_gui.command", side_effect=lambda _ev: next(cmds_u6, "back")), patch("drive_gui.sleep"), \
             patch("pickles_apply.preview", return_value=["GBA/sample.srm"]):
            run_gui(screen_u6, app)
    finally:
        rec_path.unlink(missing_ok=True)
        app.scopes = orig_app_scopes
        app.profile = {**app.profile, "scopes": app.scopes}
        write_json(root / "profile.json", app.profile)
    ap_confirm = next((v for v in apply_views if v["title"] == "ゲーム内セーブの反映確認"), None)
    assert ap_confirm is not None, [v["title"] for v in apply_views]
    assert ap_confirm["rows"][1] == "このゲーム内セーブを反映する"
    assert any("誤上書き防止" in r for r in ap_confirm["rows"])
    assert not any("受信版" in v["title"] or any("受信版" in r for r in v["rows"]) for v in apply_views)
    assert ap_confirm["actionable"][:2] == [True, True] and all(not x for x in ap_confirm["actionable"][2:])

    state_views = []
    cmds_st = iter(["up", "accept", "accept", "back", "back", "back"])
    screen_st = _ApplyScreen()
    screen_st.draw_view = state_views.append
    screen_st.api.SDL_PollEvent.side_effect = [True, False] * 12
    state_scope2 = app.scopes[0] | {"id": "pickles-mgba-states", "remote": "Gaming/states/mgba/pickles",
                                    "format": "pickles", "label": "GBA セーブステート"}
    app.scopes = [state_scope2]
    app.profile = {**app.profile, "scopes": app.scopes}
    write_json(root / "profile.json", app.profile)
    rec_state_path = root / "rg35xxh-mon" / "pickles-mgba-states" / "pickles-received.json"
    write_json(rec_state_path, {"drive": "local-lab", "sha256": "c" * 64})
    try:
        with patch("drive_gui.command", side_effect=lambda _ev: next(cmds_st, "back")), patch("drive_gui.sleep"), \
             patch("pickles_apply.preview", return_value=["GBA/sample.state"]):
            run_gui(screen_st, app)
    finally:
        rec_state_path.unlink(missing_ok=True)
    st_list = next((v for v in state_views if v["title"] == "反映待ちのセーブステート"), None)
    st_confirm = next((v for v in state_views if v["title"] == "セーブステートの反映確認"), None)
    assert st_list is not None and st_confirm is not None, [v["title"] for v in state_views]
    assert st_confirm["rows"][1] == "このセーブステートを反映する"


def v3_p1_daily_flow_test(base, rclone):
    """UI v3 P1 日常同期（A 3回開始→進捗→結果→終了）、L/R タブ切替、押下持ち越し抑止を検証する。"""
    import drive_gui
    from drive_gui import CONTROLLER_DOWN, CONTROLLER_UP, KEY_DOWN, KEY_UP, Event
    from drive_sync import SyncLifecycleTracker, durable, write_sync_status

    def _ev(kind, code, repeat=0):
        ev = Event()
        ev.kind = kind
        if kind in (CONTROLLER_DOWN, CONTROLLER_UP):
            ev.controller.button = code
        elif kind in (KEY_DOWN, KEY_UP):
            ev.key.scancode = code
            ev.key.repeat = repeat
        return ev

    lab = base / "lab-v3p1"
    root = base / "cfg-v3p1"
    root.mkdir(parents=True)
    (root / "rclone.conf").touch()
    (lab / "local" / "roms" / "GBA").mkdir(parents=True, exist_ok=True)
    (lab / "local" / "roms" / "GBA" / "a.gba").write_bytes(b"rom-a")
    (lab / "remote" / "Gaming" / "roms" / "gba").mkdir(parents=True, exist_ok=True)
    write_json(root / "profile.json", {
        "model": "rg35xxh", "device": "rg35xxh-p1", "drive": "dest-p1",
        "production_root_id": "dest-p1", "rclone": str(rclone),
        "scopes": [{"id": "roms-gba", "local": str(lab / "local" / "roms" / "GBA"),
                    "remote": "Gaming/roms/gba", "enabled": True, "label": "GBA ROM"}],
    })
    app = App(root, lab=lab, guard=lambda: None)

    # 1. 正常同期：A 1回目で確認 -> X で対象詳細 -> B で確認へ -> A 2回目で進捗へ自動遷移 -> 結果確認中 -> 結果へ自動遷移 -> A 3回目で終了
    views = []
    class _Rec:
        def __init__(self, events=()):
            self.api = Mock()
            self._q = list(events)
            self.api.SDL_PollEvent.side_effect = self._poll
        def _poll(self, ptr):
            if self._q:
                nxt = self._q.pop(0)
                if nxt is None:
                    return 0
                c.memmove(ptr, c.byref(nxt), c.sizeof(Event))
                return 1
            return 0
        def draw_view(self, v):
            views.append(json.loads(json.dumps(v, default=str)))

    # 同期終了直後の自動遷移と押下持ち越し防止を検証
    import time as _p1_t
    _p1_sleep = _p1_t.sleep
    step = {"phase": 0, "polls": 0}
    scr1 = _Rec()
    def p1_poll(ptr):
        step["polls"] += 1
        if step["polls"] >= 700:
            raise RuntimeError(f"v3p1 polls exceeded: {[(v.get('title'), v.get('layout')) for v in views[-5:]]}")
        if scr1._q:
            return scr1._poll(ptr)
        if step["polls"] % 2 == 1 and step["phase"] == 4:
            _p1_sleep(0.01)
        return step["polls"] % 2 == 1
    scr1.api.SDL_PollEvent.side_effect = p1_poll

    def p1_cmd(_e):
        v = views[-1] if views else {}
        if step["phase"] == 0 and v.get("layout") == "home-v2":
            step["phase"] = 1
            return "accept"  # A #1 -> confirm
        if step["phase"] == 1 and v.get("layout") == "confirm-v3":
            step["phase"] = 2
            return "details"  # X -> confirm-targets
        if step["phase"] == 2 and v.get("title") == "同期対象の詳細":
            step["phase"] = 3
            return "back"  # B -> confirm
        if step["phase"] == 3 and v.get("layout") == "confirm-v3":
            step["phase"] = 4
            return "accept"  # A #2 -> sync-progress -> result
        if step["phase"] == 4 and v.get("layout") == "result-v2" and v.get("primary_btn", {}).get("key") == "exit":
            step["phase"] = 5
            return "accept"  # A #3 -> exit
        return None

    with patch("drive_gui.command", side_effect=p1_cmd), patch("drive_gui.sleep"):
        run_gui(scr1, app)

    assert step["phase"] == 5
    layouts_seen = [v.get("layout") for v in views]
    assert "confirm-v3" in layouts_seen
    assert any(v.get("title") == "同期対象の詳細" for v in views)
    assert any(v.get("layout") == "dashboard-list" and v.get("title") == "同期状況" for v in views)
    assert any(v.get("layout") == "dashboard-list" and v.get("v3_confirming") is True for v in views)
    res_views = [v for v in views if v.get("layout") == "result-v2"]
    assert res_views and res_views[-1]["primary_btn"]["key"] == "exit"
    assert res_views[-1]["primary_btn"]["label"] == "終了"
    assert res_views[-1]["controls"][1] == "A 決定   B ホーム"

    # 2. A ボタン長押し（解放なし）は 1 回で止まり、次画面の確定へ持ち越さない
    scr_hold = _Rec([
        _ev(CONTROLLER_DOWN, 0), None,
        _ev(CONTROLLER_DOWN, 0, repeat=0), None,
        _ev(CONTROLLER_UP, 0), None,
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1), None,
        _ev(CONTROLLER_DOWN, 1),
    ])
    views.clear()
    with patch("drive_gui.sleep"):
        run_gui(scr_hold, app)
    assert any(v.get("layout") == "confirm-v3" for v in views)
    assert not any(v.get("layout") == "dashboard-list" for v in views), "押下解放前の持ち越しで同期開始されてはいけません"

    # 3. ホーム「同期結果・履歴」からの L/R タブ切替（端非循環・閲覧専用）
    scr_tab = _Rec([
        _ev(KEY_DOWN, 81), _ev(KEY_UP, 81), None,        # ↓ home.history
        _ev(CONTROLLER_DOWN, 0), _ev(CONTROLLER_UP, 0), None,  # A -> result (browse tab 0)
        _ev(CONTROLLER_DOWN, 9), _ev(CONTROLLER_UP, 9), None,  # L at tab 0 -> 非循環で tab 0 維持
        _ev(CONTROLLER_DOWN, 10), _ev(CONTROLLER_UP, 10), None,  # R -> history tab 1
        _ev(CONTROLLER_DOWN, 10), _ev(CONTROLLER_UP, 10), None,  # R at tab 1 -> 非循環で tab 1 維持
        _ev(CONTROLLER_DOWN, 9), _ev(CONTROLLER_UP, 9), None,   # L -> result tab 0
        _ev(CONTROLLER_DOWN, 1), _ev(CONTROLLER_UP, 1), None,   # B -> home
        _ev(CONTROLLER_DOWN, 1),                                # B -> exit
    ])
    views.clear()
    with patch("drive_gui.sleep"):
        run_gui(scr_tab, app)
    browse_res = [v for v in views if v.get("layout") == "result-v2"]
    browse_hist = [v for v in views if v.get("layout") == "history-v2"]
    assert browse_res and browse_hist
    assert all(v.get("primary_btn", {}).get("key") not in ("exit", "receive") for v in browse_res)
    assert browse_res[0].get("tabs") == [{"key": "result", "label": "最新結果", "active": True}, {"key": "history", "label": "同期履歴", "active": False}]
    assert browse_hist[0].get("tabs") == [{"key": "result", "label": "最新結果", "active": False}, {"key": "history", "label": "同期履歴", "active": True}]


def v3_p2_admin_flow_test(base, executable):
    """UI v3 P2: 管理・設定メニュー、Google Drive メニュー、フォルダのみ表示、ストレージカード、一括再照合を検証する。"""
    import drive_gui
    from drive_browser import Folder, FolderPage

    lab = base / "p2-lab"
    priv = lab / "cfg-p2"
    priv.mkdir(parents=True)
    for d in ("roms/GBA", "roms/SFC"):
        (lab / "local" / d).mkdir(parents=True, exist_ok=True)
    scopes = [
        {"id": "roms-gba", "local": str(lab / "local" / "roms" / "GBA"), "remote": "Gaming/roms/gba", "enabled": True, "label": "GBA ROM"},
        {"id": "roms-sfc", "local": str(lab / "local" / "roms" / "SFC"), "remote": "Gaming/roms/sfc", "enabled": False, "label": "SFC ROM"},
    ]
    (priv / "profile.json").write_text(json.dumps({
        "model": "rg35xxh", "device": "rg35xxh-p2", "rclone": str(executable), "scopes": scopes,
        "production_root_id": "fold-cur",
    }), encoding="utf-8")
    (priv / "rclone.conf").write_text("[drive]\ntype = drive\nscope = drive\nroot_folder_id = fold-cur\n", encoding="utf-8")
    app = App(priv, lab=lab, guard=lambda: None)

    views = []
    class _VRec:
        def __init__(self, n_polls=60):
            self.api = Mock()
            self.api.SDL_PollEvent.side_effect = [True, False] * n_polls
        def draw_view(self, view):
            views.append(view)

    # 1. 管理・設定 5項目順、同期フォルダ->P3既存導線、Google Drive 3項目順、フォルダのみ表示・動的フッター
    folder_root = FolderPage(("id", "my-drive"), (), (Folder("fold-cur", "ROMS_SYNC"),), None)
    seq1 = iter([
        "down", "right", "accept",           # 管理・設定 (home.primary -> home.history -> home.settings)
        "down", "accept", "back",            # 同期フォルダ -> scope-active -> back
        "down", "accept",                    # Google Drive メニュー
        "accept",                            # ファイルブラウザ
        "down", "back",                      # 現在の同期先を開く行へ -> Google Drive
        "back", "back", "back",              # 管理・設定 -> ホーム -> 終了
    ])
    scr1 = _VRec(30)
    with patch("drive_browser.folder_page", return_value=folder_root), \
         patch("drive_gui.Thread") as th, patch("drive_gui.command", side_effect=seq1), patch("drive_gui.sleep"):
        th.side_effect = lambda target, args: Mock(start=lambda: target(*args))
        drive_gui.run(scr1, app)

    prefs_v = next(v for v in views if v.get("title") == "管理・設定")
    assert [it["label"] for it in prefs_v["menu_items"]] == ["同期対象", "同期フォルダ", "Google Drive", "ストレージ", "アプリ情報"]
    gd_v = next(v for v in views if v.get("title") == "Google Drive")
    assert [it["label"] for it in gd_v["menu_items"]] == ["ファイルブラウザ", "アカウント設定", "接続診断"]
    assert any("読み取り専用" in str(v.get("list_lead", "")) for v in views)
    fb_views = [v for v in views if v.get("title", "").startswith("Google Drive  ·  ファイルブラウザ")]
    assert any("A 開く" in str(v.get("controls", "")) for v in fb_views)

    # 2. ストレージカードの未マウント・容量異常(バー非表示)・15%未満注意(禁止非対象)
    obs_test = {
        "items": [
            {"label": "SD1", "status": "ok", "text": "1.0 / 16.0 GiB", "ratio": 0.06, "low": True,
             "free": 1024**3, "total": 16 * 1024**3},
            {"label": "SD2", "status": "unavailable", "text": "容量異常", "ratio": None, "low": False},
        ],
        "any_unavailable": True, "low_labels": ["SD1"],
    }
    mock_sd_app = SimpleNamespace(scopes=[
        {"local": "/mnt/mmc/ROMS/GBA", "remote": "roms/gba"},
        {"local": "/mnt/sdcard/MUOS/bios", "remote": "system"},
    ])
    cards = drive_gui.build_storage_v3_cards(obs_test, app=mock_sd_app)
    assert cards[0]["low"] is True and cards[0]["used_ratio"] is not None
    assert "ROM" in cards[0]["roles_text"]
    assert "BIOS" in cards[1]["roles_text"]
    assert cards[1]["used_ratio"] is None and "バーを表示しません" in cards[1]["note"]

    # 3. scope-bulk-confirm 直前対象変化時の安全再確認ガード
    state = {"phase": 0}
    views.clear()
    def bulk_cmd(_ev):
        v = views[-1] if views else {}
        if state["phase"] == 3:
            return "back"
        if v.get("layout") == "home-v2":
            return "down" if v.get("_focus_id") == "home.primary" else ("left" if v.get("_focus_id") != "home.data" else "accept")
        if v.get("layout") == "scope-split-v3":
            return "tab_next"
        if v.get("title") == "同期対象" and v.get("tabs", [("", False)])[-1][1]:
            return "accept"  # ROM 一括確認へ
        if "一括設定" in v.get("title", ""):
            if state["phase"] == 0 and v.get("focus", 0) == 0:
                app.toggle(0)
                state["phase"] = 1
                return "down"
            if state["phase"] == 1:
                state["phase"] = 2
                return "accept"
            if state["phase"] == 2:
                state["phase"] = 3
                return "back"
        return "back"

    scr_bulk = _VRec(60)
    with patch("drive_gui.command", side_effect=bulk_cmd), patch("drive_gui.sleep"):
        drive_gui.run(scr_bulk, app)
    assert any("変化したため再確認" in str(v.get("hint", "")) for v in views)
    assert app.scopes[0]["enabled"] is False, "直前変化時に一括更新されてはいけません"


def v3_p3_sync_folders_test(base, executable):
    """UI v3 P3: 同期フォルダ対応可視化（一致根拠・OFF過去同期・Pickles bundle分離・混在・未確認・遷移）を検証する。"""
    import drive_gui
    import home_status

    lab = base / "p3-lab"
    priv = lab / "cfg-p3"
    priv.mkdir(parents=True)
    for d in ("roms/GBA", "roms/SFC", "pickles/sram/mgba", "pickles/state/mgba", "artwork/gba/box", "MUOS/bios"):
        (lab / "local" / d).mkdir(parents=True, exist_ok=True)
    scopes = [
        {"id": "bios", "local": str(lab / "local" / "MUOS" / "bios"), "remote": "Gaming/bios", "enabled": True, "label": "共通BIOS"},
        {"id": "roms-gba", "local": str(lab / "local" / "roms" / "GBA"), "remote": "Gaming/roms/gba", "enabled": True, "label": "GBA ROM"},
        {"id": "roms-sfc", "local": str(lab / "local" / "roms" / "SFC"), "remote": "Gaming/roms/sfc", "enabled": False, "label": "SFC ROM"},
        {"id": "pickles-mgba-saves", "local": str(lab / "local" / "pickles" / "sram" / "mgba"), "remote": "Gaming/saves/mgba/pickles", "format": "pickles", "rom_scope": "roms-gba", "enabled": True, "label": "GBA セーブ"},
        {"id": "pickles-mgba-states", "local": str(lab / "local" / "pickles" / "state" / "mgba"), "remote": "Gaming/states/mgba/pickles", "format": "pickles", "rom_scope": "roms-gba", "enabled": False, "label": "GBA ステート"},
        {"id": "artwork-gba-box", "local": str(lab / "local" / "artwork" / "gba" / "box"), "remote": "Gaming/artwork/muos/gba/box", "enabled": True, "label": "GBA 画像 (box)", "files": ["box.png"]},
    ]
    write_json(priv / "profile.json", {
        "model": "rg35xxh", "device": "rg35xxh-p3", "rclone": str(executable), "scopes": scopes,
    })
    app = App(priv, lab=lab, guard=lambda: None)
    dest_id = home_status.expected_destination_id(app)
    app.state_root.mkdir(parents=True, exist_ok=True)

    # 1. baseline.json + synced_scopes のみ (sync-status.json なし) では成功認定・OFF表示を行わない
    b_sfc = app.state_root / "roms-sfc" / "baseline.json"
    b_sfc.parent.mkdir(parents=True, exist_ok=True)
    b_sfc.write_text("{}", encoding="utf-8")
    snap_unrec = home_status.collect_home_snapshot(app)
    ev_unrec = drive_gui.evaluate_sync_folders(app, snap_unrec)
    by_id = {it["scope_id"]: it for it in ev_unrec["items"]}
    assert "roms-sfc" not in by_id, "baseline/synced_scopes のみで OFF 項目を表示してはいけません"
    assert by_id["bios"]["level"] == "muted" and by_id["bios"]["status_text"] == "未確認"

    # 2. current(一部完了/一部停止/一部失敗) + previous(SFC ROM のみ同一同期先・実パス一致完了、ステートは別bundle不一致) + Pickles ライブ受信
    pk_bundle = app.state_root / "pickles-mgba-saves" / "bundle"
    pk_state_bundle_wrong = app.state_root / "other-scope" / "bundle"
    pk_ep_r = str(app.endpoints(scopes[3])[1])
    pk_base_valid = {
        "drive": "local-lab",
        "bundle_sha256": "a" * 64,
        "identity": [scopes[3]["local"], pk_ep_r, 1, "pickles-bundle-v1"],
        "files": {},
    }
    write_json(app.state_root / "pickles-mgba-saves" / "baseline.json", pk_base_valid)
    write_json(app.state_root / "pickles-mgba-saves" / "pickles-received.json", {"drive": "local-lab", "sha256": "a" * 64})
    write_json(app.report_root / "sync-status.json", {
        "current": {
            "run_id": "p3-cur",
            "destination_id": dest_id,
            "state": "停止",
            "stop_phase": "during_sync",
            "started_at": "2026-12-26 19:10",
            "finished_at": "2026-12-26 19:11",
            "duration_sec": 21,
            "summary": "一部停止",
            "scopes": [
                {"id": "bios", "outcome": "synced", "state": "完了",
                 "detail": {"local": scopes[0]["local"], "remote": str(app.lab / "remote" / scopes[0]["remote"])}},
                {"id": "roms-gba", "outcome": "failed", "state": "失敗", "error": "書込に失敗しました"},
                {"id": "pickles-mgba-saves", "outcome": "unchanged", "state": "変更なし", "skipped": True,
                 "detail": {"local": str(pk_bundle), "remote": str(app.lab / "remote" / scopes[3]["remote"])}},
                # artwork-gba-box はわざと detail.remote 不一致にし、緑認定されないことを検証
                {"id": "artwork-gba-box", "outcome": "synced", "state": "完了",
                 "detail": {"local": scopes[5]["local"], "remote": str(app.lab / "remote" / "Gaming/artwork/other")}},
            ],
        },
        "previous": {
            "run_id": "p3-prev",
            "destination_id": dest_id,
            "state": "完了",
            "started_at": "2026-12-25 18:00",
            "finished_at": "2026-12-25 18:01",
            "duration_sec": 12,
            "scopes": [
                {"id": "roms-sfc", "outcome": "synced", "state": "完了",
                 "detail": {"local": scopes[2]["local"], "remote": str(app.lab / "remote" / scopes[2]["remote"])}},
                {"id": "pickles-mgba-states", "outcome": "synced", "state": "完了",
                 "detail": {"local": str(pk_state_bundle_wrong), "remote": str(app.lab / "remote" / scopes[4]["remote"])}},
            ],
        },
        "last_success_at": "2026-12-25 18:01",
    })
    snap_ok = home_status.collect_home_snapshot(app)
    ev_ok = drive_gui.evaluate_sync_folders(app, snap_ok)
    items = {it["scope_id"]: it for it in ev_ok["items"]}
    assert items["bios"]["level"] == "ok" and items["bios"]["status_text"] == "同期完了"
    assert items["roms-gba"]["level"] == "err" and items["roms-gba"]["status_text"] == "同期失敗"
    assert items["roms-sfc"]["enabled"] is False and items["roms-sfc"]["level"] == "muted"
    assert items["roms-sfc"]["status_text"] == "現在対象外"
    assert items["pickles-mgba-saves"]["level"] == "warn" and items["pickles-mgba-saves"]["status_text"] == "反映待ち"
    assert "bundle" not in items["pickles-mgba-saves"]["local_full"]
    assert "tar方式・手動反映" == items["pickles-mgba-saves"]["method_label"]
    assert "pickles-mgba-states" not in items, "別bundleパスのOFF過去実績は除外する必要があります"
    assert items["artwork-gba-box"]["level"] == "muted" and items["artwork-gba-box"]["status_text"] == "未確認"

    # 3. 集約混在（GBA 機種内に err + warn + muted が混在 -> neutral + 内訳）
    all_v = drive_gui.build_sync_folders_all_view(app, snap_ok)
    gba_idx = all_v["_focus_keys"].index("sys:gba")
    assert all_v["folder_items"][gba_idx]["level"] == "neutral"
    assert all_v["folder_items"][gba_idx]["status_text"].startswith("状態混在")
    assert "同期失敗 1" in all_v["folder_items"][gba_idx]["sub_right"]
    assert all_v["folder_items"][gba_idx]["sub_right"].startswith("同期失敗 1")
    grp_gba = drive_gui.build_sync_folders_group_view(app, snap_ok, "sys", "gba", "GBA")
    assert any(fi["sub_right"] == "同期対象" for fi in grp_gba["folder_items"]), grp_gba["folder_items"]

    # 4. destination_id 不一致・最新 unconfirmed 時は previous の成功を緑で代用しない
    write_json(app.report_root / "sync-status-unconfirmed.json", {"run_id": "bad", "started_at": "2026-12-26 19:20"})
    snap_unc = home_status.collect_home_snapshot(app)
    ev_unc = drive_gui.evaluate_sync_folders(app, snap_unc)
    unc_items = {it["scope_id"]: it for it in ev_unc["items"]}
    assert unc_items["bios"]["level"] == "muted" and unc_items["bios"]["status_text"] == "未確認"
    (app.report_root / "sync-status-unconfirmed.json").unlink()

    # 5. 管理・設定 -> 同期フォルダ -> 全体 -> グループ -> 個別詳細の画面遷移とフォーカス復元
    views = []
    class _P3Rec:
        def __init__(self):
            self.api = Mock()
            self.api.SDL_PollEvent.side_effect = [True, False] * 20
        def draw_view(self, view):
            views.append(view)

    seq_p3 = iter([
        "down", "right", "accept",  # 管理・設定
        "down", "accept",           # 同期フォルダ -> sync-folders-all
        "down", "accept",           # ROM -> sync-folders-group
        "accept",                   # GBA ROM -> sync-folder-detail
        "back", "back", "back", "back", "back",
    ])
    with patch("drive_gui.command", side_effect=seq_p3), patch("drive_gui.sleep"):
        drive_gui.run(_P3Rec(), app)
    assert any(v.get("title") == "同期フォルダ" and v.get("layout") == "sync-folders-v3" for v in views)
    assert any(v.get("title", "").startswith("同期フォルダ  ·  ") for v in views)
    det_v = next(v for v in views if v.get("title") == "同期フォルダ詳細")
    assert any("端末保存先（完全パス）" in r for r in det_v["rows"])
    assert not any("最終同期日時" in r for r in det_v["rows"])

    # 6. UI3-IR-M01 / UI3-IR-M02 限定再レビュー 必須5ケース + 正常系非退行
    from types import SimpleNamespace
    rec_path = app.state_root / "pickles-mgba-saves" / "pickles-received.json"
    base_path = app.state_root / "pickles-mgba-saves" / "baseline.json"
    moved_dir = lab / "local" / "pickles" / "sram" / "mgba-moved"
    moved_dir.mkdir(parents=True, exist_ok=True)
    orig_local = scopes[3]["local"]
    status_path = app.report_root / "sync-status.json"
    status_orig = json.loads(status_path.read_text(encoding="utf-8"))

    def _reload_pk(*, local_path=orig_local, enabled_flag=True):
        nonlocal app
        scopes[3]["local"] = local_path
        scopes[3]["enabled"] = enabled_flag
        write_json(priv / "profile.json", {
            "model": "rg35xxh", "device": "rg35xxh-p3", "rclone": str(executable), "scopes": scopes,
        })
        app = App(priv, lab=lab, guard=lambda: None)

    def _write_pk_status(cur_outcome="synced", cur_local=None, prev_outcome="synced", prev_local=None):
        st = json.loads(json.dumps(status_orig))
        for ent in st["current"]["scopes"]:
            if ent["id"] == "pickles-mgba-saves":
                ent["outcome"] = cur_outcome
                ent["state"] = "変更なし" if cur_outcome == "unchanged" else "完了"
                if cur_outcome == "unchanged":
                    ent["skipped"] = True
                else:
                    ent.pop("skipped", None)
                ent["detail"] = {
                    "local": str(cur_local or pk_bundle),
                    "remote": str(app.lab / "remote" / scopes[3]["remote"]),
                }
        st["previous"]["scopes"].append({
            "id": "pickles-mgba-saves",
            "outcome": prev_outcome,
            "state": "変更なし" if prev_outcome == "unchanged" else "完了",
            "detail": {
                "local": str(prev_local or pk_bundle),
                "remote": str(app.lab / "remote" / scopes[3]["remote"]),
            },
        })
        write_json(status_path, st)

    # ケース1: 保存先変更・更新済み baseline・旧成功記録（ON -> 未確認 / bundle+一致baselineのみでも未確認）
    rec_path.unlink()
    _write_pk_status(cur_outcome="synced", cur_local=pk_bundle)
    ev_orig_bundle = {it["scope_id"]: it for it in drive_gui.evaluate_sync_folders(app, home_status.collect_home_snapshot(app))["items"]}
    assert ev_orig_bundle["pickles-mgba-saves"]["level"] == "muted" and ev_orig_bundle["pickles-mgba-saves"]["status_text"] == "未確認"
    assert ev_orig_bundle["bios"]["level"] == "ok" and ev_orig_bundle["roms-sfc"]["status_text"] == "現在対象外"

    _reload_pk(local_path=str(moved_dir), enabled_flag=True)
    moved_base = {
        "drive": "local-lab",
        "bundle_sha256": "a" * 64,
        "identity": [str(moved_dir), str(app.endpoints(scopes[3])[1]), 1, "pickles-bundle-v1"],
        "files": {},
    }
    write_json(base_path, moved_base)
    ev_c1 = {it["scope_id"]: it for it in drive_gui.evaluate_sync_folders(app, home_status.collect_home_snapshot(app))["items"]}
    assert ev_c1["pickles-mgba-saves"]["level"] == "muted" and ev_c1["pickles-mgba-saves"]["status_text"] == "未確認"

    # ケース2: 保存先変更・更新済み baseline・旧 S1 記録（ON -> 未確認）
    _write_pk_status(cur_outcome="unchanged", cur_local=pk_bundle)
    ev_c2 = {it["scope_id"]: it for it in drive_gui.evaluate_sync_folders(app, home_status.collect_home_snapshot(app))["items"]}
    assert ev_c2["pickles-mgba-saves"]["level"] == "muted" and ev_c2["pickles-mgba-saves"]["status_text"] == "未確認"

    # ケース3: 保存先変更・更新済み baseline・旧履歴・OFF（非表示）
    _reload_pk(local_path=str(moved_dir), enabled_flag=False)
    ev_c3 = {it["scope_id"]: it for it in drive_gui.evaluate_sync_folders(app, home_status.collect_home_snapshot(app))["items"]}
    assert "pickles-mgba-saves" not in ev_c3, "管理bundleと更新済みbaselineのみでPickles OFF過去実績を表示してはいけません"

    # M02 基本防御: receipts 取得品質異常 / drive 不一致 / sha256 不一致 / baseline 欠損 / 同期先未確認
    _reload_pk(local_path=orig_local, enabled_flag=True)
    write_json(status_path, status_orig)
    write_json(base_path, pk_base_valid)
    rec_path.write_text("{corrupt", encoding="utf-8")
    snap_bad_rec = home_status.collect_home_snapshot(app)
    assert snap_bad_rec["receipts"]["status"] == "unavailable"
    ev_m02_unavail = {it["scope_id"]: it for it in drive_gui.evaluate_sync_folders(app, snap_bad_rec)["items"]}
    assert ev_m02_unavail["pickles-mgba-saves"]["level"] == "muted" and ev_m02_unavail["pickles-mgba-saves"]["status_text"] == "未確認"
    assert ev_m02_unavail["bios"]["level"] == "ok"

    write_json(rec_path, {"drive": "other-drive-fp", "sha256": "a" * 64})
    ev_m02_drv = {it["scope_id"]: it for it in drive_gui.evaluate_sync_folders(app, home_status.collect_home_snapshot(app))["items"]}
    assert ev_m02_drv["pickles-mgba-saves"]["level"] == "muted" and ev_m02_drv["pickles-mgba-saves"]["status_text"] == "未確認"

    write_json(rec_path, {"drive": "local-lab", "sha256": "b" * 64})
    ev_m02_sha = {it["scope_id"]: it for it in drive_gui.evaluate_sync_folders(app, home_status.collect_home_snapshot(app))["items"]}
    assert ev_m02_sha["pickles-mgba-saves"]["level"] == "muted" and ev_m02_sha["pickles-mgba-saves"]["status_text"] == "未確認"

    write_json(rec_path, {"drive": "local-lab", "sha256": "a" * 64})
    base_path.unlink()
    ev_m02_nobase = {it["scope_id"]: it for it in drive_gui.evaluate_sync_folders(app, home_status.collect_home_snapshot(app))["items"]}
    assert ev_m02_nobase["pickles-mgba-saves"]["level"] == "muted" and ev_m02_nobase["pickles-mgba-saves"]["status_text"] == "未確認"

    # 本番環境模擬: ケース4 (baselineと受信記録の双方が旧端点 / 端点特定不能) および ケース5 (別端点baselineによる成功表示) + 正常ケース
    fp_old = "1" * 64
    fp_cur = "2" * 64
    p_root = base / "p3-prod"
    p_priv = p_root / "cfg"
    p_priv.mkdir(parents=True, exist_ok=True)
    p_scopes = [
        {"id": "bios", "local": "/mnt/mmc/MUOS/bios", "remote": "bios", "enabled": True, "label": "共通BIOS"},
        {"id": "roms-sfc", "local": "/mnt/mmc/ROMS/SFC", "remote": "roms/sfc", "enabled": False, "label": "SFC ROM"},
        {"id": "pickles-mgba-saves", "local": "/mnt/sdcard/MUOS/save/file/mGBA", "remote": "saves/mgba/pickles",
         "format": "pickles", "rom_scope": "roms-sfc", "enabled": True, "label": "GBA セーブ"},
    ]
    (p_priv / "rclone.conf").write_text(
        "[drive]\ntype = drive\nscope = drive\nclient_id = cid\nclient_secret = csec\n"
        "token = {\"access_token\":\"at\"}\nroot_folder_id = folder_prod_cur\n",
        encoding="utf-8",
    )
    if os.name == "posix":
        (p_priv / "rclone.conf").chmod(0o600)

    def _mk_prod_app(part_id, *, pk_enabled=True, pk_local=None):
        p_scopes[2]["enabled"] = pk_enabled
        if pk_local is not None:
            p_scopes[2]["local"] = pk_local
        prof = {
            "model": "rg35xxh", "device": "rg35xxh-p3", "rclone": str(executable),
            "production_root_id": "folder_prod_cur", "scopes": p_scopes,
        }
        if part_id is not None:
            prof["state_partition"] = part_id
        write_json(p_priv / "profile.json", prof)
        st_dir = (p_priv / "destinations" / part_id) if part_id else (p_priv / "rg35xxh-p3")
        rr_dir = st_dir if part_id else p_priv
        return SimpleNamespace(
            root=p_priv, lab=None, scopes=p_scopes, profile=prof,
            device="rg35xxh-p3", production=True, state_root=st_dir, report_root=rr_dir,
        )

    # ケース4a: state_partition=fp_cur に対して baseline・receipt 双方が旧端点 fp_old -> 未確認
    p_app = _mk_prod_app(fp_cur)
    p_app.state_root.mkdir(parents=True, exist_ok=True)
    p_app.report_root.mkdir(parents=True, exist_ok=True)
    p_pk_pair = p_app.state_root / "pickles-mgba-saves"
    p_pk_pair.mkdir(parents=True, exist_ok=True)
    write_json(p_pk_pair / "baseline.json", {
        "drive": fp_old,
        "bundle_sha256": "c" * 64,
        "identity": [p_scopes[2]["local"], p_scopes[2]["remote"], 1, "pickles-bundle-v1"],
        "files": {},
    })
    write_json(p_pk_pair / "pickles-received.json", {"drive": fp_old, "sha256": "c" * 64})
    write_json(p_app.report_root / "sync-status.json", {
        "current": {
            "run_id": "prod-1", "destination_id": fp_cur, "state": "完了",
            "started_at": "2026-12-26 20:00", "finished_at": "2026-12-26 20:01", "duration_sec": 5,
            "scopes": [
                {"id": "bios", "outcome": "synced", "state": "完了",
                 "detail": {"local": p_scopes[0]["local"], "remote": p_scopes[0]["remote"]}},
                {"id": "pickles-mgba-saves", "outcome": "synced", "state": "完了",
                 "detail": {"local": str(p_pk_pair / "bundle"), "remote": p_scopes[2]["remote"]}},
            ],
        },
        "previous": {
            "run_id": "prod-0", "destination_id": fp_cur, "state": "完了",
            "started_at": "2026-12-25 20:00", "finished_at": "2026-12-25 20:01", "duration_sec": 5,
            "scopes": [
                {"id": "roms-sfc", "outcome": "synced", "state": "完了",
                 "detail": {"local": p_scopes[1]["local"], "remote": p_scopes[1]["remote"]}},
            ],
        },
    })
    ev_c4a = {it["scope_id"]: it for it in drive_gui.evaluate_sync_folders(p_app, home_status.collect_home_snapshot(p_app))["items"]}
    assert ev_c4a["pickles-mgba-saves"]["level"] == "muted" and ev_c4a["pickles-mgba-saves"]["status_text"] == "未確認"
    assert ev_c4a["bios"]["level"] == "ok" and ev_c4a["roms-sfc"]["status_text"] == "現在対象外"

    # ケース4b: 現在の端点 fingerprint を特定できない場合（production_root_id のみ）も baseline=receipt 一致だけで反映待ちにしない
    p_app_no_fp = _mk_prod_app(None)
    p_nf_pair = p_app_no_fp.state_root / "pickles-mgba-saves"
    p_nf_pair.mkdir(parents=True, exist_ok=True)
    write_json(p_nf_pair / "baseline.json", {
        "drive": fp_old, "bundle_sha256": "c" * 64,
        "identity": [p_scopes[2]["local"], p_scopes[2]["remote"], 1, "pickles-bundle-v1"], "files": {},
    })
    write_json(p_nf_pair / "pickles-received.json", {"drive": fp_old, "sha256": "c" * 64})
    ev_c4b = {it["scope_id"]: it for it in drive_gui.evaluate_sync_folders(p_app_no_fp, home_status.collect_home_snapshot(p_app_no_fp))["items"]}
    assert ev_c4b["pickles-mgba-saves"]["level"] == "muted" and ev_c4b["pickles-mgba-saves"]["status_text"] == "未確認"

    # M02 本番正常ケース: current fingerprint == baseline.drive == receipt.drive なら反映待ち
    p_app = _mk_prod_app(fp_cur)
    write_json(p_pk_pair / "baseline.json", {
        "drive": fp_cur, "bundle_sha256": "c" * 64,
        "identity": [p_scopes[2]["local"], p_scopes[2]["remote"], 1, "pickles-bundle-v1"], "files": {},
    })
    write_json(p_pk_pair / "pickles-received.json", {"drive": fp_cur, "sha256": "c" * 64})
    ev_prod_ok = {it["scope_id"]: it for it in drive_gui.evaluate_sync_folders(p_app, home_status.collect_home_snapshot(p_app))["items"]}
    assert ev_prod_ok["pickles-mgba-saves"]["level"] == "warn" and ev_prod_ok["pickles-mgba-saves"]["status_text"] == "反映待ち"

    # ケース5: 別端点 baseline による成功表示（受信記録なし + detail.local=物理パス / bundle 双方で別端点 fp_old baseline -> 未確認 / OFF非表示）
    (p_pk_pair / "pickles-received.json").unlink()
    write_json(p_pk_pair / "baseline.json", {
        "drive": fp_old, "bundle_sha256": "c" * 64,
        "identity": [p_scopes[2]["local"], p_scopes[2]["remote"], 1, "pickles-bundle-v1"], "files": {},
    })
    write_json(p_app.report_root / "sync-status.json", {
        "current": {
            "run_id": "prod-2", "destination_id": fp_cur, "state": "完了",
            "started_at": "2026-12-26 20:05", "finished_at": "2026-12-26 20:06", "duration_sec": 4,
            "scopes": [
                {"id": "pickles-mgba-saves", "outcome": "synced", "state": "完了",
                 "detail": {"local": p_scopes[2]["local"], "remote": p_scopes[2]["remote"]}},
            ],
        },
        "previous": None,
    })
    ev_c5_on = {it["scope_id"]: it for it in drive_gui.evaluate_sync_folders(p_app, home_status.collect_home_snapshot(p_app))["items"]}
    assert ev_c5_on["pickles-mgba-saves"]["level"] == "muted" and ev_c5_on["pickles-mgba-saves"]["status_text"] == "未確認"
    p_app_off = _mk_prod_app(fp_cur, pk_enabled=False)
    ev_c5_off = {it["scope_id"]: it for it in drive_gui.evaluate_sync_folders(p_app_off, home_status.collect_home_snapshot(p_app_off))["items"]}
    assert "pickles-mgba-saves" not in ev_c5_off
    # 同条件で物理保存先と現端点 fingerprint が完全一致する場合のみ正常確認（bundle単体は常に未確認）
    p_app = _mk_prod_app(fp_cur, pk_enabled=True)
    write_json(p_pk_pair / "baseline.json", {
        "drive": fp_cur, "bundle_sha256": "c" * 64,
        "identity": [p_scopes[2]["local"], p_scopes[2]["remote"], 1, "pickles-bundle-v1"], "files": {},
    })
    ev_c5_ok = {it["scope_id"]: it for it in drive_gui.evaluate_sync_folders(p_app, home_status.collect_home_snapshot(p_app))["items"]}
    assert ev_c5_ok["pickles-mgba-saves"]["level"] == "ok" and ev_c5_ok["pickles-mgba-saves"]["status_text"] == "同期完了"

    # #44 / 追加要望: 同期フォルダ画面の状態表現統一・IMP02-m01混在見出し・重大状態優先内訳・p2-scopes視認性
    agg_ok_sync = drive_gui._aggregate_sync_folder_items([
        {"level": "ok", "status_key": "synced"},
        {"level": "ok", "status_key": "unchanged"},
    ])
    assert agg_ok_sync == ("ok", "同期完了", "同期完了 1 · 変更なし 1"), agg_ok_sync
    agg_unch = drive_gui._aggregate_sync_folder_items([{"level": "ok", "status_key": "unchanged"}])
    assert agg_unch == ("ok", "変更なし", "変更なし 1"), agg_unch
    agg_warn_mix = drive_gui._aggregate_sync_folder_items([
        {"level": "warn", "status_key": "pending_apply"},
        {"level": "warn", "status_key": "stopped"},
    ])
    assert agg_warn_mix == ("warn", "要確認", "要確認 2"), agg_warn_mix
    agg_err = drive_gui._aggregate_sync_folder_items([{"level": "err", "status_key": "failed"}])
    assert agg_err == ("err", "同期失敗", "同期失敗 1"), agg_err
    agg_run = drive_gui._aggregate_sync_folder_items([{"level": "muted", "status_key": "running"}])
    assert agg_run == ("muted", "同期実行中", "同期実行中 1"), agg_run
    agg_unconf = drive_gui._aggregate_sync_folder_items([
        {"level": "muted", "status_key": "unconfirmed"},
        {"level": "muted", "status_key": "mismatch"},
    ])
    assert agg_unconf == ("muted", "未確認", "未確認 2"), agg_unconf
    # IMP02-m01: muted 混在で無効項目なし(not_synced+not_run)を「対象外」と誤記しない／running+not_syncedは状態混在
    agg_notsync_mix = drive_gui._aggregate_sync_folder_items([
        {"level": "muted", "status_key": "not_synced"},
        {"level": "muted", "status_key": "not_run"},
    ])
    assert agg_notsync_mix == ("muted", "未実行", "未実行 2"), agg_notsync_mix
    agg_run_mix = drive_gui._aggregate_sync_folder_items([
        {"level": "muted", "status_key": "running"},
        {"level": "muted", "status_key": "not_synced"},
    ])
    assert agg_run_mix == ("muted", "状態混在 (2件)", "同期実行中 1 · 未実行 1"), agg_run_mix
    agg_muted_mix = drive_gui._aggregate_sync_folder_items([
        {"level": "muted", "status_key": "unconfirmed"},
        {"level": "muted", "status_key": "not_synced"},
        {"level": "muted", "status_key": "off_synced"},
    ])
    assert agg_muted_mix == ("muted", "未確認含む", "未確認 1 · 未実行 1 · 現在対象外 1"), agg_muted_mix
    agg_all_mix = drive_gui._aggregate_sync_folder_items([
        {"level": "ok", "status_key": "synced"},
        {"level": "muted", "status_key": "unconfirmed"},
        {"level": "err", "status_key": "failed"},
    ])
    assert agg_all_mix == ("neutral", "状態混在 (3件)", "同期失敗 1 · 未確認 1 · 同期完了 1"), agg_all_mix

    fake_api = Mock()
    fake_api.SDL_GetWindowSurface.return_value = object()
    fake_api.SDL_UpdateWindowSurface.return_value = 0
    fake_scope_scr = type("DummyScopeScr", (), {
        "api": fake_api, "window": None, "surface": None,
        "panels": [], "texts": [], "rects": [],
        "draw_chrome": lambda self, *a, **kw: None,
        "draw_v3_tabs": lambda self, *a, **kw: None,
        "measure": lambda self, txt, sz, medium=False: (len(str(txt)) * 8, sz),
        "text": lambda self, x, y, txt, sz, col, max_width=0, medium=False: self.texts.append((str(txt), col)),
        "rect": lambda self, *a, **kw: self.rects.append(a),
    })()
    with patch.object(ui_theme, "draw_panel", side_effect=lambda s, x, y, w, h, fill=None, border=None, border_width=1: s.panels.append((fill, border))):
        ui_theme.Screen.draw_view(fake_scope_scr, {
            "layout": "scope-split-v3",
            "title": "同期対象",
            "tabs": [("機種別", True), ("種別一括", False)],
            "summary_left": "認定 4 項目 · 有効 1 項目",
            "summary_right": "",
            "summary_right_level": "muted",
            "pane": "left",
            "left_items": [{"label": "GBA", "level": "warn", "symbol": "◐", "is_common": False}],
            "left_focus": 0,
            "right_header": "GBA",
            "right_rows": [
                {"label": "ROM", "badge": "ON (1/1)", "level": "ok", "kind": "cat", "actionable": True},
                {"label": "設定", "badge": "未認定", "level": "muted", "kind": "cat", "actionable": False},
            ],
            "right_focus": 0,
            "controls": ("↑↓ 機種", "A 決定"),
        })
    assert ("ON (1/1)", ui_theme.V3_OK) in fake_scope_scr.texts
    assert ("未認定", ui_theme.V3_MUTED_TAG) in fake_scope_scr.texts
    assert any(fill == ui_theme.V3_OK_BADGE_BG for fill, _ in fake_scope_scr.panels)
    assert any(fill == ui_theme.V3_MUTED_BADGE_BG for fill, _ in fake_scope_scr.panels)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", type=Path, required=True)
    args = parser.parse_args()
    ui_theme_and_screen_test()
    with TemporaryDirectory(prefix="uirefresh-", ignore_cleanup_errors=(os.name == "nt")) as tmp:
        base = Path(tmp)
        ui_states_and_matrix_test(base, args.rclone.resolve(strict=True))
        sync_monitor_focus_preservation_test(base, args.rclone.resolve(strict=True))
        v3_p1_daily_flow_test(base, args.rclone.resolve(strict=True))
        v3_p2_admin_flow_test(base, args.rclone.resolve(strict=True))
        v3_p3_sync_folders_test(base, args.rclone.resolve(strict=True))
    print("PASS UI/UX 刷新（共通基盤・ホーム・同期対象・設定・詳細・v3 P1/P2/P3）")


if __name__ == "__main__":
    main()
