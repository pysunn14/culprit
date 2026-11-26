import Culprit.ASP

namespace Culprit

variable {α β ι : Type}

inductive Mode where
  | refute
  | agree
  deriving DecidableEq

inductive ZeroEvidence where
  | perjury
  deriving DecidableEq

def CardHit (Γ q : Program α) (H : List ι) (cards : ι → Program α) (e : ι) : Prop :=
  Sat (Γ ++ q) ∧ Excludes (Γ ++ cards e) q ∧ e ∈ H

def ZeroHit (Γ q : Program α) (m : Mode) (z : Option ZeroEvidence) : Prop :=
  m = .refute ∧ z = some .perjury ∧ Excludes Γ q

def ComboJoint (Γ q : Program α) (H : List ι) (cards : ι → Program α)
    (e₁ e₂ : ι) : Prop :=
  e₁ ∈ H ∧ e₂ ∈ H ∧ e₁ ≠ e₂ ∧ Sat (Γ ++ q) ∧
    Sat (Γ ++ cards e₁ ++ q) ∧ Sat (Γ ++ cards e₂ ++ q) ∧
    Excludes (Γ ++ cards e₁ ++ cards e₂) q

def ComboShift (Γ q q₂ : Program α) (H : List ι) (cards : ι → Program α)
    (e₁ e₂ : ι) : Prop :=
  e₁ ∈ H ∧ e₂ ∈ H ∧ e₁ ≠ e₂ ∧ Sat (Γ ++ q) ∧
    Excludes (Γ ++ cards e₁) q ∧ Sat (Γ ++ cards e₁ ++ q₂) ∧
    Excludes (Γ ++ cards e₁ ++ cards e₂) q₂ ∧
    ¬ Sat (Γ ++ cards e₁ ++ cards e₂ ++ q)

inductive Evidence (ι : Type) where
  | zero
  | single (e : ι)
  | pair (first second : ι)

def Evidence.program (cards : ι → Program α) : Evidence ι → Program α
  | .zero => []
  | .single e => cards e
  | .pair first second => cards first ++ cards second

inductive WinningJudgment (Γ q q₂ : Program α) (H : List ι) (cards : ι → Program α)
    (m : Mode) (z : Option ZeroEvidence) : Evidence ι → Prop where
  | card {e} : CardHit Γ q H cards e → WinningJudgment Γ q q₂ H cards m z (.single e)
  | zero : ZeroHit Γ q m z → WinningJudgment Γ q q₂ H cards m z .zero
  | joint {e₁ e₂} :
      ComboJoint Γ q H cards e₁ e₂ → WinningJudgment Γ q q₂ H cards m z (.pair e₁ e₂)
  | shift {e₁ e₂} :
      ComboShift Γ q q₂ H cards e₁ e₂ → WinningJudgment Γ q q₂ H cards m z (.pair e₁ e₂)

private theorem winning_contexts {Γ q q₂ : Program α} {H : List ι} {cards : ι → Program α}
    {m : Mode} {z : Option ZeroEvidence} {C : Evidence ι}
    (filter : IsFilteringQuery q) (hit : WinningJudgment Γ q q₂ H cards m z C) :
    Sat Γ ∧ Sat (Γ ++ C.program cards) := by
  cases hit with
  | card hit =>
    obtain ⟨openQuery, ⟨consistent, _⟩, _⟩ := hit
    exact ⟨filter Γ openQuery, consistent⟩
  | zero hit =>
    simpa [Evidence.program] using And.intro hit.2.2.1 hit.2.2.1
  | joint hit =>
    obtain ⟨_, _, _, openQuery, _, _, consistent, _⟩ := hit
    exact ⟨filter Γ openQuery, by simpa [Evidence.program, List.append_assoc] using consistent⟩
  | shift hit =>
    obtain ⟨_, _, _, openQuery, _, _, ⟨consistent, _⟩, _⟩ := hit
    exact ⟨filter Γ openQuery, by simpa [Evidence.program, List.append_assoc] using consistent⟩

