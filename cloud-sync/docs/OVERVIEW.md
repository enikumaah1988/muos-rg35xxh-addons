# GDriveSync — まず読む全体像と開発環境

このページは、ソースコードを日常的に書かないプロジェクトオーナーや、初めて参加する開発者が、GDriveSync の仕組み・構成・開発の進め方をひと通り理解するための入口です。詳細な仕様をすべて覚える必要はありません。正本仕様・手順は末尾のリンクから確認できます。

## 1. 何を実現するアプリか

RG35XX H（muOS）で遊ぶゲームの ROM、BIOS、ゲーム画像・説明、ゲーム内セーブや中断セーブを Google Drive に同期するアプリです。ゲームの実行そのものは muOS とエミュレータに任せ、GDriveSync は同期に集中します。将来は PC や Android でも同じゲーム資産を利用できるようにします。

- **軽量**：常駐サービスを追加せず、利用者が必要なときに起動する。
- **シンプル**：muOS の標準保存先や既存の rclone を使い、自前の同期エンジンを作らない。
- **安全**：同期中にゲームを実行しない。両端の内容を検査し、競合や異常時は止めてデータを保全する。

## 2. 実行時の全体像

```mermaid
flowchart LR
  User["利用者<br/>物理ボタン"] --> GUI["GDriveSync<br/>日本語GUI"]
  subgraph RG["RG35XX H / muOS"]
    GUI --> Core["同期制御<br/>Python"]
    Core <--> Settings["管理情報<br/>設定・前回の同期状態"]
    Core --> R["rclone<br/>双方向同期"]
    R <--> Data["TF2<br/>ROM・BIOS・Catalogue"]
    Game["Pickles / RetroArch<br/>ゲーム実行・保存"] --> Save["TF2<br/>セーブ・ステート"]
    Save <--> Bundle["Pickles アーカイブ<br/>作成・受信反映"]
    Bundle <--> R
  end
  R <-->|"Wi-Fi / Google Drive"| Drive["Google Drive<br/>Emulator/"]
  Drive -.->|"将来の共有・別同期クライアント"| Other["PC / Android"]
```

| 構成要素 | 何をするものか |
|---|---|
| muOS | ゲーム機の OS。メニュー、SD カード、エミュレータの起動などを管理する |
| Pickles / RetroArch | ゲームを実行し、セーブやステートを作る |
| GDriveSync | どのデータを、どこへ、いつ、安全に同期するか判断する |
| rclone | GDriveSync の指示を受け、実際にファイルを比較・転送する CLI（コマンドで実行する道具） |
| Google Drive | クラウド側の共通ストレージ。専用フォルダ Emulator/ を使用する |
| SDL2 / SDL2_ttf | 640×480 の画面描画・入力と日本語文字の描画を支えるライブラリ |

GDriveSync は Google Drive そのものでもエミュレータでもありません。同期の管理役です。Android 版 GDriveSync を別途実装したわけではなく、Android では RetroArch と別の同期クライアントを使う方針です（実データ共有は未認定）。

## 3. データはどこにあり、どう紐付くか

端末側の保存場所は muOS の標準をそのまま使用します。TF1 は OS 側の SD カード、TF2 は主に ROM・ゲーム資産の SD カードです。実際の保存先は muOS のストレージ設定で決まり、以下は本環境の TF2 配置例です。

| データ | RG35XX H（TF2） | Google Drive（Emulator/ 配下、v0.4） |
|---|---|---|
| PCE ROM | `/mnt/sdcard/ROMS/PCE/` | `roms/pce/` |
| PS1 ROM | `/mnt/sdcard/ROMS/PS/` | `roms/ps1/` |
| BIOS（エミュレータが利用するシステムデータ） | `/mnt/sdcard/MUOS/bios/` | `system/` |
| PCE パッケージ画像 | `/mnt/sdcard/MUOS/info/catalogue/NEC PC Engine/box/` | `muos/catalogue/pce/box/` |
| PCE プレビュー画像 | 同 Catalogue の `preview/` | `muos/catalogue/pce/preview/` |
| PCE ゲーム説明 | 同 Catalogue の `text/` | `muos/catalogue/pce/text/` |
| PCE Fast ゲーム内セーブ | `/mnt/sdcard/MUOS/pickles/sram/mednafen_pce_fast/` | `saves/mednafen_pce_fast/pickles/pickles.tar` |
| PCE Fast 中断セーブ（ステート） | `/mnt/sdcard/MUOS/pickles/state/mednafen_pce_fast/` | `states/mednafen_pce_fast/pickles/pickles.tar` |

