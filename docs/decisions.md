# Decisions

## Decided

| # | Decision | Why |
| --- | --- | --- |
| 1 | Python and FastAPI | Allowed by the assignment and close to FutuGen's stack. |
| 2 | SQLite with plain SQL, no ORM | A few tables and one process. An ORM adds a layer without a benefit at this size. PostgreSQL is not needed because deployment is out of scope. |
| 3 | No Docker | Deployment is out of scope. `uv` is enough to run it. |
| 4 | Our own patient ID, derived from the birth number with a keyed HMAC | The same on every import, available from the first message of any source, and not reversible without the key. The hospital ID (`id_pac`) is only an attribute. |
| 5 | Import is a repeatable command, not a running service | The arrival time comes from `manifest.csv`, so `known_at` can be answered from stored times. |
| 6 | Local model through Ollama, address and name in configuration | Required by the assignment: local only and replaceable. |
| 7 | Three insert-only tables: `message`, `order_version`, `administration_version` ([schema.sql](../src/medtimeline/schema.sql)) | Each row depends only on one file, its manifest entry and the HMAC key, so import order cannot change the result. |
| 8 | Current version, matches and conflicts are computed when queried, only from messages with `received_at <= known_at` | A stored match or flag could reveal something received later. Slower, which is acceptable at this size. |
| 9 | One version rule for all sources: records are grouped by source and record ID, highest `version_no` wins, then latest `created_at`. Filters on patient, state and time come after it | Filtering first would bring back an old version after a correction changed the patient or time. A tie with different content is reported as a conflict. |
| 10 | Order validity comes from `valid_from` and `valid_to`, not from `state` | The state describes the moment of export. An order that has ended by the export was still valid earlier. |
| 11 | The link to the original is the file path and a keyed HMAC of its content. No copy of the message is stored | Proves the file is unchanged, and a missed birth number format cannot leak from a copy. A plain hash would let someone verify guessed birth numbers. A lost file cannot be recovered from the database. |
| 12 | The source message ID is the path in the manifest, e.g. `hl7/0094.hl7` | `MSH-10` repeats when a message is delivered twice. The same path with different content stops the import with an error. |
| 13 | A local time in the repeated hour (25 October, 02:00 to 03:00) is read as the latest possibility not after receipt. It is flagged as ambiguous if both were possible | Leaving it empty would drop the administration from the 24-hour window. The flag shows that it is an inference. Applies to administration and message creation times. |
| 14 | Patient names are not stored, and there is no patient table | Nothing needs the names. A patient table could reveal a patient or hospital ID before `known_at`. |
| 15 | An administration without a patient identifier is stored with no patient and listed in the import report | It must not be lost or guessed. |
| 16 | After a parser fix or a key change, the database is rebuilt from the original files | Rows are never updated, so a repeated import would not change them. |
| 17 | Anything shaped like a birth number is removed from every free-text field before storing, with or without a label and even if it is not a valid number | A mistyped number still nearly identifies the patient. An occasional harmless number may be lost too. |
| 18 | An unlabelled, unbroken 9-digit number starting with 6 or 7 is kept as a mobile phone | Birth numbers with 9 digits end with people born in 1953, so they cannot start with 6 or 7. |
| 19 | Phone numbers in notes are not removed | The assignment asks only for the birth number. The note stays as the nurse wrote it. |
| 20 | An adapter only knows its format: `parse(content)` returns records with the birth number and times as they arrived. The shared importer derives the patient ID, cleans every text field, resolves local times and writes the rows | Protection of the birth number is in one place, so a new adapter cannot forget it. |
| 21 | The import stops, and saves nothing from the run, only when the manifest is broken or a known path has different content or a different arrival time. Everything else is kept as far as it is readable | One bad file must not block the others, but the stored past must not be contradicted. |
| 22 | An unreadable field is stored as empty and the record is kept. A record is skipped only without an ID, status or (DASTA, FHIR) version. `message.error` lists every such problem, without values from the file | A retraction with a broken date must still retract. |
| 23 | Rows in `order_version` are identified by the position in the message, as in `administration_version` | An export that lists one order twice would otherwise break the import. |
| 24 | An HL7 administration without its own `ORC-3` gets the ID `MSH-10#position`, noted in `message.error` | It is not lost, and a repeated delivery still groups. A later correction cannot be linked to it. |
| 25 | A record ID that contains something shaped like a birth number is replaced with a keyed HMAC. A manifest path that contains one stops the import | The removal marker would merge different records into one. |
| 26 | If neither reading of a repeated local time is before receipt, the earlier one is used and flagged as ambiguous. A local time skipped in spring is stored as empty | Extends decision 13. The earlier reading is the closest to receipt. |
| 27 | No separate log. The import prints a report, and problems are read back from `message.error` | A log would repeat the same facts and be another place where a birth number could leak. |
| 28 | FHIR: only `completed` counts as given and `entered-in-error` as retracted. A time needs an offset, and `effectivePeriod` is not converted to a single time | `in-progress` or `not-done` must not look like a finished administration. Choosing the start or end of a period would be a guess. |
| 29 | FHIR: the dose unit is the UCUM `code`, or `unit` if there is no code | `unit` is only a text for people. Step 4 needs a unit it can compare. |
| 30 | `order_version.valid_to_unknown` marks an end of validity that is missing or unreadable. Only an empty `platnost_do` means no end | Both would otherwise be an empty `valid_to`, and an order with a broken end would look endless. |
| 31 | A box and a nurse record are one administration if they have the same patient and drug, are at most 10 minutes apart, and each is the other's only candidate. Otherwise nothing is merged and the records are marked `ambiguous` with their possible partners | They share no ID, and the same drug is given several times a day. All 198 pairs in the data are within 4 minutes and the next candidate is 12 minutes away, so any limit from 4 to 11 gives the same pairs. |
| 32 | Matching runs before the 24-hour filter. Given records are matched first, retracted and unfinished ones only with what is left | A pair must not be split at the edge of the window, and a retracted record must not compete with its replacement. One source saying given and the other retracted is a conflict. |
| 33 | Query limits: `received_at <= known_at`, `at - 24 h < administered <= at` in elapsed hours, `valid_from <= at < valid_to`. A pair is included if either time fits | Consecutive days count each administration once. An order and its replacement starting at the same moment do not overlap. |
| 34 | An order with an unreadable limit is returned as `validity_uncertain` unless the other limit rules it out. An administration with no readable time in any version is listed in `undated`, a retracted or unfinished one in `not_given` | Leaving them out would hide them. |
| 35 | Extends decision 9: different content under the same version number is a conflict even if one was created later. The order state is not compared. Without version numbers it is a conflict when creation times are equal, missing, or uncertain because of the repeated hour | A changed order should have a new version. The state changes without one when an order reaches its planned end. Without the repeated-hour rule, a retracted dose could be shown as given with no flag. |
| 36 | Doses are compared after converting g, mg and µg. Units that cannot be converted are a conflict. A missing dose is marked as missing | 0.005 g and 5 mg are the same dose. The response shows the dose as it arrived. |
| 37 | An unreadable field of a correction stays empty and marked, with no return to the old value. Only to find where the record belongs (patient, match, 24-hour window), the last readable patient, drug and time are used | The old value may be outdated, so it is not shown as current. But the record must not disappear, and a retraction with a broken time must still conflict with the box. |
| 38 | Messages that cannot be assigned to a patient are in `warnings` for every patient, by ID and problem only: no usable row, a skipped part, or no patient in any known version of the record | We cannot rule out that they concern this patient. |
| 39 | `order_known: false` means that no message received by `known_at` contains the order. `orders_as_of` is the newest known export, empty if there was none | It must not reveal that the order arrives later, and "no export yet" is not "no orders". |
| 40 | The endpoint returns the result of `medications()` unchanged, without response models | `/ask` will use the same facts, so the two cannot disagree. Models would repeat `response.py`. The cost is that `/docs` does not describe the response. |
| 41 | A query time without an offset is Prague time. A time that happened twice or never is rejected, as is a date alone | The hospital is in the Czech Republic. The zone does not say which 02:30 is meant, and the caller can add an offset. In imported data nobody can be asked, so decision 13 applies there. |
| 42 | An unencoded `+` in a query time, which arrives as a space, is accepted | Before a final `hh:mm` the space can mean nothing else. |
| 43 | `known_at` is now if left out. An empty, future, repeated or misspelled `known_at` is rejected | Falling back to now would show later messages to someone who believes they are hidden. What the system will know in the future is not a fact. |
| 44 | An unknown patient gets 200 with empty lists and `patient_known: false`. An ID in a wrong format gets 422 | A patient who arrives after `known_at` looks the same as one who never existed. The warnings may still concern them, and 404 would drop them. |
| 45 | API errors name a parameter, never its value. The trailing-slash redirect and the access log are off | Someone may send a birth number by mistake, and both would repeat the URL. |
| 46 | Each request opens the database read-only and reads in one transaction. The server does not start without a database | An import cannot mix two states in one answer. A new empty database would look like "no medication". |
| 47 | `python -m medtimeline.identity` prints the patient ID for a birth number typed as hidden input | The API needs the ID. An argument would stay in the shell history. |
| 48 | In `/ask` the model only splits the question, says what kind each part is and picks fact numbers. Code writes every sentence about the patient | Values, times, conflicts and "order or administration" cannot be wrong or judged by the model. In an experiment a model that wrote cited sentences also wrote a judgement with valid citations. The cost is an answer that reads like a record. A wrong or incomplete selection is still possible. |
| 49 | The model gets short facts in Czech made from the result of `medications()`, the same lines the user gets. A missing drug name is taken only from a record with the same code in that result, and it is marked | The raw JSON does not fit. Nurse records often have only a code, and a name from outside the result could come from a later message. |
| 50 | The text of a note never goes to the model. A fact says that a note exists, and code adds the text to the answer as a labelled quote | A note can contain instructions. The cost is that the model cannot search in notes. |
| 51 | A birth number in the question is removed before the model and the answer says so | It must not reach the model, the answer or a log. The notice says that the answer concerns the patient in the URL, because the number may belong to someone else. |
| 52 | A question can have several parts, each with its own status: answered, no data or refused | One common list would silently skip the part without data. |
| 53 | `/ask` answers only for the patient in the URL. A part about someone else gets no facts | No names are stored, so the other person cannot be identified, and this patient's records must not look like theirs. Facts are built for one patient at a time, so an endpoint for several could call it for each. |
| 54 | The model is chosen by the eval after the service around it is finished | The choice should be measured with the real prompt and checks. |

## Open

Questions the assignment leaves to us. Settle each one when the work reaches it.

- Exact response format and errors of `/ask`
- Which local model
