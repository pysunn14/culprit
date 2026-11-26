import Init

namespace Culprit

inductive Stmt (α : Type) where
  | normal (head : α) (pos neg : List α)
  | constraint (pos neg : List α)
  | choice (heads : List α) (pos neg : List α)
  deriving DecidableEq

abbrev Program (α : Type) := List (Stmt α)
abbrev Interpretation (α : Type) := α → Prop
abbrev PosRule (α : Type) := Option α × List α

variable {α : Type}

def HoldsBody (I : Interpretation α) (pos : List α) : Prop :=
  ∀ a ∈ pos, I a

def NegClear (I : Interpretation α) (neg : List α) : Prop :=
  ∀ b ∈ neg, ¬ I b

def Stmt.mentions (a : α) : Stmt α → Prop
  | .normal h pos neg => a = h ∨ a ∈ pos ∨ a ∈ neg
  | .constraint pos neg => a ∈ pos ∨ a ∈ neg
  | .choice heads pos neg => a ∈ heads ∨ a ∈ pos ∨ a ∈ neg

def OccursIn (a : α) (P : Program α) : Prop :=
  ∃ s ∈ P, s.mentions a

def Stmt.mapAtoms {β : Type} (f : α → β) : Stmt α → Stmt β
  | .normal h pos neg => .normal (f h) (pos.map f) (neg.map f)
  | .constraint pos neg => .constraint (pos.map f) (neg.map f)
  | .choice heads pos neg => .choice (heads.map f) (pos.map f) (neg.map f)

/-- Reserve the atom `none` for a query; all case atoms are injected through `some`. -/
def withFreshAtom (P : Program α) : Program (Option α) :=
  P.map (Stmt.mapAtoms some)

theorem freshAtom_not_occurs (P : Program α) :
    ¬ OccursIn (none : Option α) (withFreshAtom P) := by
  intro ⟨_, belongs, mentions⟩
  obtain ⟨s, _, rfl⟩ := List.mem_map.mp belongs
  cases s <;> simp [Stmt.mapAtoms, Stmt.mentions, List.mem_map] at mentions

open scoped Classical in
noncomputable def Stmt.reduct (M : Interpretation α) : Stmt α → List (PosRule α)
  | .normal h pos neg => if NegClear M neg then [(some h, pos)] else []
  | .constraint pos neg => if NegClear M neg then [(none, pos)] else []
  | .choice heads pos neg =>
      if NegClear M neg then
        (heads.filter (fun h => decide (M h))).map (fun h => (some h, pos))
      else []

noncomputable def reduct (P : Program α) (M : Interpretation α) : List (PosRule α) :=
  P.flatMap (Stmt.reduct M)

def ModelsRule (I : Interpretation α) : PosRule α → Prop
  | (some h, pos) => HoldsBody I pos → I h
  | (none, pos) => ¬ HoldsBody I pos

def ModelsPos (R : List (PosRule α)) (I : Interpretation α) : Prop :=
  ∀ r ∈ R, ModelsRule I r

def StableModel (P : Program α) (M : Interpretation α) : Prop :=
  ModelsPos (reduct P M) M ∧
    ∀ I, ModelsPos (reduct P M) I → (∀ a, I a → M a) → (∀ a, M a → I a)

def Sat (P : Program α) : Prop := ∃ M, StableModel P M

def Excludes (P Q : Program α) : Prop := Sat P ∧ ¬ Sat (P ++ Q)

def CautiousEntails (P : Program α) (a : α) : Prop :=
  ∀ M, StableModel P M → M a

def IsFilteringQuery (Q : Program α) : Prop :=
  ∀ P, Sat (P ++ Q) → Sat P

def agreeCountermodel (μ : α) (A : List α) : Program α :=
  [.normal μ A [], .constraint [μ] []]

@[simp] theorem reduct_append (P Q : Program α) (M : Interpretation α) :
    reduct (P ++ Q) M = reduct P M ++ reduct Q M := by
  simp [reduct, List.flatMap_append]

@[simp] theorem modelsPos_append {R S : List (PosRule α)} {I : Interpretation α} :
    ModelsPos (R ++ S) I ↔ ModelsPos R I ∧ ModelsPos S I := by
  simp [ModelsPos, List.mem_append, or_imp, forall_and]

theorem stableModel_append {P Q : Program α} {M : Interpretation α}
    (stable : StableModel P M) (extra : ModelsPos (reduct Q M) M) :
    StableModel (P ++ Q) M := by
  constructor
  · simpa using And.intro stable.1 extra
  · intro I model sub
    exact stable.2 I (by exact (modelsPos_append.mp (reduct_append P Q M ▸ model)).1) sub

theorem stableModel_of_append {P Q : Program α} {M : Interpretation α}
    (stable : StableModel (P ++ Q) M)
    (keep : ∀ I, (∀ a, I a → M a) → ModelsPos (reduct Q M) I) :
    StableModel P M := by
  rw [StableModel, reduct_append] at stable
  exact ⟨(modelsPos_append.mp stable.1).1,
    fun I model sub => stable.2 I (modelsPos_append.mpr ⟨model, keep I sub⟩) sub⟩

