# GDriveSync（ADD-01）導入・運用・復旧リファレンス

本書は、**配布用ユーザー説明書**（[mvp/README.md](../mvp/README.md)、`GDriveSync.zip` 同梱）と区別される、開発者・運用者向けの本番ビルド・安全更新・前後保全照合・ロールバック・障害復旧手順の要約です。

---

## 1. 配布用文書と開発・運用文書の棲み分け

| 文書 | 用途 | 配布 ZIP 同梱 | 記載範囲 |
|---|---|---|---|
| [../mvp/README.md](../mvp/README.md) | 実機利用者向けマニュアル | **同梱する**（`build-zip.py`） | 初回導入、Google Drive 設定、日常手動同期、受信データ反映、利用者レベルの復旧案内 |
| 本書（`OPERATIONS-AND-RECOVERY.md`） | 開発者・運用担当者向け運用手順 | 同梱しない | ZIP ビルド検証、事前保全、Device Studio 制限下の ADB 配置手順、非再起動ロールバック、技術復旧確認 |

---

## 2. 本番配布 ZIP のビルドと事前安全確認

### ZIP 生成と事前照合
```sh
python cloud-sync/mvp/build-zip.py GDriveSync.zip
```
1. 生成元 `main` HEAD・Git Tree SHA・製品コード（Python モジュール・`mux_launch.sh`・設定例・アイコン素材）と実機受入合格版の同一性を確認する。
2. ZIP 収録一覧（現行 18 ファイル・`google-drive-sync-production/` プレフィックス・`mux_launch.sh` 権限 `0o100755`）および全体の SHA-256 を記録し、試験用入口（`google-drive-sync/` 等）や設定実データが混入していないことを確認する。
3. **製品コード同一性と ZIP 全体 SHA-256 同一性の区別**: `build-zip.py` は配布用 [../mvp/README.md](../mvp/README.md) を `google-drive-sync-production/README.md` として ZIP へ同梱する。そのため、PR #45 等で配布用 `README.md` を更新した後に新規ビルドした ZIP は、製品コード・ビルド設定・アイコンが AP-12 本番導入時（`7466b9e` / ZIP SHA-256 `AD0F2EC4E6597D476D64B2EDF7E03A32FE696F7E632A6C316A81D7CE8C38E6DA`）と完全同一であっても、**ZIP 全体の SHA-256 は異なり得る**。照合時は ZIP 全体の SHA-256 だけでなく各収録ファイル単位の SHA-256 と用途区分を区別する（文書更新のみを理由とする本番再導入は行わない）。

### 実機更新前の事前確認（読み取り専用）
- RG35XX H の USB/ADB 接続、Device Studio の安全状態（`identify` / `inspect-recovery`）、現在画面、スリープ・スクリーンセーバー状態を確認する。
- `drive_*` / `rclone` / `pickles` / エミュレータ（RetroArch 等）が非稼働であることを確認する。
- 試験用一時領域（`google-drive-sync/`, `.config/google-drive-sync/`, 試験用ダミーフォルダ）がすべて撤去済みであることを確認する。

---

## 3. 本番保全・配置・前後照合手順（AP-07 / AP-12 確立手順）

1. **非上書きバックアップの作成**:
   - 過去の世代バックアップ（例：`.gds-production-before-a72503a`, `0b2a262`, `7ca10710`, `7466b9e`）を上書きせず、新規ディレクトリ（`.gds-production-before-<tag>/`）を作成する。
   - `/mnt/sdcard/MUOS/application/google-drive-sync-production/` と `/root/.config/google-drive-sync-production/` を `cp -a`（権限・タイムスタンプ保持：`0o700` / `rclone.conf` `0o600`）でコピーし、全ファイルの SHA-256・サイズ・権限を記録する（`before-manifest.json` をローカル保管、認証情報は非出力）。
2. **アプリ本体の更新配置**:
   - Device Studio が本番インストールに未対応の間は、利用者の個別承認（対象パス・操作内容・復元手順の提示）を得たうえで直接 ADB によりステージング展開し、**アプリ本体（`/mnt/sdcard/MUOS/application/google-drive-sync-production/`）のみ**を更新する。
   - `/root/.config/google-drive-sync-production/` は一切上書き・初期化せず、配置後直ちに全 18 ファイルの ZIP SHA-256 一致、`mux_launch.sh` 実行権限、ステージング削除、管理領域ファイル無変更を照合する。
3. **非破壊の動作確認**:
   - Device Studio が読み取り専用の場合は「利用者による物理ボタン操作 ＋ Studio 読み取り専用撮影」により、起動・本番識別・設定/履歴継承・各画面表示・通常終了・単体再起動を確認する（本番同期・接続診断・設定変更は行わない）。
