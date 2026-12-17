# GDriveSync UI v2 Phase 2 技術契約（Issue #42 / UX-07）

- 対象リポジトリ: `enikumaah1988/muos-rg35xxh-addons`
- 対象機能: `cloud-sync/mvp/`（ADD-01 GDriveSync UI v2 Phase 2）
- 設計正本: [`UI-DESIGN-V2-PHASE2-ISSUE42.md`](UI-DESIGN-V2-PHASE2-ISSUE42.md)
- 前提契約: [`UI-V2-PHASE1-TECH-CONTRACT.md`](UI-V2-PHASE1-TECH-CONTRACT.md) / [`SYNC-RESULT-CONTRACT.md`](SYNC-RESULT-CONTRACT.md)

---

## 1. Phase 2 要件・確認項目 `R01〜R14` と実装・検証対応表

| ID | 要件 | 主な実装関数・モジュール | 受入試験 |
|---|---|---|---|
| `R01` | 全画面共通の結果判定・表示語彙・実行前過去流用禁止 | `home_status.resolve_execution_result`, `describe_run_record`, `drive_gui.home_v2_view` | `test-phase2-issue42.py` (`T06〜T09`, `AT-02`) |
| `R02` | 異常終了・開始前停止・途中中断・不明段階の根拠分離 | `drive_sync.App.sync` (`stop_phase`), `home_status._detect_stop_phase`, `describe_run_record` | `test-phase2-issue42.py` (`T07`) |
| `R03` | 原因詳細・影響・次の確認先・安全誘導・過去隔離・技術情報分離 | `drive_gui._classify_cause_hint`, `build_reason_detail_blocks`, `build_tech_detail_blocks` | `test-phase2-issue42.py` (`T10〜T11`, `AT-06〜07`) |
| `R04` | 日時・所要時間・不明値・Pickles 記録整合後のみ「反映済」 | `drive_gui.perform` (`apply_pending_verify`), `build_apply_result_blocks`, `format_duration` | `test-phase2-issue42.py` (`T14`, `AT-07`) |
| `R05` | `SDL2_ttf` 実幅折返し・5分類以上2段チップ・大数値対応・`WARN` 色統一 | `ui_theme.layout_scroll_lines`, `Screen.draw_view` (`result-v2`, `scroll-text`), `WARN` | `test-phase2-issue42.py` (`T15`), PC SDL2 実描画 |
| `R06` | 安定ID・動的ボタンID追従・読専スクロール・確定時再照合・押下持越し禁止 | `drive_gui._edge_dir_guide`, `enter`, `pop_nav`, `scroll_btn_id`, `arm_release` | `test-phase2-issue42.py` (`T11, T13, T16`, `AT-05`) |
| `R07` | 過去履歴の読取専用化・旧履歴(`scopes`無)・他同期先分離・矛盾/未確認分離 | `drive_gui.build_history_v2_view`, `build_result_v2_view(context="past")`, `home_status.observe_history` | `test-phase2-issue42.py` (`T08, T09, T11`, `AT-03, AT-06`) |
| `R08` | 過去の反映待ちと現在可否の分離・`status-detail` 経由の安全な `receive` 到達 | `drive_gui.build_status_detail_blocks`, `build_reason_detail_blocks`, `allow_op` | `test-phase2-issue42.py` (`T10`, `AT-06`) |
| `R09` | UX-07: 自アプリ正常処理中 `pending.json` の単一FD厳密識別と安全維持 | `drive_sync.SyncLifecycleTracker`, `home_status.observe_json_and_stat`, `verify_owned_active_pending` | `test-phase2-issue42.py` (`T01〜T05`, `AT-01`) |
| `R10` | 終了直後の再取得・状態再評価・縮退時結果未確認・残存警告復帰 | `drive_gui.run` (`worker_done`, `confirming_result`, `_safe_degraded_snapshot`) | `test-phase2-issue42.py` (`T05, T06`, `AT-04`) |
| `R11` | 終了イベント≠成功、`active_attempt` と実記録の一致照合・設定変更時リセット | `home_status.resolve_execution_result`, `drive_gui.run` (`start_sync`, `perform`, `active_attempt`) | `test-phase2-issue42.py` (`T06〜T08`, `AT-02`), `test-async-sync-ui.py` |
| `R12` | `confirm` 開始直前再照合・開始不可時の「戻る」初期フォーカス・有効範囲維持 | `drive_gui.build_confirm_v2_view`, `build_confirm_targets_blocks`, `confirm_guard_key` | `test-phase2-issue42.py` (`T12`, `AT-07`) |
| `R13` | `synced+unchanged+pending_apply` 分子・8分類・件数/状態矛盾検知・範囲未確認表記 | `drive_sync.summarize_scope_counts`, `home_status._inspect_run_counts`, `build_result_scopes_view` | `test-phase2-issue42.py` (`T09`, `AT-03, AT-07`), `test-sync-skip.py` |
| `R14` | `D09` 文言統一・機種名識別・通常導線での内部ファイル名非露出・`技術詳細` 分離 | `drive_gui._scope_display_name`, `home_status._sanitize_notice_line`, `build_tech_detail_blocks` | `test-phase2-issue42.py` (`T10〜T15`, `AT-07`), `test-ui-refresh.py` |

