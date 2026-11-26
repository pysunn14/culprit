import Culprit.CoreTheorems

namespace Culprit

variable {α ι : Type} {T : Nat}

inductive Publication (α : Type) where
  | fact (a : α)
  | constraint (pos neg : List α)

def Publication.statement : Publication α → Stmt α
  | .fact a => .normal a [] []
  | .constraint pos neg => .constraint pos neg

abbrev ConstraintBody (α : Type) := List α × List α

def constraintProgram (bodies : List (ConstraintBody α)) : Program α :=
  bodies.map fun (pos, neg) => .constraint pos neg

/-- Ground queries after target extraction. Agreement targets are nonempty.
The private marker is reserved by extending the atom type with `Option`. -/
inductive Query (α : Type) : Mode → Type where
  | refute (claim : List (ConstraintBody α)) : Query α .refute
  | agree (first : α) (rest : List α) : Query α .agree

def Query.program {m : Mode} : Query α m → Program (Option α)
  | .refute claim => withFreshAtom (constraintProgram claim)
  | .agree first rest => agreeCountermodel none ((first :: rest).map some)

def Query.opposite {m : Mode} (counter : List (ConstraintBody α)) : Query α m → Program (Option α)
  | .refute _ => withFreshAtom (constraintProgram counter)
  | .agree first rest => (first :: rest).map fun a => .constraint [] [some a]

inductive MoveKind (α : Type) (m : Mode) where
  | perjury (refutation : m = .refute)
  | single
  | joint
  | shift (fallback : Query α m)

def MoveKind.isPerjury {m : Mode} : MoveKind α m → Bool
  | .perjury _ => true
  | _ => false

structure Action (α : Type) (m : Mode) where
  win : Bool
  query : Query α m
  kind : MoveKind α m

/-- The correct option is given by its unique index among at least two options. -/
structure FollowUp where
  optionCount : Nat
  correct : Fin optionCount
  atLeastTwo : 2 ≤ optionCount

structure Link (α : Type) where
  refute : Action α .refute
  agree : Option (Action α .agree)
  counter : List (ConstraintBody α)
  publishes : List (Publication α)
  follow : Option FollowUp

def Link.action (link : Link α) : (m : Mode) → Option (Action α m)
  | .refute => some link.refute
  | .agree => link.agree

/-- A selection resolves the word to its link and names one of its available modes. -/
structure Selection (α : Type) where
  link : Link α
  mode : Mode
  action : Action α mode

structure Round (α ι : Type) where
  hand : List ι
  links : List (Link α)
  publishes : List (Publication α)
  follow : Option FollowUp

structure Case (α ι : Type) (T : Nat) where
  background : Program α
  cards : ι → Program α
  rounds : Fin T → Round α ι
  initialTime : Nat
  penalty : Nat
  penaltyPositive : 0 < penalty

def Case.offers (C : Case α ι T) (t : Fin T) (s : Selection α) : Prop :=
  s.link ∈ (C.rounds t).links ∧ s.link.action s.mode = some s.action

def Case.followUp (C : Case α ι T) (t : Fin T) (s : Selection α) : Option FollowUp :=
  match s.link.follow with
  | some f => some f
  | none => (C.rounds t).follow

def Case.publication (C : Case α ι T) (t : Fin T) (s : Selection α) : Program α :=
  (s.link.publishes ++ (C.rounds t).publishes).map Publication.statement

def Case.declaresWinner (C : Case α ι T) : Prop :=
  ∀ t, ∃ s, C.offers t s ∧ s.action.win = true

def Proves (C : Case α ι T) (t : Fin T) (board : Program α) (s : Selection α)
    (evidence : Evidence ι) : Prop :=
  let Γ := withFreshAtom (C.background ++ board)
  let H := (C.rounds t).hand
  let cards := fun e => withFreshAtom (C.cards e)
  let q := s.action.query.program
  match s.action.kind, evidence with
  | .perjury _, .zero => ZeroHit Γ q s.mode (some .perjury)
  | .single, .single e => CardHit Γ q H cards e
  | .joint, .pair e₁ e₂ => ComboJoint Γ q H cards e₁ e₂
  | .shift fallback, .pair e₁ e₂ => ComboShift Γ q fallback.program H cards e₁ e₂
  | _, _ => False