4. **配置後照合 (`after-manifest.json`)**:
   - 本番アプリ・本番管理領域・テーマ（`RETRO` 等）・電源設定・一般設定・Catalogue・残存プロセスを確認し、意図しない差分がないことを確定する。

---

## 4. ロールバック・障害復旧手順

### アップデート異常時のロールバック（再起動不要・アプリ本体と管理領域の分離）
- **アプリ本体のロールバックと管理領域の復元の区別**:
  - **原則としてアプリ本体（`/mnt/sdcard/MUOS/application/google-drive-sync-production/`）のみを復元する。**
  - **本番同期を一度でも実施した後に、旧世代の `baseline.json`・`state/`（rclone 同期一覧）・`sync-status.json`・`result.json`・`rclone.conf` 等の管理領域を無条件に復元しない。**（Drive 側・実ゲームデータの最新状態と乖離し、競合・誤上書き・状態破損を引き起こすため。）
  - 不明状態・異常原因未特定・プロセス稼働有無を確認できない場合は、自動復元・無断書換を行わず**停止**する。
- **アプリ本体ロールバック手順**:
  1. `drive_*` / `rclone` / `pickles` プロセスおよびエミュレータが非稼働であることを確認する。
  2. OS・フロントエンドを再起動せず、該当世代のアプリ保全先（例：`/mnt/sdcard/.gds-production-before-7466b9e/google-drive-sync-production/`）から `/mnt/sdcard/MUOS/application/google-drive-sync-production/` へのみ `cp -a` で書き戻す。
  3. `before-manifest.json` と全 18 ファイルの SHA-256・`mux_launch.sh` 実行権限の一致を再照合し、`muxapp` から単体起動・管理領域不変を確認する。
- **管理領域（`/root/.config/google-drive-sync-production/`）の復元が例外的に必要な場合**:
  1. 復元前に現在の管理領域を別世代の追加保全先へバックアップする。
  2. 端末実データおよび Google Drive 側との整合性・互換性・復元対象ファイル（認証のみ／特定範囲のみ等）を個別に読み取り確認する（整合性を確認できない場合は停止）。
  3. **利用者の明示的な個別承認**を得たうえで承認範囲のみを復元し、権限（ディレクトリ `0o700`・`rclone.conf` `0o600`）と SHA-256 を照合する。

### 日常運用（保守改善フェーズ）
- Wi-Fi を利用者が有効化し、ゲーム開始前に必要な手動同期を実行。反映待ちがあれば対象と内容を確認して明示反映。未確認・停止時は原因を確認する。
- ゲーム内セーブ後にエミュレータを通常終了し、再同期して結果を確認。Wi-Fi は不要になれば OFF。ゲーム実行中同期・同期中の設定/認証/同期先変更は禁止。
- 別端末の同時書込みを避ける。Android/Windows のセーブ・ステート共通化や config 同期は未認定のため無断で本番範囲を有効化しない。
- 重大なデータ保全・機密問題は随時対応。その他の要望は Issue に蓄積して必要時にまとめる。