---

## 2. `R09` UX-07 メモリ内ライフサイクル照合契約

`pending.json` の生成・削除・破損復旧・`sync.lock` / `pickles-apply.json` による実行禁止条件は一切変更しない。
表示上の「未完了の同期処理があります」（`P_PENDING_INCOMPLETE`）のみを抑制する場合、[`verify_owned_active_pending`](home_status.py) が以下の **7条件すべて** を満たすときのみ `True` と判定する。

1. `profile_consistency["status"] == "consistent"`
2. `activity["self_state"] == "sync"` かつ `activity["external_state"] == "idle"`
3. `pending["sync_pending"] == "present"`（`observe_json_and_stat` による `O_NOFOLLOW` 単一オープン前後の `(st_ino, st_size, st_mtime_ns, st_dev)` 4 要素一貫照合（`_stat_sig`）・FD `fstat` 上の JSON 読取・`collect_home_snapshot` におけるスナップショット確定直前再照合（`_path_lstat_sig`）、および `lightweight_probe` / `_probe_matches_snap` の 4 要素 `pending_sig` 再照合に不整合がないこと）
4. `SyncLifecycleTracker` が `attempt_active == True` かつ `pending_active == True` かつ `phase == "bisync"`
5. `run_id`・`scope_id`・`destination_id`（および `expected_destination_id(app)`）がいずれも非空で `destination_id == expected_destination_id(app)`
6. ディスク上の `pending_data == lifecycle["pending_payload"]`
7. 生成時の有効 `(st_ino, st_size, st_mtime_ns, st_dev)` 4 要素識別情報（`pending_stat`、欠損・取得不能時は禁止）が観測 FD の `fstat` 値と一致

条件を 1 つでも欠く場合（開始前・終了後・生成時/観測時の `pending_stat` 欠損・空の接続先ID・別inode置換・同一inode/同一サイズ改変（`st_mtime_ns` / `st_dev` 不一致）・外部改変・外部ロック・取得不能・symlink 化）は即座に `False` となり、`P_PENDING_INCOMPLETE` または `P_PENDING_UNAVAILABLE` を維持・復帰する。`pending.json` 観測時の異常は同期本体 (`drive_sync.py`) へ波及させず表示判定のみ安全側へ倒す。また `sync_access` / `apply_access` の安全停止判定には影響しない。

---

## 3. `R11` 実行結果共通優先判定契約

[`resolve_execution_result`](home_status.py) は優先順 `1..8`（および初回/未記録の `9`）で全画面共有の結果を返す。

