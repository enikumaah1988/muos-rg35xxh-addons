# GDriveSync（ADD-01）試験・品質管理

本書は GDriveSync の自動試験スイート、PC 実描画検証、独立レビュー手法、実機受入結果（AP-10〜13）、および `UT-SM01` 安全規則と証跡管理方針を整理します。既存手順の詳細は [DEVELOPMENT.md](../mvp/DEVELOPMENT.md) を参照してください。

---

## 1. 自動回帰試験スイート（20 本）

試験コードはすべて `cloud-sync/mvp/` 配下に配置され、架空データ・ローカル端点・モック/隔離 `rclone` のみを用います（本番 Drive 通信なし）。Windows 11（`Python 3.13`, `rclone v1.76.0`）および WSL2 Ubuntu（ext4 `/tmp`・`Python 3.13.3`・Linux 版 `rclone v1.76.0`）を検証環境とします。

| 分類 | 試験スクリプト（20 本） | 主な検証対象 |
|---|---|---|
| **同期エンジン・S1** | `test-local-bisync.py`, `test-drive-sync.py`, `test-sync-skip.py`, `test-all-platforms.py` | `bisync` 基本・競合・退避、`S1` 無変更省略（`--rclone`）、全対応機種検出（#19） |
| **共通 BIOS / v0.4 構成** | `test-bios-sync.py`, `test-storage-v04.py` | `bindmap`/マウント/`samefile`/M02・M02-R1 再照合/8拡張子大小文字対応/既存設定維持（#53）、`system`/`muos/catalogue`/`config`・旧フィルター互換・旧テンプレート移行・旧新併用/自動検出重複/境界違反停止・未認定 `config` 停止・移行前提/マーカー整合実端点試験・退避/競合保全 |
| **Pickles 安全制御** | `test-pickles-bundle.py`, `test-pickles-apply.py` | 4 コア検証・アーカイブ照合・受信保護・適用時退避/復元 |
| **認証・参照・同期先** | `test-account-settings.py`, `test-account-interruptions.py` *(POSIX 推奨)*, `test-drive-browser.py`, `test-destination-settings.py`, `test-destination-return.py` | OAuth 隔離取込・中断回収・Drive 参照・同期先変更・第 3 段階 C 復帰 |
| **UI v1/v2・結果契約・UX-07** | `test-scope-settings.py`, `test-async-sync-ui.py`, `test-sync-results.py`, `test-ui-refresh.py`, `test-home-status.py`, `test-phase2-issue42.py` | マトリクス/一括設定、非同期 UI 分離、8 分類/結果履歴、Phase 1 契約（`T-M01〜03`）、Phase 2 総合受入（`T01〜T16` / `AT-01〜08` / `R01〜R14`） |
| **配布パッケージ** | `test-icon-package.py` | `build-zip.py` のアイコン素材同梱・形式検証（`R10`） |