/-- Proposition 3.2. Every derivation requires a consistent board and final submission. -/
theorem ex_falso_immunity {Γ q q₂ : Program α} {H : List ι} {cards : ι → Program α}
    {m : Mode} {z : Option ZeroEvidence} {C : Evidence ι}
    (filter : IsFilteringQuery q)
    (inconsistent : (¬ Sat Γ) ∨ (¬ Sat (Γ ++ C.program cards))) :
    ¬ WinningJudgment Γ q q₂ H cards m z C := by
  intro hit
  obtain ⟨board, submitted⟩ := winning_contexts filter hit
  exact inconsistent.elim (fun bad => bad board) (fun bad => bad submitted)

private def setMarker (μ : α) (I : Interpretation α) (value : Prop) : Interpretation α :=
  fun a => (a ≠ μ ∧ I a) ∨ (a = μ ∧ value)

@[simp] private theorem setMarker_self (μ : α) (I : Interpretation α) (value : Prop) :
    setMarker μ I value μ ↔ value := by simp [setMarker]

private theorem setMarker_other {μ a : α} (I : Interpretation α) (value : Prop)
    (different : a ≠ μ) : setMarker μ I value a ↔ I a := by
  simp [setMarker, different]

private theorem setMarker_false_eq {μ : α} {M : Interpretation α} (absent : ¬ M μ) :
    setMarker μ M False = M := by
  funext a
  apply propext
  by_cases eq : a = μ
  · subst a
    simp [absent]
  · exact setMarker_other M False eq

private theorem holdsBody_congrAway {μ : α} {I J : Interpretation α} {pos : List α}
    (agree : ∀ a, a ≠ μ → (I a ↔ J a)) (fresh : μ ∉ pos) :
    HoldsBody I pos ↔ HoldsBody J pos := by
  have atMember a (ha : a ∈ pos) := agree a (fun eq => fresh (eq ▸ ha))
  exact ⟨fun body a ha => (atMember a ha).mp (body a ha),
    fun body a ha => (atMember a ha).mpr (body a ha)⟩

private theorem negClear_congrAway {μ : α} {I J : Interpretation α} {neg : List α}
    (agree : ∀ a, a ≠ μ → (I a ↔ J a)) (fresh : μ ∉ neg) :
    NegClear I neg ↔ NegClear J neg := by
  have atMember a (ha : a ∈ neg) := agree a (fun eq => fresh (eq ▸ ha))
  exact ⟨fun clear a ha present => clear a ha ((atMember a ha).mpr present),
    fun clear a ha present => clear a ha ((atMember a ha).mp present)⟩

-- Both interpretations matter: the first selects the choice reduct's heads,
-- while the second is the interpretation being checked against that reduct.
private theorem modelsPos_reduct_congrAway {μ : α} {P : Program α}
    {M N I J : Interpretation α} (fresh : ¬ OccursIn μ P)
    (candidate : ∀ a, a ≠ μ → (M a ↔ N a))
    (tested : ∀ a, a ≠ μ → (I a ↔ J a)) :
    ModelsPos (reduct P M) I ↔ ModelsPos (reduct P N) J := by
  simp only [modelsPos_reduct_iff]
  apply forall_congr'
  intro s
  apply forall_congr'
  intro hs
  have unused : ¬ s.mentions μ := fun used => fresh ⟨s, hs, used⟩
  cases s with
  | normal h pos neg =>
    change ¬ (μ = h ∨ μ ∈ pos ∨ μ ∈ neg) at unused
    simp only [modelsPos_reduct_normal,
      negClear_congrAway candidate (fun h => unused (.inr (.inr h))),
      holdsBody_congrAway tested (fun h => unused (.inr (.inl h))),
      tested h (fun h => unused (.inl h.symm))]
  | constraint pos neg =>
    change ¬ (μ ∈ pos ∨ μ ∈ neg) at unused
    simp only [modelsPos_reduct_constraint,
      negClear_congrAway candidate (fun h => unused (.inr h)),
      holdsBody_congrAway tested (fun h => unused (.inl h))]
  | choice heads pos neg =>
    change ¬ (μ ∈ heads ∨ μ ∈ pos ∨ μ ∈ neg) at unused
    rw [modelsPos_reduct_choice, modelsPos_reduct_choice,
      negClear_congrAway candidate (fun h => unused (.inr (.inr h))),
      holdsBody_congrAway tested (fun h => unused (.inr (.inl h)))]
    apply forall_congr'
    intro _
    apply forall_congr'
    intro h
    apply forall_congr'
    intro hh
    have different : h ≠ μ := fun eq => unused (.inl (eq ▸ hh))
    rw [candidate h different, tested h different]

