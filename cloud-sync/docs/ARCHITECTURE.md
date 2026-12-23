# GDriveSync（ADD-01）アーキテクチャ設計

本書は `cloud-sync/mvp/` 配下の製品実装（本番稼働版 `7466b9e0287f9df9c5a39070db502f88f2b5f36e`、共通 BIOS 対応統合 `ac2a095ec8ae0657dd23aae4508c20a871fa8783`、および共通ストレージ構成 v0.4 対応）を根拠に、システム構成・モジュール依存・同期・認証・Pickles・S1 省略・安全制御を整理します。**本番導入済み構成**・**v0.4 改修範囲**・**別途承認後の将来構想（セーブ/ステート共通化等）**を明確に区別しています。

---

## 1. システム全体構成と責務分担（実行アーキテクチャ構成図）

```mermaid
flowchart LR
    User["利用者 (物理ボタン)"] --> GUI["drive_gui.py (SDL2/SDL2_ttf 640x480)"]
    GUI --> Home["home_status.py (読取専用状態観測・R09/R11)"]
    GUI --> Sync["drive_sync.py (同期エンジン・v0.4/旧パス解決・S1)"]
    GUI --> Acct["account_settings.py (認証取り込み/解除)"]
    GUI --> Dest["destination_settings.py (同期先変更/復帰)"]
    Sync --> Cat["muos_catalog.py (機種・bindmap BIOS・共有コア検査)"]
    Sync --> Pick["pickles_bundle.py / pickles_apply.py (アーカイブ・手動照合反映)"]
    Sync --> Lock["local_bisync.py (パス安全検証・排他ロック)"]
    Sync -->|subprocess| Rclone["rclone v1.76.0 (bisync / lsf / about / mkdir)"]
    Dest --> Brows["drive_browser.py (Drive API 読取専用参照)"]
    Acct -->|HTTPS/rclone| GDrive["Google Drive (専用ルート Emulator/)"]
    Rclone -->|OAuth| GDrive
    Brows -->|HTTPS Drive API v3| GDrive
```

| 要素 | 主な責務 | 保持する主要状態 |
|---|---|---|
| **RG35XX H / muOS** | Python 3.11+、SDL2/SDL2_ttf、`Noto Sans JP`、ARM64 `rclone`、`muxapp` ランチャー契約（`mux_launch.sh` / `mux_lang.ini`） | 実 ROM/セーブ/ステート/Catalogue、プロセス・ストレージ状態 |
| **`GDriveSync` (`mvp/`)** | UI 描画、状態観測（副作用なし）、排他制御、端点・フィルター・`baseline` 照合、S1 省略判定、競合停止・退避、Pickles パッケージ化と安全反映 | 管理領域（`profile.json`, `rclone.conf`, `baseline.json`, `sync-status.json`, `pending.json`, `pickles-*.json` 等） |
| **`rclone` (`v1.76.0`)** | Google Drive との OAuth 認証通信、`lsf` による MD5/サイズ取得、`bisync` による双方向差分転送および `--backup-dir1/2` 退避 | `rclone` 側 bisync 一覧（`state/`）および認証トークン更新 |
| **Google Drive** | `root_folder_id` で制限された専用ルート（本番例：`Emulator/`）配下の資産・バックアップ・`RCLONE_TEST` マーカー保持 | リモート実ファイル、`.gds-conflictN`、`backups/<run_id>/` |

---

## 2. モジュール構成と依存関係

全 11 製品モジュール（`build-zip.py` で配布 ZIP 化）の実際の `import` 依存関係は以下のとおりです。

```mermaid
flowchart TD
    drive_gui --> ui_theme
    drive_gui --> home_status
    drive_gui --> drive_sync
    drive_gui --> account_settings
    drive_gui --> destination_settings
    drive_gui --> drive_browser
    drive_gui --> muos_catalog
    drive_gui --> pickles_apply
    home_status --> drive_gui
    home_status --> drive_sync
    home_status --> local_bisync
    drive_sync --> local_bisync
    drive_sync --> destination_settings
    drive_sync --> muos_catalog
    drive_sync --> pickles_bundle
    drive_sync --> pickles_apply
    destination_settings --> account_settings
    destination_settings --> drive_browser
    destination_settings --> drive_sync
    destination_settings --> pickles_bundle
    account_settings --> drive_sync
    drive_browser --> drive_sync
    muos_catalog --> drive_sync
    muos_catalog --> local_bisync
    pickles_bundle --> drive_sync
    pickles_apply --> drive_sync
    pickles_apply --> muos_catalog
    pickles_apply --> pickles_bundle
```

