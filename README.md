# dify-chat

Dify の指定したチャットフローに質問を送り、回答を表示するチャット画面のテンプレートです。

プログラムは全業務で共通です。業務ごとの違いは `apps/<業務名>/` だけに置き、業務ごとに 1 つのコンテナを別のポートで動かします。共通部分を直すと、全業務に反映できます。

```
職員のブラウザ
 ├─ https://ホスト名:8443 → 業務 A のコンテナ ─┐
 └─ https://ホスト名:8444 → 業務 B のコンテナ ─┴→ Dify（業務ごとのチャットフロー）
```

仕様は [docs/spec.md](docs/spec.md) にあります。ログイン、質問と回答、会話の一覧・続き・削除、引用元の表示、添付、業務ごとのカスタムに対応しています。

## 新しい業務の画面を作る

1. `apps/sample` をコピーし、業務名（半角の小文字、数字、ハイフン）を付ける

   ```bash
   cp -r apps/sample apps/keiyaku
   ```

2. `apps/keiyaku/branding.toml` で見た目を変え、アイコン画像を同じフォルダーに置く

   | 項目 | 内容 |
   |---|---|
   | `title` | 画面のタイトル |
   | `icon` | アイコン画像（svg / png / jpg / webp） |
   | `welcome` | 会話を始める前に出す文 |
   | `placeholder` | 入力欄に薄く出す文 |
   | `notice` | 入力欄の下の注意書き |
   | `[colors]` | ボタン、背景、左側、文字、質問の吹き出しの色 |

3. `.env.example` を `.env` にコピーし、値を入れる。`APP_ID` はフォルダー名と同じにし、`APP_PORT`、`APP_URL`、`SESSION_SECRET`、`DIFY_APP_API_KEY` は業務ごとに変える
4. Entra ID のアプリ登録に、戻り先 URL `<APP_URL>/auth/callback` を追加する
5. 起動する

   ```bash
   docker compose --env-file apps/keiyaku/.env up -d --build
   ```

利用できる職員を業務ごとに変える場合は、Entra ID のアプリ登録も業務ごとに分けます。

## 運用

- `branding.toml` や証明書を変えたとき: `docker compose --env-file apps/<業務名>/.env restart`
- `.env` を変えたとき: 起動と同じコマンドをもう一度実行する
- ログ: `docker compose --env-file apps/<業務名>/.env logs`。質問と回答は記録しない。フローが失敗した理由は Dify のログで確認する
- 値が足りない、色の形式が違うなどの場合は起動せず、理由がログに出る
- 元ファイルだけが開かない場合は、ログの `source:` の行を見る。`host=` のサーバーにコンテナからつながらなければ、Dify の `FILES_URL` を確認する
- 秘密鍵は、コンテナの利用者（UID 1000）が読める必要がある
- Dify の証明書が庁内の認証局のものなら、その証明書を `apps/<業務名>/ca.pem` に置き、`.env` に `SSL_CERT_FILE=/custom/ca.pem` を加える。この場合、Entra ID への接続にも同じファイルを使うため、一般の認証局の証明書も含めておく

## Dify 側の準備

- チャットボット、チャットフロー、エージェントに対応。ワークフロー型には対応しない
- 開始ノードに必須の入力項目を作らない（画面からは質問文だけを送る）
- 途中で人の入力を待つフローには対応しない
- 引用元を表示するには、アプリの機能で「引用と帰属」をオンにして公開し直す
- 元ファイルを右パネルで開くには、ナレッジの API キーを `.env` の `DIFY_DATASET_API_KEY` に入れる。空なら抜粋だけを表示する
- 添付を使うには、アプリの機能で「ファイルアップロード」をオン（種類は「ドキュメント」、方法は「ローカルアップロード」）にし、開始の次に「テキスト抽出」ノード（入力は `sys.files`）を入れて、結果を回答用 LLM のプロンプトに加える。オフのままなら「添付」ボタンは出ない
- ナレッジの API キーは同じワークスペースの全ナレッジを読める。アプリは、利用者自身の会話で引用された文書だけを返す
- 直前の話を踏まえた質問に答えられない場合は、[以前のブリッジの README](https://github.com/nokaoworks-oss/openwebui-dify-bridge) にある「質問の書き換え」ノードを入れる

## 開発

```bash
python -m venv venv && venv/bin/pip install -r requirements-dev.txt
venv/bin/python -m pytest
venv/bin/python -m tests.dev_server sample   # 偽の Entra ID と Dify で http://localhost:9101 を開く
```

`apps/<業務名>/.env` に `DIFY_APP_API_KEY` を入れておくと、dev_server は `.env` の Dify（実物）につなぎます。ログインは偽物なので、自分の PC での確認にだけ使います。