def Derivable (C : Case α ι T) (t : Fin T) (P : Program α) (s : Selection α) : Prop :=
  ∃ evidence, Proves C t P s evidence

def BackedByOpposite (C : Case α ι T) (t : Fin T) (board : Program α)
    (s : Selection α) : Prop :=
  let Γ := withFreshAtom (C.background ++ board)
  let opposite := s.action.query.opposite s.link.counter
  Excludes Γ opposite ∨ ∃ e ∈ (C.rounds t).hand, Excludes (Γ ++ withFreshAtom (C.cards e)) opposite

inductive Verdict where
  | zeroBreak
  | break
  | agree
  | backed
  | lack
  deriving DecidableEq

def Verdict.IsWin : Verdict → Prop
  | .zeroBreak | .break | .agree => True
  | .backed | .lack => False

open scoped Classical in
/-- Hand-existential classification, independent of the authored win flag. -/
noncomputable def judgeAction (C : Case α ι T) (t : Fin T) (P : Program α)
    (s : Selection α) : Verdict :=
  if Derivable C t P s then
    if s.action.kind.isPerjury then .zeroBreak
    else match s.mode with | .refute => .break | .agree => .agree
  else if BackedByOpposite C t P s then .backed
  else .lack

theorem judgeAction_isWin {C : Case α ι T} {t : Fin T} {P : Program α} {s : Selection α} :
    (judgeAction C t P s).IsWin ↔ Derivable C t P s := by
  classical
  by_cases proof : Derivable C t P s
  · cases zero : s.action.kind.isPerjury <;> cases mode : s.mode <;>
      simp [judgeAction, proof, zero, mode, Verdict.IsWin]
  · by_cases backed : BackedByOpposite C t P s <;>
      simp [judgeAction, proof, backed, Verdict.IsWin]

/-- Static enumeration follows the authored winners and their publications. The
board list records publication order; ASP treats repeated statements as redundant. -/
inductive ReachableBoards (C : Case α ι T) : Nat → Program α → Prop where
  | initial : ReachableBoards C 0 []
  | advance {t : Fin T} {P : Program α} {s : Selection α} :
      ReachableBoards C t.val P → C.offers t s → s.action.win = true →
      ReachableBoards C (t.val + 1) (P ++ C.publication t s)

theorem reachableBoards_nonempty (C : Case α ι T) (declared : C.declaresWinner) :
    ∀ n ≤ T, ∃ P, ReachableBoards C n P := by
  intro n within
  induction n with
  | zero => exact ⟨[], .initial⟩
  | succ n ih =>
    have earlier : n < T := Nat.lt_of_succ_le within
    let t : Fin T := ⟨n, earlier⟩
    obtain ⟨P, board⟩ := ih (Nat.le_of_lt earlier)
    obtain ⟨s, offered, wins⟩ := declared t
    exact ⟨P ++ C.publication t s, ReachableBoards.advance board offered wins⟩

/-- The biconditional verdict condition of E000 on every static board. -/
def E000 (C : Case α ι T) : Prop :=
  ∀ t P s, ReachableBoards C t.val P → C.offers t s →
    (Derivable C t P s ↔ s.action.win = true)

def E008 (C : Case α ι T) : Prop :=
  ∀ t P s, ReachableBoards C t.val P → C.offers t s → s.action.win = true →
    s.action.kind.isPerjury = true → ∃ f, C.followUp t s = some f

inductive Phase (α ι : Type) where
  | idle
  | card (s : Selection α)
  | combo (s : Selection α) (first : ι)
  | follow (s : Selection α) (f : FollowUp) (pending : Program α)
  | won
  | lost
  | actionError

