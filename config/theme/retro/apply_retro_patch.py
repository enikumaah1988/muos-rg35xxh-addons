#!/usr/bin/env python3
"""Minimal non-destructive RETRO global.ini patcher ([glyph] HEADER = 26) with conflict detection."""
import argparse
import hashlib
import os
import re
import shutil
import sys

SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
KV_RE = re.compile(r"^\s*([A-Za-z0-9_]+)\s*=\s*(.*?)\s*$")


def sha256_file(path):
    """Return lowercase SHA-256 hex digest of a file."""
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def analyze_retro_ini(raw_bytes, target_value="26"):
    """Analyze global.ini [glyph] section and compute exact patched bytes or conflict."""
    newline = "\r\n" if b"\r\n" in raw_bytes else "\n"
    text = raw_bytes.decode("utf-8")
    lines = text.splitlines(keepends=True)

    glyph_start = None
    glyph_end = len(lines)
    for idx, line in enumerate(lines):
        m = SECTION_RE.match(line)
        if m:
            sec_name = m.group(1).strip().lower()
            if sec_name == "glyph":
                glyph_start = idx
            elif glyph_start is not None:
                glyph_end = idx
                break

    if glyph_start is None:
        return {"status": "conflict", "reason": "missing_glyph_section"}

    header_line_idx = None
    header_actual = None
    footer_line_idx = None
    last_kv_idx = glyph_start

    for idx in range(glyph_start + 1, glyph_end):
        stripped = lines[idx].strip()
        if not stripped or stripped.startswith(";") or stripped.startswith("#"):
            continue
        m = KV_RE.match(stripped)
        if m:
            key = m.group(1).upper()
            val = m.group(2).strip()
            last_kv_idx = idx
            if key == "HEADER":
                header_line_idx = idx
                header_actual = val
            elif key == "FOOTER":
                footer_line_idx = idx

    if header_line_idx is not None:
        if header_actual == target_value:
            return {"status": "already_applied", "actual": header_actual}
        return {
            "status": "conflict",
            "reason": "header_already_set_different",
            "expected": target_value,
            "actual": header_actual,
        }

    insert_after = footer_line_idx if footer_line_idx is not None else last_kv_idx
    insert_line = f"HEADER = {target_value}{newline}"
    new_lines = list(lines)
    # Ensure preceding line ends with a newline if it was EOF without newline
    if not new_lines[insert_after].endswith(("\n", "\r\n")):
        new_lines[insert_after] += newline
    new_lines.insert(insert_after + 1, insert_line)
    return {
        "status": "needs_update",
        "patched_bytes": "".join(new_lines).encode("utf-8"),
        "insert_after_line": insert_after + 1,
    }


def write_bytes_atomic(path, raw_bytes):
    """Write bytes atomically while preserving existing file mode."""
    mode = os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o755
    tmp = f"{path}.tmp"
    with open(tmp, "wb") as f:
        f.write(raw_bytes)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def default_backup_path(target):
    """Return non-clobbering backup path beside target."""
    cand = f"{target}.pre-retro-patch.bak"
    if not os.path.exists(cand):
        return cand
    i = 1
    while os.path.exists(f"{cand}.{i}"):
        i += 1
    return f"{cand}.{i}"


def main():
    ap = argparse.ArgumentParser(description="Apply minimal [glyph] HEADER = 26 patch to RETRO global.ini.")
    ap.add_argument("--target", default="/mnt/sdcard/MUOS/theme/RETRO/scheme/global.ini")
    ap.add_argument("--backup", default=None, help="Backup destination path before modifying target")
    ap.add_argument("--check", action="store_true", help="Check state/conflicts without writing files")
    ap.add_argument("--restore", default=None, help="Restore target from the given backup file")
    args = ap.parse_args()

    if args.restore:
        if not os.path.isfile(args.restore):
            raise FileNotFoundError(f"バックアップファイルが見つかりません: {args.restore}")
        with open(args.restore, "rb") as f:
            bk_bytes = f.read()
        write_bytes_atomic(args.target, bk_bytes)
        print(f"restored={args.target} from={args.restore} sha256={sha256_file(args.target)}")
        return 0

    with open(args.target, "rb") as f:
        raw_bytes = f.read()
    res = analyze_retro_ini(raw_bytes)

    if res["status"] == "conflict":
        print(
            f"CONFLICT_DETECTED: [glyph] HEADER の競合または構造不整合のため適用を停止します: {res}",
            file=sys.stderr,
        )
        return 2

    if res["status"] == "already_applied":
        print(f"already_applied=true target={args.target} sha256={sha256_file(args.target)}")
        return 0

    print(f"needs_update=true insert_after_line={res['insert_after_line']} target={args.target}")
    if args.check:
        return 0

    bk_path = args.backup or default_backup_path(args.target)
    if args.backup and os.path.exists(bk_path):
        raise FileExistsError(f"既存のバックアップを上書きしないため中止しました: {bk_path}")
    shutil.copy2(args.target, bk_path)
    print(f"backed_up={bk_path} sha256={sha256_file(bk_path)}")

    write_bytes_atomic(args.target, res["patched_bytes"])
    print(f"applied={args.target} sha256={sha256_file(args.target)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
