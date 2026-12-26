# Models, harness, evals and platforms

**Why:** pick a model mix before keys are added, prove it with evals, and run on Windows, macOS and in a browser for light work.

## Approaches considered
- **Models:** one model for everything (simple, but no backup and no second opinion); a model per job (chosen); a large model for everything (dearest, and the checks already catch wrong figures).
- **Jev:** it answers typed questions with probabilities and can't write code or chat, so it judges meaning and Gemini does the work.
- **Windows sandbox:** Windows AppContainer (no install, but much more code that couldn't be tested here); Python in WebAssembly under Node.js (code can reach Node.js itself); Docker (chosen, and used only after a live check that it blocks everything).
- **Browser version:** a hosted server (needs accounts, storage and a multi-user sandbox); Python inside the page with Pyodide (chosen: same code, files stay on the computer).

## Decisions
- The backup model runs only when the first one fails and nothing has been made yet.
- Jev flags doubtful reports and removes doubtful merges. It never blocks a report, and its failure changes nothing.
- The browser version has no AI, because a key in a page can't be kept secret.

## Not done
- Tried with a real Gemini or Jev key, on a real Windows computer, or with real Docker.
- An installable desktop app (.exe or .dmg).
