# GDriveSync UI v3 — P0 開発準備・基準試験記録

2026-12-24。親Issue #58 / 設計PR #57（統合済み）。実装ブランチ `feat/gdrivesync-ui-v3`。この記録はP0準備のみであり、P1の製品実装、実機アクセス、Drive通信、本番導入を承認するものではない。

## 1. 基準
- 設計統合 main: `718405972d48b4d8bc9f74d5e6b794d46b790c7c`。PR #57設計HEAD `67a31bd41321e53b2ee3729d54e595e80fc1a398` とツリー差分なし。
- 実機導入製品基準 `9647aea3ec2910011a18c027897d6a4f3bd7bd3d`。設計統合の差分はMarkdown 5＋SVG 4のみ。製品・試験資源を変更しない。
- UX-05独立設計再レビュー94点、Major/Critical 0、SV01〜12 12/12（既存報告、製品実装の合格ではない）。
- [詳細設計](UI-V3-UX04-DETAIL.md) / [実装計画](UI-V3-UX06-IMPLEMENTATION-PLAN.md) / [既存試験正本](TESTING-AND-QA.md)。ルートおよびcloud-sync AGENTS優先。
- P0のみ利用者承認済み。関連 #7/#34/#35/#44、#47は独立。F1も別承認。

## 2. 初回PC基準実測（過去の環境制約記録）
GitHubから現行MVPのPython33本、設定例・ランチャー・アイコン・配布README等計40ファイルを隔離コピーし、Git Blob SHAで40/40一致を確認。製品・試験コードを変更せず、各試験は架空データ・ローカル端点・モックを使用した。Linux Debian x86_64 / Python 3.12.16 / rclone v1.60.1-DEV。Python 3.11 AST 33/33 PASS（実ランタイムではない）。製品基準はWindows/WSL2、rclone v1.76.0。

| 区分 | 試験 | 判定 |
|---|---|---|
| 認証・参照 | test-account-settings / account-interruptions / drive-browser / destination-settings | PASS 4 |
| GUI・配布 | test-home-status / scope-settings / ui-refresh / icon-package | PASS 4 |
| 同期・S1・構成 | test-local-bisync / drive-sync / sync-skip / all-platforms / bios-sync / storage-v04 | BLOCKED 6：旧rcloneに必須オプションなし |
| Pickles | test-pickles-apply / pickles-bundle | BLOCKED 2：同上 |
| 結果・復帰・Phase2 | test-sync-results / destination-return / phase2-issue42 | BLOCKED 3：同上 |
| 非同期GUI | test-async-sync-ui | 90秒の制限時間で終了（EXIT=124、原因未確定）。既存のモック2個（async_ui_test / quit_event_blocked_during_sync_test）を個別実行しPASS。実rclone経路を含む全体は製品基準環境で再試験。 |
| 実描画 | pc_render_check.py | BLOCKED：SDL2は存在、SDL2_ttf共有ライブラリ欠落。640×480 PNG未生成。Noto Sans CJKあり。 |

旧rcloneでの安全停止は今回の差分による退行ではない。20スイート中8 PASS、11 BLOCKED、1 TIMEOUT。非同期GUI全体の合格は未確認。既存期待値や必須オプションを緩めない。Windows/WSL2・SDL2実描画・性能比較は未実施。

## 3. 32画面機能継承・安全試験対応
詳細設計 §3 の全32既存IDを正本とし、下表を試験計画に用いる。現時点ではすべてv3実装未検証。既存ID改名や画面数同一を要求するのではなく、到達性と機能・文脈・安全契約を維持する。

| 工程 | 現行ID（計32） | 重点受入 |
|---|---|---|
| P1 (14) | home, confirm, confirm-targets, sync-progress, result, status-detail, history, result-scopes, result-detail, reason-detail, tech-detail, receive, apply-confirm, apply-result | 正常A3回、確認前後の端点・対象再照合、結果照合、自処理中終了禁止、過去/現在分離、受信版保護、異常/未確認 |
| P2 (18) | scopes, scope-all-types, scope-bulk-confirm, scope-active, scope-types, scope-items, scope-details, scope-path, prefs, account, connection, auth-import-confirm, auth-disconnect-confirm, storage, folder-browser, folder-details, destination-preview, app-info | 左右ペイン・一括・共通BIOS・認定総数・ガード・フォーカス、認証/同期先/閲覧境界、長いパス・空・取得不能 |
| P3 (追加) | 上記scope-path等再利用、同期フォルダ全体→機種→個別 | ON/過去OFFの根拠、端点とID/パス一致、最新未確認、混在・方式識別、追加走査/通信/永続化なし |
| P4 | 全32機能＋追加導線、互換result-previous・blocked-sync | 既存回帰、実描画、性能、独立実装レビュー、実機隔離受入（別承認） |