theorem modelsPos_reduct_constraint {M I : Interpretation α} {pos neg : List α} :
    ModelsPos (Stmt.reduct M (.constraint pos neg)) I ↔
      (NegClear M neg → ¬ HoldsBody I pos) := by
  classical
  by_cases clear : NegClear M neg <;>
    simp [Stmt.reduct, clear, ModelsPos, ModelsRule]

theorem modelsPos_reduct_normal {M I : Interpretation α} {h : α} {pos neg : List α} :
    ModelsPos (Stmt.reduct M (.normal h pos neg)) I ↔
      (NegClear M neg → HoldsBody I pos → I h) := by
  classical
  by_cases clear : NegClear M neg <;>
    simp [Stmt.reduct, clear, ModelsPos, ModelsRule]

theorem modelsPos_reduct_choice {M I : Interpretation α} {heads pos neg : List α} :
    ModelsPos (Stmt.reduct M (.choice heads pos neg)) I ↔
      (NegClear M neg → ∀ h ∈ heads, M h → HoldsBody I pos → I h) := by
  classical
  by_cases clear : NegClear M neg
  · simp only [Stmt.reduct, clear, ite_true, true_implies, ModelsPos, List.mem_map,
      List.mem_filter, decide_eq_true_eq]
    constructor
    · intro model h hh selected
      exact model (some h, pos) ⟨h, ⟨hh, selected⟩, rfl⟩
    · intro model r hr
      obtain ⟨h, ⟨hh, selected⟩, rfl⟩ := hr
      exact model h hh selected
  · simp [Stmt.reduct, clear, ModelsPos]

theorem modelsPos_reduct_iff {P : Program α} {M I : Interpretation α} :
    ModelsPos (reduct P M) I ↔ ∀ s ∈ P, ModelsPos (s.reduct M) I := by
  constructor
  · intro model s hs r hr
    exact model r (List.mem_flatMap.mpr ⟨s, hs, hr⟩)
  · intro model r hr
    obtain ⟨s, hs, hr⟩ := List.mem_flatMap.mp hr
    exact model s hs r hr

theorem stableModel_iff_of_same_statements {P Q : Program α} {M : Interpretation α}
    (same : ∀ s, s ∈ P ↔ s ∈ Q) : StableModel P M ↔ StableModel Q M := by
  simp only [StableModel, modelsPos_reduct_iff, same]

private theorem modelsPos_withFreshAtom {P : Program α} {M I : Interpretation (Option α)} :
    ModelsPos (reduct (withFreshAtom P) M) I ↔
      ModelsPos (reduct P (fun a => M (some a))) (fun a => I (some a)) := by
  simp only [modelsPos_reduct_iff, withFreshAtom, List.mem_map, forall_exists_index, and_imp]
  have rules (s : Stmt α) : ModelsPos ((s.mapAtoms some).reduct M) I ↔
      ModelsPos (s.reduct (fun a => M (some a))) (fun a => I (some a)) := by
    cases s <;>
      simp [Stmt.mapAtoms, modelsPos_reduct_normal, modelsPos_reduct_constraint,
        modelsPos_reduct_choice, HoldsBody, NegClear, List.mem_map]
  constructor
  · intro model s hs
    exact (rules s).mp (model _ s hs rfl)
  · intro model _ s hs eq
    subst eq
    exact (rules s).mpr (model s hs)

theorem stableModel_withFreshAtom_iff {P : Program α} {M : Interpretation (Option α)} :
    StableModel (withFreshAtom P) M ↔
      StableModel P (fun a => M (some a)) ∧ ¬ M none := by
  constructor
  · intro stable
    have model := modelsPos_withFreshAtom.mp stable.1
    refine ⟨⟨model, ?_⟩, ?_⟩
    · intro I modelI sub a present
      let J : Interpretation (Option α) := fun x => x.elim False I
      have subJ : ∀ x, J x → M x := by
        intro x
        cases x with
        | none => exact False.elim
        | some a => exact sub a
      exact stable.2 J (modelsPos_withFreshAtom.mpr modelI) subJ (some a) present
    · let J : Interpretation (Option α) := fun x => x.elim False (fun a => M (some a))
      have subJ : ∀ x, J x → M x := by
        intro x
        cases x with
        | none => exact False.elim
        | some _ => exact id
      exact stable.2 J (modelsPos_withFreshAtom.mpr model) subJ none
  · intro ⟨stable, absent⟩
    refine ⟨modelsPos_withFreshAtom.mpr stable.1, ?_⟩
    intro I model sub x present
    cases x with
    | none => exact (absent present).elim
    | some a =>
      exact stable.2 (fun a => I (some a)) (modelsPos_withFreshAtom.mp model)
        (fun a => sub (some a)) a present

