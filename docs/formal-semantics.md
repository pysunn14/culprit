# Formal Semantics & Fairness Invariants

This document specifies the Answer Set Programming (ASP) semantics and static fairness invariants implemented in [`src/culprit/story/judge.py`](../src/culprit/story/judge.py), [`src/culprit/story/lint.py`](../src/culprit/story/lint.py), [`src/culprit/story/naf.py`](../src/culprit/story/naf.py), and [`src/culprit/story/case.py`](../src/culprit/story/case.py).

---

## 1. Story Case as a Logic Program

A Culprit case $\mathcal{C} = (\Pi_{\text{core}}, \Pi_{\text{open}}, R, E, S, D)$ consists of:

- $\Pi_{\text{core}}$ (`core`): choice rules and domain constraints defining the hypothesis space of candidate worlds, including a culprit predicate (`culprit(P)` or `cause(murder(P))`) over the cast.
- $\Pi_{\text{open}}$ (`open`): initial case premises (facts and rules known before trial).
- $R = \{r_1, \dots, r_k\}$ (`rules`): named causal rules, each annotated with `common: bool` and `requires: list[atom]`.
- $E = \{e_{c_1}, \dots, e_{c_m}\}$ (`cards`): evidence cards indexed by immutable `card_id`s (`c1`, `c2`, …), each carrying a ground ASP fragment `asp`, a display `title`, a `kind`, and an optional semantic `role` $\in \{\text{alibi}, \text{trick}, \text{meta}, \text{negative}, \text{context}\}$.
- $S$ (`scenes`): ordered prelude and investigation scenes (`before_debate`, `reveals`, `exposes`).
- $D = [d_0, \dots, d_{T-1}]$ (`debates`): courtroom debate rounds. Each debate $d_t$ has a list of testimony links $\ell \in d_t.\text{links}$ and optional round-level `establishes` facts and `followup` questions.

Let the base background theory be:

$$
B = \Pi_{\text{core}} \cup \Pi_{\text{open}} \cup \bigcup_{r \in R} r.\text{asp}
$$

At the start of debate round $t$, let $P_t$ (`proven`) be the set of ASP statements established by previously solved rounds $0, \dots, t-1$, and let $H_t \subseteq E$ be the set of cards held by the player before debate $t$. The round's active board theory is:

$$
\Gamma_t = B \cup P_t
$$

Let $\text{Sat}(\Pi)$ hold iff Clingo finds at least one stable model (answer set) for $\Pi$.

---

## 2. Deduction as Monotonic Answer-Set Contraction

Let $g$ denote the unique ground culprit atom (`cause(murder(culprit_id))` or `culprit(culprit_id)` detected from `core` and `table.participants`), and let $\Sigma_{\text{core}}$ denote the set of predicate signatures (name, arity, polarity) occurring in $\Pi_{\text{core}}$ together with $g$.

For any theory $\Pi$, define the set of **projected innocent escape worlds** (`_escape_worlds` in `lint.py`, solved with Clingo `--project=project -n0`) as:

$$
U(\Pi) = \left\{\, M \cap \Sigma_{\text{core}} \;\middle|\; M \in \mathcal{AS}(\Pi \cup \{\,\text{:- } g.\,\}) \,\right\}
$$

Every world in $U(\Pi)$ is a logically coherent explanation of the case in which the true culprit is **not** guilty.

Let $U_t = U(\Gamma_t)$ be the innocent escape worlds surviving before debate $t$, and let $U_{t+1} = U(\Gamma_t \cup \Delta_t)$ after winning debate $t$ publishes $\Delta_t = \ell^*.\text{establishes} \cup d_t.\text{establishes}$. A fair multi-round trial must satisfy:

1. **Non-triviality before every round**: $U_t \neq \emptyset$ for all $t \in \{0, \dots, T-1\}$.
2. **Strict monotonic contraction (`E005`)**:
   $$U_0 \supsetneq U_1 \supsetneq \dots \supsetneq U_T = \emptyset$$
3. **Unique-culprit checkmate (`E006`)**: After the final round $T$,
   $$\text{Sat}(\Gamma_T \cup \{\,\text{:- not } g.\,\}) \quad \land \quad \neg\text{Sat}(\Gamma_T \cup \{\,\text{:- } g.\,\})$$

That is, the true culprit remains consistent with all established facts and evidence, while every alternative innocent world has been strictly ruled out round by round.

---

## 3. Action Semantics (`judge.py`)

Each testimony link $\ell$ presents a red-word statement with an ASP constraint `claim` ($\phi$), an opposing `counter.asp` ($\psi$), and an optional `agree` action with ground atoms $A = \{a_1, \dots, a_n\}$ (`agree.holds`, or extracted from `:- not a.` constraints via `extract_agree_atoms`).

### 3.1 Ex Falso Guard

Define the exclusion operator $\text{Excludes}(\Pi, q)$ (`_excludes` in `judge.py`):

