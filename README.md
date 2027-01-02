# muOS Addons for RG35XX H

muOS の標準機能を最大限活用し、標準機能で不足する機能や運用上の利便性を、軽量・シンプル・安全な追加機能で補います。日常の画面確認・遠隔操作は標準の Web Dashboard を優先し、テーマ本体（全アセット複製・第三者素材）や Device Studio の新規維持は対象外とします。

## Google Drive Sync

[Google Drive Sync](cloud-sync/README.md) は RG35XX H 用の手動双方向同期です。既存 Cloud Sync の実装・テスト・設計候補は `consolidate/cloud-sync-draft` ブランチに保全しています。

## Personal Config

非機密の端末設定差分、Supernova 互換最小パッチ、および再構築手順を管理します。

開発対象は RG35XX H、現在の OS 基準は muOS Supernova 2612 Release 2 です。

- [独自日本語翻訳の差分管理（#69）](config/language/README.md)
- [RETRO テーマ Supernova 互換最小差分（#68）](config/theme/retro/README.md)
- [ローカルCodex向け実機棚卸し手順](docs/local-inventory.md)
- [調査資料の索引](docs/research/README.md)
- [Scrappyの画像合成（RETRO向け640×480 Cプリセット・導入と復元）](config/scrappy/README.md)

実機から得た設定を追加する前に、値とファイル名に含まれる個人情報を確認してください。

GitHubでは開発資料と確認済みのソースをPublicで管理します。正式リリースは実機検証と品質確認を終えてから行います。認証情報、個人情報、ROM、BIOS、セーブデータ、ログ、実機バックアップ、端末固有の機密設定はローカルで管理します。第三者素材の登録前には、該当する版・素材の出所、再配布条件、クレジットを確認します。

公開する端末資料は、公開可能な設定差分、環境構成、復元手順に限ります。

[公開用の環境構成・設定差分・復元手順](docs/recovery.md)