| 契約 | 重点検証 |
|---|---|
| SV01 | 同期エンジン、S1、v0.4、退避・競合・管理状態不変 |
| SV02 | ゲーム/排他・自己処理中と外部処理の区別、認証残存限定導線 |
| SV03 | profile sticky・端点/チケット無効化、独立情報維持 |
| SV04 | 表示専用取得不能と実行禁止を分離、既存recover・直前再照合 |
| SV05 | Pickles OFF含む受信保護、確認・退避・照合・復旧 |
| SV06 | 結果8分類/9キー、停止段階・旧形式・未確認保持、過去結果隔離 |
| SV07 | 自身正常pendingの既存7条件による警告抑制 |
| SV08 | 安定ID、押下解放、フォーカス復元、操作先再照合、動的ボタン |
| SV09 | 認証・同期先の既存境界、別アカウント/ファイル対象拒否 |
| SV10 | 未認定禁止、共通BIOS、複数コア競合・個別/一括再照合 |
| SV11 | 読み取り専用情報、監視周期、状態取得品質、通信/走査増なし |
| SV12 | 自身処理完了前終了禁止、アプリ通常終了のみ |
| UX05-m01 | P2/P4: 総数・可変件数・状態・スクロール |
| UX05-m02 | P2/P4: 読み取り初期フォーカス、ページ・長パス |
| UX05-m03 | P3/P4: 対応証拠・状態色・方式・混在 |
| UX05-m04 | P1/P4: 文字・長警告・動的フッター、L/R実機確認 |
| UX05-S01 | F1 独立承認・別PR、コア受入非阻害 |

既存テストとの対応は UX-06 §5 を再利用し、期待値を弱めない。GUIのレイアウト変更に伴う正当な表示期待値変更と安全期待値の変更は分離する。

## 4. P0の受入条件（2026-12-25 利用者承認による簡素化）
開発工程にも「軽量・シンプル・安全」を適用する。既存の合格証跡は対象・条件・コード不変性を確認して再利用し、同じ目的の試験や資料を重複作成しない。データ保全、安全契約、必要な回帰試験および独立レビューは省略・緩和しない。

現行UIは本番受入済みで製品コード変更がないため、P0の現行GUI実描画・目視確認は省略する。CPU・メモリの比較はP4に移し、現行版とv3を同一環境・同一条件で測定する。v3の実描画・目視確認、32画面の機能継承、安全契約、実機受入は維持する。

初回環境で残った試験はWindows/WSL2の基準環境で次の手順により実施する（完了結果は §5）。製品・試験コードは変更しない。
1. main/ブランチ入手、SHA・Git status、rclone v1.76.0、Pythonなど既存回帰試験に必要な環境を確認。
2. 既存20スイートを基準環境で実行、POSIX認証中断はWSL2。未実行/停止/失敗理由を区別。現行UIの基準ケース確認。
3. P0証跡をDraft PRに集約。既存の失敗は原因を確認し、修正・期待値弱化・P1着手を無断で行わない。
4. P0判定とP1開発範囲を報告し、利用者の別承認を待つ。

本番・実機・Google Drive通信なし。認証・利用者データ・ログのGitHub登録なし。

## 5. 別PCでのP0完了判定

利用者から共有されたAntigravity開発担当の実行報告に基づく。開発統括はGitHubの基準差分を確認したが、別PCの試験を独立再実行していない。

- 試験対象HEAD: `d8164d73713c91f07e26f782d837340e507eed1a`（Windows/WSL2双方一致、作業ツリークリーンとの報告）。main `ed293eb7a012602ad12063433bfd10b613dea5f1`。GitHub比較上の実装PR差分は文書2本のみ。PR #60の共通開発原則は参照済み、ブランチへのmain取り込みは未実施。
- Windows 11 x64 / WSL2 Ubuntu 26.04 x86_64（ext4）、Python 3.13.3・rclone v1.76.0（双方）。WSL2のシステムPython未変更。認証情報・本番資産の移行なし。架空データ・ローカル端点のみ。
- Windows: 19/19 実行対象PASS。`test-account-interruptions.py` はPOSIX専用のためWSL2で実施。
- WSL2: 10/10 実行対象PASS。account-interruptions、account-settings、destination-settings、destination-return、bios-sync、storage-v04、sync-skip、home-status、phase2-issue42、async-sync-ui。残り10本はWindowsの合格証跡を再利用し重複実行しない。
- 全20種類の既存スイートを両環境の合算で網羅し合格。延べ29スイート実行、失敗・時間切れ0件。旧rcloneによる11 BLOCKEDおよび非同期GUI TIMEOUTは基準環境での合格証跡に置き換える。全20本を両OSで実行したとの意味ではない。
- Python 3.11静的構文33/33の既存証跡を製品コード不変により再利用。実機・実ランタイムの追加検証は未実施。
- 現行GUI再描画は承認により省略。v3実描画用SDL2・SDL2_ttf・フォントはP1描画確認まで、CPU/メモリ比較はP4、ADB/Device Studioは実機受入前に準備する。

**判定：P0完了、P1移行可能（利用者承認待ち）。** P1前に最新mainのPR #60を既存ブランチに取り込み、製品コード・試験基準が不変であることを確認する。別PCの環境準備は完了。実装・実機・Drive・本番変更・PRマージは未実施。P1未着手。
