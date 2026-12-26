# da'vinci Studio build plan

**Spec:** `docs/superpowers/specs/2026-12-24-any-dataset-studio-design.md`

**Constraints:** Python 3.9, no new packages, pydantic-ai 0.8.1, DuckDB 1.4.5. The existing sales flow keeps working.
The project isn't a git repository, so there are no commits.

**Build order.** Each step ends with its tests passing.

- [x] 1. `reading.py`, `describe.py`, `workspace.py`: any file to a text-only source table plus column descriptions
- [x] 2. `templates.py` and eleven templates
- [x] 3. `sandbox.py`, `runner.py`: escape attempts are blocked, memory and time limits stop runaway code
- [x] 4. `rules.py`, `builtin.py`, `check.py`: rules to code to clean table, with every cell checked
- [x] 5. `reports.py`: request to code to report table, recalculated, with row drill-down
- [x] 6. `agents.py`, `api.py`: AI rule proposals, cleaning loop and report chat, tested with a stand-in AI
- [x] 7. Screens: templates, columns, rules, live log, preview, reports, chat, row drill-down
- [x] 8. Evals: `evals/studio_eval.py` (no key needed) and `evals/studio_ai_eval.py` (needs a key)
- [x] 9. Whole flow in the browser, and a run of one million rows by 48 columns

**Inputs most likely to go wrong, each needing a test**

1. Codes with leading zeros (postcodes, IDs) must stay text, not become numbers.
2. European numbers (`1.234,56`) and semicolon files must be read correctly.
3. Dates that could be day-first or month-first must be asked about, never guessed.
4. Title rows above the header, duplicate or blank headers, and rows with too few or too many cells.
5. Text such as "NA" or "None" that is a real answer must not be blanked in text columns.