private theorem stableModel_marker_absent {μ : α} {P : Program α} {M : Interpretation α}
    (fresh : ¬ OccursIn μ P) (stable : StableModel P M) : ¬ M μ := by
  have model := (modelsPos_reduct_congrAway fresh (fun _ _ => Iff.rfl)
    (fun a different => (setMarker_other M False different).symm)).mp stable.1
  intro present
  have least := stable.2 (setMarker μ M False) model
    (fun a h => h.elim And.right (fun impossible => impossible.2.elim))
  simpa using least μ present

private theorem modelsPos_markerRule {M I : Interpretation α} {ν : α} {pos neg : List α} :
    ModelsPos (reduct [.normal ν pos neg] M) I ↔
      (NegClear M neg → HoldsBody I pos → I ν) := by
  simp [modelsPos_reduct_iff, modelsPos_reduct_normal]

-- Splitting over a single fresh head. The proof transports reduct models both
-- ways, including subsets used to check minimality; it also yields uniqueness.
private theorem stableModel_append_marker_iff {P : Program α} {ν : α}
    {pos neg : List α} {N : Interpretation α}
    (fresh : ¬ OccursIn ν P) (freshPos : ν ∉ pos) (freshNeg : ν ∉ neg) :
    StableModel (P ++ [.normal ν pos neg]) N ↔
      StableModel P (setMarker ν N False) ∧
        (N ν ↔ HoldsBody (setMarker ν N False) pos ∧ NegClear (setMarker ν N False) neg) := by
  let M := setMarker ν N False
  have agree : ∀ a, a ≠ ν → (M a ↔ N a) := fun _ => setMarker_other N False
  have body := holdsBody_congrAway agree freshPos
  have clear := negClear_congrAway agree freshNeg
  have base := modelsPos_reduct_congrAway (I := M) (J := N) fresh agree agree
  constructor
  · intro stable
    have parts := modelsPos_append.mp (reduct_append _ _ _ ▸ stable.1)
    have baseModel := base.mpr parts.1
    refine ⟨⟨baseModel, ?_⟩, ?_⟩
    · intro I model sub a present
      let J := setMarker ν I (N ν)
      have same : ∀ x, x ≠ ν → (I x ↔ J x) :=
        fun _ ne => (setMarker_other I (N ν) ne).symm
      have modelJ := (modelsPos_reduct_congrAway fresh agree same).mp model
      have subJ : ∀ x, J x → N x := by
        intro x h
        by_cases eq : x = ν
        · subst x
          simpa [J] using h
        · exact (agree x eq).mp (sub x ((same x eq).mpr h))
      have ruleJ : ModelsPos (reduct [.normal ν pos neg] N) J := by
        apply modelsPos_markerRule.mpr
        intro active premises
        have marker := (modelsPos_markerRule.mp parts.2) active (holdsBody_of_subset subJ premises)
        simpa [J] using marker
      have ne : a ≠ ν := fun eq => present.elim (fun h => h.1 eq) (fun h => h.2)
      have modelAll : ModelsPos (reduct (P ++ [.normal ν pos neg]) N) J := by
        rw [reduct_append, modelsPos_append]
        exact ⟨modelJ, ruleJ⟩
      exact (same a ne).mpr (stable.2 J modelAll subJ a ((agree a ne).mp present))
    · constructor
      · intro marker
        apply Classical.byContradiction
        intro missing
        have ruleM : ModelsPos (reduct [.normal ν pos neg] N) M :=
          modelsPos_markerRule.mpr fun active premises => (missing ⟨premises, clear.mpr active⟩).elim
        have modelM := (modelsPos_reduct_congrAway fresh agree (fun _ _ => Iff.rfl)).mp baseModel
        have modelAll : ModelsPos (reduct (P ++ [.normal ν pos neg]) N) M := by
          rw [reduct_append, modelsPos_append]
          exact ⟨modelM, ruleM⟩
        have impossible := stable.2 M modelAll
          (fun a h => h.elim And.right (fun bad => bad.2.elim)) ν marker
        simp [M] at impossible
      · intro ⟨premises, active⟩
        exact (modelsPos_markerRule.mp parts.2) (clear.mp active) (body.mp premises)
  · intro ⟨stable, marker⟩
    constructor
    · rw [reduct_append, modelsPos_append]
      exact ⟨base.mp stable.1, modelsPos_markerRule.mpr fun active premises =>
        marker.mpr ⟨body.mpr premises, clear.mpr active⟩⟩
    · intro I model sub a present
      rw [reduct_append, modelsPos_append] at model
      let J := setMarker ν I False
      have same : ∀ x, x ≠ ν → (J x ↔ I x) := fun _ => setMarker_other I False
      have modelJ := (modelsPos_reduct_congrAway fresh agree same).mpr model.1
      have subJ : ∀ x, J x → M x := by
        intro x h
        exact h.elim (fun ⟨ne, hi⟩ => Or.inl ⟨ne, sub x hi⟩) (fun bad => bad.2.elim)
      have keep : ∀ x, x ≠ ν → N x → I x := fun x ne hn =>
        (same x ne).mp (stable.2 J modelJ subJ x ((agree x ne).mpr hn))
      by_cases eq : a = ν
      · subst a
        obtain ⟨premises, active⟩ := marker.mp present
        apply (modelsPos_markerRule.mp model.2) (clear.mp active)
        intro x hx
        exact keep x (fun eq => freshPos (eq ▸ hx)) (body.mp premises x hx)
      · exact keep a eq present

