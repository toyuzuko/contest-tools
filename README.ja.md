# contest-tools

[English README](README.md)

`~/GitHub/competitive-programming` 向けの、Python-first な競技プログラミング用ワークフローツールです。

## 目的

`contest-tools` は、従来の `acc` 相当の orchestration 層を置き換えるためのツールです。  
一方で、次の既存資産はそのまま活用します。

- `oj`: sample download、test、submit など judge 依存の処理
- `cplib`: ライブラリ展開と random test 用 helper

## セットアップ

```bash
cd ~/GitHub/contest-tools
uv sync
```

想定している sibling repository:

- `~/GitHub/cplib`
- `~/GitHub/online-judge-tools`
- `~/GitHub/competitive-programming`

## 基本の使い方

最小の流れは `new -> test -> submit` です。

```bash
cd ~/GitHub/competitive-programming/contests
uv run ct new abc999

cd ~/GitHub/competitive-programming/contests/abc999/A
$EDITOR main.py
uv run ct test
uv run ct submit
```

## コマンド

### `ct new`

- `uv run ct new <contest>`
  - contest scaffold を作ります。
  - 既定で sample case を取得し、`problem.ja.md` と `problem.en.md` も生成します。
  - task set は contest id に応じた典型値を使い、`--tasks` で上書きできます。
- 同じホストへのページ・サンプル取得には1秒以上の間隔を空けます（`ct add`・`ct fetch` も共通）。HTTP 429 時は5・10・20・40秒待って最大4回再試行し、ページ取得では `Retry-After` がそれより長い待機を指定していれば従います。
- `--no-tests`
  - sample download を省略します。
- `--no-statements`
  - 問題文 markdown 生成を省略します。
- `--ai-submission allowed --ai-notes "..."`
  - 生成する `contest.cp.json` に `ai_policy` を同時に書きます。
- `--allow-ai --ai-solve-all`
  - 作成した全 task に対して batch AI 生成を走らせます。
- `--allow-ai --ai-solve-all --test`
  - sample test と失敗時の再生成まで行います。
- `--allow-ai --ai-solve-all --test --submit`
  - AI 生成後に提出まで行います。
  - `--ai-submission allowed` と `SUBMIT-AI-TO-ATCODER` の確認が必要です。
- batch 実行では、ある task が失敗してもその task を記録して次へ進みます。最後に成功 task と失敗 task の要約を表示します。

### `ct add`

- `uv run ct add <task>...`
  - 既存 contest に task directory を追加します。
- `ct add`, `ct fetch`, `ct open`
  - `contest.cp.json` を優先し、なければ `contest.acc.json` を読みます。

### `ct fetch`

- `uv run ct fetch [task]...`
  - 問題文や sample case を再取得します。
- task dir の中でラベル省略なら、現在の task だけを対象にします。

### `ct open`

- `uv run ct open <task>`
  - task path や file path を表示します。
- `--open`, `--reveal`, `--code`
  - macOS の `open`, Finder reveal, VS Code を呼べます。
- `--layout NAME`
  - `contest-tools.toml` に書いた layout command を実行できます。
  - task dir で使う場合は task label を省略できます。

### `ct ahc run`

- `uv run ct ahc run`
  - AHC 向けに `tools/in` 配下の入力をまとめて実行します。
  - task dir の下に公式配布の `tools/` を展開してある前提です。
  - ローカルの `vis` バイナリを再利用またはビルドし、結果を `.ct-ahc/` に集計します。
- `uv run ct ahc run --parallel`
- `uv run ct ahc run --parallel 8`
  - AHC 入力を並列実行します。`--parallel` 単体なら worker 数を自動選択します。
- `uv run ct ahc run --objective minimize`
  - best/worst 判定を maximize ではなく minimize に切り替えます。
- `uv run ct ahc run --columns case,score,elapsed,temp,iter`
  - 標準エラーから拾った追加メトリクスを表示します。
  - `main.py` から `ct-ahc: temp=1.25 iter=7` のように出力してください。
