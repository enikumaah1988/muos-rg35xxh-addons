"""既存の ui_theme.Screen.draw_view を再利用し、PC 上で 640×480 PNG を出力する最小検証スクリプト。"""
import argparse
import ctypes as c
import os
from pathlib import Path
import struct
import zlib

import drive_gui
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


def representative_views():
    """第1弾反映後（#31〜#33）および S1 結果表記の代表3画面を返す。"""
    return [
        ("home-normal.png", {
            "layout": "home", "title": "メニュー", "mode": "", "badge": "",
            "hint": "", "controls": "↑↓ 選択   A 決定   B 終了",
            "left_lines": ["同期先 ID …12345678  (設定済み)", "最終実行: 完了 (2026-12-16 15:00)", "最終成功: 2026-12-16 15:00"],
            "right_lines": ["対象機種: 4 / 23 機種", "ROM 4 · 保存 8 · 画像 4 · 説明 1", "SD1: 空き 47.5 / 49.5 GiB", "SD2: 空き 110.8 / 115.3 GiB"],
            "bars": [None, None, 0.04, 0.04],
            "rows": ["同期開始", "同期対象", "同期結果", "設定"], "focus": 0, "busy": False,
        }),
        ("prefs-normal.png", {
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
        }),
        ("home-test.png", {
            "layout": "home", "title": "試験用メニュー", "mode": "試験", "badge": "",
            "hint": "変更なし（17 件すべて同期省略）", "hint_level": "ok",
            "controls": "↑↓ 選択   A 決定   B 終了",
            "left_lines": ["ローカル試験  (ローカル試験)", "最終実行: 完了 (2026-12-16 15:05)", "最終成功: 2026-12-16 15:05"],
            "right_lines": ["対象機種: 1 / 23 機種", "ROM 1 · 保存 0 · 画像 0 · 説明 0", "SD1: 未確認", "SD2: 未確認"],
            "bars": [None, None, None, None],
            "rows": ["同期開始", "同期対象", "同期結果", "設定"], "focus": 0, "busy": False,
        }),
    ]


def render_samples(out_dir: Path, *, sdl=None, ttf=None, font_regular=None, font_medium=None):
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    def_sdl, def_ttf, def_reg, def_med = _default_runtime()
    sdl_path = sdl or def_sdl
    ttf_path = ttf or def_ttf
    if font_regular is None:
        reg = def_reg or ui_theme.find_fonts()[0]
    else:
        reg = Path(font_regular)
    if font_medium is None:
        med = def_med or reg
    else:
        med = Path(font_medium)

    api = drive_gui.sdl_api(sdl_path)
    drive_gui.check(api, api.SDL_Init(0x20) == 0)
    win = api.SDL_CreateWindow(b"GoogleDriveSync PC Render", 0, 0, ui_theme.WIDTH, ui_theme.HEIGHT, 0)
    drive_gui.check(api, win)
    outputs = []
    try:
        screen = ui_theme.Screen(api, win, ttf_path, reg, med)
        try:
            for name, view in representative_views():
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
    print("PASS pc_render_check:", ", ".join(p.name for p in outputs))


if __name__ == "__main__":
    main()
