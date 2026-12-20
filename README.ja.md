# contest-tools

[English README](README.md)

**公開目的と生成AIの利用**

contest-tools の開発には生成AIを使用しました。[AtCoderの生成AI対策ルール](https://info.atcoder.jp/entry/llm-rules-ja)を踏まえ、コンテスト開始前にどのコードが公開されていたかを第三者が確認できるようにすることが、このリポジトリの主な公開目的です。

解答やテスト用コードを生成するAI機能は、既定で無効です。利用前に、参加するコンテストの最新ルールを確認してください。

AtCoder の問題準備、解答の編集、テスト、提出、復習をターミナルから行う Python 3.11 用 CLI です。ジャッジとの通信には [online-judge-tools](https://github.com/online-judge-tools/oj)、コード展開とランダムテストには [cplib](https://github.com/toyuzuko/cplib) を使います。

## セットアップ

macOS または Linux で Git と [uv](https://docs.astral.sh/uv/getting-started/installation/) を用意し、任意の親ディレクトリで次を実行します。`expander.sh` と関連スクリプトを使うため、**contest-tools の隣に cplib を置いてください**。公開版の `oj` は uv がインストールします。

Ubuntu で PyPy 用のビルド済みパッケージがない場合、`uv sync` はソースからビルドします。`lxml` の開発用パッケージは `sudo apt-get update && sudo apt-get install build-essential libxml2-dev libxslt1-dev zlib1g-dev` で導入できます。`rpds-py` もビルドする場合は、[Rust と Cargo](https://rustup.rs/) の最新安定版も用意してください。

```bash
git clone https://github.com/toyuzuko/cplib.git
git clone https://github.com/toyuzuko/contest-tools.git
cd contest-tools
uv sync --locked
source .venv/bin/activate
mkdir -p ../competitive-programming
cp -n contest-tools.example.toml ../competitive-programming/contest-tools.toml
cd ../competitive-programming
ct doctor
```

`competitive-programming` は自分の解答を置く作業ディレクトリの例です。既存のディレクトリも使えます。`cp -n` は既存の設定を保持します。次回からは作業ディレクトリで `source ../contest-tools/.venv/bin/activate` を実行すれば `ct` が使えます。既定の PyPy 3.11 に加え、CPython 3.11 では `uv sync --locked --python cpython@3.11` を使えます。

- [設定例](contest-tools.example.toml)では提出前に確認します。AI 解答生成は既定で無効です。認証には環境変数を使い、作業ディレクトリ側の `.gitignore` にも `contest-tools.toml`、`.env`、`cookie.jar`、`.ct-submit/`、`.ct-main/`、`.ct-ahc/`、`.ct-local/` を追加してください。設定には外部コマンドや API の接続先を指定できるため、信頼できるものだけを使ってください。
- macOS は `open` と `pbcopy`、Linux のデスクトップ環境では `xdg-open` を使います。Linux の `--reveal` は親ディレクトリを開きます。`pbcopy` がなければ自動コピーを省略します。`--code` には VS Code の `code` コマンドが必要です。Windows では WSL を想定しています。
- 独自の展開ツールを使う場合は `CPLIB_EXPANDER` に実行ファイルを指定し、`[submit]` の `cplib_source_url` を展開後のコードに記載される公開 HTTPS URL に合わせてください。設定は提出前の出典照合に使います。コードに URL を追加するのは展開ツール側です。
- 開発時のテストは `contest-tools/` で `uv run --locked pytest -q` を実行します。CI では公開版の依存関係でテストし、Gitleaks で秘密情報を検査します。

## ワークスペース直下から使う

`competitive-programming/` 直下から `ct new abc999` を実行すると、既定では `contests/abc999/` に作成します。`contests/` への移動は不要です。既存の問題は `ct open abc999/A --code` で開けます。

### 対話モード

ワークスペース直下で `ct shell --code` を実行すると、VS Code で解答を編集しながら同じターミナルでテストできます。`ct interactive` も同じ動作です。プロンプトには現在のコンテストと問題が表示されます。

```text
ct[workspace]> new abc999
ct[abc999]> tasks
ct[abc999]> edit A
ct[abc999/A]> test --no-expand
ct[abc999/A]> test --submit --submit-dry-run
ct[abc999/A]> edit B
ct[abc999/B]> test
ct[abc999/B]> exit
```

エディタで保存してから `test` を実行してください。上の例は提出先の確認までです。実際に提出するには `test --submit` を使います。

- 既存のコンテストや問題から始めるには `ct shell abc999`、`ct shell abc999/A --code` を使います。対象を省略すると起動場所から判定します。
- `use abc999` または `use abc999/A` で対象を切り替えます。`tasks` は問題一覧、`task B` はエディタを開かずにB問題を選択します。
- `edit [問題]` は `main.py` を開きます。`--code` の代わりに `--layout nvim_solve` など設定済みのレイアウトを指定できます。指定がなければ `open.default_layout`、環境変数 `VISUAL`、`EDITOR`、`vi` の順に使用します。
- `open A --code` や `switch B --layout vscode` も成功時に対象を切り替えます。`open` のみで起動方法の指定がない場合は従来どおりパスを表示します。
- 選択中のディレクトリで `fetch`、`test`、`random test`、`main save`、`expand`、`submit --dry-run` などを `ct` なしで実行できます。相対パスも選択中のディレクトリが基準です。
- `pwd` で対象ディレクトリ、`help` または `help test` で使い方を確認できます。テストに失敗しても対話を続けられます。`exit` または Ctrl+D で終了すると、元のターミナルの作業ディレクトリは変わりません。

### コンテストの保存先

保存先を変えるには、ワークスペース直下の `contest-tools.toml` に次の設定を追加します。

```toml
[workspace]
contests_dir = "practice/atcoder"
```

この例では `ct new abc999` が `practice/atcoder/abc999/` を作成します。相対パスは設定ファイルのあるディレクトリが基準です。直下に置くには `"."` を指定します。新規のワークスペースでは `contest-tools.toml` を作成するか、`ct new abc999 --workspace /path/to/workspace` を使います。

既存のコンテストは移動しません。IDで指定したときは設定先を優先し、そこになければ従来の `contests/` を探します。絶対パスや `~/` も指定できます。ワークスペース外に作成した場合は、元の設定を参照できるように `contest.cp.json` の `workspace_root` にワークスペースへの相対パスを記録します。

## 本番での使い方と安全対策

`ct shell abc999` は既定で `contest` モードです。プロンプトにはモード、AI の状態、残り時間を表示します。`a`、`b` は各問題の `main.py` を開きます。`t` はテスト、`tn` は展開なしのテスト、`r` はランダムテスト、`ls` は問題一覧、`i` は情報、`q` は終了です。別の問題とキーが重なる場合は `edit R` のように指定してください。Tab でコマンドと問題名を補完できます。提出には省略せず `test --submit` または `submit` を使います。

- `ct board` は各問題のテスト結果、提出回数、最新判定、AC 数をローカル記録から表示します。判定は `ct status` または `ct watch` で更新してください。`ct info` で開催日時を確認できます。既存の大会で時刻が不明なら、ワークスペース直下で `ct info --contest abc323 --refresh` を一度実行します。`contest.acc.json` は変更しません。
- `ct check` で提出先、対象ファイル、SHA-256、テスト結果、AI 生成の痕跡、重複、cplib の出典を確認します。必要なら提出時と同じオプションで展開します。提出時にもこの確認を行い、直近のテスト失敗や内容の変更、提出先の不一致、同一コードの再提出を止めます。テスト履歴がなければ警告します。提出には確認済みの内容の一時コピーを使います。
- `ct open`、`edit`、`switch` が直接 `code` を起動する場合は、[VS Code のプロファイル](https://code.visualstudio.com/docs/configure/command-line) `AtCoder Contest` を指定し、Copilot、Copilot Chat、Continue、Claude Code、Codex の拡張機能に無効化フラグを付けます。初回はこのプロファイルに Python、Pylance など必要な拡張だけを入れ、AI 機能が停止していることを確認してください。独自の起動スクリプトや他のエディタ、既存ウィンドウは制御できません。終了済みの大会では `ct open abc323/A --practice` で通常の設定を使えます。

### AI の許可範囲

通常モードでは `--allow-ai` やモデル指定だけで解答生成は開始しません。モードはコンテストを切り替えるとリセットされます。単発コマンドには同じモード指定を付けます。

- `ct shell abc323 --practice` は終了日時を確認できる過去問向けです。生成にはさらに `ai solve --allow-ai` と確認が必要です。`ai_policy.execution` を明示的に `forbidden` または `unknown` にした場合は停止します。
- `ct shell CONTEST_ID --ai-contest` は生成が明示的に許可された開催中の大会専用です。大会規定を確認し、当該大会の `contest.cp.json` の `ai_policy` に `"execution": "allowed"` と確認内容を記した `"notes"` が必要です。`ct new` の `--ai-execution` と `--ai-notes` でも指定できます。AI 提出には別途 `"submission": "allowed"` と提出確認が必要です。AI 生成物の通常の `submit`、`test --submit` は拒否します。
- 開催中の [ABC・ARC・AGC](https://info.atcoder.jp/entry/llm-rules-ja) と [短期 AHC](https://info.atcoder.jp/entry/short-ahc-llm-rules-ja) で解答生成を使わないでください。[2部門制の長期 AHC](https://info.atcoder.jp/entry/long-ahc-llm-rules-ja) では **AI を使う前に With AI 部門を選択**し、選択済みの場合に限り `ai_policy` に `"long_ahc_with_ai_registered": true` を記録してください。AHC と判定した大会はこの記録も必須です。

時刻と許可判定は手元の時計とメタデータに依存します。部門登録、最新の個別規定、ライブラリが大会前に公開された事実は自動照合しません。生成物の識別にはファイル名、コメント、保存したハッシュを使います。外部で作成・編集したコードの由来は判定できない場合があります。毎回、公式規定と再利用コードの出典を確認してください。

### ローカルテストと復習

| コマンド | 動作 |
| --- | --- |
| `ct test --on-save --no-expand` | 初回と保存時に再実行します。展開する場合は `--no-expand` を外します。コピー・自動提出は行いません。Ctrl+C で終了します。 |
| `ct case add` | 入力、期待出力を順に入力し、各ブロックを単独の `.` 行で終えます。`--input in.txt --expected out.txt` も使えます。 |
| `ct case list`、`ct case run 1`、`ct case delete 1` | `test/custom-001.in` と `.out` を管理します。削除対象は自作ケースだけです。 |
| `ct test --samples-only`、`ct test --custom-only` | 対象を絞ります。通常の `ct test` は両方を実行します。 |
| `ct random test --cases 100 --seed 42` | 標準 cplib の失敗ログと seed を保存します。非対話の反例は `ct random replay 1` で再実行し、`ct random promote 1` で自作ケースにできます。 |
| `ct random shrink 1` | 行の削除と整数の縮小を試します。制約を確認する `generator.py` の `is_valid_input(data) -> bool` と `naive.py` の `solve(data) -> str` が必要です。同じ失敗の縮小版を別に保存し、以降の replay と promote で優先します。 |
| `ct bench main.py alternative.py --repeat 10` | 利用可能な PyPy・CPython で起動を含む時間と最大メモリを測ります。スクリプトの既定は `main.py` です。正誤判定は `ct test` で行います。 |
| `ct history`、`ct history diff 2 3`、`ct history restore 2` | 問題ごとのローカル番号で提出内容を比較します。復元は現在の解答を退避し、提出時の元コードを `main.py` に戻します。 |
| `ct retry`、`ct diff [保存名]` | 現在の解答を退避してテンプレートから再挑戦し、保存版と比較できます。 |
| `ct review`、`ct stats`、`ct pick` | 未 AC 一覧、正解率と提出間の経過時間、未 AC からのランダム選択です。 |
| `ct tag dp graph`、`ct note "再挑戦する"` | タグの置換と `notes.md` への追記です。引数なしで表示し、`ct tag --clear` でタグを消去します。 |
| `ct virtual --minutes 100` | 過去問のローカルタイマーを開始します。計測中は AI 生成を停止し、board は開始後の記録に絞ります。`ct virtual status`、`ct virtual stop` も使えます。 |

復習用の retry、diff、review、stats、pick、tag、note と仮想コンテスト開始には終了日時が必要です。board、info、review、stats、pick、virtual はルートから `--contest abc323` で指定できます。履歴や反例などは各ディレクトリの `.ct-local/` に保存し、Git の追跡対象から除外します。

## コマンド

### `ct new`

- `ct new <contest>`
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
- `--practice --allow-ai --ai-solve-all`
  - 作成した全 task に対して batch AI 生成を走らせます。
- `--practice --allow-ai --ai-solve-all --test`
  - sample test と失敗時の再生成まで行います。
- `--practice --allow-ai --ai-solve-all --test --submit`
  - AI 生成後に提出まで行います。
  - `--ai-submission allowed` と `SUBMIT-AI-TO-ATCODER` の確認が必要です。
- batch 実行では、ある task が失敗してもその task を記録して次へ進みます。最後に成功 task と失敗 task の要約を表示します。

### `ct add`

- `ct add <task>...`
  - 既存 contest に task directory を追加します。
- `ct add`, `ct fetch`, `ct open`
  - `contest.cp.json` を優先し、なければ `contest.acc.json` を読みます。

### `ct fetch`

- `ct fetch [task]...`
  - 問題文や sample case を再取得します。
- task dir の中でラベル省略なら、現在の task だけを対象にします。

通信に失敗した場合は既存のサンプルを保持します。更新対象は `test/sample-数字.in` と `.out` です。oj がサンプルなしと報告した場合は、古いサンプルだけを削除します。

### `ct open`

- `ct open <task>`
  - task path や file path を表示します。
- `--open`, `--reveal`, `--code`
  - OS の標準アプリで開く、保存場所を表示する、VS Code で開く操作に対応します。
- `--layout NAME`
  - `contest-tools.toml` に書いた layout command を実行できます。
  - task dir で使う場合は task label を省略できます。

#### VS Code と他のエディタ

[VS Code の CLI](https://code.visualstudio.com/docs/configure/command-line) の `code` に PATH が通っていれば、ワークスペース内からディレクトリやファイルを直接開けます。`--code` は既定のレイアウトより優先されます。

```bash
ct open abc999/A --code
ct open abc999/A --file main.py --code
```

問題文と解答を一緒に開くには、ワークスペース直下の `contest-tools.toml` に次の設定を追加します。`switch` は最後に使用したウィンドウを再利用します。

```toml
[open.layouts.vscode]
command = ["code", "--new-window", "{task_dir}", "{problem_ja_md}", "{main_py}"]
print_path = false

[switch.layouts.vscode]
command = ["code", "--reuse-window", "{problem_ja_md}", "{main_py}"]
```

```bash
ct open abc999/A --layout vscode
ct switch abc999/B --layout vscode
```

既定にする場合は `[open]` と `[switch]` にそれぞれ `default_layout = "vscode"` を設定します。ほかのエディタも `command` に実行ファイルと引数を指定できます。例えば `[open.layouts.vim]` に `command = ["vim", "-O", "{problem_ja_md}", "{main_py}"]` を設定すると、`--layout vim` で左右に開けます。

### `ct ahc run`

- `ct ahc run`
  - AHC 向けに `tools/in` 配下の入力をまとめて実行します。
  - task dir の下に公式配布の `tools/` を展開してある前提です。
  - ローカルの `vis` バイナリを再利用またはビルドし、結果を `.ct-ahc/` に集計します。
- `--task-dir` を指定すると、相対スクリプトパスの基準、採点、提出先の解決に同じ問題ディレクトリを使います。

- `ct ahc run --parallel`
- `ct ahc run --parallel 8`
  - AHC 入力を並列実行します。`--parallel` 単体なら worker 数を自動選択します。
- `ct ahc run --objective minimize`
  - best/worst 判定を maximize ではなく minimize に切り替えます。
- `ct ahc run --columns case,score,elapsed,temp,iter`
  - 標準エラーから拾った追加メトリクスを表示します。
  - `main.py` から `ct-ahc: temp=1.25 iter=7` のように出力してください。
- `ct ahc run --web-visualizer-url https://img.atcoder.jp/...`
  - web visualizer 向けに平坦な出力ディレクトリを `.ct-ahc/.../web-vis/outputs` に作ります。
  - documented な `Select File` の流れに合わせた構成です。
- `ct ahc run --web-visualizer-url https://img.atcoder.jp/... --open-web-visualizer`
  - さらに既定ブラウザで visualizer URL を開きます。
- AHC batch artifact
  - 各 run の case 別出力、visualizer log、`summary.json` は `.ct-ahc/runs/...` に保存します。
  - `.ct-ahc/latest.json` から最新 batch の summary を辿れます。

### `ct test`

- `ct test`
  - `oj` で sample test を走らせます。
- `ct test --submit`
  - 全 sample 通過後に `ct submit` を自動で呼びます。
- `ct test --submit --watch`
  - 自動 submit 後に最終結果まで待ちます。
- `ct test -e 1e-6`
  - `oj test -e` をそのまま使って、絶対誤差または相対誤差が指定値以内なら正解として扱います。
- `ct test --judge-command ./spj.py`
  - `oj test --judge-command` をそのまま使って special judge で判定します。
  - `spj.py` は `input.txt actual-output.txt expected-output.txt` を受け取る実行可能スクリプトにしてください。
  - `random init` の `judge.py` とは用途が違うので、別名にするのを勧めます。
- `ct test --interactive-judge "python3 interactive_judge.py"`
  - `oj test-reactive` を使って interactive judge と接続します。
  - これは standard I/O で会話する judge 用で、special judge とは別です。
  - `--judge-command` や `--error` とは併用できません。
- `ct test --ahc`
  - 旧来の AHC batch 実行の互換 alias です。
  - 新しい AHC 作業では `ct ahc run` を優先してください。
- `cplib` 展開が必要な場合
  - `submit.py` などの展開後 artifact を作ってテストします。
  - 自動 submit でもそのテスト済み artifact を使います。
- macOS で `pbcopy` があれば、テスト成功後にツールの出典を付けてコピーします。

`ct expand` の出力、クリップボードに送るコード、`ct submit` の提出内容には、冒頭に `# Tool: https://github.com/toyuzuko/contest-tools` を付けます。シバンと文字コード指定はその前に残し、`cplib` 展開時はライブラリの出典も残します。元の `main.py` は変更しません。このコメントは使用したツールを示します。解答のAI生成を示すものではありません。大会前の公開が必要なコードについては、第三者が参照先と公開時期を確認できることを確かめてください。

#### 展開オプション

```bash
ct test --no-expand
ct test --include-original
ct test --strip-comments
ct test --include-original --strip-comments
```

- `--no-expand` は元のファイルを直接テストし、`submit.py` を作成・更新しません。コピー時には未展開のコードにツールの出典を付けます。コピーを省くには `--no-copy` を追加します。
- `--include-original` は展開前のソース全体を展開後のファイルの先頭にコメントとして収録します。
- `--strip-comments` は展開後の本体からコメント、docstring、単独の文字列リテラルを削除します。ヘッダーと `--include-original` で収録した元コードは残ります。

3つのオプションは `ct test --ahc` と `ct ahc run` でも使えます。後者2つの展開オプションは `ct expand` と `ct submit` でも使え、`cplib` の展開時だけ適用されます。`--no-expand` と展開オプションは併用できません。`cplib` を import する場合は、未展開のまま提出するのを防ぐため `--no-expand` と `--submit` の併用もできません。

### cplib でのローカルテスト

通常の `ct test` は従来どおり `oj` を使います。`--backend cplib` または次の専用オプションで、隣の `../cplib` の `Tester` を使います。`run_report` と `tools.benchmark` を含む版が必要です。サンプル取得と提出には引き続き `oj` を使います。

```bash
ct test --backend cplib --samples-only
ct test --compare unordered_lines
ct test --compare numeric --abs-tol 1e-6 --rel-tol 1e-6
ct test --judge judge.py --judge-timeout 3
ct test --interactive --cases 100 --seed 42
```

- 固定ケースでは `test/*.in` と対応する `.out` を読みます。`--compare` は `tokens`（既定）、`exact`、`numeric`、`unordered_tokens`、`unordered_lines`、`custom` から選べます。順不同の比較でも重複数は一致する必要があります。最適な木が複数あり得る問題では、各辺の順序を無視するだけでは判定できません。制約と目的値を検査する専用判定器を使ってください。
- `--judge FILE` は Python の `is_accepted(input_data, output, expected)` を使います。期待出力がない場合は `is_valid(input_data, output)` が必要です。判定できない `UNCHECKED` は `ct test` と提出前チェックを通過しません。
- `--interactive` は `interactive_judge.py`（なければ `judge.py`）の `InteractiveJudge` を使用します。`init_input` と `next_input(line)` の返り値は文字列です。`finished`、`accepted`、任意の `query_count` と `query_limit` で終了・成否・質問数を管理します。上限超過は `QLE` です。外部のコマンド形式には従来の `oj` 用 `--interactive-judge`、`--judge-command` を使います。
- `--seeds 1,2,3` は各 seed で指定ケース数を実行します。`--case-seed 123` は保存した個別 seed の1件のみを実行します。失敗した対話の記録は `.ct-local/failures/<番号>/dialogue.json` に保存します。`ct random replay 1` は同じ seed で再実行します。

### 正解が複数ある問題のローカル判定

既存の解答を残して判定器だけを作成する場合は、終了済みのコンテストを `ct shell abc488 --practice` で開きます。次のコマンドはシェル内で一行ずつ実行します。

```text
task B
ai judge --allow-ai
test ai.main.py --no-copy
```

確認時に `ALLOW-AI-CODEGEN` を入力します。問題ディレクトリから直接実行する場合は `ct ai judge --practice --allow-ai` と `ct test ai.main.py --practice --no-copy` を使います。提出は行いません。

- `ai judge` は問題文を使って `spj.py` を生成します。解答ファイルはプロンプトに含めません。既存の判定器を置き換えるには `--force` が必要です。生成や検証に失敗した場合は既存ファイルを維持します。
- 静的検査後、各サンプルの公式出力と、説明から認識できた別解を受理し、不正な文字列と余分なトークンを拒否するか確認します。判定器は1回5秒で打ち切ります。この検査だけでは判定の正しさを保証できません。生成コードの実行環境は完全なサンドボックスではありません。
- `ct test` は `.ct-local/judge.json` に保存された検証済みの判定器を自動選択します。問題文、サンプル、判定器の変更を検出したら停止します。`--no-auto-judge` で自動選択を外せます。`--judge-command`、`--interactive-judge`、`--error` の明示指定が優先されます。通常の `ct test` はAIに問い合わせません。AI生成ファイルの実行には引き続き許可されたモードが必要です。

#### サンプル不一致時の動作

日本語・英語の問題文から複数の出力を許す表現を検出します。通常比較での不一致にこの手掛かりがあると `JUDGE_REQUIRED` と表示します。

`ct ai solve --test`（一括実行も含む）では、特殊判定の指定があれば直接判定器を準備します。指定がなく通常比較でWAになった場合は、解答を再生成する前に、問題文とテストログの末尾を判定用モデルに渡し、出力が一意かを確認します。

| 応答 | 動作 |
| --- | --- |
| YES | 複数の出力が有効と判断し、判定器を生成・検証して元の解答を再テストします。判定器の生成と再テストは解答の試行回数を消費しません。 |
| NO | 通常比較を続けます。再試行の残りがあれば解答を修正します。 |
| UNKNOWN、応答形式の異常、問題文の手掛かりとNOの矛盾 | `JUDGE_UNCERTAIN` として停止し、解答を維持します。 |

検証済み判定器でもWAになれば、残りの試行で解答を修正します。判定器の検証失敗・異常終了・タイムアウトは `JUDGE_ERROR` として扱います。直近のローカルテスト結果は `ct board` で確認できます。提出後の公式WAにはこの診断を適用しません。

#### AIによる判定器とランダムテストの準備

終了済みの問題ディレクトリで、必要なコマンドを選んで実行します。`ct shell abc488/B --practice` 内では先頭の `ct` と `--practice` を省略できます。各生成操作で `ALLOW-AI-CODEGEN` を確認します。

```bash
ct ai judge --interactive --practice --allow-ai
ct ai tester --practice --allow-ai
ct ai solve --test --practice --allow-ai --random-cases 30 --seeds 0,1,2
ct ai solve --all --test --practice --allow-ai --interactive-cases 20 --judge-provider omlx --judge-model MODEL
```

- `ai tester` は `generator.py` と `naive.py` を生成し、なければ `tester.py` と `judge.py` を配置します。`ai generator` と `ai naive` で個別に生成できます。既存ファイルの置換には `--force` が必要です。生成した入力と入力検証関数の整合性、参照解の短いサンプルでの動作、対話判定器の不正入力への反応をそれぞれ確認します。検査は正しさの証明や完全な隔離ではありません。
- `ai solve --test` は問題文と生成コードの指定を使い、数値誤差、順不同、特殊判定、対話を区別します。`--random-cases N` はサンプル通過後に不足する生成器と参照解を用意して比較します。既存の自作ファイルを再利用します。未編集の標準テンプレートがある場合は編集するか、個別生成で置き換えてください。対話問題では `--interactive-cases`、次に `--random-cases`、未指定なら1件を実行します。`new --ai-solve-all --test` でも同じ検証オプションを使えます。
- `[ai]` の `judge_provider` と `judge_model` で出力仕様の診断とテスト用コードの生成先を指定します。既定は解答と同じモデルです。解答生成時は `--judge-provider` と `--judge-model`、単独生成時は `--provider` と `--model` で上書きできます。判定器の生成依頼には解答コードを付けません。診断・再試行ではテストの入出力やエラー情報を送ることがあります。
- `GENERATOR_ERROR`、`REFERENCE_ERROR`、`JUDGE_ERROR` は解答のWAと区別します。`[ai].max_attempts` の範囲で、生成後に変更されていない該当ファイルだけを再生成します。手書きのファイルで失敗した場合は停止します。通常のテスト、反例の再実行、ベンチマークはAIに接続しません。生成ファイルの実行にも許可されたモードが必要です。

### `ct submit`

- `ct submit`
  - `oj submit` の best-effort wrapper です。
- `ct submit --dry-run`
  - 実際には提出せず、解決した URL とコマンドだけ確認します。
- `ct submit --watch`
  - submit 後に最終結果まで待ちます。
- metadata から task URL を解決し、無ければ標準的な AtCoder URL を推定します。
- submit 出力から submission URL を検出できた場合、`.ct-submit/latest.json` に保存します。

`--watch` は AC で終了コード 0、それ以外の最終判定で 1 を返します。自動提出も同様です。今回の提出 URL を取得できない場合、監視と再試行を中止します。再提出前に AtCoder の提出履歴を確認してください。

### `ct status`

- `ct status`
  - 直近の保存済み提出の状態を 1 回だけ確認します。
- 既定では `.ct-submit/latest.json` を使い、必要なら `--url` で上書きできます。

### `ct watch`

- `ct watch`
  - 直近の保存済み提出を polling して終了まで待ちます。
- 既定では `.ct-submit/latest.json` を使い、必要なら `--url` で上書きできます。

### `ct expand`

- `ct expand`
  - `cplib` import を `submit.py` に展開します。
  - `cplib/expander.sh` を使用し、旧配置の `cplib/expander/cplib-expander.sh` にも対応します。`CPLIB_EXPANDER` でスクリプトのパスを指定できます。

`CPLIB_EXPANDER` は実行可能なファイルを指定してください。相対パスは `ct` 起動時のディレクトリを基準にします。

### `ct random`

- `ct random init`
  - random test 用 helper を作ります。
- `ct random test`
  - 標準の `tester.py` の `CONFIG` を読み、cplib の `Tester.run_report` で実行します。
  - 必要なら CLI から設定を上書きできます。
- `ct random` は opt-in です。helper は要求したときだけ作ります。

```bash
ct random test --solution alternative.py --cases 50 --seeds 1,2,3 --log-format both
ct random test --mode stress --cases 10 --seed 42
ct random test --case-seed 123
ct random replay 1
ct random shrink 1
ct random promote 1
```

`--mode random` は参照解と比較し、`--mode cases` は `cases/` の固定入力を使います。`--mode stress` は `generate_max_testcase()`（未定義なら `generate_testcase()`）を使います。検証関数がない負荷試験と `ct bench` の計測は `UNCHECKED` と表示します。`--generator-timeout`、`--reference-timeout`、`--judge-timeout` は秒単位です。反例の縮小には `generator.is_valid_input`、`naive.solve` と期待出力が必要です。対話は再実行だけに対応します。独自の実行スクリプトは `ct random test my_tester.py` で直接起動できます。

### `ct main`

- `ct main new`
  - 新しい `main.py` を作ります。必要なら現在の `main.py` を保存できます。
- `ct main save [name]`
  - 現在の `main.py` を保存だけします。
- `ct main list`
  - 現在の `main.py` と保存済み実装の一覧を出します。
- `ct main delete <selector>`
  - 保存済み実装を 1 つ削除します。
- `ct main purge`
  - 保存済み実装をすべて削除します。
- `ct main use <selector>`
  - 保存済み実装を `main.py` に切り替えます。
- 保存済み実装は各 task dir の `.ct-main/` に置きます。
- 保存時の名前でも timestamp 風 id でも選択できます。
- `ct main new` と `ct main use` には `--save-current ask|always|never` があります。

### `ct auth`

- `ct auth check`
  - 現在の cookie で `oj` が AtCoder にアクセスできるか確認します。
- `ct auth login`
  - 既定ではブラウザ経由で `oj login` を実行します。
- `ct auth import-cookie`
  - `aclogin` が入っていればブラウザ session cookie を `oj` 用 cookie に取り込みます。
- contest metadata と問題文の取得も、利用可能なら同じ `oj` の cookie jar を再利用します。
- 必要なら `CONTEST_TOOLS_COOKIE_PATH` で cookie jar を上書きできます。

### `ct doctor`

- `ct doctor`
  - workspace, `cplib`, `oj`, expander, template 設定などを確認します。

## AI 解答生成

AI 機能は、AI 使用が明示的に許可された contest でのみ使ってください。

単発で使う基本形:

```bash
cd contests/awc001/A
ct ai solve --practice --allow-ai
ct ai solve --practice --allow-ai --test
ct ai solve --practice --allow-ai --test --submit --allow-ai-submit --submit-dry-run
ct ai solve --practice --allow-ai --test --submit --allow-ai-submit --watch --retry-on-verdict
```

contest ルートからまとめて走らせる場合:

```bash
cd contests/awc001
ct ai solve --all --practice --allow-ai --test
ct ai solve --all --practice --allow-ai --test --parallel
ct ai solve --all --practice --allow-ai --test --parallel 4
ct ai solve --all --practice --allow-ai --test --submit --allow-ai-submit --watch --retry-on-verdict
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
ct new awc001 --practice --allow-ai --ai-submission allowed --ai-solve-all --test --submit
ct new awc001 --practice --allow-ai --ai-solve-all --parallel
```

- `ct new --practice --allow-ai --ai-solve-all`
  - 作成した全 task に対して AI 生成をまとめて走らせます。
- `ct new --practice --allow-ai --ai-solve-all --test`
  - sample test と失敗時の再生成まで行います。
- `ct new --practice --allow-ai --ai-solve-all --test --submit`
  - submit まで行います。
- `ct ai solve --all --practice --allow-ai`
  - contest ルートで既存 task 全体に対して batch AI 生成を走らせます。
- `ct ai solve --all --practice --allow-ai --test`
  - sample test と失敗時の再生成まで行います。
- `ct ai solve --all --practice --allow-ai --test --submit --allow-ai-submit`
  - submit まで行います。
- task ごとに独立して処理し、失敗した task は記録して次へ進みます。
- `--parallel` は `ct new --ai-solve-all` と `ct ai solve --all` の両方で使えます。

### Ollama と oMLX の切り替え

現在のプロバイダーとモデルは `ct ai current` でオフライン確認できます。`ct ai models` は選択中のプロバイダーにモデル一覧だけを問い合わせます。別のプロバイダーの一覧を見るには `ct ai models --provider ollama` のように指定します。モデル一覧には埋め込み用など解答生成に適さないモデルも含まれる場合があります。

`ct shell` では、次のコマンドで設定ファイルを変更せずに切り替えられます。

| コマンド | 動作 |
|---|---|
| `ai current` | 現在のプロバイダーとモデルを表示 |
| `ai use` | プロバイダー、モデルの順に番号または名前で選択。空入力でキャンセル |
| `ai use ollama` | Ollama の既定モデルを使用 |
| `ai use omlx MODEL_ID` | モデル名を直接指定 |
| `ai use reset` | ワークスペースの設定に戻す |

`ct shell --provider omlx --model MODEL_ID` で開始時にも指定できます。選択は対話モードを終了するまで `ai solve`、`ai solve --all`、`new --ai-solve-all` に反映されます。個別のコマンドに付けた `--provider` や `--model` はその1回だけ優先されます。解答生成には引き続き `--allow-ai` と確認が必要です。

ワークスペース直下の `contest-tools.toml` に次の設定を追加します。ポートはサーバーに合わせ、モデル名には [oMLX の `GET /v1/models`](https://github.com/jundot/omlx#api-compatibility) が返す `id` を指定します。認証が必要なら環境変数 `OMLX_API_KEY` にキーを設定してください。

```toml
[ai.omlx]
base_url = "http://127.0.0.1:8000/v1"
model = "YOUR_MODEL_ID"
api_key_env = "OMLX_API_KEY"
```

問題ディレクトリで単体実行、コンテストディレクトリで `--all`、ワークスペースで `new` を使えます。

```bash
ct ai solve --practice --allow-ai --provider omlx --test
ct ai solve --practice --allow-ai --provider ollama --model qwen3-coder:30b --test
ct ai solve --all --practice --allow-ai --provider omlx --test
ct new awc001 --practice --allow-ai --ai-solve-all --provider omlx --test
```

`[ai]` の `default_provider = "omlx"` で既定にできます。モデルは `--model`、`[ai.<provider>].model`、`[ai].default_model` の順で選びます。既定のプロバイダーを設定している場合、その `default_model` は別のプロバイダーには引き継がれません。

## ローカル test suite

```bash
uv run --locked pytest -q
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
yes = false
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
model = "YOUR_MODEL_ID"
api_key_env = "OMLX_API_KEY"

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

## コミット前の検査

[Gitleaks CLI](https://github.com/gitleaks/gitleaks) をインストールすると、リポジトリ直下で `gitleaks git --staged --redact` を実行してステージ済みの差分を検査できます。毎回検査するには、既存のフック設定を確認した上で `git config --local core.hooksPath .githooks` を実行します。フックの有効化は任意です。CI の検査は push 後に実行されます。

## ライセンス

contest-tools には [MIT ライセンス](LICENSE) を適用しています。外部ライブラリや問題文にはそれぞれの利用条件が適用されます。