- `uv run ct ahc run --web-visualizer-url https://img.atcoder.jp/...`
  - web visualizer 向けに平坦な出力ディレクトリを `.ct-ahc/.../web-vis/outputs` に作ります。
  - documented な `Select File` の流れに合わせた構成です。
- `uv run ct ahc run --web-visualizer-url https://img.atcoder.jp/... --open-web-visualizer`
  - さらに既定ブラウザで visualizer URL を開きます。
- AHC batch artifact
  - 各 run の case 別出力、visualizer log、`summary.json` は `.ct-ahc/runs/...` に保存します。
  - `.ct-ahc/latest.json` から最新 batch の summary を辿れます。

### `ct test`

- `uv run ct test`
  - `oj` で sample test を走らせます。
- `uv run ct test --submit`
  - 全 sample 通過後に `ct submit` を自動で呼びます。
- `uv run ct test --submit --watch`
  - 自動 submit 後に最終結果まで待ちます。
- `uv run ct test -e 1e-6`
  - `oj test -e` をそのまま使って、絶対誤差または相対誤差が指定値以内なら正解として扱います。
- `uv run ct test --judge-command ./spj.py`
  - `oj test --judge-command` をそのまま使って special judge で判定します。
  - `spj.py` は `input.txt actual-output.txt expected-output.txt` を受け取る実行可能スクリプトにしてください。
  - `random init` の `judge.py` とは用途が違うので、別名にするのを勧めます。
- `uv run ct test --interactive-judge "python3 interactive_judge.py"`
  - `oj test-reactive` を使って interactive judge と接続します。
  - これは standard I/O で会話する judge 用で、special judge とは別です。
  - `--judge-command` や `--error` とは併用できません。
- `uv run ct test --ahc`
  - 旧来の AHC batch 実行の互換 alias です。
  - 新しい AHC 作業では `ct ahc run` を優先してください。
- `cplib` 展開が必要な場合
  - `submit.py` などの展開後 artifact を作ってテストします。
  - 自動 submit でもそのテスト済み artifact を使います。
- macOS で `pbcopy` があれば、テストした artifact を clipboard に送ります。

### `ct submit`

- `uv run ct submit`
  - `oj submit` の best-effort wrapper です。
- `uv run ct submit --dry-run`
  - 実際には提出せず、解決した URL とコマンドだけ確認します。
- `uv run ct submit --watch`
  - submit 後に最終結果まで待ちます。
- metadata から task URL を解決し、無ければ標準的な AtCoder URL を推定します。
- submit 出力から submission URL を検出できた場合、`.ct-submit/latest.json` に保存します。

### `ct status`

- `uv run ct status`
  - 直近の保存済み提出の状態を 1 回だけ確認します。
- 既定では `.ct-submit/latest.json` を使い、必要なら `--url` で上書きできます。

### `ct watch`

- `uv run ct watch`
  - 直近の保存済み提出を polling して終了まで待ちます。
- 既定では `.ct-submit/latest.json` を使い、必要なら `--url` で上書きできます。

### `ct expand`

- `uv run ct expand`
  - `cplib` import を `submit.py` に展開します。

### `ct random`

- `uv run ct random init`
  - random test 用 helper を作ります。
- `uv run ct random test`
  - `tester.py` を実行します。
  - 必要なら CLI から設定を上書きできます。
- `ct random` は opt-in です。helper は要求したときだけ作ります。

### `ct main`

- `uv run ct main new`
  - 新しい `main.py` を作ります。必要なら現在の `main.py` を保存できます。
- `uv run ct main save [name]`
  - 現在の `main.py` を保存だけします。
- `uv run ct main list`
  - 現在の `main.py` と保存済み実装の一覧を出します。
- `uv run ct main delete <selector>`
  - 保存済み実装を 1 つ削除します。
- `uv run ct main purge`
  - 保存済み実装をすべて削除します。
- `uv run ct main use <selector>`
  - 保存済み実装を `main.py` に切り替えます。
- 保存済み実装は各 task dir の `.ct-main/` に置きます。
- 保存時の名前でも timestamp 風 id でも選択できます。
- `ct main new` と `ct main use` には `--save-current ask|always|never` があります。

