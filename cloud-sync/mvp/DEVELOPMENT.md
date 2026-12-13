# 開発者向け試験環境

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

Pickles アーカイブを空の隔離先に展開して調査する場合は `python3 pickles_bundle.py <pickles.tar> <新規復元先> --sha256 <照合値>` を使います。

実機試験では標準メニューからの起動と終了、640×480・日本語・物理ボタン、実マウントと保存先、エミュレータ実行中の停止、隔離データでの同期・中断・復元、再起動後の管理領域と権限を確認します。

[muOS の保存先](https://muos.dev/docs/infrastructure/storage) · [標準ランチャーの契約](https://community.muos.dev/t/application-runner/1282)
