# GDriveSync（ADD-01）完成ロードマップ

更新基準：2026-12-18（UI v2 Phase 2 本番導入・AP-13 完了後）。保守改善フェーズ。対象：RG35XX H / muOS Andromeda 2606.0。

## 1. 目的と管理方法

Google Drive を介して必要なゲーム資産を安全に手動双方向同期し、普段のゲーム利用を便利にする。将来的には異なる OS・ゲーム機間での資産共有も視野に入れるが、現行の検証対象は RG35XX H に限定される。100点とは、合意した利用範囲で必要な機能・操作性・性能・安全性が揃うことを指し、機能の無制限な追加や不具合ゼロの保証ではない。100点を個々のリリース条件にはしない。

- 本書は改善目標と優先順序の計画文書。開発文書全体の索引は [開発ドキュメント索引](../docs/README.md)、現在地・本番導入記録は [HANDOVER.md](HANDOVER.md)、現行要件・実装と本番設定の区別は [REQUIREMENTS.md](../docs/REQUIREMENTS.md)、UI 仕様体系は [UI-UX.md](../docs/UI-UX.md)、個別要件・進捗・受入条件は [GitHub Issues](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues) を参照する。Issue の状態を重複管理しない。
- 開発ルールは [ルート AGENTS.md](../../AGENTS.md) と [Cloud Sync AGENTS.md](../AGENTS.md) が優先する。利用者の指示に基づく小規模な改善を優先し、重大なデータ保全・セキュリティ問題は随時対応する。
- ロードマップの記載は着手・マージ・実機変更・本番同期の承認を意味しない。各段階の開始とリリースは既存の承認手順に従う。

## 2. 現在地（2026-12-18 Phase 2 完了時点）

