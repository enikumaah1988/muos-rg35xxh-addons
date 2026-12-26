"""同期対象設定・一括設定の改善（Issue #20）の検証。"""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from drive_gui import run as run_gui, scope_groups, scope_status
from drive_sync import App


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def gui_commands(app, commands):
    screen = Mock()
    screen.api.SDL_PollEvent.side_effect = [True, False] * (len(commands) + 3)
    with patch("drive_gui.command", side_effect=commands), patch("drive_gui.sleep"):
        run_gui(screen, app)
    return screen


def scope_settings_test(base, rclone):
    lab = base / "lab"
    root = base / "cfg"
    root.mkdir(parents=True)
    for d in ("roms/GBA", "roms/SFC", "roms/PS", "pickles/sram/mgba", "pickles/state/mgba"):
        (lab / "local" / d).mkdir(parents=True, exist_ok=True)
    (lab / "local" / "roms" / "GBA" / "keep.gba").write_bytes(b"gba-data")

    scopes = [
        {"id": "roms-gba", "local": str(lab / "local" / "roms" / "GBA"), "remote": "Gaming/roms/gba", "enabled": False, "label": "GBA ROM"},
        {"id": "roms-sfc", "local": str(lab / "local" / "roms" / "SFC"), "remote": "Gaming/roms/sfc", "enabled": False, "label": "SFC ROM"},
        {"id": "roms-ps1", "local": str(lab / "local" / "roms" / "PS"), "remote": "Gaming/roms/ps1", "enabled": False, "label": "PS1 ROM"},
        {"id": "pickles-mgba-saves", "local": str(lab / "local" / "pickles" / "sram" / "mgba"), "remote": "Gaming/saves/mgba/pickles", "format": "pickles", "rom_scope": "roms-gba", "enabled": False, "label": "GBA セーブ"},
        {"id": "pickles-mgba-states", "local": str(lab / "local" / "pickles" / "state" / "mgba"), "remote": "Gaming/states/mgba/pickles", "format": "pickles", "rom_scope": "roms-gba", "enabled": False, "label": "GBA ステート"},
    ]
    write_json(root / "profile.json", {"model": "rg35xxh", "device": "rg35xxh-test", "rclone": str(rclone), "scopes": scopes})
    app = App(root, lab=lab, guard=lambda: None)

    # 1. 全機種横断の種別一括 ON（ROM をすべて ON -> 3件有効、非対応や他種別には影響しない）
    commands = [
        "down", "left", "accept",          # 同期対象 (home.data -> scopes 機種別)
        "tab_next",                        # 種別一括タブ (R -> scope-all-types, ROM = 0)
        "accept",                          # 確認画面へ (scope-bulk-confirm, 戻る初期=0)
        "down", "accept",                  # すべて ON にする (btn 1)
        "back", "back",                    # scopes/scope-all-types -> home -> exit
    ]
    gui_commands(app, commands)
    assert [s["enabled"] for s in app.scopes] == [True, True, True, False, False]

    # 2. 機種単位の一括 ON（GBA を一括 ON -> GBA の ROM + セーブ + ステートすべて ON）
    commands = [
        "down", "left", "accept",          # 同期対象 (GBA = index 0)
        "right",                           # 右ペイン (ROM = 0)
        "down", "down", "down", "down", "down", "accept",  # この機種を一括 ON (5 categories -> index 5) -> 確認画面
        "down", "accept",                  # 対象を確認し確定 (btn 1)
        "back", "back",
    ]
    gui_commands(app, commands)
    assert [s["enabled"] for s in app.scopes] == [True, True, True, True, True]

    # 3. PS1 の未対応カテゴリー（ゲーム内セーブ）を選択しても有効化されず、安全停止メッセージのみ
    commands = [
        "down", "left", "accept",          # 同期対象
        "down", "down", "right",           # PS1 (index 2) -> 右ペイン (ROM = 0)
        "down", "accept",                  # ゲーム内セーブ (未対応, index 1)
        "back", "back",
    ]
    screen = gui_commands(app, commands)
    assert any("未対応の範囲は有効化できません" in str(call.args[3]) for call in screen.draw.call_args_list)

    # 4. 有効な同期対象を確認 (5 件) -> 範囲の対応付けへ遷移して確認できる
    commands = [
        "down", "left", "accept",          # 同期対象 (GBA)
        "right",                           # 右ペイン
        "down", "down", "down", "down", "down", "down", "down", "down", "accept",  # 有効な同期対象一覧 (index 8)
        "accept",                          # 先頭範囲の対応付け詳細
        "back", "back", "back", "back",
    ]
    screen = gui_commands(app, commands)
    titles = [call.args[0] for call in screen.draw.call_args_list]
    assert any("有効な同期対象 (5 件)" in t for t in titles) and "範囲の対応付け" in titles

    # 5. 設定変更だけでローカルデータ削除・移動・同期が発生しないこと
    assert (lab / "local" / "roms" / "GBA" / "keep.gba").read_bytes() == b"gba-data"
    assert not (root / "rg35xxh-test").exists()

    # 6. 上流 R01/R02（未検証・共有コア非対応範囲）を一括設定や種別設定で誤って有効化しないこと
    commands = [
        "down", "left", "accept",          # 同期対象
        "tab_next",                        # 種別一括タブ
        "down", "accept",                  # ゲーム内セーブ (index 1) -> 確認画面
        "down", "down", "accept",          # すべて OFF にする (btn 2)
        "back", "back",
    ]
    gui_commands(app, commands)
    assert app.scopes[3]["enabled"] is False
    assert [s["id"] for s in app.scopes] == ["roms-gba", "roms-sfc", "roms-ps1", "pickles-mgba-saves", "pickles-mgba-states"]

    # 7. 同期ロック保持中の変更拒否（exclusive による排他保護）
    (root / "sync.lock").write_text("999\n", encoding="ascii")
    try:
        try:
            app.set_scopes_enabled([0, 1], False)
            raise AssertionError("同期ロック中は変更を拒否すべきです")
        except FileExistsError:
            pass
    finally:
        (root / "sync.lock").unlink()
    print("PASS 同期対象一括ON/OFF・種別一括設定・非対応保護・有効対象確認・非破壊・排他維持")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="ss-") as temp:
        scope_settings_test(Path(temp), args.rclone.resolve(strict=True))


if __name__ == "__main__":
    main()
