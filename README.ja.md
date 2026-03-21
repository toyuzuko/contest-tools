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

## コマンド分類

### コンテスト準備

- `uv run ct new <contest>`
  - contest scaffold を作る
- `uv run ct add <task>...`
  - 既存 contest に task directory を追加する
- `uv run ct fetch [task]...`
  - 問題文や sample case を再取得する

### 日常の問題作業

- `uv run ct test`
  - `oj` で sample test を走らせる
  - 全 sample 通過後にそのまま submit することもできる
- `uv run ct expand`
  - `cplib` import を `submit.py` に展開する
- `uv run ct random init`
  - random test 用 helper を必要なときだけ作る
- `uv run ct random test`
  - `tester.py` を実行する。必要なら CLI から設定を上書きできる
- `uv run ct main new`
  - 新しい `main.py` を作る。必要なら現在の `main.py` を保存できる
- `uv run ct main save [name]`
  - 現在の `main.py` を保存だけする
- `uv run ct main list`
  - 現在の `main.py` と保存済み実装の一覧を出す
- `uv run ct main delete <selector>`
  - 保存済み実装を 1 つ削除する
- `uv run ct main purge`
  - 保存済み実装をすべて削除する
- `uv run ct main use <selector>`
  - 保存済み実装を `main.py` に切り替える

### ナビゲーションと診断

- `uv run ct open <task>`
  - task path や file path を表示、または開く
  - さらに、設定した editor layout を起動することもできる
- `uv run ct doctor`
  - ローカル環境の準備状態を確認する

### 認証

- `uv run ct auth check`
  - 現在の cookie で `oj` が AtCoder にアクセスできるか確認する
- `uv run ct auth login`
  - 既定ではブラウザ経由で `oj login` を実行する
- `uv run ct auth import-cookie`
  - `aclogin` が入っていれば、ブラウザの session cookie を `oj` 用 cookie に取り込む

### 提出

- `uv run ct submit`
  - `oj submit` の best-effort wrapper
- `uv run ct status`
  - 直近の保存済み提出の状態を 1 回だけ確認する
- `uv run ct watch`
  - 直近の保存済み提出を polling して終了まで待つ

## 典型的な使い方

コンテスト作成:

```bash
cd ~/GitHub/competitive-programming/contests
uv run ct new abc999
```

task の追加や再取得:

```bash
cd ~/GitHub/competitive-programming/contests/abc999
uv run ct add H
uv run ct fetch
uv run ct fetch A
```

問題を解くとき:

```bash
cd ~/GitHub/competitive-programming/contests/abc999/A
uv run ct test
uv run ct test main.py -e 1e-6
uv run ct test --submit --submit-dry-run
uv run ct expand
uv run ct random init
uv run ct random test --cases 200 --seed 42 --verbose
```

`main.py` を複数保存したいとき:

```bash
uv run ct main new
uv run ct main save
uv run ct main save before-greedy
uv run ct main list
uv run ct main delete before-greedy
uv run ct main purge
uv run ct main use retry-dp
uv run ct main use 20260321-120000 --save-as current-before-switch
```

path や file を開きたいとき:

```bash
cd ~/GitHub/competitive-programming/contests/abc999
uv run ct open A
uv run ct open A --file main.py
uv run ct open A --file main.py --open
uv run ct open A --file main.py --code --no-print-path
cd ~/GitHub/competitive-programming/contests/abc999/A
uv run ct open --layout nvim_task
```

ログイン状態の確認や更新:

```bash
uv run ct auth check
uv run ct auth login
uv run ct auth import-cookie
```

提出:

```bash
cd ~/GitHub/competitive-programming/contests/abc999/A
uv run ct submit --dry-run
uv run ct submit main.py --no-open --wait 0
uv run ct status
uv run ct watch
```

ローカル test suite:

```bash
uv run pytest -q
```

## 挙動メモ

