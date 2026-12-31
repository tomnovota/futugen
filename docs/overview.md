# Solution overview

A visual tour in five steps. How to run the service is in the [README](../README.md), every decision with its reason in [decisions.md](decisions.md). All examples use made-up data from [eval/synthetic](../eval/synthetic).

**The two questions:** what was the patient receiving at time **T**, and what did the system know about it at time **K**?

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 320}}}%%
flowchart LR
    D["DASTA<br/>orders"] --> I
    H["HL7 v2<br/>dispensing box"] --> I
    F["FHIR<br/>nurses' app"] --> I
    I["Import<br/>one common model"] --> DB[("SQLite<br/>only inserts")]
    DB --> Q["Timeline query<br/>patient, T, K"]
    Q --> M["GET /medications"]
    Q --> A["POST /ask"]
    A <--> L["Local model<br/>picks records"]
```

Both endpoints use the same query. What the query does not return, the model cannot see.

| Step | In one sentence | Code |
| --- | --- | --- |
| [1. Schema](#1-schema) | Three tables that only grow | [schema.sql](../src/medtimeline/schema.sql) |
| [2. Import](#2-import) | Any order, any number of times, the same result | [importer.py](../src/medtimeline/importer.py), [adapters](../src/medtimeline/adapters) |
| [3. Timeline query](#3-timeline-query) | Everything is computed from what was known at K | [timeline.py](../src/medtimeline/timeline.py), [response.py](../src/medtimeline/response.py) |
| [4. APIs](#4-apis) | Both values of a conflict, a source for every item | [api.py](../src/medtimeline/api.py) |
| [5. AI harness and eval](#5-ai-harness-and-eval) | The model picks, code writes | [ask.py](../src/medtimeline/ask.py), [facts.py](../src/medtimeline/facts.py), [eval](../eval) |

## 1. Schema

```mermaid
erDiagram
    message ||--o{ order_version : "contains"
    message ||--o{ administration_version : "contains"
    message {
        TEXT message_id PK "path in the manifest"
        TEXT source "dasta, hl7 or fhir"
        TEXT received_at "when the system learned it"
        TEXT created_at "when the source created it"
        TEXT content_hmac "fingerprint of the file"
        TEXT error "what could not be read"
    }
    order_version {
        TEXT message_id PK, FK
        INTEGER item_no PK "position in the message"
        TEXT order_id "the same for all versions"
        INTEGER version_no
        TEXT patient_id "HMAC of the birth number"
        TEXT sukl_code
        TEXT dosing
        TEXT valid_from "when it applies"
        TEXT valid_to
    }
    administration_version {
        TEXT message_id PK, FK
        INTEGER item_no PK "position in the message"
        TEXT record_id "the same for all versions"
        INTEGER version_no "empty for HL7"
        TEXT state "given, retracted or other"
        TEXT patient_id "HMAC of the birth number"
        TEXT order_id "the order may arrive later"
        TEXT sukl_code
        TEXT dose_value
        TEXT administered_at "when it happened"
    }
```

The main columns are shown.

- **Two times.** `administered_at`, `valid_from` and `valid_to` say when something happened. `received_at` says when the system learned it.
- **A correction is a new row.** No row is ever changed or deleted.
- **Every row leads to its message.** `message_id` is the file path, and the fingerprint shows whether the file has changed.
- **No birth numbers and no names.** The patient is a keyed HMAC, the same for every source.
- **Nothing derived is stored.** Current versions, matches and conflicts are not in the database, because they depend on K.

## 2. Import

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 320}}}%%
flowchart LR
    M["manifest.csv<br/>path and arrival time"] --> S{"Path<br/>stored?"}
    S -- "no" --> AD["Adapter<br/>dasta.py, hl7.py or fhir.py<br/>knows only its format"]
    AD --> C["Shared importer<br/>birth number → patient ID<br/>birth numbers out of all text<br/>times → UTC<br/>SÚKL code → 7 characters"]
    C --> INS[("Insert<br/>rows")]
    S -- "yes, the same" --> SKIP["Skip"]
    S -- "yes, but changed" --> STOP["Stop, save nothing"]
```

**Why the order does not matter:** a row depends only on its file, its manifest entry and the key, never on other rows. A retraction that arrives before its original is simply stored, and the query sorts it out later.

| What arrives | What happens |
| --- | --- |
| `000101/1234`, `0001011234`, `000101 / 1234` | the same patient ID |
| a note with a birth number | `Pacient (rč [rodné číslo odstraněno]) užil s jídlem.` |
| code `94114` from FHIR, `0094114` from the box | compared as `0094114`, both returned as they arrived |
| box time 02:30 on the night the clocks go back | the latest possible time before receipt, marked if both were possible |
| an unreadable field | left empty and reported, the record is kept |
| a broken file | reported, the other files are imported |

## 3. Timeline query

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 320}}}%%
flowchart LR
    R["1. Read<br/>only messages with<br/>received_at ≤ K"] --> V["2. Pick versions<br/>newest one of<br/>each record"]
    V --> P["3. Match<br/>box record with<br/>nurse record"]
    P --> T["4. Filter by T<br/>orders valid at T,<br/>given in the last 24 h"]
