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

## Open

Questions the assignment leaves to us. Settle each one when the work reaches it.

- Database schema
- Matching rule for box and nurse records
- Format of the source message ID
- Time boundaries of the medication query
- How to keep a link to the original message without a readable birth number
- Response format of both endpoints
- How `/ask` verifies citations and refuses clinical questions
- Which local model
