# da'vinci Studio: any dataset, cleaned and reported with proof

Status: agreed in chat on 24 December 2026.

## Why

A non-technical person uploads a large file of any kind (about a million rows, 48 columns) and gets a
clean dataset and reports on request. General AI tools can already write Python about a file. What
sets this apart is proof: every value can be traced to its source row, and every figure is worked out
twice.

## Goals

1. **Describe.** Fixed Python reads every row and shows size, types, gaps and oddities. The user can rename columns.
2. **Clean.** Rules are proposed in plain English and approved by the user. An agent then writes Python, tests it on a
   seeded sample, fixes it within a set number of tries, and runs it on the full file.
3. **Trace.** Every clean row keeps its source row number. Every code version, run, error and row count is logged.
4. **Report.** A chat question becomes Python that builds a report table, shown as a React chart. Separate code
   recalculates it. Anything that can't be recalculated says "Not checked".
5. **Three sets of tables:** source (never changed), clean, and one per report. Clicking a figure shows its rows.
6. **Sandbox.** All AI-written code runs with no internet, no access to other files, and time and memory limits.
7. **Evals.** Damaged files with known answers, known questions, repeat runs, and escape or leak attempts.
8. **Templates.** Sales, marketing, invoices, financial transactions, logistics, HR, customer support, online orders,
   inventory, surveys, and "any dataset". Each has its own agent instructions, expected columns, cleaning hints and
   suggested reports. A template never blocks a file that doesn't fit it.

## Not included

Joining several files, scheduled refreshes, user accounts, and a hosted version.

## Rules that must hold

- The AI sees column details, masked samples and small summaries. It never sees the full file, unmasked private
  values, or anything the code prints.
- The AI never types a figure or a claim. Titles, readings and summaries are written by Python.
- If AI code disagrees with the separate check, its result is not used. The built-in code takes over and the log says so.
- The source file is never changed.
- Without an API key the whole flow still works through built-in rules, built-in code and suggested reports. Only the
  chat needs a key.
- If no sandbox is available, AI-written code is not run.

## Approaches considered

| Approach | Trade-off |
|---|---|
| AI writes free-form code and we trust it | Most flexible, but nothing proves the result |
| Fixed scripts only (today's sales flow) | Provable, but limited to what we predicted |
| **AI writes code against an approved, structured request that fixed code recalculates (chosen)** | Flexible and provable. Requests outside the structure still run, marked "Not checked" |

## How it works

`backend/app/studio/`

| File | Job |
|---|---|
| `workspace.py` | One folder per upload: original file, tables, code versions, state, log |
| `reading.py` | Opens csv, tsv, txt, xlsx, json and parquet with every value kept as text |
| `describe.py` | Column kinds, gaps, oddities, seeded masked sample |
| `templates.py`, `templates/*.yaml` | Templates |
| `rules.py` | Cleaning rules, their plain-English wording, and proposals |
| `builtin.py` | Writes Python for approved rules and report requests without AI |
| `sandbox.py`, `runner.py` | Runs code under macOS `sandbox-exec` with a memory and time watchdog |
| `check.py` | Second calculation in plain Python. Shares no code with `builtin.py` |
| `agents.py` | Rule proposals, the cleaning agent and the report chat |
| `reports.py` | Report requests, results, readings and row drill-down |
| `api.py` | Web routes under `/api/studio` |

**Cleaning rules** are structured: missing words, number, date, yes/no, merge spellings, valid range, fill, leave out rows
with gaps, remove duplicates, drop column. They fully determine the clean table, so the checker can compare every cell.
A `custom` rule is plain English and adds a column. It is marked "Not checked".

**Report requests** are structured: one measure, up to two groupings, filters, sort and limit. They fully determine the
report table. A custom report has no structure and is marked "Not checked".

## Limits to state to users

- Checks prove the result follows the file and the approved rules. They can't prove the rules or the file are right.
- The sandbox is macOS only. A hosted version needs containers.
- Excel dates and numbers are read by our own reader, so for Excel the reading step has no second check.