$$
\text{Excludes}(\Pi, q) \iff \text{Sat}(\Pi) \;\land\; \neg\text{Sat}(\Pi \cup \{q\})
$$

The precondition $\text{Sat}(\Pi)$ enforces an explicit **Ex Falso guard**: if the board plus submitted evidence is itself inconsistent, no claim can be refuted or agreed to by explosion.

### 3.2 Refute vs. Agree Queries

- **Refute (`mode = "refute"`)**: query is $q_{\text{ref}}(\ell) = \ell.\text{claim}$. Presenting card(s) $e$ succeeds iff the claim was still possible on the board ($\text{Sat}(\Gamma_t \cup \{q_{\text{ref}}\})$) and adding $e$ excludes it without breaking consistency ($\text{Excludes}(\Gamma_t \cup e, q_{\text{ref}})$).
- **Agree (`mode = "agree"`)**: to prove that $\Gamma_t \cup e \models \bigwedge_{a \in A} a$ under cautious answer-set semantics without colliding with user predicates, `encode_agree_countermodel` constructs a fresh marker predicate $m$ (`__claim_holds_*`) and emits the countermodel query:
  $$q_{\text{agr}}(A) = \{\, m \text{ :- } a_1, \dots, a_n.\; \text{:- } m. \,\}$$
  Any model satisfying $q_{\text{agr}}(A)$ fails to satisfy at least one $a_i \in A$. Therefore $\text{Excludes}(\Gamma_t \cup e, q_{\text{agr}}(A))$ holds iff $\Gamma_t \cup e$ is consistent and **every** stable model entails all atoms in $A$.

### 3.3 Verdict Lattice

For a single-card move (`_card_hit`), a card $e \in H_t$ is a valid proof for query $q$ iff:

$$
\text{Sat}(\Gamma_t \cup \{q\}) \;\land\; \text{Excludes}(\Gamma_t \cup \{e\}, q)
$$

For each link $\ell$ and action mode, `judge_action` returns one of:

| Verdict | Mode | Formal Condition |
| --- | --- | --- |
| `zero_break` | `refute` | `link.zero_evidence == True` and $\text{Excludes}(\Gamma_t, q_{\text{ref}})$ |
| `break` | `refute` | Not `zero_evidence`, and some card (or valid combo pair) in $H_t$ satisfies `_card_hit` / combo conditions for $q_{\text{ref}}$ |
| `agree` | `agree` | Some card (or valid combo pair) in $H_t$ satisfies `_card_hit` / combo conditions for $q_{\text{agr}}$ |
| `backed` | `refute` / `agree` | Not winning, and the opposite stance (counter-claim for `refute`; forced conjunction for `agree`) is excluded by $\Gamma_t$ or $\Gamma_t \cup \{e\}$ for some $e \in H_t$ |
| `lack` | `refute` / `agree` | Neither the winning move nor `backed` holds (insufficient evidence) |

### 3.4 Two-Card Combos (`shift` and `joint`)

- **Joint Combo (`mode = "joint"`)**: Neither card alone decides $q$, but together they do:
  $$\text{Sat}(\Gamma_t \cup \{e_1, q\}) \;\land\; \text{Sat}(\Gamma_t \cup \{e_2, q\}) \;\land\; \text{Excludes}(\Gamma_t \cup \{e_1, e_2\}, q)$$
- **Shift Combo (`mode = "shift"`)**: Card $e_1$ eliminates the initial claim $q_1$ while leaving the speaker's fallback excuse $q_2$ (`combo.claim`) alive, and card $e_2 \neq e_1$ eliminates $q_2$ while keeping $q_1$ excluded:
  $$\text{Excludes}(\Gamma_t \cup \{e_1\}, q_1) \;\land\; \text{Sat}(\Gamma_t \cup \{e_1, q_2\}) \;\land\; \text{Excludes}(\Gamma_t \cup \{e_1, e_2\}, q_2) \;\land\; \text{Excludes}(\Gamma_t \cup \{e_1, e_2\}, q_1)$$

### 3.5 Zero-Evidence Perjury & Proof Witness

A zero-evidence perjury refutation uses `zero_evidence = True` and `zero_evidence_mode = "perjury"`. The board already excludes the refuted claim. The player must answer a link-level or debate-level `followup` question with at least two unique options and exactly one correct answer (`E008`).

A perjury refutation can publish one new event using a dedicated predicate (`lied`, `perjury`, `contradicted`, `false_claim`, or `exposed_lie`) with the refuted speaker's ID as its first argument. Publication must preserve consistency, and the round must strictly contract the escape worlds.

---

## 4. Non-Monotonic Defaults (Negation-as-Failure)

[`src/culprit/story/naf.py`](../src/culprit/story/naf.py) provides reusable ASP default-rule templates of the form:

```prolog
head :- condition_1, ..., not exception_1, not exception_2, ... .
```