| モジュール | 役割の要約 |
|---|---|
| `drive_gui.py` | SDL2 イベントループ、全画面状態遷移、非同期ワーカ起動・結果保持（`active_attempt`, `SyncLifecycleTracker`） |
| `ui_theme.py` | 640×480 パレット・フォント（`Noto Sans JP Regular/Medium`）・ヘッダー/フッター・SDL2_ttf 実幅計測折返し描画 |
| `home_status.py` | 副作用なしの読み取り専用スナップショット収集（`collect_home_snapshot`、`O_NOFOLLOW` 単一 FD 観測 `observe_json_and_stat`、4 要素 `_stat_sig`、`verify_owned_active_pending`、`resolve_execution_result`） |
| `drive_sync.py` | `App` 同期エンジン、`SCOPE_OUTCOMES` 8 分類・`summarize_scope_counts`、端点/フィルター/`baseline` 検証、S1 無変更省略、`rclone bisync` 実行、競合・バックアップ制御 |
| `local_bisync.py` | `assert_plain` / `plain_chain`（symlink 等排除）、`exclusive`（`sync.lock` 排他）、`safe_slug` |
| `muos_catalog.py` | muOS 機種・コア・Catalogue 走査（`VERIFIED_PICKLES_CORES` 4 コア検証、共有コア衝突判定 `shared_pickles_collision`） |
| `pickles_bundle.py` / `pickles_apply.py` | Pickles セーブ/ステートの `pickles.tar` パッケージ化（`pickles-origin.json`）および受信版（`pickles-received.json`）の安全照合・退避・手動適用・失敗時復元 |
| `account_settings.py` | `.auth.lock` 排他・`auth_transaction`・`auth-import.conf` 隔離検証・`rclone.conf` 原子的置換・認証解除・起動時一時領域回収 |
| `drive_browser.py` | Google Drive API v3 読み取り専用フォルダー一覧（ページング・同名フォルダー ID 識別） |
| `destination_settings.py` | 同一アカウント内フォルダー変更および以前使用した同期先への安全復帰（全履歴範囲 3 者一致照合・`profile.json` 原子的置換） |

---

## 3. 本番領域・試験領域・データ分類とフォルダー構成

### 本番・試験の完全分離

| 項目 | 本番環境 (`google-drive-sync-production`) | 試験環境 (`google-drive-sync`) |
|---|---|---|
| **アプリ配置先** | `/mnt/sdcard/MUOS/application/google-drive-sync-production/` | `/mnt/sdcard/MUOS/application/google-drive-sync/` |
| **管理領域 (`$HOME/.config/...`)** | `/root/.config/google-drive-sync-production/`（権限 `0o700`） | `/root/.config/google-drive-sync/`（または一時試験ディレクトリ） |
| **ランチャー表示名 (`mux_lang.ini`)** | `GDriveSync`（ヘッダー `GoogleDriveSync`） | `Drive 試験` / `Google Drive 同期（試験）`（`[試験]` バッジ付き） |
| **Google Drive ルート** | 本番 `root_folder_id`（例：`Emulator/`） | 本番・バックアップ先と重複しない専用試験ルートまたは `--lab` ローカル模擬 |
| **ビルドオプション** | `python cloud-sync/mvp/build-zip.py GDriveSync.zip` | `python cloud-sync/mvp/build-zip.py --test-only <zip>` |

### データ分類と共通ストレージ構成 v0.4 (`CATEGORIES` / `EXTENSIONS`)

