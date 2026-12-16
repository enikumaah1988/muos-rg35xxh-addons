"""本番用または試験用のアプリ ZIP を作る。"""
import argparse
from pathlib import Path
import struct
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

REQUIRED_ICONS = ("gdrivesync.svg", "gdrivesync.png", "gdrivesync-color.svg")


def load_icon_assets(source):
    """必須アイコン素材を読み込み、欠損や形式不正時は例外を送出する。"""
    assets = {}
    for icon in REQUIRED_ICONS:
        icon_path = source / "glyph" / icon
        if not icon_path.is_file():
            raise FileNotFoundError(f"必須アイコン素材が見つかりません: {icon_path}")
        raw = icon_path.read_bytes()
        if icon.endswith(".png"):
            if len(raw) < 26 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
                raise ValueError(f"アイコン PNG の形式が不正です: {icon_path}")
            width, height, bit_depth, color_type = struct.unpack(">IIBB", raw[16:26])
            if (width, height, bit_depth, color_type) != (100, 100, 8, 6):
                raise ValueError(
                    f"アイコン PNG の仕様が不正です ({width}x{height} depth={bit_depth} type={color_type}): {icon_path}"
                )
        elif b"<svg" not in raw:
            raise ValueError(f"アイコン SVG の形式が不正です: {icon_path}")
        assets[icon] = raw
    return assets


def build_zip(output, *, source=None, test_only=False):
    source = source or Path(__file__).resolve().parent
    files = ("drive_gui.py", "ui_theme.py", "home_status.py", "drive_sync.py", "account_settings.py",
             "drive_browser.py", "destination_settings.py", "local_bisync.py", "muos_catalog.py",
             "pickles_bundle.py", "pickles_apply.py", "mux_launch.sh", "README.md")
    if test_only:
        name, profile = "google-drive-sync", "profile.example.json"
        full_ja, full_en, grid_ja, grid_en = "Google Drive 同期（試験）", "Google Drive Sync (Test)", "Drive 試験", "Drive Test"
    else:
        name, profile = "google-drive-sync-production", "profile.production.example.json"
        full_ja = full_en = grid_ja = grid_en = "GDriveSync"

    icon_assets = load_icon_assets(source)
    entries = []
    for file in (*files, profile, "mux_lang.ini"):
        if file == "mux_lang.ini":
            content = (f"[full]\nEnglish={full_en}\nJapanese={full_ja}\n"
                       f"[grid]\nEnglish={grid_en}\nJapanese={grid_ja}\n")
        else:
            content = (source / file).read_text(encoding="utf-8-sig")
        if file == "mux_launch.sh":
            content = content.replace("# GRID: Drive 同期", f"# GRID: {grid_ja}")
        entries.append((f"{name}/{file}", 0o100755 if file == "mux_launch.sh" else 0o100644, content.encode("utf-8")))
    for icon, raw in icon_assets.items():
        entries.append((f"{name}/glyph/{icon}", 0o100644, raw))

    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as bundle:
        for arcname, mode, payload in entries:
            info = ZipInfo(arcname)
            info.create_system = 3
            info.external_attr = mode << 16
            bundle.writestr(info, payload, compress_type=ZIP_DEFLATED)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--test-only", action="store_true", help="試験用の入口だけを収録する")
    args = parser.parse_args()
    build_zip(args.output, test_only=args.test_only)


if __name__ == "__main__":
    main()
