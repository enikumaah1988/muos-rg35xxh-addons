# GDriveSync 開発引継ぎ

> 体系的な仕様・設計・試験・運用の入口は **[開発ドキュメント索引](../docs/README.md)**（[要件](../docs/REQUIREMENTS.md) / [構成](../docs/ARCHITECTURE.md) / [UI・UX](../docs/UI-UX.md) / [試験](../docs/TESTING-AND-QA.md) / [導入・復旧](../docs/OPERATIONS-AND-RECOVERY.md)）を参照してください。本書は現在地・既知制約・再開手順・残課題の整理に集中します。

## 現在地

### Andromeda 2606.0 最終版 開発完了・実機本番導入完了（2027-01-01）

2027年1月1日をもって RG35XX H / muOS Andromeda 2606.0 向けの GDriveSync 開発を完了し、**安定運用・保守フェーズ**へ移行しました。新規機能開発、フルリファクタリング、追加品質改善は行いません（Supernova 対応は独立した次期工程）。

- **最終製品基準 HEAD**: `1c722388c0eac2e90ecefe175b809a49728a3c02`（[PR #65](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/65) Merge Commit / 独立レビュー合格 HEAD `4a45e4d7a70c28c1fd427ec693a54e50b343944b` と製品・試験・ビルドコード不変）。
- **品質判定**: **Critical 0 件・Major 0 件・安全契約 12/12 合格維持**（UI v3 PR #59、機能改善第1弾 #61/#7 PR #62、第2弾 #44 PR #63、同期高速化 Phase A-1 S4 #36 PR #64、最終 GUI 調整 #44 PR #65 を統合）。
- **最終配布 ZIP（`1c722388` 基準 `build-zip.py` 生成・検証済み）**:
  - 本番用: `GDriveSync-Andromeda-final-prod.zip`（18 ファイル、`mux_launch.sh` `0o100755`、他 `0o100644`、SHA-256: `5f87666ed282682fab65807146e86b7109332adf3422f4daf6f42f39777edb63`）
  - 試験用: `GDriveSync-Andromeda-final-test.zip`（18 ファイル、`mux_launch.sh` `0o100755`、他 `0o100644`、SHA-256: `8be66139f3fc91d99cac9951b01b6bfc630c7af4a487e1fdf1bfad6638b1cd3e`）
  - 試験コード・`__pycache__`・認証情報の非混入を確認済み。
- **本番同期・実機導入・受入実績（2027-01-01）**:
  - **2027-01-01 本番同期実績（S4 導入後・最終 GUI 修正前）**: 本番 95 登録 / 29 有効範囲で **更新あり同期 130.289 秒**、**無変更再同期 102.250 秒**（S1 省略動作・ローカル/Drive/baseline 整合確認）。
  - **最終版導入（`1c722388` / `GDriveSync-Andromeda-final-prod.zip`）**: 更新前アプリ・管理領域の新規世代保全後、本体 18 ファイルのみを実機配置（旧 `__pycache__` 除去済み）し、全 18 ファイル SHA-256 一致・実行権限を確認。
  - **限定受入・事後照合**: 専用アイコン、ホーム画面（既存同期結果継承）、結果/履歴画面、Google Drive メニュー説明文、既存 Wi-Fi 接続下でのファイルブラウザ読み取り専用参照（現在の同期先初期表示・日本語件数・不要な「このフォルダを同期先にする」非表示・別フォルダ変更導線維持）、通常終了・muOS 復帰を確認。事後照合で 95 登録 / 29 有効維持・既存記録/ゲーム資産保全・`PYCACHE_EXISTS: False`・残存プロセス/異常フラグなしを確認。**最終 GUI 版（`1c722388`）適用後は追加の本番同期・受信反映・同期先変更を実施していない**。
- **保全・復旧時の注意事項**:
  - 既存の本番ゲーム資産（ROM/BIOS/セーブ/ステート）および管理領域・認証情報はローカル機密管理とし、GitHub へ登録・露出させない。
  - **既に本番同期を実施済みのため、復旧時に旧世代の `baseline.json` や `state/` を無条件に復元しない**（既同期状態との不整合・巻き戻りを防ぐ）。過去のバックアップ世代は上書きせず保持する。
- **残存 Issue（整理後）**:
  - クローズ：`#47`（利用者不採用決定により Not planned クローズ）。
  - Open 維持（保守・将来候補）：`#44`（非阻害 Minor 継続管理）、`#16`（MONO 実機アイコン確認残）、`#8`（利用需要発生時に再開）、`#22`（再現時対応）、`#36`（S1・S4 実装/本番導入済み、S3・S2-safe は将来検討として保留）、`#46`・`#48`・`#49`・`#52`（異機種間共通化の次期開発候補、Supernova 対応は独立した次期工程）。

### 履歴：同期高速化 Phase A-1 S4（#36）`main` 正式統合（2026-12-28）

- **統合 `main` HEAD**: `75f09c915af8c9360dad78b6ffc0bc80a86d3da5`（[PR #64](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/64) マージコミット。[#36](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/36) は S4 完了を記録し Open 維持）。
- **最終独立レビュー合格 HEAD**: `483df3a91871e7d11fc741c00b25b0b81791efbf`（マージ後 `main` `75f09c9` と製品・試験コード差分ゼロ）。**Critical・Major・Minor 0 件／独立限定試験 7/7 合格／安全契約 12/12 合格維持**。
- **変更概要・試験/比較実績**:
  - 同一同期実行内（`App.sync()` の `current` 単位）の不変情報 `bisync --help` 確認を初回のみに削減（空き容量 `about` チェック・永続状態形式・新規依存なし維持）。
  - Windows / WSL2 対象各 5 スイート（計 10 件 PASS）、PC 隔離 `lab` 95 登録 / 29 有効範囲模擬で初回全同期 **WSL2: 44.413s → 38.008s (-14.4%)**、**Windows: 38.340s → 34.716s (-9.5%)**（`bisync_help` 29→1 回、無変更・少数変更非退行。RG35XX H 実機性能は未測定）。
- **配布パッケージ（`75f09c9` 基準 `build-zip.py` 生成・ローカル確認済み）**:
  - 本番用 `GDriveSync-s4-prod.zip`（18 エントリ / `172,921 bytes` / `mux_launch.sh` `0o100755` / 他 `0o100644` / SHA-256 `4dee3cf63f220077824c65b79eaf9c6fe6cb844b09d8fa50fb3a0130a835eb85`）
  - 試験用 `GDriveSync-s4-test.zip`（18 エントリ / `172,334 bytes` / `mux_launch.sh` `0o100755` / 他 `0o100644` / SHA-256 `a7435cf7848662b850f4adb1e2468775f05d288afa608b004b185d7bdaefc0de`）
  - 試験コード・`pc_render_check.py`・`__pycache__`・認証情報（`rclone.conf`）の非混入を確認済み。
- **保留事項（未実装）・本番境界**:
  - S3（Google Drive Changes API）は公式仕様・既存契約との照合による隔離模擬検証 **20/20 ケース合格済み** だが、製品実装は保留。`S2-safe`（ローカル実 MD5 内製化）も保留（S2 の mtime・サイズのみキャッシュは不採用維持）。
  - **実機アクセス・実 Google Drive 通信・RG35XX H 実機への本番導入は未実施**（現行実機本番基準 `9647aea`）。

### UI v3 機能改善第2弾（#44）`main` 正式統合（2026-12-27 / 本番未導入）

- **統合 `main` HEAD**: `3ad146641d43b183b4d8f14292cb5d66f6a8fed2`（[PR #63](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/63) マージコミット。[#44](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/44) は解消済み項目と残課題を記録し Open 維持）。
- **最終独立レビュー合格 HEAD**: `fa73c1db8355de914b30b788a32f5fe12a00657b`（マージ後 `main` `3ad1466` と製品・試験コード差分ゼロ）。**Critical・Major 0 件・安全契約 12/12 合格維持・追加利用者要望対応完了**。
- **配布パッケージ（`3ad1466` 基準 `build-zip.py` 生成・ローカル確認済み）**:
  - 本番用 `GDriveSync-issue44-prod.zip`（18 エントリ / `172,808 bytes` / `mux_launch.sh` `0o100755` / 他 `0o100644` / SHA-256 `503407f194ab42bcb0013c8bd9bceb85a1b5a295996625011cb0f3077afc1f49`）
  - 試験用 `GDriveSync-issue44-test.zip`（18 エントリ / `172,221 bytes` / `mux_launch.sh` `0o100755` / 他 `0o100644` / SHA-256 `055d591fffec161c65c920c4743b09de50ecea45541c35e09401a407d126d279`）
  - 試験コード・`pc_render_check.py`・`__pycache__`・認証情報（`rclone.conf`）の非混入を確認済み。
- **解消済み・残課題の区分**:
  - PC 環境対応可能分（`M02-mR1`・`BIOS-m01`・`S1-m04` の既統合確認、`p2-scopes` 状態タグ視認性、`AP10-UX-m01`・`R2-m03`・`IMP02-M01` 閲覧専用契約維持・受信状態未確認保護、ファイルブラウザの接頭辞廃止＋`同期先`/`旧同期先` タグ、同期フォルダ画面の表現統一・`IMP02-m01` 混在見出し是正・重大状態優先内訳・Google ドキュメント種別タグ）を解消。
  - `V04-m02` および RG35XX H 実機・実 Google Drive 通信の機会確認事項（実機フォント可読性・L/R 操作・実機性能・ファイルブラウザ/接続エラー実通信確認）は引き続き [#44](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/44) で管理。**RG35XX H 実機への本番導入は未実施**（現行実機本番基準 `9647aea`）。

### UI v3 機能改善第1弾（#61・#7）開発完了・`main` 正式統合（2026-12-27 / 本番未導入）

- **統合 `main` HEAD**: `b405b28190b0432b4e93851c7e4716e60fd73510`（[PR #62](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/62) マージコミット、[#61](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/61) Google Drive ファイル一覧参照機能・[#7](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/7) 接続エラー案内改善を Completed クローズ）。
- **最終独立実装レビュー合格 HEAD**: `35294ea9173ef2c797604fc7096eeb29dc557f4d`（マージ後 `main` `b405b28` と製品・試験コード差分ゼロ）。**Critical 0 件・Major 0 件・安全契約 12/12 合格**。
- **配布パッケージ（`b405b28` 基準 `build-zip.py` 生成・ローカル確認済み）**:
  - 本番用 `GDriveSync-f1-prod.zip`（18 エントリ / `171,571 bytes` / `mux_launch.sh` `0o100755` / 他 `0o100644` / SHA-256 `2fa15df95a013ac84b756df492cfb3d7d36b65aee45d493f87ef21e1184e4ef5`）
  - 試験用 `GDriveSync-f1-test.zip`（18 エントリ / `170,984 bytes` / `mux_launch.sh` `0o100755` / 他 `0o100644` / SHA-256 `9c69bd0b1f12c031a9ff09e83931cbc093bc3411b7c7a3554b61b57e61d67c36`）
  - 試験コード・`pc_render_check.py`・`__pycache__`・認証情報（`rclone.conf`）の非混入を確認済み。
- **未実施事項・残課題引継ぎ**:
  - PC 隔離環境・模擬応答で検証完結しており、実機アクセス・実 Google Drive 通信・RG35XX H 実機への本番導入は未実施（現行実機本番基準は `9647aea`）。
  - 非阻害 Minor（一覧種別タグ表記整理等）および実機・実 Drive 機会確認事項は [#44](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/44) へ集約。

### UI v3 開発完了・`main` 正式統合（2026-12-26 / 本番未導入）

- **統合 `main` HEAD**: `4e3ed71647e6b8e661a69a2e60a3e527a2f28c5f`（[PR #59](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/59) マージコミット、[#58](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/58) / [#34](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/34) / [#35](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/35) 開発統合完了・クローズ）。
- **独立実装レビュー合格 HEAD**: `dbba8aab3e4761a4af57e157eb0bc63218762f4c`（マージ後 `main` と製品・試験コード差分ゼロ）。**Critical 0 件・Major 0 件・独立限定試験 13/13 合格・安全契約 12/12 合格**。
- **配布パッケージ（`4e3ed71` 基準 `build-zip.py` 生成・ローカル確認済み）**:
  - 本番用 `GDriveSync-ui-v3-prod.zip`（18 エントリ / `164,814 bytes` / `mux_launch.sh` `0o100755` / SHA-256 `b43914c31347e630295c5ca3d8b703b77c5b8001312744d0c66b75d81469b3bf`）
  - 試験用 `GDriveSync-ui-v3-test.zip`（18 エントリ / `164,227 bytes` / `mux_launch.sh` `0o100755` / SHA-256 `4327d9b8bcd166bf1570e6e491c4f07d20677b508b38e4233a66d8364959b23e`）
  - 試験コード・`pc_render_check.py`・`__pycache__`・認証情報の非混入を確認済み。
- **実装完了と実機・本番導入の区別（未検証・未実施事項）**:
  - 正式な RG35XX H 実機受入試験の省略は利用者承認済み。実機上の L/R 実キー操作、実機 `Noto Sans JP` 可読性、実機 CPU/メモリ性能、UI v3 経由の実 Google Drive 通信は**実機未検証**。
  - **RG35XX H 実機への本番導入は未実施**（現行の実機本番稼働基準は下記 `9647aea` を維持）。
- **今後の方針と残課題引継ぎ**:
  - 軽量・シンプル・安全を維持し、積極開発を完了して**日常利用・反復改善フェーズ**へ移行する。文書更新コミット後の再配備は不要。
  - 非阻害 Minor・集約表示の正確性・実機機会確認事項 → [#44](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/44)
  - Google Drive ファイル一覧参照（F1 / UX05-S01） → [#61](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/61)（機能改善第1弾 [PR #62](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/62) で統合・クローズ）
  - 接続確認での通信/名前解決と認証エラーの切り分け → [#7](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/7)（機能改善第1弾 [PR #62](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/62) で統合・クローズ）
  - muOS ホーム直結ショートカット → [#47](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/47)（独立課題維持）

### 現在の実機本番稼働基準（2026-12-24 M06 完了）

- **実機本番導入基準**: `9647aea3ec2910011a18c027897d6a4f3bd7bd3d`（PR #55 最終HEAD）、**製品統合 main**: `091c73de16959dd17a31b97029a456031a131599`。文書PR #56 はこれを基準に更新（マージ・再配備とは別）。独立実装レビュー合格 HEAD `c38f6821e44867856ecbd5e6b1c244473db70d2b`、94点・Critical/Major 0・Minor 2。合格HEADから導入基準まで非Markdown製品・試験等62/62不変との既存照合報告。
- **M04**: Python 3.11.8/ARM rclone v1.76.0、実bindmap・隔離同期/退避/競合/GUI受入、撤去・本番保全。**M05**: 本番アプリ18/18配置照合、Catalogue 63範囲切替、旧有効15状態（85ファイル）を探索外退避、ROM/Pickles 13管理状態維持、BIOS既定OFFで95登録/28有効。
- **M06 本番移行完了（開発担当実機報告、独立レビューの直接実機検証ではない）**: 95登録/29有効（ROM 5・BIOS 1・Catalogue 15・Pickles 8・config 0）。29/29 ローカル・Drive・baseline一致、ゲーム資産1,454/1,454、アプリ18/18、MONO1,237/1,237、RETRO185/185一致。BIOS159ファイル同期・S1再同期、未解決競合/未完了処理なし。過去12-18 24/94、12-23 28/94は時点記録。固定仕様ではない。
- **配布ZIP**: `GDriveSync-v04-9647aea.zip`（18エントリ、141,306 B、SHA-256 `a43c8db6b79ffb9b0054ad63ef8f779a636bb8b0a14cb1dc173cbb1c72af6847`）。文書更新後の再ビルドZIPとは区別し、文書だけで再配備しない。
- **現行論理パス**: `Emulator/roms/<sys>`・`system/`・`muos/catalogue/<sys>/{box,preview,text}`、`{saves,states}/<core>/pickles/pickles.tar` は維持。config は保管定義のみ、#48 認定まで同期禁止。旧Driveディレクトリ・旧同期状態・実機/PC保全先は保持。保全先（実機）: `/mnt/sdcard/.gds-production-before-v04-9647aea/`（旧アプリ）、`/root/.gds-production-before-v04-9647aea/`（旧管理領域）、`/root/.gds-migration-before-v04/rg35xxh-production/`（旧Catalogue状態）。原本・認証情報・ログのGitHub登録禁止。
- **復旧**: 現在はM06書込み後。旧 `baseline.json`/`state/` の無条件復元やマーカー/保留ファイル削除は禁止。アプリ本体ロールバックも現プロファイルとの互換性を確認し、承認済み範囲だけ実行。詳しくは [運用・復旧](../docs/OPERATIONS-AND-RECOVERY.md)。
- **保守改善フェーズ**: 日常手動同期を優先。重大問題は随時対応、軽微な要望はIssueへ蓄積。[#30](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/30#issuecomment-8016858222)/#31/#32/#33/#39/[#50](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/50#issuecomment-8016857221) Completed（#50の残要件は#46/#48/#49/#52へ移管）。#51はPR #56の文書受入/統合後に終了予定。#44に非阻害Minorを集約。#49 C04/05、D/E、AR-13、Android/Windows全般のセーブ/ステート共通化は未認定であり個別承認までは現行tar方式維持。

### 開発環境構成図

```mermaid
flowchart TB
  subgraph PC["開発PC (Windows 11)"]
    Agent["Antigravity / Codex"] --> Repo["Git作業ツリー: cloud-sync/mvp"]
    Repo --> Win["Windows Python 3.13.3・rclone v1.76.0 (隔離回帰試験)"]
    Repo --> Zip["build-zip.py (配布ZIP生成)"]
    subgraph WSL["WSL2 Ubuntu 22.04"]
      Posix["Python 3.13.3・rclone v1.76.0 (ext4 POSIX・symlink試験)"]
      Render["SDL2 + SDL2_ttf + Noto Sans CJK (640x480実描画)"]
      Posix --> Render
    end
    Repo --> Posix
  end
  Studio["Device Studio (別ツール)"] --> ADB["ADB / USB"]
  Zip --> ADB
  ADB -->|"承認済み読取・隔離配置のみ"| Device["RG35XX H / muOS 2606.0 (Python 3.11+)"]
  AndroidDev["CMF Phone 2 Pro (Android RA 1.22.2 技術検証端末)"] -.->|"共有ローカルルート /storage/emulated/0/GoogleDrive/Emulator/"| DriveRoot["Google Drive (Emulator/ v0.4 本番・Android書込保留)"]
  Repo <-->|"PR・レビュー・履歴管理"| GitHub["GitHub"]
```

### 過去の実機本番稼働基準（UI v2 Phase 2 統合・本番導入完了 / `7466b9e0287f9df9c5a39070db502f88f2b5f36e` / 2026-12-18）

- **本番導入済み製品 HEAD と文書更新後の `main` HEAD の区別**:
  - **当時の実機本番稼働製品コード HEAD**: `7466b9e0287f9df9c5a39070db502f88f2b5f36e`（PR #43 マージコミット / Git Tree SHA: `ccac51b02b4eaaacf22f2472d4ab3b63a2ba0543` / 製品コード・ビルド/試験ファイルは AP-10 実機受入合格 HEAD `92190903528a0b16637a44d156ffeaa092b2fc3b` と完全一致）。
  - AP-13 以降、PR #53 統合前の文書整理（`HANDOVER.md` や配布用 `mvp/README.md` の更新等）は文書整合のみであり、製品コード・ビルドスクリプト・試験・設定例・アイコンは `7466b9e`（および `9219090`）から不変のため、**文書更新のみを理由とする本番再導入は行わない**（ただし配布用 [README.md](README.md) 更新後に再生成する ZIP 全体の SHA-256 は AP-12 時点と異なり得るため、製品コード同一性と ZIP 全体同一性を区別する）。
- **2026-12-23 のソース基準**: `ac2a095ec8ae0657dd23aae4508c20a871fa8783`（[PR #53](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/53)、独立レビュー95点・Critical/Major 0）。利用者承認により実機受入前に統合。当時 BIOS 既定 OFF、実機未受入・本番未導入（[#30](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/30)）。AR-12A 実機報告は 28/94 有効。文書更新は製品再配備を意味しない。
- **将来の共通ストレージ**: [承認済み論理構成](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/50#issuecomment-7977146666)。[#49](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/49) の方式判定、[#52](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/52) の外部クライアント確認、[#46](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/46) の将来セーブ・ステート共通化実証が残る。現行v0.4移行とは別。旧 tar 削除は未承認。
- **対象 Issue / PR と実装・契約正本**:
  - 関連 Issue: [Issue #42](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/42)（`UX-07` 含む、2026-12-18 AP-13 にて Completed クローズ）。
  - 統合済み PR: [PR #43](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/43)（Merged into `main`、`7466b9e0287f9df9c5a39070db502f88f2b5f36e`）。
  - 正本設計・技術契約: [UI-DESIGN-V2-PHASE2-ISSUE42.md](UI-DESIGN-V2-PHASE2-ISSUE42.md)・[UI-V2-PHASE2-TECH-CONTRACT.md](UI-V2-PHASE2-TECH-CONTRACT.md)（`R01〜R14`：実行結果 8 分類＋未確認/確認中/履歴なし共通判定、`stop_phase` 根拠分離、原因詳細・`X` 技術詳細の分離、`SDL2_ttf` 実幅折返しと `WARN` 色統一、動的ボタン ID 追従・押下持越し抑止、過去履歴の読取専用化と現在状態の完全隔離、`R09` UX-07 ライフサイクル＋4 要素 `(st_ino, st_size, st_mtime_ns, st_dev)` 厳密照合による正常同期中 `pending.json` 警告抑制）。
- **最終品質判定・検証実績（2026-12-18 開発統括確定）**:
  - **独立技術レビュー / 独立 UI・UX レビュー**: 双方合格（`Critical 0` / `Major 0` / 非阻害 `Minor 3`、必須追加製品修正なし、PC SDL2 640×480 実描画確認済み）。
  - **PC 試験・回帰試験（`9219090`）**: Windows 11 および WSL2 Ubuntu 双方で関連試験・受入試験合格。
  - **AP-10 実機隔離受入試験（RG35XX H / `local-lab` / `9219090`）**: `P2-UT-00〜12` 合格（実機キャプチャ `19/19` 枚、CPU 平均差 `-0.54` ポイント / VmRSS 平均差 `-0.30 MiB`・性能退行なし、一時試験資産 3 パス撤去・本番保全 `247/247` ファイル前後一致、新規安全事故報告なし）。`P2-UT-13`（実 Google Drive 隔離試験）は AP-10 対象外（Phase 1 `76d683c` での `UT-06` 認証準備・G1 接続確認・G2 非 GUI 隔離実機同期実績のみ参照、詳細区分は [TESTING-AND-QA.md](../docs/TESTING-AND-QA.md)）、`P2-UT-04` 開始確認画面遷移等の一部は既存 PC 試験（`T12` / `AT-01` / `AT-02` / `AT-05` / `AT-07`）による代替・補完として区分。
- **AP-12 本番導入・保全実績（RG35XX H / `muOS 2606.0 Andromeda` / `7466b9e`）**:
  - **本番配布 ZIP**: `GDriveSync.zip`（18 ファイル収録、SHA-256 `AD0F2EC4E6597D476D64B2EDF7E03A32FE696F7E632A6C316A81D7CE8C38E6DA`、試験用入口・データ非収録）。
  - **導入前バックアップ（既存バックアップ不変）**: `/mnt/sdcard/.gds-production-before-7466b9e/google-drive-sync-production/`（アプリ 18 ファイル）および `/root/.gds-production-before-7466b9e/google-drive-sync-production/`（管理領域 197 ファイル、ディレクトリ権限 `0o700`・`rclone.conf` `0o600`）。
  - **実機配置・継承・GUI 動作確認**: `/mnt/sdcard/MUOS/application/google-drive-sync-production/` 全 18 ファイルが配布 ZIP の SHA-256 と一致、`mux_launch.sh` 実行権限確認、`/root/.config/google-drive-sync-production/` 全 197 ファイル前後完全一致（認証 `0o600`・同期設定 24/94 範囲有効・履歴・baseline 継承）。利用者物理操作＋Device Studio 読み取り専用撮影（`state_unknown` 維持）で起動・本番識別・結果/履歴/詳細/技術詳細・マトリクス・設定 2×2・SD 容量・通常終了・アプリ単体再起動を確認（Antigravity による本番同期・実 Drive 通信・再起動なし）。
- **利用者による実環境本番運用確認（合格 / 報告受領 2026-12-18）**:
  - 利用者による実環境での通常利用・手動同期において、①正常同期中に不要な `pending.json` 警告が表示されないこと、②同期結果・履歴が適切に表示されること、③長文ログや範囲詳細・技術詳細を確認できること、④正常な同期が完了すること、⑤既存同期設定（24 範囲有効）が維持されること、の 5 項目すべて問題ない旨の報告を受領（上記 5 項目は利用者による実環境確認の報告実績であり、Antigravity による本番同期直接実施や独立レビュアーによる本番同期直接検証ではない）。

### 旧版の本番導入記録（参考：第3段階C＋PR #23〜#28 / `0b2a26263187ecb4ed479b851119d8dfee0b5056`）

- PR #23〜#28 は独立レビューの条件付き合格を受けて推奨順序・Merge Commit 方式で `main` へ統合済み（マージコミット: `#23` `1c1f342`、`#24` `0b95336`、`#25` `b20926e`、`#26` `5711f86`、`#27` `f039042`、`#28` `0b2a262`）。最新本番導入に使用した `main` HEAD は `0b2a26263187ecb4ed479b851119d8dfee0b5056`。
- 配布 ZIP（`GDriveSync.zip`、17 ファイル収録）の SHA-256 は `B1B325F4FCB731244AA4649BEB33B6E7789D1395A1AE366D8E31AA939B04E201`。RG35XX H（muOS Andromeda 2606.0）の SD2 `/mnt/sdcard/MUOS/application/google-drive-sync-production/` 配下 17 ファイルの SHA-256 が配布 ZIP と一致することを確認した。
- 導入前バックアップとして、更新前本番アプリ（12 ファイル）を `/mnt/sdcard/.gds-production-before-0b2a262/` に、更新前設定・同期状態（156 ファイル）を `/root/.gds-production-before-0b2a262/google-drive-sync-production/`（権限 `0o700`、認証ファイル `0o600`）に保全した。
- Device Studio による読み取り専用の実機確認では、`muxapp` での選択時専用アイコン表示、アプリ起動と終了後の `muxlaunch` 復帰、ダークテーマ・Noto Sans JP 表示、`本番用メニュー`（`対象機種: 4 / 23 機種`）、`有効な同期対象を確認 (17 件)`、`ストレージ容量`（SD1 空き `47.5 / 49.5 GiB`、SD2 空き `110.8 / 115.3 GiB`）、および `設定` → `接続診断`（`認証状態 接続済み`、`Google Drive に接続できました`）を確認した。
- 起動時に全対応機種自動検出により `profile.json` へ未検証 77 範囲が既定 `OFF` として追加され合計 94 範囲となったが、既存有効 17 範囲（ROM 4・画像 4・説明 1・Pickles 4 コアのセーブ/ステート 8、定義正本は [本番プロファイルの設定例](profile.production.example.json)）は完全に維持された。`result.json`（SHA-256 `3f3ae98f1f7a735e07b0e48071e32cda2e62379d34a10272cdfecdf8e272069f`）は不変、`rclone.conf` は権限 `0o600` で `root_folder_id` / `token` など安定フィールドを維持、`sync.lock` / `pending.json` は存在しない。導入用一時ファイル・スクリーンショットはすべて撤去済みであり、本番実データを用いた同期・設定変更・再認証・強制 `--resync` は実施していない。
- 本導入をもって積極開発フェーズを終了し、**保守改善フェーズ**へ移行する（運用方針は [ルートのAGENTS.md](../../AGENTS.md) 参照）。

### 参考記録：保守改善第1弾・第2弾の `main` 統合経緯（Phase 1・Phase 2 へ順次取り込み）

- **保守改善第1弾（PR #38 / Issue #31〜#33 / `main`: `6ff7ac98ad8ca924e51ea6a7ac4dbb6da16dfc9d`）**: 承認対象 HEAD `d0fc161f98c3bedcb7bfc7f83962ba09ddafad0e` を `main` へ統合済み（その後 PR #41 / #43 経由で実機本番へ反映）。
- **保守改善第2弾 S1（PR #40 / Issue #36, #39 / `main`: `842bf47810cf6e835b08042e990bbbfeac29b47e`）**: 独立再レビュー合格 HEAD `3b9f8932df7302bdb26cd067e87817e7d8beb0ba` を Merge Commit 方式で `main` へ統合済み（検証済みコードと統合後 `main` の差分ゼロ確認済み）。S2 以降のキャッシュ・Changes API は未着手。
- **参考 `main`（`842bf47`）時点の本番配布 ZIP**: `build-zip.py` により `google-drive-sync-production/` 配下 17 ファイルを生成・照合済み（テスト・`pc_render_check.py`・秘密情報・試験入口は非収録、SHA-256: `0C9BE37394D9863AB5A2D51BB14FB4883F8973A3C54591BDC9E1E6080227A076`、当時は実機導入保留）。
- **PC 試験結果（`3b9f893` / 統合後コードと一致）**:
  - **回帰試験**: Windows 11（`Python 3.13`, `rclone v1.76.0`）および WSL2 Ubuntu（`Python 3.13.3`, `Linux rclone v1.76.0`, `TMPDIR=/tmp`）双方で関連 9 本（`test-sync-skip.py`, `test-sync-results.py`, `test-ui-refresh.py`, `test-async-sync-ui.py`, `test-destination-return.py`, `test-drive-sync.py`, `test-pickles-apply.py`, `test-pickles-bundle.py`, `test-local-bisync.py`）がすべて PASS。
  - **性能比較（`693f457`・Windows PC 隔離 17 範囲 × 5 回反復ペア計測中央値、性能影響箇所未変更のため `3b9f893` で再利用）**: 無変更 39.188s → 13.555s（-65.4% / 2.89×, rclone 102回 → 34回）、端末側 ROM 変更 38.227s → 15.099s（-60.5% / 2.53×）、Drive 側 ROM 変更 37.669s → 16.636s（-55.8% / 2.26×）、Pickles 変更 37.544s → 15.397s（-59.0% / 2.44×）。※ RG35XX H 実機実測値ではない。
  - **PC 描画検証**: WSL2 ユーザー空間 SDL2 / SDL2_ttf / Noto CJK + `SDL_VIDEODRIVER=dummy` ＋ [`pc_render_check.py`](pc_render_check.py) で代表 3 画面（640×480 PNG）出力を確認（手順は [DEVELOPMENT.md](DEVELOPMENT.md)）。
- **#39 ダッシュボード再設計への引継ぎ契約**:
  - 8 分類（`SCOPE_OUTCOMES`: `synced` / `unchanged` / `pending_apply` / `stopped` / `failed` / `not_run` / `running` / `queued`）、`scopes` 正本の 9 キー `counts`（`waiting` 廃止）、`synced` がファイル変更/転送の有無と同義でない定義、旧形式互換・結果記録障害時の未確認保護を [同期結果分類・集計のデータ契約](SYNC-RESULT-CONTRACT.md) に整理済み。
- **UI v2 Phase 1 本番導入バックアップ（`7ca10710`）**: `/mnt/sdcard/.gds-production-before-7ca10710/` および `/root/.gds-production-before-7ca10710/` にも前世代の保全記録あり（実機本番では AP-12 にて `7466b9e` へ更新済み）。

### 旧版の本番導入記録（第3段階C初版: `a72503a0cfe82114f2e2d7b4c782f2b1ede81057` / PR #15）

- 参考記録として保持する旧版第3段階C初版（PR #15 / `main` HEAD `a72503a0cfe82114f2e2d7b4c782f2b1ede81057`）の配布 ZIP（12 ファイル収録）SHA-256 は `1A2790391CE9178F66414317E79B25919E64BF9CB26B1642BCF6E600F6FA28AD`。
- 第3段階Bからの更新時バックアップは `/mnt/sdcard/.gds-production-before-a72503a/`（アプリ 12 ファイル）および `/root/.gds-production-before-a72503a/google-drive-sync-production/`（設定・状態 156 ファイル、権限 `0o700` / `0o600`）に保持している。
- 旧版導入時点の実機確認（60 点の実用レベル到達）では、旧 UI 上の `接続確認`・`マイドライブを参照` 表示、SD1（当時空き `47.8 GiB / 49.5 GiB`）・SD2（`110.8 GiB / 115.3 GiB`）表示、`RSYNC_TEST` 非存在および既存 `RCLONE_TEST` 11 件の保全、導入前後で全 156 ファイル中 155 ファイル一致および `rclone.conf` 安定フィールド不変を確認済み。

### 既知の制約（現行本番・共通）

- **端末内排他の適用範囲**: `flock` と `sync.lock` による `auth_transaction` は同一端末内の競合のみを防ぎ、外部端末からの Google Drive 上の変更は防止できない。確定時再照合および次回の手動 `bisync`（自動 `--resync` 禁止）で変更検出・競合保全を行う前提とし、同期操作時は端末ごとに時間を分けて利用する。
- **不一致時の自動調整・手動マージ非対応**: 復帰照合で3者不一致や状態破損を検出した場合は安全停止する。不一致時の安全な復帰手順は後続 Issue 候補として扱う。
- **旧プロファイル移行時の `synced_scopes` 互換**: 第3段階B由来のプロファイルには接続先ごとの `synced_scopes` が未記録のため、最初の切替・更新前は `baseline.json` が存在しない範囲について Drive 側が空である場合のみ未同期として許容する仕様としている。
- **実データ確認の境界**: 現行接続先での本番同期は M06 完了報告あり。本番同期先変更/復帰、異機種間の実データ共有は別途承認後の確認対象。
- **R08（状態記録先書込不能時）の表示制約**: 状態記録先ディレクトリ全体が書込不能な場合に限り結果画面表示に制約が残る（データ保全・復旧制御には影響しない、今回のリリース非阻害事項として許容）。

## 構成と安全制御

`cloud-sync/mvp/` に SDL2 GUI、同期エンジン、認証・フォルダー関連のモジュール、テストと設定例がある。標準メニューのランチャーで起動し、同期は利用者の操作で開始する。

- `drive_sync.py` が端点、フィルター、同期一覧、ハッシュ、保全を検証し、転送と両方向同期は rclone が担当する。同名・異内容の初回停止、競合の両版保全、削除・上書き退避、容量上限、前回未完了、ゲーム実行中停止を維持する。Pickles の受信と反映は `pickles_bundle.py` と `pickles_apply.py`。
- `account_settings.py` が隔離認証の確認、同一接続先への取り込み、解除と残存一時領域の回収を担当する。相互排他は共有の `sync.lock` を使い、認証検証の子プロセスも回収を抑止する。
- `destination_settings.py` が同一アカウント内のフォルダー変更および以前の接続先への復帰を扱う。アカウントとフォルダー ID から同期状態を識別し、`profile.json` 一つの置換で有効なIDと状態領域を選び直す。認証ファイルは維持し、実行時の rclone ルートは有効なプロファイルで指定する。元の状態ディレクトリとバックアップは移動しない。
- 第3段階Cでは、初期接続先の legacy 状態領域（`root / device`）を `legacy_destination` と既存状態の `drive` 識別情報から整合性確認付きで特定し（配列順序やディレクトリ存在のみで判定しない）、復帰先に同期履歴がある全範囲（現在無効化されている範囲を含む）で baseline・ローカル・Drive の3者一致、および Pickles の実セーブ／ステートとアーカイブ内容の一致を検証する。プレビュー後、確定時に `auth_transaction` を再取得して再照合し、不一致・破損・未解決状態・確定前変更時は安全停止する。ローカル排他は外部端末からの Drive 変更を防げないため、復帰後の変更検出・競合保全は確定時再照合と次回の手動 `bisync`（自動 `--resync` 禁止）に委ねる。
- PR #13 のレビュー対応で、排他取得後に旧プロファイルの操作を拒否し、同期前に本番・試験・保全済み旧フォルダーの包含を照合する。移動や改名はIDで追従し、安全性を照合できない場合は停止する。画面で選択IDを確認でき、置換後の fsync 失敗時は起動し直して有効な設定を確認する。

## 作業手順と実機

- ルールの正本は [ルートのAGENTS.md](../../AGENTS.md) と [Cloud SyncのAGENTS.md](../AGENTS.md)。[導入・日常利用・復旧](README.md) と [ビルド・試験・Device Studio](DEVELOPMENT.md) を参照する。
- `python cloud-sync/mvp/build-zip.py GDriveSync.zip` で本番用ZIPを作る。実機の本番は `MUOS/application/google-drive-sync-production/` と `$HOME/.config/google-drive-sync-production/`。試験用は別の入口・設定・Driveルートを使い、画面試験は架空データのみで行う。
- 更新時は対象アプリと管理領域を保全し、同期とゲームが終了してから配置する。復元は対応するアプリと管理領域を照合して戻す。Device Studioで起動・遷移・画面を確認し、一時入口を撤去後に設定・認証・17範囲の状態を前後比較する。実機の保全や認証の実ファイルはローカル管理とする。
- PR #13の試験環境の整理記録。両SD・管理領域で `RSYNC_TEST` は見つからなかった。現行の `RCLONE_TEST` は必要なマーカーとして保全した。キャッシュ表示の `GDS B` は一覧を開き直すと消えた。OP-Mの作成記録と一致したダミー試験の送受信10領域を撤去し、復旧用バックアップ・試験設定・用途を断定できない領域は保全した。

## Gemini CLI で開始する

初回は正規の Gemini CLI を用意し、対象リポジトリを信頼済みとして開く。既存のローカル変更があれば、状態を確認してから main を更新する。

```sh
git clone https://github.com/enikumaah1988/muos-rg35xxh-addons.git
cd muos-rg35xxh-addons
git status --short
git fetch origin
git switch main
git pull --ff-only origin main
git rev-parse HEAD
gemini --version
gemini
```

1. 起動後に `/memory show` を実行し、ルートの `GEMINI.md` が `AGENTS.md` をインポートしていることを確認する。`cloud-sync` の文書を読み込ませた後に再度 `/memory show` を実行し、同階層の `GEMINI.md` から `cloud-sync/AGENTS.md` が読み込まれたことを確認する。更新が見えなければ `/memory reload` の後に再確認する。今回の作業環境で Gemini CLI の起動と指示読み込みは未確認。 [Gemini CLI のコンテキスト仕様](https://geminicli.com/docs/cli/gemini-md/)
2. `python --version` と `rclone version` を確認する。基準は Python 3.11 以上、回帰試験で使用した rclone は v1.76.0。実機側の Python、SDL2、SDL2_ttf、日本語フォントと ARM64 版 rclone、PC側の Device Studio と Pillow の動作を確認する。Studio の操作は Toolkit の `tools/device-studio.py` で端末識別と画面取得から始める。 [Device Studio の手順](https://github.com/enikumaah1988/muos-rg35xxh-toolkit/blob/main/docs/device-studio.md)
3. 隔離試験では別のランチャー・管理領域・ダミーのローカルおよびDrive端点を使う。Studioで操作し、代替が必要な配置・撤去は承認範囲に限定する。試験後は一時領域を撤去し、本番設定と同期状態の前後を照合する。 [試験と実機の隔離手順](DEVELOPMENT.md)
4. リポジトリ直下から以下を実行して設定機能の基準を確認する。第3段階Cの変更後は復帰と両端照合の試験を追加し、変更に応じて既存回帰を選ぶ。rclone実行ファイルの引数は実環境のパスに置き換える。

```sh
python cloud-sync/mvp/test-drive-browser.py
python cloud-sync/mvp/test-destination-settings.py
python cloud-sync/mvp/test-account-settings.py
python cloud-sync/mvp/test-drive-sync.py --rclone /path/to/rclone
```

5. 第3段階Cの開始承認後に `git switch -c feat/gdrivesync-return` で作業を開始する。試験後に作業ブランチを push し、`gh pr create --draft --base main --head feat/gdrivesync-return` または GitHub の画面で Draft PR を作る。実機・隔離試験・状態保全の結果を添え、独立レビューを待つ。

## 今後の保守・改善方針

1. **保守改善フェーズの運用（2026-12-18 UI v2 Phase 2 完了・AP-13 移行後）**
   - 日常利用を優先し、利用者の指示なしに積極開発を再開しない（運用方針は [ルートのAGENTS.md](../../AGENTS.md) 準拠）。
   - 完成度 100% を目指した継続的な改修は行わず、軽微な不具合・改善要望は GitHub Issue に蓄積し、優先順位を付けて必要に応じてまとめて対応する。
   - データ消失・破損・安全制御・セキュリティ等の重大問題は優先対応する。
   - 軽量・シンプル・安全を維持し、検証範囲は変更のリスクと影響範囲に応じて決定して既存検証資産を再利用する。
2. **実装完了済み・本番導入済み Issue（クローズ済み）**
   - [結果・履歴視認性と警告表示改善 #42](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/42)（UI v2 Phase 2：PR #43 / `7466b9e0287f9df9c5a39070db502f88f2b5f36e` 本番導入・利用者運用確認完了、2026-12-18 AP-13 にて Completed クローズ）
   - [全対応機種拡張 #19](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/19)（PR #23 / `1c1f342`）
   - [同期対象・一括設定 #20](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/20)（PR #24 / `0b95336`）
   - [同期中UI操作分離 #21](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/21)（PR #25 / `b20926e`）
   - [同期結果・履歴表示 #6](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/6)（PR #26 / `5711f86`、既知制約 R08 は非阻害として許容）
   - [メニューUI・UX改善 #17](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/17)（PR #27 / `f039042`）
- **残存課題・保守改善 Issue（2027-01-01 整理済み・非阻害／別管理事項含む）**:
   - [#44](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/44)（非阻害の保守課題として Open 維持：PR #63/#65 導入・実機確認済みの項目と区別し、`M02-mR1`・`R2-m03`・`AP10-UX-m01` 等の残存 Minor を管理）
   - [#36](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/36)（S1・S4 実装／本番導入済み。S3・S2-safe は未実装・将来検討として保留のため Open 維持）
   - [#16](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/16)（専用アイコン本番反映・RETRO 確認済み、MONO 実機確認等の残課題のみ継続管理）
   - [#8](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/8)（具体的な利用需要発生時に再開）・[#22](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/22)（再現時対応）
   - [#46](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/46)・[#48](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/48)・[#49](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/49)・[#52](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/52)（異機種間共通化の次期開発候補・Open 維持）
   - [#47](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/47)（利用者不採用決定により Not planned クローズ済み）
   - Supernova 対応は Andromeda 版開発完了とは切り離した独立した次期工程として扱う。
   - **別管理事項（本 Phase 2 完了から分離継続）**:
     - Device Studio の `state_unknown` / `UT-SM01` 恒久対策および高速化は `muos-rg35xxh-toolkit`（[Toolkit #6](https://github.com/enikumaah1988/muos-rg35xxh-toolkit/issues/6) 等）側の安全管理課題として分離管理（GDriveSync Phase 2 完了をもって Device Studio 側安全状態解消とみなさない）。
     - 同期データの汎用性、他機種との直接互換性、Pickles アーカイブ方式に関するアーキテクチャ上の論点は、今回の UI 改善完了とは別の検討課題として扱う。
4. **第3段階D以降（積極開発の再開指示が出るまで未着手）**
   - 第3段階D（別 Google アカウント）、第4段階（保存先管理）、第5段階（機種追加・自動検出）は別承認後に扱う。
