"""Issue #36 S1（既存 baseline と両端実 MD5 一覧による無変更範囲の bisync 省略）受入・回帰試験。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from drive_gui import result_detail_rows, result_view
import drive_sync
from drive_sync import App, Stop, read


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def setup_lab(base: Path, rclone: Path):
    lab = base / "l"
    root = base / "c"
    root.mkdir(parents=True)
    if os.name == "posix":
        root.chmod(0o700)
    (root / "rclone.conf").write_bytes(b"")
    if os.name == "posix":
        (root / "rclone.conf").chmod(0o600)
    (lab / "remote").mkdir(parents=True, exist_ok=True)
    (lab / "cores").mkdir(parents=True, exist_ok=True)
    (lab / "cores" / "mgba_libretro.so").write_bytes(b"core-mgba")

    gba = lab / "local" / "roms" / "GBA"
    sfc = lab / "local" / "roms" / "SFC"
    sav = lab / "local" / "pk" / "mgba"
    for d in (gba, sfc, sav / "GBA"):
        d.mkdir(parents=True, exist_ok=True)
    (gba / "Alpha.gba").write_bytes(b"rom-alpha-v1")
    for idx in range(1, 11):
        (gba / f"Alpha{idx}.gba").write_bytes(f"rom-alpha-{idx}".encode("ascii"))
    (sfc / "Beta.sfc").write_bytes(b"rom-beta-v1")
    for idx in range(1, 6):
        (sfc / f"Beta{idx}.sfc").write_bytes(f"rom-beta-{idx}".encode("ascii"))
    (sav / "GBA" / "Alpha.srm").write_bytes(b"sram-v1")

    scopes = [
        {"id": "roms-gba", "local": str(gba), "remote": "Gaming/roms/gba", "enabled": True, "label": "GBA ROM"},
        {"id": "roms-sfc", "local": str(sfc), "remote": "Gaming/roms/sfc", "enabled": True, "label": "SFC ROM"},
        {"id": "pk-gba-s", "local": str(sav), "remote": "Gaming/saves/mgba/p",
         "format": "pickles", "rom_scope": "roms-gba", "enabled": True, "label": "GBA ゲーム内セーブ"},
    ]
    write_json(root / "profile.json", {
        "model": "rg35xxh", "device": "d1", "rclone": str(rclone), "scopes": scopes,
    })
    return lab, root, gba, sfc, sav


def spy_rclone_calls(app):
    calls = []
    orig = drive_sync.App.call

    def wrapped(self, *args, **kwargs):
        sub = str(args[0]) if args else "other"
        if sub == "bisync" and "--help" in args:
            sub = "bisync_help"
        calls.append(sub)
        return orig(self, *args, **kwargs)

    with patch.object(drive_sync.App, "call", wrapped):
        app.sync()
    return calls


def sync_skip_test(base: Path, rclone: Path):
    lab, root, gba, sfc, sav = setup_lab(base, rclone)
    guard_calls = {"n": 0}

    def counted_guard():
        guard_calls["n"] += 1

    app = App(root, lab=lab, guard=counted_guard)

    # 1. 初回: 全3範囲が通常同期 (skipped=0)
    with patch("drive_sync.timestamp_text", return_value="2026-12-16 15:00"):
        c_init = spy_rclone_calls(app)
    assert "bisync" in c_init and c_init.count("bisync") == 3
    st_init = read(app.report_root / "sync-status.json")
    assert st_init["current"]["counts"] == {"synced": 3, "skipped": 0, "waiting": 0, "stopped": 0}
    assert all(sc["state"] == "完了" and sc["skipped"] is False for sc in st_init["current"]["scopes"])

    # baseline.json と state/*.lst の初期内容を記録（無変更省略時に書き換わらないこと: S1-R04）
    state_snapshots = {}
    for sid in ("roms-gba", "roms-sfc", "pk-gba-s"):
        pair = app.state_root / sid
        state_snapshots[sid] = {
            "baseline": (pair / "baseline.json").read_bytes(),
            "lst": {p.name: p.read_bytes() for p in sorted((pair / "state").glob("*.lst"))},
        }

    # 2. 無変更: 全3範囲が省略され、bisync/bisync_help/事後lsjsonはゼロ、rclone起動=3*2=6回
    guard_before = guard_calls["n"]
    with patch("drive_sync.timestamp_text", return_value="2026-12-16 15:05"):
        c_skip = spy_rclone_calls(app)
    assert c_skip == ["lsjson"] * 6, c_skip
    # S1-R01: App.sync(1) + loop(3) + skip前guard(3) + (note: pickles guard inside prepare/before local)
    assert guard_calls["n"] >= guard_before + 7
    st_skip = read(app.report_root / "sync-status.json")
    assert st_skip["current"]["state"] == "完了"
    assert st_skip["last_success_at"] == "2026-12-16 15:05"
    assert st_skip["current"]["counts"] == {"synced": 0, "skipped": 3, "waiting": 0, "stopped": 0}
    assert st_skip["current"]["summary"] == "変更なし（3 件すべて同期省略）"
    assert all(sc["state"] == "変更なし" and sc["stage"] == "同期省略" and sc["skipped"] is True
               for sc in st_skip["current"]["scopes"])
    # S1-R04: result.json が今回結果へ更新され、存在しないバックアップ先を含まない
    res_skip = read(app.report_root / "result.json")
    assert res_skip["status"] == "変更なし（同期省略）" and res_skip.get("skipped") is True
    assert "local_backup" not in res_skip and "drive_backup" not in res_skip
    rows_ui, _ = result_view(app.root, app.report_root)
    assert any("[変更なし: 同期省略]" in line for line in rows_ui), rows_ui
    detail_lines = result_detail_rows(st_skip["current"]["scopes"][0])
    assert not any("退避先" in line for line in detail_lines), detail_lines
    # S1-R04: baseline と .lst が無変更省略時に書き換わっていないこと
    for sid, snap in state_snapshots.items():
        pair = app.state_root / sid
        assert (pair / "baseline.json").read_bytes() == snap["baseline"]
        assert {p.name: p.read_bytes() for p in sorted((pair / "state").glob("*.lst"))} == snap["lst"]

    # 3. S1-R01: 省略確定直前の guard() で停止した場合、省略結果で result.json を上書きせず停止記録となる
    hit = {"count": 0}

    def stop_on_skip_guard():
        hit["count"] += 1
        # App.sync 冒頭(1), loop1(2), guard before skip1(3) で停止させる
        if hit["count"] >= 3:
            raise Stop("ゲーム実行中は同期できません")

    old_result = read(app.report_root / "result.json")
    write_json(app.report_root / "result.json", {**old_result, "sentinel": "keep"})
    app_guarded = App(root, lab=lab, guard=stop_on_skip_guard)
    try:
        app_guarded.sync()
    except Stop as err:
        assert "ゲーム実行中" in str(err)
    else:
        raise AssertionError("省略直前の guard で停止しませんでした")
    assert read(app.report_root / "result.json").get("sentinel") == "keep"
    st_guard = read(app.report_root / "sync-status.json")
    assert st_guard["current"]["state"] == "停止"
    assert st_guard["current"]["scopes"][0]["state"] == "停止"
    assert st_guard["current"]["scopes"][1]["stage"] == "未実施で停止"

    # 4. S1-R02: 同一サイズ・同一 mtime で中身だけ書き換えた場合も MD5 で検出し、省略せず bisync 実行する
    target_gba = gba / "Alpha.gba"
    orig_stat = target_gba.stat()
    orig_bytes = target_gba.read_bytes()
    edited_bytes = b"rom-ALPHA-v1"
    assert len(edited_bytes) == len(orig_bytes)
    target_gba.write_bytes(edited_bytes)
    os.utime(target_gba, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
    c_same_meta = spy_rclone_calls(app)
    assert c_same_meta.count("bisync") == 1  # roms-gba のみ bisync, 他2つは省略!
    st_local = read(app.report_root / "sync-status.json")
    assert st_local["current"]["counts"] == {"synced": 1, "skipped": 2, "waiting": 0, "stopped": 0}
    assert [sc["state"] for sc in st_local["current"]["scopes"]] == ["完了", "変更なし", "変更なし"]
    assert (lab / "remote" / "Gaming" / "roms" / "gba" / "Alpha.gba").read_bytes() == edited_bytes

    # 5. Drive(remote) 側のみの更新・削除検出（他16範囲と同様、他範囲は省略しつつ変更範囲のみ bisync）
    rem_beta = lab / "remote" / "Gaming" / "roms" / "sfc" / "Beta.sfc"
    rem_beta.write_bytes(b"rom-beta-from-drive")
    (lab / "remote" / "Gaming" / "roms" / "sfc" / "Gamma.sfc").write_bytes(b"rom-gamma-added")
    c_remote = spy_rclone_calls(app)
    assert c_remote.count("bisync") == 1
    assert (sfc / "Beta.sfc").read_bytes() == b"rom-beta-from-drive"
    assert (sfc / "Gamma.sfc").read_bytes() == b"rom-gamma-added"
    rem_gamma = lab / "remote" / "Gaming" / "roms" / "sfc" / "Gamma.sfc"
    rem_gamma.unlink()
    c_del = spy_rclone_calls(app)
    assert c_del.count("bisync") == 1 and not (sfc / "Gamma.sfc").exists()

    # 6. 両側変更（競合時は既存通り停止・両端保全、未実施範囲は未実施で停止）
    (gba / "Alpha.gba").write_bytes(b"gba-local-conflict")
    (lab / "remote" / "Gaming" / "roms" / "gba" / "Alpha.gba").write_bytes(b"gba-remote-conflict")
    try:
        app.sync()
    except Stop as err:
        assert "競合" in str(err)
    else:
        raise AssertionError("両側競合で停止しませんでした")
    st_conf = read(app.report_root / "sync-status.json")
    assert st_conf["current"]["state"] == "停止"
    assert st_conf["current"]["scopes"][1]["stage"] == "未実施で停止"
    # 競合版を保全アーカイブへ退避し、元のファイル名を両端一致させて再開確認
    conf_rep = read(app.report_root / "result.json")
    conf_arc = Path(conf_rep["conflict_archive"])
    conf_arc.mkdir(parents=True, exist_ok=True)
    for cname in conf_rep["conflicts"]:
        (conf_arc / cname).write_bytes((gba / cname).read_bytes())
    (gba / "Alpha.gba").write_bytes(edited_bytes)
    (lab / "remote" / "Gaming" / "roms" / "gba" / "Alpha.gba").write_bytes(edited_bytes)
    app.sync()
    for cname in conf_rep["conflicts"]:
        (gba / cname).unlink(missing_ok=True)
        (lab / "remote" / "Gaming" / "roms" / "gba" / cname).unlink(missing_ok=True)
    app.sync()

    # 7. S1-R03: Pickles ローカル変更 / Drive 側更新による反映待ちが「変更なし」に誤集計されないこと
    # 7a. ローカル Pickles セーブ更新 -> bisync 実行
    (sav / "GBA" / "Alpha.srm").write_bytes(b"sram-v2-local")
    c_pk_loc = spy_rclone_calls(app)
    assert c_pk_loc.count("bisync") == 1
    st_pk_loc = read(app.report_root / "sync-status.json")
    assert st_pk_loc["current"]["counts"] == {"synced": 1, "skipped": 2, "waiting": 0, "stopped": 0}

    # 7b. 別端末からの Pickles archive 更新模擬 (bytes 変更) -> bisync 後に「反映待ち」となり skipped にならない
    rem_tar = lab / "remote" / "Gaming" / "saves" / "mgba" / "p" / "pickles.tar"
    rem_tar.write_bytes(rem_tar.read_bytes() + b"\x00" * 512)
    with patch("drive_sync.timestamp_text", return_value="2026-12-16 15:20"):
        c_pk_rem = spy_rclone_calls(app)
    assert c_pk_rem.count("bisync") == 1
    st_wait = read(app.report_root / "sync-status.json")
    assert st_wait["current"]["counts"] == {"synced": 0, "skipped": 2, "waiting": 1, "stopped": 0}
    assert st_wait["last_success_at"] == "2026-12-16 15:20"  # 従来の最終成功日時仕様を維持
    assert "反映待ち" in st_wait["current"]["summary"]

    # 7c. 反映待ち保護中の再同期 -> 残り2範囲は省略、Pickles は保護されて「反映待ち」維持（skipped に混ぜない）
    c_pk_hold = spy_rclone_calls(app)
    assert c_pk_hold == ["lsjson"] * 4, c_pk_hold
    st_hold = read(app.report_root / "sync-status.json")
    assert st_hold["current"]["counts"] == {"synced": 0, "skipped": 2, "waiting": 1, "stopped": 0}
    assert st_hold["current"]["scopes"][2]["skipped"] is False
    # 反映待ち後片付け
    (app.state_root / "pk-gba-s" / "pickles-received.json").unlink()
    orig_tar = hashlib.sha256((app.state_root / "pk-gba-s" / "bundle" / "pickles.tar").read_bytes()).hexdigest()
    write_json(app.state_root / "pk-gba-s" / "pickles-origin.json", orig_tar)
    app.sync()

    # 8. S1-R03 / S1-R02: pickles-origin.json 欠損や bundle_sha256 不整合時は省略を許可しないこと
    origin_p = app.state_root / "pk-gba-s" / "pickles-origin.json"
    origin_saved = origin_p.read_text(encoding="utf-8")
    origin_p.unlink()
    c_no_origin = spy_rclone_calls(app)
    assert c_no_origin == ["lsjson"] * 4, c_no_origin
    st_no_orig = read(app.report_root / "sync-status.json")
    assert st_no_orig["current"]["counts"] == {"synced": 0, "skipped": 2, "waiting": 1, "stopped": 0}
    (app.state_root / "pk-gba-s" / "pickles-received.json").unlink()
    origin_p.write_text(origin_saved, encoding="utf-8")
    # baseline["bundle_sha256"] 不整合時は pickles_consistent=False となり bisync が実行されること
    pk_base_p = app.state_root / "pk-gba-s" / "baseline.json"
    pk_base = read(pk_base_p)
    pk_base["bundle_sha256"] = "0" * 64
    write_json(pk_base_p, pk_base)
    c_mismatch = spy_rclone_calls(app)
    assert c_mismatch.count("bisync") == 1
    app.sync()

    # 9. S1-R02: pending.json / RCLONE_TEST 欠損 / inventory 失敗時は例外を握り潰さず安全停止
    write_json(root / "pending.json", {"status": "停止"})
    try:
        app.sync()
    except Stop as err:
        assert "pending.json" in str(err)
    else:
        raise AssertionError("pending.json 残存で停止しませんでした")
    (root / "pending.json").unlink()

    marker_saved = (gba / "RCLONE_TEST").read_bytes()
    (gba / "RCLONE_TEST").unlink()
    try:
        app.sync()
    except Stop as err:
        assert "端点マーカー" in str(err)
    else:
        raise AssertionError("マーカー欠損で停止しませんでした")
    (gba / "RCLONE_TEST").write_bytes(marker_saved)

    # 9b. S1-R02: inventory 失敗を握り潰さず安全停止すること
    def broken_inv(*args, **kwargs):
        raise Stop("inventory rclone 模擬障害")
    with patch.object(drive_sync.App, "inventory", side_effect=broken_inv):
        try:
            app.sync()
        except Stop as err:
            assert "模擬障害" in str(err)
        else:
            raise AssertionError("inventory 失敗を握り潰しました")

    # 10. S1-R01 / S1-R04: guard() が省略確定直前に実行され、sync-status 書込不能時も result.json は正確に記録されること
    guard_before_10 = guard_calls["n"]
    app.sync()
    # loop前(3回以上) + 省略直前(3回) を含め、計 4 回以上 guard が呼ばれていること
    assert guard_calls["n"] >= guard_before_10 + 4, (guard_before_10, guard_calls["n"])

    with patch("drive_sync.write_sync_status", side_effect=OSError("模擬書込不能")):
        app.sync()
    assert (app.report_root / "sync-status-unconfirmed.json").exists()
    rep_after = read(app.report_root / "result.json")
    assert rep_after["skipped"] is True and rep_after["status"] == "変更なし（同期省略）"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="s1-", ignore_cleanup_errors=True) as tmp:
        sync_skip_test(Path(tmp), args.rclone.resolve(strict=True))
    print("PASS Issue #36 S1 受入試験（無変更省略・同サイズ同時刻編集・削除競合・Pickles整合・安全停止・結果記録）")


if __name__ == "__main__":
    main()