### `ct auth`

- `uv run ct auth check`
  - 現在の cookie で `oj` が AtCoder にアクセスできるか確認します。
- `uv run ct auth login`
  - 既定ではブラウザ経由で `oj login` を実行します。
- `uv run ct auth import-cookie`
  - `aclogin` が入っていればブラウザ session cookie を `oj` 用 cookie に取り込みます。
- contest metadata と問題文の取得も、利用可能なら同じ `oj` の cookie jar を再利用します。
- 必要なら `CONTEST_TOOLS_COOKIE_PATH` で cookie jar を上書きできます。

### `ct doctor`

- `uv run ct doctor`
  - workspace, `cplib`, `oj`, expander, template 設定などを確認します。

## AI 解答生成

AI 機能は、AI 使用が明示的に許可された contest でのみ使ってください。

単発で使う基本形:

```bash
cd ~/GitHub/competitive-programming/contests/awc001/A
uv run ct ai solve --allow-ai
uv run ct ai solve --allow-ai --test
uv run ct ai solve --allow-ai --test --submit --allow-ai-submit --submit-dry-run
uv run ct ai solve --allow-ai --test --submit --allow-ai-submit --watch --retry-on-verdict
```

contest ルートからまとめて走らせる場合:

```bash
cd ~/GitHub/competitive-programming/contests/awc001
uv run ct ai solve --all --allow-ai --test
uv run ct ai solve --all --allow-ai --test --parallel
uv run ct ai solve --all --allow-ai --test --parallel 4
uv run ct ai solve --all --allow-ai --test --submit --allow-ai-submit --watch --retry-on-verdict
```

主な挙動:

- `ct ai solve` は既定で `ai.main.py` を生成し、既存の `main.py` は上書きしません。
- 生成された `ai.main.py` の先頭には、provider, model, contest, task, 生成時刻などの安全なメタ情報コメントを付けます。
- AI が `ct-ai-test` を返した場合は、メタ情報の後ろを `#--------------------------------------------` で区切って test directive を保存します。
- 問題文は `problem.en.md` を優先し、無ければ `problem.ja.md` を読みます。
- 実行には `--allow-ai` が必須で、`ALLOW-AI-CODEGEN` の入力確認を求めます。
- submit には `--allow-ai-submit` が追加で必要で、`contest.cp.json` に `ai_policy.submission = "allowed"` が必要です。
- submit 前には `SUBMIT-AI-TO-ATCODER` の入力確認を求めます。
- sample test に失敗したときは、その出力を次の prompt に戻して再生成できます。
- `ct-ai-test` が `mode: float` を宣言した場合は、その誤差を使って自動 test を走らせます。
- `ct-ai-test` が `mode: special_judge` または `mode: interactive` を宣言した場合は、必要な `spj.py` または `interactive_judge.py` を追加生成してから自動 test を走らせます。
- 禁止 import などの safety check に失敗した場合も、その内容を返して再生成します。
- Ollama で生成が timeout した場合は、その時点までの部分出力と timeout 情報を返して再生成します。
- `--watch --retry-on-verdict` を使うと、提出後に最終 verdict まで待ち、`WA`, `TLE`, `RE` なら hidden judge の結果を返して再生成します。
- 生成コードには簡易な静的 safety check をかけます。これは補助的な防御であり、完全な sandbox ではありません。
- `ct ai solve --all` を contest ルートで使うと、既存 task 全体に対して同じ batch AI 実行を行えます。
- `--parallel` を付けると batch AI 実行を task 単位で並列化できます。`--parallel` 単体は自動 worker 数、`--parallel N` は最大 `N` 並列です。
- Ollama では効果が薄いことが多いですが、OpenAI API のような外部 provider では有効です。

batch 実行:

```bash
cd ~/GitHub/competitive-programming/contests
uv run ct new awc001 --allow-ai --ai-submission allowed --ai-solve-all --test --submit
uv run ct new awc001 --allow-ai --ai-solve-all --parallel
```

- `ct new --allow-ai --ai-solve-all`
  - 作成した全 task に対して AI 生成をまとめて走らせます。
