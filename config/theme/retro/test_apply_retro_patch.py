import difflib
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "apply_retro_patch.py")

SAMPLE_GLOBAL_INI_LF = (
    "; v0.3の配色。電池・通信・日時はAndromedaの標準ステータスを使用する。\n"
    "[header]\n"
    "HEADER_HEIGHT = 44\n"
    "\n"
    "[list]\n"
    "LIST_FOCUS_INDICATOR = 729186\n"
    "\n"
    "[glyph]\n"
    "FOOTER = 28\n"
    "\n"
    "[keyboard]\n"
    "OSK_BACKGROUND = 151515\n"
)


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class TestApplyRetroPatch(unittest.TestCase):
    def test_clean_apply_single_line_diff_idempotent_and_restore(self):
        with tempfile.TemporaryDirectory() as d:
            ini = os.path.join(d, "global.ini")
            bk = os.path.join(d, "global.ini.bak")
            with open(ini, "wb") as f:
                f.write(SAMPLE_GLOBAL_INI_LF.encode("utf-8"))
            orig_sha = sha256(ini)

            # 1. Check mode does not alter file
            r_chk = subprocess.run([sys.executable, SCRIPT, "--target", ini, "--check"], capture_output=True, text=True, check=True)
            self.assertIn("needs_update=true", r_chk.stdout)
            self.assertEqual(sha256(ini), orig_sha)

            # 2. Apply inserts strictly one line (HEADER = 26)
            r_app = subprocess.run([sys.executable, SCRIPT, "--target", ini, "--backup", bk], capture_output=True, text=True, check=True)
            self.assertIn("applied=", r_app.stdout)
            self.assertEqual(sha256(bk), orig_sha)

            with open(ini, "r", encoding="utf-8") as f:
                after_text = f.read()
            diff = [
                ln for ln in difflib.unified_diff(SAMPLE_GLOBAL_INI_LF.splitlines(), after_text.splitlines(), lineterm="")
                if ln.startswith(("+", "-")) and not ln.startswith(("+++", "---"))
            ]
            self.assertEqual(diff, ["+HEADER = 26"])
            patched_sha = sha256(ini)

            # 3. Idempotency
            r_idem = subprocess.run([sys.executable, SCRIPT, "--target", ini], capture_output=True, text=True, check=True)
            self.assertIn("already_applied=true", r_idem.stdout)
            self.assertEqual(sha256(ini), patched_sha)

            # 4. Restore recovers exact SHA-256
            r_res = subprocess.run([sys.executable, SCRIPT, "--target", ini, "--restore", bk], capture_output=True, text=True, check=True)
            self.assertIn(f"sha256={orig_sha}", r_res.stdout)
            self.assertEqual(sha256(ini), orig_sha)

    def test_stop_on_existing_different_header_value(self):
        with tempfile.TemporaryDirectory() as d:
            ini = os.path.join(d, "global.ini")
            content = SAMPLE_GLOBAL_INI_LF.replace("FOOTER = 28\n", "FOOTER = 28\nHEADER = 32\n")
            with open(ini, "wb") as f:
                f.write(content.encode("utf-8"))
            before_sha = sha256(ini)

            res = subprocess.run([sys.executable, SCRIPT, "--target", ini], capture_output=True, text=True)
            self.assertEqual(res.returncode, 2)
            self.assertIn("header_already_set_different", res.stderr)
            self.assertEqual(sha256(ini), before_sha)

    def test_stop_on_missing_glyph_section(self):
        with tempfile.TemporaryDirectory() as d:
            ini = os.path.join(d, "global.ini")
            with open(ini, "wb") as f:
                f.write(b"[header]\nHEADER_HEIGHT = 44\n")
            before_sha = sha256(ini)

            res = subprocess.run([sys.executable, SCRIPT, "--target", ini], capture_output=True, text=True)
            self.assertEqual(res.returncode, 2)
            self.assertIn("missing_glyph_section", res.stderr)
            self.assertEqual(sha256(ini), before_sha)

    def test_preserve_crlf_line_endings(self):
        with tempfile.TemporaryDirectory() as d:
            ini = os.path.join(d, "global.ini")
            bk = os.path.join(d, "global.ini.bak")
            crlf_bytes = SAMPLE_GLOBAL_INI_LF.replace("\n", "\r\n").encode("utf-8")
            with open(ini, "wb") as f:
                f.write(crlf_bytes)

            subprocess.run([sys.executable, SCRIPT, "--target", ini, "--backup", bk], capture_output=True, text=True, check=True)
            with open(ini, "rb") as f:
                out_bytes = f.read()
            self.assertIn(b"FOOTER = 28\r\nHEADER = 26\r\n", out_bytes)


if __name__ == "__main__":
    unittest.main()