Built-in templates include `locked_room`, `alibi_valid`, `appears_external`, `appears_accident`, and `appears_suicide`. Because Clingo evaluates `not` under stable-model semantics, a default assumption (e.g., `locked_room(study)`) holds early in the trial and is **automatically retracted** once a later round establishes an exception (e.g., `key_trick_proven(study)`).

To preserve non-monotonicity, `lint.py` (`E000`) forbids writing any predicate defined as the head of a NAF default rule directly into `establishes` as a hard fact — doing so would freeze the default and prevent future retraction.

---

## 5. Static Fairness Invariants (`E000`–`E012`, `W001`)

`lint_story_slo` in [`src/culprit/story/lint.py`](../src/culprit/story/lint.py) exhaustively traces all reachable proven-fact paths across rounds and checks the following invariants:

| Code | Severity | Name | Formal Condition Enforced |
| --- | --- | --- | --- |
| `E000` | `ERROR` | Consistency & Well-Formedness | Global consistency of $B \cup E \cup P_{\text{path}}$; valid card ID/title references in `chronicle` and `shift_by_card`; every round declares a winner, each declared winner has a Clingo proof, and declared blocked actions have no winning proof; `establishes` never asserts a NAF default-rule head as a hard fact. |
| `E001` | `ERROR` | `SILVER_BULLET` | For single-card refutations (unless `allow_intro_silver_bullet` is enabled on debate 0), card $e$ alone must **not** defeat `claim` against $B$ without prior `proven` facts: $\text{Sat}(B \cup \{e, q\})$. |
| `E002` | `ERROR` | `DEAD_FACT` | Non-final rounds must establish at least one fact. Every non-final established fact $f$ must be load-bearing for at least one of: (a) a later round's proof, (b) final checkmate (`E006`), (c) round contraction (`E005`), or (d) keeping suspect narrowing below the `E011` bulk-sweep threshold. |
| `E003` | `ERROR` | `UNDEFINED_PREMISE` | Let $V_t$ be the set of ground atoms exposed by scenes with `before_debate <= t`, revealed cards, `exposes_by_role`, and prior `proven` facts. Every `open` fact and every `requires` atom of a `common=false` rule that is necessary for a winning proof (verified by ablation) must belong to $V_t$. Every publication must also be justified in the visible program with the submitted cards. |
| `E004` | `ERROR` | `SHALLOW_DERIVATION` | Every winning proof step must require at least one case rule ($|\text{MUS}_{\text{rules}}| \ge 1$) and at least two independent factual premises ($|\text{MUS}_{\text{facts}}| \ge 2$). Direct contradictions that bypass `rules` or rely on a single fact are rejected. |
| `E005` | `ERROR` | `NO_CONTRACTION` | Before every round $t$, $U_t \neq \emptyset$; after every round $t$, $U_{t+1} \subsetneq U_t$. |
| `E006` | `ERROR` | `INCOMPLETE_CHECKMATE` | On every winning path through the final debate, the true culprit model is satisfiable ($\text{Sat}(\Gamma_T \cup \{\text{:- not } g.\})$) and no innocent escape world survives ($U_T = \emptyset$), both on the board alone and with the cards collected at the start of the final debate. |
| `E007` | `ERROR` | `SIMPLE_ELIMINATION` | When cards carry semantic `role` tags, `alibi` cards alone — and the union of all cards excluding `{trick, meta, negative}` — must **not** force the culprit: $\text{Sat}(B \cup E_{\text{non-trick}} \cup \{\text{:- } g.\})$. |
| `E008` | `ERROR` | Missing Proof Witness | Every winning zero-evidence perjury refutation must attach a link-level or debate-level `followup` question. |
| `E009` | `ERROR` | UI Button Side-Channel | Within any debate round, the count of links exposing an `agree` button must never be `1` (it must be `0` or $\ge 2$) so the UI never reveals the answer by button asymmetry. |
| `E010` | `ERROR` | Context Conflict / Dual Hit | Winning proofs must never rely on an inconsistent context (Ex Falso), and on a single link the exact same card set must never simultaneously prove both `refute` and `agree`. |
| `E011` | `ERROR` | `BULK_ALIBI_SWEEP` | (1) No single card used in a winning proof may eliminate $\ge 3$ surviving non-player suspects at once. (2) The final debate cannot be solved exclusively by `alibi`-role cards. |
| `E012` | `ERROR` | `UNJUSTIFIED_PUBLICATION` | For every accepted proof, each published positive ground atom or integrity constraint must follow from the current board and the cards used by that proof. The board may be augmented with the single valid, consistent perjury event described above. |
| `W001` | `WARN` | Cross-Round Agree Decoy | If any round has a winning `agree` move and non-agree rounds exist, at least one non-agree round should also expose dual `refute`/`agree` buttons so players cannot infer the round type from button presence. (Promoted to error with `--strict-warn`.) |