**ディレクトリ名や階層を一致させる必要はありません。** 本番管理領域にある `profile.json` の「同期範囲（scope）」が、対応関係を1件ずつ持っています。例えば PCE の ROM は以下のようになります（説明用設定例）。

```json
{
  "id": "roms-pce",
  "local": "/mnt/sdcard/ROMS/PCE",
  "remote": "roms/pce",
  "enabled": true,
  "label": "PCエンジンの ROM"
}
```

- `id` は範囲を識別する名前、`local` は端末側、`remote` は Drive の専用ルートからの相対パス、`enabled` は ON/OFF、`label` は画面表示名。
- `rclone.conf` の `root_folder_id` と `profile.json` の `production_root_id` で本番の専用フォルダを管理する。通常の初期構成では一致させる。同期先変更機能を使った場合は認証元 ID の保持と明示的なルート指定を用いる。Google アカウントとルートの同一性も照合する。
- 同じ範囲を旧パスと新パスの両方に登録すること、範囲が重複することは拒否する。
- 指定した範囲より下の相対階層はフィルター・形式契約の範囲内で維持される。例えば ROM のサブフォルダを一律に平坦化する処理は行わない。

Android の検証用ローカルルートは `/storage/emulated/0/GoogleDrive/Emulator/`。RetroArch の BIOS 保存先をその下の `system/` に設定すれば、Drive と同じ構成に対応できる。ただし本物のファイルの転送は別の同期クライアントの責務で、実共有の成立は別途検証する。

