# GDriveSync（ADD-01）開発ドキュメント索引・管理規程

> **初めて読む方・プロジェクトオーナーへ： [GDriveSync — まず読む全体像と開発環境](OVERVIEW.md)** から始めてください。アプリの仕組み、データの対応付け、使用技術、PCと実機の役割、開発から本番までの流れを一通り説明しています。

本書は `cloud-sync/` 配下の開発ドキュメント全体の入口（索引）、現行文書棚卸し・新旧区分、AI エージェント／開発者向け推奨読込順序、および今後のドキュメント管理ルールを定めます。

- **製品概要**: RG35XX H（muOS Andromeda 2606.0）向けの手動双方向 Google Drive 同期アプリ（Python + SDL2/SDL2_ttf + `rclone` v1.76.0）。
- **開発フェーズ**: UI v3（PR #59）・機能改善第1弾（#61・#7 / PR #62）・第2弾（#44 / PR #63）・同期高速化 Phase A-1 S4（#36 / PR #64）を経て、最終 GUI 調整（#44 / **2027-01-01 [PR #65](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/65)**）を `main` へ正式統合し、**Andromeda 2606.0 向け開発を完了・実機本番導入済み**です。以降は**安定運用・保守フェーズ**として扱い、新規機能開発・フルリファクタリング・追加品質改善は行いません（Supernova 対応は独立した次期工程）。
- **最終製品基準（2027-01-01 確定）**: 製品基準 HEAD `1c722388c0eac2e90ecefe175b809a49728a3c02`（[PR #65](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/65) / レビュー合格 HEAD `4a45e4d7a70c28c1fd427ec693a54e50b343944b`、本番用最終 ZIP `GDriveSync-Andromeda-final-prod.zip` SHA-256 `5f87666ed282682fab65807146e86b7109332adf3422f4daf6f42f39777edb63`、本番同期対象 95 登録 / 29 有効）。詳細は [HANDOVER.md](../mvp/HANDOVER.md)。残存 Issue は [#44](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/44)（非阻害保守・Open 維持）、[#16](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/16)（MONO 実機確認等・Open 維持）、[#8](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/8)（需要時再開）、[#22](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/22)（再現時対応）、[#36](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/36)（S3・S2-safe 保留・Open 維持）、[#46](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/46)・[#48](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/48)・[#49](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/49)・[#52](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/52)（異機種間共通化次期候補・Open 維持）。[#47](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/47) は利用者不採用決定により Not planned クローズ済み。
- **最上位開発ルール**: [ルート AGENTS.md](../../AGENTS.md) / [Cloud Sync AGENTS.md](../AGENTS.md)

---

## 1. AI エージェント・開発者向け推奨読込順序

過去の会話履歴に依存せず現行製品・安全契約・現在地を把握するため、以下の順で参照してください。

1. **開発原則・安全規則**
   - [ルート AGENTS.md](../../AGENTS.md)（アジャイル保守方針・実機電源操作/再起動禁止）
   - [Cloud Sync AGENTS.md](../AGENTS.md)（実機検証・Device Studio / ADB 規則）
2. **現在地・本番基準・再開手順**
   - [HANDOVER.md](../mvp/HANDOVER.md)（本番稼働バージョン・制約・作業再開入口）
3. **要件・設計正本**
   - [REQUIREMENTS.md](REQUIREMENTS.md)（開発目的・機能/非機能要件・実装と本番設定の区別）
   - [ARCHITECTURE.md](ARCHITECTURE.md)（全体構成・モジュール依存・同期/Pickles/S1/排他・復旧機構）
   - [UI-UX.md](UI-UX.md)（UI v1 / v2 Phase 1・2 正本仕様と旧仕様/未承認構想の区分）
4. **詳細契約（実装・保守変更時）**
   - [SYNC-RESULT-CONTRACT.md](../mvp/SYNC-RESULT-CONTRACT.md)（8 分類・`counts` 集計契約）
   - [UI-V2-PHASE1-TECH-CONTRACT.md](../mvp/UI-V2-PHASE1-TECH-CONTRACT.md)（ホーム状態観測・外部排他・`App.profile` 整合）
   - [UI-V2-PHASE2-TECH-CONTRACT.md](../mvp/UI-V2-PHASE2-TECH-CONTRACT.md)（`R01〜R14`・`R09` UX-07 4要素識別契約）
5. **試験・運用・バックログ**
   - [TESTING-AND-QA.md](TESTING-AND-QA.md) ＋ [DEVELOPMENT.md](../mvp/DEVELOPMENT.md)（20 試験スイート・PC 描画・UT-SM01 教訓）
   - [OPERATIONS-AND-RECOVERY.md](OPERATIONS-AND-RECOVERY.md) ＋ 配布用 [mvp/README.md](../mvp/README.md)（ZIP ビルド・保全・導入・復元）
   - [ROADMAP.md](../mvp/ROADMAP.md) ＋ [GitHub Issues](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues)（進捗・残課題の正本）

---

## 2. ドキュメント棚卸し・新旧区分表

`mvp/` 配下の既存設計書・契約書・モックアップ・配布用 README は、ビルド互換性（`build-zip.py`）および既存 Issue/PR 参照リンク維持のため元パスを保持し、冒頭注記と本表で現行正本・旧仕様・未承認案を明確に区分しています。

| 配置先 | 分類 / 役割 | 対象読者 | 区分・最新性 | 関連 Issue / PR |
|---|---|---|---|---|
| [../AGENTS.md](../AGENTS.md) / [../../AGENTS.md](../../AGENTS.md) | 開発ルール・安全規則正本 | 全員・AI | **現行正本** | — |
| [../GEMINI.md](../GEMINI.md) / [../../GEMINI.md](../../GEMINI.md) | Gemini CLI コンテキスト入口 | AI | **現行入口** | — |
| [../README.md](../README.md) | `cloud-sync/` 総合入口 | 全員・AI | **現行入口（更新）** | — |
| [README.md](README.md) | 開発ドキュメント索引・管理規程 | 全員・AI | **現行正本（新設）** | 本整理 |
| [OVERVIEW.md](OVERVIEW.md) | 全体像・技術・開発環境を理解するための入門ガイド | プロジェクトオーナー・初参加者 | **概要（詳細正本への入口）** | #51 |
| [REQUIREMENTS.md](REQUIREMENTS.md) | 機能要件・非機能要件・境界定義 | 開発者・AI | **現行正本（新設）** | 本整理 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | システム/モジュール/同期/安全アーキテクチャ | 開発者・AI | **現行正本（新設）** | 本整理 |
| [UI-UX.md](UI-UX.md) | UI/UX 設計統合案内・仕様区分 | 開発者・AI | **現行正本（新設）** | #16, #17, #39, #42 |
| [TESTING-AND-QA.md](TESTING-AND-QA.md) | 試験体系・独立レビュー・受入/保守実績 | 開発者・AI | **現行正本（新設）** | AP-10〜13 |
| [OPERATIONS-AND-RECOVERY.md](OPERATIONS-AND-RECOVERY.md) | 本番配布・導入・保全・ロールバック・復旧 | 運用者・AI | **現行正本（新設）** | AP-07, AP-12 |
| [../mvp/HANDOVER.md](../mvp/HANDOVER.md) | 現在地・本番基準・制約・再開手順 | 開発者・AI | **現行正本（更新）** | PR #43, AP-11〜13 |
| [../mvp/ROADMAP.md](../mvp/ROADMAP.md) | 完成軸・改善順序・将来構想 | 開発者・AI | **現行正本（更新）** | #30〜#39, #44 |
| [../mvp/README.md](../mvp/README.md) | 導入・日常利用・復旧（**配布 ZIP 同梱**） | 利用者 | **現行配布用（最小整合）** | PR #28, #43 |
| [../mvp/DEVELOPMENT.md](../mvp/DEVELOPMENT.md) | 試験実行手順・WSL2 SDL2 手順 | 開発者・AI | **現行手順** | PR #40, #41 |
| [../mvp/SYNC-RESULT-CONTRACT.md](../mvp/SYNC-RESULT-CONTRACT.md) | 同期結果 8 分類・`counts` 集計契約 | 開発者・AI | **現行正本** | #36 S1, #39, PR #40 |
| [../mvp/UI-DESIGN-V1.md](../mvp/UI-DESIGN-V1.md) | UI v1（UI-01〜08）確定設計 | 開発者・AI | **現行基礎仕様（一部 v2 で上書き）** | #17, #16, PR #27 |
| [../mvp/UI-DESIGN-V2-PHASE1-REVIEW.md](../mvp/UI-DESIGN-V2-PHASE1-REVIEW.md) | UI v2 Phase 1 ホーム状態・操作契約・座標確定 | 開発者・AI | **現行正本（Phase 1）** | #39, PR #41 |
| [../mvp/UI-V2-PHASE1-TECH-CONTRACT.md](../mvp/UI-V2-PHASE1-TECH-CONTRACT.md) | Phase 1 技術契約（`home_status` / 排他 / 整合） | 開発者・AI | **現行正本（Phase 1）** | #39, PR #41 |
| [../mvp/UI-DESIGN-V2-PHASE2-ISSUE42.md](../mvp/UI-DESIGN-V2-PHASE2-ISSUE42.md) | UI v2 Phase 2（D01〜09・UX-07）確定設計 | 開発者・AI | **現行正本（Phase 2）** | #42, PR #43 |
| [../mvp/UI-V2-PHASE2-TECH-CONTRACT.md](../mvp/UI-V2-PHASE2-TECH-CONTRACT.md) | Phase 2 技術契約（`R01〜R14`・`R09` 4要素） | 開発者・AI | **現行正本（Phase 2）** | #42, PR #43 |
| [../mvp/ISSUE-16-ICON-SPEC.md](../mvp/ISSUE-16-ICON-SPEC.md) | 専用アイコン仕様調査と格納素材記録 | 開発者・AI | **調査＋実装記録**（MONO 確認残は #16） | #16, PR #28 |
| [../mvp/ISSUE-17-UI-DESIGN.md](../mvp/ISSUE-17-UI-DESIGN.md) | Issue #17 初期調査・旧 25 画面整理 | 参考記録 | **歴史的調査資料（V1 優先）** | #17 |
| [../mvp/UI-DESIGN-V2.md](../mvp/UI-DESIGN-V2.md) | UI v2 基本設計合意（Phase 3 個別同期案含む） | 参考／一部将来構想 | **一部旧仕様・Phase 3 未実装含む** | #39 |
| [../mvp/UI-DESIGN-V2-DETAIL.md](../mvp/UI-DESIGN-V2-DETAIL.md) | UI v2 詳細設計候補（DD-01〜07・未検証座標含む） | 参考／一部将来構想 | **経緯資料（Phase 1/2 契約優先）** | #39 |
| [../mvp/UI-DESIGN-V2-MOCKUPS.md](../mvp/UI-DESIGN-V2-MOCKUPS.md) + `ui-v2-mockups/` | 640×480 静的 SVG モック（Phase 1/2/3 例） | 参考資料 | **静的参考モック（実描画ではない）** | #39 |
| [../mvp/UI-DESIGN-V2-PHASE2-MOCKUPS.md](../mvp/UI-DESIGN-V2-PHASE2-MOCKUPS.md) + `phase2-issue42.svg` | Phase 2 設計比較 SVG モック | 参考資料 | **静的参考モック（PR #43 実装済）** | #42, PR #43 |
| [sync-inventory.md](sync-inventory.md) | 2026-12-06 MVP 開発前実機棚卸し | 参考資料 | **歴史的調査資料（旧記録）** | 初期調査 |
| [../mvp/preview.html](../mvp/preview.html) | 初期 640×480 ブラウザ操作プレビュー | 参考資料 | **参考ツール（旧 UI ベース）** | 初期 MVP |

---

## 3. GitHub 保全ブランチの位置付け

GitHub リモートの保全ブランチ上の資料は、当時の調査・統合検証記録として保持されていますが、**現行仕様の正本ではありません**。現在の実装・契約は常に `main` を正本とします。

| ブランチ | 内容・用途 | 現在の扱い |
|---|---|---|
| `origin/main` | 現行製品コード・正本仕様・配布基準 | **正本** |
| `origin/verify/pr23-28-integrated` | PR #23〜#28 統合実機検証成果物（[INTEGRATED-VERIFICATION-REPORT.md](https://github.com/enikumaah1988/muos-rg35xxh-addons/blob/verify/pr23-28-integrated/cloud-sync/mvp/review-artifacts/INTEGRATED-VERIFICATION-REPORT.md)・実機スクリーンショット 38 枚等・シリアル除去済み履歴） | 過去検証証跡（再利用可・非正本） |
| `origin/consolidate/cloud-sync-draft` | 初期設計候補（`cloud-sync-design.md`, `local-bisync.md`, `sync-quality-review.md`）・試作ツール群 | 設計出所・歴史資料（実装は `mvp/` へ移行済み） |
| `origin/docs/gdrivesync-gemini-handover` / `origin/docs/stage3c-production-handover` / `origin/docs/gdrivesync-phase2-issue42` 等 | 各段階（第3段階C・Phase 2 等）の作業/レビュー経過 | 履歴保全（`main` 統合済みまたは役割終了） |

---

## 4. ドキュメント管理ルール

1. **正本の一元化・重複禁止**: 要件は [REQUIREMENTS.md](REQUIREMENTS.md)、構成と機構は [ARCHITECTURE.md](ARCHITECTURE.md)、UI/UX の適用範囲は [UI-UX.md](UI-UX.md) と各契約書に置き、他文書へ長文仕様をコピーしない。
2. **進捗・残課題の正本**: 個別課題の状態・優先度・背景は GitHub Issues（[enikumaah1988/muos-rg35xxh-addons/issues](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues)）を正本とし、文書側で重複管理しない。
3. **`HANDOVER.md` の役割**: 現在地（本番稼働 HEAD・最新 `main` HEAD）、既知の制約、開発再開手順・試験入口に集中させる。
4. **過去の承認・履歴の保全**: 過去のレビュー指摘、承認記録（DB/DD/D09/R01〜R14 等）、事故記録（UT-SM01）、旧バックアップ記録を削除しない。
5. **未承認構想と確定仕様の分離**: 未承認の将来構想（例：個別同期 Phase 3、異機種セーブ・ステート共有、config 同期、UI 簡素化構想）を実装済み・承認済みとして記述しない。
6. **配布用文書と開発文書の分離**: [../mvp/README.md](../mvp/README.md) は `build-zip.py` により実機へ配布される利用者向け最小マニュアルであり、開発仕様・試験記録・秘密情報を混在させない。
7. **設計変更時の追従**: 仕様・安全契約を変更する PR では、該当する技術契約書および索引関係をあわせて最小限更新する。
