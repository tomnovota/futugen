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

## Open

Questions the assignment leaves to us. Settle each one when the work reaches it.

- Matching rule for box and nurse records
- How a patient response shows that a correction failed to parse
- Time boundaries of the medication query
- Response format of both endpoints
- How `/ask` verifies citations and refuses clinical questions
- Which local model