/-- Proposition 3.3. A fresh marker is false in the base model and its query keeps
exactly the models missing at least one target. -/
theorem agree_countermodel_iff {P : Program α} {μ : α} {A : List α}
    (fresh : ¬ OccursIn μ P) (freshTargets : μ ∉ A) (consistent : Sat P) :
    Excludes P (agreeCountermodel μ A) ↔ ∀ a ∈ A, CautiousEntails P a := by
  classical
  constructor
  · intro excluded a ha M stable
    apply Classical.byContradiction
    intro missing
    have absent := stableModel_marker_absent fresh stable
    have top : StableModel (P ++ [.normal μ A []]) M := by
      apply (stableModel_append_marker_iff fresh freshTargets (by simp)).mpr
      rw [setMarker_false_eq absent]
      exact ⟨stable, ⟨fun present => (absent present).elim,
        fun premises => (missing (premises.1 a ha)).elim⟩⟩
    apply excluded.2
    refine ⟨M, ?_⟩
    have survives : StableModel ((P ++ [.normal μ A []]) ++ [.constraint [μ] []]) M :=
      stableModel_append_constraint_iff.mpr
        ⟨top, fun _ body => absent (body μ (by simp))⟩
    simpa [agreeCountermodel, List.append_assoc] using survives
  · intro cautious
    refine ⟨consistent, ?_⟩
    intro ⟨M, stable⟩
    obtain ⟨base, _, missing⟩ := stableModel_append_agree_iff.mp stable
    exact missing (fun a ha => cautious a ha M base)

