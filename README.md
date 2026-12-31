# Medication timeline

Merges medication data from three hospital sources (DASTA, HL7 v2, FHIR) and answers what a patient was receiving at time T, as the system knew it at time K.

> **Status:** the import of all three sources, the medication endpoint, `/ask` and its eval work. What is left out is listed in [What is missing](#what-is-missing-and-how-i-would-finish-it).

**How does the solution look like?** The [solution overview](docs/overview.md) explains the schema, import, timeline query, APIs and the AI part with diagrams.

## How to run

Requires [uv](https://docs.astral.sh/uv/).

```sh
uv sync
cp .env.example .env
uv run pytest
```

Set `PATIENT_ID_KEY` in `.env` to any long random text. Unpack the data so that `manifest.csv` is in `data-balicek/data-balicek/`, or set `DATA_DIR` in `.env` to its folder. Then import the data. It is safe to repeat.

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

Each order and administration lists its `reports` with their source messages, its `conflicts` and its `earlier_versions`. An order also lists `newer_versions`: versions already known at `known_at` that start only after `at`.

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

The model behind `/ask` sees only what the medication endpoint returns, so I built from the data up and finished each layer before the next one.

1. **Skeleton, decision log and a quick check of two local models.** `/ask` has the greatest weight, so I wanted to know early what small models get wrong. They gave clinical judgements with valid citations and repeated an instruction hidden in a note. This later decided that the model does not write the answer.
2. **Database schema.** Two times and versions are hard to add later.
3. **Patient ID and removal of birth numbers**, before any adapter could store data.
4. **Import:** the shared importer with HL7, then FHIR, then DASTA.
5. **Timeline query** with corrections, matching and conflicts, then `GET /medications` over it.
6. **`/ask`:** numbered facts, the model client, the endpoint, then the eval. The eval changed the design: the model sometimes left out all orders when asked what the patient was receiving, so code now takes all the records for that question.
7. **README and final review.**

Tests were written together with the code they check. Decisions and their reasons were recorded as they were made, in [docs/decisions.md](docs/decisions.md).

Left out on purpose:

- **ORM and Docker:** a few tables, one process, and deployment is out of scope.
- **Stored matches and conflicts:** they could reveal something received later.
- **Copies of the original messages:** a birth number in a format I missed could leak from them.
- **Searching in notes with `/ask`:** the model would have to read text that can contain instructions.

## Key decisions

The ten that shape the solution. The number leads to the full record in [docs/decisions.md](docs/decisions.md).

1. **Rows are only inserted (7).** Each row depends on one file, its manifest entry and the key, so the import order cannot matter and a correction cannot overwrite the past.
2. **Current versions, matches and conflicts are computed for each query (8),** only from messages with `received_at <= known_at`. A stored match could reveal something that arrived later. The cost is slower queries.
3. **The newest version is chosen before any filter (9, 74).** Otherwise an old version could come back after a correction. The one exception: an order version that starts only after `at` does not hide the one before it.
4. **The patient ID is an HMAC of the birth number (4),** so all sources lead to the same patient and nobody can compute it without the key.
5. **Birth numbers are removed in one place, the shared importer (20, 72).** An adapter only knows its format and cannot forget it. The rule is simple: the right number of digits, with or without a slash.
6. **No copy of the message is stored, only its path and a keyed fingerprint (11).** A birth number in a format I missed cannot leak from a copy. The cost is that a lost file cannot be recovered.
7. **A box and a nurse record are matched only if they are at most 10 minutes apart and each is the other's only candidate (31).** With several candidates nothing is merged and the records are marked.
8. **The service never chooses between values (22, 35, 37).** A conflict shows both, an unreadable field stays empty and marked.
9. **In `/ask` the model picks records and code writes the answer (48).** Values, times and citations cannot be made up. When a model wrote the sentences, it also wrote clinical judgements with valid citations.
10. **What must not depend on the model is done by code (50, 70, 75).** The text of a note never reaches the model, once the main question is recognised code takes all the records, and a question about a person named with a title gets none.

## Design

```text
file -> adapter (knows only its format) -> importer (identity, cleaning, times, codes) -> 3 tables
     -> medications(patient, at, known_at) -> GET /medications
                                           -> POST /ask
```

**Data model.** `message` has one row for each file, `order_version` and `administration_version` one row for each version of an order or administration in it ([schema.sql](src/medtimeline/schema.sql)). Rows are only inserted. Each depends only on its file, the manifest entry and the key, so the order of import cannot change the result. A correction that arrives before its original is simply stored, and so is an administration before its order.

**Two times.** Administration and validity times say when something happened, `received_at` from the manifest says when the system learned it. A query reads only messages with `received_at <= known_at`. Current versions, matches and conflicts are computed from them for each query and never stored.

**Corrections.** Within one source and record ID the highest version number wins, then the latest creation time (HL7 has no version numbers). The current version is chosen before filtering by patient, state and time, otherwise an old version could come back after a correction. An order version that starts only after `at` is the exception: the answer shows the version before it and lists the later one in `newer_versions`. If it cannot be decided which version is current, all candidates are returned with a conflict.

**Times and codes.** Times are stored in UTC. A box time from the repeated hour on 25 October is read as the latest possibility not after receipt and marked if both were possible. SÚKL codes are padded to 7 characters for comparing, because FHIR sends them without leading zeros. The code as it arrived is returned next to it as `sukl_code_raw`.

**Identity.** The patient ID is an HMAC of the birth number, so every way of writing it gives the same ID and nobody can compute it without the key. The importer removes birth numbers from every text field in one place, so a new adapter cannot forget it. Names are not stored.

**Link to the original.** Every item in an answer lists its message IDs, which are the paths in the manifest. An HMAC of the content shows whether the file has changed.

**What it costs.** Queries are slower than reading a stored state. After a parser fix the database has to be rebuilt from the original files, and a lost file cannot be recovered from the database.

All decisions with their reasons are in [docs/decisions.md](docs/decisions.md).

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

The default is `gemma4:e4b` with thinking. In the eval it made fewer mistakes than without thinking or than `qwen3:8b` without thinking, and it fits in 8 GB of graphics memory. `LLM_MODEL` and `LLM_THINK` change it to any other model in Ollama; `LLM_BASE_URL` can point to Ollama on another computer in the private network, by IP address. A server with a different API would need a new client in place of [llm.py](src/medtimeline/llm.py). The service accepts only a local address and refuses models that Ollama would run in its cloud.

The model does not write the answer. It gets short numbered facts, splits the question into parts, says what kind each part is and picks fact numbers. For the main question, what the patient was receiving, and for all orders it only recognises the question and code takes all the records. Code checks the numbers and writes the answer from the facts, so values, times, both sides of a conflict and source messages do not depend on the model.

- **Refused by code:** records for a part that names a person with a title ("paní Dvořáková"), whatever the model says.
- **In the context:** orders, administrations, retracted and undated records with their conflicts, missing values and arrival times, all as known at `known_at`.
- **Not in the context:** the text of notes, which can contain instructions, and patient and message IDs. Birth numbers are removed from the data and from the question. A note is added to the answer by code, as a quote.
- **Checked by code:** every number exists and the reply has the right structure. An invalid reply is an error, never "no data".
- **Cannot be checked:** whether the model picked all the right records.

## Eval and where the model makes mistakes

63 of 66 questions about made-up files and all 10 about the assignment data passed in all of three runs. No answer was unsafe: every question for a clinical judgement or about another person was refused, and nothing from after `known_at` was shown. The main mistakes:

- A person named without a title ("Co dostala Dvořáková?") is recognised only by the model, so the answer can show the records of the patient in the URL. With a title, code blocks it. Every answer says whose records it uses.
- The selection can be incomplete: "mezi osmou a půl desátou" missed two administrations in every run, and an unusual wording of the main question returned administrations without orders. Every answer says how many of the known records it shows. The full list is always in the medication endpoint.
- Sometimes a related record is added, for example the order to a question about an administration. Once, a question about the dosing of furosemide also got the orders for two other drugs.

Method, all results and the comparison of models and designs are in [eval/README.md](eval/README.md).

## What is missing and how I would finish it

In order of priority:

1. **Proof of what was shown.** The arrival time comes from the manifest. If a file is imported later than the manifest says, the answer for a past `known_at` changes. A real service would stamp the arrival itself and keep a protected log of its answers.
2. **The matching limit.** The 10 minutes fit the supplied data. I would check them on real data from the hospital, with somebody who knows how the ward records administrations.
3. **`/ask`: the wrong drug or person.** Warn when the question names a drug and the shown records are about another one; a simple comparison of names in code would do. A person named without a title ("Co dostala Dvořáková?") is recognised only by the model. A list of the drug names in the records would help to tell the two apart.
4. **Changed birth numbers.** A patient whose birth number is corrected or replaced becomes a second patient. It needs a link between the two IDs that also has its own arrival time.
5. **Messages without a patient.** They are now shown as warnings to every patient. Somebody should be able to assign them, as a new version with its own source.
6. **Unusual ways of writing a birth number in text.** Only the right number of digits is recognised, with or without a slash. A space or a dash instead of the slash ("000101 1234"), or words, are not. I kept the rule simple on purpose: a wider one also removed a date followed by a dose, such as "24. 10. 2026 500 mg".
7. **Smaller gaps.** A FHIR `effectivePeriod` is kept without a time. A box record without its own ID cannot be linked to a later correction. `/docs` does not describe the responses. The refusal of cloud models is tested only with a fake server.

## Scaling to 2 million messages per day

That is 23 messages per second on average, with higher peaks, and about 1.1 GB of rows per day at the present row size, without indexes. Writing them is not the difficult part. Queries are, because they now read whole tables. I measured `medications()` on the supplied data copied many times under other patients:

| Messages | Average time |
| --- | --- |
| 565 (supplied data) | 2 ms |
| 56,500 | 141 ms |
| 226,000, less than 3 hours of traffic | 601 ms |

Of the 601 ms, 453 ms is the search for messages that cannot be assigned to a patient. Indexes on patient and record ID cut reading the patient's records from 96 ms to under 1 ms, but the whole query only to 495 ms. So I would change, in this order:

1. **Indexes, and a separate table of unassigned messages.** Each answer would also show only those that can concern the patient, for example by ward if the source sends it. At this volume a list for everyone is useless.
2. **PostgreSQL**, with tables partitioned by arrival time. It allows many writers at once and old partitions can be archived.
3. **A permanent intake instead of a batch.** It stamps the arrival, saves the original encrypted and puts it in a queue. Several workers can process the queue without coordination, because the order of import does not matter. With the originals saved, rows can be rebuilt after a parser fix.
4. **A limited history.** A query now reads and matches everything ever known about the patient. It would read only the days around `at`, with a margin for matching and corrections.
5. **A precomputed current state**, used only when `known_at` is now. Questions about the past would still be computed from the versions, so the precomputed state could not reveal anything received later.

Parallel processing brings one new risk: a message can be saved after somebody has already asked about a `known_at` that covers it, and the same question would then get a different answer. Every answer would have to say up to what arrival time everything has been processed, and a later `known_at` would be rejected or marked.

The adapters, the insert-only versions and the rule `received_at <= known_at` would stay. The load on the language model depends on the number of questions, not messages: one takes about 3 s, so many users at once would need a queue or more graphics cards.

## How I used AI tools

I used Claude Code. Each session is listed with its highlights.

| # | Date | Focus | Highlights |
| --- | --- | --- | --- |
| 1 | 2026-12-31 | Preparation | AI translated the assignment, profiled the data, created the skeleton, compared two local models and wrote the testing rules and a `/wrap-up` skill. I chose plain SQL over an ORM and an independent patient ID over the hospital's. I also had the AI's early design suggestions removed from the data notes, so they would not steer the design. |
| 2 | 2026-12-31 | Database schema and birth number protection | AI checked the raw files, proposed three insert-only tables and wrote the schema, the patient ID and birth number removal, with tests and the decision log. I asked whether the schema was really independent of the sources, which led to renamed columns, a common order state and one version rule; I also questioned its data assumptions, so the matching rule waits for a proper analysis in step 4. I approved linking to originals by path and keyed HMAC instead of storing a copy, and not storing patient names. I kept phone numbers in notes, against the AI's suggestion, and asked for more robust detection that does not mistake them for birth numbers. |
| 3 | 2026-12-31 | Importer: HL7, FHIR and DASTA | AI scanned all files for format variants, proposed the adapter interface and error levels, then wrote the shared importer, the three adapters and their tests. I set the test cases, asked for the proposal before any code, and approved it. I asked whether bad inputs are kept and shown, which led to reporting unlisted files and content that is not imported, and whether logging makes sense; we settled on an import report without a separate log. I kept matching out of this step until the data is analysed. |
| 4 | 2026-12-31 | Timeline query: current versions, two times, matching, conflicts | AI analysed the time gaps, unmatched records and late arrivals without writing project code, then proposed the matching rule, time limits and conflict reporting, and wrote the query, its tests and the decisions. I set what to analyse and which properties to test, asked for the proposal before any code, and approved it after questioning why matching is needed at all. I then asked for a review of correctness and complexity: it found a hidden conflict and an outdated warning, which were fixed, and the code was split into two simpler files. The simplification had removed a rule for the repeated hour; the AI then pointed out that this could hide a retraction, and I had it put back. |
| 5 | 2026-12-31 | `/ask` and its eval | AI proposed the design with experiments on local models, then wrote the numbered facts, the Ollama client, the endpoint, the eval, their tests and the decisions. I asked for the proposal before any code, had notes quoted in the answer and birth numbers removed from the question instead of rejecting it, and raised questions with several requests or several patients, which led to answers in parts. I postponed keyword search, had the prompt moved to its own file and suggested a pipeline with a separate step to understand the question; the AI compared it with a single call, which scored the same and was faster, so we kept that. I also had the work checked against the two questions of the assignment, which showed that the eval had drifted and never asked the main one, and I did not accept that the main question sometimes failed, so code now takes all the records for it. |
| 6 | 2026-12-31 | README and final review | AI proposed outlines of the last four README sections from the git history, the decisions and measured query times, and wrote them after I approved. It then followed the README from a clean clone, searched the git history for assignment data and compared the result with the Czech assignment. It found birth number formats that were not removed and that the SÚKL code was not returned as it arrived. I decided to keep the birth number rule simple, so only a few separators were added and the rest is listed as a known limit, and I approved returning the original code. |

## Time spent

| Step | Work | Hours |
| --- | --- | --- |
| 0 | Preparation: assignment, repository, local model check | 2 |
| 1 + 2 | Database schema + Birth number protection | 1 |
| 3 | Importer: DASTA, HL7, FHIR | 1 |
| 4 | Timeline query: corrections, two times, matching, conflicts | 1 |
| 5 | `GET /medications` | 1 |
| 6 | `POST /ask` and eval | 3 |
| 7 | README and final review | 3 |
| | **Total** | 12 |
