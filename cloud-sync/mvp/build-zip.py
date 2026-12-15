"""本番用または試験用のアプリ ZIP を作る。"""
import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--test-only", action="store_true", help="試験用の入口だけを収録する")
    args = parser.parse_args()
    source = Path(__file__).resolve().parent
    files = ("drive_gui.py", "drive_sync.py", "account_settings.py", "drive_browser.py", "destination_settings.py",
             "local_bisync.py", "pickles_bundle.py", "pickles_apply.py",
             "mux_launch.sh", "README.md")
    if args.test_only:
        name, profile = "google-drive-sync", "profile.example.json"
        full_ja, full_en, grid_ja, grid_en = "Google Drive 同期（試験）", "Google Drive Sync (Test)", "Drive 試験", "Drive Test"
    else:
        name, profile = "google-drive-sync-production", "profile.production.example.json"
        full_ja = full_en = grid_ja = grid_en = "GDriveSync"
    with ZipFile(args.output, "w", compression=ZIP_DEFLATED) as bundle:
        for file in (*files, profile, "mux_lang.ini"):
            if file == "mux_lang.ini":
                content = (f"[full]\nEnglish={full_en}\nJapanese={full_ja}\n"
                           f"[grid]\nEnglish={grid_en}\nJapanese={grid_ja}\n")
            else:
                content = (source / file).read_text(encoding="utf-8-sig")
            if file == "mux_launch.sh":
                content = content.replace("# GRID: Drive 同期", f"# GRID: {grid_ja}")
            info = ZipInfo(f"{name}/{file}")
            info.create_system = 3
            info.external_attr = (0o100755 if file == "mux_launch.sh" else 0o100644) << 16
            bundle.writestr(info, content.encode("utf-8"), compress_type=ZIP_DEFLATED)
        for icon in ("gdrivesync.svg", "gdrivesync.png", "gdrivesync-color.svg"):
            icon_path = source / "glyph" / icon
            if icon_path.is_file():
                info = ZipInfo(f"{name}/glyph/{icon}")
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                bundle.writestr(info, icon_path.read_bytes(), compress_type=ZIP_DEFLATED)


if __name__ == "__main__":
    main()