structure RuntimeState (α ι : Type) where
  round : Nat
  board : Program α
  remaining : Nat
  phase : Phase α ι

def Case.initial (C : Case α ι T) : RuntimeState α ι :=
  ⟨0, [], C.initialTime, .idle⟩

/-- Active step sources have an in-range round and strictly positive time. -/
structure Frame (α : Type) (T : Nat) where
  t : Fin T
  board : Program α
  remaining : Nat
  positive : 0 < remaining

def Frame.config (F : Frame α T) (phase : Phase α ι) : RuntimeState α ι :=
  ⟨F.t.val, F.board, F.remaining, phase⟩

def Frame.commit (F : Frame α T) (pending : Program α) : RuntimeState α ι :=
  ⟨F.t.val + 1, F.board ++ pending, F.remaining,
    if F.t.val + 1 = T then .won else .idle⟩

def Frame.finish (F : Frame α T) (C : Case α ι T) (s : Selection α) : RuntimeState α ι :=
  match C.followUp F.t s with
  | some f => F.config (.follow s f (C.publication F.t s))
  | none => F.commit (C.publication F.t s)

def Frame.pay (F : Frame α T) (C : Case α ι T) (retry : Phase α ι) : RuntimeState α ι :=
  let time := F.remaining - C.penalty
  ⟨F.t.val, F.board, time, if time = 0 then .lost else retry⟩

def VerdictMatches (C : Case α ι T) (F : Frame α T) (s : Selection α) : Prop :=
  (judgeAction C F.t F.board s).IsWin ↔ s.action.win = true

def ActionError (C : Case α ι T) (F : Frame α T) (s : Selection α) : Prop :=
  C.offers F.t s ∧ ¬ VerdictMatches C F s

def CanStartCombo (C : Case α ι T) (F : Frame α T) (s : Selection α) (e : ι) : Prop :=
  ∃ second, Proves C F.t F.board s (.pair e second)

inductive Input (α ι : Type) where
  | select (s : Selection α)
  | submitCard (e : ι)
  | answer (option : Nat)

inductive Cost where
  | free
  | penalty

/-- One player input per step. Only a successful commit changes the board or round. -/
inductive Step (C : Case α ι T) : RuntimeState α ι → Input α ι → Cost → RuntimeState α ι → Prop where
  | selectError {F : Frame α T} {s : Selection α} :
      ActionError C F s → Step C (F.config .idle) (.select s) .free (F.config .actionError)
  | selectLosing {F : Frame α T} {s : Selection α} :
      C.offers F.t s → VerdictMatches C F s → s.action.win = false →
      Step C (F.config .idle) (.select s) .penalty (F.pay C .idle)
  | selectZero {F : Frame α T} {s : Selection α} {f : FollowUp} :
      C.offers F.t s → VerdictMatches C F s → s.action.win = true →
      s.action.kind.isPerjury = true → C.followUp F.t s = some f →
      Step C (F.config .idle) (.select s) .free (F.config (.follow s f (C.publication F.t s)))
  | selectCard {F : Frame α T} {s : Selection α} :
      C.offers F.t s → VerdictMatches C F s → s.action.win = true →
      s.action.kind.isPerjury = false →
      Step C (F.config .idle) (.select s) .free (F.config (.card s))
  | firstSingle {F : Frame α T} {s : Selection α} {e : ι} :
      Proves C F.t F.board s (.single e) →
      Step C (F.config (.card s)) (.submitCard e) .free (F.finish C s)
  | firstCombo {F : Frame α T} {s : Selection α} {e : ι} :
      CanStartCombo C F s e →
      Step C (F.config (.card s)) (.submitCard e) .free (F.config (.combo s e))
  | firstWrong {F : Frame α T} {s : Selection α} {e : ι} :
      e ∈ (C.rounds F.t).hand →
      ¬ Proves C F.t F.board s (.single e) → ¬ CanStartCombo C F s e →
      Step C (F.config (.card s)) (.submitCard e) .penalty (F.pay C .idle)
  | secondCorrect {F : Frame α T} {s : Selection α} {first second : ι} :
      Proves C F.t F.board s (.pair first second) →
      Step C (F.config (.combo s first)) (.submitCard second) .free (F.finish C s)
  | secondWrong {F : Frame α T} {s : Selection α} {first second : ι} :
      second ∈ (C.rounds F.t).hand → first ≠ second →
      ¬ Proves C F.t F.board s (.pair first second) →
      Step C (F.config (.combo s first)) (.submitCard second) .penalty (F.pay C (.combo s first))
  | followCorrect {F : Frame α T} {s : Selection α} {f : FollowUp} {pending : Program α} :
      (option : Fin f.optionCount) → option = f.correct →
      Step C (F.config (.follow s f pending)) (.answer option.val) .free (F.commit pending)
  | followWrong {F : Frame α T} {s : Selection α} {f : FollowUp} {pending : Program α} :
      (option : Fin f.optionCount) → option ≠ f.correct →
      Step C (F.config (.follow s f pending)) (.answer option.val) .penalty (F.pay C (.follow s f pending))

