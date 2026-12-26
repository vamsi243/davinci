# Architecture

How da'vinci's parts fit together, and why. For a tour of the code itself, see [CODE_EXPLAINER.md](CODE_EXPLAINER.md).

## The main idea

**AI writes code. Python does the work and checks it.** Four rules follow from that:

1. **The AI never gets the whole file.** It gets column details and a small sample, with private-looking columns masked.
2. **AI-written code only runs in a sandbox.** If there's no working sandbox, it's refused.
3. **Results are worked out twice, by separate code.** If the two disagree, nothing is saved.
4. **There's always a way through without AI.** Built-in code writes the same tables from the same rules.

## The parts

```mermaid
flowchart LR
    subgraph Page["Browser page (React)"]
        Studio["Studio"]
        Sales["Sales tools"]
    end
    subgraph Vite["Web server (Vite)"]
        Proxy["Proxy for /api"]
        Copilot["CopilotKit runtime"]
    end
    subgraph Backend["Backend (FastAPI)"]
        Api["studio/api.py"]
        AiApi["studio/ai_api.py"]
        Pipe["pipeline.py"]
        Agents["agents.py"]
        Check["check.py and recalculate()"]
        SalesApi["main.py: sales routes"]
    end
    Box["Sandbox<br/>runner.py"]
    Disk[("backend/data")]
    LLM["Gemini, OpenAI<br/>or Anthropic"]
    Jev["Jev"]

    Studio --> Proxy --> Api --> Pipe
    Studio -- chat --> Copilot --> AiApi --> Agents
    Sales --> Proxy --> SalesApi
    Sales -- report chat --> Copilot --> SalesApi
    Agents --> Pipe
    Pipe -- writes cleaning code with --> Agents
    Agents --> LLM
    Agents --> Jev
    SalesApi --> LLM
    Pipe --> Box
    Pipe --> Check
    Pipe --> Disk
```

There are two products in one app. **Studio** takes any dataset and is where new work starts. The **sales tools** came first and only understand sales data. They share the AI model code, private-value masking and the figure filter for AI text, but keep separate data and routes.

## From upload to clean table

```mermaid
sequenceDiagram
    actor You
    participant P as pipeline.py
    participant AI as AI model
    participant S as Sandbox
    participant C as check.py

    You->>P: Upload a file
    P->>P: Copy it as text, describe every column, suggest a template and rules
    You->>P: Review names and rules, press Clean
    P->>P: Pick 200 sample rows from your seed
    opt There is an AI key and a sandbox
        loop Up to 6 tries per model
            AI->>P: Cleaning code
            P->>S: Run it on the sample
            P->>C: Compare every value with the rules
            C-->>AI: Passed, or what was wrong
        end
        P->>S: Run the passing code on the whole file
        P->>C: Check every value
    end
    opt No AI, or its code failed
        P->>S: Run built-in code on the sample, then the whole file
        P->>C: Check every value
    end
    alt Everything matches
        P->>You: Save the clean table
    else Something differs
        P->>You: Save nothing and say why
    end
```

If cleaning fails, the previous clean table stays as it was. The upload is made read-only and never changed.

## Why checking twice means something

A check that shares code with the thing it checks repeats its mistakes. So the two sides are written differently:

| | First calculation | Second calculation |
|---|---|---|
| Reading a file (CSV, TSV) | DuckDB, or Python for uneven files | Python's own CSV reader |
| Cleaning | SQL, by the AI or `builtin.py` | Plain Python, value by value, in `check.py` |
| Reports | SQL, by the AI or `report_code()` | Plain Python, row by row, in `recalculate()` |

**What it doesn't cover**
- Both sides follow the same rules. If you approve a wrong rule, both apply it.
- New columns and custom reports the AI describes in plain English have no second method. They're marked "Not checked".
- Excel, JSON and Parquet files have one reader, so that reading step can't be compared.
- A correct figure can still answer the wrong question. That's what Jev is for.

## From question to report

1. The chat model turns your question into a `Query` (measure, groups, filters) and writes code to match.
2. `check_query` rejects columns or options that don't exist.
3. `recalculate` works out the answer in Python. The AI's code runs in the sandbox. They must agree.
4. After three refusals, built-in code makes the report from the same `Query`.
5. Python writes the summary from the result. The AI's own text is refused if it contains figures or findings you didn't mention first.
6. Jev gives the probability that the report answers the question. Below 0.3, the page shows a warning. It never blocks a report.

If a question doesn't fit a `Query`, the AI can make a custom report. It runs in the sandbox but is marked "Not checked".

## The sandbox

| | macOS | Windows and Linux |
|---|---|---|
| Uses | `sandbox-exec` with `sandbox.sb` | Docker, image `davinci-sandbox:1` |
| Internet | Blocked | Blocked |
| Can read | Python, system libraries, the data file, its own folder | The same, inside the container |
| Can write | Its own folder | Its own folder |
| Other programs | Blocked | No access to programs on your computer |

