# 開発者向け試験環境

開発状況と次段階の受入条件は [引継ぎ](HANDOVER.md)、試験スイート一覧・UT-SM01 安全規則・受入実績は [試験・品質管理](../docs/TESTING-AND-QA.md)、運用・復旧手順は [導入・運用・復旧](../docs/OPERATIONS-AND-RECOVERY.md) を参照する。

## 開発環境構成（2026-12-23 の報告基準）

```mermaid
flowchart TB
  subgraph PC["開発PC（Windows 11）"]
    Agent["Antigravity / Codex（開発支援）"] --> Repo["Git作業ツリー: cloud-sync/mvp"]
    Repo --> Win["Windows Python 3.13.3・rclone 1.76.0\n通常の回帰試験"]
    Repo --> Zip["build-zip.py（Python標準zipfile）\nZIPパッケージ化"]
    Studio["Device Studio（別プロジェクト）"] --> ADB["ADB / USB"]
    subgraph WSL["WSL2 Ubuntu 22.04"]
      Posix["Python 3.13.3（ユーザー領域）\nLinux ext4上でPOSIX固有試験"]
      Render["SDL2 + SDL2_ttf + Noto Sans CJK\n640×480ダミー描画"]
      Posix --> Render
    end
    Repo --> Posix
  end
  Zip --> ADB
  ADB -->|"承認済み配置・読取確認"| Device["RG35XX H / muOS (aarch64)"]
  Repo <-->|"変更・レビュー・履歴管理"| GitHub["GitHub"]
```

Windows は一般回帰・ZIP 作成、WSL2 は Linux ext4 上の POSIX 固有試験と SDL2 実描画を担当する。製品は Python/シェル中心で配布時のネイティブコンパイル工程はないが、実機の SDL2/SDL2_ttf と ARM64 rclone に依存する。AI 開発支援・Device Studio は製品の実行依存ではない。

### 再現条件

