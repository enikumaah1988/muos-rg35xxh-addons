"""GDriveSync 640×480 共通 UI 基盤（カラー・フォント・ヘッダー/フッター・描画部品）。"""
import ctypes as c
import os
from pathlib import Path
import time

WIDTH, HEIGHT = 640, 480
HEADER_HEIGHT = 46
TITLE_TOP = 50
BODY_TOP = 92
HINT_TOP = 416
FOOTER_TOP = 443

# UI-DESIGN-V1 共通カラーパレット（後方互換維持）
BG = (16, 17, 20)
PANEL = (27, 29, 34)
BORDER = (48, 52, 59)
TEXT = (244, 244, 245)
MUTED = (161, 161, 170)
ACCENT = (52, 211, 153)
SEL_BG = (20, 56, 46)
WARN = (251, 191, 36)
ERR = (248, 113, 113)

# UI v3 ブラック＆シルバー共通パレット（UX-04 §5）
V3_BG = (18, 20, 22)
V3_HEADER = (27, 30, 33)
V3_PANEL = (32, 36, 40)
V3_BORDER = (48, 53, 59)
V3_TEXT = (242, 243, 244)
V3_MUTED = (161, 170, 179)
V3_MUTED_TAG = (196, 203, 210)
V3_FOCUS = (225, 229, 231)
V3_FOCUS_TEXT = (32, 37, 42)
V3_FOCUS_SUB = (80, 88, 96)
V3_OK = (127, 211, 173)
V3_WARN = (226, 185, 107)
V3_ERR = (227, 130, 130)
V3_OK_BADGE_BG = (37, 70, 61)
V3_WARN_BADGE_BG = (70, 59, 37)
V3_ERR_BADGE_BG = (71, 43, 45)
V3_MUTED_BADGE_BG = (38, 43, 49)

FONT_SIZES = (14, 16, 18, 20, 22, 24, 28, 46)

REGULAR_FONT_CANDIDATES = (
    "/mnt/mmc/MUOS/PortMaster/pylibs/resources/NotoSansJP-Regular.ttf",
    "/opt/muos/share/emulator/scummvm/Extra/fonts/fonts-cjk/NotoSansJP-Regular.otf",
    "/opt/muos/share/font/internal/Japanese/NotoSansJP-Regular.ttf",
    "/opt/muos/share/font/internal/Japanese/Noto Sans JP.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansJP-VF.ttf",
    "/opt/muos/share/theme/active/font/default.ttf",
    r"C:\Windows\Fonts\YuGothR.ttc",
    r"C:\Windows\Fonts\meiryo.ttc",
    r"C:\Windows\Fonts\msgothic.ttc",
)

MEDIUM_FONT_CANDIDATES = (
    "/opt/muos/share/font/internal/Japanese/NotoSansJP-Medium.ttf",
    "/opt/muos/share/font/internal/Japanese/Noto Sans JP.ttf",
    r"C:\Windows\Fonts\YuGothM.ttc",
)

# 24×24 クラウド＋水平双方向矢印シルエット（gdrivesync-color.svg 準拠）
_LOGO_ROWS = (
    (11, 15, 4), (9, 17, 5), (8, 18, 6), (7, 19, 7),
    (4, 7, 8), (17, 20, 8), (3, 5, 9), (18, 21, 9),
    (2, 4, 10), (19, 22, 10),
    (2, 4, 11), (14, 16, 11), (19, 22, 11),
    (2, 4, 12), (6, 17, 12), (19, 22, 12),
    (3, 5, 13), (14, 16, 13), (19, 21, 13),
    (4, 19, 14),
    (8, 10, 16), (6, 18, 17), (8, 10, 18),
)


class Rect(c.Structure):
    _fields_ = [(name, c.c_int) for name in ("x", "y", "w", "h")]


class Color(c.Structure):
    _fields_ = [(name, c.c_uint8) for name in ("r", "g", "b", "a")]


class Surface(c.Structure):
    _fields_ = [("flags", c.c_uint32), ("format", c.c_void_p)]


def find_fonts(regular_candidates=REGULAR_FONT_CANDIDATES, medium_candidates=MEDIUM_FONT_CANDIDATES):
    """環境内の日本語対応フォント（Regular / Medium）を探索し、Medium 不在時は Regular を返す。"""
    regular = next((Path(p) for p in regular_candidates if Path(p).is_file()), None)
    if regular is None:
        raise FileNotFoundError("日本語フォント（Noto Sans JP 等）が見つかりません")
    medium = next((Path(p) for p in medium_candidates if Path(p).is_file()), regular)
    return regular, medium


def check_sdl(api, valid):
    if not valid:
        raise RuntimeError(api.SDL_GetError().decode(errors="replace"))


def status_color(text):
    """文言の種別に応じた視認色を返す（状態伝達は色単独に頼らない）。"""
    if any(key in text for key in ("エラー", "失敗", "できません", "不正", "破損", "不足", "未解決",
                                   "未認証", "認証設定がありません", "認証がありません")):
        return ERR
    if any(key in text for key in ("警告", "注意", "確認", "停止", "競合", "待ち", "未対応", "一部")):
        return WARN
    return ACCENT


HINT_LEVEL_COLORS = {"ok": ACCENT, "warn": WARN, "err": ERR, "info": MUTED}
LEVEL_COLORS = {"ok": ACCENT, "warn": WARN, "err": ERR, "info": MUTED, "text": TEXT}
V3_LEVEL_COLORS = {
    "ok": V3_OK, "warn": V3_WARN, "err": V3_ERR,
    "info": V3_MUTED, "muted": V3_MUTED, "text": V3_TEXT, "neutral": V3_TEXT,
}


def v3_color(color):
    """互換カラー定数を UI v3 パレットへ写像する。"""
    if color == ACCENT:
        return V3_OK
    if color == WARN:
        return V3_WARN
    if color == ERR:
        return V3_ERR
    if color == MUTED:
        return V3_MUTED
    if color == TEXT:
        return V3_TEXT
    return color


def v3_level_color(level, fallback_text=""):
    if level in V3_LEVEL_COLORS:
        return V3_LEVEL_COLORS[level]
    if fallback_text:
        return v3_color(status_color(fallback_text))
    return V3_TEXT


def level_color(level, fallback_text=""):
    if level in LEVEL_COLORS:
        return LEVEL_COLORS[level]
    if fallback_text:
        return status_color(fallback_text)
    return TEXT


def layout_scroll_lines(measure_wrap_fn, body_blocks, max_width):
    """P2-2: SDL2_ttf 実幅計測を用いて構造化ブロックを表示行リストへ変換する。"""
    visual = []
    for block in body_blocks or ():
        if not block:
            continue
        kind = block[0]
        if kind == "spacer":
            visual.append(("", 14, MUTED, False))
        elif kind == "heading":
            txt = block[1]
            col = v3_level_color(block[2] if len(block) > 2 else "ok", txt)
            for part in measure_wrap_fn(txt, max_width, 16, True):
                visual.append((part, 16, col, True))
        elif kind == "kv":
            k_txt, v_txt = str(block[1]), str(block[2])
            lv = block[3] if len(block) > 3 else "text"
            col = v3_level_color(lv, v_txt)
            joined = f"{k_txt}: {v_txt}" if v_txt != "" else k_txt
            for part in measure_wrap_fn(joined, max_width, 16, False):
                visual.append((part, 16, col, False))
        else:
            txt = str(block[1])
            lv = block[2] if len(block) > 2 else "text"
            col = v3_level_color(lv, txt)
            for part in measure_wrap_fn(txt, max_width, 16, False):
                visual.append((part, 16, col, False))
    return visual


def read_telemetry():
    """ヘッダー表示用のローカル端末情報（時刻・Wi-Fi・電池）を取得する。"""
    clock = time.strftime("%H:%M")
    wifi = "Wi-Fi 未確認"
    try:
        wlan = Path("/sys/class/net/wlan0/operstate")
        if wlan.is_file():
            state = wlan.read_text(encoding="ascii", errors="replace").strip().lower()
            wifi = "Wi-Fi ON" if state == "up" else "Wi-Fi OFF"
    except OSError:
        pass
    battery = "電池 未確認"
    try:
        ps = Path("/sys/class/power_supply")
        if ps.is_dir():
            for dev in sorted(ps.iterdir()):
                cap = dev / "capacity"
                if cap.is_file():
                    pct = cap.read_text(encoding="ascii", errors="replace").strip()
                    st_file = dev / "status"
                    charging = (st_file.is_file() and
                                st_file.read_text(encoding="ascii", errors="replace").strip().lower() == "charging")
                    battery = f"充電 {pct}%" if charging else f"電池 {pct}%"
                    break
    except OSError:
        pass
    return f"{wifi}  ·  {battery}  ·  {clock}"


def draw_panel(screen, x, y, w, h, fill=PANEL, border=BORDER, border_width=1):
    """枠線付きのフラットパネルを描画する（影・グラデーションなし）。"""
    screen.rect(x, y, w, h, border)
    if w > border_width * 2 and h > border_width * 2:
        screen.rect(x + border_width, y + border_width, w - border_width * 2, h - border_width * 2, fill)


def draw_progress_bar(screen, x, y, w, h, ratio, color=ACCENT):
    draw_panel(screen, x, y, w, h, fill=BG, border=BORDER)
    clamped = max(0.0, min(1.0, float(ratio)))
    fill_w = int((w - 2) * clamped)
    if fill_w > 0:
        screen.rect(x + 1, y + 1, fill_w, max(1, h - 2), color)


def draw_cloud_logo(screen, x, y, color=ACCENT):
    for x0, x1, row in _LOGO_ROWS:
        screen.rect(x + x0, y + row, x1 - x0, 1, color)


def safe_text(text):
    return "".join(ch if ch.isprintable() else " " for ch in str(text))


