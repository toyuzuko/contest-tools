# contest-tools のAIプロンプト

## デフォルトで送る内容

実装は `src/contest_tools/ai.py`。APIキーや `contest-tools.toml` 全文、既存の `main.py`、AGENTS.md、cplib の README・ソースは初回の解答生成プロンプトに含めません。

### 1. System prompt（全プロバイダー共通）

```text
You are writing a complete Python 3 solution for a competitive programming problem.
Return only runnable Python code.
Do not include markdown fences or prose.
Do not read or write files.
Do not access the network.
Do not spawn subprocesses.
The program must read from standard input and write to standard output.
Do not import or use modules or APIs for filesystem, subprocess, or network access such as os, pathlib, shutil, subprocess, socket, urllib, requests, or http.
```

OpenAIでは Responses API の `instructions`、Ollamaでは `/api/generate` の `system`、oMLXでは `/chat/completions` の system メッセージに設定します。

### 2. User prompt の解答生成指示

```text
Solve the following competitive programming problem in Python 3.
The solution must be complete and efficient enough for contest submission.
If ordinary exact-match local testing is enough, do not include any ct-ai-test block.
Add a ct-ai-test block only when local testing needs floating-point tolerance or a custom judge.
Use one of the following exact formats only when needed:
# ct-ai-test:
# mode: normal
or omit the ct-ai-test block entirely for the normal case.
or
# ct-ai-test:
# mode: float
# error: 1e-6
or
# ct-ai-test:
# mode: special_judge
or
# ct-ai-test:
# mode: interactive
Do not include the special judge or interactive judge implementation in the main solution code.
```

続いて `Problem statement:` と問題文全文を追加します。`problem.en.md` があれば英語版を使い、なければ `problem.ja.md` を使います。さらに `test/sample-*.in` と対応する `.out` の組をファイル名順に `Samples:` セクションへ追加します。問題文にもサンプルが含まれる場合は重複します。

```text
Problem statement:
<問題文>

Samples:
Sample 1 input:
<入力>
Sample 1 output:
<出力>
...
```

### 3. 再試行

生成タイムアウト（現在はOllamaの部分応答対応）、生成コード検証失敗、ローカルテスト失敗、提出後の再試行では、解答生成の基本プロンプトに次を追加します。API全体の通信失敗・HTTPエラーは、この再試行処理とは別です。

```text
Previous attempt <attempt> failed <failure_label>.
Revise the solution and return only corrected runnable Python code.
Keep the code concise and avoid long explanatory comments or step-by-step reasoning in comments.

Previous code:
<直前の生成コード>

Feedback:
<失敗情報>
```

毎回過去の会話全体を送るのではなく、問題と直前のコード・フィードバックから再構成します。

### 4. 補助ジャッジ

`ct-ai-test` が `special_judge` または `interactive` の場合、別リクエストでジャッジを生成します。指示は次の形です。

```text
Write <role> for the following competitive programming problem in Python 3.
Return only runnable Python code.
Do not include markdown fences or prose.
Do not read or write unrelated files.
Do not access the network.
Do not spawn subprocesses.
<interface>

Main solution code:
<生成した解答>

Problem statement:
<問題文>
```

special_judge の role は `a special judge executable script named spj.py`、interface は次のとおりです。

```text
The script will be invoked as:
python3 spj.py input.txt actual-output.txt expected-output.txt
Read those three files, validate the output, and exit with status 0 for accepted and non-zero for rejected.
```

interactive の role は `an interactive judge executable script named interactive_judge.py`、interface は次のとおりです。

```text
The script will be invoked as the judge side of oj test-reactive.
Communicate only through standard input and standard output.
Exit with status 0 only when the interaction succeeds.
```

現状、補助ジャッジにも共通system指示が適用されます。special_judge のファイル読み込み要求とsystemの禁止指示には矛盾が残っています。この変更では補助ジャッジの挙動は変更していません。

## プロンプトの差し替え・追記

UTF-8のMarkdownファイルで設定します。通常は既存のテスト形式指示を保持する `append.md` を使います。初期状態ではファイルを作らず、従来のプロンプトのまま動きます。

