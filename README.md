# da'vinci

Upload a messy dataset, get a clean table and reports you can trace back to your original file.

Python reads every row. AI, if you add a key, sees column details and a small sample, then writes code. Python runs that code in a sandbox and works out the results a second time before you see them.

- **[CODE_EXPLAINER.md](CODE_EXPLAINER.md)**: how the code works, file by file, and where to change things
- **[ARCHITECTURE.md](ARCHITECTURE.md)**: how the parts fit together, and why

## What it does

1. **Upload** a CSV, TSV, Excel (.xlsx), JSON or Parquet file.
2. **Review** what Python found in each column. Pick a template, rename columns and tick the cleaning rules you want.
3. **Clean.** The code runs on a 200-row sample first, then on the whole file. The clean table is saved only if a second calculation agrees.
4. **Report.** Pick a suggested report, build one, or ask in the chat. Click a figure to see its rows, then a row number to see your original values.

Templates: sales, marketing, invoices, financial transactions, logistics, people and HR, customer support, online orders, inventory, surveys, and **Other / any dataset**.

Without an AI key everything works except the chat, AI suggestions and AI-written columns.

## Start it

You need Python and Node.js 20 or newer. da'vinci is tested on macOS with Python 3.9; use 3.11 or newer on Windows.

**macOS or Linux**
```bash
./start.sh
```

**Windows:** double-click `start.bat`.

Then open <http://localhost:5173>. If that port is taken, the terminal shows the one used instead.

**Or start each part yourself (macOS or Linux)**
```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8000
```
```bash
cd frontend
npm install
npm run dev
```

## Add AI keys (optional)

```bash
cp .env.example backend/.env
```

Fill in the keys in `backend/.env`, then restart the backend. Never commit or share that file.

| Setting | What for |
|---|---|
| `GEMINI_API_KEY` | Writes code and runs the chat. [Get a key](https://aistudio.google.com/apikey) |
| `TYPESAFE_API_KEY` | Jev, an optional second opinion. [Get a key](https://console.typesafe.ai/keys) |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` | Used instead when there's no Gemini key |
| `DAVINCI_MODEL_ADVICE`, `_CODE`, `_CHAT`, `_BACKUP` | A different model for one job, as `provider:model`. `none` turns the backup off |
| `DAVINCI_LLM_MODEL` | One model for every job, without a backup |
| `DAVINCI_DATA_DIR` | Where datasets are kept. Default `./data`, inside `backend` |

Turn on billing for the Gemini key: on the free tier, [Google may use what you send](https://ai.google.dev/terms) to improve its products.

### Default models with a Gemini key

| Job | Model |
|---|---|
| Suggest names and rules | `gemini-3.5-flash-lite` |
| Write cleaning code, answer questions | `gemini-3.8-flash` |
| Backup when those two jobs fail | `gemini-4-carbon` |
| Judge whether a report answers the question | Jev (`jev-latest`) |

## What the AI sees

| Feature | Sent to the AI | Not sent |
|---|---|---|
| Studio | Column details, common values, up to 12 sample rows, your messages, and what went wrong if its code failed | The full file, report figures |
| Jev | Your question and recent messages, report titles and descriptions, spellings being merged | Rows, report figures |
| Sales tools: column matching | Column details and a few sample rows | The full file |
| Sales tools: chat and report chat | Your messages, dataset and report titles, and summary figures Python worked out | Rows |

In the Studio and column matching, columns that look private, such as names, emails and IDs, are masked: `ORD-1042` becomes `AAA-9999`. Detection works from headings and values, so it can miss one. Open **Data** to see the sample as the AI would.

## Where it runs

| | Files | AI | AI-written code runs in |
|---|---|---|---|
| macOS | A million rows and more | Yes | macOS's built-in sandbox |
| Windows, Linux | The same code, not yet tried there | Yes, with Docker | A locked Docker container |
| Browser version | Up to 50 MB | No | There is none |

**Windows and Linux:** start Docker, then build the sandbox once:
```bash
cd backend/sandbox
docker build -t davinci-sandbox:1 .
```
da'vinci tests that the container blocks the internet and your files before trusting it. Without it, AI-written code is refused: built-in code does the cleaning and reports, and the Studio chat is off.

**Browser version:** open `/light.html` while the app is running. Python runs inside the page, so files stay on your computer, and closing the tab removes them. To put it on a website:
```bash
cd frontend
npm run build:light
```
Upload the `dist-light` folder to any web host.

**Docker Compose** starts both parts in containers:
```bash
docker compose up --build
```
It differs from a normal start in three ways: keys go in a `.env` file in the project root, not `backend/.env`; AI-written code is refused, because there's no sandbox inside the container; and the browser version isn't included.

## Test it

No key needed. Run these from `backend`. On Windows, use `.venv\Scripts\python` and set `PYTHONPATH` to `.` first.

```bash
export PYTHONPATH=.
.venv/bin/python tests/test_studio.py          # add 1/3, 2/3 or 3/3 to run a third
.venv/bin/python tests/test_models.py          # models, Jev, Docker checks, browser version
.venv/bin/python tests/test_intake.py
.venv/bin/python tests/test_report.py
.venv/bin/python tests/test_chat.py
.venv/bin/python tests/test_engine.py
```

| Eval | Measures | Key |
|---|---|---|
| `python -m evals.studio_eval` | Cleaning and reports on damaged files of 15 kinds | No |
| `python -m evals.mapping_eval` | Sales column matching | No |
| `python -m evals.transform_eval` | Sales cleaning | No |
| `python -m evals.report_eval` | Sales report figures | No |
| `python -m evals.source_check_eval` | Whether planted errors are caught | No |
| `python -m evals.studio_ai_eval` | Your AI models: right answers, repeatability, cost | Yes, paid calls |
| `python -m evals.judge_eval` | How often Jev spots a report that answers the wrong question | Jev, paid calls |
| `python -m evals.chat_eval` | The sales report chat | Yes, paid calls |

Compare two models:
```bash
.venv/bin/python -m evals.studio_ai_eval --models google-gla:gemini-3.8-flash,google-gla:gemini-3.5-flash-lite
```

## Known limits

- Not yet tried with a real Gemini or Jev key, on a real Windows computer, or with real Docker.
- Columns and reports the AI describes in its own words can't be worked out a second way. They're marked "Not checked".
- The second calculation proves the figures follow your rules. It can't tell whether a rule was the right choice.
- There are no logins. It's built for one person on their own computer, so don't expose the backend to the internet.
- Old `.xls` files must be saved as `.xlsx` first.
