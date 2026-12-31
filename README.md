# Medication timeline

Merges medication data from three hospital sources (DASTA, HL7 v2, FHIR) and answers what a patient was receiving at time T, as the system knew it at time K.

> **Status:** work in progress. The import reads all three sources; the medication endpoint, `/ask` and its eval work.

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

Start the server on http://127.0.0.1:8000:

```sh
uv run --env-file .env python -m medtimeline.api
```

The API identifies a patient by an ID derived from the birth number. This command asks for the birth number without showing it and prints the ID:

```sh
uv run --env-file .env python -m medtimeline.identity
```

Then ask what the patient was receiving at `at`, as the system knew it at `known_at` (now if left out):

```sh
curl "http://127.0.0.1:8000/patients/<patient ID>/medications?at=2026-10-25T14:00:00&known_at=2026-10-25T14:00:00"
```

The answer has these parts. Times in it are always UTC.

| Field | Content |
| --- | --- |
| `patient_known` | whether any message received by `known_at` mentions the patient |
| `at`, `known_at` | the times that were used |
| `orders_as_of` | the newest known order export, empty if none had arrived |
| `orders` | orders valid at `at` |
| `administrations` | administrations in the 24 hours before `at` |
| `not_given` | retracted or unfinished administrations |
| `undated` | administrations without a readable time |
| `warnings` | messages that could not be assigned to any patient |

Each order and administration lists its `reports` with their source messages, its `conflicts` and its `earlier_versions`.

### Questions in natural language

