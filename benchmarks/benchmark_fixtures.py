"""Neutral, hand-labeled cases for the fairness-linter benchmark."""

from dataclasses import dataclass
from typing import Any


CaseData = dict[str, Any]


@dataclass(frozen=True)
class LabeledFixture:
    name: str
    family: str
    data: CaseData
    category: str
    expected_pass: bool
    expected_primary_codes: tuple[str, ...]
    expected_warnings: tuple[str, ...] = ()
    paired_with: str | None = None


def _case(title, core, *, suspects=("p2",), open_asp="", rules=None, cards=None, scenes=None, debates):
    participants = {person: "citizen" for person in ("p1", *suspects)}
    participants["p3"] = "murderer"
    return {
        "title": title,
        "player": "p1",
        "table": {
            "participants": participants,
            "start_room": "study",
            "trial": {"time_budget_s": 60, "penalty_s": 3},
        },
        "core": core,
        "open": open_asp,
        "rules": rules if rules is not None else {},
        "cards": cards if cards is not None else {},
        "scenes": scenes if scenes is not None else [_scene(0)],
        "debates": debates,
    }


def _culprit_choice(*suspects):
    return "1 { " + "; ".join(f"culprit({person})" for person in ("p3", *suspects)) + " } 1."


def _rule(asp, *, requires=()):
    return {"asp": asp, "common": not requires, "requires": list(requires)}


def _card(asp, label, role="meta"):
    return {"asp": asp, "text": label, "role": role}


def _scene(index, *, reveals=(), exposes=()):
    return {
        "title": f"Examination {index + 1}",
        "before_debate": index,
        "lines": [["p1", "The available exhibits are entered into the record."]],
        "pile": {"room": "study"},
        "reveals": list(reveals),
        "exposes": list(exposes),
    }


def _link(word, atom, *, wins=False, publishes=(), combo=None, agree=None, **extra):
    link = {
        "word": word,
        "line": f"The testimony concerns {word}.",
        "claim": f":- not {atom}.",
        "counter": {"text": "The record contradicts this statement.", "asp": f":- {atom}."},
        "expect": "break" if wins else "block",
        "establishes": list(publishes),
        **extra,
    }
    if combo is not None:
        link["combo"] = combo
    if agree is not None:
        link["agree"] = agree
    return link


def _agreement(*, wins=False, holds=(), combo=None):
    action = {"text": "Confirm this statement.", "expect": "agree" if wins else "block", "holds": list(holds)}
    if combo is not None:
        action["combo"] = combo
    return action


def _debate(*links, speaker="p2", publishes=()):
    return {
        "agenda": "Review the exhibits",
        "speaker": speaker,
        "links": list(links),
        "establishes": list(publishes),
    }


def _followup(person):
    return {
        "prompt": "Whose statement was contradicted?",
        "options": [
            {"label": "The clerk", "correct": True, "person": person},
            {"label": "The reader", "correct": False, "person": "p1"},
        ],
    }


def locked_study() -> CaseData:
    """Transcribe the formal core of The Locked Study from Section 2."""
    return _case(
        "The Locked Study",
        "1 { cause(accident); cause(murder(p2)); cause(murder(p3)) } 1.",
        open_asp="door_locked(study). latch_gap.",
        rules={
            "r_naf": _rule("appears_locked(R) :- door_locked(R), not key_trick_proven(R)."),
            "r_trick": _rule("key_trick_proven(study) :- latch_gap, wire_marks, wire_tool_found.",
                             requires=("latch_gap",)),
            "r_no_acc": _rule(":- key_trick_proven(study), cause(accident)."),
            "r_dust": _rule(":- key_trick_proven(study), no_brass_dust(p2), cause(murder(p2)).",
                            requires=("wire_leaves_dust",)),
        },
        cards={
            "c1": _card("wire_marks.", "Wire marks", "trick"),
            "c2": _card("wire_tool_found.", "Wire tool"),
            "c3": _card("no_brass_dust(p2).", "Brass dust inspection", "negative"),
        },
        scenes=[_scene(0, reveals=("c1", "c2", "c3"),
                       exposes=("door_locked(study)", "latch_gap", "wire_leaves_dust"))],
        debates=[
            _debate(
                _link("sealed", "appears_locked(study)", wins=True, combo={"mode": "joint"},
                      publishes=("key_trick_proven(study).",)),
                _link("quiet", "door_locked(study)"),
            ),
            _debate(
                _link("only_p2", "cause(murder(p2))", wins=True, publishes=(":- cause(murder(p2)).",)),
                _link("locked_still", "door_locked(study)"),
                speaker="p3",
            ),
        ],
    )


