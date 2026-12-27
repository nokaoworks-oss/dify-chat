# dify-chat

Dify の指定したチャットフローに質問を送り、回答を表示するチャット画面のテンプレートです。

1 つのコンテナで全業務の画面を動かします。業務ごとの違いは `apps/<業務名>/` だけに置き、フォルダーを追加すると画面が増えます。職員は画面の「チャットを切り替え」から他の業務へ移れます。ログインは全業務で共通です。

```
職員のブラウザ ─ https://ホスト名:8443/<業務名>/ → このアプリ → Dify（業務ごとのチャットフロー）
```

仕様は [docs/spec.md](docs/spec.md) にあります。ログイン、質問と回答、会話の一覧・続き・削除、引用元の表示、添付、業務の切り替え、業務ごとのカスタムに対応しています。

## 最初の準備（サーバーで 1 回だけ）

1. `.env.example` を `.env` にコピーし、値を入れる（ポート、メモリの上限、証明書、Entra ID、Dify の URL、ナレッジの API キー）
2. Entra ID のアプリ登録に、戻り先 URL `<APP_URL>/auth/callback` を追加する。業務を増やしても追加は不要
3. 起動する

   ```bash
   docker compose up -d --build
   ```

## 新しい業務の画面を追加する

1. `apps/sample` をコピーし、業務名（半角の小文字、数字、ハイフン）を付ける。業務名は URL に使われる

   ```bash
   cp -r apps/sample apps/keiyaku
   ```

2. `apps/keiyaku/branding.toml` で見た目を変え、アイコン画像を同じフォルダーに置く

   | 項目 | 内容 |
   |---|---|
   | `title` | 画面のタイトル。切り替えの一覧にも出る |
   | `icon` | アイコン画像（svg / png / jpg / webp） |
   | `welcome` | 会話を始める前に出す文 |
   | `placeholder` | 入力欄に薄く出す文 |
   | `notice` | 入力欄の下の注意書き |
   | `reference_pattern` | 回答の中で押せるようにする条番号などの形（正規表現）。例: `'第\d+条(の\d+)?'`。使わないなら `''` |
   | `[colors]` | ボタン、差し色、左側、文字、質問の吹き出しなどの色。左側は濃い色、差し色は明るい色にする |
   | `[limits]` | 質問の文字数、1 人が同時に回答を作成できる数、右パネルで表示する docx / xlsx / pptx の大きさ、会話の保存日数 |

3. `apps/keiyaku/.env.example` を `.env` にコピーし、チャットフローの API キーを `DIFY_APP_API_KEY` に入れる

これで `<APP_URL>/keiyaku/` が開けます。再起動は不要です。開いたままの画面では、再読み込みすると切り替えの一覧に出ます。設定がそろうまで（`.env` が無い `sample` を含む）は一覧に出ません。

一覧はフォルダー名の順に並び、`<APP_URL>/` を開くと先頭の業務に移ります。ログインできる職員は全業務の画面を使えます。使える職員を業務ごとに分けたい場合は、このフォルダーごと別に用意し、別のポートと Entra ID のアプリ登録で動かします。

## 運用

- 業務の設定を変えたとき: 再起動は不要。画面を再読み込みすると反映される
- 業務をやめるとき: `apps/<業務名>/` を別の場所へ移す
- 共通の `.env` を変えたとき: `docker compose up -d`。証明書を変えたとき: `docker compose restart`
- ログ: `docker compose logs`。質問と回答は記録しない。フローが失敗した理由は Dify のログで確認する
- 追加した業務が出てこない場合は、ログの `apps:` の行に理由が出る。使用中の業務の設定を誤った場合は、直すまで前の設定で動く（再起動すると一覧から消える）
- 元ファイルだけが開かない場合は、ログの `source:` の行を見る。`host=` のサーバーにコンテナからつながらなければ、Dify の `FILES_URL` を確認する
- ログインの拒否や、別の画面からの操作の拒否は、ログの `denied:` と `login:` の行に出る
- ログアウトの記録はアプリのメモリに持つため、再起動すると消える（ログインの期限の 8 時間は変わらない）
- 部品を更新するときは `requirements.txt` と `Dockerfile` の版を上げ、テストを実行してから作り直す
- 秘密鍵と `apps/` の中のファイルは、コンテナの利用者（UID 1000）が読める必要がある
- Dify の証明書が庁内の認証局のものなら、その証明書を `apps/ca.pem` に置き、`.env` に `SSL_CERT_FILE=/apps/ca.pem` を加える。この場合、Entra ID への接続にも同じファイルを使うため、一般の認証局の証明書も含めておく

## Dify 側の準備

