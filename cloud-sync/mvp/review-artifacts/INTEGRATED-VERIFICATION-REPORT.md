# GDriveSync PR #23〜#28 統合実機検証・リリース候補レポート

最終更新日: 2026-12-16  
対象ブランチ: `verify/pr23-28-integrated`（コード統合基点 `70f9ed34ca21e735b8419d1ef036be70f061ffb8`）  
対象実機: RG35XX H（muOS / 640×480、端末固有識別子は公開成果物から除外）

---

## 1. ブランチ構成と各 PR の最新 HEAD

| 対象 | ブランチ | HEAD | 状態 |
| :--- | :--- | :--- | :--- |
| `main`（本番基準） | `main` | `18d6779cc1768247330c1f6a6cc89f88cddbc830` | 未変更 |
| PR #23（全対応機種・R06 反映） | `feat/issue-19-all-platforms` | `f92057190b555f521094c4ce0e8661e35efd75c9` | Draft 維持 |
| PR #24（同期対象 UI・上流取込） | `feat/issue-20-scope-settings` | `ece53a7b3c060a405967c2269e1f467b12f7bd2e` | Draft 維持 |
| PR #25（同期中 UI 操作・上流取込） | `feat/issue-21-async-sync-ui` | `e8481b2fd924bcaec799aabf6652958ad4e32c69` | Draft 維持 |
| PR #26（結果・履歴・R08 反映） | `feat/issue-6-sync-results` | `5c860ac2c2cd004c947766173c5f21bdce936ee8` | Draft 維持 |
| PR #27（UI 設計・U01〜U06 反映） | `docs/issue-17-ui-ux-design` | `68950b946b50a05a0644c7eddb5e0baf87c84cc7` | Draft 維持 |
| PR #28（専用アイコン仕様・ZIP 同梱） | `docs/issue-16-icon-spec` | `f524c4264537ad2183c8e1702ee74bbb0669de1c` | Draft 維持 |
| 統合コード基点 | `verify/pr23-28-integrated` | `70f9ed34ca21e735b8419d1ef036be70f061ffb8` | 本レポートのコミット直前 |

---

## 2. 最終不具合修正内容と根拠（R06・R08・U01〜U06）

### 2.1 R06：共有コア・保存先の安全性（PR #23 `f920571`）

* **修正ファイル**: `muos_catalog.py`, `drive_sync.py`, `test-all-platforms.py`
* **修正内容**:
  * `muos_catalog.py` の `shared_pickles_collision()` に `_has_rom_files()`・`_folder_core_cfg()`・`_folder_uses_core()` を追加し、有効範囲だけでなく **同期対象 OFF の ROM 範囲** および **未登録 ROM フォルダー**（`paths["roms"]` 配下）についても検査対象へ拡張。
  * 誤停止を避けるため「単にコアが導入されているだけ」「空の ROM フォルダーと初期 `core.cfg` があるだけ」では停止せず、**（1）非隠し・非 `RCLONE_TEST` の実 ROM ファイルが存在すること** と **（2）`core.cfg` または単一コア割り当てが同一 `*_libretro.so` を指していること** の双方を根拠として安全停止するよう限定（既存 17 範囲の設定は無変更）。
  * `drive_sync.py` の停止理由文言を「共有コア・保存先を使用する別機種（`{conflict_sys}`）と競合するため同期を停止しました」へ統一。
* **検証根拠**: `test-all-platforms.py` に以下を追加し PASS：
  1. OFF 機種（`PCECD` `enabled=False`）に実 ROM（`dracula.chd`）＋共有コア割当がある場合の安全停止
  2. `PCECD` を別コア（`beetle_supergrafx_libretro.so`）へ切替時の正常通過
  3. 未登録フォルダー（`SGX`）に実 ROM＋共有コア割当がある場合の安全停止
  4. 複数候補コアを持つ未割り当て機種（`GB` が `mGBA` 候補に含まれ `core.cfg` なし）で過剰停止しないこと

