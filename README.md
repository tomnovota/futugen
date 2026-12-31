# Medication timeline

Merges medication data from three hospital sources (DASTA, HL7 v2, FHIR) and answers what a patient was receiving at time T, as the system knew it at time K.

> **Status:** work in progress. The import reads all three sources; the timeline query, the endpoints and the eval are not implemented yet.

## How to run

Requires [uv](https://docs.astral.sh/uv/).

```sh
uv sync
cp .env.example .env
uv run pytest
```

Set `PATIENT_ID_KEY` in `.env` to any long random text, then import the data. It is safe to repeat.

```sh
uv run --env-file .env python -m medtimeline.importer
```

_TODO: server, local model, eval._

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

I used Claude Code. Each session is listed with its highlights.

| # | Date | Focus | Highlights |
| --- | --- | --- | --- |
| 1 | 2026-12-31 | Preparation | AI translated the assignment, profiled the data, created the skeleton, compared two local models and wrote the testing rules and a `/wrap-up` skill. I chose plain SQL over an ORM and an independent patient ID over the hospital's. I also had the AI's early design suggestions removed from the data notes, so they would not steer the design. |
| 2 | 2026-12-31 | Database schema and birth number protection | AI checked the raw files, proposed three insert-only tables and wrote the schema, the patient ID and birth number removal, with tests and the decision log. I asked whether the schema was really independent of the sources, which led to renamed columns, a common order state and one version rule; I also questioned its data assumptions, so the matching rule waits for a proper analysis in step 4. I approved linking to originals by path and keyed HMAC instead of storing a copy, and not storing patient names. I kept phone numbers in notes, against the AI's suggestion, and asked for more robust detection that does not mistake them for birth numbers. |
| 3 | 2026-12-31 | Importer: HL7, FHIR and DASTA | AI scanned all files for format variants, proposed the adapter interface and error levels, then wrote the shared importer, the three adapters and their tests. I set the test cases, asked for the proposal before any code, and approved it. I asked whether bad inputs are kept and shown, which led to reporting unlisted files and content that is not imported, and whether logging makes sense; we settled on an import report without a separate log. I kept matching out of this step until the data is analysed. |

## Time spent

| Step | Work | Hours |
| --- | --- | --- |
| 0 | Preparation: assignment, repository, local model check |2|
| 1 + 2 | Database schema + Birth number protection | 1 |
| 3 | Importer: DASTA, HL7, FHIR | 1 |
| 4 | Timeline query: corrections, two times, matching, conflicts | |
| 5 | `GET /medications` | |
| 6 | `POST /ask` and eval | |
| 7 | README and final review | |
| | **Total** | |