class Screen:
    """SDL2 + SDL2_ttf による 640×480 共通画面レンダラー。"""

    def __init__(self, api, window, library, font, font_medium=None):
        self.api, self.window = api, window
        self.font_regular = Path(font)
        self.font_medium = Path(font_medium or font)
        self.surface = None
        self._telemetry_at = 0.0
        self._telemetry_text = ""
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
        check_sdl(api, self.ttf.TTF_Init() == 0)
        self.fonts = {}
        self.medium_fonts = {}
        medium_path = font_medium or font
        for size in FONT_SIZES:
            reg = self.ttf.TTF_OpenFont(str(font).encode(), size)
            check_sdl(api, reg)
            self.fonts[size] = reg
            if str(medium_path) == str(font):
                self.medium_fonts[size] = reg
            else:
                med = self.ttf.TTF_OpenFont(str(medium_path).encode(), size)
                self.medium_fonts[size] = med or reg

    def close(self):
        seen = set()
        for ptr in [*self.fonts.values(), *self.medium_fonts.values()]:
            if ptr and ptr not in seen:
                seen.add(ptr)
                self.ttf.TTF_CloseFont(ptr)
        self.ttf.TTF_Quit()

    def _font(self, size, medium=False):
        table = self.medium_fonts if medium else self.fonts
        if size in table:
            return table[size]
        nearest = min(table, key=lambda key: abs(key - size))
        return table[nearest]

    def measure(self, text, size=18, medium=False):
        line = safe_text(text)
        if not line:
            return 0, size
        width, height = c.c_int(), c.c_int()
        if self.ttf.TTF_SizeUTF8(self._font(size, medium), line.encode("utf-8"), c.byref(width), c.byref(height)) != 0:
            return len(line) * size, size
        return width.value, height.value

    def truncate(self, text, max_width, size=18, medium=False):
        line = safe_text(text)
        if max_width <= 0 or not line:
            return ""
        w, _ = self.measure(line, size, medium)
        if w <= max_width:
            return line
        trimmed = line
        while trimmed:
            trimmed = trimmed[:-1]
            candidate = (trimmed + "…") if trimmed else ""
            if not candidate:
                return ""
            cw, _ = self.measure(candidate, size, medium)
            if cw <= max_width:
                return candidate
        return ""

    def wrap(self, text, max_width, size=18, medium=False):
        """描画幅計測に基づいて自然な位置で折り返し、末尾の1文字孤立を防ぐ。"""
        line = safe_text(text)
        if max_width <= 0 or not line:
            return [line] if line else [""]
        w, _ = self.measure(line, size, medium)
        if w <= max_width:
            return [line]
        chunks = []
        rest = line
        while rest:
            rw, _ = self.measure(rest, size, medium)
            if rw <= max_width:
                chunks.append(rest)
                break
            hi = len(rest)
            lo = 1
            while lo < hi:
                mid = (lo + hi + 1) // 2
                mw, _ = self.measure(rest[:mid], size, medium)
                if mw <= max_width:
                    lo = mid
                else:
                    hi = mid - 1
            cut = lo
            if len(rest) - cut == 1 and cut > 2:
                cut -= 1
            chunks.append(rest[:cut])
            rest = rest[cut:]
        return chunks or [""]

    def rect(self, x, y, w, h, color):
        if w <= 0 or h <= 0:
            return
        format_ = c.cast(self.surface, c.POINTER(Surface)).contents.format
        pixel = self.api.SDL_MapRGB(format_, *color)
        self.api.SDL_FillRect(self.surface, c.byref(Rect(x, y, w, h)), pixel)

    def text(self, x, y, text, size=18, color=TEXT, max_width=None, medium=False):
        limit = (WIDTH - x - 16) if max_width is None else max_width
        line = self.truncate(text, limit, size, medium)
        if not line:
            return
        font = self._font(size, medium)
        image = self.ttf.TTF_RenderUTF8_Blended(font, line.encode("utf-8"), Color(*color, 255))
        check_sdl(self.api, image)
        try:
            self.api.SDL_UpperBlit(image, None, self.surface, c.byref(Rect(x, y, 0, 0)))
        finally:
            self.api.SDL_FreeSurface(image)

    def _telemetry(self):
        now = time.monotonic()
        if now - self._telemetry_at >= 5.0 or not self._telemetry_text:
            self._telemetry_text = read_telemetry()
            self._telemetry_at = now
        return self._telemetry_text

    def draw_v3_button(self, x, y, w, h, label, *, focused=False, enabled=True, size=18, sublabel=""):
        """UI v3 ブラック＆シルバー共通ボタンを描画する。"""
        if not enabled:
            draw_panel(self, x, y, w, h, fill=V3_PANEL, border=V3_BORDER, border_width=1)
            txt_col, sub_col = V3_MUTED, V3_MUTED
        elif focused:
            draw_panel(self, x, y, w, h, fill=V3_FOCUS, border=V3_FOCUS, border_width=1)
            txt_col, sub_col = V3_FOCUS_TEXT, V3_FOCUS_SUB
        else:
            draw_panel(self, x, y, w, h, fill=V3_PANEL, border=V3_BORDER, border_width=1)
            txt_col, sub_col = V3_TEXT, V3_MUTED
        if sublabel:
            self.text(x + 14, y + 7, label, size, txt_col, max_width=w - 40, medium=focused)
            self.text(x + 14, y + 30, sublabel, 14, sub_col, max_width=w - 40)
            self.text(x + w - 22, y + max(4, (h - 18) // 2), "›", 16, txt_col if focused else V3_MUTED, max_width=16)
        else:
            tw, th = self.measure(label, size, medium=(focused and enabled))
            self.text(max(x + 8, x + (w - tw) // 2), y + max(2, (h - th) // 2),
                      label, size, txt_col, max_width=w - 16, medium=(focused and enabled))

    def draw_hero_badge(self, cx, cy, level, symbol):
        """UI v3 状態アイコンバッジ（背景円＋記号・色単独依存なし）を描画する。"""
        bg_map = {"ok": V3_OK_BADGE_BG, "warn": V3_WARN_BADGE_BG, "err": V3_ERR_BADGE_BG, "running": V3_OK_BADGE_BG}
        fg_map = {"ok": V3_OK, "warn": V3_WARN, "err": V3_ERR, "running": V3_OK}
        bg_col = bg_map.get(level, V3_PANEL)
        fg_col = fg_map.get(level, V3_MUTED)
        r = 22
        for dy in range(-r, r + 1):
            dx = int((r * r - dy * dy) ** 0.5)
            self.rect(cx - dx, cy + dy, dx * 2, 1, bg_col)
        sw, sh = self.measure(symbol, 24, medium=True)
        self.text(cx - sw // 2, cy - sh // 2, symbol, 24, fg_col, max_width=40, medium=True)

    def draw_v3_tabs(self, tabs, y=88):
        """L / R タブバーを描画する（タブ機能がある画面のみ）。"""
        if not tabs:
            return
        draw_panel(self, 24, y, 32, 32, fill=V3_PANEL, border=V3_BORDER)
        self.text(35, y + 6, "L", 14, V3_TEXT, max_width=20, medium=True)
        draw_panel(self, WIDTH - 56, y, 32, 32, fill=V3_PANEL, border=V3_BORDER)
        self.text(WIDTH - 45, y + 6, "R", 14, V3_TEXT, max_width=20, medium=True)
        gap = 8
        total_w = WIDTH - 128
        tw = (total_w - gap * (len(tabs) - 1)) // len(tabs)
        for ti, tab in enumerate(tabs):
            tx = 64 + ti * (tw + gap)
            if isinstance(tab, tuple):
                lbl, active = str(tab[0]), bool(tab[1])
            else:
                lbl, active = str(tab.get("label", "")), bool(tab.get("active"))
            draw_panel(self, tx, y, tw, 32,
                       fill=(V3_FOCUS if active else V3_PANEL),
                       border=(V3_FOCUS if active else V3_BORDER))
            lw, lh = self.measure(lbl, 16, medium=active)
            self.text(max(tx + 6, tx + (tw - lw) // 2), y + max(3, (32 - lh) // 2),
                      lbl, 16, V3_FOCUS_TEXT if active else V3_MUTED, max_width=tw - 12, medium=active)

    def draw_chrome(self, title, mode_text, status_badge, hint, controls, position="", hint_level=None, show_title=True):
        self.rect(0, 0, WIDTH, HEIGHT, V3_BG)
        # 共通ヘッダー（高さ 46px）
        self.rect(0, 0, WIDTH, HEADER_HEIGHT, V3_HEADER)
        self.rect(0, HEADER_HEIGHT - 1, WIDTH, 1, V3_BORDER)
        draw_cloud_logo(self, 16, 11, V3_OK)
        app_title = "GoogleDriveSync"
        app_w, _ = self.measure(app_title, 20, medium=True)
        self.text(46, 11, app_title, 20, V3_TEXT, max_width=200, medium=True)
        badge_x = 46 + min(app_w, 200) + 10
        show_mode = bool(mode_text) and mode_text not in ("本番", "通常")
        if show_mode:
            self.text(badge_x, 15, f"[{mode_text}]", 14, V3_WARN, max_width=70, medium=True)
        tel = self._short_telemetry(self._telemetry())
        tw, _ = self.measure(tel, 14)
        min_tel_x = (badge_x + 56) if show_mode else (badge_x + 4)
        self.text(max(min_tel_x, WIDTH - tw - 16), 15, tel, 14, V3_MUTED, max_width=max(120, WIDTH - min_tel_x - 16))

        # タイトル帯（48..88px）
        if show_title and title:
            title_max_w = 405 if status_badge else 584
            self.text(24, 54, title, 22 if 24 in self.fonts else 20, V3_TEXT, max_width=title_max_w, medium=True)
        if status_badge:
            sw, _ = self.measure(status_badge, 14, medium=True)
            self.text(max(430, WIDTH - sw - 24), 60, status_badge, 14, v3_color(status_color(status_badge)),
                      max_width=190, medium=True)

        # ヒント / メッセージ行（413..439px、上下余白確保）
        if hint:
            hcolor = v3_color(HINT_LEVEL_COLORS.get(hint_level) or status_color(hint))
            draw_panel(self, 20, HINT_TOP - 3, WIDTH - 40, 26, fill=V3_PANEL, border=hcolor)
            self.text(28, HINT_TOP, hint, 14, hcolor, max_width=WIDTH - 56)

        # 共通フッター（443..480px）
        self.rect(0, FOOTER_TOP, WIDTH, 1, V3_BORDER)
        self.rect(0, FOOTER_TOP + 1, WIDTH, HEIGHT - FOOTER_TOP - 1, V3_HEADER)
        if controls is not None:
            if isinstance(controls, (tuple, list)) and len(controls) == 2:
                c_left, c_right = controls
                if c_left:
                    self.text(20, FOOTER_TOP + 10, c_left, 14, V3_MUTED, max_width=340)
                if c_right:
                    rw, _ = self.measure(c_right, 14)
                    self.text(max(300, WIDTH - rw - 20), FOOTER_TOP + 10, c_right, 14, V3_TEXT, max_width=310)
            else:
                self.text(20, FOOTER_TOP + 10, controls, 14, V3_MUTED, max_width=WIDTH - 40)

    def draw_list_rows(self, rows, focus, actionable=None, start_y=BODY_TOP, row_h=38, max_rows=8,
                       row_colors=None, *, v3=False, right_tags=None, row_icons=None):
        if not rows:
            return
        start = max(0, min(focus - max_rows // 2, len(rows) - max_rows))
        for idx, label in enumerate(rows[start:start + max_rows], start=start):
            y = start_y + (idx - start) * (row_h + 4)
            is_action = True if actionable is None else actionable[idx]
            selected = (idx == focus) and is_action
            tag_pair = right_tags[idx] if (right_tags and idx < len(right_tags)) else None
            if v3:
                if selected:
                    fill, border = (V3_FOCUS, V3_FOCUS)
                elif is_action:
                    fill, border = (V3_PANEL, V3_BORDER)
                else:
                    fill, border = (V3_BG, V3_BORDER)
                draw_panel(self, 24, y, WIDTH - 48, row_h, fill=fill, border=border)
                if selected:
                    color = V3_FOCUS_TEXT
                elif row_colors and idx < len(row_colors) and row_colors[idx] is not None:
                    color = v3_color(row_colors[idx])
                elif not is_action:
                    color = V3_MUTED
                else:
                    color = V3_TEXT
                tag_reserved = 0
                if isinstance(tag_pair, tuple) and tag_pair[0]:
                    t_txt, t_col = str(tag_pair[0]), tag_pair[1]
                    tw_tag, _ = self.measure(t_txt, 14, medium=True)
                    tag_reserved = min(190, tw_tag + 18)
                    draw_col = V3_FOCUS_TEXT if selected else (
                        V3_MUTED_TAG if t_col in ("muted", "info")
                        else (v3_level_color(t_col) if isinstance(t_col, str) else v3_color(t_col))
                    )
                    self.text(WIDTH - 38 - min(176, tw_tag), y + max(7, (row_h - 16) // 2),
                              t_txt, 14, draw_col, max_width=176, medium=True)
                icon_kind = row_icons[idx] if (row_icons and idx < len(row_icons)) else None
                text_x = 34
                icon_reserved = 0
                if icon_kind in ("folder", "file"):
                    ix = 34
                    iy = y + max(4, (row_h - 14) // 2)
                    if icon_kind == "folder":
                        t_style = tag_pair[1] if isinstance(tag_pair, tuple) else "info"
                        icol = V3_FOCUS_TEXT if selected else (
                            V3_OK if t_style == "ok" else (V3_WARN if t_style == "warn" else V3_TEXT)
                        )
                        self.rect(ix, iy + 1, 7, 3, icol)
                        self.rect(ix, iy + 3, 15, 10, icol)
                        self.rect(ix + 2, iy + 5, 11, 6, fill)
                    else:
                        icol = V3_FOCUS_TEXT if selected else V3_MUTED
                        self.rect(ix + 2, iy + 1, 11, 12, icol)
                        self.rect(ix + 4, iy + 3, 7, 8, fill)
                        self.rect(ix + 5, iy + 5, 5, 1, icol)
                        self.rect(ix + 5, iy + 8, 4, 1, icol)
                    text_x = 56
                    icon_reserved = 22
                    prefix = ""
                else:
                    prefix = "▶ " if (selected and is_action) else ("· " if not is_action else "  ")
                self.text(text_x, y + max(6, (row_h - 18) // 2), prefix + label, 16, color,
                          max_width=WIDTH - 76 - tag_reserved - icon_reserved, medium=(selected and is_action))
            else:
                if selected:
                    fill, border = (SEL_BG, ACCENT)
                else:
                    fill, border = (PANEL, BORDER) if is_action else (BG, BORDER)
                draw_panel(self, 20, y, WIDTH - 40, row_h, fill=fill, border=border)
                color = TEXT
                if row_colors and idx < len(row_colors) and row_colors[idx] is not None:
                    color = row_colors[idx]
                elif not is_action:
                    color = MUTED
                prefix = "▶ " if (selected and is_action) else ("· " if not is_action else "  ")
                self.text(30, y + max(6, (row_h - 18) // 2), prefix + label, 16, color, max_width=WIDTH - 64,
                          medium=(selected and is_action))
        if v3 and len(rows) > max_rows:
            track_x = WIDTH - 18
            track_h = max(24, max_rows * (row_h + 4) - 4)
            self.rect(track_x, start_y, 3, track_h, V3_BORDER)
            thumb_h = max(16, int(track_h * max_rows / len(rows)))
            max_st = max(1, len(rows) - max_rows)
            thumb_y = start_y + int((track_h - thumb_h) * (start / max_st))
            self.rect(track_x, thumb_y, 3, thumb_h, V3_FOCUS)

    def draw(self, title, rows, focus, status, busy):
        """後方互換の標準リスト描画。"""
        self.surface = self.api.SDL_GetWindowSurface(self.window)
        check_sdl(self.api, self.surface)
        controls = "処理中…" if busy else "↑↓ 選択   A 決定   B 戻る"
        self.draw_chrome(title, "", "", status, controls, "")
        self.draw_list_rows(rows, focus)
        check_sdl(self.api, self.api.SDL_UpdateWindowSurface(self.window) == 0)

    def _short_telemetry(self, tel):
        tw, _ = self.measure(tel, 14)
        if tw <= 292:
            return tel
        compact = tel.replace("Wi-Fi 未確認", "Wi-Fi?").replace("電池 未確認", "電池?")
        if self.measure(compact, 14)[0] <= 292:
            return compact
        return compact.replace("  ·  ", " · ")

    def _draw_home_v2(self, view):
        """UI v3 ブラック＆シルバー同期中心ホーム（640×480）を描画する。"""
        self.rect(0, 0, WIDTH, HEIGHT, V3_BG)

        # ヘッダー (0, 0, 640, 46)
        self.rect(0, 0, WIDTH, HEADER_HEIGHT, V3_HEADER)
        self.rect(0, HEADER_HEIGHT - 1, WIDTH, 1, V3_BORDER)
        draw_cloud_logo(self, 16, 11, V3_OK)
        self.text(46, 11, "GoogleDriveSync", 20, V3_TEXT, max_width=205, medium=True)
        mode_text = view.get("mode", "")
        if bool(mode_text) and mode_text not in ("本番", "通常"):
            self.text(260, 15, f"[{mode_text}]", 14, V3_WARN, max_width=64, medium=True)
        tel = self._short_telemetry(view.get("telemetry") or self._telemetry())
        tw, _ = self.measure(tel, 14)
        self.text(max(332, 624 - tw), 15, tel, 14, V3_MUTED, max_width=292)

        # タイトル（非表示互換保持）／通知ピル
        notice = view.get("notice")
        has_notice = isinstance(notice, dict) and bool(notice.get("text"))
        if has_notice:
            ntext = notice["text"]
            ncolor = v3_color(HINT_LEVEL_COLORS.get(notice.get("level"), ACCENT))
            selectable = bool(notice.get("selectable"))
            nfocused = bool(notice.get("focused"))
            nw, nh = self.measure(ntext, 14, medium=selectable)
            if selectable:
                bw = min(584, nw + 28)
                bx = 612 - bw
                by, bh = 54, 28
                draw_panel(self, bx, by, bw, bh,
                           fill=(V3_FOCUS if nfocused else V3_PANEL),
                           border=(V3_FOCUS if nfocused else ncolor),
                           border_width=1)
                self.text(bx + 14, by + max(3, (bh - nh) // 2), ntext, 14,
                          V3_FOCUS_TEXT if nfocused else ncolor, max_width=bw - 28, medium=nfocused)
            else:
                tx = max(28, (WIDTH - min(584, nw)) // 2)
                self.text(tx, 56, ntext, 14, ncolor, max_width=584)

        # 同期中心ヒーロー状態表示（正常時は設定詳細を並置せず、異常・未確認・反映待ちは明示）
        receipt_card = view.get("receipt_card")
        ban_line = view.get("ban_line", "")
        hero = view.get("v3_hero")
        if not isinstance(hero, dict):
            sc = view.get("status_card", {})
            rhead = sc.get("result_headline", "-")
            hlvl = "warn" if ban_line else ("ok" if "完了" in rhead or "変更なし" in rhead else "warn")
            hicon = "✓" if hlvl == "ok" else "!"
            hero = {
                "level": hlvl, "icon": hicon,
                "headline": rhead.lstrip("✓!×◎?△ "),
                "subline": ban_line or sc.get("result_sub1", ""),
                "subline2": sc.get("result_sub2", ""),
            }

        hero_cy = (118 if receipt_card is None else 108) if not has_notice else (126 if receipt_card is None else 116)
        self.draw_hero_badge(WIDTH // 2, hero_cy, hero.get("level", "info"), hero.get("icon", "!"))
        hline = hero.get("headline", "")
        hsz = 24 if self.measure(hline, 24, True)[0] <= 580 else 20
        hw, _ = self.measure(hline, hsz, True)
        self.text(max(24, (WIDTH - hw) // 2), hero_cy + 28, hline, hsz, V3_TEXT, max_width=592, medium=True)

        sub1 = hero.get("subline", "")
        if sub1:
            sub1_col = V3_ERR if hero.get("level") == "err" else (V3_WARN if hero.get("level") == "warn" else V3_MUTED)
            s1w, _ = self.measure(sub1, 16)
            self.text(max(24, (WIDTH - min(592, s1w)) // 2), hero_cy + 62, sub1, 16, sub1_col, max_width=592)

        sub2 = ban_line if (ban_line and ban_line != sub1) else hero.get("subline2", "")
        if sub2:
            sub2_col = V3_WARN if ban_line and sub2 == ban_line else V3_MUTED
            s2w, _ = self.measure(sub2, 14)
            self.text(max(24, (WIDTH - min(592, s2w)) // 2), hero_cy + 86, sub2, 14, sub2_col, max_width=592)

        # 反映待ちカード（存在時のみ表示）
        if receipt_card is not None:
            rf = bool(receipt_card.get("focused"))
            ry = 244
            if rf:
                draw_panel(self, 28, ry, WIDTH - 56, 54, fill=V3_FOCUS, border=V3_FOCUS, border_width=1)
                rt_col, rs_col, chev_col = V3_FOCUS_TEXT, V3_FOCUS_SUB, V3_FOCUS_TEXT
            else:
                rb = V3_WARN if receipt_card.get("warn") else V3_BORDER
                draw_panel(self, 28, ry, WIDTH - 56, 54, fill=V3_PANEL, border=rb, border_width=1)
                rt_col = v3_color(receipt_card.get("title_color", WARN))
                rs_col = v3_color(receipt_card.get("sub_color", MUTED))
                chev_col = V3_MUTED
            self.text(42, ry + 7, receipt_card.get("title", ""), 16, rt_col, max_width=WIDTH - 108, medium=True)
            self.text(42, ry + 29, receipt_card.get("subtitle", ""), 14, rs_col, max_width=WIDTH - 108)
            self.text(WIDTH - 50, ry + 18, "›", 16, chev_col, max_width=16)

        # 主操作ボタン
        pb = view.get("primary_btn", {})
        pf = bool(pb.get("focused"))
        py, ph = (310, 50) if receipt_card is not None else (276, 54)
        self.draw_v3_button(28, py, WIDTH - 56, ph, pb.get("label", "同期開始"), focused=pf, enabled=True, size=20)

        # 下段ナビ（同期対象 / 同期結果・履歴 / 管理・設定）
        bottom_btns = view.get("bottom_btns", ())
        for btn, bx in zip(bottom_btns, (28, 226, 424)):
            bf = bool(btn.get("focused"))
            be = bool(btn.get("enabled", True))
            self.draw_v3_button(bx, 380, 188, 44, btn.get("label", ""), focused=bf, enabled=be, size=16)

        # フッター (0, 443, 640, 37)
        self.rect(0, FOOTER_TOP, WIDTH, 1, V3_BORDER)
        self.rect(0, FOOTER_TOP + 1, WIDTH, HEIGHT - FOOTER_TOP - 1, V3_HEADER)
        self.text(20, FOOTER_TOP + 10, view.get("footer_left", "↑↓←→ 選択"), 14, V3_MUTED, max_width=320)
        fr = view.get("footer_right", "A 決定　B 終了")
        fw, _ = self.measure(fr, 14)
        self.text(max(300, WIDTH - fw - 20), FOOTER_TOP + 10, fr, 14, V3_TEXT, max_width=324)

    def draw_view(self, view):
        """UI v3 ブラック＆シルバー共通レンダラー（互換レイアウト保持）。"""
        self.surface = self.api.SDL_GetWindowSurface(self.window)
        check_sdl(self.api, self.surface)
        layout = view.get("layout", "list")
        if layout == "home-v2":
            self._draw_home_v2(view)
            check_sdl(self.api, self.api.SDL_UpdateWindowSurface(self.window) == 0)
            return
        rows = view.get("rows", [])
        focus = view.get("focus", 0)
        busy = view.get("busy", False)
        controls = "処理中…" if busy else view.get("controls", "↑↓ 選択   A 決定   B 戻る")
        show_title = not (layout == "result-v2" and not view.get("tabs") and not view.get("status_badge"))
        if view.get("v3_confirming"):
            show_title = False
        self.draw_chrome(
            view.get("title", ""),
            view.get("mode", ""),
            view.get("badge") or view.get("status_badge", ""),
            view.get("hint", ""),
            controls,
            "",
            hint_level=view.get("hint_level"),
            show_title=show_title,
        )

        if layout == "confirm-v3":
            vc = view.get("v3_confirm", {})
            draw_panel(self, 24, 92, 252, 66, fill=V3_PANEL, border=V3_BORDER)
            self.text(34, 102, "この端末", 14, V3_MUTED, max_width=232)
            self.text(34, 124, vc.get("device_label", "RG35XX H"), 18, V3_TEXT, max_width=232, medium=True)

            aw, _ = self.measure("⇄", 24)
            self.text(320 - aw // 2, 110, "⇄", 24, V3_MUTED, max_width=40)

            draw_panel(self, 364, 92, 252, 66, fill=V3_PANEL, border=V3_BORDER)
            self.text(374, 102, "Google Drive", 14, V3_MUTED, max_width=232)
            self.text(374, 124, vc.get("dest_label", "未設定"), 18, V3_TEXT, max_width=232, medium=True)

            self.text(24, 168, "同期対象", 14, V3_MUTED, max_width=140)
            self.text(24, 188, vc.get("target_summary", ""), 20, V3_TEXT, max_width=380, medium=True)
            cnt_txt = vc.get("target_count_text", "")
            cw_t, _ = self.measure(cnt_txt, 20, medium=True)
            self.text(max(420, 616 - cw_t), 188, cnt_txt, 20, V3_TEXT, max_width=190, medium=True)
            self.rect(24, 218, WIDTH - 48, 1, V3_BORDER)

            allow_err = vc.get("allow_err", "")
            if allow_err:
                err_lines = self.wrap(f"開始できません: {allow_err}", WIDTH - 56, 14)
                for ei, el in enumerate(err_lines[:2]):
                    self.text(24, 224 + ei * 20, el, 14, V3_ERR, max_width=WIDTH - 48)
            else:
                self.text(24, 226, vc.get("warning_text", "ゲームを終了してから同期してください。"), 16, V3_WARN, max_width=WIDTH - 48)
                sys_txt = vc.get("sys_names_text", "")
                if sys_txt:
                    self.text(24, 250, f"対象機種: {sys_txt}", 14, V3_MUTED, max_width=WIDTH - 48)

            buttons = view.get("buttons", [])
            btn_specs = ((274, 34, 16), (314, 44, 18), (364, 40, 16))
            for (by, bh, bsz), btn in zip(btn_specs, buttons):
                self.draw_v3_button(24, by, WIDTH - 48, bh, btn.get("label", ""),
                                    focused=bool(btn.get("focused")), enabled=bool(btn.get("enabled", True)), size=bsz)

        elif layout == "apply-confirm-v3":
            va = view.get("v3_apply", {})
            draw_panel(self, 24, 90, WIDTH - 48, 62, fill=V3_PANEL, border=V3_BORDER)
            self.text(36, 98, va.get("scope_label", ""), 14, V3_MUTED, max_width=WIDTH - 72)
            self.text(36, 118, va.get("noun", "ゲーム内セーブ"), 20, V3_TEXT, max_width=WIDTH - 72, medium=True)

            draw_panel(self, 24, 160, WIDTH - 48, 108, fill=V3_PANEL, border=V3_BORDER)
            self.text(36, 168, "対象ゲーム（今回の受信データ）", 14, V3_MUTED, max_width=WIDTH - 72)
            games_list = va.get("games", ())
            if not games_list:
                self.text(36, 194, "対象ゲーム情報なし", 16, V3_MUTED, max_width=WIDTH - 72)
            else:
                for gi, gname in enumerate(games_list[:3]):
                    short_g = str(gname).rsplit("/", 1)[-1]
                    if gi == 2 and len(games_list) > 3:
                        short_g = f"{short_g}  ほか {len(games_list) - 2} 件"
                    self.text(36, 192 + gi * 24, short_g, 16, V3_TEXT, max_width=WIDTH - 72)

            self.text(24, 276, va.get("warn1", ""), 16, V3_WARN, max_width=WIDTH - 48)
            self.text(24, 300, va.get("warn2", ""), 14, V3_MUTED, max_width=WIDTH - 48)

            self.draw_v3_button(24, 330, WIDTH - 48, 44, rows[0] if rows else "戻る",
                                focused=(focus == 0), enabled=True, size=18)
            self.draw_v3_button(24, 382, WIDTH - 48, 46, rows[1] if len(rows) > 1 else "反映する",
                                focused=(focus == 1), enabled=True, size=18)

        elif layout == "home":
            left_lines = view.get("left_lines", [])
            right_lines = view.get("right_lines", [])
            bars = view.get("bars", [])
            card_h = 122 if len(rows) >= 5 else 136
            draw_panel(self, 20, BODY_TOP, 294, card_h, fill=V3_PANEL, border=V3_BORDER)
            draw_panel(self, 326, BODY_TOP, 294, card_h, fill=V3_PANEL, border=V3_BORDER)
            for idx, line in enumerate(left_lines[:4]):
                color = V3_OK if idx == 0 else (V3_TEXT if idx == 1 else V3_MUTED)
                self.text(30, BODY_TOP + 10 + idx * 25, line, 14, color, max_width=274, medium=(idx == 0))
            for idx, line in enumerate(right_lines[:4]):
                color = V3_OK if idx == 0 else (V3_TEXT if idx == 1 else V3_MUTED)
                y_line = BODY_TOP + 10 + idx * 25
                if idx < len(bars) and bars[idx] is not None:
                    self.text(336, y_line, line, 14, V3_TEXT, max_width=190)
                    draw_progress_bar(self, 530, y_line + 4, 78, 10, bars[idx], V3_WARN if bars[idx] > 0.85 else V3_OK)
                else:
                    self.text(336, y_line, line, 14, color, max_width=274, medium=(idx == 0))
            list_top = BODY_TOP + card_h + 10
            row_h = 34 if len(rows) >= 5 else 38
            self.draw_list_rows(rows, focus, start_y=list_top, row_h=row_h, max_rows=5, v3=True)

        elif layout == "matrix":
            top_actions = view.get("top_actions", [])
            top_count = len(top_actions)
            if top_actions:
                btn_w = (WIDTH - 52) // 2
                for aidx, label in enumerate(top_actions[:2]):
                    ax = 20 if aidx == 0 else 20 + btn_w + 12
                    sel = focus == aidx
                    draw_panel(self, ax, BODY_TOP, btn_w, 28,
                               fill=V3_FOCUS if sel else V3_PANEL, border=V3_FOCUS if sel else V3_BORDER)
                    self.text(ax + 8, BODY_TOP + 5, ("▶ " if sel else "  ") + label,
                              14, V3_FOCUS_TEXT if sel else V3_TEXT, max_width=btn_w - 16, medium=sel)

            col_widths = (150, 74, 86, 86, 74, 74)
            col_labels = ("機種", "ROM", "セーブ", "ステート", "画像", "説明")
            header_y = BODY_TOP + (34 if top_actions else 0)
            draw_panel(self, 20, header_y, WIDTH - 40, 26, fill=V3_PANEL, border=V3_BORDER)
            cx = 26
            for label, cw in zip(col_labels, col_widths):
                self.text(cx, header_y + 4, label, 14, V3_MUTED, max_width=cw - 4, medium=True)
                cx += cw

            matrix_rows = view.get("matrix_rows", [])
            col = view.get("col", 0)
            max_vis = 6 if top_actions else 7
            row_step = 37 if top_actions else 36
            row_h = 33
            mat_focus = focus - top_count
            scroll_anchor = max(0, mat_focus)
            start = max(0, min(scroll_anchor - max_vis // 2, max(0, len(matrix_rows) - max_vis)))
            for row_idx in range(start, min(len(matrix_rows), start + max_vis)):
                y = header_y + 30 + (row_idx - start) * row_step
                mrow = matrix_rows[row_idx]
                row_sel = mat_focus == row_idx
                draw_panel(self, 20, y, WIDTH - 40, row_h, fill=V3_PANEL, border=V3_FOCUS if row_sel else V3_BORDER)
                cx = 26
                for cidx, (cell_text, cell_kind) in enumerate(mrow["cells"]):
                    cw = col_widths[cidx]
                    cell_sel = row_sel and col == cidx
                    if cell_sel:
                        self.rect(cx - 2, y + 3, cw - 6, row_h - 6, V3_FOCUS)
                    ccolor = V3_FOCUS_TEXT if cell_sel else {
                        "on": V3_OK, "partial": V3_WARN, "off": V3_TEXT, "unsupported": V3_MUTED, "sys": V3_TEXT,
                    }.get(cell_kind, V3_TEXT)
                    self.text(cx + 2, y + 7, cell_text, 14, ccolor, max_width=cw - 10, medium=cell_sel)
                    cx += cw

            self.text(20, 392, "● ON   ◐ 一部   ○ OFF   － 非対応     横移動で種別選択", 14, V3_MUTED, max_width=WIDTH - 40)

        elif layout == "prefs-grid":
            cards = view.get("cards", [])
            for idx, (label, desc) in enumerate(cards[:4]):
                gx = 20 if idx % 2 == 0 else 326
                gy = BODY_TOP + (idx // 2) * 98
                sel = idx == focus
                draw_panel(self, gx, gy, 294, 88, fill=V3_FOCUS if sel else V3_PANEL, border=V3_FOCUS if sel else V3_BORDER)
                self.text(gx + 14, gy + 14, ("▶ " if sel else "  ") + label, 18,
                          V3_FOCUS_TEXT if sel else V3_TEXT, max_width=266, medium=sel)
                self.text(gx + 14, gy + 48, desc, 14, V3_FOCUS_SUB if sel else V3_MUTED, max_width=266)
            info_lines = view.get("info_lines", [])
            draw_panel(self, 20, BODY_TOP + 204, WIDTH - 40, 108, fill=V3_PANEL, border=V3_BORDER)
            for idx, line in enumerate(info_lines[:4]):
                self.text(32, BODY_TOP + 214 + idx * 23, line, 14, V3_TEXT if idx == 0 else V3_MUTED, max_width=WIDTH - 64)

        elif layout == "result-v2":
            tabs = view.get("tabs")
            tabs = view.get("tabs")
            pbtn = view.get("primary_btn")
            bbtns = view.get("bottom_btns", [])
            chips = view.get("count_chips", [])
            counts_known = view.get("counts_known", True)
            two_rows = counts_known and len(chips) > 4
            has_hint = bool(view.get("hint"))
            compact_res = bool(tabs and two_rows and has_hint)
            if tabs:
                self.draw_v3_tabs(tabs, y=82 if compact_res else 86)
                card_top = 118 if compact_res else 124
            else:
                card_top = 56 if show_title is False else 90
            res = view.get("result_summary", {})
            lvl = res.get("level", "info")
            hcol = v3_level_color(lvl, res.get("headline", ""))
            has_ls = bool(view.get("last_success_inline"))
            if compact_res:
                sum_h = 72 if has_ls else 64
            else:
                sum_h = 78 if (tabs or has_ls) else 80
            draw_panel(self, 24, card_top, WIDTH - 48, sum_h, fill=V3_PANEL,
                       border=(V3_ERR if lvl == "err" else (V3_WARN if lvl == "warn" else V3_BORDER)))
            dur_txt = str(res.get("duration_text", "—"))
            dur_w, _ = self.measure(dur_txt, 18, medium=True)
            dur_cap = "所要時間"
            dc_w, _ = self.measure(dur_cap, 14)
            right_reserved = max(dur_w, dc_w) + 28
            self.text(36, card_top + (5 if compact_res else 7), res.get("headline", "-"), 20, hcol, max_width=WIDTH - 76 - right_reserved, medium=True)
            self.text(36, card_top + (32 if compact_res else 34), res.get("subline", ""), 14, V3_MUTED, max_width=WIDTH - 76 - right_reserved)
            if has_ls:
                self.text(36, card_top + (50 if compact_res else 54), view["last_success_inline"], 14, V3_MUTED, max_width=WIDTH - 76 - right_reserved)
            self.text(max(440, WIDTH - 36 - dc_w), card_top + (6 if compact_res else 8), dur_cap, 14, V3_MUTED, max_width=160)
            self.text(max(440, WIDTH - 36 - dur_w), card_top + (28 if compact_res else 32), dur_txt, 18, V3_TEXT, max_width=160, medium=True)

            chips_top = card_top + sum_h + (4 if compact_res else 6)
            if not counts_known:
                draw_panel(self, 24, chips_top, WIDTH - 48, 48, fill=V3_PANEL, border=V3_WARN)
                self.text(36, chips_top + 14, view.get("counts_unknown_text", "項目別結果は未確認"), 16, V3_WARN, max_width=WIDTH - 72, medium=True)
                reason_top = chips_top + 54
            elif not chips:
                draw_panel(self, 24, chips_top, WIDTH - 48, 48, fill=V3_PANEL, border=V3_BORDER)
                self.text(36, chips_top + 14, view.get("counts_empty_text", "集計対象なし"), 16, V3_MUTED, max_width=WIDTH - 72)
                reason_top = chips_top + 54
            elif not two_rows:
                n = len(chips)
                gap = 8
                cw = (WIDTH - 48 - gap * (n - 1)) // n
                for ci, (clbl, cval, clvl) in enumerate(chips):
                    cx = 24 + ci * (cw + gap)
                    ccol = v3_level_color(clvl, clbl)
                    draw_panel(self, cx, chips_top, cw, 56, fill=V3_PANEL, border=V3_BORDER)
                    self.text(cx + 10, chips_top + 6, clbl, 14, V3_MUTED, max_width=cw - 20)
                    val_size = 20 if self.measure(str(cval), 20, True)[0] <= cw - 20 else 16
                    self.text(cx + 10, chips_top + 26, str(cval), val_size, ccol, max_width=cw - 20, medium=True)
                reason_top = chips_top + 62
            else:
                chip_h = 38 if compact_res else 42
                chip_step = 42 if compact_res else 46
                for row_i in range(2):
                    row_chips = chips[row_i * 4:(row_i + 1) * 4]
                    gap = 8
                    cw = (WIDTH - 48 - gap * 3) // 4
                    cy = chips_top + row_i * chip_step
                    for ci, (clbl, cval, clvl) in enumerate(row_chips):
                        cx = 24 + ci * (cw + gap)
                        ccol = v3_level_color(clvl, clbl)
                        draw_panel(self, cx, cy, cw, chip_h, fill=V3_PANEL, border=V3_BORDER)
                        self.text(cx + 8, cy + (2 if compact_res else 3), clbl, 14, V3_MUTED, max_width=cw - 16)
                        self.text(cx + 8, cy + (18 if compact_res else 20), str(cval), 16, ccol, max_width=cw - 16, medium=True)
                reason_top = chips_top + (chip_step * 2 + 2 if compact_res else 96)

            avail_bottom = (HINT_TOP - 6) if has_hint else 436
            bbtn_h = 30 if has_hint else 32
            pbtn_h = 34 if has_hint else 36
            bbtn_y = avail_bottom - bbtn_h
            if isinstance(pbtn, dict) and bbtns:
                btn_area_top = bbtn_y - 6 - pbtn_h
            elif isinstance(pbtn, dict):
                btn_area_top = avail_bottom - pbtn_h
            elif bbtns:
                btn_area_top = bbtn_y
            else:
                btn_area_top = avail_bottom
            max_reason_h = max(24, btn_area_top - reason_top - 6)
            reason_h = min(max_reason_h, max(46, btn_area_top - reason_top - 6))
            draw_panel(self, 24, reason_top, WIDTH - 48, reason_h, fill=V3_PANEL, border=V3_BORDER)
            r_title = view.get("reason_title", "今回の結果")
            r_tcol = v3_level_color(view.get("reason_level", "text"), r_title)
            self.text(36, reason_top + 6, r_title, 14, r_tcol, max_width=WIDTH - 72, medium=True)
            wrapped_r = self.wrap(view.get("reason_text", ""), WIDTH - 72, 14)
            max_r_lines = max(1, (reason_h - 30) // 20)
            for ri, rline in enumerate(wrapped_r[:max_r_lines]):
                if ri == max_r_lines - 1 and len(wrapped_r) > max_r_lines:
                    rline = self.truncate(rline + "…", WIDTH - 72, 14)
                self.text(36, reason_top + 26 + ri * 20, rline, 14, V3_TEXT, max_width=WIDTH - 72)

            if isinstance(pbtn, dict):
                self.draw_v3_button(24, btn_area_top, WIDTH - 48, pbtn_h, pbtn.get("label", ""),
                                    focused=bool(pbtn.get("focused")), enabled=bool(pbtn.get("enabled", True)), size=16)

            if bbtns:
                bn = len(bbtns)
                bw = (WIDTH - 48 - 8 * (bn - 1)) // bn
                for bi, bb in enumerate(bbtns[:2]):
                    bx = 24 + bi * (bw + 8)
                    self.draw_v3_button(bx, bbtn_y, bw, bbtn_h, bb.get("label", ""),
                                        focused=bool(bb.get("focused")), enabled=bool(bb.get("enabled", True)), size=16)

        elif layout == "history-v2":
            tabs = view.get("tabs")
            if tabs:
                self.draw_v3_tabs(tabs, y=86)
                card_top = 124
            else:
                card_top = 88
            draw_panel(self, 24, card_top, WIDTH - 48, 50, fill=V3_PANEL, border=V3_BORDER)
            self.text(36, card_top + 6, "最終成功日時", 14, V3_MUTED, max_width=240)
            self.text(36, card_top + 24, view.get("last_success_text", "確認済み成功記録なし"),
                      16, v3_level_color(view.get("last_success_level", "text")), max_width=310, medium=True)
            dlbl = "同期先"
            dw, _ = self.measure(dlbl, 14)
            self.text(max(360, WIDTH - 36 - dw), card_top + 6, dlbl, 14, V3_MUTED, max_width=240)
            dname = str(view.get("dest_text", "未設定"))
            dname_tr = self.truncate(dname, 250, 16)
            dnw, _ = self.measure(dname_tr, 16)
            self.text(max(350, WIDTH - 36 - dnw), card_top + 24, dname_tr, 16, V3_TEXT, max_width=250)

            hdr_y = card_top + 58
            self.text(36, hdr_y, "日時", 14, V3_MUTED, max_width=210)
            self.text(285, hdr_y, "所要時間", 14, V3_MUTED, max_width=110)
            rhdr = "結果"
            rw_h, _ = self.measure(rhdr, 14)
            self.text(WIDTH - 36 - rw_h, hdr_y, rhdr, 14, V3_MUTED, max_width=120)

            list_top = hdr_y + 22
            hrows = view.get("history_rows", [])
            if not hrows:
                draw_panel(self, 24, list_top, WIDTH - 48, 88, fill=V3_PANEL, border=V3_BORDER)
                self.text(36, list_top + 20, view.get("empty_message", "同期履歴はありません"), 18, V3_MUTED, max_width=WIDTH - 72)
                if view.get("empty_sub"):
                    self.text(36, list_top + 50, view["empty_sub"], 14, V3_MUTED, max_width=WIDTH - 72)
            else:
                for idx, hrow in enumerate(hrows[:4]):
                    hy = list_top + idx * 58
                    act_ok = bool(hrow.get("actionable", True))
                    sel = (idx == focus) and act_ok
                    draw_panel(self, 24, hy, WIDTH - 48, 52,
                               fill=(V3_FOCUS if sel else V3_PANEL),
                               border=(V3_FOCUS if sel else V3_BORDER),
                               border_width=1)
                    prefix = "▶ " if sel else ("  " if act_ok else "· ")
                    tcol = V3_FOCUS_TEXT if sel else (V3_TEXT if act_ok else V3_MUTED)
                    scol = V3_FOCUS_SUB if sel else V3_MUTED
                    self.text(36, hy + 6, prefix + hrow.get("when", "—"), 16, tcol, max_width=245, medium=sel)
                    if hrow.get("tag"):
                        self.text(54, hy + 28, hrow["tag"], 14, scol, max_width=220)
                    self.text(285, hy + 15, hrow.get("duration", "—"), 16, tcol, max_width=95)
                    rtxt = f"{hrow.get('icon', '')} {hrow.get('result_text', '')}".strip()
                    rcol = V3_FOCUS_TEXT if sel else v3_level_color(hrow.get("level", "text"), rtxt)
                    rtw, _ = self.measure(rtxt, 16, medium=True)
                    self.text(max(385, WIDTH - 36 - rtw), hy + 15, rtxt, 16, rcol, max_width=225, medium=True)

        elif layout == "scroll-text":
            buttons = view.get("buttons", [])
            has_hint = bool(view.get("hint"))
            btn_h = (len(buttons) * 38 + 6) if buttons else 0
            avail_bottom = (HINT_TOP - 6) if has_hint else (FOOTER_TOP - 6)
            body_top = BODY_TOP - 4
            body_h = max(84, avail_bottom - body_top - btn_h)
            draw_panel(self, 24, body_top, WIDTH - 48, body_h, fill=V3_PANEL, border=V3_BORDER)

            max_text_w = WIDTH - 80
            visual = layout_scroll_lines(self.wrap, view.get("body_blocks", ()), max_text_w)
            line_h = 22
            vis_lines = max(1, (body_h - 14) // line_h)
            max_scroll = max(0, len(visual) - vis_lines)
            scroll = max(0, min(int(view.get("scroll", 0)), max_scroll))
            view["_scroll_meta"] = {"total": len(visual), "visible": vis_lines, "max_scroll": max_scroll, "scroll": scroll}

            for vi, (vtxt, vsize, vcol, vmed) in enumerate(visual[scroll:scroll + vis_lines]):
                if vtxt:
                    self.text(36, body_top + 8 + vi * line_h, vtxt, vsize, v3_color(vcol), max_width=max_text_w, medium=vmed)

            if max_scroll > 0:
                track_x = WIDTH - 34
                track_y = body_top + 8
                track_h = body_h - 16
                self.rect(track_x, track_y, 4, track_h, V3_BORDER)
                thumb_h = max(16, int(track_h * vis_lines / max(1, len(visual))))
                thumb_y = track_y + int((track_h - thumb_h) * (scroll / max_scroll))
                self.rect(track_x, thumb_y, 4, thumb_h, V3_FOCUS)

            if buttons:
                btn_y0 = body_top + body_h + 6
                for bi, btn in enumerate(buttons):
                    by = btn_y0 + bi * 38
                    bf = bool(btn.get("focused"))
                    be = bool(btn.get("enabled", True))
                    self.draw_v3_button(24, by, WIDTH - 48, 34, btn.get("label", ""),
                                        focused=bf, enabled=be, size=16)

        elif layout == "dashboard-list":
            if view.get("v3_confirming"):
                self.draw_hero_badge(WIDTH // 2, 130, "warn", "!")
                h1 = "結果を確認しています"
                h1w, _ = self.measure(h1, 24, True)
                self.text((WIDTH - h1w) // 2, 168, h1, 24, V3_TEXT, max_width=580, medium=True)
                s1 = "今回の同期記録を照合中です"
                s1w, _ = self.measure(s1, 16)
                self.text((WIDTH - s1w) // 2, 204, s1, 16, V3_MUTED, max_width=580)
                self.rect(28, 240, WIDTH - 56, 1, V3_BORDER)
                u1 = "項目別結果は未確認"
                u1w, _ = self.measure(u1, 18)
                self.text((WIDTH - u1w) // 2, 266, u1, 18, V3_WARN, max_width=580)
                check_sdl(self.api, self.api.SDL_UpdateWindowSurface(self.window) == 0)
                return

            summary = view.get("summary_lines", [])
            chips = view.get("progress_chips")
            bar = view.get("progress_bar")
            panel_h = (122 if chips is not None else 92) if (summary or chips is not None) else 0
            if summary or chips is not None:
                draw_panel(self, 24, BODY_TOP, WIDTH - 48, panel_h, fill=V3_PANEL, border=V3_BORDER)
                if chips is not None:
                    ratio_txt = view.get("progress_ratio_text") or view.get("progress_head", "同期の準備中")
                    self.text(36, BODY_TOP + 8, ratio_txt, 22 if 22 in self.fonts else 20,
                              v3_level_color(view.get("progress_level", "ok"), ratio_txt),
                              max_width=320, medium=True)
                    el_txt = view.get("progress_elapsed", "")
                    if el_txt:
                        ew, _ = self.measure(el_txt, 14)
                        self.text(max(360, WIDTH - 36 - ew), BODY_TOP + 12, el_txt, 14, V3_MUTED, max_width=180)
                    if bar is not None:
                        draw_progress_bar(self, 36, BODY_TOP + 40, WIDTH - 72, 10, bar, V3_OK)
                    detail_line = view.get("progress_detail", "")
                    if detail_line:
                        self.text(36, BODY_TOP + 56, detail_line, 14, V3_TEXT, max_width=WIDTH - 72)
                    cx = 36
                    cy = BODY_TOP + 78
                    for clbl, cval, clvl in chips[:8]:
                        chip_str = f"{clbl} {cval}"
                        cw, _ = self.measure(chip_str, 14, medium=True)
                        if cx + cw + 12 > WIDTH - 32:
                            cx = 36
                            cy += 20
                            if cy > BODY_TOP + 104:
                                break
                        self.text(cx, cy, chip_str, 14, v3_level_color(clvl, clbl), max_width=240, medium=True)
                        cx += cw + 14
                else:
                    summary_max_w = (WIDTH - 150) if bar is not None else (WIDTH - 64)
                    expanded = []
                    for idx, line in enumerate(summary):
                        for part in self.wrap(line, summary_max_w, 14):
                            expanded.append((idx == 0, part))
                    for r_idx, (is_head, line) in enumerate(expanded[:3]):
                        y_line = BODY_TOP + 8 + r_idx * 24
                        lcolor = v3_color(status_color(line)) if is_head else V3_TEXT
                        self.text(36, y_line, line, 14, lcolor, max_width=summary_max_w)
                    if bar is not None:
                        draw_progress_bar(self, WIDTH - 140, BODY_TOP + 12, 108, 12, bar, V3_OK)
            top_y = BODY_TOP + panel_h + (8 if (summary or chips is not None) else 0)
            avail_bottom = (HINT_TOP - 6) if view.get("hint") else (FOOTER_TOP - 6)
            avail_h = avail_bottom - top_y
            row_h = 34
            max_rows = max(3, (avail_h + 4) // (row_h + 4))
            self.draw_list_rows(rows, focus, actionable=view.get("actionable"), start_y=top_y,
                                row_h=row_h, max_rows=max_rows, row_colors=view.get("row_colors"), v3=True)

        elif layout == "v3-menu":
            banner = view.get("menu_banner")
            list_top = BODY_TOP
            if isinstance(banner, list) and banner:
                bh = 52 if len(banner) >= 2 else 34
                draw_panel(self, 24, BODY_TOP, WIDTH - 48, bh, fill=V3_PANEL, border=V3_BORDER)
                for bi, bentry in enumerate(banner[:2]):
                    if isinstance(bentry, tuple):
                        blbl, blvl = bentry[0], bentry[1]
                    else:
                        blbl, blvl = str(bentry), "muted"
                    self.text(36, BODY_TOP + 6 + bi * 22, blbl, 14,
                              v3_level_color(blvl, blbl), max_width=WIDTH - 72)
                list_top = BODY_TOP + bh + 8
            items = view.get("menu_items", [])
            avail_bottom = (HINT_TOP - 6) if view.get("hint") else (FOOTER_TOP - 6)
            n_items = len(items)
            if n_items:
                gap = 6
                raw_rh = (avail_bottom - list_top + gap) // max(1, n_items) - gap
                row_h = max(44, min(66, raw_rh))
                max_vis = max(3, (avail_bottom - list_top + gap) // (row_h + gap))
                start = max(0, min(focus - max_vis // 2, n_items - max_vis))
                for idx in range(start, min(n_items, start + max_vis)):
                    item = items[idx]
                    iy = list_top + (idx - start) * (row_h + gap)
                    is_act = bool(item.get("actionable", True))
                    sel = (idx == focus) and is_act
                    draw_panel(self, 24, iy, WIDTH - 48, row_h,
                               fill=(V3_FOCUS if sel else V3_PANEL),
                               border=(V3_FOCUS if sel else V3_BORDER))
                    tcol = V3_FOCUS_TEXT if sel else (V3_TEXT if is_act else V3_MUTED)
                    scol = V3_FOCUS_SUB if sel else V3_MUTED
                    rtag = item.get("tag", "")
                    tag_w = 0
                    if rtag:
                        tw_m, _ = self.measure(rtag, 14, medium=True)
                        tag_w = min(190, tw_m + 14)
                        rcol = V3_FOCUS_TEXT if sel else v3_level_color(item.get("tag_level", "muted"), rtag)
                        self.text(WIDTH - 38 - min(176, tw_m), iy + 10, rtag, 14, rcol, max_width=176, medium=True)
                    prefix = "▶ " if sel else "  "
                    if row_h >= 48 and item.get("desc"):
                        self.text(36, iy + 6, prefix + item.get("label", ""), 16, tcol,
                                  max_width=WIDTH - 76 - tag_w, medium=sel)
                        self.text(52, iy + 27, item.get("desc", ""), 14, scol, max_width=WIDTH - 92)
                    else:
                        self.text(36, iy + max(6, (row_h - 18) // 2), prefix + item.get("label", ""),
                                  16, tcol, max_width=WIDTH - 76 - tag_w, medium=sel)

        elif layout == "scope-split-v3":
            tabs = view.get("tabs")
            if tabs:
                self.draw_v3_tabs(tabs, y=86)
            sum_y = 122 if tabs else BODY_TOP
            sum_left = view.get("summary_left", "")
            sum_right = view.get("summary_right", "")
            sum_rlevel = view.get("summary_right_level", "muted")
            draw_panel(self, 24, sum_y, WIDTH - 48, 28, fill=V3_PANEL, border=V3_BORDER)
            self.text(34, sum_y + 5, sum_left, 14, V3_TEXT, max_width=360)
            if sum_right:
                srw, _ = self.measure(sum_right, 14, medium=True)
                self.text(max(390, WIDTH - 34 - srw), sum_y + 5, sum_right, 14,
                          v3_level_color(sum_rlevel, sum_right), max_width=215, medium=True)

            pane_y = sum_y + 34
            avail_bottom = (HINT_TOP - 6) if view.get("hint") else (FOOTER_TOP - 6)
            pane_h = max(140, avail_bottom - pane_y)
            pane = view.get("pane", "left")
            left_x, left_w = 24, 184
            right_x, right_w = 216, 400
            draw_panel(self, left_x, pane_y, left_w, pane_h, fill=V3_PANEL,
                       border=V3_FOCUS if pane == "left" else V3_BORDER)
            draw_panel(self, right_x, pane_y, right_w, pane_h, fill=V3_PANEL,
                       border=V3_FOCUS if pane == "right" else V3_BORDER)

            self.text(left_x + 10, pane_y + 6, "対象機種", 14, V3_MUTED, max_width=left_w - 20, medium=True)
            right_hdr = view.get("right_header", "データ種別")
            self.text(right_x + 12, pane_y + 6, right_hdr, 14, V3_TEXT if pane == "right" else V3_MUTED,
                      max_width=right_w - 24, medium=True)
            self.rect(left_x + 4, pane_y + 26, left_w - 8, 1, V3_BORDER)
            self.rect(right_x + 4, pane_y + 26, right_w - 8, 1, V3_BORDER)

            row_h, step = 32, 35
            inner_y = pane_y + 31
            max_vis = max(3, (pane_y + pane_h - 6 - inner_y + 3) // step)

            left_items = view.get("left_items", [])
            left_idx = int(view.get("left_focus", 0))
            if left_items:
                l_start = max(0, min(left_idx - max_vis // 2, len(left_items) - max_vis))
                for li in range(l_start, min(len(left_items), l_start + max_vis)):
                    item = left_items[li]
                    ly = inner_y + (li - l_start) * step
                    is_sys_sel = (li == left_idx)
                    is_real_focus = is_sys_sel and (pane == "left")
                    if is_real_focus:
                        draw_panel(self, left_x + 5, ly, left_w - 14, row_h, fill=V3_FOCUS, border=V3_FOCUS)
                        lcol = V3_FOCUS_TEXT
                        dot_col = V3_FOCUS_TEXT
                        pfx = "▶ "
                    elif is_sys_sel:
                        draw_panel(self, left_x + 5, ly, left_w - 14, row_h, fill=(44, 50, 56), border=V3_BORDER)
                        self.rect(left_x + 5, ly + 3, 3, row_h - 6, V3_FOCUS)
                        lcol = V3_TEXT
                        ilvl = item.get("level", "muted")
                        dot_col = V3_MUTED_TAG if ilvl in ("muted", "info") else v3_level_color(ilvl)
                        pfx = "▌ "
                    else:
                        lcol = V3_TEXT if not item.get("is_common") else V3_OK
                        ilvl = item.get("level", "muted")
                        dot_col = V3_MUTED_TAG if ilvl in ("muted", "info") else v3_level_color(ilvl)
                        pfx = "  "
                    dot = item.get("symbol", "○")
                    self.text(left_x + left_w - 26, ly + 7, dot, 14, dot_col, max_width=18, medium=True)
                    self.text(left_x + 10, ly + 7, pfx + item.get("label", ""), 14, lcol,
                              max_width=left_w - 40, medium=is_sys_sel)
                if len(left_items) > max_vis:
                    tx = left_x + left_w - 6
                    th = pane_h - 38
                    self.rect(tx, inner_y, 3, th, V3_BORDER)
                    bh = max(14, int(th * max_vis / len(left_items)))
                    by = inner_y + int((th - bh) * (l_start / max(1, len(left_items) - max_vis)))
                    self.rect(tx, by, 3, bh, V3_FOCUS)

            right_rows = view.get("right_rows", [])
            right_idx = int(view.get("right_focus", 0))
            if right_rows:
                r_start = max(0, min(right_idx - max_vis // 2, len(right_rows) - max_vis))
                for ri in range(r_start, min(len(right_rows), r_start + max_vis)):
                    rit = right_rows[ri]
                    ry = inner_y + (ri - r_start) * step
                    is_act = bool(rit.get("actionable", True))
                    is_rfoc = (ri == right_idx) and (pane == "right")
                    if is_rfoc:
                        draw_panel(self, right_x + 6, ry, right_w - 16, row_h, fill=V3_FOCUS, border=V3_FOCUS)
                        rlbl_col = V3_FOCUS_TEXT
                        rtag_col = V3_FOCUS_TEXT
                        rpfx = "▶ "
                    else:
                        if rit.get("kind") == "action":
                            draw_panel(self, right_x + 6, ry, right_w - 16, row_h, fill=V3_BG, border=V3_BORDER)
                        rlbl_col = V3_TEXT if is_act else V3_MUTED_TAG
                        rlvl = rit.get("level", "muted")
                        rtag_col = V3_MUTED_TAG if rlvl in ("muted", "info") else v3_level_color(rlvl)
                        rpfx = "  " if is_act else "· "
                    btxt = rit.get("badge", "")
                    bw = 0
                    if btxt:
                        bw_m, _ = self.measure(btxt, 14, medium=True)
                        tw_lim = min(136, bw_m)
                        bw = tw_lim + 18
                        tx_tag = right_x + right_w - 20 - tw_lim
                        if not is_rfoc:
                            bg_map = {
                                "ok": V3_OK_BADGE_BG,
                                "warn": V3_WARN_BADGE_BG,
                                "err": V3_ERR_BADGE_BG,
                            }
                            tbg = bg_map.get(rit.get("level", "muted"), V3_MUTED_BADGE_BG)
                            draw_panel(self, tx_tag - 7, ry + 5, tw_lim + 14, row_h - 10, fill=tbg, border=V3_BORDER)
                        self.text(tx_tag, ry + 7, btxt, 14, rtag_col, max_width=136, medium=True)
                    self.text(right_x + 12, ry + 7, rpfx + rit.get("label", ""), 14,
                              rlbl_col, max_width=right_w - 34 - bw, medium=is_rfoc)
                if len(right_rows) > max_vis:
                    tx = right_x + right_w - 7
                    th = pane_h - 38
                    self.rect(tx, inner_y, 3, th, V3_BORDER)
                    bh = max(14, int(th * max_vis / len(right_rows)))
                    by = inner_y + int((th - bh) * (r_start / max(1, len(right_rows) - max_vis)))
                    self.rect(tx, by, 3, bh, V3_FOCUS)

        elif layout == "storage-v3":
            cards = view.get("storage_cards", [])
            card_y = BODY_TOP
            card_h = 148
            for ci, sc in enumerate(cards[:2]):
                cy = card_y + ci * (card_h + 12)
                st_key = sc.get("status", "unmounted")
                brd = V3_WARN if (st_key == "unavailable" or sc.get("low")) else V3_BORDER
                draw_panel(self, 24, cy, WIDTH - 48, card_h, fill=V3_PANEL, border=brd)
                self.text(36, cy + 10, f"{sc.get('label', '')}  ({sc.get('mount_path', '')})",
                          18, V3_TEXT, max_width=360, medium=True)
                st_txt = sc.get("status_text", "")
                st_lvl = "ok" if (st_key == "ok" and not sc.get("low")) else ("warn" if (sc.get("low") or st_key == "unavailable") else "muted")
                sw_m, _ = self.measure(st_txt, 14, medium=True)
                self.text(max(390, WIDTH - 36 - sw_m), cy + 13, st_txt, 14,
                          v3_level_color(st_lvl, st_txt), max_width=200, medium=True)
                ratio_val = sc.get("used_ratio")
                if ratio_val is not None:
                    bar_col = V3_WARN if sc.get("low") else V3_OK
                    draw_progress_bar(self, 36, cy + 44, WIDTH - 72, 12, ratio_val, bar_col)
                    self.text(36, cy + 64, sc.get("detail_text", ""), 16, V3_TEXT, max_width=WIDTH - 72, medium=True)
                else:
                    self.text(36, cy + 52, sc.get("detail_text", ""), 16, V3_MUTED, max_width=WIDTH - 72)
                if sc.get("note"):
                    self.text(36, cy + 92, sc["note"], 14, V3_WARN if sc.get("low") else V3_MUTED, max_width=WIDTH - 72)
                roles = sc.get("roles_text", "")
                if roles:
                    self.text(36, cy + 116, roles, 14, V3_MUTED, max_width=WIDTH - 72)

        elif layout == "sync-folders-v3":
            ep = view.get("endpoints", {})
            draw_panel(self, 24, 90, 272, 42, fill=V3_PANEL, border=V3_BORDER)
            self.text(34, 94, "muOS 側", 14, V3_MUTED, max_width=100)
            self.text(34, 110, ep.get("device_label", "RG35XX H"), 14, V3_TEXT, max_width=252, medium=True)
            aw, _ = self.measure("⇄", 20, medium=True)
            self.text(320 - aw // 2, 100, "⇄", 20, V3_MUTED, max_width=32, medium=True)
            draw_panel(self, 344, 90, 272, 42, fill=V3_PANEL, border=V3_BORDER)
            self.text(354, 94, "Google Drive 側", 14, V3_MUTED, max_width=140)
            self.text(354, 110, ep.get("dest_label", "未設定"), 14, V3_TEXT, max_width=252, medium=True)

            lead = view.get("folder_lead", "")
            if lead:
                self.text(24, 136, lead, 14, V3_MUTED, max_width=WIDTH - 48)

            hdr_y = 158
            self.rect(24, hdr_y, WIDTH - 48, 22, V3_HEADER)
            self.text(34, hdr_y + 2, "muOS", 14, V3_MUTED, max_width=180, medium=True)
            self.text(229, hdr_y + 2, "⇄", 14, V3_MUTED, max_width=24)
            self.text(260, hdr_y + 2, "Google Drive", 14, V3_MUTED, max_width=200, medium=True)
            rh_t = "状態"
            rh_w, _ = self.measure(rh_t, 14, medium=True)
            self.text(WIDTH - 34 - rh_w, hdr_y + 2, rh_t, 14, V3_MUTED, max_width=100, medium=True)

            items = view.get("folder_items", [])
            start_y = 184
            avail_bottom = (HINT_TOP - 6) if view.get("hint") else (FOOTER_TOP - 6)
            row_h, step = 48, 53
            max_vis = max(3, (avail_bottom - start_y + 5) // step)
            if not items:
                draw_panel(self, 24, start_y, WIDTH - 48, 76, fill=V3_PANEL, border=V3_BORDER)
                self.text(36, start_y + 14, view.get("empty_title", "表示できる同期フォルダはありません"),
                          16, V3_WARN, max_width=WIDTH - 72, medium=True)
                if view.get("empty_sub"):
                    self.text(36, start_y + 42, view["empty_sub"], 14, V3_MUTED, max_width=WIDTH - 72)
            else:
                start = max(0, min(focus - max_vis // 2, len(items) - max_vis))
                for idx in range(start, min(len(items), start + max_vis)):
                    it = items[idx]
                    ry = start_y + (idx - start) * step
                    is_act = bool(it.get("actionable", True))
                    sel = (idx == focus) and is_act
                    lvl = it.get("level", "muted")
                    arrow_col = V3_TEXT if lvl == "neutral" else v3_level_color(lvl)
                    draw_panel(self, 24, ry, WIDTH - 48, row_h,
                               fill=(V3_FOCUS if sel else (V3_PANEL if is_act else V3_BG)),
                               border=(V3_FOCUS if sel else V3_BORDER))
                    tcol = V3_FOCUS_TEXT if sel else (V3_TEXT if is_act else V3_MUTED)
                    scol = V3_FOCUS_SUB if sel else V3_MUTED

                    st_txt = str(it.get("status_text", ""))
                    st_w, _ = self.measure(st_txt, 14, medium=True)
                    pill_w = min(156, st_w + 14)
                    pill_x = WIDTH - 32 - pill_w
                    pill_bg = V3_PANEL if sel else {
                        "ok": V3_OK_BADGE_BG, "warn": V3_WARN_BADGE_BG, "err": V3_ERR_BADGE_BG,
                    }.get(lvl, V3_BG)
                    draw_panel(self, pill_x, ry + 4, pill_w, 22, fill=pill_bg, border=V3_BORDER if not sel else V3_PANEL)
                    self.text(pill_x + 7, ry + 6, st_txt, 14, arrow_col, max_width=pill_w - 14, medium=True)

                    pfx = "▶ " if sel else ("  " if is_act else "· ")
                    self.text(32, ry + 5, pfx + str(it.get("left_text", "")), 14, tcol, max_width=190, medium=sel)

                    if sel:
                        draw_panel(self, 226, ry + 4, 24, 22, fill=V3_PANEL, border=V3_PANEL)
                    self.text(230, ry + 4, "⇄", 16, arrow_col, max_width=20, medium=True)

                    right_avail = max(80, pill_x - 262)
                    self.text(256, ry + 5, str(it.get("right_text", "")), 14, tcol, max_width=right_avail)

                    sub_l = str(it.get("sub_left", ""))
                    sl_m, _ = self.measure(sub_l, 14)
                    sub_r = str(it.get("sub_right", ""))
                    sub_rw = 0
                    if sub_r:
                        sr_m, _ = self.measure(sub_r, 14)
                        max_sr = max(210, min(340, WIDTH - 86 - min(sl_m, 260)))
                        sub_rw = min(max_sr + 10, sr_m + 10)
                        self.text(WIDTH - 34 - min(max_sr, sr_m), ry + 26, sub_r, 14, scol, max_width=max_sr)
                    self.text(44, ry + 26, sub_l, 14, scol,
                              max_width=WIDTH - 86 - sub_rw)

                if len(items) > max_vis:
                    tx = WIDTH - 18
                    th = max(24, max_vis * step - 5)
                    self.rect(tx, start_y, 3, th, V3_BORDER)
                    bh = max(16, int(th * max_vis / len(items)))
                    by = start_y + int((th - bh) * (start / max(1, len(items) - max_vis)))
                    self.rect(tx, by, 3, bh, V3_FOCUS)

        else:
            tabs = view.get("tabs")
            list_top = BODY_TOP
            if tabs:
                self.draw_v3_tabs(tabs, y=86)
                list_top = 122
            if view.get("summary_left") or view.get("summary_right"):
                draw_panel(self, 24, list_top, WIDTH - 48, 28, fill=V3_PANEL, border=V3_BORDER)
                if view.get("summary_left"):
                    self.text(34, list_top + 5, view["summary_left"], 14, V3_TEXT, max_width=360)
                if view.get("summary_right"):
                    sr = view["summary_right"]
                    srw, _ = self.measure(sr, 14, medium=True)
                    self.text(max(390, WIDTH - 34 - srw), list_top + 5, sr, 14,
                              v3_level_color(view.get("summary_right_level", "muted"), sr), max_width=215, medium=True)
                list_top += 34
            if view.get("list_lead"):
                self.text(24, list_top, view["list_lead"], 16, v3_color(view.get("list_lead_color", WARN)), max_width=WIDTH - 48)
                list_top += 28
            avail_bottom = (HINT_TOP - 4) if view.get("hint") else (FOOTER_TOP - 6)
            row_h = 38 if (avail_bottom - list_top) >= 240 else 34
            max_rows = max(3, (avail_bottom - list_top + 4) // (row_h + 4))
            self.draw_list_rows(rows, focus, actionable=view.get("actionable"), start_y=list_top,
                                row_h=row_h, max_rows=max_rows, row_colors=view.get("row_colors"),
                                v3=True, right_tags=view.get("right_tags"), row_icons=view.get("row_icons"))

        check_sdl(self.api, self.api.SDL_UpdateWindowSurface(self.window) == 0)