def _joint_refutation():
    return _case(
        "The Matched Records",
        _culprit_choice("p2") + " { claim; other_claim }.",
        rules={
            "r_hit": _rule("hit :- x, y. :- claim, hit."),
            "r_closure": _rule("closure :- x, y. :- culprit(p2), closure."),
        },
        cards={"record": _card("x.", "Entry", "trick"), "stamp": _card("y.", "Stamp")},
        scenes=[_scene(0, reveals=("record", "stamp"))],
        debates=[_debate(
            _link("account", "claim", wins=True, combo={"mode": "joint"}, publishes=("closure.",)),
            _link("aside", "other_claim"),
        )],
    )


def _sequence():
    return _case(
        "The Two Records",
        "{ first_claim; later_claim; other_claim }.",
        open_asp="x.",
        rules={"r_records": _rule("first_claim :- x, initial. later_claim :- x, review.")},
        cards={"initial": _card("initial.", "Initial entry"), "review": _card("review.", "Review entry")},
        scenes=[_scene(0, reveals=("initial",), exposes=("x",)), _scene(1, reveals=("review",))],
        debates=[
            _debate(_link("first", "first_claim", agree=_agreement(wins=True)),
                    _link("placeholder", "other_claim", agree=_agreement())),
            _debate(_link("later", "later_claim", agree=_agreement(wins=True)),
                    _link("final_aside", "other_claim", agree=_agreement()), speaker="p4"),
        ],
        suspects=("p2", "p4"),
    )


def _justification_live():
    data = _sequence()
    data["rules"]["r_use"] = _rule("f :- initial. k :- f, x, review.")
    data["debates"][0]["establishes"] = ["f."]
    data["debates"][1]["establishes"] = ["k."]
    return data


def _checkmate_live():
    data = _sequence()
    data["core"] += " " + _culprit_choice("p2", "p4")
    data["rules"]["r_outcome"] = _rule(
        ":- culprit(p2), initial. :- culprit(p4), review. "
        "f :- initial. f :- review. later :- review. :- later, not f."
    )
    data["debates"][0]["establishes"] = [":- culprit(p2).", "f."]
    data["debates"][1]["establishes"] = [":- culprit(p4).", "later."]
    return data


def _collected_checkmate_failure(*, antidote):
    data = _sequence()
    data["core"] += " " + _culprit_choice("p2", "p4")
    data["cards"]["rescue"] = _card("rescue.", "Emergency slip", "context")
    data["scenes"][1]["reveals"].append("rescue")
    if antidote:
        data["rules"]["r_outcome"] = _rule(
            ":- culprit(p2), initial, not rescue. :- culprit(p2), rescue, antidote. :- culprit(p4), review."
        )
        data["cards"]["antidote"] = _card("antidote.", "Uncollected correction", "context")
        data["debates"][0]["establishes"] = [":- culprit(p2), not rescue."]
        data["debates"][1]["establishes"] = [":- culprit(p4)."]
    else:
        data["rules"]["r_outcome"] = _rule(
            ":- culprit(p2), initial. :- culprit(p4), review, not rescue. :- culprit(p3), rescue."
        )
        data["debates"][0]["establishes"] = [":- culprit(p2)."]
        data["debates"][1]["establishes"] = [":- culprit(p4), not rescue."]
    return data


def _perjury():
    return _case(
        "The Challenged Entry",
        _culprit_choice("p2") + " { claim }.",
        open_asp="x. y.",
        rules={"r_perjury": _rule(":- claim, x, y. :- culprit(p2), lied(Who).")},
        scenes=[_scene(0, exposes=("x", "y"))],
        debates=[_debate(_link(
            "entry", "claim", wins=True, publishes=("lied(p2).",),
            zero_evidence=True, zero_evidence_mode="perjury", followup=_followup("p2"),
        ))],
    )