/-- The trace records successive destinations, including retries and the final state. -/
inductive RuntimeRun (C : Case α ι T) (allowPenalties : Bool) (start : RuntimeState α ι) :
    List (RuntimeState α ι) → RuntimeState α ι → Prop where
  | refl : RuntimeRun C allowPenalties start [] start
  | snoc {xs previous next input cost} :
      RuntimeRun C allowPenalties start xs previous → Step C previous input cost next →
      (allowPenalties = true ∨ cost = .free) → RuntimeRun C allowPenalties start (xs ++ [next]) next

namespace RuntimeRun

private theorem snocFree {C : Case α ι T} {start previous next : RuntimeState α ι} {xs input}
    (run : RuntimeRun C false start xs previous) (step : Step C previous input .free next) :
    RuntimeRun C false start (xs ++ [next]) next :=
  run.snoc step (.inr rfl)

theorem append {C : Case α ι T} {allow : Bool} {first middle last : RuntimeState α ι}
    {xs ys} (left : RuntimeRun C allow first xs middle) (right : RuntimeRun C allow middle ys last) :
    RuntimeRun C allow first (xs ++ ys) last := by
  induction right with
  | refl => simpa using left
  | snoc _ step cost ih => simpa [List.append_assoc] using ih.snoc step cost

end RuntimeRun

/-- Proposition 3.4(1). Valid selections on static boards agree with the solver. -/
theorem no_verdict_mismatch {C : Case α ι T} (sound : E000 C) {F : Frame α T}
    (board : ReachableBoards C F.t.val F.board) {s : Selection α} :
    ¬ ActionError C F s := by
  intro ⟨offered, mismatch⟩
  exact mismatch (judgeAction_isWin.trans (sound F.t F.board s board offered))

private theorem finish_to_commit (C : Case α ι T) (F : Frame α T) (s : Selection α) :
    ∃ xs, RuntimeRun C false (F.finish C s) xs (F.commit (C.publication F.t s)) := by
  cases resolved : C.followUp F.t s with
  | none =>
    refine ⟨[], ?_⟩
    rw [Frame.finish, resolved]
    exact .refl
  | some f =>
    refine ⟨[F.commit (C.publication F.t s)], ?_⟩
    simp only [Frame.finish, resolved]
    exact RuntimeRun.refl.snocFree (.followCorrect f.correct rfl)

