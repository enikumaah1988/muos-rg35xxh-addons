# GDriveSync UI v2 Phase 2 技術契約（Issue #42 / UX-07）

- 対象リポジトリ: `enikumaah1988/muos-rg35xxh-addons`
- 対象機能: `cloud-sync/mvp/`（ADD-01 GDriveSync UI v2 Phase 2）
- 設計正本: [`UI-DESIGN-V2-PHASE2-ISSUE42.md`](UI-DESIGN-V2-PHASE2-ISSUE42.md)
- 前提契約: [`UI-V2-PHASE1-TECH-CONTRACT.md`](UI-V2-PHASE1-TECH-CONTRACT.md) / [`SYNC-RESULT-CONTRACT.md`](SYNC-RESULT-CONTRACT.md)

---

## 1. Phase 2 要件・確認項目 `R01〜R14` と実装・検証対応表

| ID | 要件 | 主な実装関数・モジュール | 受入試験 |
|---|---|---|---|
| `R01` | 全画面共通の結果判定・表示語彙 | `home_status.resolve_execution_result`, `describe_run_record`, `drive_gui.OUTCOME_DISPLAY`, `drive_gui.home_v2_view` | `test-phase2-issue42.py` (`T06〜T09`) |
| `R02` | 異常終了・開始前停止・途中中断・不明段階の根拠分離 | `drive_sync.App.sync` (`stop_phase`), `home_status._detect_stop_phase`, `describe_run_record` | `test-phase2-issue42.py` (`T07`) |
| `R03` | 原因詳細・影響・次の確認先・安全誘導 | `drive_gui._classify_cause_hint`, `build_reason_detail_blocks`, `build_tech_detail_blocks` | `test-phase2-issue42.py` (`T10〜T11`) |
| `R04` | 日時・所要時間・不明値・Pickles 反映照合後のみ「反映済」 | `drive_gui.perform` (`apply_pending_verify`), `build_apply_result_blocks`, `format_duration` | `test-phase2-issue42.py` (`T14`) |
| `R05` | `SDL2_ttf` 実幅折返し・5分類以上2段チップ・大数値対応・`WARN` 色統一 | `ui_theme.layout_scroll_lines`, `Screen.draw_view` (`result-v2`, `scroll-text`), `WARN` | `test-phase2-issue42.py` (`T15`), PC SDL2 実描画 |
| `R06` | 安定ID・独立スクロール・端位置ガイド・A/B押下持越し禁止・復元 | `drive_gui._edge_dir_guide`, `enter`, `pop_nav`, `raw_input_event`, `command`, `arm_release` | `test-phase2-issue42.py` (`T11, T13, T16`) |
| `R07` | 過去履歴の読取専用化・旧履歴(`scopes`無)・他同期先分離 | `drive_gui.build_history_v2_view`, `build_result_v2_view(context="past")`, `home_status.observe_history` | `test-phase2-issue42.py` (`T08, T09, T11`) |
| `R08` | 過去の反映待ちと現在可否の分離・`status-detail` 経由の安全な `receive` 到達 | `drive_gui.build_status_detail_blocks`, `build_reason_detail_blocks`, `allow_op` | `test-phase2-issue42.py` (`T10`) |
| `R09` | UX-07: 自アプリ正常処理中 `pending.json` の識別と安全維持 | `drive_sync.SyncLifecycleTracker`, `home_status.verify_owned_active_pending`, `_evaluate_access_and_notices` | `test-phase2-issue42.py` (`T01〜T05`) |
| `R10` | 終了直後の再取得・状態再評価・残存警告の即時復帰 | `drive_gui.run` (`worker_done`, `confirming_result`, `refresh_snapshot`) | `test-phase2-issue42.py` (`T05, T06`) |
| `R11` | 終了イベント≠成功、`active_attempt` と実記録の一致照合 | `home_status.resolve_execution_result`, `drive_gui.run` (`start_sync`, `active_attempt`) | `test-phase2-issue42.py` (`T06〜T08`), `test-async-sync-ui.py` |
| `R12` | `confirm` 開始直前の同期先ID・有効範囲集合・実行許可の再照合 | `drive_gui.build_confirm_v2_view`, `build_confirm_targets_blocks`, `confirm_guard_key` | `test-phase2-issue42.py` (`T12`) |
| `R13` | `synced+unchanged+pending_apply` 分子・8分類・未知集計≠0 | `drive_sync.summarize_scope_counts`, `normalize_run_record`, `home_status._run_counts_valid` | `test-phase2-issue42.py` (`T09`), `test-sync-skip.py` |
| `R14` | `D09` 文言統一・機種名識別・`技術詳細` 分離 | `drive_gui._scope_display_name`, `build_tech_detail_blocks`, `apply-confirm` / `sync-progress` タイトル | `test-phase2-issue42.py` (`T10〜T15`), `test-ui-refresh.py` |

