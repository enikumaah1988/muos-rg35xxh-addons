# GDriveSync（ADD-01）要件定義

本書は v0.4 本番導入基準 `9647aea`（PR #55 統合 main `091c73d`、2026-12-24 M06 完了の開発担当報告）を現行とし、旧 Phase 2 本番 `7466b9e`（12-18）、BIOS 実機未受入時のソース `ac2a095`（12-23）を過去基準として区別する。

---

## 1. 開発目的と適用対象

- **現行目的**: 公式 Google Drive クライアントが存在しない Linux 搭載携帯ゲーム機（対象：**RG35XX H / muOS Andromeda 2606.0**）において、ゲーム関連資産（ROM・BIOS・セーブ・ステート・画像・説明）を PC や複数媒体に依存せず、端末単体から安全に**手動双方向同期**できるようにする。
- **将来的な目標（現状との区別）**: 将来的には異なる OS・異なるゲーム機間でもゲーム資産を共有できる環境を目指すが、PCE Fast の限定的な Windows↔muOS 生セーブ往復互換の報告はあるが、**他端末・他 OS 全般の互換性は未確定**（[ARCHITECTURE.md](ARCHITECTURE.md#6-pickles-方式と異機種間互換性の制約) 参照）。

---

## 2. 機能要件と実装・検証状況

エンジン能力・製品実装・本番設定・実機検証を混同せず区分します。

| 機能領域 | 要件概要 | エンジン/実装状況（`main`） | 本番設定・実機確認状況（12-24 M06 報告基準） |
|---|---|---|---|
| **ROM 同期** | 対応機種の ROM を双方向同期 | 実装済み（`drive_sync.py`, `muos_catalog.py`）。muOS メタデータから全対応機種を検出（未検証範囲は既定 OFF） | 5 機種（GBA / PCE / SFC / PS1 / FC）で有効・本番同期確認報告あり。他範囲は個別検証・設定に従う |
| **ゲーム内セーブ同期** | SRAM/セーブデータの保全付き双方向同期 | 実装済み（`pickles_bundle.py`, `pickles_apply.py`）。ただし安全照合可能な実証済み 4 コア（`mgba`, `mednafen_pce`, `mednafen_pce_fast`, `snes9x`）のみ有効化許可、共有コア競合時は安全停止 | 本番設定で有効（4 コア・各ゲーム内セーブ範囲）・本番同期確認済み。4 コア以外は未検証のため非対応表示 |
| **ステート同期** | 中断セーブ（ステート）の双方向同期 | 実装済み（同上・実証済み 4 コアのみ）。本体側 RetroArch 直接配置は未検証コアでは非許可 | 本番設定で有効・本番同期確認済み。別コア・別ビルド間互換性は保証しない |
| **ゲーム画像同期** | Catalogue 画像（box/preview）の同期 | 実装済み（`artwork` カテゴリ：v0.4 `muos/catalogue/<system>/{box,preview}` ＋旧 `artwork/muos/` 互換保持） | 旧範囲は12-18運用記録、M06で新 `muos/catalogue/` 画像10範囲の本番移行完了 |
| **ゲーム説明同期** | Catalogue 説明文（text）の同期 | 実装済み（`metadata` カテゴリ：v0.4 `muos/catalogue/<system>/text` ＋旧 `metadata/muos/` 互換保持） | 旧範囲は12-18運用記録、M06で新 `muos/catalogue/` 説明5範囲の本番移行完了 |
| **同期対象選択** | 機種×種別マトリクス・一括 ON/OFF・詳細確認 | 実装済み（`drive_gui.py` マトリクス UI・複数コア内訳・`共有コア競合` 検証）。新規・未検証範囲は既定 OFF、同期中の設定変更禁止 | 過去記録：12-18 は24/94、12-23 AR-12Aは28/94。M06報告は **29/95 有効**（ROM 5、BIOS 1、Catalogue 15、Pickles 8、config 0）。固定仕様ではない。設定 UI 簡素化（[#35](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/35)）は Open |
| **認証管理** | `rclone` OAuth 設定の安全取り込み・解除・接続確認 | 実装済み（`account_settings.py`）。隔離検証・`0o600` 保護・同一アカウント/同期先検証・起動時一時領域回収。別アカウント切替は対象外 | 実機にて認証設定済み（`0o600`）・設定継承・実同期確認済み |
| **同期先管理** | 同一アカウント内マイドライブ参照・変更・以前の同期先への復帰 | 実装済み（`drive_browser.py`, `destination_settings.py`）。3 者一致照合・Pickles 実データ整合確認・`profile.json` 原子的置換・自動 `--resync` 禁止 | PC・実 rclone 回帰試験済み（実機本番では同期先変更/復帰自体は運用未実施） |
| **同期結果・履歴** | 実行中状況・結果 8 分類・直近 2 回履歴・原因詳細・技術詳細・UX-07 警告制御 | 実装済み（Phase 1/2：`home_status.py`, `drive_gui.py`）。正常同期中 `pending.json` 警告の厳格 7 条件抑制（`R09`）・過去/現在文脈分離 | AP-10 隔離実機受入・AP-12 本番導入・利用者実環境 5 項目すべて確認済み |
| **障害時の保全・復旧** | 初回衝突停止・競合両版保全・削除/上書き退避・容量上限・Pickles 手動反映・確認 | 実装済み（`drive_sync.py`, `pickles_apply.py`）。ゲーム実行中停止（`guard()`）、`.gds-conflictN` 保全、`backups/` 退避、受信版の手動照合反映 | 共有コア競合停止（2026-12-17 02:48 実機発生記録あり）および AP-10 ローカル隔離保全試験済み |
| **BIOS 同期** | 端末間 BIOS 共有（共通 1 範囲） | [PR #53](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/53)（`ac2a095`）main 統合済み、v0.4 改修で `system/` 単独パスへ対応（`bindmap` + `/run/muos/storage/bios` `samefile`・4 時点再照合・既定 OFF・17 範囲テンプレート互換維持） | **M04実機受入・M05導入・M06本番同期完了**（既定OFFで登録後、承認によりON。159ファイル同期・S1再同期の開発担当報告）。[#30](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/30) Completed（12-24） |
| **ゲーム個別設定・テンプレート** | RetroArch / OS 別設定資産管理 | `drive_sync.py` で v0.4 `config/<app>/<os>/`（旧 `configs/` 互換）を受理可能（`#48` 認定完了まで有効化/同期実行を抑止・併用禁止、`retroarch.cfg`/`retroarch-keychain.cfg`/認証ファイル除外維持） | **既定プロファイル未登録・実行無効・本番未適用**（[#48](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/48) 手順・認定対象） |

---

## 3. 非機能要件（設計・運用原則）

[ルート AGENTS.md](../../AGENTS.md) および承認済み設計書（[UI-DESIGN-V1.md](../mvp/UI-DESIGN-V1.md), [UI-DESIGN-V2-PHASE2-ISSUE42.md](../mvp/UI-DESIGN-V2-PHASE2-ISSUE42.md)）に基づく不変条件です。

1. **軽量・シンプル・安全の優先**: 過剰な抽象化・不要なバックグラウンド機能・独自プロトコルを作らず、OS 標準・`rclone`・既存構成を再利用する。安全性（誤上書き・サイレント消失防止）を利便性より常に優先する。
2. **UI・表示制約**: `640×480` 固定解像度、非タッチ、日本語表示（`Noto Sans JP Regular / Medium`）、物理ボタン操作（十字キー・`A`・`B`・`X`）。
3. **常駐処理なし・完全手動操作**: 常駐デーモン、バックグラウンド自動同期、自動 Wi-Fi 制御、ゲーム実行中の同期、自動 `--resync`、確認なしの自動上書きを禁止する。
4. **データ保全と機密保護**: 認証情報（トークン・クライアント秘密鍵）・実 ROM/BIOS/セーブデータ・実機ログを GitHub や配布 ZIP へ出力・保存しない。管理領域 `0o700`・認証ファイル `0o600` を維持する。
5. **電源制御の禁止**: アプリおよび自動化ツールから実機の再起動・シャットダウン・フロントエンド全体再起動を行わない（[ルート AGENTS.md](../../AGENTS.md#実機の電源操作再起動禁止)）。
6. **保守容易性**: 変更影響に応じた試験・独立レビューを実施し、通常利用に支障のない非阻害 Minor は Issue へ蓄積してまとめて扱う。

---

## 4. 対象外・将来構想・未承認構想

以下は**現時点の確定仕様や実装範囲には含まれない**項目です（個別の設計・承認後に検討）。

- **未実装の段階拡張（[ROADMAP.md](../mvp/ROADMAP.md)）**: 第 3 段階 D（別 Google アカウント切替）、第 4 段階（保存先移動管理）、第 5 段階（追加機種検証・自動拡張）、S2 以降のキャッシュ・Google Drive Changes API 最適化（[#36](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/36)）。
- **UI v2 Phase 3 以降（未承認/未実装）**: 個別同期（1 機種・複数種別指定、[UI-DESIGN-V2.md](../mvp/UI-DESIGN-V2.md) `DB-09` / `DD-02`）、設定・同期対象 UI 見直し（[#34](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/34), [#35](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/35)）、反映確認刷新（`DD-R04`）。
- **利用者から提示されている将来の UI 簡素化構想**: 現状のカード・情報階層・操作導線をさらに簡素化するアイデアは**未承認の改善構想**として記録し、別途利用者承認・設計レビューなしに実装しない。
- **共通ストレージ**: [承認済み論理構成](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/50#issuecomment-7977146666)（機種別通常セーブ、設定アプリ→OS、ステートは当面現行維持）は将来の設計基準。v0.4論理構成の本番移行は完了、将来のセーブ/ステート方式採否・互換認定・共通化移行は未完了（[#46](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/46)・[#49](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/49)・[#52](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/52)）。
- **対象外**: OS/カーネル/フロントエンド C 改修、テーマ本体の恒常改修、リアルタイム同期、複数クラウドサービス対応、Device Studio 自体の機能改修（`muos-rg35xxh-toolkit` 側で別管理）。