### PC SDL2 実描画検証
- WSL2 上のユーザー領域 SDL2 / `SDL2_ttf` / `Noto Sans CJK` ＋ `SDL_VIDEODRIVER=dummy` ＋ [`pc_render_check.py`](../mvp/pc_render_check.py) により、640×480 実描画 PNG を実機なしで回帰検証できます（手順：[DEVELOPMENT.md](../mvp/DEVELOPMENT.md#pc-描画検証wsl2-sdl2--640480-png)）。

---

## 2. 独立レビューと承認ゲート

仕様変更・機能実装時は以下の独立ゲートを適用します（根拠：[ルート AGENTS.md](../../AGENTS.md)）。
1. **設計レビュー / 技術契約確認**: 要件・安全制御・状態契約の矛盾を検出（Critical/Major 解消後に実装着手）。
2. **実装技術レビュー・UI/UX レビュー**: コード差分・回帰結果・640×480 実描画 PNG を照合し、Critical 0・Major 0 を確認（非阻害 Minor は Issue 蓄積へ移管）。
3. **隔離実機受入（必要時）**: 変更リスクに応じ既存証跡を再利用し、実機変更時は事前保全・前後 SHA-256 照合・一時資産完全撤去を必須とする。

---

## 3. 実機操作の安全管理と `UT-SM01` 事故教訓

- **背景記録（UT-SM01）**: Phase 1 実機試験準備において Device Studio 安全機構外で意図しない再起動/電源断事象が発生した経緯を踏まえ、[ルート AGENTS.md](../../AGENTS.md#実機の電源操作再起動禁止) に**恒久的な実機電源操作・再起動禁止規則**を制定済み。
- **必須遵守条件**:
  - `reboot` / `shutdown` / `poweroff` / `halt` / `adb reboot`、電源ボタン操作、フロントエンド/OS 全体再起動は利用者による操作ごとの明示承認なく禁止。
  - Device Studio が `state_unknown` / `unstable_state` / 読取専用の場合は自動キー送信・安全台帳改変・強制解除・直接 ADB キー入力を禁止し、**「利用者による物理ボタン操作 ＋ Studio 読み取り専用 `screenshot`」**および個別承認済み ADB 配置/撤去のみを使用する。
  - Device Studio 側の `state_unknown` / `UT-SM01` 恒久対策および操作高速化は `muos-rg35xxh-toolkit` 側（[Toolkit #6](https://github.com/enikumaah1988/muos-rg35xxh-toolkit/issues/6)）で分離管理する。

---

## 4. 製品 HEAD と検証実績の対応（検証区分の明示）

未実施・PC 代替・利用者報告ベースを独立確認済み評価と混同しないため、証跡区分を区別して記録しています。

| 対象 HEAD | 工程 | 実施・検証区分 | 結果サマリー・除外/代替事項 |
|---|---|---|---|
| `0b2a262` | 第3段階C＋PR #23〜#28 統合検証 (`verify/pr23-28-integrated`) | 独立レビュー＋実機隔離＋本番導入 | 本番導入済み（当時）。検証記録は保全ブランチ `verify/pr23-28-integrated` に保存 |
| `842bf47` | 保守第1弾 (#38)・第2弾 S1 (#40) | Windows/WSL2 回帰 9 本＋PC 性能比較（`3b9f893` / `693f457`） | 実機導入は保留し Phase 1/2 へ統合 |
| `7ca1071` *(実 Drive は `76d683c`)* | UI v2 Phase 1 (#41) | 独立レビュー合格＋PC 回帰＋実機隔離＋**Phase 1 `UT-06`（`76d683c` での隔離実 Google Drive 検証）**＋AP-07 本番導入 | **Phase 1 `UT-06`（`76d683c`）合格範囲の厳密区分**: ①**認証準備**（PC 上で試験専用 OAuth `rclone.conf` 作成・隔離コピー）、②**`UT-06 G1` 接続確認**（Drive API/rclone による試験ルート `Google Drive Sync Test` と本番ルート `Emulator` の完全非重複確認）、③**`UT-06 G2` 実 Google Drive 隔離同期**（RG35XX H 上 `App.sync`/`pickles_apply`/`home_status` により専用 3 範囲で初回同期・無変更 S1 省略・1 範囲変更退避・Pickles 受信版保護/未反映再同期/明示反映と旧版退避/再同期まで実機実行合格、ローカル `ut06_g2_summary.json` 記録）。一方、**G2 中の Device Studio 経由 GUI 遷移・UI 経由同期起動は `UT-SM01`/スクリーンセーバー衝突に伴う `state_unknown` のため未実施**（`mux_launch.sh` 起動確認は別試験ハーネス分離） |
| `9219090` | UI v2 Phase 2 (PR #43 製品確定版) | 独立技術レビュー合格＋独立 UI/UX レビュー合格＋PC 試験合格＋**AP-10 実機隔離受入合格** | `P2-UT-00〜12` 合格（実機撮影 `19/19` 枚、CPU `-0.54 pt`、VmRSS `-0.30 MiB`、本番 `247/247` ファイル保全、一時資産撤去完了）。**`P2-UT-13`（実 Google Drive 隔離試験）は AP-10 対象外（未実施）**（Phase 1 `76d683c` の `UT-06` 非 GUI 実機同期実績のみ参照、未確認事項を合格扱いしない）。`P2-UT-04` 開始確認遷移・動的ボタン消失等は既存 PC 試験（`T12` / `AT-01` / `AT-02` / `AT-05` / `AT-07`）による**代替・補完受入** |
| `7466b9e` | AP-12 本番導入＋AP-13 利用者確認 | 本番配置・前後照合・GUI 手動確認（`13` 枚撮影）＋**利用者による実環境運用確認（報告ベース）** | 本番 ZIP（SHA-256 `AD0F2EC4...`）`18/18` 一致・管理領域 `197/197` 一致。**利用者より実環境手動同期 5 項目合格の報告を受領**（Antigravity 直接同期・独立レビュアー直接検証ではない）。非阻害 Minor 3 件は [#44](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/44) へ移管 |
| `18e8e2c`〜（#53 統合前） | AP-13 文書整理 / 本ドキュメント体系整理（PR #45） | 文書変更のみ（製品・ビルド/試験コード不変照合） | 製品モジュール・スクリプトは `9219090` / `7466b9e` と不変（既存合格実績を再利用）。配布用 [mvp/README.md](../mvp/README.md) 更新のみを含むため、今後生成する ZIP 全体の SHA-256 は `7466b9e` 時点と異なり得る（製品コード同一性と ZIP 全体同一性を区別） |
| `ac2a095` | 共通 BIOS 同期対応（#30 / PR #53） | 独立レビュー合格＋Windows/WSL2 PC 隔離検証（`rclone v1.76.0`） | この統合時点は実機受入・本番導入**未実施**（既定OFF）。M04〜M06で後続完了 |
| `c38f682`（レビュー合格） | 共通ストレージ構成 v0.4 対応（#46/#48/#50 / PR #55） | **第3回独立レビュー合格（94点・Critical 0・Major 0・Minor 2）**＋PC 隔離試験（Windows 13 スイート / WSL2 13 スイート＋認証中断試験 `test-account-interruptions.py`＋SDL2 実描画） | レビュー時点は実機受入・本番導入・移行未実施。Python 3.11 静的 AST 構文確認（33 ファイル）。非阻害 Minor 2 件は下記参照 |
| `9647aea` / 統合 main `091c73d` | M04 実機受入、M05 本番導入、M06 本番移行（12-24） | **開発担当報告**。M04 Python 3.11.8/ARM rclone v1.76.0、bindmap 実体・隔離初回/S1/競合/退避/GUI・撤去検証。M05 18/18 配布資源照合、95範囲/28有効、旧 Catalogue 15 状態探索外退避。M06 BIOS 有効化・本番初回同期/再同期 | 95登録/29有効、ローカル・Drive・baseline 29/29、ゲーム資産1,454/1,454、本番アプリ18/18、MONO1,237/1,237、RETRO185/185一致、旧Drive/同期状態/バックアップ保全、未解決競合・未完了処理なし。独立レビュアーの直接実機再検証ではない |
| `dbba8aa` / 統合 `main` `4e3ed71` | UI v3（#58 / PR #59、12-26） | **最終独立実装レビュー合格**＋PC 全20スイート回帰＋SDL2 640×480 実描画（41枚）＋PC 性能比較＋M01/M02 限定修正再回帰 | Critical 0・Major 0・独立限定試験 13/13・安全契約 12/12 合格（合格 HEAD `dbba8aa` と `main` `4e3ed71` の製品・試験差分ゼロ）。Windows 6/6＋WSL2 7/7 最終限定回帰 PASS、Python 3.11 AST PASS。**正式実機受入は利用者承認により省略（実機 L/R・実機可読性・実機性能・実 Drive 通信は未検証、本番導入未実施）** |
| `35294ea` / 統合 `main` `b405b28` | UI v3 機能改善第1弾（#61・#7 / PR #62、12-27） | **最終独立実装レビュー合格**＋PC 隔離・模擬応答対象回帰（Windows・WSL2）＋変更画面 640×480 SDL2 実描画（13枚、`c3562df` 時点）＋M01〜M03 限定修正再試験 | Critical 0・Major 0・安全契約 12/12 合格（合格 HEAD `35294ea` と `main` `b405b28` の製品・試験差分ゼロ）。WSL2 最終対象 6 スイート・Windows 対象スイート・Python 3.11 AST PASS。**実機アクセス・実 Google Drive 通信・本番導入は未実施（非阻害 Minor・実機機会確認事項は #44 集約）** |
| `fa73c1d` / 統合 `main` `3ad1466` | UI v3 機能改善第2弾（#44 / PR #63、12-27） | **最終独立レビュー合格**＋PC 隔離対象 6 スイート（Windows・WSL2）＋変更画面 640×480 SDL2 実描画（`Issue44` 5枚＋`Issue44-R2` 5枚）＋`IMP02-M01` 限定修正再試験 | Critical 0・Major 0・安全契約 12/12 合格維持・追加利用者要望対応完了（合格 HEAD `fa73c1d` と `main` `3ad1466` の製品・試験差分ゼロ）。Python 3.11 AST・`py_compile` PASS。**実機アクセス・実 Google Drive 通信・本番導入は未実施（実機機会確認事項は #44 Open 維持）** |
| `483df3a` / 統合 `main` `75f09c9` | 同期高速化 Phase A-1 S4（#36 / PR #64、12-28） | **最終独立レビュー合格**＋PC 隔離対象 5 スイート（Windows・WSL2 計 10 本）＋95 登録 / 29 有効範囲模擬性能比較（＋S3 技術検証 20/20 模擬合格） | Critical 0・Major 0・Minor 0・独立限定試験 7/7・安全契約 12/12 合格維持（合格 HEAD `483df3a` と `main` `75f09c9` の製品・試験差分ゼロ）。`ast.parse` PASS、初回全同期で -9.5%（Win）〜-14.4%（WSL2）。**2027-01-01 実機本番導入・実機本番同期（29 有効）：更新あり 130.289 秒 / 無変更 102.250 秒**。S3 製品実装・S2-safe は保留（#36 Open 維持） |
| `4a45e4d` / 統合 `main` `1c722388` | **Andromeda 最終 GUI 調整（#44 / PR #65、2027-01-01）** | **独立差分再レビュー合格**＋WSL2 関連回帰 5 スイート＋SDL2 640×480 実描画（`final` 4 枚＋前後比較）＋**RG35XX H 最終版実機導入・限定受入確認** | Critical 0・Major 0・安全契約 12/12 合格維持（合格 HEAD `4a45e4d` と `main` `1c722388` の製品・試験差分ゼロ）。配布 ZIP 18/18 SHA-256 一致・`__pycache__` 非存在・95 登録 / 29 有効維持・既存記録/ゲーム資産保全・残プロセスなし。既存 Wi-Fi 経由でファイルブラウザ読取専用実通信・結果/履歴・通常終了を確認（**最終 GUI 版での追加本番同期・同期先変更は未実施**） |

---

### #30 / PR #53 と AR-12 検証（2026-12-23）

- **BIOS**（実装 HEAD `22fe7c37599ba2bb92927c9939756329c90ca72e`、main 統合 `ac2a095ec8ae0657dd23aae4508c20a871fa8783`）：第3回独立レビュー 95/100、Critical/Major 0、Minor 2 保留。Windows/WSL2 の Python 3.13.3・rclone 1.76.0 各8スイート PASS は[開発報告](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/53#issuecomment-7975269690) に基づく。独立環境の rclone 1.60.1-DEV では S1 保存先差替え問題の修正前再現と修正後停止を確認したとのレビュー報告。全結合試験の独立再実行ではない。Python 3.11 は静的構文確認のみ。利用者承認によりソースを実機受入前に統合。この時点では実機・実 Drive・本番導入未実施（後続 M04〜M06 で完了。 [#30](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/30)）。
- **AR-12A/B**（旧製品基準 `7466b9e`）：実機読取棚卸し、PC 隔離の通常ファイル双方向同期・競合保全、PCE Fast の実 ROM による非圧縮 2,048 B セーブ生成/再ロードを確認した旨の報告。予約デバイス名の拒否漏れは新方式設計課題。
- **AR-12C-02/03**：Windows RetroArch ↔ RG35XX H Pickles の同一 ROM 生セーブ無変換往復、所定条件での外部更新・.sum/.bkN 管理、破損時の旧版復旧と誤再公開リスクを確認した旨の報告。初回試験フォルダ非表示で本番ゲームが起動されたため安全停止・利用者承認で新基準 r2 を採用。再試験と C-03 撤去後は r2 の対象326/326ファイルが一致したとの報告。初回を含めて全て本番無影響とは扱わない。
- **未確認**：C-04/05（ステート巻戻り、誤再公開防止、方式採否）、AR-12D/E、Android セーブ/ステート互換、実 Drive 経由の異端末移行。[#46](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/46)・[#49](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/49)・[#52](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/52) で管理。今回の文書更新では実測・製品試験を再実行していない。

---

### v0.4 受入後の残確認・証跡区分（2026-12-24）

- 独立レビュー合格 94/100、Critical/Major 0、非阻害 Minor 2（合格 HEAD `c38f6821e44867856ecbd5e6b1c244473db70d2b`）。文書統合後の導入基準 `9647aea` と製品・試験資源 62/62 不変の照合報告あり。PC Windows 13本・WSL2 13本＋認証中断試験/SDL2 描画は開発報告であり、全20スイートの今回実行ではない。
- `V04-m01` 文書統合は PR #54/#55 で実施、現在地は PR #56 で整合。`V04-m02` 独立実描画は未実施。開発担当の M04 実機表示・操作確認（SFC個別対応付け画面の手動遷移は未実施、PC/隔離試験補完）を独立目視合格とは扱わない。#44 で非阻害として管理。BIOS-m01 は #44、BIOS-m02 は #51。
- M06 では BIOS 159 ファイル同期および S1 再同期の報告あり。静的 Python 3.11 構文確認と M04 の実機動的確認は別証跡。物理SD抜去や転送中の外部差替えは完全防止の保証ではない。
- AR-12C-04/05、D/E、Android・Windowsとの全コア/全形式互換、config 認定は未完了。今回の文書整理では実機/Driveアクセス・回帰試験の再実行を行わない。

## 5. 詳細ログ・キャプチャ・バックアップ原本のローカル管理方針

- 実機操作ログ（`input-log`）、実機スクリーンショット（`ap10_*`, `ap12_prod_deploy`）、`before-manifest.json` / `after-manifest.json`、実機バックアップ原本、隔離 `rclone.conf`、端末シリアルを含む検証記録は **GitHub へ登録せずローカル管理**とする（例：開発 PC 上の `C:\dev\muos\` 配下作業ディレクトリおよび Toolkit の `local/device-data/`（`.gitignore` 対象））。
- GitHub 上の文書やレポートには、ファイル数・SHA-256・非機密の状態サマリーのみを記録し、トークン・アカウント情報・ROM・BIOS・実セーブデータを一切記載しない。