- **実機本番稼働中の製品 HEAD**: `7466b9e0287f9df9c5a39070db502f88f2b5f36e`（PR #43 マージ / UI v2 Phase 2 統合版、製品コードは AP-10 実機受入合格 HEAD `92190903528a0b16637a44d156ffeaa092b2fc3b` と一致）。文書整理後の最新 `main` との差異は文書のみであり、製品ファイルの変更はない。詳細は [HANDOVER.md](HANDOVER.md) を参照。
- **本番運用範囲・実確認状況**: 現行 RG35XX H 本番環境は全 94 検出範囲中 **24 範囲有効**（GBA / PCE / SFC / FC）。UI v2 Phase 2 本番導入（AP-12）および利用者による実環境手動同期 5 項目（`pending.json` 不要警告なし・結果/履歴表示・長文/技術詳細確認・正常同期完了・設定維持）の確認を完了し、[#42](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/42) を Completed クローズした。
- **実装と本番対応の区別**:
  - 既存の ROM、実証済み 4 コア Pickles セーブ/ステート、画像、説明、全対応機種検出（既定 OFF）、S1 無変更省略（PR #40）、UI v2 Phase 1/2（PR #41, #43）、同一アカウント認証取込・同期先変更・以前への復帰は**実装・統合済み**。
  - **BIOS（[#30](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/30)）**: PR #53 にて `main`（`ac2a095`）へソース統合済み（共通 1 範囲・既定 OFF・`bindmap`/`samefile`/4 時点再照合）。**実機受入・本番導入は未実施**。
  - **共通ストレージ構成 v0.4（[#46](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/46) / [#48](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/48) / [#50](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/50)）**: RetroArch 準拠上位パス（`system/`, `muos/catalogue/`, `config/`）への対応改修・旧新同時書込み防止・PC 隔離試験をブランチ `feat/gdrivesync-storage-v04` で実施（**実 Drive 整備・データ移行・Pickles `saves`/`states` 共通化・実機導入は未実施・別途承認待ち**）。
  - **ゲーム個別設定 / 他 OS 領域**: エンジン基盤で v0.4 `config/<app>/<os>/` 保管パスを受理可能。`thumbnails/`, `playlists/`, `screenshots/`, `cheats/`, `muos/theme/`, `muos/config/` は同期非対象維持。
  - **異機種間互換性・データ共有**: RG35XX H 以外の別端末・別 OS での実データ互換性認定は**未実施**（CMF Phone 2 Pro は技術検証端末として扱い、互換性実証完了まで本番 Drive 書込み禁止）。

従来の暫定評価点は主観的な目安であり、実測達成率としては用いない。以降は下記の軸ごとに未確認・一部達成・達成を証拠に基づいて判断し、点数を先に割り振らない。

## 3. 100点の完成条件

| 評価軸 | 完成条件 |
|---|---|
| 基本同期 | 必要な範囲を手動双方向同期でき、初回・再同期・日常利用の結果を確認できる |
| 安全性 | 競合・削除・中断・状態破損で誤上書きせず、安全停止・保全・復旧ができる。既存の排他・端点照合・Pickles反映保護を維持 |
| 同期性能 | 両端の変更を見逃さず、無変更範囲の不要な処理を削減。無変更時・少数セーブ更新時を実測し、利用者と合意した時間目標を達成 |
| 同期対象 | ROM、BIOS、ゲーム内セーブ、ステート、画像、説明、ゲーム個別設定の必要な対応範囲を明確化し、対象別に検証。未対応・未検証は明示 |
| UI・UX | 640×480と物理十字キーで主要操作が直感的。表示・入力・エラー・反映待ちの意味が分かる |
| 接続・設定 | 認証、同期先、保存先、必要な別アカウント切替を安全に管理できる。操作範囲は設計時に確定 |
| 障害・復旧 | 原因と次の操作が分かり、保全済みデータから安全に復旧できる。未解決競合や不一致時の手順を整備 |
| 保守性 | 変更範囲に応じた試験、独立レビュー、導入・復元手順を再利用できる。既知制約と未検証事項が明確 |

## 4. 改善順序

以下は現時点の計画。第1弾は利用者から開始指示あり。以降は個別承認。進捗・実装済み判定は Issue / PR / HANDOVER.md に従う。

| 改善単位 | 対応内容・関連Issue | 完了条件 |
|---|---|---|
| 第1弾：基本UI | [#31](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/31) 文言・ヘッダー・位置表示、[#32](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/32) 設定十字キー、[#33](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/33) 反映待ち表示 | **PR #38 統合済み・`7466b9e` 本番反映済み**（Issue 管理状態は別途確認） |
| 第2弾 S1＋UI v2 Phase 1/2 | [#36](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/36) S1 変更なし省略、[#39](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/39) ホーム刷新、[#42](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/42) 結果/履歴/UX-07 | **S1 (PR #40)・UI v2 Phase 1 (PR #41)・Phase 2 (PR #43) 統合・本番導入済み、#42 クローズ済み**。S2（キャッシュ/Changes API）は未着手、非阻害 Minor 3 件は [#44](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/44) へ移管 |
| 第3弾：接続管理 | [#34](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/34) 接続情報・変更導線、[#7](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/7) エラー案内 | 未着手。確認・変更・診断の区別、秘密情報非表示、端点安全制御維持 |
| 第4弾：同期対象 | [#30](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/30) BIOS、[#35](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/35) 対象UI、[#8](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/8) 拡張子、ゲーム個別設定（Issue候補） | 未着手。共通・機種別範囲の整合、実参照先検証。新規範囲は既定 OFF |
| 第5弾：復旧・拡張性 | 不一致時手動復旧、別アカウント、保存先管理、R08、[#44](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/44) 非阻害 Minor、UI 個別同期（Phase 3 案）/ **将来の UI 簡素化構想（未承認）** | 未着手・構想段階。利用者と必要範囲を確定し、承認・設計レビュー後に実施 |
| 第6弾：完成・横展開確認 | 日常利用評価、同期先変更/復帰の実データ確認、異機種間互換検証・Pickles 方式評価 | 未実施。RG35XX H 以外の実地検証は未実施であり別検討課題として扱う |

旧来の「第3段階D」「第4段階」「第5段階」は既存設計の名称。本書の「第N弾」は保守改善の実行順序であり、旧設計の番号を置換しない。

## 5. 同期条件と性能改善

rclone bisync の差分転送と、アプリによる同期前後の走査・ハッシュ・安全照合を区別する。詳細要件は #36 に委ねる。

| 条件 | 方針 |
|---|---|
| 初回 | 既存の完全照合と初回安全制御 |
| 端末側のみ・Drive側のみ・両側に変更 | 双方向差分同期・競合判定。削除も変更として検出し退避 |
| 両端とも前回確定状態と一致 | 端点・状態・マーカー・競合・保留等の安全条件を満たす範囲のみ不要な同期処理を省略 |
| 変更の有無が不明 | 安全な完全照合または停止。変更なしと断定しない |
| 接続先変更・異常終了・状態不整合 | 既存の完全照合、安全停止、復旧手順を維持。自動resyncは禁止 |
| 未反映セーブあり | 既存の反映待ち保護を維持 |

最初に現行の処理別時間を測り、既存一覧とbaselineの比較を利用した無変更範囲のbisync省略を検討する。ファイル情報・ハッシュキャッシュ、Drive Changes API、rclone起動回数・重複照合の最適化は実測を踏まえ段階的に判断する。mtime/サイズのみで内容の一致を断定しない。速度目標は実測後に合意し、70%削減等を保証しない。

## 6. 横断的な保守課題

- [#16](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/16) 専用アイコンの MONO テーマ実機確認（RETRO 選択時/アプリ内は本番反映・確認済み）、[RETRO #17](https://github.com/enikumaah1988/muos-rg35xxh-retro-theme/issues/17) は別管理。
- [#22](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/22) アプリ重複表示は再現待ち。
- Device Studio の `state_unknown` / `UT-SM01` 恒久対策および効率化は `muos-rg35xxh-toolkit` 側で分離管理。PC 側 SDL2 実描画試験環境（WSL2 + `pc_render_check.py`）は構築済み。
- 本番実データ同期は UI v2 Phase 2（24 範囲）にて利用者の実環境確認を完了済み。同一アカウント内の同期先変更・復帰および多機種間の直接互換性確認は未確認事項として残す。

## 7. 対象外と更新ルール

常駐デーモン、自動バックグラウンド同期、自動Wi-Fi制御、リアルタイム端末間同期、複数クラウド対応、OS・テーマ全体の同期は今回の完成範囲外。ゲーム実行中同期は禁止。OS更新、カーネル・フロントエンドC、テーマ本体は別管理。

軽量・シンプル・安全を維持する。日常利用の要望はIssueへ登録し、必要なときだけ本書の完成条件・順序・範囲を更新する。各弾の実装完了と本番導入・利用確認を区別し、未確認を達成扱いしない。文書更新のためだけの大規模な再調査や試験は不要。
