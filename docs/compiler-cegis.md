# Two-Stage Compiler & Tiered CEGIS Architecture

This document details the synthesis pipeline in [`src/culprit/compiler/`](../src/culprit/compiler/), covering the two-stage intermediate representation (`Stage 1A` → `Stage 1B`), Grammar-vs.-Solver boundary, tiered Clingo CEGIS diagnostics (`T1`–`T4`), phase-separated repair, and Verifier–Runtime sharing.

---

## 1. Pipeline Overview

`culprit generate --slo` synthesizes a complete, playable mystery trial in three sequential phases, each gated by deterministic verification before advancing:

1. **Stage 1 — Verified Logic Synthesis (`generate_logic.py`, `phase4_logic.py`)**
   - **Stage 1A (`logic-blueprint`)**: Generates a high-level causal mystery blueprint (**Cover-Up Loop IR**) without writing ASP or dialogue.
   - **Stage 1B (`logic-compile`)**: Lowers the validated blueprint into an RFC-002 ASP logic program, evidence cards, debate structure, premise exposures, and event chronicle, iteratively repaired by Clingo CEGIS (`logic-compile-patch`, `logic-t4-prune`, `logic-t4-patch`).
2. **Stage 2 — Trial Dialogue Synthesis (`write_trial.py`)**
   - Freezes all ASP, verdicts, card IDs, and debate mechanics, and fills only dialogue paths (`opening`, `bridge`, `loop_lines`, `reactions`, `lead`, `right`, `wrong_card`, `rebuttal`, `combo.shift*`, `followup.options[*].reply`, `outro`, `reveal`).
   - Re-verifies full logic + dialogue invariants and runs targeted path-level repair on any failing dialogue field.
3. **Stage 3 — Investigation Scene Synthesis (`write_scenes.py`, `skeleton.py`, `scene_check.py`)**
   - Deterministically computes an investigation slot skeleton (`intro-discovery`, `investigation-1`, `investigation-2`, …) with per-scene card reveals, room assignments, and required premise exposures.
   - Generates structured turn-by-turn scenes (`speaker`, `role`, `text`, `refs`, `effect: "discovery" | null`), verifying scene pacing, reference visibility, and card reveal order.
4. **Final Verification Gate (`validate_final` in `generate_case.py`)**
   - Re-runs `check_case(..., stage="full", v2=True, slo=True)`, `check_scenes`, `StoryCase.validate_pack`, chronicle checks, and a full automated **`playthrough()`** against `culprit.story.Game` verifying that the case reaches `Status.WON` with zero penalties and full remaining time budget.

---

## 2. Two-Stage IR Lowering (`1A → 1B`)

Asking an LLM to invent a mystery plot, multi-layered cover-up tricks, evidence distribution, and satisfiable Clingo ASP rules in a single pass conflates narrative causality with low-level constraint encoding. Culprit separates them into two distinct contracts:

### Stage 1A: Cover-Up Loop Blueprint (`blueprint_contract`)

The Stage 1A schema encodes a causal **Cover-Up Loop** IR:
- `culprit_id`, `crime_room`, and `core_crime` (`method`, `time`, `victim_routine`).
- `cover_up_loops` ($\ge 2$ nested layers): each layer specifies a `threat` to the culprit, a cover-up `operator`, the resulting deceptive `layer`, newly created `meta_evidence`, and the `negative_evidence_diff` (deviation from normal expectation). Courtroom rounds peel these cover-up layers in reverse order.
- `cards_plan` (7–9 cards across 4–6 board rooms, $\ge 3$ card kinds including `item`, requiring both `negative` and `trick`/`meta` roles), keyed by immutable `card_id`s (`c1`..`cN`) separated from display `title`s.
- `premises_plan`: explicit non-obvious case premises mapped to their reveal source (`b1`–`b3` or `card:cK`) with natural-language `gloss` descriptions.
- `rounds_plan`: exact debate count, distinct representative speakers, eliminated escape hypotheses, deduction pattern (`card`, `combo_shift`, `combo_joint`, `zero_perjury`, `agree_card`), `has_followup`, `dual_button_count`, and red-word plan.
- `chronicle_plan`: chronological `HH:MM` in-world event timeline.

`check_blueprint` validates all structural, diversity, exposure-budget (`b0 = 0`, `b1..b3 <= 2`, intro total `<= 4`), and UI-symmetry (`E008`/`E009`/`W001`) constraints **before** any ASP is written.

### Stage 1B: ASP Compilation (`compile_contract`)