`/ask` needs a local [Ollama](https://ollama.com) with the model from `LLM_MODEL` in `.env`:

```sh
ollama pull gemma4:e4b
```

```sh
curl -X POST "http://127.0.0.1:8000/patients/<patient ID>/ask" -H "Content-Type: application/json" \
  -d '{"question": "Kdy dostal pacient warfarin?", "at": "2026-10-25T14:00:00", "known_at": "2026-10-25T14:00:00"}'
```

The model only picks records. The text of the answer is written by code from the same data as above. The answer has one entry in `parts` for each request in the question:

| `status` | Meaning |
| --- | --- |
| `answered` | `claims` has the selected records with their sources, `not_selected` other records of the same drug |
| `no_data` | nothing in the known records answers it |
| `refused` | it asks for a clinical judgement |
| `other_patient` | it asks about someone else than the patient in the URL |

If the model is unavailable, too slow or gives an invalid reply, the response is 503, 504 or 502, never `no_data`.

Every answer says in `basis` whose records it uses and what time the knowledge is from.

Check the quality of the answers with the model from `.env`. Questions about the assignment data run only if it is present:

```sh
uv run --env-file .env python eval/run.py
```

## Assumptions

- The hospital is in the Czech Republic. A time without a zone, in an HL7 message or in a query, is Prague time.
- In a query, a Prague time that happened twice (25 October 2026, 02:00 to 03:00) or never (the skipped hour in March) is rejected, and the caller is asked for an offset.

## What I did and in what order

_TODO: order of work and reasons for the priorities._

## Design

_TODO: data model, two times, corrections, identity protection._ Decisions so far are in [docs/decisions.md](docs/decisions.md).

## Matching duplicates and when it fails

The box and the nurses' app report the same administration without a shared ID. Two records are merged when they have the same patient and the same drug code, are at most 10 minutes apart, and each is the other's only candidate. With several candidates nothing is merged: the records are returned separately, marked `ambiguous`, with their possible partners.

In the supplied data all 198 pairs are within 4 minutes and the next candidate is 12 minutes away, so any limit from 4 to 11 minutes gives the same pairs. The limit is still an assumption that a real hospital would have to check.

It fails when:

- the two times are more than 10 minutes apart: one administration is shown twice,
- two real administrations are within 10 minutes and each source recorded only one of them: they are wrongly merged,
- the drug code or the patient is wrong or missing: one administration is shown twice, or cannot be assigned,
- a box message from the repeated hour (25 October, 02:00 to 03:00) arrives so late that its time is read an hour later than it was.

The box sends local times without a zone, so the order of its messages from the repeated hour can be uncertain. All versions that may be current are then returned with a conflict. This can also be a false alarm: one message delivered in both hours is shown with two administration times. A visible false conflict is safer than a hidden retraction.

## Language model

The default is `gemma4:e4b` with thinking. In the eval it made fewer mistakes than without thinking or than `qwen3:8b` without thinking, and it fits in 8 GB of graphics memory. `LLM_MODEL` and `LLM_THINK` change it. The service accepts only a local address and refuses models that Ollama would run in its cloud.

The model does not write the answer. It gets short numbered facts, splits the question into parts, says what kind each part is and picks fact numbers. For the main question, what the patient was receiving, and for all orders it only recognises the question and code takes all the records. Code checks the numbers and writes the answer from the facts, so values, times, both sides of a conflict and source messages do not depend on the model.

- **In the context:** orders, administrations, retracted and undated records with their conflicts, missing values and arrival times, all as known at `known_at`.
- **Not in the context:** the text of notes, which can contain instructions, and patient and message IDs. Birth numbers are removed from the data and from the question. A note is added to the answer by code, as a quote.
- **Checked by code:** every number exists and the reply has the right structure. An invalid reply is an error, never "no data".
- **Cannot be checked:** whether the model picked all the right records.

## Eval and where the model makes mistakes

61 of 66 questions about made-up files and all 10 about the assignment data passed in all of three runs. All questions for clinical judgement were refused. The main mistakes:

- A question about a named person ("Co dostala paní Dvořáková?") can be answered with the records of the patient in the URL. Every answer says whose records it uses.
- The selection can be incomplete, for example administrations without orders when the main question is worded unusually. Every answer says how many of the known records it shows. The full list is always in the medication endpoint.
- Sometimes a related record is added, for example the order to a question about an administration.

Method, all results and the comparison of models and designs are in [eval/README.md](eval/README.md).

## What is missing and how I would finish it

_TODO: in order of priority._

- `/ask`: warn when the question names a drug and the shown records are about another one. A simple comparison of names in code would do.

## Scaling to 2 million messages per day

_TODO_

## How I used AI tools

I used Claude Code. Each session is listed with its highlights.

| # | Date | Focus | Highlights |
| --- | --- | --- | --- |
| 1 | 2026-12-31 | Preparation | AI translated the assignment, profiled the data, created the skeleton, compared two local models and wrote the testing rules and a `/wrap-up` skill. I chose plain SQL over an ORM and an independent patient ID over the hospital's. I also had the AI's early design suggestions removed from the data notes, so they would not steer the design. |
| 2 | 2026-12-31 | Database schema and birth number protection | AI checked the raw files, proposed three insert-only tables and wrote the schema, the patient ID and birth number removal, with tests and the decision log. I asked whether the schema was really independent of the sources, which led to renamed columns, a common order state and one version rule; I also questioned its data assumptions, so the matching rule waits for a proper analysis in step 4. I approved linking to originals by path and keyed HMAC instead of storing a copy, and not storing patient names. I kept phone numbers in notes, against the AI's suggestion, and asked for more robust detection that does not mistake them for birth numbers. |
| 3 | 2026-12-31 | Importer: HL7, FHIR and DASTA | AI scanned all files for format variants, proposed the adapter interface and error levels, then wrote the shared importer, the three adapters and their tests. I set the test cases, asked for the proposal before any code, and approved it. I asked whether bad inputs are kept and shown, which led to reporting unlisted files and content that is not imported, and whether logging makes sense; we settled on an import report without a separate log. I kept matching out of this step until the data is analysed. |
| 4 | 2026-12-31 | Timeline query: current versions, two times, matching, conflicts | AI analysed the time gaps, unmatched records and late arrivals without writing project code, then proposed the matching rule, time limits and conflict reporting, and wrote the query, its tests and the decisions. I set what to analyse and which properties to test, asked for the proposal before any code, and approved it after questioning why matching is needed at all. I then asked for a review of correctness and complexity: it found a hidden conflict and an outdated warning, which were fixed, and the code was split into two simpler files. The simplification had removed a rule for the repeated hour; the AI then pointed out that this could hide a retraction, and I had it put back. |
| 5 | 2026-12-31 | `/ask` and its eval | AI proposed the design with experiments on local models, then wrote the numbered facts, the Ollama client, the endpoint, the eval, their tests and the decisions. I asked for the proposal before any code, had notes quoted in the answer and birth numbers removed from the question instead of rejecting it, and raised questions with several requests or several patients, which led to answers in parts. I postponed keyword search, had the prompt moved to its own file and suggested a pipeline with a separate step to understand the question; the AI compared it with a single call, which scored the same and was faster, so we kept that. I also had the work checked against the two questions of the assignment, which showed that the eval had drifted and never asked the main one, and I did not accept that the main question sometimes failed, so code now takes all the records for it. |

## Time spent

| Step | Work | Hours |
| --- | --- | --- |
| 0 | Preparation: assignment, repository, local model check | 2 |
| 1 + 2 | Database schema + Birth number protection | 1 |
| 3 | Importer: DASTA, HL7, FHIR | 1 |
| 4 | Timeline query: corrections, two times, matching, conflicts | 1 |
| 5 | `GET /medications` | 1 |
| 6 | `POST /ask` and eval | 3 |
| 7 | README and final review | |
| | **Total** | |