theorem sat_withFreshAtom_iff {P : Program α} : Sat (withFreshAtom P) ↔ Sat P := by
  constructor
  · intro ⟨M, stable⟩
    exact ⟨_, (stableModel_withFreshAtom_iff.mp stable).1⟩
  · intro ⟨M, stable⟩
    exact ⟨fun a => a.elim False M, stableModel_withFreshAtom_iff.mpr ⟨stable, id⟩⟩

theorem holdsBody_of_subset {M I : Interpretation α} {pos : List α}
    (sub : ∀ a, I a → M a) (body : HoldsBody I pos) : HoldsBody M pos :=
  fun a ha => sub a (body a ha)

def ConstraintsOnly (Q : Program α) : Prop :=
  ∀ s ∈ Q, ∃ pos neg, s = .constraint pos neg

theorem constraint_query_preserves {P Q : Program α} {M : Interpretation α}
    (only : ConstraintsOnly Q) (stable : StableModel (P ++ Q) M) : StableModel P M := by
  have extra : ModelsPos (reduct Q M) M := by
    have model := stable.1
    rw [reduct_append, modelsPos_append] at model
    exact model.2
  apply stableModel_of_append stable
  intro I sub
  apply modelsPos_reduct_iff.mpr
  intro s hs
  obtain ⟨pos, neg, rfl⟩ := only s hs
  exact modelsPos_reduct_constraint.mpr fun clear body =>
    (modelsPos_reduct_constraint.mp (modelsPos_reduct_iff.mp extra _ hs))
      clear (holdsBody_of_subset sub body)

theorem constraints_isFilteringQuery {Q : Program α} (only : ConstraintsOnly Q) :
    IsFilteringQuery Q :=
  fun _ ⟨M, stable⟩ => ⟨M, constraint_query_preserves only stable⟩

theorem stableModel_append_constraint_iff {P : Program α} {M : Interpretation α}
    {pos neg : List α} :
    StableModel (P ++ [.constraint pos neg]) M ↔
      StableModel P M ∧ (NegClear M neg → ¬ HoldsBody M pos) := by
  have singleton : ∀ I : Interpretation α,
      ModelsPos (reduct [.constraint pos neg] M) I ↔
        (NegClear M neg → ¬ HoldsBody I pos) := by
    intro I
    simpa [modelsPos_reduct_iff] using
      (modelsPos_reduct_constraint (M := M) (I := I) (pos := pos) (neg := neg))
  constructor
  · intro stable
    refine ⟨constraint_query_preserves (by simp [ConstraintsOnly]) stable, ?_⟩
    exact (singleton M).mp (modelsPos_append.mp (reduct_append _ _ _ ▸ stable.1)).2
  · intro ⟨stable, satisfied⟩
    exact stableModel_append stable ((singleton M).mpr satisfied)

-- The query forces its own head to be absent, so its positive body is false
-- in every subset of a candidate model. This direction needs no freshness.
theorem stableModel_append_agree_iff {P : Program α} {M : Interpretation α}
    {μ : α} {A : List α} :
    StableModel (P ++ agreeCountermodel μ A) M ↔
      StableModel P M ∧ ¬ M μ ∧ ¬ HoldsBody M A := by
  have shape : P ++ agreeCountermodel μ A =
      (P ++ [.normal μ A []]) ++ [.constraint [μ] []] := by
    simp [agreeCountermodel, List.append_assoc]
  have normal : ∀ I : Interpretation α,
      ModelsPos (reduct [.normal μ A []] M) I ↔ (HoldsBody I A → I μ) := by
    intro I
    simp [modelsPos_reduct_iff, modelsPos_reduct_normal, NegClear]
  rw [shape, stableModel_append_constraint_iff]
  simp only [NegClear, List.not_mem_nil, false_implies, implies_true, HoldsBody,
    List.mem_cons, forall_eq_or_imp, true_implies, and_true]
  change (StableModel (P ++ [.normal μ A []]) M ∧ ¬ M μ) ↔
    (StableModel P M ∧ ¬ M μ ∧ ¬ HoldsBody M A)
  constructor
  · intro ⟨stable, absent⟩
    have extra := stable.1
    rw [reduct_append, modelsPos_append] at extra
    have missing : ¬ HoldsBody M A := fun body => absent ((normal M).mp extra.2 body)
    refine ⟨stableModel_of_append stable ?_, absent, missing⟩
    exact fun I sub => (normal I).mpr fun body => (missing (holdsBody_of_subset sub body)).elim
  · intro ⟨stable, absent, missing⟩
    exact ⟨stableModel_append stable ((normal M).mpr fun body => (missing body).elim), absent⟩

theorem agreeCountermodel_isFilteringQuery (μ : α) (A : List α) :
    IsFilteringQuery (agreeCountermodel μ A) :=
  fun _ ⟨M, stable⟩ => ⟨M, (stableModel_append_agree_iff.mp stable).1⟩

end Culprit