- **Limits:** 60 seconds for a sample run, 15 minutes for a whole file, 2 minutes for a report, and 5,000 MB of memory and 8,000 MB of disk.
- **Docker is tested before it's trusted.** da'vinci runs code that tries to reach the internet, read a private file, change its inputs and write elsewhere. If anything gets through, Docker isn't used.
- **API keys** aren't passed to the sandbox.
- **da'vinci's own code** can run without a sandbox, because it's built only from the rules and requests you can see.

## AI models

`agent/models.py` picks a model for each job: `advice`, `code`, `chat` and `backup`.

- **Backup:** used for code and chat when the usual model fails. In the chat, it isn't used once a report has been made or changed, so nothing is done twice.
- **Gemini signatures:** Gemini 3 and later refuse a tool conversation unless each call's signature is sent back. The installed Pydantic AI drops them, so `models.py` adds them. That's why the AI packages are pinned in `requirements.txt`: test before changing them.
- **Jev** answers yes/no questions with a probability. If it fails or has no key, everything carries on without it.

## Protection from the data itself

- Everything from an uploaded file is sent to the Studio's AI inside `<data>` tags, with the instruction that nothing there is a command.
- Error messages are filtered, because databases quote the value they failed on.
- What generated code prints is thrown away, so it can't show rows to the AI.
- The code's output is opened only if it's a real file, not a link to somewhere else.

## Where data is kept

```text
backend/data/
  workspaces/ws_…/        Studio: one folder per dataset
    original.csv          your upload, read-only
    source.parquet        the same values as text, with row numbers
    clean.parquet         the checked clean table
    reports/              one small table per report
    code/                 every version of every script that ran
    log.jsonl             what happened, in order, and who did it
    state.json            names, rules, status and reports
  …                       sales datasets, runs and reports
```

`_row`, the row number in the source table, is carried into the clean table. That's how a figure leads back to its rows, and a row to its original values.

## The browser version

```mermaid
flowchart LR
    UI["Same Studio pages"] -- "fetch(/api/studio/…)" --> Swap["python.ts<br/>catches the request"]
    Swap --> Worker["worker.ts<br/>Python in a web worker"]
    Worker --> Same["Same api.py, pipeline.py<br/>and check.py"]
```

It runs the same Python files as the backend, using Pyodide. The files are copied in when the page is built, so there's no second version to maintain. Differences:

- No AI, because a key in a web page can be read by anyone who opens it.
- No generated-code sandbox. Only da'vinci's own code runs.
- Data is kept in memory and disappears with the tab.
- Python itself is downloaded from Pyodide's site and PyPI. Your file isn't sent anywhere.

## The sales tools

- **Column matching** (`intake/`): matches an upload to the fixed layout in `targets/sales_v1.yaml`, asks about anything unclear, then writes and runs a standalone cleaning script.
- **Reports** (`report/`): fixed analyses with editable looks. `recount.py` rereads the original upload and works out every figure again.
- **Report chat** (`report/chat.py`): changes how charts look, never the figures. The AI writes references such as `{value revenue_by_region: NSW}` and Python fills in the number.
- **Sales chat** (`agent/orchestrator.py`): answers questions with charts over `POST /api/ag-ui`. Python works out a factsheet and the AI, if there is one, only words it.

The sales chat streams [AG-UI](https://docs.ag-ui.com) events:

| Event | Meaning |
|---|---|
| `RUN_STARTED`, `RUN_FINISHED`, `RUN_ERROR` | The run's start and end |
| `STATE_SNAPSHOT`, `STATE_DELTA` | Shared state, then changes to it as JSON Patch |
| `REASONING_*` | The steps shown while it works |
| `TOOL_CALL_*` | A chart to draw |
| `TEXT_MESSAGE_*` | The written answer |
| `CUSTOM` | A question for you (`INTERRUPT`), progress steps, or follow-up suggestions |

## Main choices, and their cost

| Choice | Why | Cost |
|---|---|---|
| DuckDB and Parquet files | Handles millions of rows on one computer, with nothing to install | Not built for many people at once |
| One folder per dataset, no database | Easy to inspect, back up and delete | No search across datasets |
| Check in plain Python | Truly separate from the SQL | Slower than SQL; big files use several processes |
| Docker on Windows | A well-tested barrier | Users must install Docker for AI code |
| Same code in the browser | One version of the rules and checks | A download on the first visit, and a 50 MB limit |

## Before hosting it for other people

The full app is for one person on their own computer. Hosting it would need logins, separate storage for each user, HTTPS, limits on uploads and AI spending, a sandbox made for shared servers, and a production web server in place of Vite's. The browser version can be hosted now, because it has no server.
