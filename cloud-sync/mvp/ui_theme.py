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
        self.text(20, 54, title, 22 if 24 in self.fonts else 20, ACCENT, max_width=390, medium=True)
        if status_badge:
            sw, _ = self.measure(status_badge, 14, medium=True)
            self.text(max(415, WIDTH - sw - 20), 60, status_badge, 14, status_color(status_badge), max_width=205, medium=True)

        # ヒント / メッセージ行（414..440px）
        if hint:
            hcolor = HINT_LEVEL_COLORS.get(hint_level) or status_color(hint)
            draw_panel(self, 18, HINT_TOP - 2, WIDTH - 36, 24, fill=PANEL, border=hcolor)
            self.text(26, HINT_TOP + 2, hint, 14, hcolor, max_width=WIDTH - 52)

        # 共通フッター（443..480px）
        self.rect(0, FOOTER_TOP, WIDTH, 1, BORDER)
        self.rect(0, FOOTER_TOP + 1, WIDTH, HEIGHT - FOOTER_TOP - 1, PANEL)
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
            view.get("badge", ""),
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

        elif layout == "dashboard-list":
            summary = view.get("summary_lines", [])
            bar = view.get("progress_bar")
            panel_h = 92 if summary else 0
            if summary:
                draw_panel(self, 20, BODY_TOP, WIDTH - 40, panel_h)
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
            top_y = BODY_TOP + panel_h + (8 if summary else 0)
            avail_bottom = (HINT_TOP - 6) if view.get("hint") else (FOOTER_TOP - 6)
            avail_h = avail_bottom - top_y
            row_h = 34
            max_rows = max(3, (avail_h + 4) // (row_h + 4))
            self.draw_list_rows(rows, focus, actionable=view.get("actionable"), start_y=top_y,
                                row_h=row_h, max_rows=max_rows)

        else:
            avail_bottom = (HINT_TOP - 4) if view.get("hint") else (FOOTER_TOP - 6)
            row_h = 38
            max_rows = max(3, (avail_bottom - BODY_TOP + 4) // (row_h + 4))
            self.draw_list_rows(rows, focus, actionable=view.get("actionable"), start_y=BODY_TOP,
                                row_h=row_h, max_rows=max_rows)

        check_sdl(self.api, self.api.SDL_UpdateWindowSurface(self.window) == 0)
