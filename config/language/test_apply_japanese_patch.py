import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PATCH_JSON = os.path.join(HERE, "japanese_override_diff.json")
SCRIPT = os.path.join(HERE, "apply_japanese_patch.py")

sys.path.insert(0, HERE)
import apply_japanese_patch as jp_mod


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def make_fixture(tmpdir):
    """Build synthetic baseline Japanese.json and English.json from patch metadata."""
    bundle = jp_mod.load_json(PATCH_JSON)
    jp_data = {}
    en_data = {}
    for sec, kv in bundle["override_existing"].items():
        jp_data[sec] = {}
        en_data[sec] = {}
        for k, spec in kv.items():
            jp_data[sec][k] = spec["expected_jp"]
            en_data[sec][k] = spec["expected_en"]
        # Add an untouched Supernova key that must survive untouched
        jp_data[sec]["__UPSTREAM_KEEP__"] = "そのまま維持"
        en_data[sec]["__UPSTREAM_KEEP__"] = "Keep intact"
    for sec in bundle["add_if_missing"]:
        jp_data.setdefault(sec, {})
        en_data.setdefault(sec, {})

    jp_path = os.path.join(tmpdir, "Japanese.json")
    en_path = os.path.join(tmpdir, "English.json")
    jp_mod.write_json_atomic(jp_path, jp_data)
    jp_mod.write_json_atomic(en_path, en_data)
    return jp_path, en_path, bundle


class TestApplyJapanesePatch(unittest.TestCase):
    def test_clean_apply_idempotent_and_restore(self):
        with tempfile.TemporaryDirectory() as d:
            jp_path, en_path, _ = make_fixture(d)
            orig_sha = sha256(jp_path)
            bk_path = os.path.join(d, "Japanese.json.bak")

            # 1. Clean apply
            res = subprocess.run(
                [sys.executable, SCRIPT, "--target", jp_path, "--english", en_path, "--backup", bk_path],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("planned_updates=215 planned_additions=16", res.stdout)
            self.assertIn("conflicts=0 english_checked=True", res.stdout)
            self.assertEqual(sha256(bk_path), orig_sha)

            patched = jp_mod.load_json(jp_path)
            self.assertEqual(patched["muxlaunch"]["Content"], "ゲーム")
            self.assertEqual(patched["muxlaunch"]["__UPSTREAM_KEEP__"], "そのまま維持")
            self.assertEqual(patched["muxconfig"]["General"], "一般設定")
            patched_sha = sha256(jp_path)

            # 2. Idempotency (second run makes zero changes)
            res2 = subprocess.run(
                [sys.executable, SCRIPT, "--target", jp_path, "--english", en_path],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("planned_updates=0 planned_additions=0 already_applied=215 upstream_adopted=16 conflicts=0", res2.stdout)
            self.assertEqual(sha256(jp_path), patched_sha)

            # 3. Restore returns exact original SHA-256
            res3 = subprocess.run(
                [sys.executable, SCRIPT, "--target", jp_path, "--restore", bk_path],
                capture_output=True, text=True, check=True,
            )
            self.assertIn(f"sha256={orig_sha}", res3.stdout)
            self.assertEqual(sha256(jp_path), orig_sha)

    def test_stop_on_upstream_japanese_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            jp_path, en_path, _ = make_fixture(d)
            data = jp_mod.load_json(jp_path)
            data["muxlaunch"]["History"] = "最近の履歴"
            jp_mod.write_json_atomic(jp_path, data)
            before_sha = sha256(jp_path)

            res = subprocess.run(
                [sys.executable, SCRIPT, "--target", jp_path, "--english", en_path],
                capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 2)
            self.assertIn("jp_translation_changed", res.stderr)
            self.assertEqual(sha256(jp_path), before_sha)

    def test_stop_on_english_source_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            jp_path, en_path, _ = make_fixture(d)
            en_data = jp_mod.load_json(en_path)
            en_data["muxlaunch"]["Content"] = "All Games"
            jp_mod.write_json_atomic(en_path, en_data)
            before_sha = sha256(jp_path)

            res = subprocess.run(
                [sys.executable, SCRIPT, "--target", jp_path, "--english", en_path],
                capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 2)
            self.assertIn("en_source_changed", res.stderr)
            self.assertEqual(sha256(jp_path), before_sha)

    def test_stop_on_deleted_key_and_add_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            jp_path, en_path, _ = make_fixture(d)
            data = jp_mod.load_json(jp_path)
            del data["muxlaunch"]["Reboot"]
            data["muxconfig"]["General"] = "基本設定"
            jp_mod.write_json_atomic(jp_path, data)
            before_sha = sha256(jp_path)

            res = subprocess.run(
                [sys.executable, SCRIPT, "--target", jp_path, "--english", en_path],
                capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 2)
            self.assertIn("missing_key_in_jp", res.stderr)
            self.assertIn("add_key_already_exists_diff", res.stderr)
            self.assertEqual(sha256(jp_path), before_sha)

    def test_upstream_exact_adoption_is_safe_noop(self):
        with tempfile.TemporaryDirectory() as d:
            jp_path, en_path, _ = make_fixture(d)
            data = jp_mod.load_json(jp_path)
            data["muxconfig"]["General"] = "一般設定"
            jp_mod.write_json_atomic(jp_path, data)

            res = subprocess.run(
                [sys.executable, SCRIPT, "--target", jp_path, "--english", en_path, "--check"],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("planned_updates=215 planned_additions=15 already_applied=0 upstream_adopted=1 conflicts=0", res.stdout)

    def test_en_change_detected_even_if_already_patched_jp(self):
        with tempfile.TemporaryDirectory() as d:
            jp_path, en_path, _ = make_fixture(d)
            subprocess.run([sys.executable, SCRIPT, "--target", jp_path, "--english", en_path], capture_output=True, text=True, check=True)
            en_data = jp_mod.load_json(en_path)
            en_data["muxlaunch"]["History"] = "Recent Activity"
            jp_mod.write_json_atomic(en_path, en_data)
            before_sha = sha256(jp_path)

            res = subprocess.run([sys.executable, SCRIPT, "--target", jp_path, "--english", en_path], capture_output=True, text=True)
            self.assertEqual(res.returncode, 2)
            self.assertIn("en_source_changed", res.stderr)
            self.assertEqual(sha256(jp_path), before_sha)


if __name__ == "__main__":
    unittest.main()
