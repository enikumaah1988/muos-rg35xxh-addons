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

# UI-DESIGN-V1 共通カラーパレット
BG = (16, 17, 20)
PANEL = (27, 29, 34)
BORDER = (48, 52, 59)
TEXT = (244, 244, 245)
MUTED = (161, 161, 170)
ACCENT = (52, 211, 153)
SEL_BG = (20, 56, 46)
WARN = (251, 191, 36)
ERR = (248, 113, 113)

FONT_SIZES = (14, 16, 18, 20, 22, 24, 28)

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
            col = level_color(block[2] if len(block) > 2 else "ok", txt)
            for part in measure_wrap_fn(txt, max_width, 16, True):
                visual.append((part, 16, col, True))
        elif kind == "kv":
            k_txt, v_txt = str(block[1]), str(block[2])
            lv = block[3] if len(block) > 3 else "text"
            col = level_color(lv, v_txt)
            joined = f"{k_txt}: {v_txt}" if v_txt != "" else k_txt
            for part in measure_wrap_fn(joined, max_width, 16, False):
                visual.append((part, 16, col, False))
        else:
            txt = str(block[1])
            lv = block[2] if len(block) > 2 else "text"
            col = level_color(lv, txt)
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

    def draw_chrome(self, title, mode_text, status_badge, hint, controls, position="", hint_level=None):
        self.rect(0, 0, WIDTH, HEIGHT, BG)
        # 共通ヘッダー（高さ 46px）
        self.rect(0, 0, WIDTH, HEADER_HEIGHT, PANEL)
        self.rect(0, HEADER_HEIGHT - 1, WIDTH, 1, BORDER)
        draw_cloud_logo(self, 16, 11, ACCENT)
        app_title = "GoogleDriveSync"
        app_w, _ = self.measure(app_title, 20, medium=True)
        self.text(46, 11, app_title, 20, TEXT, max_width=200, medium=True)
        badge_x = 46 + min(app_w, 200) + 10
        show_mode = bool(mode_text) and mode_text not in ("本番", "通常")
        if show_mode:
            self.text(badge_x, 15, f"[{mode_text}]", 14, WARN, max_width=70)
        tel = self._telemetry()
        tw, _ = self.measure(tel, 14)
        min_tel_x = (badge_x + 56) if show_mode else (badge_x + 4)
        self.text(max(min_tel_x, WIDTH - tw - 16), 15, tel, 14, MUTED, max_width=max(120, WIDTH - min_tel_x - 16))

        # タイトル帯（48..88px）
        title_max_w = 405 if status_badge else 600
        self.text(20, 54, title, 22 if 24 in self.fonts else 20, ACCENT, max_width=title_max_w, medium=True)
        if status_badge:
            sw, _ = self.measure(status_badge, 14, medium=True)
            self.text(max(430, WIDTH - sw - 20), 60, status_badge, 14, status_color(status_badge), max_width=190, medium=True)

        # ヒント / メッセージ行（413..439px、上下余白確保）
        if hint:
            hcolor = HINT_LEVEL_COLORS.get(hint_level) or status_color(hint)
            draw_panel(self, 18, HINT_TOP - 3, WIDTH - 36, 26, fill=PANEL, border=hcolor)
            self.text(26, HINT_TOP, hint, 14, hcolor, max_width=WIDTH - 52)

        # 共通フッター（443..480px）
        self.rect(0, FOOTER_TOP, WIDTH, 1, BORDER)
        self.rect(0, FOOTER_TOP + 1, WIDTH, HEIGHT - FOOTER_TOP - 1, PANEL)
        if controls is not None:
            if isinstance(controls, (tuple, list)) and len(controls) == 2:
                c_left, c_right = controls
                if c_left:
                    self.text(20, FOOTER_TOP + 10, c_left, 14, MUTED, max_width=360)
                if c_right:
                    rw, _ = self.measure(c_right, 14)
                    self.text(max(320, WIDTH - rw - 20), FOOTER_TOP + 10, c_right, 14, MUTED, max_width=280)
            else:
                self.text(20, FOOTER_TOP + 10, controls, 14, MUTED, max_width=WIDTH - 40)

    def draw_list_rows(self, rows, focus, actionable=None, start_y=BODY_TOP, row_h=38, max_rows=8,
                       row_colors=None):
        if not rows:
            return
        start = max(0, min(focus - max_rows // 2, len(rows) - max_rows))
        for idx, label in enumerate(rows[start:start + max_rows], start=start):
            y = start_y + (idx - start) * (row_h + 4)
            is_action = True if actionable is None else actionable[idx]
            selected = idx == focus
            if selected:
                fill, border = (SEL_BG, ACCENT) if is_action else (PANEL, MUTED)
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
        """UI-DESIGN-V2-PHASE1-REVIEW (UX-M06) に準拠した 640×480 Phase 1 ホームを描画する。"""
        self.rect(0, 0, WIDTH, HEIGHT, BG)

        # ヘッダー (0, 0, 640, 44)
        self.rect(0, 0, WIDTH, 44, PANEL)
        self.rect(0, 43, WIDTH, 1, BORDER)
        draw_cloud_logo(self, 16, 10, ACCENT)
        self.text(46, 10, "GoogleDriveSync", 20, TEXT, max_width=205, medium=True)
        mode_text = view.get("mode", "")
        if bool(mode_text) and mode_text not in ("本番", "通常"):
            self.text(260, 14, f"[{mode_text}]", 14, WARN, max_width=64, medium=True)
        tel = self._short_telemetry(view.get("telemetry") or self._telemetry())
        tw, _ = self.measure(tel, 14)
        self.text(max(332, 624 - tw), 14, tel, 14, MUTED, max_width=292)

        # タイトル帯 (16, 44, 608, 39)
        self.text(16, 51, view.get("title", "メニュー"), 22, TEXT, max_width=190, medium=True)
        notice = view.get("notice")
        if isinstance(notice, dict) and notice.get("text"):
            ntext = notice["text"]
            ncolor = HINT_LEVEL_COLORS.get(notice.get("level"), ACCENT)
            selectable = bool(notice.get("selectable"))
            nfocused = bool(notice.get("focused"))
            nw, nh = self.measure(ntext, 14, medium=selectable)
            if selectable:
                bw = min(403, nw + 24)
                bx = 624 - bw
                by, bh = 49, 28
                draw_panel(self, bx, by, bw, bh,
                           fill=(SEL_BG if nfocused else PANEL),
                           border=(ACCENT if nfocused else ncolor),
                           border_width=(2 if nfocused else 1))
                self.text(bx + 12, by + max(3, (bh - nh) // 2), ntext, 14,
                          TEXT if nfocused else ncolor, max_width=bw - 24, medium=nfocused)
            else:
                tx = max(221, 624 - min(403, nw))
                self.text(tx, 54, ntext, 14, ncolor, max_width=403)

        # 状態カード (16, 85, 608, 108/132)
        sc = view.get("status_card", {})
        ban_line = view.get("ban_line", "")
        card_h = 132 if ban_line else 108
        card_border = {"err": ERR, "warn": WARN}.get(sc.get("border_level"), BORDER)
        draw_panel(self, 16, 85, 608, card_h, fill=PANEL, border=card_border)
        self.text(30, 92, "同期先", 14, MUTED, max_width=252)
        self.text(30, 111, sc.get("dest_name", "未設定"), 20, TEXT, max_width=252, medium=True)
        self.text(30, 138, sc.get("auth_line", ""), 14, sc.get("auth_color", MUTED), max_width=252)
        self.text(30, 158, sc.get("conn_line", ""), 14, sc.get("conn_color", MUTED), max_width=252)
        self.rect(293, 96, 1, 81, BORDER)
        self.text(309, 92, sc.get("right_caption", "最終実行結果"), 14, MUTED, max_width=301)
        self.text(309, 111, sc.get("result_headline", "-"), 20, sc.get("result_color", TEXT), max_width=301, medium=True)
        self.text(309, 138, sc.get("result_sub1", ""), 14, TEXT, max_width=301)
        if sc.get("result_sub2"):
            self.text(309, 158, sc["result_sub2"], 14, MUTED, max_width=301)
        if ban_line:
            self.rect(30, 184, 580, 1, BORDER)
            self.text(30, 192, ban_line, 16, sc.get("ban_color", WARN), max_width=580, medium=True)

        # 中段左右カード
        receipt_card = view.get("receipt_card")
        mid_y = 225 if ban_line else 201
        mid_end = 319 if receipt_card is not None else 347
        mid_h = mid_end - mid_y
        compact = mid_h <= 100

        dc = view.get("data_card", {})
        draw_panel(self, 16, mid_y, 300, mid_h, fill=PANEL, border=BORDER)
        self.text(29, mid_y + (5 if compact else 8), dc.get("title", "同期するデータ"), 16, TEXT, max_width=274, medium=True)
        row_ys = (mid_y + 27, mid_y + 47, mid_y + 67) if compact else (mid_y + 36, mid_y + 60, mid_y + 84)
        for ry, (k_txt, v_txt, v_col) in zip(row_ys, dc.get("rows", ())):
            self.text(29, ry, k_txt, 14, TEXT, max_width=165)
            vw, _ = self.measure(v_txt, 14)
            self.text(max(198, 301 - vw), ry, v_txt, 14, v_col, max_width=103)

        stc = view.get("storage_card", {})
        draw_panel(self, 324, mid_y, 300, mid_h, fill=PANEL, border=(WARN if stc.get("warn") else BORDER))
        self.text(338, mid_y + (5 if compact else 8), "SDカード空き容量", 16, TEXT, max_width=272, medium=True)
        sd_label_ys = (mid_y + 27, mid_y + 57) if compact else (mid_y + 36, mid_y + 76)
        sd_bar_ys = (mid_y + 48, mid_y + 78) if compact else (mid_y + 59, mid_y + 99)
        for ly, by, item in zip(sd_label_ys, sd_bar_ys, stc.get("items", ())):
            sd_col = WARN if (item.get("low") or item.get("status") == "unavailable") else TEXT
            self.text(338, ly, item.get("label_text", item.get("label", "")), 14, sd_col, max_width=145)
            val_txt = item.get("value_text", "")
            vw, _ = self.measure(val_txt, 14)
            self.text(max(430, 610 - vw), ly, val_txt, 14, sd_col if item.get("low") else MUTED, max_width=180)
            ratio = item.get("ratio")
            if ratio is not None:
                bar_col = WARN if item.get("low") else ACCENT
                self.rect(338, by, 272, 4, BORDER)
                fill_w = int(272 * max(0.0, min(1.0, float(ratio))))
                if fill_w > 0:
                    self.rect(338, by, fill_w, 4, bar_col)

        # 反映待ちカード (325..367)
        if receipt_card is not None:
            rf = bool(receipt_card.get("focused"))
            rb = ACCENT if rf else (WARN if receipt_card.get("warn") else BORDER)
            draw_panel(self, 16, 325, 608, 42, fill=(SEL_BG if rf else PANEL), border=rb, border_width=(2 if rf else 1))
            self.text(30, 326, receipt_card.get("title", ""), 16,
                      receipt_card.get("title_color", ACCENT), max_width=580, medium=(rf or bool(receipt_card.get("warn"))))
            self.text(30, 345, receipt_card.get("subtitle", ""), 14, receipt_card.get("sub_color", MUTED), max_width=580)

        # 主操作 (20px 優先)
        pb = view.get("primary_btn", {})
        pf = bool(pb.get("focused"))
        py, ph = (373, 32) if receipt_card is not None else (355, 50)
        draw_panel(self, 16, py, 608, ph, fill=(SEL_BG if pf else PANEL),
                   border=(ACCENT if pf else BORDER), border_width=(2 if pf else 1))
        plabel = pb.get("label", "同期開始")
        pw, pgh = self.measure(plabel, 20, medium=True)
        self.text(max(24, 320 - pw // 2), py + max(2, (ph - pgh) // 2), plabel, 20, TEXT, max_width=592, medium=True)

        # 下段ナビ (y=413, h=31)
        for btn, bx in zip(view.get("bottom_btns", ()), (16, 221, 426)):
            bf = bool(btn.get("focused"))
            be = bool(btn.get("enabled", True))
            fill = BG if not be else (SEL_BG if bf else PANEL)
            border = BORDER if not be else (ACCENT if bf else BORDER)
            bw_px = 2 if (be and bf) else 1
            draw_panel(self, bx, 413, 198, 31, fill=fill, border=border, border_width=bw_px)
            blabel = btn.get("label", "")
            tw_b, th_b = self.measure(blabel, 18, medium=bf)
            self.text(max(bx + 6, bx + (198 - tw_b) // 2), 413 + max(2, (31 - th_b) // 2),
                      blabel, 18, MUTED if not be else TEXT, max_width=186, medium=bf)

        # フッター (0, 452, 640, 28)
        self.rect(0, 452, WIDTH, 1, BORDER)
        self.rect(0, 453, WIDTH, 27, PANEL)
        self.text(16, 457, view.get("footer_left", "↑↓←→ 選択"), 14, MUTED, max_width=280)
        fr = view.get("footer_right", "A 決定　B 終了")
        fw, _ = self.measure(fr, 14)
        self.text(max(300, 624 - fw), 457, fr, 14, MUTED, max_width=324)

    def draw_view(self, view):
        """UI-DESIGN-V1 / Phase 1 V2 に基づく画面種別ごとのレイアウトを描画する。"""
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
        self.draw_chrome(
            view.get("title", ""),
            view.get("mode", ""),
            view.get("badge") or view.get("status_badge", ""),
            view.get("hint", ""),
            controls,
            "",
            hint_level=view.get("hint_level"),
        )

        if layout == "home":
            left_lines = view.get("left_lines", [])
            right_lines = view.get("right_lines", [])
            bars = view.get("bars", [])
            card_h = 122 if len(rows) >= 5 else 136
            draw_panel(self, 20, BODY_TOP, 294, card_h)
            draw_panel(self, 326, BODY_TOP, 294, card_h)
            for idx, line in enumerate(left_lines[:4]):
                color = ACCENT if idx == 0 else (TEXT if idx == 1 else MUTED)
                self.text(30, BODY_TOP + 10 + idx * 25, line, 14, color, max_width=274, medium=(idx == 0))
            for idx, line in enumerate(right_lines[:4]):
                color = ACCENT if idx == 0 else (TEXT if idx == 1 else MUTED)
                y_line = BODY_TOP + 10 + idx * 25
                if idx < len(bars) and bars[idx] is not None:
                    self.text(336, y_line, line, 14, TEXT, max_width=190)
                    draw_progress_bar(self, 530, y_line + 4, 78, 10, bars[idx], WARN if bars[idx] > 0.85 else ACCENT)
                else:
                    self.text(336, y_line, line, 14, color, max_width=274, medium=(idx == 0))
            list_top = BODY_TOP + card_h + 10
            row_h = 34 if len(rows) >= 5 else 38
            self.draw_list_rows(rows, focus, start_y=list_top, row_h=row_h, max_rows=5)

        elif layout == "matrix":
            top_actions = view.get("top_actions", [])
            top_count = len(top_actions)
            if top_actions:
                btn_w = (WIDTH - 52) // 2
                for aidx, label in enumerate(top_actions[:2]):
                    ax = 20 if aidx == 0 else 20 + btn_w + 12
                    sel = focus == aidx
                    draw_panel(self, ax, BODY_TOP, btn_w, 28,
                               fill=SEL_BG if sel else PANEL, border=ACCENT if sel else BORDER)
                    self.text(ax + 8, BODY_TOP + 5, ("▶ " if sel else "  ") + label,
                              14, TEXT, max_width=btn_w - 16, medium=sel)

            col_widths = (150, 74, 86, 86, 74, 74)
            col_labels = ("機種", "ROM", "セーブ", "ステート", "画像", "説明")
            header_y = BODY_TOP + (34 if top_actions else 0)
            draw_panel(self, 20, header_y, WIDTH - 40, 26, fill=PANEL, border=BORDER)
            cx = 26
            for label, cw in zip(col_labels, col_widths):
                self.text(cx, header_y + 4, label, 14, MUTED, max_width=cw - 4, medium=True)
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
                draw_panel(self, 20, y, WIDTH - 40, row_h, fill=PANEL, border=ACCENT if row_sel else BORDER)
                cx = 26
                for cidx, (cell_text, cell_kind) in enumerate(mrow["cells"]):
                    cw = col_widths[cidx]
                    cell_sel = row_sel and col == cidx
                    if cell_sel:
                        self.rect(cx - 2, y + 3, cw - 6, row_h - 6, SEL_BG)
                    ccolor = {
                        "on": ACCENT, "partial": WARN, "off": TEXT, "unsupported": MUTED, "sys": TEXT,
                    }.get(cell_kind, TEXT)
                    self.text(cx + 2, y + 7, cell_text, 14, ccolor, max_width=cw - 10, medium=cell_sel)
                    cx += cw

            self.text(20, 392, "● ON   ◐ 一部   ○ OFF   － 非対応     横移動で種別選択", 14, MUTED, max_width=WIDTH - 40)

        elif layout == "prefs-grid":
            cards = view.get("cards", [])
            for idx, (label, desc) in enumerate(cards[:4]):
                gx = 20 if idx % 2 == 0 else 326
                gy = BODY_TOP + (idx // 2) * 98
                sel = idx == focus
                draw_panel(self, gx, gy, 294, 88, fill=SEL_BG if sel else PANEL, border=ACCENT if sel else BORDER)
                self.text(gx + 14, gy + 14, ("▶ " if sel else "  ") + label, 18, TEXT, max_width=266, medium=sel)
                self.text(gx + 14, gy + 48, desc, 14, MUTED, max_width=266)
            info_lines = view.get("info_lines", [])
            draw_panel(self, 20, BODY_TOP + 204, WIDTH - 40, 108)
            for idx, line in enumerate(info_lines[:4]):
                self.text(32, BODY_TOP + 214 + idx * 23, line, 14, ACCENT if idx == 0 else MUTED, max_width=WIDTH - 64)

        elif layout == "result-v2":
            # P2-D01 / P2-D03: 結果画面（概要・所要時間・B案8分類件数・実測折返し原因・下段左右ボタン）
            res = view.get("result_summary", {})
            lvl = res.get("level", "info")
            hcol = level_color(lvl, res.get("headline", ""))
            draw_panel(self, 16, 90, 608, 82, fill=PANEL,
                       border=(ERR if lvl == "err" else (WARN if lvl == "warn" else BORDER)))
            dur_txt = str(res.get("duration_text", "—"))
            dur_w, _ = self.measure(dur_txt, 18, medium=True)
            dur_cap = "所要時間"
            dc_w, _ = self.measure(dur_cap, 14)
            right_reserved = max(dur_w, dc_w) + 28
            self.text(30, 98, res.get("headline", "-"), 20, hcol, max_width=608 - right_reserved - 28, medium=True)
            self.text(30, 134, res.get("subline", ""), 14, MUTED, max_width=608 - right_reserved - 28)
            self.text(max(440, 610 - dc_w), 98, dur_cap, 14, MUTED, max_width=160)
            self.text(max(440, 610 - dur_w), 124, dur_txt, 18, TEXT, max_width=160, medium=True)

            chips = view.get("count_chips", [])
            counts_known = view.get("counts_known", True)
            two_rows = counts_known and len(chips) > 4
            if not counts_known:
                draw_panel(self, 16, 180, 608, 60, fill=PANEL, border=WARN)
                self.text(30, 200, view.get("counts_unknown_text", "集計を確認できません"), 16, WARN, max_width=580, medium=True)
                reason_top = 248
            elif not chips:
                draw_panel(self, 16, 180, 608, 60, fill=PANEL, border=BORDER)
                self.text(30, 200, view.get("counts_empty_text", "集計対象なし"), 16, MUTED, max_width=580)
                reason_top = 248
            elif not two_rows:
                n = len(chips)
                gap = 8
                cw = (608 - gap * (n - 1)) // n
                for ci, (clbl, cval, clvl) in enumerate(chips):
                    cx = 16 + ci * (cw + gap)
                    ccol = level_color(clvl, clbl)
                    draw_panel(self, cx, 180, cw, 62, fill=PANEL, border=BORDER)
                    self.text(cx + 10, 188, clbl, 14, MUTED, max_width=cw - 20)
                    val_size = 20 if self.measure(str(cval), 20, True)[0] <= cw - 20 else 16
                    self.text(cx + 10, 210, str(cval), val_size, ccol, max_width=cw - 20, medium=True)
                reason_top = 250
            else:
                for row_i in range(2):
                    row_chips = chips[row_i * 4:(row_i + 1) * 4]
                    gap = 8
                    cw = (608 - gap * 3) // 4
                    cy = 180 + row_i * 50
                    for ci, (clbl, cval, clvl) in enumerate(row_chips):
                        cx = 16 + ci * (cw + gap)
                        ccol = level_color(clvl, clbl)
                        draw_panel(self, cx, cy, cw, 45, fill=PANEL, border=BORDER)
                        self.text(cx + 8, cy + 4, clbl, 14, MUTED, max_width=cw - 16)
                        self.text(cx + 8, cy + 22, str(cval), 16, ccol, max_width=cw - 16, medium=True)
                reason_top = 282

            reason_h = 364 - reason_top
            draw_panel(self, 16, reason_top, 608, reason_h, fill=PANEL, border=BORDER)
            r_title = view.get("reason_title", "今回の結果")
            r_tcol = level_color(view.get("reason_level", "text"), r_title)
            self.text(30, reason_top + 7, r_title, 14, r_tcol, max_width=580, medium=True)
            wrapped_r = self.wrap(view.get("reason_text", ""), 580, 14)
            max_r_lines = 2 if two_rows else 3
            for ri, rline in enumerate(wrapped_r[:max_r_lines]):
                if ri == max_r_lines - 1 and len(wrapped_r) > max_r_lines:
                    rline = self.truncate(rline + "…", 580, 14)
                self.text(30, reason_top + 30 + ri * 22, rline, 14, TEXT, max_width=580)

            pbtn = view.get("primary_btn")
            if isinstance(pbtn, dict):
                pf = bool(pbtn.get("focused"))
                pe = bool(pbtn.get("enabled", True))
                draw_panel(self, 16, 370, 608, 34,
                           fill=(SEL_BG if (pf and pe) else PANEL),
                           border=(ACCENT if (pf and pe) else BORDER),
                           border_width=(2 if (pf and pe) else 1))
                plbl = pbtn.get("label", "")
                pw, ph = self.measure(plbl, 16, medium=pf)
                self.text(max(24, 320 - pw // 2), 370 + max(3, (34 - ph) // 2),
                          plbl, 16, TEXT if pe else MUTED, max_width=588, medium=pf)

            bbtns = view.get("bottom_btns", [])
            if bbtns:
                bn = len(bbtns)
                bw = (608 - 8 * (bn - 1)) // bn
                for bi, bb in enumerate(bbtns[:2]):
                    bx = 16 + bi * (bw + 8)
                    bf = bool(bb.get("focused"))
                    be = bool(bb.get("enabled", True))
                    draw_panel(self, bx, 408, bw, 31,
                               fill=(SEL_BG if (bf and be) else PANEL),
                               border=(ACCENT if (bf and be) else BORDER),
                               border_width=(2 if (bf and be) else 1))
                    blbl = bb.get("label", "")
                    btw, bth = self.measure(blbl, 16, medium=bf)
                    self.text(max(bx + 8, bx + (bw - btw) // 2), 408 + max(3, (31 - bth) // 2),
                              blbl, 16, TEXT if be else MUTED, max_width=bw - 16, medium=bf)

        elif layout == "history-v2":
            # P2-D05 A案: 同期履歴一覧（列順: 日時 → 所要時間 → 結果）
            draw_panel(self, 16, 88, 608, 52, fill=PANEL, border=BORDER)
            self.text(28, 94, "最終成功日時", 14, MUTED, max_width=240)
            self.text(28, 114, view.get("last_success_text", "確認済み成功記録なし"),
                      16, level_color(view.get("last_success_level", "text")), max_width=310, medium=True)
            dlbl = "同期先"
            dw, _ = self.measure(dlbl, 14)
            self.text(max(360, 610 - dw), 94, dlbl, 14, MUTED, max_width=240)
            dname = str(view.get("dest_text", "未設定"))
            dname_tr = self.truncate(dname, 250, 16)
            dnw, _ = self.measure(dname_tr, 16)
            self.text(max(350, 610 - dnw), 114, dname_tr, 16, TEXT, max_width=250)

            self.text(30, 150, "日時", 14, MUTED, max_width=210)
            self.text(285, 150, "所要時間", 14, MUTED, max_width=110)
            rhdr = "結果"
            rw_h, _ = self.measure(rhdr, 14)
            self.text(608 - rw_h, 150, rhdr, 14, MUTED, max_width=120)

            hrows = view.get("history_rows", [])
            if not hrows:
                draw_panel(self, 16, 174, 608, 92, fill=PANEL, border=BORDER)
                self.text(30, 198, view.get("empty_message", "同期履歴はありません"), 18, MUTED, max_width=580)
                if view.get("empty_sub"):
                    self.text(30, 228, view["empty_sub"], 14, MUTED, max_width=580)
            else:
                for idx, hrow in enumerate(hrows[:4]):
                    hy = 174 + idx * 62
                    sel = (idx == focus) and bool(hrow.get("actionable", True))
                    act_ok = bool(hrow.get("actionable", True))
                    draw_panel(self, 16, hy, 608, 54,
                               fill=(SEL_BG if sel else PANEL),
                               border=(ACCENT if sel else BORDER),
                               border_width=(2 if sel else 1))
                    prefix = "▶ " if sel else ("  " if act_ok else "· ")
                    self.text(28, hy + 7, prefix + hrow.get("when", "—"), 16, TEXT if act_ok else MUTED, max_width=245, medium=sel)
                    if hrow.get("tag"):
                        self.text(46, hy + 30, hrow["tag"], 14, MUTED, max_width=220)
                    self.text(285, hy + 16, hrow.get("duration", "—"), 16, TEXT if act_ok else MUTED, max_width=95)
                    rtxt = f"{hrow.get('icon', '')} {hrow.get('result_text', '')}".strip()
                    rcol = level_color(hrow.get("level", "text"), rtxt)
                    rtw, _ = self.measure(rtxt, 16, medium=True)
                    self.text(max(385, 608 - rtw), hy + 16, rtxt, 16, rcol, max_width=225, medium=True)

        elif layout == "scroll-text":
            # P2-2 / P2-3 / P2-4: 本文独立スクロール（SDL2_ttf実幅折返し）＋下部操作ボタン
            buttons = view.get("buttons", [])
            has_hint = bool(view.get("hint"))
            btn_h = (len(buttons) * 36 + 6) if buttons else 0
            avail_bottom = (HINT_TOP - 6) if has_hint else (FOOTER_TOP - 6)
            body_top = BODY_TOP - 4
            body_h = max(84, avail_bottom - body_top - btn_h)
            draw_panel(self, 20, body_top, WIDTH - 40, body_h, fill=PANEL, border=BORDER)

            max_text_w = WIDTH - 72
            visual = layout_scroll_lines(self.wrap, view.get("body_blocks", ()), max_text_w)
            line_h = 22
            vis_lines = max(1, (body_h - 14) // line_h)
            max_scroll = max(0, len(visual) - vis_lines)
            scroll = max(0, min(int(view.get("scroll", 0)), max_scroll))
            view["_scroll_meta"] = {"total": len(visual), "visible": vis_lines, "max_scroll": max_scroll, "scroll": scroll}

            for vi, (vtxt, vsize, vcol, vmed) in enumerate(visual[scroll:scroll + vis_lines]):
                if vtxt:
                    self.text(32, body_top + 8 + vi * line_h, vtxt, vsize, vcol, max_width=max_text_w, medium=vmed)

            if max_scroll > 0:
                track_x = WIDTH - 30
                track_y = body_top + 8
                track_h = body_h - 16
                self.rect(track_x, track_y, 4, track_h, BORDER)
                thumb_h = max(16, int(track_h * vis_lines / max(1, len(visual))))
                thumb_y = track_y + int((track_h - thumb_h) * (scroll / max_scroll))
                self.rect(track_x, thumb_y, 4, thumb_h, ACCENT)

            if buttons:
                btn_y0 = body_top + body_h + 6
                for bi, btn in enumerate(buttons):
                    by = btn_y0 + bi * 36
                    bf = bool(btn.get("focused"))
                    be = bool(btn.get("enabled", True))
                    draw_panel(self, 20, by, WIDTH - 40, 32,
                               fill=(SEL_BG if (bf and be) else PANEL),
                               border=(ACCENT if (bf and be) else BORDER),
                               border_width=(2 if (bf and be) else 1))
                    prefix = "▶ " if (bf and be) else ("  " if be else "· ")
                    self.text(32, by + 5, prefix + btn.get("label", ""), 16, TEXT if be else MUTED,
                              max_width=WIDTH - 64, medium=(bf and be))

        elif layout == "dashboard-list":
            summary = view.get("summary_lines", [])
            chips = view.get("progress_chips")
            bar = view.get("progress_bar")
            panel_h = (104 if chips is not None else 92) if (summary or chips is not None) else 0
            if summary or chips is not None:
                draw_panel(self, 20, BODY_TOP, WIDTH - 40, panel_h)
                if chips is not None:
                    self.text(32, BODY_TOP + 8, view.get("progress_head", "同期の準備中"), 16,
                              level_color(view.get("progress_level", "ok"), view.get("progress_head", "")),
                              max_width=320, medium=True)
                    el_txt = view.get("progress_elapsed", "")
                    if el_txt:
                        ew, _ = self.measure(el_txt, 14)
                        self.text(max(360, 466 - ew), BODY_TOP + 10, el_txt, 14, MUTED, max_width=130)
                    if bar is not None:
                        draw_progress_bar(self, WIDTH - 140, BODY_TOP + 12, 108, 12, bar, ACCENT)
                    cx = 32
                    cy = BODY_TOP + 34
                    for clbl, cval, clvl in chips[:8]:
                        chip_str = f"{clbl} {cval}"
                        cw, _ = self.measure(chip_str, 14, medium=True)
                        if cx + cw + 12 > WIDTH - 28:
                            cx = 32
                            cy += 20
                            if cy > BODY_TOP + 62:
                                break
                        self.text(cx, cy, chip_str, 14, level_color(clvl, clbl), max_width=240, medium=True)
                        cx += cw + 14
                    detail_line = view.get("progress_detail", "")
                    if detail_line:
                        self.text(32, BODY_TOP + 78, detail_line, 14, TEXT, max_width=WIDTH - 64)
                else:
                    summary_max_w = (WIDTH - 150) if bar is not None else (WIDTH - 64)
                    expanded = []
                    for idx, line in enumerate(summary):
                        for part in self.wrap(line, summary_max_w, 14):
                            expanded.append((idx == 0, part))
                    for r_idx, (is_head, line) in enumerate(expanded[:3]):
                        y_line = BODY_TOP + 8 + r_idx * 24
                        lcolor = status_color(line) if is_head else TEXT
                        self.text(32, y_line, line, 14, lcolor, max_width=summary_max_w)
                    if bar is not None:
                        draw_progress_bar(self, WIDTH - 140, BODY_TOP + 12, 108, 12, bar, ACCENT)
            top_y = BODY_TOP + panel_h + (8 if (summary or chips is not None) else 0)
            avail_bottom = (HINT_TOP - 6) if view.get("hint") else (FOOTER_TOP - 6)
            avail_h = avail_bottom - top_y
            row_h = 34
            max_rows = max(3, (avail_h + 4) // (row_h + 4))
            self.draw_list_rows(rows, focus, actionable=view.get("actionable"), start_y=top_y,
                                row_h=row_h, max_rows=max_rows, row_colors=view.get("row_colors"))

        else:
            avail_bottom = (HINT_TOP - 4) if view.get("hint") else (FOOTER_TOP - 6)
            row_h = 38
            max_rows = max(3, (avail_bottom - BODY_TOP + 4) // (row_h + 4))
            self.draw_list_rows(rows, focus, actionable=view.get("actionable"), start_y=BODY_TOP,
                                row_h=row_h, max_rows=max_rows, row_colors=view.get("row_colors"))

        check_sdl(self.api, self.api.SDL_UpdateWindowSurface(self.window) == 0)