| 適用範囲 | 配置ディレクトリ |
|---|---|
| ユーザー全体 | `~/.config/contest-tools/prompts/`（`XDG_CONFIG_HOME` 設定時はその配下） |
| 作業リポジトリ全体 | `<workspace>/.ct-ai/` |
| コンテスト | `<workspace>/contests/<contest>/.ct-ai/` |
| 問題 | `<workspace>/contests/<contest>/<task>/.ct-ai/` |

各ディレクトリで次のファイルを読みます。

- `prompt.md`：user prompt 冒頭の「解答生成指示」を置き換えます。下位の範囲ほど優先します。
- `append.md`：追加指示です。上表の順にすべて連結します。下位の `prompt.md` があっても上位の追記は残ります。

問題文・サンプルは置換後も必ず付与します。system指示、コード検証、補助ジャッジのプロンプトは変更しません。Markdownはそのまま文字列として挿入し、テンプレート展開や参照先ファイルの自動読み込みはしません。

例えば、問題ディレクトリで次を実行します。

```sh
mkdir -p .ct-ai
printf '%s\n' '優先度付きキューを使い、各要素が高々1回だけ削除される実装にしてください。' > .ct-ai/append.md
uv run ct ai prompt
```

一時的に止める場合は、そのMarkdownを別名に変更します。これらのファイルのGit追跡方針は自動変更しません。

### 1回の実行だけ変更

環境変数でUTF-8ファイルを指定できます。既存ファイルや設定を変更しません。

```sh
CT_AI_PROMPT_APPEND_FILE=/tmp/hint.md uv run ct ai prompt
CT_AI_PROMPT_APPEND_FILE=/tmp/hint.md uv run ct ai solve --allow-ai --confirm-execute ALLOW-AI-CODEGEN --test --no-submit --no-copy
```

`CT_AI_PROMPT_FILE` は最優先の冒頭指示の置換、`CT_AI_PROMPT_APPEND_FILE` は最後の追記です。両方同時に指定できます。相対パスはコマンド実行時のカレントディレクトリから解決します。明示したファイルが存在しない場合はエラーにします。

`--all` にも同じ環境変数が適用され、各問題固有のファイルも読み込みます。解答再試行でも読み込むため、実行中はファイルを編集しないでください。

### 送信内容の確認

```sh
uv run ct ai prompt --task-dir contests/abc451/C
uv run ct ai prompt --task-dir contests/abc451/C > /tmp/resolved-prompt.md
```

初回送信のsystem・user promptを表示します。APIキーは不要で、API通信・コード生成・提出は行いません。再試行時に追加される失敗情報や補助ジャッジのプロンプトは表示対象外です。

## cplib 連携の方針（未実装）

現状、cplibの説明やAPI一覧はモデルへ渡しません。ただし `from cplib... import ...` 自体は生成コード検証で禁止されておらず、この作業環境ではeditableインストールと既存の提出用展開処理があります。

手動では、使いたいモジュールの正確なimport、シグネチャ、短い利用例を `append.md` に記述できます。READMEへのパスを書くだけでは内容はモデルに届きません。

自動化は段階的な参照選択が適しています。

1. cplibトップREADMEと分野・モジュールの短い索引を問題文とともに渡し、必要なモジュール名を構造化形式で選択させる。
2. 許可したモジュール名だけを解決し、該当分野READMEの必要な節、公開APIのシグネチャ・docstring、代表的なテスト例を取り出す。
3. 取り出した情報と正確なimportパスを解答生成プロンプトへ追加する。1回の選択数・入力トークン予算に上限を設ける。
4. import解決、単一ファイルへの展開、サンプルテストを検証し、不明なAPIがあれば必要部分だけ追加取得する。

トップREADMEだけでは全APIの仕様は分かりません。一方、分野READMEにはシグネチャや計算量の表があるため、節単位で絞る価値があります。ソースが必要な場合もモジュール全件を渡すのではなく、選択したAPIと関連定義に限定します。

実装時は、モデルに任意のファイルパスを読ませず、公開版cplib内の索引から選択させます。FastIOはPyPyを要する点、API変更による索引の陳腐化、展開後の動作、モデルごとのコンテキスト予算も考慮が必要です。今回、自動選択やcplibファイルの自動送信は追加していません。