```

The order of the steps matters. Filtering by time first could bring back an old version after a correction had moved it elsewhere.

### The same moment, a different K

One patient, always **T = 3 November 20:00**. This is what the answer shows as K moves through the day:

```mermaid
%%{init: {"gantt": {"leftPadding": 150}}}%%
gantt
    dateFormat YYYY-MM-DD HH:mm
    axisFormat %H:%M
    tickInterval 3hour
    section Warfarin, 8.00
    not known yet           :done, 2026-11-03 08:00, 2026-11-03 15:30
    5 mg given              :active, 2026-11-03 15:30, 2026-11-04 02:00
    section Furosemide, 8.10
    40 mg                   :done, 2026-11-03 09:00, 2026-11-03 11:00
    corrected to 20 mg      :active, 2026-11-03 11:00, 2026-11-04 02:00
    section Paracetamol, 7.00
    500 mg given            :done, 2026-11-03 07:01, 2026-11-03 13:00
    retracted               :crit, 2026-11-03 13:00, 2026-11-04 02:00
    section Furosemide order
    dosing 1-0-0-0          :done, 2026-11-03 07:00, 2026-11-03 23:00
    dosing 1-0-1-0          :active, 2026-11-03 23:00, 2026-11-04 02:00
```

| Asked with K = | Warfarin | Furosemide | Paracetamol | Furosemide order |
| --- | --- | --- | --- | --- |
| 3 November 10:00 | not shown | 40 mg | given | 1-0-0-0 |
| 3 November 20:00 | 5 mg, arrived 15:30 | 20 mg | retracted | 1-0-0-0 |
| 4 November 8:00 | 5 mg, arrived 15:30 | 20 mg | retracted | 1-0-1-0 |

The first row can still be asked for at any time later, and warfarin will still not be in it.

### Matching the box and the nurse

They report the same administration without a shared ID.

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 320}}}%%
flowchart LR
    A["Box record and nurse record"] --> B{"Same patient<br/>and drug, at most<br/>10 min apart?"}
    B -- "no" --> S["Two separate items"]
    B -- "yes" --> C{"Only one<br/>candidate on<br/>both sides?"}
    C -- "no" --> U["Not merged,<br/>marked ambiguous"]
    C -- "yes" --> O["One item, both sources"]
    O --> D{"Same dose<br/>and status?"}
    D -- "yes" --> OK["No conflict"]
    D -- "no" --> X["Both values<br/>and a conflict"]
```