---

## 2. `R09` UX-07 メモリ内ライフサイクル照合契約

`pending.json` の生成・削除・破損復旧・`sync.lock` / `pickles-apply.json` による実行禁止条件は一切変更しない。
表示上の「未完了の同期処理があります」（`P_PENDING_INCOMPLETE`）のみを抑制する場合、[`verify_owned_active_pending`](home_status.py#L714-L743) が以下の **7条件すべて** を満たすときのみ `True` と判定する。

1. `profile_consistency["status"] == "consistent"`
2. `activity["self_state"] == "sync"` かつ `activity["external_state"] == "idle"`
3. `pending["sync_pending"] == "present"`（`lstat` / JSON 読取成功、symlink・読取不能でない）
4. `SyncLifecycleTracker` が `attempt_active == True` かつ `pending_active == True` かつ `phase == "bisync"`
5. `run_id` および `scope_id` が空でなく、`destination_id == expected_destination_id(app)`
6. ディスク上の `pending_data == lifecycle["pending_payload"]`
7. 生成時の `(st_ino, st_size)`（`pending_stat`）が現在観測値と一致

条件を 1 つでも欠く場合（開始前・終了後・外部改変・外部ロック・取得不能・symlink 化）は即座に `False` となり、`P_PENDING_INCOMPLETE` または `P_PENDING_UNAVAILABLE` を維持・復帰する。また `sync_access` / `apply_access` の安全停止判定には影響しない。

---

## 3. `R11` 実行結果共通優先判定契約

[`resolve_execution_result`](home_status.py#L993-L1094) は優先順 `1..8`（および初回/未記録の `9`）で全画面共有の結果を返す。

1. **同期中 (`running`)**: `activity["self_state"] == "sync"`
2. **結果確認中 (`confirming`)**: `worker_done` 受信後〜次フレームの再照合完了前（成功文言・旧集計を出さない）
3. **結果未確認 (`unconfirmed`)**:
   - `active_attempt["completed"]` かつ `recording_failed` / `emitted_run_id` 欠落 / `run_id` 不一致 / `destination_id` 不一致（`expects_lifecycle=False` の模擬でも `sync-status.json` 不在時は `unconfirmed`）
   - `profile_consistency != "consistent"` または `history["status"] in ("unconfirmed", "unavailable")`
   - レコード内の `destination_id` 不一致、`counts` 不整合、`結論="完了"` なのにエラー/未実行あり等の矛盾
4. **異常終了 (`abnormal_ended`)**: 強制停止・未完了正規化あり
5. **停止／失敗 (`stopped` / `failed`)**: `stop_phase` に応じ `開始不可` / `中断` / `同期停止`、または `同期失敗`
6. **反映待ち (`pending_apply`)**: 正常終了かつ `counts["pending_apply"] > 0`（`WARN` `(251, 191, 36)` で表示統一）
7. **変更なし (`unchanged`)**: 正常終了かつ `total > 0` かつ `unchanged == total`
8. **同期完了 (`synced`)**: その他の正常終了
9. **履歴なし／未記録**: `never_synced_confirmed` 時のみ `未実行`（まだ同期していません）。確認不能なら `同期履歴なし`、過去証拠ありなら `履歴未記録`。