/-- The runtime's reserved marker has the same agreement semantics on the
original case atoms. -/
theorem agreement_withFreshAtom_iff {P : Program α} (A : List α) (consistent : Sat P) :
    Excludes (withFreshAtom P) (agreeCountermodel none (A.map some)) ↔
      ∀ a ∈ A, CautiousEntails P a := by
  rw [agree_countermodel_iff (freshAtom_not_occurs P) (by simp [List.mem_map])
    (sat_withFreshAtom_iff.mpr consistent)]
  constructor
  · intro cautious a ha M stable
    let N : Interpretation (Option α) := fun x => x.elim False M
    have model : StableModel (withFreshAtom P) N :=
      stableModel_withFreshAtom_iff.mpr ⟨stable, id⟩
    exact cautious (some a) (List.mem_map.mpr ⟨a, ha, rfl⟩) N model
  · intro cautious target ht N stable
    obtain ⟨a, ha, rfl⟩ := List.mem_map.mp ht
    exact cautious a ha _ (stableModel_withFreshAtom_iff.mp stable).1

/-- E012(4). Requiring a fresh witness is satisfiable exactly when some base
stable model makes the original constraint body true. -/
theorem constraint_violation_witness_iff {P : Program α} {ν : α} {pos neg : List α}
    (fresh : ¬ OccursIn ν P) (freshPos : ν ∉ pos) (freshNeg : ν ∉ neg) :
    Sat (P ++ [.normal ν pos neg, .constraint [] [ν]]) ↔
      ∃ M, StableModel P M ∧ HoldsBody M pos ∧ NegClear M neg := by
  classical
  have shape : P ++ [.normal ν pos neg, .constraint [] [ν]] =
      (P ++ [.normal ν pos neg]) ++ [.constraint [] [ν]] := by
    simp [List.append_assoc]
  have split := @stableModel_append_marker_iff α P ν pos neg
  have require (N : Interpretation α) :
      (NegClear N [ν] → ¬ HoldsBody N []) ↔ N ν := by
    simp [NegClear, HoldsBody]
  rw [shape]
  constructor
  · intro ⟨N, stable⟩
    obtain ⟨top, check⟩ := stableModel_append_constraint_iff.mp stable
    obtain ⟨base, marker⟩ := (split fresh freshPos freshNeg).mp top
    exact ⟨setMarker ν N False, base, marker.mp ((require N).mp check)⟩
  · intro ⟨M, stable, premises, active⟩
    let N := setMarker ν M True
    have absent := stableModel_marker_absent fresh stable
    have recover : setMarker ν N False = M := by
      funext a
      apply propext
      by_cases eq : a = ν
      · subst a
        simp [absent]
      · exact (setMarker_other N False eq).trans (setMarker_other M True eq)
    have present : N ν := by simp [N]
    have top : StableModel (P ++ [.normal ν pos neg]) N :=
      (split fresh freshPos freshNeg).mpr
        ⟨recover ▸ stable, ⟨fun _ => recover ▸ ⟨premises, active⟩, fun _ => present⟩⟩
    exact ⟨N, stableModel_append_constraint_iff.mpr ⟨top, (require N).mpr present⟩⟩

def SatisfiesConstraint (M : Interpretation α) (pos neg : List α) : Prop :=
  NegClear M neg → ¬ HoldsBody M pos

def JustifiedMarkerless (P Δ : Program α) : Prop :=
  ∀ s ∈ Δ,
    (∃ a, s = .normal a [] [] ∧ CautiousEntails P a) ∨
    (∃ pos neg, s = .constraint pos neg ∧
      ∀ M, StableModel P M → SatisfiesConstraint M pos neg)

/-- Proposition 3.5. Justified facts and constraints preserve each old stable model. -/
theorem non_contraction_markerless_zero_evidence {P Δ : Program α}
    (justified : JustifiedMarkerless P Δ) : ∀ M, StableModel P M → StableModel (P ++ Δ) M := by
  intro M stable
  apply stableModel_append stable
  apply modelsPos_reduct_iff.mpr
  intro s hs
  rcases justified s hs with ⟨a, rfl, cautious⟩ | ⟨pos, neg, rfl, satisfied⟩
  · exact modelsPos_reduct_normal.mpr fun _ _ => cautious M stable
  · exact modelsPos_reduct_constraint.mpr (satisfied M stable)