### 2.2 R08：同期状態更新失敗時の誤表示防止（PR #26 `5c860ac`）

* **修正ファイル**: `drive_sync.py`, `drive_gui.py`, `destination_settings.py`, `test-sync-results.py`
* **修正内容**:
  * `App.sync()` 内の `flush_status(final=...)` で `write_sync_status()` が `OSError` で失敗した場合（開始・終了双方が失敗した場合を含む）、`sync-status.json` とは別の軽量マーカー `sync-status-unconfirmed.json` へ状態記録失敗と保全済み `last_success_at` を記録（さらにディレクトリ全体の書込不可時にはメモリ上 `_status_recording_failed` でも保持）。
  * 次回以降の通常同期で `write_sync_status()` が成功した際は `sync-status-unconfirmed.json` を自動削除する。
  * `drive_gui.py` に `read_status_unconfirmed()`・`_preserved_last_success()` を追加し、`result_view()` および UI-01 ホームの `home_dashboard_data()` が「`今回  結果未確認`（`sync-status.json` を更新できなかったため最新の同期結果を確定表示できません）」と表示し、状態記録失敗と同期失敗を区別しつつ `最終成功日時` と `前回` 履歴を保全する（`pending.json`・`sync.lock`・バックアップ・復旧制御は一切変更しない）。
  * `destination_settings.py` の許可ファイル集合へ `sync-status-unconfirmed.json` を追加し、復帰・切替検査と整合。
* **検証根拠**: `test-sync-results.py`（7e/7f）で、開始・終了双方の `PermissionError` 発生時、**新規 `App` インスタンス（アプリ再起動相当）を含む結果画面が `今回  結果未確認` を返し**、過去の `完了` を誤表示せず、`最終成功日時` と `前回の範囲結果を見る` を維持し、次回正常同期で解消されることを確認し PASS。

### 2.3 U01〜U06：実機 UI 不具合修正（PR #27 `68950b9`）

| ID | 修正ファイル | 修正内容と設計根拠 |
| :--- | :--- | :--- |
| **U01** | `profile.example.json`, `profile.production.example.json`, `drive_gui.py` | サンプル `profile*.json` から旧 `"font": "/usr/share/fonts/truetype/noto/NotoSansJP-VF.ttf"` 指定を削除。さらに `drive_gui.py` に `resolve_app_font()` を追加し、既存本番 `profile.json` に旧 VF 既定パスが残っていても非 VF の Regular（`NotoSansJP-Regular.ttf` 400）が存在する場合はそちらを優先（明示的な非 VF カスタムフォント設定は尊重、本番ファイルは無変更）。 |
| **U02** | `drive_gui.py` | UI-04 同期状況モニター行の状態記号を `"同期中": "◎"` へ変更し、`ui_theme.py` の選択カーソル `"▶ "` との重複（`▶ ▶`）を解消。 |
| **U03** | `ui_theme.py` | `draw_view()` の `list` / `dashboard-list` レイアウトで `hint` 有無に応じた下端境界（`HINT_TOP - 4` / `FOOTER_TOP - 6`）から `max_rows` を動的算出（`list` + `hint` 時は 7 行、ヒント無しは 8 行）。スクロールで全行到達可能かつヒント枠重なりを解消。 |
| **U04** | `ui_theme.py`, `drive_gui.py` | `status_color()` で `"ありません"` 単体ではなく `"認証設定がありません"`, `"認証がありません"`, `"未認証"` を `ERR` 判定に追加（「未反映の受信版はありません」「有効な同期対象はありません」を誤エラー化しない）。また `view["hint_level"]`（`"info"` 時は `MUTED`）を追加し、フォルダー ID 末尾表示などの情報ヒントを識別。 |
| **U05** | `ui_theme.py`, `drive_gui.py` | `dashboard-list` サマリー 1 行目の見出し色を `status_color(line)` 判定に変更（`今回 失敗` → 赤 `ERR`、`今回 停止` / `結果未確認` → 黄 `WARN`、`今回 完了` → 緑 `ACCENT`）。さらに `TTF_SizeUTF8` による実描画幅折り返し `Screen.wrap()`（末尾 1 文字孤立抑止）と `wrap_text(..., 34/36)` を導入し、`· い` 孤立およびパス末尾クリップを解消。 |
| **U06** | `drive_gui.py` | 反映確認画面（`apply-confirm`）のタイトルを「`受信版を反映しますか？`」へ簡潔化し、注記行「`現在の進行中セーブは退避後に反映します`」と対象範囲・対象ゲーム行に `actionable = [True, True, False, ...]` を設定して操作ボタンと情報行を明確に区別（退避・照合・反映処理は変更なし）。 |

