# 外食チェーンお得まとめ (`gourmet-deals`)

日本の外食チェーンの割引・クーポン・キャンペーン情報を自動収集・検証し、GitHub Pages で公開するプロジェクトです（千葉・海浜幕張のファミリー向け）。

- **公開ページ**: https://tonpe3141-ctrl.github.io/gourmet-deals/
- **連携用データ (JSON)**: https://tonpe3141-ctrl.github.io/gourmet-deals/data.json
- **自動更新**: 毎週木曜 18:44 JST（Antigravity 定期タスク）

## ディレクトリ構成
- `template/index.html`: UI テンプレート（クーポン券カード・絞り込み・検索・お気に入り保存）
- `scripts/deals.py`: `prepare` / `build`（スキーマ検証・`node --check` 構文検証）/ `publish` スクリプト
- `TASK.md`: 定期更新の実行手順書
- `docs/`: GitHub Pages 公開ファイル（`index.html`, `data.json`）