def EscapeWorlds (proj : Interpretation α → β) (g : α) (P : Program α) (world : β) : Prop :=
  ∃ M, StableModel (P ++ [.constraint [g] []]) M ∧ proj M = world

def ProperSubset (X Y : β → Prop) : Prop :=
  (∀ x, X x → Y x) ∧ ∃ x, Y x ∧ ¬ X x

theorem non_contraction_escape_worlds {P Δ : Program α} (proj : Interpretation α → β)
    (g : α) (justified : JustifiedMarkerless P Δ) :
    (∀ world, EscapeWorlds proj g P world → EscapeWorlds proj g (P ++ Δ) world) ∧
    ¬ ProperSubset (EscapeWorlds proj g (P ++ Δ)) (EscapeWorlds proj g P) := by
  have preserves : ∀ world, EscapeWorlds proj g P world → EscapeWorlds proj g (P ++ Δ) world := by
    intro world ⟨M, model, projected⟩
    obtain ⟨base, innocent⟩ := stableModel_append_constraint_iff.mp model
    exact ⟨M, stableModel_append_constraint_iff.mpr
      ⟨non_contraction_markerless_zero_evidence justified M base, innocent⟩, projected⟩
  exact ⟨preserves, fun ⟨_, world, before, after⟩ => after (preserves world before)⟩

def StrictSubset (xs ys : List β) : Prop :=
  ProperSubset (· ∈ xs) (· ∈ ys)

private theorem strictSubset_length {xs ys : List β} (distinct : xs.Nodup)
    (strict : StrictSubset xs ys) : xs.length < ys.length := by
  classical
  obtain ⟨sub, removed, hy, hx⟩ := strict
  have subErase : xs ⊆ ys.erase removed := by
    intro a ha
    have different : a ≠ removed := fun eq => hx (eq ▸ ha)
    exact (List.mem_erase_of_ne different).mpr (sub a ha)
  have shorter := distinct.length_le_of_subset subErase
  have erased := List.length_erase_of_mem hy
  have nonempty : 0 < ys.length := List.length_pos_of_mem hy
  omega

private theorem chain_length_bound (T : Nat) (n : Fin (T + 1) → Nat)
    (strict : ∀ t : Fin T, n t.succ < n t.castSucc) : T ≤ n 0 := by
  induction T with
  | zero => exact Nat.zero_le _
  | succ T ih =>
    have tail := ih (fun t => n t.succ) (fun t => strict t.succ)
    have first := strict 0
    change T ≤ n (Fin.succ (0 : Fin (T + 1))) at tail
    change n (Fin.succ (0 : Fin (T + 1))) < n 0 at first
    omega

def Checkmate (P : Program α) (g : α) : Prop :=
  Sat (P ++ [.constraint [] [g]]) ∧ ¬ Sat (P ++ [.constraint [g] []])

def MutualExclusion (P : Program α) (g : α) (competing : α → Prop) : Prop :=
  ∀ M, StableModel P M → M g → ∀ c, competing c → ¬ M c

theorem checkmate_cautious {P : Program α} {g : α} (checkmate : Checkmate P g) :
    Sat P ∧ CautiousEntails P g := by
  classical
  refine ⟨constraints_isFilteringQuery (by simp [ConstraintsOnly]) P checkmate.1, ?_⟩
  intro M stable
  apply Classical.byContradiction
  intro innocent
  apply checkmate.2
  refine ⟨M, stableModel_append_constraint_iff.mpr ⟨stable, ?_⟩⟩
  intro _ body
  exact innocent (body g (by simp))