---

## 3. 実機修正前後比較（U01〜U06 / Device Studio 検証）

* 修正前後比較画像: [before-after-fixes.png](before-after-fixes.png)
* 修正前ベースライン（全 39 画面、640×480）: [preview-main-screens.png](preview-main-screens.png) · [screenshots/](screenshots/)
* 専用アイコン比較: [icon-comparison.png](icon-comparison.png)
* 修正後再撮影（影響画面 6 枚、全数 640×480 PNG 確認済み）: [screenshots/after/](screenshots/after/)

![修正前後比較](before-after-fixes.png)

| 検証項目 | 修正前（左） | 修正後（右） | 実機目視結果 |
| :--- | :--- | :--- | :--- |
| **U01 / U04** フォント＆未認証ヒント | [03-sync-stop-unauth.png](screenshots/03-sync-stop-unauth.png) | [after-u01-u04-unauth-hint.png](screenshots/after/after-u01-u04-unauth-hint.png) | 旧 VF 指定を残した試験 `profile.json` でも Regular 400 / Medium 500 で鮮明描画、「認証設定がありません…」が赤 `ERR` で表示。 |
| **U05** 未認証結果見出し＆1行折返し | [16-ui05-result-fail.png](screenshots/16-ui05-result-fail.png) | [after-u05-unauth-result.png](screenshots/after/after-u05-unauth-result.png) | `今回 失敗` が赤 `ERR` で表示、「認証設定がありません…」が 1 行に収まり `· い` 孤立が解消。 |
| **U02** モニター選択カーソルと状態分離 | [27-ui04-sync-monitor.png](screenshots/27-ui04-sync-monitor.png) | [after-u02-sync-monitor.png](screenshots/after/after-u02-sync-monitor.png) | 重複矢印 `▶ ▶` が解消（`▶ ●` 形式で選択矢印と状態記号を明確に分離。同期中 `◎` は [test-ui-refresh.py](../test-ui-refresh.py) で検証済み）。 |
| **U03 / U05** 詳細行数とヒント重なり解消 | [30-result-scope-detail.png](screenshots/30-result-scope-detail.png) | [after-u03-u05-scope-detail.png](screenshots/after/after-u03-u05-scope-detail.png) | `hint` あり時 7 行表示（`1/15`）となり下部ヒント「同期が完了しました」との重なりを完全解消。 |
| **U05** 失敗結果ダッシュボード見出し色 | [38-ui05-result-failure.png](screenshots/38-ui05-result-failure.png) | [after-u05-failure-result.png](screenshots/after/after-u05-failure-result.png) | `今回 失敗 (2026-12-16 02:18)` が赤 `ERR` となり下部エラーヒントと整合。 |
| **U06** 反映確認タイトル＆情報行区別 | [36-pickles-apply-confirm.png](screenshots/36-pickles-apply-confirm.png) | [after-u06-apply-confirm.png](screenshots/after/after-u06-apply-confirm.png) | タイトル「`受信版を反映しますか？`」の省略ゼロ、操作行 2 件と情報行 3 件（`· ` 付）の視覚分離を確認。 |

