# GDriveSync（ADD-01）完成ロードマップ

更新基準：2027-01-01（Andromeda 2606.0版 最終統合 PR #65・実機本番導入完了）。**安定運用・保守フェーズ**。対象：RG35XX H / muOS Andromeda 2606.0（Supernova 対応は独立した次期工程）。

## 1. 目的と管理方法

Google Drive を介して必要なゲーム資産を安全に手動双方向同期し、普段のゲーム利用を便利にする。将来的には異なる OS・ゲーム機間での資産共有も視野に入れるが、現行の検証対象は RG35XX H に限定される。100点とは、合意した利用範囲で必要な機能・操作性・性能・安全性が揃うことを指し、機能の無制限な追加や不具合ゼロの保証ではない。100点を個々のリリース条件にはしない。

- 本書は改善目標と優先順序の計画文書。開発文書全体の索引は [開発ドキュメント索引](../docs/README.md)、現在地・本番導入記録は [HANDOVER.md](HANDOVER.md)、現行要件・実装と本番設定の区別は [REQUIREMENTS.md](../docs/REQUIREMENTS.md)、UI 仕様体系は [UI-UX.md](../docs/UI-UX.md)、個別要件・進捗・受入条件は [GitHub Issues](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues) を参照する。Issue の状態を重複管理しない。
- 開発ルールは [ルート AGENTS.md](../../AGENTS.md) と [Cloud Sync AGENTS.md](../AGENTS.md) が優先する。利用者の指示に基づく小規模な改善を優先し、重大なデータ保全・セキュリティ問題は随時対応する。
- ロードマップの記載は着手・マージ・実機変更・本番同期の承認を意味しない。各段階の開始とリリースは既存の承認手順に従う。

## 2. 現在地（2027-01-01 Andromeda 2606.0版 開発完了・本番導入済み）