private theorem replay_round (C : Case α ι T) (F : Frame α T) (s : Selection α)
    (offered : C.offers F.t s) (wins : s.action.win = true)
    (derivation : Derivable C F.t F.board s)
    (followUp : s.action.kind.isPerjury = true → ∃ f, C.followUp F.t s = some f) :
    ∃ xs, RuntimeRun C false (F.config .idle) xs (F.commit (C.publication F.t s)) := by
  have verdictOK : VerdictMatches C F s :=
    ⟨fun _ => wins, fun _ => judgeAction_isWin.mpr derivation⟩
  obtain ⟨evidence, proof⟩ := derivation
  cases evidence with
  | zero =>
    have zero : s.action.kind.isPerjury = true := by
      cases kind : s.action.kind <;> simp [Proves, kind, MoveKind.isPerjury] at proof ⊢
    obtain ⟨f, resolved⟩ := followUp zero
    exact ⟨[F.config (.follow s f (C.publication F.t s)), F.commit (C.publication F.t s)],
      (RuntimeRun.refl.snocFree (.selectZero offered verdictOK wins zero resolved))
      |>.snocFree (.followCorrect f.correct rfl)⟩
  | single e =>
    have nonzero : s.action.kind.isPerjury = false := by
      cases kind : s.action.kind <;> simp [Proves, kind, MoveKind.isPerjury] at proof ⊢
    have enter : RuntimeRun C false (F.config .idle) [F.config (.card s)] (F.config (.card s)) :=
      RuntimeRun.refl.snocFree (.selectCard offered verdictOK wins nonzero)
    obtain ⟨xs, finish⟩ := finish_to_commit C F s
    exact ⟨_ ++ xs, (enter.snocFree (.firstSingle proof)).append finish⟩
  | pair first second =>
    have nonzero : s.action.kind.isPerjury = false := by
      cases kind : s.action.kind <;> simp [Proves, kind, MoveKind.isPerjury] at proof ⊢
    have enter : RuntimeRun C false (F.config .idle) [F.config (.card s)] (F.config (.card s)) :=
      RuntimeRun.refl.snocFree (.selectCard offered verdictOK wins nonzero)
    have combo := enter.snocFree (.firstCombo ⟨second, proof⟩)
    obtain ⟨xs, finish⟩ := finish_to_commit C F s
    exact ⟨_ ++ xs, (combo.snocFree (.secondCorrect proof)).append finish⟩

private theorem static_replay {C : Case α ι T} (rounds : 0 < T) (time : 0 < C.initialTime)
    (sound : E000 C) (attachment : E008 C) {n P} (board : ReachableBoards C n P) :
    ∃ xs, RuntimeRun C false C.initial xs
      ⟨n, P, C.initialTime, if n = T then .won else .idle⟩ := by
  induction board with
  | initial =>
    exact ⟨[], by simpa [Case.initial, Nat.ne_of_lt rounds] using
      (RuntimeRun.refl : RuntimeRun C false C.initial [] C.initial)⟩
  | @advance t P s old offered wins ih =>
    let F : Frame α T := ⟨t, P, C.initialTime, time⟩
    have idle : F.config (.idle : Phase α ι) =
        ⟨t.val, P, C.initialTime, if t.val = T then .won else .idle⟩ := by
      simp [F, Frame.config, Nat.ne_of_lt t.isLt]
    obtain ⟨prior, run⟩ := ih
    rw [← idle] at run
    obtain ⟨xs, replay⟩ := replay_round C F s offered wins
      ((sound t P s old offered).mpr wins) (attachment t P s old offered wins)
    exact ⟨prior ++ xs, run.append replay⟩

/-- Proposition 3.4(2). Each static final board has a zero-penalty runtime witness. -/
theorem static_implies_zero_penalty_win {C : Case α ι T} (rounds : 0 < T)
    (time : 0 < C.initialTime) (sound : E000 C) (attachment : E008 C) {P : Program α}
    (finalBoard : ReachableBoards C T P) :
    ∃ xs, RuntimeRun C false C.initial xs ⟨T, P, C.initialTime, .won⟩ := by
  simpa using static_replay rounds time sound attachment finalBoard