def _unsupported_cardless_case(*, agree):
    if agree:
        action = _link("entry", "claim", agree={
            **_agreement(wins=True), "zero_evidence": True, "zero_evidence_mode": "perjury",
        }, followup=_followup("p2"))
        # Two legal decoy agreements keep the invalid mode separate from E009.
        links = [
            action,
            _link("margin", "other_claim", agree=_agreement()),
            _link("date", "other_claim", agree=_agreement()),
        ]
    else:
        links = [_link("entry", "claim", wins=True, zero_evidence=True, zero_evidence_mode="lemma",
                       followup=_followup("p2"))]
    proof = "claim :- x, y." if agree else ":- claim, x, y."
    return _case(
        "The Unsubmitted Record",
        _culprit_choice("p2") + " { claim; other_claim }.",
        open_asp="x. y.",
        rules={"r_record": _rule(proof + " :- culprit(p2), settled.")},
        scenes=[_scene(0, exposes=("x", "y"))],
        debates=[_debate(*links, publishes=("settled.",))],
    )


def _single_card_elimination(*suspects):
    checks = [
        f":- culprit({person})" + (", not rescue" if person == suspects[0] else "") + "."
        for person in suspects
    ]
    return _case(
        "The Clearance Register",
        _culprit_choice(*suspects) + " { claim; other_claim }.",
        suspects=suspects,
        open_asp="register_ready.",
        rules={
            "r_confirm": _rule("claim :- register_ready, signed."),
            "r_checks": _rule(" ".join(check[:-1] + ", signed." for check in checks)),
        },
        cards={
            "register": _card("signed.", "Signed register", "trick"),
            "note": _card("note.", "Supplemental note", "context"),
        },
        scenes=[_scene(0, reveals=("register", "note"), exposes=("register_ready",))],
        debates=[_debate(
            _link("register", "claim", agree=_agreement(wins=True), publishes=checks),
            _link("margin", "other_claim", agree=_agreement()),
        )],
    )


def _alibi_only_solution():
    data = _joint_refutation()
    data["cards"]["record"]["role"] = "alibi"
    data["cards"]["stamp"]["role"] = "alibi"
    data["cards"]["duplicate"] = _card("y.", "Reference impression")
    data["scenes"][0]["reveals"].append("duplicate")
    return data


def _three_suspect_sweep():
    data = _joint_refutation()
    suspects = ("p2", "p4", "p5")
    data["table"]["participants"].update({person: "citizen" for person in suspects})
    data["core"] = _culprit_choice(*suspects) + " { claim; other_claim }."
    data["cards"]["stamp"]["asp"] = "y. " + " ".join(f":- culprit({person})." for person in suspects)
    data["rules"]["r_closure"]["asp"] = "closure :- x, y. :- closure, not culprit(p3)."
    return data


def _overlap():
    data = _joint_refutation()
    data["rules"]["r_hit"]["asp"] += " support :- x, y."
    winner, decoy = data["debates"][0]["links"]
    winner["agree"] = _agreement(holds=("support",), combo={"mode": "joint"})
    decoy["agree"] = _agreement()
    return data


def _shift():
    return _case(
        "The Fallback Account",
        _culprit_choice("p2"),
        open_asp="gate_ready.",
        rules={
            "r_claim": _rule(
                "claim :- not rejected. rejected :- gate_ready, x. fallback :- x, not y, not z."
            ),
            "r_disclosure": _rule("closure :- x, y. closure :- x, z. :- culprit(p2), closure."),
        },
        cards={
            "first": _card("x.", "Initial correction", "trick"),
            "second": _card("y.", "Supplement A"),
            "alternate": _card("z.", "Supplement B"),
        },
        scenes=[_scene(0, reveals=("first", "second", "alternate"), exposes=("gate_ready",))],
        debates=[_debate(_link("fallback", "claim", wins=True, combo={"mode": "shift", "claim": ":- not fallback."},
                               publishes=("closure.",)))],
    )


def _visible_agree_decoys():
    return _case(
        "The Receipt Check",
        _culprit_choice("p2") + " { recorded; unsigned }.",
        open_asp="ledger_ready. receipt_number.",
        rules={
            "r_recorded": _rule("recorded :- ledger_ready, receipt."),
            "r_closed": _rule("closed :- ledger_ready, receipt, receipt_number. :- culprit(p2), closed."),
        },
        cards={"receipt": _card("receipt.", "Stamped receipt", "trick")},
        scenes=[_scene(0, reveals=("receipt",), exposes=("ledger_ready", "receipt_number"))],
        debates=[_debate(
            _link("receipt", "recorded", agree=_agreement(wins=True), publishes=("closed.",)),
            _link("unsigned", "unsigned", agree=_agreement()),
        )],
    )


