# Culprit: Counterexample-Guided LLM Synthesis for Verifiably Fair Mystery Trials

[한국어 (Korean)](README.ko.md)

**Culprit** is a neuro-symbolic synthesis and verification framework for interactive mystery trials. Given a neutral world pack (floorplan topology, cast, items, and voice profiles), Culprit compiles an LLM-authored causal blueprint into an Answer Set Programming (ASP) logic program, repairs semantic counterexamples with **Clingo** in a tiered **CEGIS** (Counterexample-Guided Inductive Synthesis) loop, renders investigation scenes and courtroom dialogue around the frozen proof structure, and executes the resulting case with the **exact same Clingo judgment engine** used at verification time.

> **Language note:** The core engine, formal semantics, static analyzer, CLI, and documentation are in English. The bundled neutral example packs (`content/sample`, `content/manor`) and default compiler dialogue prompts currently generate Korean courtroom and investigation prose.

---

## Why Culprit?

Generating playable detective fiction with LLMs routinely fails in ways that are hard to catch by reading prose alone:

- **Hidden contradictions & Ex Falso explosions**: an inconsistent premise makes every claim trivially refutable or provable.
- **Silver-bullet leaps & shallow deductions**: a single card solves a debate without combining premises or invoking a case rule.
- **Unfair mystery tricks**: the proof depends on a rule or fact the player was never shown before the debate.
- **Dead rounds & non-unique endings**: winning a debate fails to eliminate any innocent explanation, or the final board still admits an alternative innocent world.
- **UI side-channel leaks**: offering an `[Agree]` button on only one statement immediately reveals the intended move.

Culprit treats a mystery trial as a **formal deductive program** over Answer Set Programming and enforces fairness invariants statically before a single line of prose is accepted.

---

## Architecture

```mermaid
flowchart LR
    Pack["Content Pack<br/>(board, cast, items)"] --> S1A["Stage 1A: Blueprint<br/>Cover-Up Loop IR"]
    S1A --> S1B["Stage 1B: ASP Compiler<br/>core, rules, cards, debates"]
    S1B --> Lint["Clingo Verifier & Linter<br/>E000-E012, W001 (T1-T4)"]
    Lint -->|"T1-T3: counterexamples<br/>& surviving worlds"| LPatch["Localized Logic Patch<br/>(fallback: full recompile)"]
    LPatch --> Lint
    Lint -->|"T4: dead facts /<br/>surface metadata"| DCE["Deterministic DCE +<br/>Logic-Frozen Surface Patch"]
    DCE --> Lint
    Lint -->|"0 errors"| S2["Stage 2: Trial Dialogue<br/>(logic & ASP frozen)"]
    S2 --> S3["Stage 3: Investigation Scenes<br/>(ordered piles & exposures)"]
    S3 --> Check["Final Gate<br/>Linter + Automated WON Playthrough"]
    Check --> Runtime["Interactive Web Trial<br/>(shared Clingo judge.py)"]
```

---

## Key Contributions

1. **Deduction Gameplay as Monotonic Answer-Set Contraction**
   - Formalizes a multi-round mystery trial as strict monotonic contraction over Clingo escape worlds: $U_0 \supset U_1 \supset \dots \supset U_{\text{end}} = \emptyset$ (leaving only the culprit model).
   - Unifies `[Refute]` and `[Agree]` actions under a single consistency-guarded ASP semantics (`Consistent(\Gamma_t \cup e)` prevents Ex Falso explosions), supporting single-card proofs, two-card `shift`/`joint` combos, `zero_evidence` perjury with mandatory Proof Witness `followup` questions, and Negation-as-Failure (NAF) non-monotonic defaults (`src/culprit/story/naf.py`).
   - See [docs/formal-semantics.md](docs/formal-semantics.md).

2. **Static & Semantic Fairness Linter (`E000`–`E012`, `W001`)**
   - Performs solver-backed checks over every winning proof path: global consistency (`E000`), silver-bullet and minimal-unsatisfiable-subset (MUS) depth floors (`E001`, `E004`), liveness-aware dead-fact detection (`E002`), player visibility scope $V_t$ and `common=false` rule prerequisites (`E003`), strict round-by-round escape-world contraction (`E005`), unique-culprit checkmate (`E006`), non-alibi trick necessity (`E007`), zero-evidence proof witness (`E008`), UI button side-channel checks (`E009`, `W001`), Ex Falso and refute/agree conflict detection (`E010`), bulk alibi sweep / pure-alibi finale bans (`E011`), and proof-by-proof publication justification (`E012`).

