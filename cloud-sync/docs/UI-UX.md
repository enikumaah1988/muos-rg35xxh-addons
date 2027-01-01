# GDriveSync（ADD-01）UI・UX 設計体系

本書は UI v1・UI v2 Phase 1・UI v2 Phase 2 に関する設計文書・技術契約・モックアップの適用関係を整理し、現行本番 UI（v0.4 `9647aea`、旧 Phase 2 `7466b9e` を継承）の正本と未採用/旧仕様を明確に区分します。今回、新規の UI 再設計や実装修正は行っていません。


> **UI v3・Andromeda 最終版（2027-01-01 開発完了・実機本番導入済み）**: [#58](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/58) / [PR #59](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/59)（`main` `4e3ed71`）で UI v3 基盤、[#61](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/61)・[#7](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/7) / [PR #62](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/62)（`main` `b405b28`）で Drive ファイル一覧参照・接続エラー 6 分類案内、[#44](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/44) / [PR #63](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/63)（`main` `3ad1466`）で表示・閲覧専用・種別表現整理を統合し、最終 GUI 調整 [PR #65](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/65)（製品基準 `main` `1c722388c0eac2e90ecefe175b809a49728a3c02` / 合格 HEAD `4a45e4d7a70c28c1fd427ec693a54e50b343944b`、Critical・Major 0）にてファイルブラウザ初期同期先表示・取得不能明示・単一ページ番号省略・操作案内切替（`A 開く`/`A 詳細`）・現在の同期先への不要な同期先設定操作非表示・旧説明文「（フォルダのみ表示）」解消・結果画面 `result-v2` の重複枠/2段チップ重なり解消を実施しました。RG35XX H 実機での限定受入確認（専用アイコン・ホーム継承・結果/履歴・ファイルブラウザ実通信参照・通常終了・事後整合）を完了しており、非阻害 Minor 事項のみ引き続き [#44](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/44) で管理します（Supernova 対応は独立した次期工程）。設計記録：[UI-DESIGN-V3.md](UI-DESIGN-V3.md) / [UX-04 詳細設計](UI-V3-UX04-DETAIL.md) / [UX-06 実装計画](UI-V3-UX06-IMPLEMENTATION-PLAN.md)。

---

## 1. 確定仕様と旧仕様・未承認構想の区分

下位文書の記述と相違がある場合は、常に**最新の確定正本**を優先します。

| 対象領域 | 現行の確定正本（適用中） | 置換済み・参考資料・未承認構想（非正本） |
|---|---|---|
| **共通レイアウト・配色・フォント・マトリクス・設定 2×2・専用アイコン** | [UI-DESIGN-V1.md](../mvp/UI-DESIGN-V1.md)（UI-01〜08）＋ [ISSUE-16-ICON-SPEC.md](../mvp/ISSUE-16-ICON-SPEC.md) | [ISSUE-17-UI-DESIGN.md](../mvp/ISSUE-17-UI-DESIGN.md)（調査記録・旧画面構成）、[preview.html](../mvp/preview.html) |
| **UI v2 ホーム画面（状態合成・優先決定表・安定 ID・Phase 1 描画/排他）** | [UI-DESIGN-V2-PHASE1-REVIEW.md](../mvp/UI-DESIGN-V2-PHASE1-REVIEW.md) ＋ [UI-V2-PHASE1-TECH-CONTRACT.md](../mvp/UI-V2-PHASE1-TECH-CONTRACT.md) | [UI-DESIGN-V2.md](../mvp/UI-DESIGN-V2.md) / [UI-DESIGN-V2-DETAIL.md](../mvp/UI-DESIGN-V2-DETAIL.md) の旧座標・旧遷移候補 |
| **同期結果 8 分類・`counts` 集計契約** | [SYNC-RESULT-CONTRACT.md](../mvp/SYNC-RESULT-CONTRACT.md) | 旧設計モック内の仮集計表現 |
| **UI v2 結果・履歴・原因/技術詳細・確認/進捗・UX-07（Phase 2）** | [UI-DESIGN-V2-PHASE2-ISSUE42.md](../mvp/UI-DESIGN-V2-PHASE2-ISSUE42.md) ＋ [UI-V2-PHASE2-TECH-CONTRACT.md](../mvp/UI-V2-PHASE2-TECH-CONTRACT.md) | [UI-DESIGN-V2-PHASE2-MOCKUPS.md](../mvp/UI-DESIGN-V2-PHASE2-MOCKUPS.md)（静的参考モック、`phase2-issue42.svg`） |
| **未実装・未承認の拡張構想** | — | **Phase 3 個別同期**（[UI-DESIGN-V2.md](../mvp/UI-DESIGN-V2.md) `DB-09` / [UI-DESIGN-V2-DETAIL.md](../mvp/UI-DESIGN-V2-DETAIL.md) `DD-02` / `home-phase3-pending.svg` / `individual.svg`）、`DD-R01〜07` 未実装部、**利用者から提示されている将来の UI 簡素化構想**（[#34](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/34), [#35](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/35) 等とあわせ未承認構想として管理） |

---

## 2. 現行画面一覧と画面遷移（`drive_gui.py`）

`drive_gui.py` に実装されている主要画面（全 33 ページ ID + `result-previous`）と遷移構造です。

```mermaid
flowchart TD
    Home["home (メニュー / 試験用メニュー)"] -->|A 同期開始| Confirm["confirm (同期確認)"]
    Confirm --> ConfirmTargets["confirm-targets (有効対象確認)"]
    Confirm -->|A 同期開始| Progress["sync-progress (同期状況)"]
    Home -->|同期中A| Progress
    Home -->|禁止時| Blocked["blocked-sync (停止案内)"]
    Home -->|案内 / 記録確認| StatusDetail["status-detail (状態確認)"]
    Progress --> ResultDetail["result-detail (範囲詳細)"]
    Progress -->|完了後自動| Result["result (同期結果)"]

    Home -->|A 同期履歴| Result
    Result --> ResultScopes["result-scopes (範囲別結果)"] --> ResultDetail
    Result --> History["history (同期履歴一覧)"] -->|A 過去結果| Result
    Result --> ReasonDetail["reason-detail (原因詳細)"] --> TechDetail["tech-detail (技術詳細)"]
    ReasonDetail -->|状態確認| StatusDetail

    Home -->|A 反映待ち| Receive["receive (受信データ一覧)"] --> ApplyConfirm["apply-confirm (反映確認)"] --> ApplyResult["apply-result (反映結果)"]
    Home -->|A データ選択| Scopes["scopes (機種×種別マトリクス)"]
    Scopes --> ScopeAll["scope-all-types"] --> ScopeBulk["scope-bulk-confirm"]
    Scopes --> ScopeActive["scope-active"] --> ScopePath["scope-path"]
    Scopes --> ScopeTypes["scope-types"] --> ScopeItems["scope-items"]
    ScopeTypes --> ScopeDetails["scope-details"] --> ScopePath

    Home -->|A 設定| Prefs["prefs (設定 2x2)"]
    Prefs -->|X| AppInfo["app-info (アプリ情報)"]
    Prefs --> Account["account (Google Drive)"] --> Connection["connection (接続/OAuth)"]
    Account --> AuthImport["auth-import-confirm"]
    Account --> AuthDisc["auth-disconnect-confirm"]
    Prefs --> Storage["storage (ストレージ容量)"]
    Prefs --> FolderBrowser["folder-browser (マイドライブ参照)"] --> FolderDetails["folder-details"] --> DestPreview["destination-preview"]
```

---

### 共通 BIOS の追加（#53/#55 本番導入済み）

`scopes` の共通グループ、`scope-types` の BIOS ON/OFF、種別一括設定、ホームの BIOS 有効時表示を追加。共通範囲は機種数に含めず、有効範囲数には含める。初期値 OFF、同期中の設定・同期先変更禁止は維持。PC隔離・独立レビュー済み。M04/M05の開発担当実機報告で共通OFF表示・設定/対応付け・フォーカス/通常終了を確認。M06で共通BIOS有効化し29/95有効（機種数には加算しない）。M04のSFC個別対応付け詳細は手動遷移未実施、PC/隔離試験補完。独立実描画（V04-m02）は未実施。共通項目の表現改善（BIOS-m01）は非阻害 Minor として [#44](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/44) へ移管。

---

## 3. 640×480 共通レイアウト・操作・状態表示契約

### 共通レイアウト・視覚制約（[ui_theme.py](../mvp/ui_theme.py)）
- **画面・フォント**: `640×480` 固定、SDL2 / `SDL2_ttf`、`Noto Sans JP Regular (400)` / `Medium (500)`（実測文字幅ベースの省略・折返し、`TTF_RenderUTF8_Blended`）。
- **カラーパレット**: ダークテーマ固定（背景 `#101114` / パネル `#1B1D22` / 境界 `#30343B` / 主文字 `#F4F4F5` / 補助 `#A1A1AA` / 正常・選択 `#34D399` / 選択枠背景 `#14382E` / 警告 `#FBBF24` / 異常 `#F87171`）。色のみで意味を伝えず記号・文言を併用。
- **ヘッダー・フッター**: 全画面共通ヘッダー（専用アイコン + `GoogleDriveSync` + 試験版時 `[試験]` 枠 + `Wi-Fi / 電池 / 時刻`）と、現在操作可能なキーのみを示すフッター。情報カード・説明行はフォーカス対象外。

### 状態表示・操作・安全表示契約（Phase 1・Phase 2）
- **非同期実行結果の共通判定 (`R11` / `resolve_execution_result`)**: 全画面が同じ優先順位 `1..9`（同期中 → 結果確認中 → 結果未確認 → 異常終了 → 停止/失敗 → 反映待ち → 変更なし → 同期完了 → 履歴なし/未記録）を共有。終了イベントのみを成功扱いにせず、書込障害・`run_id` / `destination_id` 不一致時は「結果未確認」へ倒す。
- **UX-07 警告抑制 (`R09` / `verify_owned_active_pending`)**: 正常同期中の `pending.json` による `P_PENDING_INCOMPLETE` 警告のみを、メモリ内ライフサイクル＋`O_NOFOLLOW` 単一 FD 上の 4 要素 `(st_ino, st_size, st_mtime_ns, st_dev)` 照合など 7 条件すべて成立時のみ抑制する。別 inode 置換・同一 inode 改変・残存ファイル・外部ロック時は警告を維持。`sync_access` / `apply_access` の安全停止は変更しない。
- **物理ボタン・フォーカス復帰 (`M05` / `arm_release`)**: 十字キーで移動、`A` 決定、`B` 戻る（ホームでは通常終了、同期中は終了抑止）、`X` 詳細（対応画面のみ）。画面遷移・動的ボタン変化時は `arm_release("accept")` で押下持越しを禁止し、安定 ID（`scroll_btn_id` / `home.primary` 等）でフォーカス復帰する。長文画面は実測折返し行単位のスクロールに対応。
- **現在状態と過去結果の分離 (`M06` / `R07` / `R08`)**: 履歴から開いた結果（`context="past"`）は読取専用とし、現在の `pending.json`・`確認・反映操作` を出さない。「反映待ち」は `pending_apply` 保護中、「`反映済`」（`R04`）は `pickles-last-apply.json`＋実ディレクトリ照合完了後のみ表示。
- **専用アイコン（UI-08）**: アプリ同梱 `glyph/`（`gdrivesync.png` 100×100 RGBA PNG / `gdrivesync.svg` / `gdrivesync-color.svg`）＋ `# ICON: gdrivesync`。RETRO 非選択時表示（U07）は [RETRO #17](https://github.com/enikumaah1988/muos-rg35xxh-retro-theme/issues/17)、MONO 実機最終確認は [#16](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/16) で管理。

---

## 4. モックアップ（`ui-v2-mockups/`）の対応関係

| ファイル群 | 対応範囲・位置付け | 注意事項 |
|---|---|---|
| `ui-v2-mockups/phase2-issue42.svg` | Phase 2（#42 / PR #43）設計比較モック 19 ケース（[説明](../mvp/UI-DESIGN-V2-PHASE2-MOCKUPS.md)） | 静的 SVG。実装後の実描画・実機結果は AP-10 証跡で確定 |
| `ui-v2-mockups/phase1-*.svg`（12 枚） | Phase 1 ホーム再レビュー 12 ケース（[説明](../mvp/UI-DESIGN-V2-MOCKUPS.md)） | 静的 SVG。確定仕様は Phase 1 契約書＋実描画が優先 |
| `ui-v2-mockups/home-phase1.svg`, `confirm.svg`, `progress.svg`, `result.svg`, `history.svg`, `error.svg` | 初期 UI v2 合意時の参考 SVG（一部 Phase 2 で刷新） | 旧座標・仮集計を含むため参考扱い |
| `ui-v2-mockups/home-phase3-pending.svg`, `individual.svg`, `apply-confirm.svg` | Phase 3 個別同期・`DD-R04` 案の未実装モック | **未実装・未承認案**。現行製品には存在しない |