- **最終製品基準 HEAD**: `1c722388c0eac2e90ecefe175b809a49728a3c02`（[PR #65](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/65)、合格 HEAD `4a45e4d7a70c28c1fd427ec693a54e50b343944b`、Critical・Major 0、安全契約 12/12 合格維持）。UI v3（`4e3ed71` / PR #59）、機能改善第1弾（`b405b28` / PR #62、#61・#7 クローズ）、第2弾（`3ad1466` / PR #63）、同期高速化 Phase A-1 S4（`75f09c9` / PR #64）を経て最終 GUI 調整を統合し、RG35XX H 実機へ本番用最終 ZIP `GDriveSync-Andromeda-final-prod.zip`（SHA-256 `5f87666ed282682fab65807146e86b7109332adf3422f4daf6f42f39777edb63`）を導入・限定受入確認済み（2027-01-01 本番同期実績：更新あり `130.289` 秒／無変更 `102.250` 秒。最終 GUI 版では追加の本番同期未実施）。詳細は [HANDOVER.md](HANDOVER.md)。
- **旧実機本番基準（参考）**: `9647aea`（M04〜M06 完了記録）。
- **本番運用範囲・実確認状況**: 95 登録 / 29 有効（ROM 5・BIOS 1・Catalogue 15・Pickles 8・config 0）。最終導入事後照合で 18/18 SHA-256 一致・管理領域/ゲーム資産保全を確認。過去基準 24/94・28/94 は時点記録。固定仕様ではない。
- **実装と本番対応の区別**:
  - 既存の ROM、実証済み 4 コア Pickles セーブ/ステート、画像、説明、全対応機種検出（既定 OFF）、S1 無変更省略（PR #40）、UI v2 Phase 1/2（PR #41, #43）、同一アカウント認証取込・同期先変更・以前への復帰は**実装・統合済み**。
  - **BIOS（#30）**: PR #53 の `ac2a095` ソース統合、PR #55 v0.4 `system/` によりM04/M05/M06本番受入・導入・同期完了（既定OFF登録後ON）。#30 Completed。
  - **共通ストレージ構成 v0.4（#50）**: `system/`・`muos/catalogue/` へ本番移行完了、旧新同時書込み禁止・旧資産保全。ROM/Pickles tarは維持、config 0有効。#50 Completed、残要件は#46/#48/#49/#52へ移管。
  - **ゲーム個別設定 / 他 OS 領域**: エンジン基盤で v0.4 `config/<app>/<os>/` 保管パスを受理可能。`thumbnails/`, `playlists/`, `screenshots/`, `cheats/`, `muos/theme/`, `muos/config/` は同期非対象維持。
  - **異機種間互換性・データ共有**: PCE Fast同一ROMのWindows↔muOS生セーブ往復は限定実証済み。他コア・別端末・Androidのセーブ/ステート相互運用は**未認定**（CMF Phone 2 Pro は技術検証端末として扱い、互換性実証完了まで本番 Drive 書込み禁止）。

従来の暫定評価点は主観的な目安であり、実測達成率としては用いない。以降は下記の軸ごとに未確認・一部達成・達成を証拠に基づいて判断し、点数を先に割り振らない。

## 3. 保守改善の評価軸（追加開発の必須条件ではない）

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

以下は過去の改善単位と現在のバックログ。完了済み成果を維持し、今後は実需要と個別承認がある場合のみ実施。進捗・実装済み判定は Issue / PR / HANDOVER.md に従う。

| 改善単位 | 対応内容・関連Issue | 完了条件 |
|---|---|---|
| 第1弾：基本UI | [#31](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/31) 文言・ヘッダー・位置表示、[#32](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/32) 設定十字キー、[#33](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/33) 反映待ち表示 | **PR #38 統合済み・`7466b9e` 本番反映済み**（#31/#32/#33 Completed） |
| 第2弾 S1＋UI v2 Phase 1/2 | [#36](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/36) S1 変更なし省略、[#39](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/39) ホーム刷新、[#42](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/42) 結果/履歴/UX-07 | **S1 (PR #40)・UI v2 Phase 1 (PR #41)・Phase 2 (PR #43) 統合・本番導入済み、#39/#42 クローズ済み**。S2〜S4は需要時に検討、非阻害 Minor は [#44](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/44) へ移管 |
| 第3弾：接続管理 | [#34](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/34) 接続情報・変更導線、[#7](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/7) エラー案内、[#61](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/61) Drive ファイル一覧 | **#34 (PR #59)・#7 / #61 (PR #62) すべて統合済み・クローズ（実機未導入・実機機会確認/非阻害 Minor は #44 集約）** |
| 第4弾：同期対象 | [#30](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/30) BIOS、[#35](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/35) 対象UI、[#8](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/8) 拡張子、ゲーム個別設定（Issue候補） | **BIOS 完了（M06）・#35 UI v3 PR #59 統合済み・クローズ（実機未導入）**。追加拡張子/設定資産は必要時に別承認。新規範囲は既定 OFF |
| 第5弾：UI v3 同期可視化・保守・復旧 | [#58](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/58) UI v3（同期フォルダ可視化等）、[#44](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/44) 非阻害 Minor、一致確認・別アカウント・R08 | **#58 (PR #59)・#44 GUI調整 (PR #63, PR #65) すべて統合・本番導入・実機受入完了**（非阻害 Minor 保守のため #44 Open 維持、#47 Not planned クローズ）。別アカウント・保存先管理・R08 等は需要時に別承認 |
| 第6弾：完成・横展開確認 | 日常利用評価、同期先変更/復帰の実データ確認、異機種間互換検証・Pickles 方式評価・Supernova 対応 | 未実施（#46/#48/#49/#52 として Open 維持）。RG35XX H Andromeda 2606.0 以外の実地検証・Supernova 対応は独立した次期工程として扱う |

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

S1 の無変更範囲 bisync 省略に加え、S4（同一同期実行内の `bisync --help` 確認 1 回化）を PR #64 (`main` `75f09c9`) で統合済み（空き容量チェックは毎回実施維持、本番導入未実施）。S3（Google Drive Changes API 最小安全ゲート）は隔離模擬技術検証 20/20 合格のうえ製品実装保留、S2-safe も保留とし、いずれも [#36](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/36)（Open 維持）で管理する。mtime/サイズのみで内容の一致を断定しない。速度目標は実測後に合意し、70%削減等を保証しない。

## 6. 横断的な保守課題

- [#16](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/16) 専用アイコンの MONO テーマ実機確認（RETRO 選択時/アプリ内は本番反映・確認済み）、[RETRO #17](https://github.com/enikumaah1988/muos-rg35xxh-retro-theme/issues/17) は別管理。
- [#22](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/22) アプリ重複表示は再現待ち。
- Device Studio の `state_unknown` / `UT-SM01` 恒久対策および効率化は `muos-rg35xxh-toolkit` 側で分離管理。PC 側 SDL2 実描画試験環境（WSL2 + `pc_render_check.py`）は構築済み。
- 本番実データ同期は過去Phase2（24範囲）に加え、M06 v0.4（29範囲）完了の開発担当報告あり。同一アカウント内の同期先変更・復帰および多機種間の直接互換性確認は未確認事項として残す。

## 7. 対象外と更新ルール

常駐デーモン、自動バックグラウンド同期、自動Wi-Fi制御、リアルタイム端末間同期、複数クラウド対応、OS・テーマ全体の同期は今回の完成範囲外。ゲーム実行中同期は禁止。OS更新、カーネル・フロントエンドC、テーマ本体は別管理。

軽量・シンプル・安全を維持する。2027年1月1日をもって Andromeda 2606.0 版（UI v3・機能改善第1弾・第2弾・S4・PR #65）の開発完了・本番導入を完了し、**安定運用・保守フェーズ**へ移行した。新規機能開発・フルリファクタリング・追加品質改善は行わず、重大なデータ消失・破損・機密漏えいのみ随時対応する。#58/#34/#35 (PR #59)・#61/#7 (PR #62)・#44 (PR #63, PR #65)・#36 S1/S4 (PR #40, PR #64) は統合・本番導入済み（#44 は非阻害保守のため Open 維持、#36 は S3/S2-safe 保留のため Open 維持）。#47 は Not planned クローズ、#8/#16/#22 は保守・需要/再現待ち、#46/#48/#49/#52 は異機種間共通化次期候補。Supernova 対応は独立した次期工程とする。旧資産・同期状態・バックアップは保全し、本番同期後の旧 `baseline.json`・`state/` 無条件復元は禁止。