- `ct new --allow-ai --ai-solve-all --test`
  - sample test と失敗時の再生成まで行います。
- `ct new --allow-ai --ai-solve-all --test --submit`
  - submit まで行います。
- `ct ai solve --all --allow-ai`
  - contest ルートで既存 task 全体に対して batch AI 生成を走らせます。
- `ct ai solve --all --allow-ai --test`
  - sample test と失敗時の再生成まで行います。
- `ct ai solve --all --allow-ai --test --submit`
  - submit まで行います。
- task ごとに独立して処理し、失敗した task は記録して次へ進みます。
- `--parallel` は `ct new --ai-solve-all` と `ct ai solve --all` の両方で使えます。

## ローカル test suite

```bash
uv run pytest -q
```

## テンプレート設定

workspace root に `contest-tools.toml` を置くと、テンプレートを上書きできます。

```toml
[templates]
directory = ".contest-tools/templates"
main = ".contest-tools/templates/main.py"
tester = ".contest-tools/templates/tester.py"

[submit]
python_interpreter = "pypy"
python_version = "auto"
wait = 0.0
open = false
yes = true
guess = true

[ai]
default_provider = "openai"
default_model = "gpt-5.4-mini"
output = "ai.main.py"
max_attempts = 1
max_submission_attempts = 1
watch_interval = 2.0
submission_retry_verdicts = ["WA", "TLE", "RE"]
request_timeout = 300

[ai.openai]
api_key_env = "OPENAI_API_KEY"

[ai.omlx]
base_url = "http://localhost:8000/v1"
model = "Qwen3.8-Flash-Next-oQ4e-mtp"
api_key = ""

[ai.ollama]
base_url = "http://localhost:11434"
model = "qwen3-coder:30b"
think = false

[open.layouts.nvim_task]
command = [
  "nvim",
  "-c", "edit {problem_ja_md}",
  "-c", "vsplit {main_py}",
  "-c", "wincmd l",
  "-c", "belowright 15split",
  "-c", "terminal",
  "-c", "startinsert",
]
print_path = false

[switch]
default_layout = "nvim_task"

[switch.layouts.nvim_task]
command = [
  "nvr",
  "--servername", "{env:NVIM}",
  "-cc", "tabonly",
  "-cc", "tcd {task_dir}",
  "-cc", "edit {problem_ja_md}",
  "-cc", "vsplit {main_py}",
  "-cc", "wincmd l",
  "-cc", "belowright 15split",
  "-cc", "terminal",
  "-cc", "startinsert",
]
```

相対 path は workspace root 基準で解決されます。個別キーは `templates.directory` 配下の同名ファイルより優先されます。
`[submit]` の既定値は `ct submit` と `ct test --submit` の両方で使われ、CLI で明示した値があればそちらが優先されます。
`open.default_layout` と `switch.default_layout` を設定すると、それぞれのコマンドで `--layout` を省略できます。
open / switch layout の `command` は文字列配列です。使える placeholder は `{contest_dir}`, `{task_dir}`, `{target}`, `{main_py}`, `{problem_ja_md}`, `{problem_en_md}`, `{submit_py}`, `{generator_py}`, `{judge_py}`, `{naive_py}`, `{tester_py}`, `{nvim_server}`, `{env:VAR_NAME}` です。
`ct switch [contest/]label --layout NAME` は既存のエディタセッションを再利用したいとき向けです。Neovim の terminal から使う場合は `{env:NVIM}` を推奨します。`{nvim_server}` も互換目的で引き続き使えます。
oMLX を使う場合は `ai.default_provider = "omlx"` を指定します。`[ai.omlx] api_key` にキーを直接入力できます。空の場合は、設定済みの `OMLX_API_KEY` 環境変数を使用します。

Ollama の reasoning 対応モデルで考え込みが長い場合は、`[ai.ollama] think = false` を明示し、必要なら `ai.request_timeout` を伸ばしてください。

## AI prompts

[Default prompts and customization / デフォルトとカスタマイズ](docs/ai-prompts.md)
