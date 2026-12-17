# Issue #17: メニュー UI・UX 改善設計案（準備・調査報告）

> **位置付け（歴史的調査資料・一部置換済み）**: 本書は Issue #17 着手前の調査・提案記録であり、現行 UI の正本は [UI・UX 設計体系](../docs/UI-UX.md)（[UI-DESIGN-V1.md](UI-DESIGN-V1.md) / Phase 1・Phase 2 契約）を参照してください。

## 1. 調査の目的と前提条件

- **目的**: 第3段階C（60点の実用レベル）に到達した `GDriveSync` に対し、TASK-02〜05（Issues `#19` / `#20` / `#21` / `#6`）による機能拡張を踏まえたメニュー構成・操作性・視認性の改善案を整理する。
- **物理制約・動作環境**:
  - 画面解像度: `640×480`（固定）
  - 表示言語: 日本語
  - 操作系: 十字キー（上下選択）・`A`（決定）・`B`（戻る）を基本とする物理ボタン操作
  - 描画基盤: `SDL2`（モノクロ＋エメラルド緑系ダークテーマ配色、ステータス行＋下端フッターヒント）
- **対象範囲**: 調査・遷移整理・改善設計案の提示まで（最終デザイン決定と全面UI改修は利用者承認後）。

## 2. Device Studio による現行画面の取得・確認状況

### 2.1 実機確認済み画面（第3段階C 本番ビルド / 640×480）

既存の Device Studio 取得済みスクリーンショット（`toolkit/local/device-data/prod-stage3c/`）から以下の画面を確認した。

| 識別 | 画面 | 取得ファイル | 確認内容 |
| :--- | :--- | :--- | :--- |
| アプリ一覧 | muOS Applications | `s09-apps-menu.png`, `s10-gdrivesync-selected.png` | RETRO テーマで汎用アイコン (`app.png`) が表示される（Issue `#16` 対象） |
| `home` | 本番用メニュー | `s11-gdrivesync-top.png` | 5項目構成（同期する / 同期対象 / 同期結果 / 受信版を反映 / 設定） |
| `scopes` | 同期対象 · 機種一覧 | `s12-scopes.png` | 初期4機種のみ縦並び表示（ON / OFF / 一部 / 未対応） |
| `prefs` | 設定 | `s13b-settings.png` | 3項目（アカウント設定 / ストレージ容量 / マイドライブを参照） |
| `account` | アカウント設定 | `s14-account.png` | 4項目（接続確認 / 認証設定の取り込み / OAuth情報の確認 / 認証解除） |
| `connection` | Google Drive 接続情報 | `s15-conn-check.png` | 認証状態・アカウント・マスク済みクライアントID・同期フォルダー・配置 |
| `storage` | ストレージ容量 | `s16-storage.png` | SD1 (`/mnt/mmc`) と SD2 (`/mnt/sdcard`) の空き／全体 GiB |
| `folder-browser` | マイドライブ · フォルダー参照 | `s17b-browser.png` | `(同期先)` バッジ、フォルダー一覧、再取得、ID末尾表示 |

※ 本タスク実行時点では RG35XX H が `idle.sh` スクリーンセーバー表示中で、`device-studio.py key` が `stale_screen` 判定となったため、積み上げ PR（`#19` / `#20` / `#21` / `#6`）画面の隔離実機追加撮影は **未実施**。Desktop / WSL2 の SDL2 模擬 GUI 試験で全遷移を検証済み。

## 3. 現行全画面一覧と画面遷移

### 3.1 画面一覧（PR #23〜#26 反映後の全25画面）