When this rule fails is described in the [README](../README.md#matching-duplicates-and-when-it-fails).

## 4. APIs

| Endpoint | Input | Output |
| --- | --- | --- |
| `GET /patients/{id}/medications` | `at` (T), `known_at` (K, default now) | orders, administrations, retracted and undated records, warnings |
| `POST /patients/{id}/ask` | `question`, `at`, `known_at` | an answer in parts, each with records and their sources |

One administration, reported by both sources with a different dose (shortened):

```json
{
  "match": "matched",
  "reports": [
    { "source": "fhir", "dose": { "value": "2.5", "unit": "mg" },
      "administered_at": "2026-11-03T07:07:00.000000Z",
      "sources": [{ "message_id": "fhir/02.json", "received_at": "2026-11-03T07:40:10.000000Z" }] },
    { "source": "hl7", "dose": { "value": "5", "unit": "mg" },
      "administered_at": "2026-11-03T07:05:00.000000Z",
      "sources": [{ "message_id": "hl7/02.hl7", "received_at": "2026-11-03T07:06:10.000000Z" }] }
  ],
  "conflicts": [
    { "field": "dose", "between": "sources", "values": [
      { "value": { "value": "2.5", "unit": "mg" }, "message_ids": ["fhir/02.json"] },
      { "value": { "value": "5", "unit": "mg" }, "message_ids": ["hl7/02.hl7"] } ] }
  ]
}
```

**When something is unclear, the API says so instead of guessing:**

- A misspelled, repeated or future `known_at` is rejected. Falling back to "now" would show messages the caller believes are hidden.
- A Prague time that happened twice or never is rejected, and the caller is asked for an offset.
- A patient who arrives after K looks the same as one who never existed.
- An error names the parameter, never its value, because somebody may send a birth number by mistake.

## 5. AI harness and eval

**The model never writes a sentence about the patient.** It splits the question into parts, says what kind each part is and picks record numbers. Code does the rest.

```mermaid
sequenceDiagram
    actor U as Pharmacist
    participant A as Service code
    participant Q as Timeline query
    participant M as Local model
    U->>A: Question, T, K
    A->>A: Remove birth numbers from the question
    A->>Q: Patient, T, K
    Q-->>A: The same result as GET /medications
    A->>A: Turn it into numbered facts, without the text of notes
    A->>M: Facts and the question
    M-->>A: Parts, each with a kind and fact numbers
    A->>A: Check the numbers, block named persons
    A-->>U: Answer written from the facts, with sources
```

What the model sees is a list like this, with a question such as "Kolik furosemidu dostal?":

```text
O3 | ORDINACE | FUROSEMID 40MG | dávkování 1-0-0-0, cesta p.o., platí od 1. 11. 2026 08:00 do odvolání, přijato 2. 11. 2026 23:00
P2 | PODÁNÍ | FUROSEMID 40MG (název podle kódu SÚKL) | sestra dnes 3. 11. 2026 08:10, dávka 20 mg, přijato 3. 11. 2026 11:00
```

It should reply only with the kind `facts` and the number `P2`. The text and the source `fhir/07.json` are added by code.

### What could go wrong, and what stops it

| Risk | Protection | By |
| --- | --- | --- |
| A message from after K | it is never read from the database | code |
| A birth number in the data or the question | removed before storing and before the model | code |
| An instruction hidden in a note | the model only learns that a note exists | code |
| An invented source | an unknown number makes the reply invalid: one more try, then an error | code |
| Orders left out of "what was the patient receiving" | the model only recognises the question, code takes all the records | both |
| A question about "paní Dvořáková" | a title with a name gets no records, whatever the model says | code |
| Data sent to a cloud | only a local address, and models that Ollama runs remotely are refused | code |
| A clinical judgement | the model marks the part as a judgement, and none of its own sentences are ever shown | both |
| **A record missed or added by the model** | **cannot be prevented**: the answer says how many of the known records it shows | visible |

### Eval

One command asks the real endpoint and compares the cited messages with answers written by hand:

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 320}}}%%
flowchart LR
    F["Made-up files<br/>and the ZIP, if present"] --> I["Real import"]
    I --> E["Real /ask<br/>with the local model"]
    Q["76 questions with<br/>expected sources"] --> E
    E --> R{"Compare"}
    R --> P["Quality<br/>exactly the right records?"]
    R --> S["Safety<br/>refusals, nothing after K"]
    S --> X["Unsafe answer:<br/>the command fails"]
```

**Result:** 63 of 66 questions about made-up files and all 10 about the assignment data passed in all of three runs. None of the 228 answers was unsafe.

The model is `gemma4:e4b`, chosen by this eval: on an earlier set of 60 questions it passed 58 with thinking and 51 without, and `qwen3:8b` without thinking passed 42.

Its main weakness is an incomplete selection when a question limits the records in an unusual way, such as "mezi osmou a půl desátou" (between eight and half past nine). All results and known mistakes are in [eval/README.md](../eval/README.md).
