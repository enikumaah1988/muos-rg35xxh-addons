# Google Drive Sync（GDriveSync / ADD-01）

RG35XX H / muOS Andromeda 2606.0 向けの手動双方向 Google Drive 同期アプリです。標準アプリ一覧の **GDriveSync** から起動します（**Andromeda 2606.0 版開発完了・本番導入済み**：製品基準 `1c722388` / [PR #65](https://github.com/enikumaah1988/muos-rg35xxh-addons/pull/65)、本番対象 95 登録 / 29 有効、安定運用・保守フェーズ。Supernova 対応は独立した次期工程）。

## 開発ドキュメント（正本・AI / 開発者入口）

- **[開発ドキュメント索引・管理規程](docs/README.md)**（全資料の棚卸し・推奨読込順序・新旧区分）
- **[要件定義](docs/REQUIREMENTS.md)**（開発目的・機能/非機能要件・本番範囲と将来構想の境界）
- **[アーキテクチャ設計](docs/ARCHITECTURE.md)**（システム/モジュール構成・同期・Pickles・S1・排他復旧）
- **[UI・UX 設計体系](docs/UI-UX.md)**（UI v1 / v2 / v3 仕様区分・画面構成・変更履歴）
- **[試験・品質管理](docs/TESTING-AND-QA.md)**（20 試験スイート・PC 描画・UT-SM01・受入実績と区分）
- **[導入・運用・復旧リファレンス](docs/OPERATIONS-AND-RECOVERY.md)**（ZIP ビルド・事前保全・更新配置・非再起動復元）

## 現在地・計画・配布文書

- **[開発引継ぎ（現在地・制約・再開手順）](mvp/HANDOVER.md)**
- **[完成ロードマップ](mvp/ROADMAP.md)**
- **[利用者向け導入・日常利用・復旧ガイド](mvp/README.md)**（配布 ZIP 同梱文書）
- **[開発者向け試験環境と回帰試験](mvp/DEVELOPMENT.md)**
- [初期 640×480 操作プレビュー（参考）](mvp/preview.html)

安全制御と初期試作の出所は [Cloud Sync 保全ブランチのレビュー](https://github.com/enikumaah1988/muos-rg35xxh-addons/blob/f433921f85752691e293488431aaf53d39ca4b0d/cloud-sync/docs/sync-quality-review.md) および [統合実機検証報告（`verify/pr23-28-integrated`）](https://github.com/enikumaah1988/muos-rg35xxh-addons/blob/verify/pr23-28-integrated/cloud-sync/mvp/review-artifacts/INTEGRATED-VERIFICATION-REPORT.md) を参照してください。