1. `home`: トップメニュー（本番用メニュー / 試験用メニュー）
2. `confirm`: 同期開始前の確認（ゲーム終了と同期対象の確認）
3. `sync-exit-confirm`: 同期実行中にトップから `B` を押した際の確認（継続 / 安全中断終了）
4. `scopes`: 同期対象 · 機種一覧（全対応機種＋全機種種別一括＋有効対象一覧）
5. `scope-all-types`: 全機種 · 種別一括設定（ROM / BIOS / セーブ / ステート等）
6. `scope-bulk-confirm`: 種別一括 ON/OFF 確認
7. `scope-active`: 有効な同期対象一覧
8. `scope-types`: 選択機種のデータ種別一覧＋機種一括 ON/OFF＋詳細設定入口
9. `scope-items`: 同一種別・複数コア個別設定（例: GBA セーブのコア選択＋一括 ON/OFF）
10. `scope-details`: 詳細設定 · コアと同期先（全範囲一覧）
11. `scope-path`: 範囲の対応付け（端末パス / Drive パス / 拡張子 / 状態）
12. `result`: 同期結果（今回・前回・最終同期日時・範囲一覧）
13. `result-previous`: 前回の同期結果一覧
14. `result-detail`: 範囲別の詳細結果（状態・開始/終了・エラー・退避先・競合・SHA-256）
15. `receive`: 反映待ちの Pickles 受信版一覧
16. `apply-confirm`: 受信版反映確認・対象ゲーム一覧
17. `prefs`: 設定
18. `account`: アカウント設定
19. `connection`: Google Drive 接続情報（`接続確認` / `OAuth情報の確認` 両対応）
20. `auth-import-confirm`: 認証設定取り込み確認
21. `auth-disconnect-confirm`: 認証解除確認
22. `storage`: ストレージ容量（SD1 / SD2）
23. `folder-browser`: マイドライブ · フォルダー参照（ページング・`(同期先)`・`(以前の同期先)` 表示）
24. `folder-details`: フォルダー操作選択（開く / 同期先に変更・復帰）
25. `destination-preview`: 変更先・復帰先の事前照合プレビューと確定

### 3.2 画面遷移図

```mermaid
flowchart TD
    Home["home (トップ)"] --> Confirm["confirm (同期開始確認)"]
    Home -->|同期中にB| SyncExit["sync-exit-confirm (継続/安全中断)"]
    Home --> Scopes["scopes (機種一覧)"]
    Home --> Result["result (同期結果)"]
    Home --> Receive["receive (受信版反映)"]
    Home --> Prefs["prefs (設定)"]

    Scopes --> ScopeAll["scope-all-types (種別一括)"] --> ScopeBulkConfirm["scope-bulk-confirm"]
    Scopes --> ScopeActive["scope-active (有効一覧)"] --> ScopePath["scope-path (対応付け)"]
    Scopes --> ScopeTypes["scope-types (機種別種別)"]
    ScopeTypes --> ScopeItems["scope-items (コア別)"]
    ScopeTypes --> ScopeDetails["scope-details (全範囲)"] --> ScopePath

    Result --> ResultDetail["result-detail (範囲詳細)"]
    Result --> ResultPrev["result-previous (前回結果)"] --> ResultDetail

    Receive --> ApplyConfirm["apply-confirm (反映確認)"]

    Prefs --> Account["account (アカウント設定)"]
    Prefs --> Storage["storage (ストレージ容量)"]
    Prefs --> Browser["folder-browser (Drive参照)"]

    Account --> Connection["connection (接続・OAuth確認)"]
    Account --> AuthImport["auth-import-confirm"]
    Account --> AuthDisconnect["auth-disconnect-confirm"]

    Browser --> FolderDetails["folder-details"] --> DestPreview["destination-preview"]
```

## 4. 現状の課題整理（操作性・情報量・重複・階層）

Device Studio スクリーンショット（`s11`〜`s17b`）および `drive_gui.py` 実装から確認された課題は次のとおり。

1. **情報行と操作行の見た目の区別がない**:
   - `s15-conn-check.png`、`s16-storage.png`、`scope-path`、`result` 等で、A ボタンを押しても何も起きない読み取り専用行にも緑色の選択カーソルが当たり、上下移動の回数が増える。
   - **改善案**: 読み取り専用行の背景・文字色・カーソルスキップを分離し、選択可能な操作行のみカーソルが止まる（またはスクロール専用表示にする）ことで誤認と手数を減らす。
