# Culprit benchmarks

Run the Python commands from the repository root with Python 3.14 and `uv`.

## Local benchmarks

```sh
uv run python benchmarks/run_local_benchmarks.py --output outputs/benchmarks/results_local.json
```

The offline run covers RQ1 linter accuracy (37 labeled fixtures), RQ2 scaling (21 conditions), and RQ4 runtime fidelity (six positive cases and two Level 3 state-space checks). It uses the bundled `content/manor` pack by default. To include the four retrospective chapters, pass `--pack PATH` and `--chapters-dir PATH` for a compatible pack and a chapter directory with an `index.json` catalog numbered 1–4.

## RQ3 paired synthesis

```sh
uv run pytest -n 4 benchmarks/test_rq3_benchmark.py
uv run python benchmarks/run_rq3_benchmark.py --dry-run
```

The dry run checks the structured-output contracts and exercises checkpointing with mock responses. The live run uses Sign in with ChatGPT (SIWC) and requires access to the selected model.

```sh
uv run culprit siwc login
uv run python benchmarks/run_rq3_benchmark.py \
  --model gpt-6.2-sol --effort high --limit 24 --workers 8 --budget 5 \
  --state-dir outputs/benchmarks/rq3-sol/state --out outputs/benchmarks/rq3-sol/results.json
```

Use `--pack PATH` to select a different pack, or repeat the same command with `--resume` to continue from its checkpoints.

The frozen [local results](results/results_local.json) include aggregate measurements of the retrospective chapters. The frozen [RQ3 results](results/results_rq3_sol.json) record the original 24-theme run. The commands above reproduce the protocols with the public inputs.

## Lean axiom audit

```sh
cd formal
lake clean && lake build && lake env lean Culprit/Audit.lean
```

`lean-toolchain` pins Lean 4.36.0. The audit prints the axiom dependencies of 21 theorems.
