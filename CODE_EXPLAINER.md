# Code explainer

A tour of the code for anyone who needs to read or change it. For the reasons behind the design, see [ARCHITECTURE.md](ARCHITECTURE.md).

## Where to start

Read these five files in order and you'll understand most of the Studio:

1. [`studio/pipeline.py`](backend/app/studio/pipeline.py): every step from upload to report
2. [`studio/rules.py`](backend/app/studio/rules.py): what a cleaning rule is
3. [`studio/builtin.py`](backend/app/studio/builtin.py): turns rules into Python code
4. [`studio/check.py`](backend/app/studio/check.py): works out the clean table again
5. [`studio/agents.py`](backend/app/studio/agents.py): the three AI agents

## Follow one file through

Say you upload `shipments.csv`:

```text
Shipment ID,Ship Date,Carrier,Cost
S0001,2026-03-14,dhl,"$1,204.50"
S0002,2026-05-10,DHL,$88.10
```

### 1. Upload
`upload()` in `studio/api.py` saves the file read-only in a new workspace, then starts `pipeline.ingest()` in the background.

`ingest()` calls:
- `read_file()` in `reading.py`: works out the encoding, separator and heading row, and saves **every value as text** in `source.parquet`. Nothing is guessed yet, so nothing is lost.
- `describe()` in `describe.py`: reads all rows to find each column's kind, blanks, range, common values and whether it looks private.
- `best_template()` in `templates.py`: picks the template that explains the most columns. Here that's Logistics.
- `propose()` in `rules.py`: suggests rules the data supports.

### 2. Review
The page shows the names and rules. Each rule is a small `Rule` object, and `text()` writes it in plain English:

> In "Carrier", use one spelling: "dhl" becomes "DHL".

Here "Cost" also became "Freight cost", because the Logistics template lists it as another name for that field.

`advise()` in `agents.py` can add AI suggestions. They start switched off, and `check_rule()` refuses any that can't work.

### 3. Clean
`begin_clean()` checks the rules, then `clean()` runs in the background:

1. A `Trial` takes 200 sample rows using your seed.
2. With a key and a sandbox, `write_clean_code()` lets the AI write code and test it on the sample, up to 6 times per model.
3. Otherwise, or if that fails, `clean_code()` in `builtin.py` writes the code.
4. The code runs on the whole file and `run_check()` compares every value.
5. `_publish()` replaces `clean.parquet` only if everything matched.

All cleaning code has the same shape. It gets a DuckDB connection with a view called `source`, and must leave a table called `clean`:

```python
def clean(con):
    con.execute("CREATE TABLE clean AS SELECT _row, ... FROM source")
```

### 4. Report
A report starts as a `Query` from `reports.py`, not as free text:

```python
Query(measure={"op": "sum", "column": "Freight cost"}, by=[{"column": "Carrier"}])
```

`report_code()` turns it into this real output:

```python
SQL = """
    CREATE TABLE report AS
    SELECT coalesce(CAST("Carrier" AS VARCHAR), 'Not given') AS label,
           CAST(sum("Freight cost") AS DOUBLE) AS value
    FROM clean
    WHERE TRUE
    GROUP BY ALL
"""


def report(con):
    con.execute(SQL)
```

`make_report()` in `pipeline.py` runs that, gets the same answer from `recalculate()` in plain Python, and compares them with `differences()`. Then `summarise()` writes the sentence under the title.

### 5. Trace
- `rows_behind()` finds the clean rows behind a figure.
- `trace_row()` in `api.py` puts a clean row next to its original values.
- `ws.log()` records every step in `log.jsonl`, with who did it: `python`, `ai` or `you`.

## The order of cleaning

Every value goes through these steps in this order. `builtin.py`, `check.py` and the AI's instructions must all agree on it:

1. Remove outer spaces and turn words such as "n/a" into blanks
2. Merge spellings
3. Read it as a number, date or yes/no; anything unreadable becomes blank
4. Blank out values outside the allowed range
5. Fill blanks

Then whole rows: leave out exact copies, and rows with a blank in a chosen column.

## Backend files

All under `backend/app/`.

### `studio/`: any dataset

| File | What it does |
|---|---|
| `api.py` | Web routes without AI: uploads, edits, previews, reports, downloads |
| `ai_api.py` | Web routes with AI: suggestions and chat |
| `pipeline.py` | The steps, in order |
| `workspace.py` | One folder per dataset, its saved state and its log |
| `reading.py` | Opens files as plain text |
| `describe.py` | Describes columns and takes the seeded sample |
| `templates.py`, `templates/*.yaml` | What each kind of data usually holds |
| `rules.py` | Rules: checks, wording and suggestions |
| `builtin.py` | Writes cleaning code without AI |
| `values.py` | Reads one number or date in plain Python |
| `check.py` | The second calculation for cleaning |
| `reports.py` | Queries, report code, the second calculation, summaries |
| `agents.py` | The AI agents: advice, cleaning code and chat |
| `sandbox.py`, `sandbox.sb`, `runner.py` | Run generated code safely |
| `browser.py` | Answers requests inside a web page |