- チャットボット、チャットフロー、エージェントに対応。ワークフロー型には対応しない
- 開始ノードに必須の入力項目を作らない（画面からは質問文だけを送る）
- 途中で人の入力を待つフローには対応しない
- 引用元を表示するには、アプリの機能で「引用と帰属」をオンにして公開し直す
- 元ファイルを右パネルで開くには、ナレッジの API キーを共通の `.env` の `DIFY_DATASET_API_KEY` に入れる。空なら抜粋だけを表示する
- 添付を使うには、アプリの機能で「ファイルアップロード」をオン（種類は「ドキュメント」、方法は「ローカルアップロード」）にし、開始の次に「テキスト抽出」ノード（入力は `sys.files`）を入れて、結果を回答用 LLM のプロンプトに加える。オフのままなら「添付」ボタンは出ない
- ナレッジの API キーは同じワークスペースの全ナレッジを読める。アプリは、利用者自身の会話で引用された文書だけを返す
- 直前の話を踏まえた質問に答えられない場合は、[以前のブリッジの README](https://github.com/nokaoworks-oss/openwebui-dify-bridge) にある「質問の書き換え」ノードを入れる

### 負荷と保存期間の設定（Dify 側）

次の制限はアプリに作らず、Dify の設定を使います。初期値では同時実行数と保存期間に制限がありません。Dify 1.20.0 では `docker/envs/core-services/api-worker.env` に次のように書き、`docker compose up -d` で反映します。

```
APP_DEFAULT_ACTIVE_REQUESTS=10
WORKFLOW_LOG_CLEANUP_ENABLED=true
WORKFLOW_LOG_RETENTION_DAYS=10
```

| 制限 | Dify の設定 |
|---|---|
| 1 つのフローを同時に実行できる数 | `APP_DEFAULT_ACTIVE_REQUESTS`（全フロー共通、0 は無制限）。超えると、画面に「ただいま混み合っています」と出る |
| 1 回の実行時間 | `APP_MAX_EXECUTION_TIME`、`WORKFLOW_MAX_EXECUTION_TIME`（秒） |
| 添付の大きさと個数 | `UPLOAD_FILE_SIZE_LIMIT`（MB）、`WORKFLOW_FILE_UPLOAD_LIMIT`、アプリの機能の「ファイルアップロード」 |
| 実行記録（質問文を含む）の保存期間 | `WORKFLOW_LOG_CLEANUP_ENABLED=true`、`WORKFLOW_LOG_RETENTION_DAYS`（日） |

保存期間の設定は、同じ Dify の全フローに効き、**会話の履歴も消します**。毎日 2 時に、期間を過ぎた質問が 1 つでもある会話は、最近も使っていても会話ごと消えます。つまり、チャット画面の過去の会話は、最初の質問から `WORKFLOW_LOG_RETENTION_DAYS` の日数で見られなくなります。期限を設けない場合は `WORKFLOW_LOG_CLEANUP_ENABLED=false` にします。

保存期間を業務ごとに変えるときは、次の 2 つを組み合わせます。

| 設定 | 対象 | 数え始め | 消えるもの |
|---|---|---|---|
| Dify の `WORKFLOW_LOG_RETENTION_DAYS` | 全フロー共通 | 最初の質問 | 会話と実行記録 |
| `branding.toml` の `history_days` | その業務だけ | 最後に使った日 | 会話だけ |

- Dify の値を最も長く残したい業務に合わせ、短くしたい業務だけ `history_days` を指定する。Dify より長い値を書いても、延びない
- `history_days` による削除は、本人がその業務の画面を開いたときに 50 件ずつ行う。開かない人の会話は、Dify の期限まで残る
- どちらも元には戻せない。日数を短くすると、超えた分は次の実行で消える

### Dify を更新するとき

このアプリの部品は専用のコンテナの中だけで使うため、版を固定していても Dify の更新には影響しません。Dify の API や動作が変わると影響を受けるので、更新後に次を確認します。

- 質問と回答、停止、会話の一覧と削除、引用元を開く、添付
- 同時実行の上限を超えたときに「ただいま混み合っています」と出るか（Dify の応答の文で見分けている）
- 添付できる種類（`app/dify.py` の `FILE_TYPES` は、Dify 1.20 の一覧を写したもの）
- 上の設定項目の名前と動作

動作を確認した版は 1.20.0 です。

## 開発

```bash
python -m venv venv && venv/bin/pip install -r requirements-dev.txt
venv/bin/python -m pytest
venv/bin/python -m tests.dev_server   # 偽の Entra ID と Dify で http://localhost:9101 を開く
```

`apps/<業務名>/.env` に `DIFY_BASE_URL` と `DIFY_APP_API_KEY` を入れておくと、dev_server のその業務は実物の Dify につながります。ログインは偽物なので、自分の PC での確認にだけ使います。

「プレビューの確認」は偽の Dify につながり、「引用して」と送ると `tests/samples/` のダミー（CSV、HTML、Excel、PDF、PowerPoint、Word）を右パネルで開けます。会話一覧には、`tests/samples/answers/` の見本（スライド、表、図など）が最初から入っています。