- 基準コミット・ブランチと AGENTS.md / HANDOVER.md を確認する。
- Windows/WSL2 の試験用 Python 3.13.3・rclone v1.76.0 を確認（WSL2 システム Python 3.10.6 は維持）。実機 Python 3.11.8 / ARM rclone v1.76.0 は M04 で動的実行を確認したとの開発担当報告あり（PCでの3.11 AST確認とは区別）。今後の変更は必要範囲の実機確認を別途承認後に行う。
- 架空データ・隔離端点で変更影響に応じた回帰試験を実行。POSIX 固有試験は WSL2 ext4 上を使う。
- 描画は下記の手順を参照。ZIP 生成と実機配置は別工程。実機配置は個別承認・事前保全・正常終了・撤去・照合に従う。
- 完全なクリーン環境からの再構築、WSL2 SDL2/ttf の API 実版、実機フォント差は未確認。当時の技術一覧は [ARCHITECTURE.md](../docs/ARCHITECTURE.md#7-配布更新ロールバック外部依存) を参照。

## 別PCでの開発再開（Windows / WSL2）

本節はクリーンな代替PCで開発を再開するための手順案。環境構築の実行・動作は新PCで確認し、旧PCの作業環境全体や本番データは移さない。軽量・シンプル・安全・反復改善の原則に従い、必要な工程に合わせて準備する。

### 1. 必要なツール

| ツール | 基準・用途 | 準備時期 |
|---|---|---|
| Antigravity / Codex | 利用するAI開発支援（いずれか） | 開発再開時 |
| Git / GitHub認証 | リポジトリ取得・ブランチ・PR管理 | 開発再開時 |
| Python 3.13.3 | Windows・WSL2 の従来試験基準 | P0 |
| rclone v1.76.0 | Windows版とWSL2 Linux版（各OS・CPUに合う配布物） | P0 |
| WSL2 Ubuntu | POSIX固有試験。従来はUbuntu 22.04 | P0 |
| SDL2 / SDL2_ttf / Noto Sans CJK | Linux上の640×480実描画 | UI実装後の描画確認まで |
| ADB / Device Studio | 実機受入（別承認） | 実機受入前 |

既に利用可能な環境は再利用する。公式配布元・OS標準パッケージから不足分だけ導入する。WSLのシステムPythonは置き換えず、必要に応じユーザー領域に試験用Pythonを用意する。管理者権限やPC再起動が必要なら利用者へ確認する。RG35XX Hへの接続・電源操作は行わない。

### 2. インストール済み環境の確認

Windows PowerShellで以下を確認する（未導入のコマンドは不足項目として扱う）。

```powershell
git --version
py -0p
py -3.13 --version
rclone version
wsl --status
wsl --list --verbose
```

WSL2 Ubuntu起動後、Linux側のGit・Python・rcloneを確認する。Windows用rclone.exeをLinux版の代わりに使わない。

```bash
git --version
python3.13 --version
rclone version
uname -m
```

必要な入手先：[Git](https://git-scm.com/downloads) / [Python](https://www.python.org/downloads/) / [rclone v1.76.0](https://github.com/rclone/rclone/releases/tag/v1.76.0) / [WSL](https://learn.microsoft.com/windows/wsl/install)。GitHub認証はGit Credential Manager、GitHub CLI（任意）等の通常の安全な方法を用いる。トークン・認証ファイルをプロンプトやGitHubに貼り付けない。

### 3. 作業ツリーの取得

既存の作業ツリーがなければ、任意の開発用フォルダ（例：`C:\dev\muos`）で以下を実行する。既存ツリーがある場合はまず `git status` を確認し、利用者の未コミット変更を破棄しない。

```powershell
git clone https://github.com/enikumaah1988/muos-rg35xxh-addons.git
cd muos-rg35xxh-addons
git fetch origin
git status --short --branch
```

対象工程のブランチとAGENTS.mdを確認する。UI v3 P0の場合は既存の `feat/gdrivesync-ui-v3`（Draft PR #59、親Issue #58）を使用する。mainのPR #60統合済み共通方針を取り込む際は差分を確認し、競合や想定外の差分があれば停止する。別ブランチでの重複開発や強制pushは不要。

WSL2のPOSIX試験はLinux ext4上（例：`~/dev/muos`）の別作業ツリーで同じコミットを取得する。`/mnt/c` 上の作業ツリーでは権限・リンク等のPOSIX試験を代用しない。WindowsとWSL2で基準SHAを一致させる。

### 4. 再開判定

- 基準SHA・作業ツリー状態、Python・rcloneバージョン、Windows/WSL2の実行可否を記録する。
- 既存の回帰試験一覧から未完了・必要な試験を架空データ・ローカル端点で実施する。0件の失敗を主張する場合も実行済みと未実行を区別する。製品コードを環境都合で変更しない。
- UI v3 P0では [基準試験記録](../docs/UI-V3-P0-BASELINE.md) の承認済み簡素化に従う。現行GUI実描画は省略、CPU・メモリ比較はP4へ移管。P0完了報告で停止し、P1は別承認。
- 旧PCのキャッシュ、ROM、BIOS、セーブ、実機バックアップ、本番rclone.conf・認証情報は不要。GitHubから取得できるコード・文書・試験資産で再開する。本番Drive通信・実機アクセス・本番変更は行わない。

## 実機の試験用メニュー

1. `python cloud-sync/mvp/build-zip.py --test-only GDriveSync-test.zip` で試験用 ZIP を作ります。
2. `google-drive-sync/` を実機の `MUOS/application/` に配置し、ランチャーを実行可能にします。標準アプリ一覧の「Google Drive 同期（試験）」から起動します。
3. 管理領域は `$HOME/.config/google-drive-sync` です。専用の `rclone.conf` と `profile.json` を使い、本番とは異なる Drive フォルダー ID と隔離したダミーデータを指定します。試験側は従来の `Gaming/` と `Google Drive Sync Backups/` を維持します。本番用は `$HOME/.config/google-drive-sync-production` です。
4. 試験終了後は `google-drive-sync/` を標準アプリ領域の外へ移すとメニューから外せます。再開時は戻します。試験の設定・同期状態・退避は保持されます。

## 回帰試験

`cloud-sync/mvp/` で次のコマンドを実行します。架空データとローカル端点を使います。

- `python test-local-bisync.py --rclone <実行ファイル>`
- `python test-drive-sync.py --rclone <実行ファイル>`
- `python test-pickles-bundle.py --rclone <実行ファイル>`
- `python test-pickles-apply.py --rclone <実行ファイル>`
- `python test-account-settings.py` は架空の認証設定と接続応答で、再認証・クライアント変更、拒否、確認後の差し替え、中断、認証解除と再認証を検証します。POSIX では実ファイルの権限とリンクも検査します。
- `python test-account-interruptions.py` は POSIX 上の隔離ディレクトリで、検証・取り込み元の削除・認証ファイルの置換や移動・ディレクトリの fsync の境界でプロセスを終了します。次回起動時の一時領域回収、有効な認証、既存状態を検査します。電源断の実機試験は扱いません。
- `python test-drive-browser.py` は架空の Drive 応答で、ページング、同名フォルダーの識別、階層の再取得、通信失敗時の画面復帰を検証します。[Drive API のファイル一覧](https://developers.google.com/workspace/drive/api/reference/rest/v3/files/list)
- `python test-destination-settings.py` は架空のアカウントと17範囲を使い、権限・配置・重複による停止、新しい状態領域、不完全な復帰状態での停止、プロファイル置換前後の強制終了を検証します。候補フォルダーの権限確認に Drive API の capabilities を使用し、切り替え後は rclone のコマンドラインでプロファイルのIDを指定します。[Drive API のファイル権限](https://developers.google.com/workspace/drive/api/reference/rest/v3/files) · [rclone オプションの優先順位](https://rclone.org/docs/#precedence)
- `python test-destination-return.py --rclone <実行ファイル>` は実 rclone と架空 Drive を使い、初期接続先の legacy 状態領域および複数接続先経由の復帰、無効化中範囲を含む3者照合、Pickles 実データとアーカイブの照合、別フォルダー利用中の再認証後の復帰、プレビューと確定間の変更検出、処理中断時の状態保全、GUI 遷移（SDL 模擬）、復帰後の `--resync` なし通常同期を検証します。POSIX 固有の排他・異常終了・権限試験は Linux 実ファイルシステム（WSL2 ext4 上の `/tmp` など）で実行します。
- `python test-sync-skip.py --rclone <実行ファイル>` は無変更範囲の `bisync` 省略、同サイズ同一時刻改変・Drive側変更削除の検出、Pickles 整合照合と反映待ち保護、異常終了後の正規化および `counts` / 8 分類の整合性を検証します。

- `python test-bios-sync.py --rclone <実行ファイル>` は BIOS 検出・既定 OFF・保存先再照合（S1 を含む）・フィルター・競合退避・既存設定維持を検証する（#53）。

結果分類・集計の正本仕様は [同期結果分類・集計のデータ契約](SYNC-RESULT-CONTRACT.md) を参照してください。

### PC 描画検証（WSL2 SDL2 / 640×480 PNG）

RG35XX H 実機を使わず、WSL2 上で既存の `ui_theme.Screen.draw_view` を再利用して代表画面の 640×480 PNG を出力できます。

1. 公式 Ubuntu 配布パッケージ（`libsdl2-2.0-0`, `libsdl2-ttf-2.0-0`, `fonts-noto-cjk`, `fonts-noto-cjk-extra` 等）をシステム環境や Device Studio を変更せずユーザー領域（例: `~/.local/sdl2`）へ展開します。
2. リポジトリルートから次を実行して `home-normal.png`, `prefs-normal.png`, `home-test.png` を出力します。

```bash
export LD_LIBRARY_PATH=$HOME/.local/sdl2/usr/lib/x86_64-linux-gnu:$HOME/.local/sdl2/lib/x86_64-linux-gnu:$HOME/.local/sdl2/usr/lib/x86_64-linux-gnu/pulseaudio
export SDL_VIDEODRIVER=dummy
~/.local/bin/python3.13 cloud-sync/mvp/pc_render_check.py --out-dir /tmp/pc-renders
```

PC 上ではダミービデオドライバーと Ubuntu 版 `Noto Sans CJK` TTC を用いるため、実機パネル色味・実フォント（`Noto Sans JP`）・物理ボタン/Wi-Fi/バッテリー実測は別途 Device Studio による実機検証で確認します。

Pickles アーカイブを空の隔離先に展開して調査する場合は `python3 pickles_bundle.py <pickles.tar> <新規復元先> --sha256 <照合値>` を使います。

実機試験では標準メニューからの起動と終了、640×480・日本語・物理ボタン、実マウントと保存先、エミュレータ実行中の停止、隔離データでの同期・中断・復元、GDriveSyncの正常終了・開き直し後の管理領域と権限を確認します。OS・フロントエンドの再起動、電源操作、実行中処理の強制終了は行いません。電源断・OS再起動固有の試験はルートAGENTS.mdに従い、個別承認まで保留します。試験用ZIPは通信禁止を保証しないため、オフライン試験は別途隔離した通信不能の入口を使用します。

### 設定 UI の隔離検証

端末の識別、キー入力、画面遷移、PNG の取得には muOS Device Studio を使います。[Toolkit #6](https://github.com/enikumaah1988/muos-rg35xxh-toolkit/issues/6) が扱う隔離配置・復元は、未対応の間は承認された範囲で直接 ADB を使用できます。

設定 UI の検証では新規の一時ランチャーと専用管理領域を作り、架空の17範囲と空の認証ファイルを使います。同期実行は試験ランチャー側で停止します。前後で本番アプリ・本番と試験の設定・既存17範囲の同期状態を SHA-256 で比較し、一時ランチャーと管理領域だけを取り除きます。実アカウントの接続表示は架空の API 応答で、端末上のローカル試験表示は Device Studio で確認します。

[muOS の保存先](https://muos.dev/docs/infrastructure/storage) · [標準ランチャーの契約](https://community.muos.dev/t/application-runner/1282)
