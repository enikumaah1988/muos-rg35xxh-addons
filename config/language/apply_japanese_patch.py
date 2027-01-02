#!/usr/bin/env python3
"""Non-destructive Japanese.json differential patcher with JP/EN conflict detection."""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys

PLACEHOLDER_RE = re.compile(r"%[-+0 #]*\d*(?:\.\d+)?[hlz]*[sdifuxXc%]")


def sha256_file(path):
    """Return lowercase SHA-256 hex digest of a file."""
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def load_json(path):
    """Read and parse a UTF-8 JSON file."""
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def resolve_english_path(target_path, english_arg, allow_missing_english):
    """Locate English.json alongside target unless explicitly provided."""
    if english_arg:
        if not os.path.isfile(english_arg):
            raise FileNotFoundError(f"指定された英語基準ファイルが見つかりません: {english_arg}")
        return english_arg
    sibling = os.path.join(os.path.dirname(os.path.abspath(target_path)), "English.json")
    if os.path.isfile(sibling):
        return sibling
    if allow_missing_english:
        return None
    raise FileNotFoundError(
        f"英語原文の変更検知に必要な English.json が見つかりません: {sibling} "
        "(--english で指定するか、緊急時のみ --allow-missing-english を使用してください)"
    )


def analyze_patch(jp_data, eng_data, patch_bundle):
    """Analyze planned updates, additions, no-ops, and upstream JP/EN conflicts."""
    updates = []
    additions = []
    already_applied = 0
    upstream_adopted = 0
    conflicts = []

    for sec, kv in patch_bundle.get("override_existing", {}).items():
        if sec not in jp_data or not isinstance(jp_data[sec], dict):
            for k in kv:
                conflicts.append({"kind": "missing_section_in_jp", "section": sec, "key": k})
            continue
        eng_sec = eng_data.get(sec, {}) if isinstance(eng_data, dict) else None
        if eng_data is not None and (sec not in eng_data or not isinstance(eng_sec, dict)):
            for k in kv:
                conflicts.append({"kind": "missing_section_in_en", "section": sec, "key": k})
            continue

        for k, spec in kv.items():
            expected_jp = spec["expected_jp"]
            expected_en = spec["expected_en"]
            target_val = spec["value"]

            if k not in jp_data[sec]:
                conflicts.append({"kind": "missing_key_in_jp", "section": sec, "key": k})
                continue

            if eng_sec is not None:
                if k not in eng_sec:
                    conflicts.append({"kind": "missing_key_in_en", "section": sec, "key": k})
                    continue
                if eng_sec[k] != expected_en:
                    conflicts.append({
                        "kind": "en_source_changed",
                        "section": sec,
                        "key": k,
                        "expected": expected_en,
                        "actual": eng_sec[k],
                    })
                    continue

            ph_ref = PLACEHOLDER_RE.findall(expected_en)
            ph_val = PLACEHOLDER_RE.findall(target_val)
            if ph_ref != ph_val:
                conflicts.append({
                    "kind": "placeholder_mismatch",
                    "section": sec,
                    "key": k,
                    "expected": ph_ref,
                    "actual": ph_val,
                })
                continue

            cur_jp = jp_data[sec][k]
            if cur_jp == target_val:
                already_applied += 1
            elif cur_jp == expected_jp:
                updates.append((sec, k, target_val))
            else:
                conflicts.append({
                    "kind": "jp_translation_changed",
                    "section": sec,
                    "key": k,
                    "expected": expected_jp,
                    "actual": cur_jp,
                })

    for sec, kv in patch_bundle.get("add_if_missing", {}).items():
        if sec not in jp_data or not isinstance(jp_data[sec], dict):
            for k in kv:
                conflicts.append({"kind": "missing_section_in_jp", "section": sec, "key": k})
            continue
        eng_sec = eng_data.get(sec, {}) if isinstance(eng_data, dict) else None

        for k, spec in kv.items():
            expected_en = spec["expected_en"]
            target_val = spec["value"]

            if eng_sec is not None and k in eng_sec and eng_sec[k] != expected_en:
                conflicts.append({
                    "kind": "en_source_changed",
                    "section": sec,
                    "key": k,
                    "expected": expected_en,
                    "actual": eng_sec[k],
                })
                continue

            ph_ref = PLACEHOLDER_RE.findall(expected_en)
            ph_val = PLACEHOLDER_RE.findall(target_val)
            if ph_ref != ph_val:
                conflicts.append({
                    "kind": "placeholder_mismatch",
                    "section": sec,
                    "key": k,
                    "expected": ph_ref,
                    "actual": ph_val,
                })
                continue

            if k in jp_data[sec]:
                cur_jp = jp_data[sec][k]
                if cur_jp == target_val:
                    upstream_adopted += 1
                else:
                    conflicts.append({
                        "kind": "add_key_already_exists_diff",
                        "section": sec,
                        "key": k,
                        "planned": target_val,
                        "actual": cur_jp,
                    })
            else:
                additions.append((sec, k, target_val))

    return {
        "updates": updates,
        "additions": additions,
        "already_applied": already_applied,
        "upstream_adopted": upstream_adopted,
        "conflicts": conflicts,
    }