- `ct new` は contest id に応じた典型的な task set を既定で使い、`--tasks` で上書きできます。
- `ct new` は既定で sample case を取得し、`problem.ja.md` と `problem.en.md` も生成します。
- `ct new --no-tests` で sample download を省略できます。
- `ct new --no-statements` で問題文 markdown 生成を省略できます。
- `ct add`, `ct fetch`, `ct open` は `contest.cp.json` を優先し、なければ `contest.acc.json` を読みます。
- `ct random` は opt-in です。random test 用ファイルは明示的に要求したときだけ作ります。
- `ct main` は各 task dir の `.ct-main/` に保存済み実装を置きます。
- 保存済み実装は、保存時の名前でも timestamp 風 id でも選択できます。
- `ct main save` はコマンドラインで名前を渡さない場合、その場で保存名を聞きます。何も入力せず Enter を押すと名前なしで保存されます。
- `ct main new` と `ct main use` は、既存の `main.py` を置き換える前に保存するかを確認します。保存する場合の名前入力は任意で、Enter なら名前なしです。
- `ct main delete <selector>` は、現在の `main.py` には触れずに保存済み実装だけを 1 つ削除します。
- `ct main purge` は `.ct-main/` 配下の保存済み実装をすべて削除します。`--yes` を付けない限り確認します。
- 名前なしの保存は複数あっても構いません。一覧には出ますが、`ct main use` の選択キーにはなりません。
- 空でない保存名は task ごとに一意である必要があり、`20260321-120000` のような archive id 風の名前は使えません。
- `ct main new` と `ct main use` には `--save-current ask|always|never` があり、非対話実行時の挙動を固定できます。
- `ct open` は既定で解決した path を表示し、必要なら macOS の `open` や VS Code も呼べます。
- `ct open` は `contest-tools.toml` に書いた layout command も実行できます。`--layout NAME` を task dir で使う場合は task label を省略できます。
- `ct auth check` と `ct auth login` は `oj login` に委譲しています。
- `ct auth import-cookie` は `aclogin` への optional bridge です。`aclogin` 未導入なら明示的なエラーにします。
- 現在の submit フローは引き続き `oj` の cookie jar に依存しており、通常は `~/Library/Application Support/online-judge-tools/cookie.jar` を使います。
- contest metadata と問題文の取得も、利用可能なら同じ `oj` の cookie jar を再利用します。つまり contest 中でも `ct auth login` 後なら取得できます。
- 必要なら `CONTEST_TOOLS_COOKIE_PATH` で、contest metadata / 問題文取得に使う cookie jar を上書きできます。
- `ct submit` は、submit 出力から AtCoder の submission URL を検出できた場合、`.ct-submit/latest.json` に保存します。
- `ct status` と `ct watch` は既定でその保存済み submission URL を使い、必要なら `--url` で明示指定できます。
- `ct test` は macOS で `pbcopy` があれば、実際にテストした artifact を clipboard に送ります。
  - `cplib` 展開が必要だった場合は、`submit.py` などの提出可能な展開後コードです
  - 展開が不要だった場合は、テストに使った元の script です
- `ct test --submit` を付けると、全 sample case 通過後に自動で `ct submit` を呼びます。
- `ct test` 中に `cplib` 展開が必要だった場合、自動 submit でもそのままテスト済みの展開後 artifact を使います。
- `ct submit` は metadata から task URL を解決し、無ければ標準的な AtCoder URL を推定します。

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

[open.layouts.nvim_task]
command = [
  "nvim",
  "-c", "edit {problem_ja_md}",
  "-c", "vsplit {main_py}",
  "-c", "normal \\\\<Space>tt",
]
print_path = false
```

相対 path は workspace root 基準で解決されます。個別キーは `templates.directory` 配下の同名ファイルより優先されます。
`[submit]` の既定値は `ct submit` と `ct test --submit` の両方で使われ、CLI で明示した値があればそちらが優先されます。
open layout の `command` は文字列配列です。使える placeholder は `{contest_dir}`, `{task_dir}`, `{target}`, `{main_py}`, `{problem_ja_md}`, `{problem_en_md}`, `{submit_py}`, `{generator_py}`, `{judge_py}`, `{naive_py}`, `{tester_py}` です。
