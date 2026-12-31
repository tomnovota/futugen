---
name: wrap-up
description: Close a working session - run checks, log the AI session, sync decisions, suggest commits and prepare the next session.
disable-model-invocation: true
---

# Wrap up the session

Do the steps in order. Keep edits small and do not start new work.

1. **Check.** Run `uv run pytest`, `uv run ruff check .` and `uv run ruff format --check .`. Report failures as they are. Do not fix them without asking.
2. **Log the session.** In `README.md`, under "How I used AI tools", add one row for this session, or update its row if there is one. Write in the user's voice, in two to four short sentences: what the AI did, and what the user decided, corrected or rejected. Include only what happened in this session.
3. **Sync decisions.** Compare the session with `docs/decisions.md`. Record decisions the user confirmed and remove them from the open list. List anything unclear as a question. Never record a proposal as a decision.
4. **Hours.** Name the steps of the time table that this session worked on and ask the user to fill in the hours. Never estimate them.
5. **Commits.** Look at `git status` and the diff, staged changes included. Check that no assignment data, secrets or databases would be added. Suggest a split into small commits with messages. Never stage, commit or push.
6. **Next session.** Write a short opening prompt the user can paste: what to read, where the work stands and the next step.

Finish with a short summary: check results, the new session row, open questions, suggested commits and the opening prompt.