---

## 4. 最終統合コードでの回帰試験・配布 ZIP 検証結果

統合コード確定後（`70f9ed3`）に Windows 11 および WSL2 Ubuntu 22.04 で全回帰試験を実施し、**全試験 PASS** を確認しました。

* **Windows 11**（Python 3.13.3 / Windows 版 rclone v1.76.0）: **14 / 14 PASS**（`test-account-interruptions.py` は POSIX 専用のため対象外）、合計 `436,061 ms`（約 7 分 16 秒）
* **WSL2 Ubuntu 22.04**（Python 3.13.3 / Linux 版 rclone v1.76.0 / Linux ext4 上実行）: **15 / 15 PASS**（失敗 0 件）、合計 `551,690 ms`（約 9 分 12 秒）

| 試験スクリプト | Windows (ms) | WSL2 Ubuntu (ms) | 結果・主な役割 |
| :--- | ---: | ---: | :--- |
| `test-account-interruptions.py` | *(POSIX 専用)* | 15,883 | WSL2 PASS（プロセス中断・flock 検証） |
| `test-account-settings.py` | 1,612 | 1,336 | PASS（OAuth 取込・解除） |
| `test-all-platforms.py` | 43,906 | 53,583 | PASS（全機種・**R06 ON/OFF/未登録競合**） |
| `test-async-sync-ui.py` | 6,025 | 7,523 | PASS（非同期同期中 UI・操作制限） |
| `test-destination-return.py` | 195,229 | 270,829 | PASS（旧接続先復帰・3者照合） |
| `test-destination-settings.py` | 5,512 | 2,805 | PASS（接続先変更） |
| `test-drive-browser.py` | 811 | 480 | PASS（Drive フォルダーブラウザー） |
| `test-drive-sync.py` | 48,001 | 65,070 | PASS（bisync・競合・退避） |
| `test-icon-package.py` | 3,293 | 6,333 | PASS（必須アイコン検証・ZIP 構成） |
| `test-local-bisync.py` | 9,763 | 9,112 | PASS（ローカル端試験） |
| `test-pickles-apply.py` | 87,167 | 86,460 | PASS（Pickles 受信・照合・反映） |
| `test-pickles-bundle.py` | 7,943 | 7,292 | PASS（Pickles アーカイブ化） |
| `test-scope-settings.py` | 901 | 458 | PASS（一括 ON/OFF・非対応保護） |
| `test-sync-results.py` | 24,890 | 24,086 | PASS（結果履歴・**R08 書込失敗後再起動含む**） |
| `test-ui-refresh.py` | 907 | 440 | PASS（**U01〜U06 レイアウト・色・フォント・確認画面**） |

### 配布 ZIP 生成・構成検証（`70f9ed3`）

* **本番用 ZIP**（`build-zip.py`）: 17 エントリ（`google-drive-sync-production/` 配下 12 ファイル＋`profile.production.example.json`＋`mux_lang.ini`＋`glyph/` 3 アイコン）  
  SHA-256: `B1B325F4FCB731244AA4649BEB33B6E7789D1395A1AE366D8E31AA939B04E201`
* **試験用 ZIP**（`build-zip.py --test-only`）: 17 エントリ（`google-drive-sync/` 配下 12 ファイル＋`profile.example.json`＋`mux_lang.ini`＋`glyph/` 3 アイコン）  
  SHA-256: `D20F4925C9357F30E9DDCD1C0D75EA01C11B56A3036589A10CF910616623558D`

---

## 5. 実機操作の効率化・所用時間記録