3. **Two-Stage IR Lowering & Tiered Clingo CEGIS**
   - Decouples high-level causal mystery design (**Stage 1A**: Cover-Up Loop blueprint with explicit threats, cover-up operators, meta-evidence, and negative-evidence expectations) from ASP compilation (**Stage 1B**).
   - Classifies compiler diagnostics into four strict tiers (`T1` Schema/Consistency → `T2` Contraction/Checkmate with extracted Clingo surviving escape worlds → `T3` Deduction Depth/Alibi Balance → `T4` Surface/Metadata), maintaining lexicographic best-so-far checkpoints across repairs.
   - See [docs/compiler-cegis.md](docs/compiler-cegis.md).

4. **Phase-Separated Repair**
   - Separates logic synthesis from surface cleanup: once a candidate reaches `T4`, Culprit runs Clingo-verified deterministic dead-code elimination (`prune_t4_deterministic`) on redundant `establishes` facts and no-op `readings`, then applies a logic-frozen surface patch (`core`, `open`, rule/card ASP, and `debates` are byte-frozen; stable `card_id`s `c1..cN` decouple proof references from display titles).
   - Uses localized structured patches for `T1`–`T3` repairs with automatic fallback to full recompilation or fresh blueprint redraw if progress stalls.

5. **Verifier–Runtime Single Source of Truth**
   - Static verification (`culprit verify`), automated end-to-end `WON` playthrough checks (`playthrough()`), and the interactive HTTP trial server (`culprit serve`) all invoke the same Clingo adjudicator in [`src/culprit/story/judge.py`](src/culprit/story/judge.py).

---

## Requirements

