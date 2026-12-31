# CLAUDE.md

Take-home interview task: a service that merges medication data from DASTA, HL7 v2 and FHIR and answers what a patient was receiving at time T, as the system knew it at time K.

## Read first

- `docs/assignment.md`: requirements and grading (English translation; the Czech PDF is authoritative)
- `docs/data-package.md`: input formats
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
- Never add anything from `data-balicek/` to git. Tests use small synthetic fixtures.
- A readable birth number must never reach the database, API responses, logs, error messages or the model, including inside free text.
- `/ask` uses only a local model. Never call a cloud API from the service, tests or eval.
- A correction adds a new version. It never overwrites the past.
- Nothing received after `known_at` may influence a result, including matches and conflict flags.
- Do not guess. Mark missing, ambiguous or conflicting data as such. Make no clinical judgements.

## Working style

- The user must be able to explain every line in the interview: prefer simple, explicit code and few dependencies.
- Do not settle an open decision silently. Propose it, then record the outcome in `docs/decisions.md`.
- Keep the AI usage section in `README.md` up to date. Leave the time log to the user.