theorem exists_zero_penalty_win {C : Case α ι T} (rounds : 0 < T)
    (time : 0 < C.initialTime) (declaredWinner : C.declaresWinner)
    (sound : E000 C) (attachment : E008 C) :
    ∃ P xs, ReachableBoards C T P ∧ RuntimeRun C false C.initial xs ⟨T, P, C.initialTime, .won⟩ := by
  obtain ⟨P, board⟩ := reachableBoards_nonempty C declaredWinner T (Nat.le_refl T)
  obtain ⟨xs, run⟩ := static_implies_zero_penalty_win rounds time sound attachment board
  exact ⟨P, xs, board, run⟩

private def Authorized (C : Case α ι T) (t : Fin T) (s : Selection α) : Prop :=
  C.offers t s ∧ s.action.win = true

private def AuthorizedPhase (C : Case α ι T) (t : Fin T) : Phase α ι → Prop
  | .card s | .combo s _ => Authorized C t s
  | .follow s _ pending => Authorized C t s ∧ pending = C.publication t s
  | _ => True

private def RuntimeSound (C : Case α ι T) (state : RuntimeState α ι) : Prop :=
  ReachableBoards C state.round state.board ∧
    ∀ t : Fin T, t.val = state.round → AuthorizedPhase C t state.phase

private theorem config_sound {C : Case α ι T} {F : Frame α T} {phase : Phase α ι}
    (board : ReachableBoards C F.t.val F.board) (authorized : AuthorizedPhase C F.t phase) :
    RuntimeSound C (F.config phase) := by
  refine ⟨board, ?_⟩
  intro t eq
  have same : t = F.t := Fin.ext eq
  subst t
  exact authorized

private theorem commit_sound {C : Case α ι T} {F : Frame α T} {s : Selection α}
    (board : ReachableBoards C F.t.val F.board) (authorized : Authorized C F.t s) :
    RuntimeSound C (F.commit (C.publication F.t s)) := by
  refine ⟨ReachableBoards.advance board authorized.1 authorized.2, ?_⟩
  intro t _
  simp only [Frame.commit]
  split <;> trivial

private theorem finish_sound {C : Case α ι T} {F : Frame α T} {s : Selection α}
    (board : ReachableBoards C F.t.val F.board) (authorized : Authorized C F.t s) :
    RuntimeSound C (F.finish C s) := by
  cases resolved : C.followUp F.t s with
  | none => simpa [Frame.finish, resolved] using commit_sound board authorized
  | some f =>
    rw [Frame.finish, resolved]
    exact config_sound board ⟨authorized, rfl⟩

private theorem pay_sound {C : Case α ι T} {F : Frame α T} {phase : Phase α ι}
    (board : ReachableBoards C F.t.val F.board) (authorized : AuthorizedPhase C F.t phase) :
    RuntimeSound C (F.pay C phase) := by
  refine ⟨board, ?_⟩
  intro t eq
  have same : t = F.t := Fin.ext eq
  subst t
  simp only [Frame.pay]
  split
  · trivial
  · exact authorized

private theorem step_sound {C : Case α ι T} {previous next : RuntimeState α ι} {input : Input α ι} {cost : Cost}
    (step : Step C previous input cost next) (before : RuntimeSound C previous) :
    RuntimeSound C next := by
  cases step with
  | selectError _ => exact config_sound before.1 trivial
  | selectLosing _ _ _ => exact pay_sound before.1 trivial
  | selectZero offered _ wins _ _ => exact config_sound before.1 ⟨⟨offered, wins⟩, rfl⟩
  | selectCard offered _ wins _ => exact config_sound before.1 ⟨offered, wins⟩
  | @firstSingle F _ _ _ => exact finish_sound before.1 (before.2 F.t rfl)
  | @firstCombo F _ _ _ => exact config_sound before.1 (before.2 F.t rfl)
  | firstWrong _ _ _ => exact pay_sound before.1 trivial
  | @secondCorrect F _ _ _ _ => exact finish_sound before.1 (before.2 F.t rfl)
  | @secondWrong F _ _ _ _ _ _ => exact pay_sound before.1 (before.2 F.t rfl)
  | @followCorrect F s f pending _ _ =>
    have ready : Authorized C F.t s ∧ pending = C.publication F.t s := before.2 F.t rfl
    rw [ready.2]
    exact commit_sound before.1 ready.1
  | @followWrong F _ _ _ _ _ => exact pay_sound before.1 (before.2 F.t rfl)

