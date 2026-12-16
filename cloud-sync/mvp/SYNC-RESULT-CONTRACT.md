# 同期結果分類・集計のデータ契約（Issue #36 S1 / Issue #39 向け）

本書は `drive_sync.py` が `sync-status.json`（および `result.json`）に記録し、`drive_gui.py` が参照する範囲結果の分類・集計仕様を定義する。UI 文言・レイアウト（Issue #39 DB-01〜DB-08）は内部分類 ID（`outcome`）を参照し、表示用文字列は UI 側マッピング（`OUTCOME_DISPLAY`）で決定する。

## 1. 個別範囲の 8 分類（`SCOPE_OUTCOMES`）

各同期実行レコード（`run_record["scopes"]`）の要素は一意の内部分類キー `outcome` を持つ（正本は `classify_scope_outcome(entry)`）。

| `outcome`（内部キー） | 分類名 | `state` / `stage` 等の判定条件（現行＋旧形式互換） | 意味・補足 |
| --- | --- | --- | --- |
| `synced` | 通常同期完了 | `rclone bisync` を実行して正常終了した通常範囲（省略・反映待ち以外） | **`bisync` の完了を意味し、実ファイル変更・転送が発生したことを同義としない** |
| `unchanged` | 変更なし（同期省略） | `skipped=True` / `state="変更なし"` / `stage="同期省略"` | 事前照合・実 MD5 一致により `bisync` を安全省略 |
| `pending_apply` | 反映待ち | `detail.status="Pickles 受信版の反映待ち"` / `stage="Pickles 受信版の反映待ち"` / `state="反映待ち"` | Pickles 受信版保護中（手動反映待ち） |
| `stopped` | 停止 | 停止例外（競合停止・`guard` 停止・ユーザー停止）または異常終了時に `running` だった箇所（`stage="異常終了・未完了"`） | 安全制御による停止・未完了終了 |
| `failed` | 失敗 | `state="失敗"`（接続・認証・`rclone` 障害・システム例外） | 障害を伴う終了 |
| `not_run` | 未実施 | `state="未実施"`、または手前範囲の停止/異常終了に伴う未開始（`state="停止"` かつ `stage in ("未実施で停止", "未実施")`） | 実行開始前に中断 |
| `running` | 処理中 | `state="同期中"`（かつ `active=True` の実行中レコード） | 現在処理中の範囲 |
| `queued` | 処理待ち | `state="待機中"`（かつ `active=True` の未着手範囲） | **順待ちキューであり、Pickles の `pending_apply`（反映待ち）とは別概念** |

※ 旧形式で識別不能な状態値のみを含むレコードは `stopped` として安全側に扱い、誤って `synced` や `unchanged` へ計上しない。

## 2. 集計 `counts` の契約（正本: `scopes`）

- 正本は常に `run_record["scopes"]` 一覧であり、`summarize_scope_counts(scopes)` で算出する。
- `drive_sync.py` の `flush_status()`（実行開始時・各範囲開始時・stage 更新時・各範囲完了時・停止/失敗確定時）および `normalize_run_record()`（起動時・GUI 読取時の異常終了正規化・旧形式読込）が必ず再計算する。
- 集計キーは次の 9 個（`waiting` のような多義キーは廃止）:
  - `total`: 有効対象範囲数（`len(scopes)`）
  - `synced`, `unchanged`, `pending_apply`, `stopped`, `failed`, `not_run`, `running`, `queued`: 上記 8 分類ごとの件数（合計は常に `total` に一致）

## 3. 状態遷移と異常終了正規化

1. **実行前→開始**: 対象範囲を `queued` で登録 → 着手時に `running` へ遷移。
2. **完了時**: S1 省略成立 → `unchanged`、Pickles 受信版保護 → `pending_apply`、その他 `bisync` 成功 → `synced`。
3. **停止・失敗時**: 当該範囲は `classify_stop(err)` に応じ `stopped` または `failed`、後続の `queued` はすべて `not_run`（`stage="未実施で停止"`）へ遷移。
4. **異常終了正規化（`sync.lock` 不在かつ `run.state == "同期中"`）**: `normalize_run_record()` が `running` → `stopped`（`stage="異常終了・未完了"`）、`queued` → `not_run`（`stage="未実施で停止"`）へ変換し、`counts` を再計算して整合させる。
5. **結果記録障害（`sync-status-unconfirmed.json` 存在または書込失敗時）**: 非同期完了後のホーム画面（`home_dashboard_data`）、結果画面（`result_view`）、進捗画面（`sync-progress`）はいずれも「結果未確認」として扱い、過去の `完了`・`変更なし` を確定結果や進捗集計として表示しない。

## 4. 互換性方針

- `run_record["scopes"][i]["state"]` は既存のテスト・UI 互換のため既存表現（`"待機中"`, `"同期中"`, `"完了"`, `"変更なし"`, `"停止"`, `"失敗"`）を維持し、新規コードおよび将来のダッシュボード UI は `classify_scope_outcome()`（優先順: 明示 `outcome` → `state`/`stage`/`skipped`/`detail` からの推論）を用いる。
- `sync-status.json` が `scopes` を持たない旧形式・破損形式であっても、`normalize_run_record()` はゼロ集計（`total=0`）を返し例外で停止しない。