/-- Proposition 4.1. Every round eliminates a projection, and checkmate
establishes cautious guilt in both theories. -/
theorem finite_contraction_and_dual_checkmate {T : Nat} (U : Fin (T + 1) → List β)
    (distinct : ∀ t, (U t).Nodup)
    (contract : ∀ t : Fin T, StrictSubset (U t.succ) (U t.castSucc))
    {Γ_T Γ_coll : Program α} {g : α} {CompetingCulprit : α → Prop}
    (boardCheckmate : Checkmate Γ_T g) (collectedCheckmate : Checkmate Γ_coll g) :
    T ≤ (U 0).length ∧
    (∀ t : Fin T, (U t.succ).length < (U t.castSucc).length) ∧
    (Sat Γ_T ∧ CautiousEntails Γ_T g) ∧
    (Sat Γ_coll ∧ CautiousEntails Γ_coll g) ∧
    (MutualExclusion Γ_T g CompetingCulprit →
      ∀ M, StableModel Γ_T M → ∀ c, CompetingCulprit c → ¬ M c) ∧
    (MutualExclusion Γ_coll g CompetingCulprit →
      ∀ M, StableModel Γ_coll M → ∀ c, CompetingCulprit c → ¬ M c) := by
  have decreases t := strictSubset_length (distinct t.succ) (contract t)
  have board := checkmate_cautious boardCheckmate
  have collected := checkmate_cautious collectedCheckmate
  exact ⟨chain_length_bound T (fun t => (U t).length) decreases, decreases, board, collected,
    fun exclude M stable => exclude M stable (board.2 M stable),
    fun exclude M stable => exclude M stable (collected.2 M stable)⟩

/-- Enumerated escape worlds contract each round and are exhausted at board checkmate. -/
theorem escape_worlds_contraction_and_dual_checkmate {T : Nat}
    (proj : Interpretation α → β) (Γ : Fin (T + 1) → Program α) (U : Fin (T + 1) → List β)
    {g : α} (distinct : ∀ t, (U t).Nodup)
    (enumerates : ∀ t w, w ∈ U t ↔ EscapeWorlds proj g (Γ t) w)
    (contract : ∀ t : Fin T,
      ProperSubset (EscapeWorlds proj g (Γ t.succ)) (EscapeWorlds proj g (Γ t.castSucc)))
    {Γ_coll : Program α} {CompetingCulprit : α → Prop}
    (boardCheckmate : Checkmate (Γ (Fin.last T)) g) (collectedCheckmate : Checkmate Γ_coll g) :
    T ≤ (U 0).length ∧
    (∀ t : Fin T, (U t.succ).length < (U t.castSucc).length) ∧
    U (Fin.last T) = [] ∧
    (Sat (Γ (Fin.last T)) ∧ CautiousEntails (Γ (Fin.last T)) g) ∧
    (Sat Γ_coll ∧ CautiousEntails Γ_coll g) ∧
    (MutualExclusion (Γ (Fin.last T)) g CompetingCulprit →
      ∀ M, StableModel (Γ (Fin.last T)) M → ∀ c, CompetingCulprit c → ¬ M c) ∧
    (MutualExclusion Γ_coll g CompetingCulprit →
      ∀ M, StableModel Γ_coll M → ∀ c, CompetingCulprit c → ¬ M c) := by
  have listContract (t : Fin T) : StrictSubset (U t.succ) (U t.castSucc) := by
    simpa only [StrictSubset, ProperSubset, enumerates] using contract t
  have terminal : U (Fin.last T) = [] := by
    apply List.eq_nil_iff_forall_not_mem.mpr
    intro w member
    obtain ⟨M, stable, _⟩ := (enumerates (Fin.last T) w).mp member
    exact boardCheckmate.2 ⟨M, stable⟩
  obtain ⟨bound, decreases, board, collected, boardUnique, collectedUnique⟩ :=
    finite_contraction_and_dual_checkmate U distinct listContract
      (CompetingCulprit := CompetingCulprit) boardCheckmate collectedCheckmate
  exact ⟨bound, decreases, terminal, board, collected, boardUnique, collectedUnique⟩

end Culprit
