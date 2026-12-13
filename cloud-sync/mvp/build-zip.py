"""本番用と試験用の標準アプリ入口を含む ZIP を作る。"""
import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    source = Path(__file__).resolve().parent
    files = ("drive_gui.py", "drive_sync.py", "local_bisync.py", "pickles_bundle.py", "pickles_apply.py",
             "mux_launch.sh", "README.md")
    variants = (
        ("google-drive-sync-production", "profile.production.example.json", "本番", "Production"),
        ("google-drive-sync", "profile.example.json", "試験", "Test"),
    )
    with ZipFile(args.output, "w", compression=ZIP_DEFLATED) as bundle:
        for name, profile, japanese, english in variants:
            for file in (*files, profile, "mux_lang.ini"):
                if file == "mux_lang.ini":
                    content = (f"[full]\nEnglish=Google Drive Sync ({english})\nJapanese=Google Drive 同期（{japanese}）\n"
                               f"[grid]\nEnglish=Drive {english}\nJapanese=Drive {japanese}\n")
                else:
                    content = (source / file).read_text(encoding="utf-8-sig")
                if file == "mux_launch.sh":
                    content = content.replace("# GRID: Drive 同期", f"# GRID: Drive {japanese}")
                info = ZipInfo(f"{name}/{file}")
                info.create_system = 3
                info.external_attr = (0o100755 if file == "mux_launch.sh" else 0o100644) << 16
                bundle.writestr(info, content.encode("utf-8"), compress_type=ZIP_DEFLATED)


if __name__ == "__main__":
    main()