### 日常同期トラブル発生時の原則
- **調査原則**: 異常時はまず読み取り専用で `sync-status.json`, `result.json`, `pending.json`, `baseline.json`, `sync.lock` 等を確認し、**無断で `rclone --resync`、管理ファイル削除、`baseline.json` 削除を行わない**。
- **事象別対処（詳細は [../mvp/README.md#復旧](../mvp/README.md#復旧)）**:
  - **削除・上書き退避**: 結果画面の端末 `backups/<処理ID>` または Drive `backups/<端末ID>/<処理ID>` を確認し、別媒体保全後に手動復元。
  - **ファイル競合（`.gds-conflictN` / `delete-edit.json`）**: 結果詳細の `conflict-archive` / 保全先に基づき採用版を決定し、両端の元ファイル名・内容を一致させてから再同期（`delete-edit.json` 時は編集版を両端の元の名前へ戻す）。
  - **Pickles 反映待ち・中断**: 受信データは `pickles-received.json` で保護されるため、GUI の「反映待ちを確認」から照合反映する。反映中断時は次回反映/同期で保全版から復元される。
  - **共有コア・保存先の競合停止**: `データ選択` で同一コア/保存先を使用する対象機種の ON/OFF 設定を確認し、非検証/競合側を整理してから再開する。

---

## 5. 共通ストレージ構成 v0.4 移行実績と復元・整合手順

### 2026-12-24 本番移行実績（開発担当報告）

- M03〜M04：保全計画、隔離実機受入。M05：PR #55 本番導入基準 `9647aea`（main `091c73d`）の ZIP 18ファイルを配置、旧 Catalogue 63範囲を新IDへ変更、旧有効15状態を管理領域の探索外へ退避。ROM・Pickles 13有効範囲の状態は維持。BIOS既定OFFから95登録/28有効。
- M06：移行時の正本は RG35XX H とし、旧Drive資産を移動・削除せず、新空端点へ初期配置。初回同期前に新端点の旧 `RCLONE_TEST` 混入なしを明示確認し、ローカルの既存 Catalogue マーカーは既存初回同期契約に従い維持。BIOSを承認後ONにして159ファイル同期・S1再同期。29/95有効、29/29範囲のローカル・Drive・baseline整合報告。ゲーム資産・アプリ・テーマの前後保全確認済みとの報告。独立レビュアーの実機直接確認とは区別する。
- 現在は本番書込み後。旧Driveディレクトリ、旧状態退避先、バックアップは当面保持し、pre-v0.4 baseline/state の無条件復元は禁止。移行時の正本指定は日常の双方向同期における端末側強制優先を意味しない。
- 以下は将来の個別承認された再移行時の参考手順。完了済みM06を再実行する指示ではない。

既存の本番資産・同期状態・接続先履歴を保護するため、Drive 上の実資産移動・削除および本番設定切替は**必ず移行計画・保全一覧を提示したうえでの個別承認後**に実施します。既存の接続先照合・状態領域検査（`destination_settings.py`）の安全機構は緩和せず、以下の 10 段階の手順で移行整合を成立させます。

### 新旧ディレクトリ対応方針
| 項目 | 移行対象（旧 → v0.4） | 衝突防止・移行手順の原則 |
|---|---|---|
| BIOS | `bios/` → `system/` | 同期範囲のDrive端点は `system/` のみ受理（個別サブディレクトリを別範囲に指定しない）。旧 `bios/` と新 `system/` の同時登録は `App.__init__` で安全停止。既存 `bios/` があれば保全し、新範囲 `id="system"` を空の `baseline`・既定 `OFF` で検証後のみ切替。旧 `baseline.json` を流用しない |
| Catalogue 画像 | `artwork/muos/<system>/{box,preview}` → `muos/catalogue/<system>/{box,preview}` | 種別葉（`box/`, `preview/`）の 1対1 一致を強制し、親階層（`artwork/muos/<system>`）と子範囲の旧新包含・重複を禁止。既存資産はコピーまたは承認済み移動前に SHA-256・件数を照合 |
| Catalogue 説明文 | `metadata/muos/<system>` → `muos/catalogue/<system>/text` | 画像側（`box/`, `preview/`）とのパス包含・同名衝突を避けるため `text/` サブフォルダへ統合し、muOS 本体の `<Catalogue>/text/` 構成と 1対1 で対応付け |
| 設定資産 | `configs/` → `config/<app>/<os>/<device>.cfg` | **保管用定義専用**（`#48` の個別認定完了まで有効化・同期実行を抑止）。旧 `configs/` と新 `config/` の併用を禁止し、`retroarch.cfg`・`retroarch-keychain.cfg`・認証情報（`rclone.conf` 等）は強制除外・拒否 |
| Pickles / `saves/`・`states/` | 当面現行維持（`saves/<core>/pickles`, `states/<core>/pickles`） | Issue #46/#49/#52 互換性実証完了まで経路変更・既存 `.tar` 削除を行わない。`backups/` は通常同期対象外維持 |

### 手動移行・切替 10 ステップ手順
1. **移行開始条件確認（全クライアント・保留残存なし）**: RG35XX H の GDriveSync・PC・Android Autosync 等、同一 Google Drive ルートへアクセスする全同期クライアントが非稼働であることに加え、**`pending.json`・未解決競合（`result.json` / `.gds-conflictN`）・削除対編集競合（`delete-edit.json`）・Pickles 未反映受信版（`pickles-received.json`）・中断した反映処理（`pickles-apply.json`）が一切残存しないこと**を確認する。いずれかが残存する場合は既定の復旧手順で解消するまで移行を保留し、管理ファイルの直接削除によって解消扱いとしない。
2. **事前保全（ローカル・Drive 双方）**: `$HOME/.config/google-drive-sync-production/` 全体（`profile.json`, `rclone.conf`, `baseline.json`, `state/`, `filters.txt`, `sync-status.json`, `destinations/`）および端末側の対象データ・Drive 側対象フォルダを外部バックアップ先へ完全保全し、件数と SHA-256 を記録する。
3. **旧資産の保全**: 既存 `bios/`、`artwork/muos/`、`metadata/muos/` を同期切替前に保全する。旧端点を新範囲の同期対象から外し、無断移動・削除しない。M06 は RG35XX H を正本としたため旧Driveからの移動・コピーは必須としなかった。
4. **新 Drive 端点の確認・配置方針**: 承認後に `system/` と `muos/catalogue/<sys>/{box,preview,text}` の独立した端点を確認。M06と同様に端末を正本とする場合は新端点が空（旧マーカーなし）であることを確認し、旧Driveを強制上書きせず初回同期で配置。移行後に件数・MD5を照合。別の移行方式は別途承認。
5. **旧状態の同期探索範囲外への保全**: 移行済み旧スコープ（`bios`, `artwork-*`, `metadata-*`, `configs-*`）の状態ディレクトリは、**`<state_root>/`（現在接続先の状態ディレクトリ）および `root/<device>/` の外**（例：管理フォルダー外または別世代退避先 `.gds-migration-before-v04/`）へ移動保全する（プロファイルから外した旧 ID ディレクトリを `<state_root>/` や `root/<device>/` 直下に残すと、`destination_settings.py` の安全検査が未知項目として停止する）。未移行範囲の状態や他接続先の有効履歴は変更しない。
6. **`synced_scopes` 等の整合**: `profile.json` の `synced_scopes` や過去接続先 `destinations/<dest_fp>/` に旧 ID が残る場合は、安全検査を緩和せず、保全資料との対応を確認した**移行済み範囲に限定**して整理し、未移行範囲や他接続先の有効な履歴を破壊しない。
7. **新 ID・新 `baseline`・新 `state` での切替**: `profile.json` を新 v0.4 ID/remote へ更新し、新スコープには旧 `baseline.json`・`state/`・`filters.txt` を一切流用せず空の状態から初回照合・同期を実行する（`upgrade_default_profile` 対象の標準 10/16 範囲は引き続き旧生成のまま既存設定を保持可能）。
8. **`RCLONE_TEST` マーカーの扱い**: 旧端点側の `RCLONE_TEST` マーカーは旧同期状態・旧端点履歴の一部としてそのまま保全し、**新しい Drive 側スコープへ無条件にコピーしない**。**初回同期前の明示確認項目として、新しい Drive 側スコープ端点に旧 `RCLONE_TEST` が混入していないことを事前確認する**（未同期範囲の接続先復帰検査はリモート履歴マーカーを拒否する一方、初回同期では既存両端マーカーの一致を検査する別契約。旧マーカーを意図的に新Drive端点へコピーしない）。ローカル側の既存マーカーは既存同期エンジン契約に従い個別に照合し、新スコープに旧 `baseline`/`state`/`filters` を流用せず、不明状態では必ず停止する。
9. **切替前後隔離確認**: 本番適用の前に PC 隔離環境（架空データ＋ローカル端点）で切替前後・接続先変更/復帰・異常時停止が成立することを確認する。
10. **本番書込み前後の復元条件（ロールバック契約）**:
    - **移行前・本番書込み前**: 手順 2 の事前保全スナップショットへ管理領域・設定を復元することで旧環境へ安全復帰可能。
    - **移行後・本番書込み後**: 旧 `baseline.json`・`state/` への無条件ロールバックは**禁止**（端末と Drive の履歴不整合による再削除・上書き事故を防ぐため）。アプリ本体の旧版書き戻し時も、現在のプロファイル（v0.4 範囲定義・テンプレート互換）との整合を確認する。状態やデータ復元が必要な場合は現・旧双方の追加保全、不変条件・互換性照合、利用者の個別承認を経て実施し、不明状態では必ず停止する。

### CMF Phone 2 Pro（Android 版 RetroArch 技術検証端末）設定適用手順（[#48](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues/48)）
- 技術検証端末の位置づけとし、互換性・安全引き渡し確認が完了するまでセーブ・ステート等の本番 Drive 書込み・削除伝播を許可しません。
- ローカル共通ルート：`/storage/emulated/0/GoogleDrive/Emulator/`
- 適用手順：
  1. 必要なディレクトリ（`roms`, `system`, `thumbnails`, および検証用隔離先）を事前作成し読み書き可能であることを確認（Autosync 停止）。
  2. RetroArch Main Menu → Configuration File → **Load Configuration** で保管用設定を読み込む。
  3. **Save Main Configuration** を実行し、通常起動用設定ファイルへの保存を確認。
  4. RetroArch を正常終了。
  5. 再起動し、ROM・`system`（BIOS）・`thumbnails` 等の設定値が初期値へ戻らず保持されていることを照合。