- Python `>=3.14`
- [`uv`](https://docs.astral.sh/uv/) (recommended) or any PEP 517 Python environment
- Runtime dependencies: `clingo>=5.8`, `pydantic>=2.14` (installed automatically)
- Optional: an OpenAI-compatible API key (only required for LLM case synthesis / rewriting; verification, tests, and playing existing cases run completely offline)

---

## Quickstart

### 1. Install and run the test suite

```bash
uv sync
uv run pytest
```

### 2. Verify the bundled neutral sample case (offline)

```bash
uv run culprit verify content/sample/story.json --pack content/sample
```

### 3. Play the sample case in the local web viewer (offline)

```bash
uv run culprit serve content/sample/story.json --pack content/sample --port 8765
```

Then open `http://127.0.0.1:8765/` in your browser.

### 4. Generate a new verified mystery trial with an LLM

`culprit generate` defaults to the standard OpenAI-compatible HTTP provider (`openai-compat`), which works with OpenAI, Gemini's OpenAI-compatible endpoint, LiteLLM, vLLM, Ollama, or any compatible Chat Completions server supporting strict JSON Schema `response_format`.

```bash
export OPENAI_API_KEY="your-api-key"

# Inspect compiled prompts and strict JSON Schemas without making network calls:
uv run culprit generate \
  --pack content/manor \
  --out /tmp/case.json \
  --slo --debates 4 --dry-run

# Run full synthesis (Stage 1A/1B CEGIS -> Stage 2 Trial -> Stage 3 Scenes -> Final Playthrough):
uv run culprit generate \
  --pack content/manor \
  --out /tmp/case.json \
  --slo --debates 4 \
  --provider openai-compat \
  --model gpt-4.1-mini
```

You can point `--base-url` (or `OPENAI_BASE_URL`) and `--api-key-env` at any OpenAI-compatible endpoint:

```bash
export GEMINI_API_KEY="your-key"
uv run culprit generate \
  --pack content/manor \
  --out /tmp/case.json \
  --slo --debates 4 \
  --provider openai-compat \
  --base-url https://generativelanguage.googleapis.com/v1beta/openai \
  --api-key-env GEMINI_API_KEY \
  --model gemini-2.5-pro
```

---

## CLI Reference

| Command | Purpose |
| --- | --- |
| `culprit verify <case.json> --pack <pack> [--stage logic\|full] [--v2] [--slo] [--strict-warn]` | Validate schema, pack bindings, ASP adjudications, and (with `--slo`) all `E000`–`E012` fairness invariants. |
| `culprit generate --pack <pack> --out <out.json> [--debates N] [--theme TEXT] [--slo] [--require-zero-evidence] [--require-agree] [--stop-after logic\|trial\|scenes]` | Run the end-to-end synthesis pipeline (or resume via `--from-logic` / `--from-trial`). Automatically writes per-stage token and latency metrics to `stats.json` in the run directory. |
| `culprit rewrite-trial <case.json> --pack <pack> --out <out.json> [--only-path ...] [--list-paths] [--note TEXT]` | Regenerate all or selected trial dialogue paths while keeping logic, ASP, and verdicts frozen. |
| `culprit rewrite-scenes <case.json> --pack <pack> --out <out.json> [--only ...] [--only-slot ...] [--list-slots] [--note TEXT]` | Regenerate all or selected investigation scenes (`slot_id`, `scene:N`, or `card:cK`) while preserving card reveals and exposure invariants. |
| `culprit serve [case.json] --pack <pack> [--host 127.0.0.1] [--port 8765] [--state-dir DIR]` | Launch the local interactive web trial server backed by the Python/Clingo engine. |

### Pluggable Model Providers (`src/culprit/llm.py`)

All synthesis and rewrite commands share a stateless, tool-free structured-output interface (`--provider`):

| Provider | Transport | Configuration |
| --- | --- | --- |
| `openai-compat` *(default)* | HTTPS `POST /chat/completions` with `response_format: json_schema` (`strict: true`) | `OPENAI_API_KEY` (or `--api-key-env`), `OPENAI_BASE_URL` (or `--base-url`), `--model` |
| `claude` | Local `claude -p --safe-mode --tools "" --json-schema` CLI | `claude` binary on `PATH`, `--model` |
| `codex` | Local isolated `codex exec --ephemeral --output-schema` CLI | `codex` binary + login under `$CULPRIT_HOME/codex-home`, `--model` |
| `siwc` | Direct tool-free Responses API via Sign in with ChatGPT (`culprit siwc login\|status\|smoke`) | OAuth credentials stored in `$CULPRIT_HOME` (default `~/.local/state/culprit`), `--model` |

---

## Repository Layout

```text
culprit/
├── benchmarks/        # RQ1–RQ4 benchmarks and frozen JSON results
├── formal/             # Lean 4.36.0 mechanization and theorem axiom audit
├── paper/              # Technical report PDF (culprit.pdf)
├── content/
│   ├── sample/          # Neutral 6-room mansion pack + verified playable story.json
│   └── manor/           # Neutral 11-room manor pack for multi-round synthesis
├── docs/
│   ├── formal-semantics.md  # ASP world model, RFC-002 semantics, E000-E012 spec
│   └── compiler-cegis.md    # Stage 1A/1B IR, tiered CEGIS, DCE & phase-separated repair
├── scripts/
│   └── audit_release.py     # Deterministic release hygiene & Git object auditor
├── src/culprit/
│   ├── story/           # Clingo adjudicator (judge.py), fairness linter (lint.py),
│   │                    # NAF templates (naf.py), Pydantic case schema (case.py),
│   │                    # state machine (game.py), and difficulty analysis (difficulty.py)
│   ├── compiler/        # Stage 1A/1B synthesis (phase4_logic.py, generate_logic.py),
│   │                    # verifier (check_c2.py), trial & scene writers, playthrough
│   ├── web/             # Browser UI (static JS/CSS/HTML; zero game logic in client)
│   ├── llm.py           # Stateless structured-output provider layer
│   ├── siwc.py          # Optional OAuth Responses API adapter
│   ├── server.py        # Local HTTP runtime
│   └── cli.py           # Unified `culprit` entry point
└── tests/               # Unit, linter, compiler, provider, server & web tests
```

---

## Verification Artifacts

- The Lean 4.36.0 mechanization spans 1,362 lines of Lean source and audits the axiom dependencies of 21 theorems. [Lean source](formal/)
- The RQ1–RQ4 benchmarks include reproduction commands and frozen JSON results. [Benchmarks](benchmarks/)
- The technical report is available as a PDF in this repository. [Technical Report (`paper/culprit.pdf`)](paper/culprit.pdf)

## Documentation

- [**Formal Semantics & Fairness Invariants**](docs/formal-semantics.md) — Answer-set contraction model, `[Refute]` / `[Agree]` / `zero_evidence` / combo / NAF semantics, and exact formal definitions of `E000`–`E012` and `W001`.
- [**Two-Stage Compiler & Tiered CEGIS Architecture**](docs/compiler-cegis.md) — Cover-Up Loop IR (`1A` → `1B`), Grammar-vs.-Solver separation, tiered diagnostics (`T1`–`T4`), Clingo counterexample extraction, deterministic DCE, and logic-frozen repair.

---

## License & Attributions

- Source code and documentation are licensed under the **MIT License** ([LICENSE](LICENSE)).
- Core runtime dependencies are permissively licensed: `clingo` (MIT) and `pydantic` (MIT).
- Bundled UI pixel font `Galmuri14.woff2` (`src/culprit/web/fonts/Galmuri14.woff2`) is copyright Lee Minseo and redistributed under the **SIL Open Font License 1.1** ([OFL.txt](src/culprit/web/fonts/OFL.txt)).