Stage 1B lowers the frozen blueprint into executable ASP while preserving blueprint alignment (`_blueprint_alignment_failures`):
- `core`, `open`, `rules` (with `common: bool` and `requires`), `readings` (counterfactual constraint checks), `truth` (cautiously entailed ground atoms), `cards`, `debates`, `roles`, `exposes_by_role`, `premise_glosses`, and `chronicle`.
- Provides `NAF_TEMPLATES` from `culprit.story.naf` and explicit board topology (`board_connections`) derived from `pack.json`.
- Enforces strict separation between **Grammar** and **Solver**:
  - **Grammar (JSON Schema)**: structural types, immutable `card_id` regex `^c[1-9][0-9]*$`, card references `^card:c[1-9][0-9]*$`, `after_debate` enum `[0..debate_count-1]`, disjoint `anyOf` branches linking `zero_evidence=true` to `zero_evidence_mode="perjury"`, `combo=null`, and mandatory `followup`, and `b0` exclusion from `PREMISE_SOURCE`. Stage 1B uses ASCII ASP blocks, integrity-constraint syntax for queries, and a single nullable combo object. The compiler lowers each `[[word]]` marker to the runtime line and selectable word.
  - **Solver (Clingo + `check_compile` + `lint_story_slo`)**: global satisfiability, exact verdict matching against `judge_action`, cautious entailment of `truth`, `readings` invariance, `common=true` topology-vs.-protocol classification (`_common_rule_failures`), and `E000`–`E012`.

---

## 3. Tiered CEGIS Loop & Counterexample Extraction

Rather than dumping all validator findings into an unstructured retry prompt, `phase4_logic.py` partitions every diagnostic into four ordered priority tiers (`Diagnostics.tier`, lowest active tier first):

| Tier | Scope | Included Diagnostics |
| --- | --- | --- |
| **T1** | Schema, Syntax & Core Consistency | JSON Schema errors, Clingo AST parse errors (pinpointed by block path and line via `_asp_parse_failures`), global unsatisfiability, `E000`, `E008`, `E009`, `E010`, `E012`, verdict mismatches, `readings` breakage, `truth` non-entailment, blueprint alignment. |
| **T2** | Escape-World Contraction & Checkmate | `E005` (`NO_CONTRACTION`) and `E006` (`INCOMPLETE_CHECKMATE`). |
| **T3** | Deduction Depth, Visibility & Balance | `E001` (`SILVER_BULLET`), `E004` (`SHALLOW_DERIVATION`), `E007` (`SIMPLE_ELIMINATION`), `E011` (`BULK_ALIBI_SWEEP`), core-atom rule ratio, zero-evidence `E003`, and (if unprunable) `E002` debate dead facts. |
| **T4** | Surface Metadata & Prunable Cleanup | `E002` prunable dead facts, no-op `readings`, `E003` exposure placement / `premise_glosses` / `rule_scopes`, card title clue leaks, `map_pin` bounds, `chronicle` / `briefing` copy rules. |

Malformed ASP and invalid selectable words leave `solver_checked=False`. Missing or duplicate words fail before the verifier runs.

### Surviving Escape-World Counterexamples (`survivor_worlds`)

When the active tier is **T2** (`E005` or `E006`), Culprit does not merely tell the LLM *"contraction failed"*. `survivor_worlds` queries Clingo's projected escape worlds before and after the failing round (up to `WORLD_EXAMPLES = 12` concrete models per path) and injects the exact surviving innocent worlds into `repair.survivor_worlds`. The model can directly inspect which innocent hypothesis (e.g., an uneliminated suspect or staged-accident branch) still satisfies the ASP theory and add the missing causal rule or established fact to rule it out.

### Lexicographic `Best-So-Far` Rollback

Every candidate is scored lexicographically by `Diagnostics.repair_score = (not solver_checked, 5 - tier, len(failures))` (with `0` failures scoring `(False, 0, 0)`). A repair attempt replaces the active checkpoint **only** if it reaches an equal-or-higher tier with a strictly better `repair_score`. Regressive edits are discarded rather than compounding errors across iterations.

### Outer Blueprint Redraw

If a Stage 1B compile loop exhausts `MAX_REPAIRS = 4` iterations on a blueprint, `generate_slo_logic` feeds the top blocking `T1`–`T3` failure back into Stage 1A (`redraw`) to synthesize a structurally cleaner blueprint (up to `MAX_BLUEPRINT_ATTEMPTS = 2`).

---

## 4. Phase-Separated Repair

### 4.1 `T1`–`T3`: Localized Logic Patch with Full-Recompile Fallback