def compact_differential() -> CaseData:
    """Two rounds with a joint agreement and a speaker-bound perjury follow-up."""
    return _case(
        "The Clerk's Register",
        _culprit_choice("p2", "p4") + " { confirmed; sworn; other_claim }.",
        suspects=("p2", "p4"),
        open_asp="clerk_present.",
        rules={
            "r_confirm": _rule("confirmed :- seal, entry. verified :- seal, entry. :- verified, culprit(p2)."),
            "r_sworn": _rule(":- sworn, verified, clerk_present. :- culprit(p4), lied(p4)."),
        },
        cards={
            "seal": _card("seal.", "Seal", "trick"),
            "entry": _card("entry.", "Register entry"),
            "memo": _card("memo.", "Margin note", "context"),
        },
        scenes=[_scene(0, reveals=("seal", "entry", "memo"), exposes=("clerk_present",))],
        debates=[
            _debate(
                _link("confirmed", "confirmed", agree=_agreement(wins=True, combo={"mode": "joint"}),
                      publishes=("verified.",)),
                _link("aside", "other_claim", agree=_agreement()),
            ),
            _debate(
                _link("sworn", "sworn", wins=True, publishes=("lied(p4).",), agree=_agreement(),
                      zero_evidence=True, zero_evidence_mode="perjury", followup=_followup("p4")),
                _link("note", "other_claim", agree=_agreement()),
                speaker="p4",
            ),
        ],
    )


def _naf_reversal():
    return _case(
        "The Service Entrance",
        "1 { culprit(p3); h0; h1; h2 } 1.",
        open_asp="door_ready.",
        rules={
            "r_prelude": _rule("check_open :- not board_ready. board_ready :- stamp, pad. :- h0, board_ready."),
            "r_switch": _rule("clean :- door_ready, not switch. switch :- board_ready, service_entry."),
            "r_worlds": _rule(":- h1, switch. :- h2."),
        },
        cards={
            "stamp": _card("stamp.", "Stamp", "trick"),
            "pad": _card("pad.", "Inscription", "trick"),
            "service": _card("service_entry.", "Service log", "negative"),
        },
        scenes=[
            _scene(0, reveals=("stamp", "pad"), exposes=("door_ready",)),
            _scene(1, reveals=("service",)),
        ],
        debates=[
            _debate(_link("open", "check_open", wins=True, combo={"mode": "joint"}, publishes=("board_ready.",))),
            _debate(_link("clean", "clean", wins=True, publishes=("switch.",))),
        ],
    )