`drive_sync.py`（`classify_remote_category` / `logical_scope_slot`）と `muos_catalog.py` が扱うカテゴリと、muOS 標準実保存先・Drive 論理パスの対応は以下のとおりです。muOS 本体の物理パスは変更せず、GDriveSync 側で構造差異を吸収します。

| 内部カテゴリ | 端末側の許可実パス（muOS 標準維持） | 旧 Drive 論理パス（互換保持） | v0.4 Drive 論理パス（新規検出既定） | 拡張子 / 備考 |
|---|---|---|---|---|
| `roms` | `/mnt/sdcard/ROMS/<DIR>` 等 | `roms/<system>` | `roms/<system>` | 25 拡張子＋PS1 大小文字透過 6 拡張子 |
| `bios` | `bindmap` + `/run/muos/storage/bios` (`samefile`) | `bios` | `system` | `bin rom bios img pce dat fd zip`（大小文字透過・`system/` 単独のみ・サブパス禁止・既定 OFF・4 時点再照合） |
| `saves` | `/mnt/sdcard/MUOS/pickles/sram/<core>` 等 | `saves/<core>/pickles` | `saves/<core>/pickles` *(Pickles 維持)* | `srm sav ...`（検証済み 4 コア tar。通常 `saves/<system>/` は `#49`/`#50` 実証後） |
| `states` | `/mnt/sdcard/MUOS/pickles/state/<core>` 等 | `states/<core>/pickles` | `states/<core>/pickles` *(Pickles 維持)* | `state st0`（検証済み 4 コア tar。`states/retroarch/`・`states/pickles/` 分離・共通化は互換実証後） |
| `artwork` | `/mnt/sdcard/MUOS/info/catalogue/<System>/{box,preview}` | `artwork/muos/<system>/{box,preview}` | `muos/catalogue/<system>/{box,preview}` | `png jpg jpeg webp svg gif mp4`（端末葉 `box`/`preview` 境界一致必須） |
| `metadata` | `/mnt/sdcard/MUOS/info/catalogue/<System>/text` 等 | `metadata/muos/<system>` | `muos/catalogue/<system>/text` | `txt json`（`catalogue_text` モード時は `/*.txt`、`text` 葉一致、`box`/`preview` と非重複） |
| `configs` | `/opt/muos/share/info/config/...` 等 | `configs/...` | `config/<app>/<os>/<name>` *(保管定義・#48 認定まで無効)* | `cfg opt rmp`（**`#48` 認定完了まで有効化・実行停止**。`retroarch.cfg`・`retroarch-keychain.cfg`・`core.json`・`config.json`・認証設定は除外/拒否維持、`configs/`/`config/` 併用禁止） |

- **旧新同時書込み・境界矛盾防止**: `App.__init__` はローカル重複に加え `logical_scope_slot()`・階層包含検査により旧パス（`bios`, `artwork/muos/...`, `metadata/muos/...`, `configs/...`）と v0.4 新パス（`system`, `muos/catalogue/...`, `config/...`）の併用起動・論理重複を拒否し、`endpoints()` は Catalogue 葉種別（`box`/`preview`/`text`）一致と危険ファイル除外を検証します。また `discover_platform_state()` は既存旧範囲に対応する新範囲の自動追記を抑止し、`upgrade_default_profile()` は旧 10/16 範囲と v0.4 10/16 範囲の双方を世代混在させずに拡張します。
- **v0.4 任意・将来領域（未認定・同期対象外）**: `thumbnails/`、`playlists/`、`screenshots/`、`cheats/`、`muos/theme/`、`muos/config/`、`backups/` は現行 GDriveSync の同期範囲指定では拒否します（他 OS / RetroArch 設定整理と整合した受皿定義）。

### データ連携アーキテクチャ構成図（現行および v0.4 構成区分）

```mermaid
flowchart LR
    LocalROM["muOS ROM・BIOS (bindmap/samefile)・Catalogue (box/preview/text)"] <-->|"通常ファイル bisync"| V04Direct["Drive v0.4: roms/<sys>, system/, muos/catalogue/<sys>/{box,preview,text}"]
    LocalPK["muOS Pickles 実 sram/state (実証済み 4 コア)"] <-->|"pickles.tar + 受信版手動反映 (現行維持)"| V04PK["Drive: saves/<core>/pickles/, states/<core>/pickles/"]
    Android["CMF Phone 2 Pro (技術検証端末・Autosync 隔離運用)"] -.->|"設定テンプレート保管候補・互換実証前は本番セーブ非書込"| V04Future["Drive v0.4 他OS領域: thumbnails/, playlists/, config/retroarch/, saves/<sys>/ (保留)"]
```

---

## 4. 同期処理フロー・S1 省略・`baseline` / 履歴管理

```mermaid
flowchart TD
    Start["利用者が 同期開始 を決定"] --> Guard1["App.guard() / 排他取得\n(sync.lock + auth_transaction)"]
    Guard1 --> Recover["起動時/同期前チェック\npending.json・残存ロック・プロファイル整合"]
    Recover --> Loop["有効範囲ごとの sync_scope()"]
    Loop --> Endpoint["端点・plain_chain・filters.txt・state/ ハッシュ・\nbaseline.json (drive/identity) 照合"]
    Endpoint -->|Pickles範囲| PKCheck["shared_pickles_collision() 共有コア競合検査\n→ 競合時 安全停止"]
    PKCheck --> PKExist{"[bisync前] 既存受信版あり?\npickles-received.json 存在 or\n(bundle内 pickles.tar 既存在 & 外部更新あり)"}
    PKExist -->|はい| PKHold1["pickles-received.json 生成/維持\n(outcome=pending_apply / 同期保留)"]
    PKExist -->|いいえ| PKPrep["prepare(): ローカル実データ → work/pickles.tar\n(pickles-origin.json 更新) → guard()"]
    Endpoint -->|通常範囲| Inv
    PKPrep --> Inv["両端走査: left(ローカル) / right(rclone lsf)\n同名異内容・大文字小文字・親子名・競合・マーカー照合"]
    Inv --> S1{"S1 無変更判定:\n非初回 & 競合なし & pickles整合 &\nleft == baseline.files == right ?"}
    S1 -->|成立| Skip["guard() 再確認 → bisync 省略\n(outcome=unchanged)"]
    S1 -->|不成立| Pending["空き容量 & rclone必須オプション検証 → guard()\npending.json 永続生成 (SyncLifecycleTracker へ 4要素通知)\n＋初回時のみマーカー同期"]
    Pending --> Bisync["bisync 準備完了 → rclone bisync 実行\n(通常: 安全チェック付 / 初回安全条件全成立時のみ --resync --immutable)"]
    Bisync --> PostVerify["事後照合 (current == remote)・conflict-archive/競合判定\nbaseline.json 更新"]
    PostVerify -->|Pickles範囲 & Drive新規/更新受信| PKDetect["[bisync後] record_receipt() により\npickles-received.json 生成 (反映待ち)"]
    PostVerify -->|通常 / 更新なし| CleanPend["delete-edit.json 整理 → pending.json 正常削除\n(flush_directory + pending_removed 通知)"]
    PKDetect --> CleanPend
    Skip --> Next{"次範囲?"}
    PKHold1 --> Next
    CleanPend --> Next
    Next -->|あり| Loop
    Next -->|全範囲完了| Flush["sync-status.json (current/previous 2回＋8分類 counts) 更新\n→ GUI 結果再照合"]
```

### 現行実装フローの重要区分（`drive_sync.py`）
- **Pickles 受信版の保護・検出の 2 段階区分**:
  1. **`bisync` 前の既存受信版保護・事前検出**: 既に `pickles-received.json` が存在する場合は `bisync` へ進まず保護する。また、`work/pickles.tar` が既に存在し未解決競合がない状態で `record_receipt()` が外部更新を検出した場合も `bisync` 前に `pickles-received.json` を記録し保留する（`outcome="pending_apply"`）。それ以外の場合のみ `prepare()` でローカル実データをパッケージ化し `pickles-origin.json` を更新する。
  2. **`bisync` 後の新規受信版検出**: `rclone bisync`・事後両端照合・`baseline.json` 更新後に、競合がなく `pickles.tar` を含む場合に再度 `record_receipt()` を実行し、Drive からの新規/更新受信を検出した場合は `pickles-received.json` を生成して「Pickles 受信版の反映待ち」として記録する。
- **初回同期の安全制御付き `--resync` と異常復旧時 `--resync` 禁止の区別**:
  - **初回同期（`initial == True`：`baseline.json` 不在かつ `state/` が空）**: 両端事前照合（同名異内容があれば停止）、`RCLONE_TEST` 生成・両端同期、`guard()`、空き容量確認をすべて通過した場合に限り、初回一覧確立のため **`--resync --immutable`** 付きで `bisync` を実行し、終了後に事前一覧 `left | right` との一致を検証する。
  - **非初回同期・異常復旧時（`baseline.json` 存在、中断・状態破損・競合後）**: **無断・自動の `--resync` は禁止**。安全停止して手動保全・原因確認へ誘導する。

### 管理ファイルと安全役割（`state_root/<scope_id>/` および `report_root/`）
- **`baseline.json`**: 前回確定時の `drive`（接続先 ID）、`identity`（ローカルパス・リモートパス・デバイス ID・`pickles-bundle-v1`）、`filters`、`state` ハッシュ（rclone bisync 内部リストの SHA-256）、`files`（サイズ・MD5 マップ）、`accepted_conflicts`、`bundle_sha256` を保持。
- **`filters.txt`・`state/`**: 同期フィルター設定と `rclone bisync` の一覧ファイル群。設定変更や `state/` の無断改変時は安全停止する。
- **`sync-status.json` / `sync-status-unconfirmed.json` / `result.json`**: 直近 2 回（`current` / `previous`）の実行記録、`SCOPE_OUTCOMES` 8 分類＋9 キー `counts`（正本：`run_record["scopes"]`）、`last_success_at` を保持。異常終了・書込失敗時は `sync-status-unconfirmed.json` または `normalize_run_record()` により誤った成功表示を防止する（契約：[SYNC-RESULT-CONTRACT.md](../mvp/SYNC-RESULT-CONTRACT.md)）。
- **`pending.json`**: `rclone` 実行中のみの一時フラグではなく、**生成直前検証・初回マーカー準備・`rclone bisync` 実行・事後両端照合・`baseline.json`／Pickles 受信記録／`result.json`／`delete-edit.json` 更新・正常削除（`unlink` ＋ディレクトリ `fsync` ＋ `pending_removed` 通知）まで**を跨ぐ同期実行区間の管理記録である。異常中断時は削除されず残存し、次回起動・同期時の安全停止根拠となる。GUI が現在自身の正常処理と 7 条件＋4 要素 `(st_ino, st_size, st_mtime_ns, st_dev)` で厳密照合できた場合のみ `P_PENDING_INCOMPLETE` 警告を抑制し、例外・外部改変・残存時は即座に警告表示を維持する（契約：[UI-V2-PHASE2-TECH-CONTRACT.md](../mvp/UI-V2-PHASE2-TECH-CONTRACT.md) `R09`）。

### S1 無変更省略の効果（PC 隔離検証・参考実測）
Windows 11（17 範囲隔離データ × 5 回反復中央値、`693f457` 計測・コード整合確認済み `3b9f893` 再利用）：
- 無変更: `39.188s → 13.555s`（`-65.4%`, `rclone` 102 回 → 34 回）
- 端末側 ROM 変更 / Drive 側 ROM 変更 / Pickles 変更も `-55.8% 〜 -60.5%` 短縮（RG35XX H 実環境の実測ベンチマークではない）。

---

## 5. 認証・同期先変更・以前への復帰

- **認証管理 (`account_settings.py`)**: 取り込み元（`auth-import.conf`）を隔離コピー上で形式・権限・同一 Google アカウント/同一 `root_folder_id` まで照合してから `rclone.conf` を原子的置換する。認証解除時も接続先識別と同期状態を保持する。排他は `.auth.lock` への `flock` と `sync.lock` へのハードリンクで `drive_sync.py` と共有する。
- **同期先変更・復帰 (`destination_settings.py`)**:
  - 同一 Google アカウント内のフォルダー変更は、新旧フォルダーの非重複・試験領域との非重複を照合し、新 ID 用の独立した `state_root` を割り当てる（旧状態・バックアップは削除・移動しない）。
  - **以前の接続先への復帰（第 3 段階 C）**: 初期接続先 `legacy_destination` 領域を含め、対象接続先に同期履歴が存在する**全範囲（現在無効化中の範囲を含む）**について、`baseline.json`・ローカル・Drive の 3 者一致と、Pickles の実セーブ/ステートおよびアーカイブ内容の一致を検証したうえで `profile.json` 1 ファイルを原子的置換する。プレビュー後・確定直前に再照合し、不一致や状態消失時は安全停止する（自動 `--resync` 禁止）。

---

## 6. Pickles 方式と異機種間互換性の制約

1. **採用経緯**: muOS の Pickles 機能はゲーム別ディレクトリではなく RetroArch コア名単位（`MUOS/pickles/{sram,state}/<core>/`）でセーブ/ステートを保存・管理する一方、同期・退避・削除管理ではゲーム ROM との対応付けと誤上書き防止が不可欠であったため、コア単位のアーカイブ（`pickles.tar` / `pickles-bundle-v1`）と受信版保護（`pickles-received.json` + `pickles-origin.json`）を介在させ、適用時に `pickles_apply.py` がゲーム/コア/形式照合・現在データ退避・失敗時自動ロールバックを行う方式を採用した。
2. **現行動作と安全範囲**: `muos_catalog.py` の `VERIFIED_PICKLES_CORES` として検証済みの 4 コア（`mgba` / `mednafen_pce` / `mednafen_pce_fast` / `snes9x`）のみセーブ・ステート有効化を許可している。複数機種が同一コア・保存先を共有し実保存先競合が生じる場合は、`shared_pickles_collision()` により未有効化機種との競合も含めて同期を安全停止する。
3. **制約と別管理論点**:
   - RetroArch 本体の直接ディレクトリや他 OS のセーブ/ステート配置とは構造が異なるため、**他機種・他 OS との直接ファイル互換性や実機クロスプラットフォーム運用は未検証**である。
   - 同期データの汎用性・他機種との直接互換性・Pickles アーカイブ方式自体の設計見直しは、今回の UI 改善完了とは切り離した**将来のアーキテクチャ検討課題**として扱う。

---

## 7. 配布・更新・ロールバック・外部依存

- **配布 ZIP 生成**: `python cloud-sync/mvp/build-zip.py GDriveSync.zip` により `google-drive-sync-production/` 配下 18 ファイル（コード 11 + `mux_launch.sh` (`0o755`) + `mux_lang.ini` + `README.md` + `profile.production.example.json` + `glyph/` アイコン 3 点）を生成する。テストコード・秘密情報・試験用入口は含まない。配布用 `mvp/README.md` の更新後（PR #45 マージ後など）に再ビルドした場合、製品コードが同一でも **ZIP 全体の SHA-256 は AP-12 本番導入時と異なり得る**。
- **更新・ロールバック**: 本番更新時はアプリ本体（`MUOS/application/google-drive-sync-production/`）と管理領域（`$HOME/.config/google-drive-sync-production/`）を既存世代と重複しない場所（例：`.gds-production-before-<sha>/`）へ保全し、アプリ本体のみを更新する。**ロールバックは原則としてアプリ本体のみを非再起動で書き戻し、本番同期後に旧 `baseline.json`・`state/`・履歴・認証設定を無条件復元しない**（管理領域の復元が必要な場合は追加保全・整合性/互換性確認・利用者個別承認のうえ実施、不明時は停止；詳細：[OPERATIONS-AND-RECOVERY.md](OPERATIONS-AND-RECOVERY.md)）。
- **外部依存**: RG35XX H 実機上の Python 3.11+、SDL2、`SDL2_ttf`、`Noto Sans JP`（Regular/Medium）、ARM64 `rclone`（v1.76.0 検証済み）、および Google Drive API v3（`HTTPSConnection` + OAuth トークン）。