For `T1`–`T3` failures (except `T1` structural errors touching `chronicle`/`roles`/`briefing`), the compiler emits a compact **`compile_patch_schema`** (`logic-compile-patch`) instead of regenerating the entire case JSON:

- `open`, `truth` (nullable full replacement)
- `rules_upsert` / `rules_remove`
- `readings_upsert` / `readings_remove`
- `cards_upsert`
- `debates_replace` (by 0-based `index`)

If a localized patch returns no effective edits or fails to improve `Best-So-Far` `MAX_PATCH_FAILURES = 2` consecutive times, the loop automatically resets to a full `logic-compile` pass.

### 4.2 `T4`: Deterministic Clingo DCE + Logic-Frozen Surface Patch

Once a candidate clears `T1`–`T3` and enters **T4**, Culprit switches from logic synthesis to a two-step phase-separated cleaner (`repair_t4_patch`):

1. **Deterministic Dead-Code Elimination (`prune_t4_deterministic`)**
   - Iteratively removes diagnosed `E002` redundant non-final `establishes` facts and no-op `readings` (preserving at least one reading and non-empty round establishments).
   - Every single deletion is re-verified with Clingo (`diagnose_compiled`) and committed **only** if the candidate remains in tier `0` or `4` and strictly eliminates the targeted finding.
   - If an `E002` dead fact cannot be pruned without violating another round invariant, `_CompileDebateRepairRequired` promotes that finding to `T3` (`compile_dead_facts=True`) so the logic loop repairs the debate properly.

2. **Logic-Frozen Surface Patch (`logic-t4-patch`)**
   - Runs at `--dialogue-effort` (default `medium`) using a tightly scoped **`t4_patch_schema`**: `card_titles`, `card_map_pins`, `exposes_by_role`, `roles_exposes`, `premise_glosses`, `rule_scopes` (`common`/`requires` only), plus conditional full replacement of `readings`, `chronicle`, or `briefing` **only** when that field appears in `replacement_fields` (i.e., has an active T4 finding).
   - **Byte-Level Logic Freeze (`_frozen_logic`)**: After applying the patch, Culprit asserts exact equality of `core`, `open`, all rule ASPs, all card ASPs, and all `debates` before accepting the candidate. Because cards are keyed by immutable `card_id` (`c1..cN`), renaming a leaking `card.title` never invalidates card references in `reveals`, `chronicle.after_card`, `exposes_by_role`, or `combo.shift_by_card`.

---

## 5. Stateless Structured Inference & Effort Tiering

[`src/culprit/llm.py`](../src/culprit/llm.py) enforces a uniform, stateless, tool-free structured-output contract across all providers (`openai-compat`, `claude`, `codex`, `siwc`):

- **Zero agentic tools**: Synthesis models receive only the explicit prompt context, board topology, pack metadata, and Clingo counterexamples — never shell, filesystem, or web tools.
- **Strict JSON Schema enforcement**: Every call writes `request_payload.json` / `prompt.md`, `schema.json`, `output.json`, and `meta.json` under an isolated run directory for reproducibility and post-hoc auditing, and rejects duplicate JSON keys or non-standard numeric constants (`_parse_json_object`).
- **Effort Tiering**: Reasoning-intensive logic synthesis (`Stage 1A`, `Stage 1B`, `T1`–`T3` patches) runs at `--logic-effort` (default `high`), while surface cleanup (`logic-t4-patch`), trial dialogue (`Stage 2`), and investigation scenes (`Stage 3`) run at `--dialogue-effort` (default `medium`).
- **Automatic Telemetry**: Every `culprit generate` run aggregates per-stage call counts, wall-clock latency, and token usage (`input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_output_tokens`) into `stats.json` via `summarize_run_stats`.

---

## 6. Verifier–Runtime Single Source of Truth

The same `StoryCase` Pydantic schema ([`src/culprit/story/case.py`](../src/culprit/story/case.py)) and Clingo adjudicator ([`src/culprit/story/judge.py`](../src/culprit/story/judge.py)) govern every lifecycle stage:

- **Compile-time verification**: `check_c2.py` calls `story.judge.judge_action`, `card_breaks`, `card_agrees`, `combo_first_hit`, and `combo_second_hit` on every link and every counterfactual `reading`.
- **Automated playthrough**: `generate_case.playthrough()` drives `story.game.Game` from table opening through every investigation pile, debate round, combo, and follow-up question, asserting `Status.WON` with zero penalties.
- **Interactive web runtime**: `server.py` serves `StoryApp(Game(case, pack))`; the browser client (`src/culprit/web/`) renders server snapshots and posts typed actions without implementing any adjudication logic locally.
