# AGENTS.md

## Start here

- `edge.py` handles telemetry replay, the TTL cache, aggregation, and JEV policy decisions. `semantic.py` handles local SLM scoring, audit records, and heuristic fallback.
- `firmware/` contains the Contiki-NG sensor, CoAP collector, and telemetry encoding. `cooja.py` and `run-cooja.sh` generate and run a scenario and export its trace. `benchmark.py` compares policies on the same input trace.
- Search tracked source with `git grep -n -e 'pattern' -- . ':(exclude)results/**' ':(exclude)output/**'`. For experiment questions, start with `results/summary.json` and `docs/research-plan.md` before opening raw traces, logs, or PDFs.

## Verify the change

- From the repo root, run `python3 -m unittest discover -s tests -v` (Python 3.11+). These tests use the standard library and run without a downloaded model or Cooja.
- For firmware, scenario, or trace-export changes, run `bash run-cooja.sh line 17 1 1 .cache/smoke` in Ubuntu or WSL2. Follow the [README](README.md#reproduce-the-pilot) for pinned revisions and Java 25 setup.
- Use fresh `.cache/` directories for reruns. Keep tracked results and reports out of routine code changes. Fetch model inputs and run the full experiment matrix only when needed to verify the task.

## Preserve experiment behavior

- Keep hard alerts on the immediate path, including late arrivals and SLM failures. Keep the heuristic fallback available.
- Use the same input trace, arrival timestamps, and generated reference stream when comparing policies. Describe modeled backhaul energy and measured mote or host quantities separately.
