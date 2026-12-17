# UI v2 主要画面モック

> **位置付け（静的参考モック / 非正本）**: 現行確定仕様との対応関係は [UI・UX 設計体系](../docs/UI-UX.md#4-モックアップui-v2-mockupsの対応関係) を参照してください。`home-phase3-pending.svg` / `individual.svg` 等は未実装構想を含みます。

640×480 SVGの静的設計資料。会話内の合意案を簡略再構成したもの。仮データであり、現行アプリのスクリーンショット・SDL2実描画結果ではない。アイコン、文字幅、状態別変形、反映対象の識別は未検証。特に反映確認はDD-R04が未解消のため実行仕様ではない。全状態の網羅、データ選択・設定・範囲詳細・反映一覧等の画像化は後続作業。個別同期の選択済み表示は例であり初期状態ではない。

## 旧Phase 1/2 ホーム（参考・新モック優先）

![Phase 1/2 ホーム](ui-v2-mockups/home-phase1.svg)

## Phase 3 反映待ちホーム

![Phase 3 反映待ちホーム](ui-v2-mockups/home-phase3-pending.svg)

## 個別同期

![個別同期](ui-v2-mockups/individual.svg)

## 同期前確認

![同期前確認](ui-v2-mockups/confirm.svg)

## 同期中

![同期中](ui-v2-mockups/progress.svg)

## 同期結果

![同期結果](ui-v2-mockups/result.svg)

## 同期履歴

![同期履歴](ui-v2-mockups/history.svg)

## 状態詳細

![状態詳細](ui-v2-mockups/error.svg)

## 反映前確認

![反映前確認](ui-v2-mockups/apply-confirm.svg)


## Phase 1 再レビュー用12ケース

[Phase 1 指摘対応仕様](UI-DESIGN-V2-PHASE1-REVIEW.md) が優先。以下は静的SVG・仮データ。旧ホームと後続Phaseの図は参考。既存画面の実描画、実際の文字幅・フォーカス、実機未検証。

### 通常

![通常](ui-v2-mockups/phase1-normal.svg)

### 初回・履歴なし

![初回・履歴なし](ui-v2-mockups/phase1-first.svg)

### 認証未設定

![認証未設定](ui-v2-mockups/phase1-auth.svg)

### Wi-Fi OFF・接続未確認

![Wi-Fi OFF・接続未確認](ui-v2-mockups/phase1-offline.svg)

### 再試行可能な通信失敗

![再試行可能な通信失敗](ui-v2-mockups/phase1-failed.svg)

### 安全停止・同期禁止

![安全停止・同期禁止](ui-v2-mockups/phase1-blocked.svg)

### 反映待ち

![反映待ち](ui-v2-mockups/phase1-pending.svg)

### 反映待ち情報取得不能

![反映待ち情報取得不能](ui-v2-mockups/phase1-receipt-error.svg)

### 結果未確認

![結果未確認](ui-v2-mockups/phase1-unknown.svg)

### 複合異常

![複合異常](ui-v2-mockups/phase1-multi.svg)

### 試験環境

![試験環境](ui-v2-mockups/phase1-trial.svg)

### 長い名称・大数値

![長い名称・大数値](ui-v2-mockups/phase1-long.svg)
