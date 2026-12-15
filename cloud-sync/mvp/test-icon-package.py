"""専用アプリアイコンの ZIP 同梱および必須素材欠落時の失敗（R10）を検証する。"""
import importlib.util
import hashlib
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

MVP_DIR = Path(__file__).resolve().parent
BUILD_SPEC = importlib.util.spec_from_file_location("build_zip_mod", MVP_DIR / "build-zip.py")
BUILD_MOD = importlib.util.module_from_spec(BUILD_SPEC)
BUILD_SPEC.loader.exec_module(BUILD_MOD)


def verify_zip_bundle(zip_path, *, root_name, expected_grid):
    with ZipFile(zip_path) as bundle:
        names = set(bundle.namelist())
        for icon in BUILD_MOD.REQUIRED_ICONS:
            arcname = f"{root_name}/glyph/{icon}"
            assert arcname in names, f"missing icon in {zip_path}: {arcname}"
            payload = bundle.read(arcname)
            src_bytes = (MVP_DIR / "glyph" / icon).read_bytes()
            assert payload == src_bytes
            if icon.endswith(".png"):
                assert payload[:8] == b"\x89PNG\r\n\x1a\n"
                w, h, depth, ctype = struct.unpack(">IIBB", payload[16:26])
                assert (w, h, depth, ctype) == (100, 100, 8, 6)
            else:
                assert b"<svg" in payload
        launch = bundle.read(f"{root_name}/mux_launch.sh").decode("utf-8")
        assert "# ICON: gdrivesync" in launch
        assert f"# GRID: {expected_grid}" in launch
        assert "\r" not in launch
        info = bundle.getinfo(f"{root_name}/mux_launch.sh")
        assert (info.external_attr >> 16) == 0o100755
    return hashlib.sha256(zip_path.read_bytes()).hexdigest()


def main():
    with TemporaryDirectory(prefix="iconpkg-") as tmp:
        base = Path(tmp)
        prod_zip = base / "gdrivesync-production.zip"
        test_zip = base / "gdrivesync-test.zip"

        subprocess.run([sys.executable, "-B", str(MVP_DIR / "build-zip.py"), str(prod_zip)], check=True)
        subprocess.run([sys.executable, "-B", str(MVP_DIR / "build-zip.py"), "--test-only", str(test_zip)], check=True)

        prod_sha = verify_zip_bundle(prod_zip, root_name="google-drive-sync-production", expected_grid="GDriveSync")
        test_sha = verify_zip_bundle(test_zip, root_name="google-drive-sync", expected_grid="Drive 試験")
        assert prod_sha != test_sha

        # R10: 必須アイコン欠落時は ZIP 生成を失敗させ、壊れた出力を残さない
        for missing_icon in BUILD_MOD.REQUIRED_ICONS:
            stage = base / f"missing-{missing_icon.replace('.', '-')}"
            shutil.copytree(MVP_DIR, stage, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            (stage / "glyph" / missing_icon).unlink()
            failed_out = base / f"should-not-exist-{missing_icon}.zip"
            proc = subprocess.run(
                [sys.executable, "-B", str(stage / "build-zip.py"), str(failed_out)],
                capture_output=True, text=True,
            )
            assert proc.returncode != 0, f"{missing_icon} 欠落時に失敗しませんでした"
            assert not failed_out.exists(), f"{missing_icon} 欠落時に壊れた ZIP が残りました"

        # R10: PNG 仕様違反時も ZIP 生成を失敗させる
        bad_stage = base / "bad-png"
        shutil.copytree(MVP_DIR, bad_stage, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (bad_stage / "glyph" / "gdrivesync.png").write_bytes(b"not-a-png")
        bad_out = base / "bad-png.zip"
        proc = subprocess.run(
            [sys.executable, "-B", str(bad_stage / "build-zip.py"), str(bad_out)],
            capture_output=True, text=True,
        )
        assert proc.returncode != 0 and not bad_out.exists()

    print(f"PASS 専用アイコン同梱・欠落時失敗検証 (prod={prod_sha[:12]} test={test_sha[:12]})")


if __name__ == "__main__":
    main()