def labeled_fixtures() -> list[LabeledFixture]:
    """Return fresh fixture inputs and labels fixed independently of lint output."""
    fixtures = [
        LabeledFixture("locked_study", "locked_study", locked_study(), "regression", True, ()),
    ]

    inconsistent = _joint_refutation()
    inconsistent["cards"]["sealed"] = _card(":- x.", "Uncollected record", "context")
    provable_decoy = _joint_refutation()
    provable_decoy["debates"][0]["links"][1].update(
        claim=":- not claim.", counter={"text": "Duplicate test", "asp": ":- claim."}, combo={"mode": "joint"},
    )
    zero_winner = _joint_refutation()
    zero_winner["debates"][0]["links"] = [_link("aside", "other_claim", followup=_followup("p2"))]
    zero_winner["debates"][0]["establishes"] = ["closure."]
    board_free = locked_study()
    board_free["rules"]["r_dust"]["asp"] = ":- no_brass_dust(p2), cause(murder(p2))."
    dead_fact = _justification_live()
    dead_fact["rules"]["r_use"]["asp"] += " k :- x, review."
    omitted_latch_gap = locked_study()
    omitted_latch_gap["scenes"][0]["exposes"].remove("latch_gap")
    double_hidden = _joint_refutation()
    double_hidden["open"] = "h1. h2."
    double_hidden["rules"]["r_hit"]["asp"] = "hit :- x, y, h1. hit :- x, y, h2. :- claim, hit."
    hidden_publication = _joint_refutation()
    hidden_publication["open"] = "secret."
    hidden_publication["rules"]["r_closure"]["asp"] = "closure :- x, y, secret. :- culprit(p2), closure."
    hidden_final = locked_study()
    hidden_final["open"] += " secret."
    hidden_final["rules"]["r_no_acc"]["asp"] = ":- key_trick_proven(study), cause(accident), secret."
    shallow = _joint_refutation()
    del shallow["rules"]["r_hit"]
    shallow["cards"]["record"]["asp"] = "x. :- claim, y."
    no_contraction = _checkmate_live()
    no_contraction["rules"]["r_outcome"]["asp"] += " :- culprit(p2), review."
    no_contraction["debates"][0]["establishes"].remove(":- culprit(p2).")
    no_contraction["debates"][1]["establishes"].append(":- culprit(p2).")
    missing_question = _perjury()
    del missing_question["debates"][0]["links"][0]["followup"]
    unsat_perjury = _case(
        "The Corrected Entry",
        "1 { culprit(p2); culprit(p3) } 1. recorded.",
        rules={"r_perjury": _rule(":- culprit(p3), not lied(p2). :- culprit(p2), lied(p2).")},
        debates=[_debate(
            _link(
                "entry", "recorded", wins=True, claim=":- recorded.",
                publishes=(":- culprit(p2).",),
                zero_evidence=True, zero_evidence_mode="perjury", followup=_followup("p2"),
            ),
            publishes=("lied(p2).",),
        )],
    )
    single_agree = _sequence()
    del single_agree["debates"][1]["links"][1]["agree"]
    single_agree["debates"][0]["establishes"] = ["initial."]
    single_agree["rules"]["r_records"]["asp"] = "first_claim :- x, initial. later_claim :- initial, review."
    absent_cross_round = _justification_live()
    absent_cross_round["rules"]["r_records"]["asp"] = "first_claim :- x, initial. :- later_claim, f, review."
    absent_cross_round["debates"][1]["links"][0]["expect"] = "break"
    for link in absent_cross_round["debates"][1]["links"]:
        del link["agree"]
    alibi_finale = locked_study()
    alibi_finale["cards"]["c3"]["role"] = "alibi"
    unrelated = _joint_refutation()
    del unrelated["rules"]["r_closure"]
    unrelated["debates"][0]["links"][0]["establishes"] = ["culprit(p3)."]
    unbound = _perjury()
    unbound["debates"][0]["links"][0]["establishes"] = ["lied(unrelated)."]
    restoring_shift = _case(
        "The Restored Account",
        _culprit_choice("p2"),
        open_asp="gate_ready.",
        rules={
            "r_claim": _rule(
                "claim :- not rejected. rejected :- gate_ready, x. claim :- y. fallback :- x, not y."
            ),
            "r_closure": _rule("closure :- x, y. :- culprit(p2), closure."),
        },
        cards={"first": _card("x.", "Initial correction"), "second": _card("y.", "Supplement")},
        scenes=[_scene(0, reveals=("first", "second"), exposes=("gate_ready",))],
        # A shared publication keeps checkmate independent of the rejected shift proof.
        debates=[_debate(
            _link("account", "claim", wins=True, combo={"mode": "shift", "claim": ":- not fallback."},
                  followup=_followup("p2")),
            publishes=("closure.",),
        )],
    )

    fixtures.extend([
        LabeledFixture("inconsistent_case", "E000", inconsistent, "regression", False, ("E000",)),
        LabeledFixture("provable_block_decoy", "E000", provable_decoy, "regression", False, ("E000",)),
        LabeledFixture("disallowed_lemma", "E000", _unsupported_cardless_case(agree=False),
                       "regression", False, ("E000",)),
        LabeledFixture("disallowed_zero_agree", "E000", _unsupported_cardless_case(agree=True),
                       "regression", False, ("E000",)),
        LabeledFixture("zero_winner_round", "E000", zero_winner, "regression", False, ("E000",)),
        LabeledFixture("board_free_r_dust", "E001", board_free, "regression", False, ("E001", "E004")),
        LabeledFixture("dead_fact", "E002", dead_fact, "regression", False, ("E002",)),
        LabeledFixture("justification_liveness", "E002", _justification_live(), "regression", True, ()),
        LabeledFixture("checkmate_consistency_liveness", "E002", _checkmate_live(), "regression", True, ()),
        LabeledFixture("omitted_latch_gap", "E003", omitted_latch_gap, "regression", False, ("E003",)),
        LabeledFixture("double_hidden_premises", "E003", double_hidden, "regression", False, ("E003",)),
        LabeledFixture("hidden_publication_premise", "E003", hidden_publication, "regression", False, ("E003",)),
        LabeledFixture("hidden_final_checkmate_premise", "E003", hidden_final, "regression", False, ("E003",)),
        LabeledFixture("rule_free_refutation", "E004", shallow, "regression", False, ("E004",)),
        LabeledFixture("no_contraction", "E005", no_contraction, "regression", False, ("E005",)),
        LabeledFixture("perjury_unsat_link_contraction", "E005", unsat_perjury, "regression", False, ("E005",)),
        LabeledFixture("collected_rescue", "E006", _collected_checkmate_failure(antidote=False),
                       "regression", False, ("E006",)),
        LabeledFixture("unrevealed_antidote", "E006", _collected_checkmate_failure(antidote=True),
                       "regression", False, ("E006",)),
        LabeledFixture("alibi_only_solution", "E007", _alibi_only_solution(), "regression", False, ("E007",)),
        LabeledFixture("missing_perjury_followup", "E008", missing_question, "regression", False, ("E008",)),
        LabeledFixture("single_agree_button", "E009", single_agree, "regression", False, ("E009",)),
        LabeledFixture("missing_cross_round_agree_decoys", "E009", absent_cross_round, "regression", True, (), ("W001",)),
        LabeledFixture("same_card_dual_overlap", "E010", _overlap(), "regression", False, ("E010",)),
        LabeledFixture("three_suspect_sweep", "E011", _three_suspect_sweep(),
                       "regression", False, ("E011",)),
        LabeledFixture("pure_alibi_finale", "E011", alibi_finale, "regression", False, ("E011",)),
        LabeledFixture("unrelated_culprit_publication", "E012", unrelated, "regression", False, ("E012",)),
        LabeledFixture("unbound_perjury_marker", "E012", unbound, "regression", False, ("E012", "E003")),
        LabeledFixture("shift_claim_restoration", "combo_shift", restoring_shift, "regression", False, ("E000",)),
    ])

    collected_divergence = _single_card_elimination("p2", "p4")
    collected_divergence["cards"]["note"]["asp"] = "rescue."
    shallow_perjury = compact_differential()
    shallow_perjury["rules"]["r_sworn"]["asp"] = ":- sworn, verified. :- culprit(p4), lied(p4)."
    partial_justification = _shift()
    partial_justification["rules"]["r_disclosure"]["asp"] = "closure :- x, y. :- culprit(p2), closure."
    world_swap = _naf_reversal()
    world_swap["rules"]["r_worlds"]["asp"] = ":- h1, switch. :- h2, not switch."
    stripped_publication = _visible_agree_decoys()
    stripped_publication["scenes"][0]["exposes"].remove("receipt_number")

    fixtures.extend([
        LabeledFixture("two_suspect_single_card", "eval_collected", _single_card_elimination("p2", "p4"),
                       "eval_positive", True, ()),
        LabeledFixture("speaker_bound_perjury", "eval_perjury", compact_differential(), "eval_positive", True, ()),
        LabeledFixture("preserving_shift", "eval_shift", _shift(), "eval_positive", True, ()),
        LabeledFixture("exposed_multi_round_naf", "eval_naf", _naf_reversal(), "eval_positive", True, ()),
        LabeledFixture("dual_button_decoys", "eval_visible_pub", _visible_agree_decoys(), "eval_positive", True, ()),
        LabeledFixture("alternate_visible_publication", "eval_visible_pub", stripped_publication,
                       "eval_negative", False, ("E003",), paired_with="dual_button_decoys"),
        LabeledFixture("alternate_shallow_perjury", "eval_perjury", shallow_perjury,
                       "eval_negative", False, ("E004",), paired_with="speaker_bound_perjury"),
        LabeledFixture("alternate_naf_world_swap", "eval_naf", world_swap,
                       "eval_negative", False, ("E005",), paired_with="exposed_multi_round_naf"),
        LabeledFixture("alternate_collected_divergence", "eval_collected", collected_divergence,
                       "eval_negative", False, ("E006",), paired_with="two_suspect_single_card"),
        LabeledFixture("alternate_partial_justification", "eval_shift", partial_justification,
                       "eval_negative", False, ("E012",), paired_with="preserving_shift"),
    ])
    return fixtures