詳しい全カテゴリ、フィルター、端点検証は [ARCHITECTURE.md 第3章](ARCHITECTURE.md#3-本番領域試験領域データ分類とフォルダー構成) が正本。

## 4. 同期を実行したときの流れ

```mermaid
flowchart TD
  A["利用者が同期を選択"] --> B["ゲーム・他の同期の非稼働を確認<br/>排他ロック取得"]
  B --> C["認証と保存先を照合<br/>有効範囲を確認"]
  C --> D["端末・Drive・前回の同期状態を比較"]
  D --> E{"変更なし？"}
  E -->|"はい"| F["S1：転送・bisyncを省略"]
  E -->|"いいえ"| G{"競合・異常はあるか"}
  G -->|"あり"| H["安全停止・必要な版を保全"]
  G -->|"なし"| I["rcloneで双方向同期<br/>旧版を退避"]
  I --> J["同期結果の照合"]
  J --> K["必要なPickles受信は反映待ち"]
  F --> L["結果表示"]
  K --> L
  H --> L
```

初回は両端の事前確認とマーカー確立を行い、通常同期とは区別します。競合は転送中にも発生し得るため、同期後の照合でも検出します。図は全体理解用で、正確な分岐・例外処理・状態遷移は詳細設計に従います。

| 用語 | 意味 |
|---|---|
| 双方向同期（bisync） | 端末と Drive の両方の変更を取り扱う同期方式。単純に更新時刻の新しいファイルを常に優先する方式ではない |
| baseline | 前回正常に照合された内容の記録。今回どちらが変更されたか判断する基準 |
| S1 | 両端が baseline と一致する場合に転送処理を省く高速化 |
| RCLONE_TEST | 同期端点を確認するためのマーカー。ゲームデータではない |
| pending | 同期が途中で終わった可能性を示す管理情報。原因確認なしに削除しない |
| 競合 | 両端で同一ファイルが異なる内容に変わった場合など。勝手に勝者を選ばず停止・保全する |
| Pickles 受信反映 | 受信した tar をすぐ実セーブに上書きせず、照合・退避・明示反映する処理 |

重要：通常の双方向同期では RG35XX H が常に勝つわけではありません。v0.4 の初期移行で RG35XX H を正本とする判断と、日常の双方向同期のルールを区別します。

## 5. 実機で動く技術と開発環境

### 実機（アプリを動かす環境）

| 技術 | 確認済み環境・役割 |
|---|---|
| ハードウェア / OS | RG35XX H / muOS Andromeda 2606.0、Linux 4.9.170、ARM64 |
| Python | 3.11.8。アプリのプログラム実行 |
| SDL2 / SDL2_ttf | 2.28.5 / 2.22.0。画面と文字描画 |
| 日本語フォント | Noto Sans JP（実機既存フォントを利用） |
| rclone | 1.76.0（/usr/local/bin/rclone）。ファイル同期 |
| Shell | muOS 標準ランチャーから Python を起動 |
| Google Drive API / OAuth | 接続先の確認と利用者本人のアカウント認証 |

### PC（アプリを作る・試験する環境）

```mermaid
flowchart LR
  subgraph PC["開発PC"]
    AI["Antigravity / Codex<br/>コード編集・テスト支援"] --> Repo["Git作業ツリー"]
    Repo --> Win["Windows 11<br/>一般回帰試験"]
    Repo --> WSL["WSL2 Ubuntu<br/>Linux固有試験・画面描画"]
    Win --> Build["配布ZIP生成"]
    WSL --> Build
    Studio["Device Studio<br/>画面確認・実機操作"] --> USB["ADB / USB"]
    Build --> USB
  end
  Repo <-->|"Push / PR / 独立レビュー"| GH["GitHub"]
  USB --> Device["RG35XX H<br/>隔離実機試験・承認済み本番配置"]
```

| 環境・道具 | 用途 |
|---|---|
| Windows 11 / Python 3.13.3 / rclone 1.76.0 | 主な開発・一般回帰試験・ZIP生成 |
| WSL2 Ubuntu 22.04 / Python 3.13.3 / rclone 1.76.0 | Linux のファイル権限、排他、symlink 等の検証。SDL2 で640×480画面も確認 |
| Git / GitHub | ソースコードと文書の版管理、Issue（課題）、PR（変更の審査）、main（正式版） |
| Antigravity / Codex | AI による調査・実装・試験の支援。製品の実行に必須ではない |
| Device Studio | 実機の識別、画面取得・操作検証を行う別プロジェクト |
| ADB / USB | 開発 PC とゲーム機を接続する通信手段。承認された配置等に利用 |

このバージョン一覧は実測・開発報告に基づく環境情報であり、すべての環境で同じ動作を保証するものではない。Windows/WSL2 の Python 3.13 と実機 3.11 の差は実機試験で補う。PC の SDL2 実 API バージョンや完全なクリーン環境からの再構築は未確認。

## 6. ソースコードと実機の置き場所

リポジトリの `cloud-sync/mvp/` が製品コードの中心です。

| 主なファイル | 役割 |
|---|---|
| `drive_gui.py` / `ui_theme.py` | 操作画面、表示、物理ボタン |
| `home_status.py` | ホームの同期状態・件数・容量などの観測と集計 |
| `drive_sync.py` | 同期の中核。端点検査、rclone 呼出、排他、競合、履歴 |
| `muos_catalog.py` | 実機の保存先と同期範囲の検出 |
| `account_settings.py` / `drive_browser.py` / `destination_settings.py` | 認証、Drive フォルダ選択、接続先変更 |
| `pickles_bundle.py` / `pickles_apply.py` | Pickles のアーカイブ作成・検証・安全な受信反映 |
| `mux_launch.sh` / `build-zip.py` | muOS 起動入口・配布 ZIP 作成 |
| `test-*.py` / `pc_render_check.py` | 自動試験・画面描画検証 |

実機にはコード、管理状態、ゲームデータを分けて配置します。

| 場所 | 内容 |
|---|---|
| `/mnt/sdcard/MUOS/application/google-drive-sync-production/` | 本番アプリ本体 |
| `/root/.config/google-drive-sync-production/` | 本番管理領域。profile.json、rclone.conf、baseline、state、結果、保留管理等 |
| `/mnt/sdcard/ROMS/`、`/mnt/sdcard/MUOS/` の対象領域 | ゲーム資産（アプリ本体とは別） |
| 専用試験アプリ・試験管理領域 | 本番と混ぜない隔離試験用。実 Drive に通信させない試験では通信経路も分離する |

認証ファイル、実ゲームデータ、ログやバックアップ実データは GitHub に登録しない。

## 7. 開発から本番まで、どう進めるか

1. GitHub Issue に目的・変更範囲・受入条件を書く。
2. main から作業ブランチを作り、必要最小限を変更する。
3. Windows / WSL2 で架空データを使った試験を行う。画面変更は640×480の描画も確認する。
4. Draft PR を作り、別のレビュー担当が安全性・設計・既存機能への影響を確認する。
5. 必要な場合だけ、承認を受けて実機隔離試験を行う。
6. 合格・承認後に main へ統合する。マージは本番導入とは別の作業。
7. ZIPを生成し、実機のアプリ・設定・影響するデータを保全して配置・照合する。
8. 本番同期の必要な確認を行い、実用上問題なければ保守運用へ移る。

配布 ZIP は Python 標準機能で作成する。製品コードのネイティブコンパイルは不要。例としてリポジトリルートから `python cloud-sync/mvp/build-zip.py GDriveSync.zip`。ZIP を作っただけでは実機も Google Drive も変更されない。

次の開発者は [AGENTS.md（ルート）](../../AGENTS.md) と [Cloud Sync AGENTS.md](../AGENTS.md) を先に読む。実機の電源操作・再起動は禁止（個別承認がある場合を除く）。危険な同期や強制復旧を自動で行わない。

## 8. 現在地と、まだできないこと

2026-12-24 の M06 完了報告時点（状態のスナップショット。最新状況は [HANDOVER.md](../mvp/HANDOVER.md) と Issue で管理する）。

- v0.4 は [PR #55](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/55) で main に統合済み。main 統合基準 091c73d、実機配布資源は 9647aea 基準。
- M04 実機受入、M05 本番アプリ配置・プロファイル切替を開発報告で確認。M05 時点では95範囲・28有効（BIOSは既定OFF）。
- M06 本番初回同期・BIOS有効化・再同期・最終照合完了（開発担当の実機報告。独立レビュアーの直接実機確認ではない）。95範囲登録・29有効（ROM 5、BIOS 1、Catalogue 15、Pickles 8、config 0）、29/29 ローカル・Drive・baseline 一致、ゲーム資産 1,454/1,454・本番アプリ 18/18・MONO 1,237/1,237・RETRO 185/185 一致、未解決競合・未完了処理なし。
- ゲーム内セーブの無変換互換は PCE Fast の同一 ROM で RG35XX H と Windows 間の往復確認済み。Android を含めた全コアや安全な自動連携の保証ではない。
- ステートはエミュレータの実行中の内部状態を保存するため、ゲーム内セーブと別物。Pickles と RetroArch の共通化は未認定。現行の tar 方式を保つ。
- Android からの本番書込み、セーブ・ステートの共通化、設定ファイルの通常同期は未認定（#48、#49、#52）。Android の設定ファイルを読み込んだ後は Save Main Configuration → 正常終了 → 再起動・照合を行う。
- 日常運用・保守改善フェーズに移行。Wi-Fi を有効にしてゲーム開始前に必要な同期と反映待ち確認を行い、ゲーム通常終了後に再同期して結果を確認、Wi-Fi は不要になれば OFF にする。同期中の設定変更・ゲーム実行中の同期は禁止。通常の改善は Issue に蓄積し、重大なデータ保全・機密問題は随時対応する。
- 旧パスと旧バックアップは勝手に削除しない。本番同期後に以前の baseline/state を無条件に書き戻さない。

## 9. もう少し詳しく知りたいとき

| 知りたいこと | 正本・入口 |
|---|---|
| 何を作るか、対応範囲 | [REQUIREMENTS.md](REQUIREMENTS.md) |
| 詳細な構成・ディレクトリ・同期の安全契約 | [ARCHITECTURE.md](ARCHITECTURE.md) |
| 画面と操作 | [UI-UX.md](UI-UX.md) |
| 開発環境構築・試験コマンド | [DEVELOPMENT.md](../mvp/DEVELOPMENT.md) |
| テストや受入実績 | [TESTING-AND-QA.md](TESTING-AND-QA.md) |
| 導入・バックアップ・復旧 | [OPERATIONS-AND-RECOVERY.md](OPERATIONS-AND-RECOVERY.md) |
| 日常利用 | [配布用README](../mvp/README.md) |
| 現在地・再開する場合 | [HANDOVER.md](../mvp/HANDOVER.md) |
| 残課題・正式な判断履歴 | [GitHub Issues](https://github.com/enikumaah1988/muos-rg35xxh-addons/issues) |

このページは技術仕様を重複定義するものではありません。詳細契約、実装、状態が更新された場合は正本側を優先し、理解に必要な概要だけを整合させます。[文書索引](README.md) に戻る。