### `agent/`: AI models and the sales chat

| File | What it does |
|---|---|
| `models.py` | Which model does which job, and how to connect to it |
| `judge.py` | Asks Jev yes/no questions |
| `orchestrator.py` | The sales chat |
| `pydantic_agent.py` | Words the sales chat's answers, and describes AI errors safely |
| `schemas.py` | Data shapes for the sales chat |

### Sales tools

| Folder | What it does |
|---|---|
| `intake/`, `targets/` | Match columns to the sales layout, then clean |
| `report/` | Sales reports, their chat, and the recount from the original file |
| `engine/` | Sales chat queries, statistics and the sample dataset |
| `protocol/` | Builds AG-UI events |

### Shared
- `main.py`: starts the app, holds the sales routes and adds the Studio's.
- `config.py`: reads settings and keys.
- `system.py`: differences between Windows, macOS, Linux and the browser.

## Frontend files

All under `frontend/`.

| File or folder | What it does |
|---|---|
| `src/App.tsx` | Chooses which screen to show |
| `src/studio/Studio.tsx` | One dataset's page, with its four tabs |
| `src/studio/ColumnsTab.tsx`, `DataTab.tsx`, `ReportsTab.tsx`, `LogTab.tsx` | The tabs |
| `src/studio/ReportCard.tsx`, `chart.ts` | One report and its chart |
| `src/studio/RowTrace.tsx` | A clean row next to its original values |
| `src/studio/StudioChat.tsx` | The chat, built with CopilotKit |
| `src/studio/types.ts` | Matches the shapes `api.py` returns |
| `src/light/` | The browser version |
| `src/components/`, `src/hooks/`, `src/utils/` | Mostly the sales tools |
| `copilotRuntime.ts` | Passes chat messages from the page to Python |
| `vite.config.ts` | Web server, proxy and both builds |

While a file is being read or cleaned, `Studio.tsx` asks for the status and log every second.

## How to change things

**Add a template.** Copy a file in `studio/templates/`, then change its label, fields, other names, AI instructions and reports. Restart the backend. No code needed.

**Change a model.** Set `DAVINCI_MODEL_CODE` or another job in `backend/.env`, then compare with `evals/studio_ai_eval.py`. The defaults are `GEMINI` in `config.py`.

**Change what the AI is told.** Edit `ADVICE`, `CODER` or `ANALYST` in `agents.py`. Rerun `evals/studio_ai_eval.py` before and after.

**Add a cleaning rule.** You need all of these:
1. `rules.py`: add the kind, its checks and its wording
2. `builtin.py`: the SQL
3. `check.py`: the same rule in plain Python, **written separately**
4. `agents.py`: explain it in `CODER`, and pass its settings in `coding_task()`
5. `ColumnsTab.tsx` and `types.ts`: show it
6. `test_studio.py` and `studio_eval.py`: cover it

**Add a report measure.** Add it to `Op`, `measure_sql()`, `_Tally` and `measure_name()` in `reports.py`, explain it in `ANALYST`, then add it to the page and the tests.

**Change when Jev raises a doubt.** Change `DOUBT` in `judge.py`, then run `evals/judge_eval.py`.

## Things that are easy to break

- **Don't share code between `builtin.py` and `check.py`.** If they share a function, they share its bugs and the check proves nothing. The same goes for `report_code()` and `recalculate()`, and for the sales queries and `recount.py`.
- **Don't use Python's `hash()` to compare rows.** It's only 32 bits in the browser, where different rows once looked the same. `check.py` uses `blake2b`.
- **Don't import AI packages at the top of files the browser uses.** They don't exist there. That's why `pipeline.py` imports `agents` inside a function.
- **Use `replace()` from `system.py`** to swap a finished file in. Windows refuses while the old file is open.
- **Column keys start at `c0`.** Rules use keys, and generated code uses the names people chose.
- **Keep private values out of AI messages.** Send errors through `_safe()` or `_report_error()`, and samples through `mask()`.
- **Don't upgrade the pinned AI packages without running `test_models.py`.**

## Tests and evals

- **Tests** (`backend/tests/`) check that the code behaves. They're plain scripts and use stand-ins for AI, Jev and Docker.
- **Evals** (`backend/evals/`) measure how often answers are right. They damage data whose right answer is known, run the app, and compare.

After changing the Studio, run `test_studio.py`, `test_models.py` and `evals.studio_eval`. The [README](README.md#test-it) has the commands.
