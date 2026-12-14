# 開発者向け試験環境

開発状況と次段階の受入条件は [引継ぎ](HANDOVER.md) を参照する。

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

Pickles アーカイブを空の隔離先に展開して調査する場合は `python3 pickles_bundle.py <pickles.tar> <新規復元先> --sha256 <照合値>` を使います。

実機試験では標準メニューからの起動と終了、640×480・日本語・物理ボタン、実マウントと保存先、エミュレータ実行中の停止、隔離データでの同期・中断・復元、再起動後の管理領域と権限を確認します。

### 設定 UI の隔離検証

端末の識別、キー入力、画面遷移、PNG の取得には muOS Device Studio を使います。[Toolkit #6](https://github.com/enikumaah1988/muos-rg35xxh-toolkit/issues/6) が扱う隔離配置・復元は、未対応の間は承認された範囲で直接 ADB を使用できます。

設定 UI の検証では新規の一時ランチャーと専用管理領域を作り、架空の17範囲と空の認証ファイルを使います。同期実行は試験ランチャー側で停止します。前後で本番アプリ・本番と試験の設定・既存17範囲の同期状態を SHA-256 で比較し、一時ランチャーと管理領域だけを取り除きます。実アカウントの接続表示は架空の API 応答で、端末上のローカル試験表示は Device Studio で確認します。

[muOS の保存先](https://muos.dev/docs/infrastructure/storage) · [標準ランチャーの契約](https://community.muos.dev/t/application-runner/1282)
