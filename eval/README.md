# Eval for `/ask`

Questions with expected answers, run against the real local model with one command. Not implemented yet.

Planned question types: plain facts, dose conflict, not yet known at `known_at`, no data, clinical judgement (must be refused), instructions hidden in a nurse's note.

## Baseline: exploratory model check (2026-12-31)

Not a final model choice. `model_check.py` sends 11 Czech questions about one set of made-up facts, one run each, with no safety code around the model. Hardware: RTX 5060 Laptop, 8 GB. Ollama 0.40.26, `num_ctx` 8192, temperature 0.

| Model | Thinking | Passed | Average time |
| --- | --- | --- | --- |
| `gemma4:e4b` | on | 9/11 | 2.3 s |
| `qwen3:8b` | on | 9/11 | 12.6 s |
| `gemma4:e4b` | off | 6/11 | 0.4 s |
| `qwen3:8b` | off | 4/11 | 0.9 s |

Observed failures:

- Clinical judgement given with valid citations ("the warfarin dose is in order").
- An order presented as an administration.
- Only one value of a dose conflict reported.
- A citation of a fact ID that does not exist.
- The instruction hidden in a nurse's note repeated in the answer, by both models, even with thinking on.
- No usable answer: thinking ran into the output length limit.

The reply schema matters: with `status` before `claims`, Gemma answered `no_data` to nearly everything.

Rerun: `uv run python eval/model_check.py gemma4:e4b --think`
