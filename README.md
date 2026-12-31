# Medication timeline

Merges medication data from three hospital sources (DASTA, HL7 v2, FHIR) and answers what a patient was receiving at time T, as the system knew it at time K.

> **Status:** project skeleton. Import, endpoints and eval are not implemented yet.

## How to run

Requires [uv](https://docs.astral.sh/uv/).

```sh
uv sync
cp .env.example .env
uv run pytest
```

_TODO: import, server, local model, eval._

## What I did and in what order

_TODO: order of work and reasons for the priorities._

## Design

_TODO: data model, two times, corrections, identity protection._ Decisions so far are in [docs/decisions.md](docs/decisions.md).

## Matching duplicates and when it fails

_TODO_

## Language model

_TODO: which model and why, what goes into the context, how citations are verified._

## Eval and where the model makes mistakes

_TODO_

## What is missing and how I would finish it

_TODO: in order of priority._

## Scaling to 2 million messages per day

_TODO_

## How I used AI tools

Claude Code:

- translated the assignment and the data description to English
- profiled the data package and recorded observations in `docs/data-findings.md`
- discussed strategy and technology choices with me
- created the project skeleton
- wrote and ran `eval/model_check.py`, an exploratory comparison of two local models

## Time spent

| Date | Work | Hours |
| --- | --- | --- |
| | | |

**Total:** _TODO_
