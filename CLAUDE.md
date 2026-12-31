# CLAUDE.md

Take-home interview task: a service that merges medication data from DASTA, HL7 v2 and FHIR and answers what a patient was receiving at time T, as the system knew it at time K.

## Read first

- `docs/private/assignment.md`: requirements and grading (English translation; the Czech PDF is authoritative)
- `docs/private/data-package.md`: input formats
- `docs/decisions.md`: what is decided and what is open

Optional background: `docs/data-findings.md` lists observed facts about the data. It is incomplete, so verify against the files.

## Stack

Python, `uv`, FastAPI, SQLite through the standard `sqlite3` module with plain SQL (no ORM), pytest, ruff. Local model through Ollama. No Docker, authentication or frontend.

## Commands

- `uv sync`: install
- `uv run pytest`: tests
- `uv run ruff check . && uv run ruff format .`: lint and format

## Hard rules

- **Never commit or push.** The user makes all commits. Suggest a small commit when a step is done.
- Never add anything from `data-balicek/` or `docs/private/` (the assignment and its translation) to git. Tests use small synthetic fixtures.
- A readable birth number must never reach the database, API responses, logs, error messages or the model, including inside free text.
- `/ask` uses only a local model. Never call a cloud API from the service, tests or eval.
- A correction adds a new version. It never overwrites the past.
- Nothing received after `known_at` may influence a result, including matches and conflict flags.
- Do not guess. Mark missing, ambiguous or conflicting data as such. Make no clinical judgements.

## Testing

- Write tests in the same step as the code. For a bug, first write a test that fails because of it.
- Test properties, not only examples. Use Hypothesis where the input varies, such as import order, repeated import and `known_at`.
- Three tests are required by the assignment: import in random order gives the same result, `known_at` hides later messages, and nothing after `known_at` and no readable birth number reaches the model.
- Take expected values from the assignment or the input, never from the current output of the code.
- Use a real temporary SQLite database, not a mocked one. Replace only the language model, with a fake that records what it was sent.
- `uv run pytest` must pass without `data-balicek/`, Ollama or network access. Real model quality belongs in `eval/`.
- Never weaken, skip or delete a failing test to make the suite pass. Explain the failure to the user.

## Working style

- The user must be able to explain every line in the interview: prefer simple, explicit code and few dependencies.
- Do not settle an open decision silently. Propose it, then record the outcome in `docs/decisions.md`.
- The user closes a session with `/wrap-up`, which updates the AI sessions table. Never fill in the hours.