def write_json_atomic(path, data):
    """Write formatted UTF-8 JSON atomically and preserve file permissions when present."""
    mode = os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o755
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    load_json(tmp)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def restore_backup(target, backup):
    """Restore target JSON from a verified backup file."""
    if not os.path.isfile(backup):
        raise FileNotFoundError(f"バックアップファイルが見つかりません: {backup}")
    load_json(backup)
    mode = os.stat(target).st_mode & 0o777 if os.path.exists(target) else 0o755
    tmp = f"{target}.restore.tmp"
    shutil.copy2(backup, tmp)
    os.chmod(tmp, mode)
    os.replace(tmp, target)
    return sha256_file(target)


def default_backup_path(target):
    """Return non-clobbering default backup path beside target."""
    cand = f"{target}.pre-patch.bak"
    if not os.path.exists(cand):
        return cand
    i = 1
    while os.path.exists(f"{cand}.{i}"):
        i += 1
    return f"{cand}.{i}"


def main():
    default_patch = os.path.join(os.path.dirname(os.path.abspath(__file__)), "japanese_override_diff.json")
    ap = argparse.ArgumentParser(description="Apply non-destructive Japanese.json diff with JP/EN conflict detection.")
    ap.add_argument("--target", default="/opt/muos/share/language/Japanese.json")
    ap.add_argument("--english", default=None, help="Path to English.json for source-string change detection")
    ap.add_argument("--allow-missing-english", action="store_true", help="Allow running without English.json")
    ap.add_argument("--patch", default=default_patch)
    ap.add_argument("--backup", default=None, help="Backup destination path before modifying target")
    ap.add_argument("--check", action="store_true", help="Inspect updates/conflicts without writing files")
    ap.add_argument("--restore", default=None, help="Restore target from the given backup file")
    args = ap.parse_args()

    if args.restore:
        restored_sha = restore_backup(args.target, args.restore)
        print(f"restored={args.target} from={args.restore} sha256={restored_sha}")
        return 0

    patch_bundle = load_json(args.patch)
    jp_data = load_json(args.target)
    eng_path = resolve_english_path(args.target, args.english, args.allow_missing_english)
    eng_data = load_json(eng_path) if eng_path else None

    report = analyze_patch(jp_data, eng_data, patch_bundle)
    print(
        f"planned_updates={len(report['updates'])} planned_additions={len(report['additions'])} "
        f"already_applied={report['already_applied']} upstream_adopted={report['upstream_adopted']} "
        f"conflicts={len(report['conflicts'])} english_checked={eng_path is not None}"
    )

    if report["conflicts"]:
        print("CONFLICT_DETECTED: 翻訳または英語原文の変更・欠落・競合を検出したため適用を停止します。確認してください。", file=sys.stderr)
        for item in report["conflicts"][:30]:
            print(f"  - {json.dumps(item, ensure_ascii=False)}", file=sys.stderr)
        return 2

    if args.check:
        return 0

    if not report["updates"] and not report["additions"]:
        print(f"no_changes=true target={args.target} sha256={sha256_file(args.target)}")
        return 0

    bk_path = args.backup or default_backup_path(args.target)
    if args.backup and os.path.exists(bk_path):
        raise FileExistsError(f"既存のバックアップを上書きしないため中止しました: {bk_path}")
    shutil.copy2(args.target, bk_path)
    print(f"backed_up={bk_path} sha256={sha256_file(bk_path)}")

    for sec, k, val in report["updates"]:
        jp_data[sec][k] = val
    for sec, k, val in report["additions"]:
        jp_data[sec][k] = val

    write_json_atomic(args.target, jp_data)
    print(f"applied={args.target} sha256={sha256_file(args.target)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