2. **重複項目・冗長導線がある**:
   - `s14-account.png` (`account`) の `接続確認`（index 0）と `OAuth情報の確認`（index 2）は同一の `connection` 画面を開くほぼ同一導線になっている。
   - **改善案**: 接続状態確認と OAuth 情報を `接続情報・確認` 1項目に統合し、アカウント設定を3項目に整理する。
3. **全対応機種化（#19）・詳細設定（#20）による階層深さと縦長化**:
   - `scopes` が1画面に全機種＋一括入口を縦並びするため、機種数増加時に一覧下部の一括設定や有効対象確認への到達に多数回の十字キー押下を要する。
   - **改善案**: `scopes` 先頭に `有効な同期対象 (N 件)` と `一括設定` を固定配置するか、あるいは「有効/一部有効の機種」と「未設定機種」「未対応機種」を折りたたんで表示する。
4. **現在状態のトップ画面での常時把握（#21 / #6 との連携）**:
   - 現状 `home` (`s11`) からは現在の接続先名・アカウント状態・前回同期結果・受信版待ち件数が一目で分からない（各サブメニューを開く必要がある）。
   - **改善案**: `home` 上部のサブヘッダーに 1〜2 行の要約バー（例: `接続: Emulator / 前回: 完了 (MM/DD HH:MM)`、未反映があれば `受信版あり`）を表示する。
5. **非同期実行（#21）時の実行中バナー視認性**:
   - 現在の暫定実装は下端ステータスバーに `同期中  1/N ...` を出す設計だが、複数行の結果や中断ボタンへの導線 (`sync-exit-confirm`) に気が付きにくい場合がある。
   - **改善案**: 同期中のみ `home` 先頭行を `同期状況・中断確認` に切り替える、またはどの画面からもステータスバーで経過と進捗行が視認できる余白設計にする。

## 5. Issue #17 本実装に向けた推奨メニュー改善案（640×480）

全面的なデザイン刷新を伴う前に、既存 SDL2 UI の軽微な拡張で解決できる優先度の高い構成案を示す。

1. **ホーム画面 (`home`) の情報密度最適化**
   - 上部要約: `同期先: <Folder名> | 最終: <日時・状態>`（1行、操作不可表示）
   - メニュー項目（5項目維持または状態連動）:
     1. `同期を開始する`（同期中は `同期状況を詳しく見る / 中断`）
     2. `同期対象の設定 (有効 N 件)`
     3. `同期結果・履歴`
     4. `Pickles 受信版を反映 (M 件)`（0件時は件数表示のみ）
     5. `設定・接続管理`
2. **同期対象画面 (`scopes`) の優先順位見直し**
   - 先頭に管理用ショートカットを配置（最上部からすぐ到達可能にする）:
     - `有効な同期対象を確認 (N 件)`
     - `全機種を種別ごとに一括設定`
   - 機種並び順: 有効（`ON` / `一部`）の機種を上位に表示し、`OFF`、最後に `未対応` を配置する。
3. **情報行のスタイル分離とカーソル改善**
   - ラベル／パス／エラー詳細行（`action is None`）をセクション見出し・情報行として描画し、操作可能行がある場合のみカーソルを止める設計へ統一する。
4. **アカウント設定の重複解消**
   - `接続確認` と `OAuth情報の確認` を `Google Drive 接続・OAuth情報` に統合し、階層と項目重複を削減する。

## 6. 今後の進行・承認事項

- 本設計案（または段階案）に対する利用者の確認・優先順位選定後、個別実装 PR として着手する。
- 隔離環境＋Device Studio を用いた実機での `#19` / `#20` / `#21` / `#6` 画面確認と `#17` 改善後スクリーンショット比較は、実機復帰後に追加実施する。