* **採用方式**: `Device Studio` の単一プロセス内 `StudioService` ＋ `Input(..., use_displayed_frame=True)` ＋ `Tap` によるスクリーンセーバー解除 ＋ プロセス/`sync-status.json`/画面 SHA 安定化による状態ベース待機。
* **計測実績**:
  * 初回フル検証時の `34`〜`36`（17 回 `StudioService` 呼び出し）: `65,084 ms`（`Read(SCREEN)` 平均 `950.6 ms`、`Input` 平均 `1,587.6 ms`、リトライ 0 回）。
  * 今回修正後 Batch A（`Drive 試験` 2 画面）・Batch B（`Lab Sync` 4 画面）: 非黒色フレーム安定待ちを含む全 6 画面一括検証を各バッチ 1 セッション（Batch B 計 `2 分 41 秒`、全 4 シーン撮影完了）で完結。
  * 小規模修正時は関連試験のみ（`test-all-platforms.py` 43.9 s、`test-sync-results.py` 24.9 s、`test-ui-refresh.py` 0.9 s 等）で検証し、全回帰（Windows + WSL2 計 29 回実行）は統合確定後の 1 回に集約。

---

## 6. 本番環境・公開安全性・撤去確認

* **実機試験資産撤去**: `/mnt/sdcard/MUOS/application/google-drive-sync`, `google-drive-sync-lab`, `/tmp/gds-sync-lab`, `/root/.config/google-drive-sync` を撤去し、`muxapp` / `muxlaunch` へ正常復帰済み（残存 `lab_runner` / `drive_gui` / `rclone` なし）。
* **本番環境の前後不変照合**:
  * `/mnt/sdcard/MUOS/application/`: `Artie`, `BoxartBuddy`, `Scrappy`, `google-drive-sync-production` のみ
  * `/root/.config/google-drive-sync-production/profile.json`: `64da003fcbc113334a0c9a751721a9eba95dc60e1360c6c11be3495a515fddd2`
  * `/root/.config/google-drive-sync-production/result.json`: `3f3ae98f1f7a735e07b0e48071e32cda2e62379d34a10272cdfecdf8e272069f`
  * `/opt/muos/config/theme/active`（`RETRO`）: `573a54741a08358f51080bcdb2a3466076ddd4b0efafe16a844b0b9c5b15f55c`
  * `/mnt/boot/bootlogo.bmp`: `6a5d1f20097c9ca248272152fec0d589d45ce251091a23aed7986ff279e0d22d`
  * `/mnt/boot/bat/battery_charge.bmp`: `71e9c54a3f83bd2e82d67116e8a333c4afc020a1c4097a8f6056e22e43f6e93d`
* **公開成果物監査（機密情報・個人識別子チェック）**:
  * `profile*.json`, テストコード, 画面 PNG（全 45 枚）, Markdown に実アカウント情報・OAuth シークレット・リフレッシュトークン・個人ローカルパス・ゲーム実データが含まれないことを確認済み。
  * **既存公開物での検出・是正事項**: 前回検証コミット `c97c76b` 時点の `INTEGRATED-VERIFICATION-REPORT.md` 冒頭に RG35XX H の端末シリアル文字列が含まれていたため、本更新版から除去した。`verify/pr23-28-integrated` の履歴上から完全に消去したい場合は、マージ前の暫定検証ブランチとしてスカッシュまたは再作成して整理できる。

---

## 7. 未検証事項・対象外（リリース阻害要因なし）

今回の修正をもって **R06・R08・U01〜U06 のリリース候補要件をすべて満たし、リリース阻害要因は解消済み** と判断する。以下の対象外項目は本リリース条件としない：

1. **U07（RETRO 専用アイコン表示）**: RETRO 側 Issue（[muos-rg35xxh-retro-theme#17](https://github.com/enikumaah1988/muos-rg35xxh-retro-theme/issues/17)）で対応管理中。GDriveSync 同梱仕様は維持。
2. **MONO テーマ実機アイコン表示**: Device Studio `phase_read_only` 制約および MONO 保全手順未承認のため未実施。
3. **実データを用いた本番同期**: 別途本番導入後の承認工程で実施。