1. **同期中 (`running`)**: `activity["self_state"] == "sync"`。`sync-progress`・`home_v2_view` ともに `execution_result["run"]` のみを参照し、`state == "同期中"`・`run_id == active_attempt["emitted_run_id"]`（`lifecycle` 非対応スタブ時は除く）・接続先ID一致をすべて満たす今回記録がない間は準備中表示とし、前回完了記録を流用しない。`invalidate_conn`（接続・反映キャッシュ破棄）と `active_attempt` 初期化（`reset_attempt` による接続先切替時のみ）を分離し、同一同期先の認証操作・反映後でも結果未確認を保持し、後続の正当な新規 `start_sync()` での更新は妨げない
2. **結果確認中 (`confirming`)**: `worker_done` 受信後〜次フレームの再照合完了前（成功文言・旧集計を出さない）。再照合不成立時は `_safe_degraded_snapshot` が `owned_active_pending=False` と `execution_result` を補完して `unconfirmed` へ安全縮退させる
3. **結果未確認 (`unconfirmed`)**:
   - `active_attempt["completed"]` かつ `recording_failed` / `emitted_run_id` 欠落 / `run_id` 不一致 / `destination_id` 欠落・空文字・不一致（`expects_lifecycle=False` の模擬でも `sync-status.json` 不在時は `unconfirmed`）
   - `profile_consistency != "consistent"` または `history["status"] in ("unconfirmed", "unavailable")`
   - `_inspect_run_counts` / `_dest_id_state` により `destination_id` 不一致/欠損、`counts` と `scopes` の各項目・総数矛盾、不正 `outcome`、`"完了"` なのにエラー/未実行混在などを検知した場合（`scopes` 未収録の妥当な旧履歴形式は維持）。過去履歴 `previous` の破損 (`prev_corrupt`) も正規化で上書きせず `observe_history`〜`build_history_v2_view` まで保持し、最新正常・過去破損時も過去行を正常完了扱いにしない
4. **異常終了 (`abnormal_ended`)**: 強制停止・未完了正規化あり
5. **停止／失敗 (`stopped` / `failed`)**: `stop_phase` に応じ `開始不可` / `中断` / `同期停止`、または `同期失敗`
6. **反映待ち (`pending_apply`)**: 正常終了かつ `counts["pending_apply"] > 0`（`WARN` `(251, 191, 36)` で表示統一）
7. **変更なし (`unchanged`)**: 正常終了かつ `total > 0` かつ `unchanged == total`
8. **同期完了 (`synced`)**: その他の正常終了
9. **履歴なし／未記録**: `never_synced_confirmed` 時のみ `未実行`（まだ同期していません）。確認不能なら `同期履歴なし`、過去証拠ありなら `履歴未記録`。

---

## 4. 画面隔離・動的ボタン・表示整理契約（`M05〜M06 / m01〜m05`）

- **動的ボタンID追従 (`M05`)**: `status-detail` / `reason-detail` / `confirm` は表示インデックスではなく `scroll_btn_id`（`btn["key"]`）で選択ボタンを追従し、ボタン消失・順変動時は `arm_release("accept")` で押下持越しを抑止し、`accept` 実行直前にスナップショット再取得と一致照合を行う。`navigation` 復元時は `scroll_btn_id`・`body_scroll` を併せて復元する。
- **過去結果と現在状態の完全隔離 (`M06`)**: `context == "past"` では `build_reason_detail_blocks` へ `pend_present=False` を渡し、`build_tech_detail_blocks` でも現在の `pending.json` / `sync-status.json` 状態・`操作制限中` 文言・現在側実行ボタンを出さず、過去形の説明で完結させる。
- **補足品質 (`m01〜m05`)**: `pickles-last-apply.json` は `scope`・実在 `backup` ディレクトリ・`games` 一致を照合してのみ「反映済」とし、有効ボタン 0 件の `scroll-text` は「`↑↓ スクロール` / `B 戻る`」表示で本文スクロールへ切り替え、未確認スコープは「`範囲結果未確認`」へ統一し、通常導線には内部ファイル名を出さず（`技術詳細` のみ保持）、開始不可時の `confirm` 初期フォーカスは「`戻る`」とする。