private theorem trace_sound {C : Case α ι T} {allow : Bool} {xs last}
    (run : RuntimeRun C allow C.initial xs last) :
    RuntimeSound C last ∧ ∀ s ∈ C.initial :: xs, ReachableBoards C s.round s.board := by
  induction run with
  | refl =>
    refine ⟨⟨.initial, fun _ _ => trivial⟩, ?_⟩
    intro s hs
    simp only [List.mem_singleton] at hs
    subst s
    exact .initial
  | @snoc xs previous next _ _ _ step _ ih =>
    have after := step_sound step ih.1
    refine ⟨after, ?_⟩
    intro s hs
    change s ∈ (C.initial :: xs) ++ [next] at hs
    rcases List.mem_append.mp hs with old | last
    · exact ih.2 s old
    · simp only [List.mem_singleton] at last
      subst s
      exact after.1

def Phase.IsBoundary : Phase α ι → Prop
  | .idle | .won => True
  | _ => False

private theorem commit_boundary (F : Frame α T) (pending : Program α) :
    (F.commit pending : RuntimeState α ι).phase.IsBoundary := by
  simp only [Frame.commit]
  split <;> trivial

private theorem finish_progress (C : Case α ι T) (F : Frame α T) (s : Selection α) :
    (F.finish C s).round = F.t.val ∨
      ((F.finish C s).round = F.t.val + 1 ∧ (F.finish C s).phase.IsBoundary) := by
  cases resolved : C.followUp F.t s with
  | some _ => simp [Frame.finish, Frame.config, resolved]
  | none =>
    rw [Frame.finish, resolved]
    exact .inr ⟨rfl, commit_boundary F _⟩

private theorem step_progress {C : Case α ι T} {previous next : RuntimeState α ι} {input : Input α ι} {cost : Cost}
    (step : Step C previous input cost next) :
    next.round = previous.round ∨ (next.round = previous.round + 1 ∧ next.phase.IsBoundary) := by
  cases step <;> try exact .inl rfl
  case firstSingle => exact finish_progress _ _ _
  case secondCorrect => exact finish_progress _ _ _
  case followCorrect => exact .inr ⟨rfl, commit_boundary _ _⟩

private theorem commit_won (F : Frame α T) (pending : Program α)
    (won : (F.commit pending : RuntimeState α ι).phase = .won) :
    (F.commit pending : RuntimeState α ι).round = T := by
  simp only [Frame.commit] at won ⊢
  split at won
  · assumption
  · cases won

private theorem finish_won {C : Case α ι T} {F : Frame α T} {s : Selection α}
    (won : (F.finish C s).phase = .won) : (F.finish C s).round = T := by
  cases resolved : C.followUp F.t s with
  | some _ => simp [Frame.finish, Frame.config, resolved] at won
  | none =>
    rw [Frame.finish, resolved] at won ⊢
    exact commit_won F _ won

private theorem pay_not_won {C : Case α ι T} {F : Frame α T} {retry : Phase α ι}
    (retryNotWon : retry ≠ .won) : (F.pay C retry).phase ≠ .won := by
  simp only [Frame.pay]
  split
  · intro impossible
    cases impossible
  · exact retryNotWon

private theorem step_won_round {C : Case α ι T} {previous next : RuntimeState α ι} {input : Input α ι} {cost : Cost}
    (step : Step C previous input cost next) (won : next.phase = .won) : next.round = T := by
  cases step with
  | selectError _ | selectZero _ _ _ _ _ | selectCard _ _ _ _ | firstCombo _ => cases won
  | selectLosing _ _ _ | firstWrong _ _ _ | secondWrong _ _ _ | followWrong _ _ =>
    exact (pay_not_won (by intro impossible; cases impossible) won).elim
  | firstSingle _ | secondCorrect _ => exact finish_won won
  | followCorrect _ _ => exact commit_won _ _ won

private theorem trace_boundaries {C : Case α ι T} {allow : Bool} {xs last}
    (run : RuntimeRun C allow C.initial xs last) :
    ∀ n ≤ last.round, ∃ s ∈ C.initial :: xs, s.round = n ∧ s.phase.IsBoundary := by
  induction run with
  | refl =>
    intro n hn
    exact ⟨C.initial, by simp, (Nat.eq_zero_of_le_zero hn).symm, trivial⟩
  | @snoc xs previous next _ _ _ step _ ih =>
    intro n hn
    have extend : C.initial :: (xs ++ [next]) = (C.initial :: xs) ++ [next] := rfl
    rw [extend]
    by_cases earlier : n ≤ previous.round
    · obtain ⟨s, visited, round, boundary⟩ := ih n earlier
      exact ⟨s, List.mem_append_left _ visited, round, boundary⟩
    · rcases step_progress step with same | ⟨advanced, boundary⟩
      · omega
      · exact ⟨next, List.mem_append_right _ (by simp), by omega, boundary⟩

theorem runtime_no_verdict_mismatch {C : Case α ι T} (sound : E000 C)
    {allow : Bool} {xs} {F : Frame α T} {s : Selection α}
    (run : RuntimeRun C allow C.initial xs (F.config .idle)) :
    ¬ ActionError C F s :=
  no_verdict_mismatch sound (trace_sound run).1.1

/-- Proposition 3.4(3). Every visited board is static, including the entry
boundary of each round and the final commit. Penalty steps are permitted. -/
theorem runtime_win_implies_static {C : Case α ι T} {allow : Bool} {xs last}
    (run : RuntimeRun C allow C.initial xs last) (won : last.phase = .won) :
    last.round = T ∧
    (∀ s ∈ C.initial :: xs, ReachableBoards C s.round s.board) ∧
    (∀ n ≤ T, ∃ s ∈ C.initial :: xs,
      s.round = n ∧ s.phase.IsBoundary ∧ ReachableBoards C n s.board) := by
  have finalRound : last.round = T := by
    cases run with
    | refl => cases won
    | snoc _ step _ => exact step_won_round step won
  have allBoards := (trace_sound run).2
  refine ⟨finalRound, allBoards, ?_⟩
  intro n within
  obtain ⟨s, visited, round, boundary⟩ := trace_boundaries run n (finalRound.symm ▸ within)
  exact ⟨s, visited, round, boundary, round ▸ allBoards s visited⟩

/-- Proposition 3.4. Static verdicts and winning runtime runs correspond. -/
theorem static_runtime_correspondence (C : Case α ι T) (rounds : 0 < T)
    (time : 0 < C.initialTime) (declaredWinner : C.declaresWinner)
    (sound : E000 C) (attachment : E008 C) :
    (∀ (F : Frame α T) (s : Selection α), ReachableBoards C F.t.val F.board →
      ¬ ActionError C F s) ∧
    (∃ P, ReachableBoards C T P) ∧
    (∀ P, ReachableBoards C T P →
      ∃ xs, RuntimeRun C false C.initial xs ⟨T, P, C.initialTime, .won⟩) ∧
    (∀ {allow xs last}, RuntimeRun C allow C.initial xs last → last.phase = .won →
      last.round = T ∧
      (∀ s ∈ C.initial :: xs, ReachableBoards C s.round s.board) ∧
      (∀ n ≤ T, ∃ s ∈ C.initial :: xs,
        s.round = n ∧ s.phase.IsBoundary ∧ ReachableBoards C n s.board)) :=
  ⟨fun F s board => no_verdict_mismatch (F := F) (s := s) sound board,
    reachableBoards_nonempty C declaredWinner T (Nat.le_refl T),
    fun _ => static_implies_zero_penalty_win rounds time sound attachment,
    fun run won => runtime_win_implies_static run won⟩

end Culprit
