"""Static analyzer (Linter / SLO checks) for formal story cases."""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from typing import Any

from .case import StoryCase
from .judge import is_consistent as _satisfiable
from .lint_input import (
    LintError,
    _FactSpec,
    _card_availability,
    _card_reference_errors,
    _classify_asp_statements,
    _extract_naf_head_predicates,
    _fact_predicate,
    _normalize,
    _split_asp_statements,
    _uses_rfc002,
)
# Phase 4 case generation also uses these low-level lint helpers.
from .lint_input import _detect_guilty_atom as _detect_guilty_atom
from .lint_input import _normalize_atom as _normalize_atom
from .lint_proofs import (
    _Proof,
    _action_is_shallow,
    _action_targets,
    _find_proofs,
    _single_card_refute_errors,
    _visibility_errors,
    _visible_context,
    _visible_facts,
)
from .lint_publications import (
    _parse_publication,
    _perjury_marker,
    _publication_errors,
    _zero_evidence_visibility_errors,
)
from .lint_worlds import (
    _BULK_SWEEP_SIZE,
    _ContractionCheck,
    _FactPath,
    _SweepCheck,
    _VisibleCheckmateCheck,
    _checkmate_error,
    _contraction_error,
    _core_signatures,
    _perjury_contraction_error,
    _supports_visible_checkmate,
    _supports_world_elimination,
    _surviving_suspects,
    _visible_checkmate_errors,
)
from .lint_worlds import _escape_worlds as _escape_worlds


def lint_story_slo(
    case: StoryCase | Mapping[str, Any],
    *,
    allow_intro_silver_bullet: bool = False,
    player_id: str | None = None,
    speaker_ids: Mapping[str, str] | None = None,
) -> list[LintError]:
    """Check the authored proof paths, their premises, and the escape worlds."""
    core, open_text, rules, cards, debates, scenes, guilty_atom, card_exposes, input_errors = _normalize(
        case, speaker_ids=speaker_ids,
    )
    player = player_id or (case.player if isinstance(case, StoryCase) else case.get("player"))
    core_open = [core, open_text]
    rule_asps = [rule.asp for rule in rules]
    base_rules = [*core_open, *rule_asps]
    if not isinstance(case, StoryCase):
        input_errors.extend(_card_reference_errors(case))
    errors = list(input_errors)
    verdict_errors: list[LintError] = []
    publication_visibility_errors: list[LintError] = []

    uses_rfc002 = _uses_rfc002(debates)
    all_round_facts = [fact for debate in debates for fact in debate.establishes]
    link_facts = {
        (debate_index, link.word): tuple(
            _FactSpec(
                f"debates[{debate_index}].{link.word}.establishes[{fact_index}]", asp,
                debate_index < len(debates) - 1,
            )
            for fact_index, asp in enumerate(link.establishes)
        )
        for debate_index, debate in enumerate(debates) for link in debate.links
    }
    all_link_facts = [fact for facts in link_facts.values() for fact in facts]
    publications = {fact: _parse_publication(fact) for fact in (*all_round_facts, *all_link_facts)}
    # Unsupported syntax stays available for E012, but never enters a solver
    # program where it could change grounding or abort the remaining checks.
    publishable = {fact for fact, pub in publications.items() if not pub.invalid}
    all_card_asps = [card.asp for card in cards.values()]
    full_case = [
        *base_rules, *all_card_asps,
        *(fact.asp for fact in (*all_round_facts, *all_link_facts) if fact in publishable),
    ]
    inconsistent_case = LintError("E000", "case", "사건 전체(규칙·카드·establishes)가 모순입니다.")
    legacy_case_consistent = uses_rfc002 or _satisfiable(full_case)

    # Defaults may be defeated later. Hard assertions on the board cannot.
    naf_heads = _extract_naf_head_predicates(rules)
    for fact in publications:
        for stmt in _split_asp_statements(fact.asp):
            pred = _fact_predicate(stmt)
            if pred and pred in naf_heads:
                errors.append(
                    LintError(
                        "E000", fact.location,
                        f"NAF 하드 팩트 오염 금지: 기본값 규칙 결론({pred})을 establishes에 직접 넣지 마세요.",
                    )
                )

    round_has_agree_win = [
        any(link.agree is not None and link.agree.wins for link in debate.links) for debate in debates
    ]
    non_agree_rounds = [debate for debate, agree_win in zip(debates, round_has_agree_win) if not agree_win]
    if any(round_has_agree_win) and non_agree_rounds and not any(
        link.agree is not None for debate in non_agree_rounds for link in debate.links
    ):
        errors.append(
            LintError(
                "W001", "case", "동의가 정답이 아닌 라운드에도 반박/동의 선택지가 필요합니다.", "WARN",
            )
        )

    open_statements = _classify_asp_statements(open_text, parse=uses_rfc002)
    open_facts = [stmt for stmt, fact in open_statements if fact]
    core_open_rules = [core, "\n".join(stmt for stmt, fact in open_statements if not fact)]
    projection = _core_signatures(core, guilty_atom) if uses_rfc002 and guilty_atom is not None else None
    card_rounds = _card_availability(cards, scenes if uses_rfc002 else None, debate_count=len(debates))
    final_held = {name: card for name, card in cards.items() if card_rounds[name] < len(debates)}
    collected_cards = [card.asp for card in final_held.values()]
    paths: list[_FactPath] = [()]
    used_facts: set[_FactSpec] = set()
    staged_facts: dict[_FactSpec, int] = {}
    contractions: dict[_ContractionCheck, str] = {}
    card_checks: list[_SweepCheck] = []
    final_proofs: list[_Proof] = []

    for debate_index, debate in enumerate(debates):
        round_location = f"debates[{debate_index}]"
        if not any(
            action is not None and action.wins
            for link in debate.links for action in (link.refute, link.agree)
        ):
            error = LintError("E000", round_location, "토론 라운드에 선언된 정답 행동이 최소 하나 필요합니다.")
            input_errors.append(error)
            errors.append(error)
        if sum(link.agree is not None for link in debate.links) == 1:
            errors.append(LintError("E009", round_location, "반박/동의 선택지가 한 단어에만 있습니다."))
        held = {name: card.asp for name, card in cards.items() if card_rounds[name] <= debate_index}
        next_paths = []
        for path in paths:
            proven = [fact.asp for fact in path]
            context = [*base_rules, *proven]
            visible = _visible_facts(debate_index, scenes, cards, proven, card_exposes, parse=uses_rfc002)
            visible_context = (
                _visible_context(core, open_statements, rules, proven, visible) if visible is not None else None
            )
            survivors = _surviving_suspects(context, player) if guilty_atom is not None else set()
            card_eliminations: dict[str, set[str]] = {}
            winners: list[_FactPath] = []
            for link in debate.links:
                location = f"{round_location}.{link.word}"
                facts = link_facts[debate_index, link.word]
                proposed = tuple(publications[fact] for fact in (*facts, *debate.establishes))
                evidence_by_action: list[set[frozenset[str]]] = []
                for action in (link.refute, link.agree):
                    if action is None:
                        continue
                    agree = action is link.agree
                    action_location = f"{location}.agree" if agree else location
                    can_finish = not action.zero_evidence or link.followup or debate.followup
                    if action.wins and not can_finish:
                        errors.append(
                            LintError("E008", action_location, "증거 없는 정답에 후속 질문(followup)이 없습니다.")
                        )
                    try:
                        target, shift = _action_targets(link, action, full_case, agree=agree)
                    except ValueError as exc:
                        errors.append(LintError("E000", action_location, str(exc)))
                        continue
                    proofs, inconsistent = _find_proofs(context, held, action, target, shift)
                    evidence_by_action.append({frozenset(proof.cards) for proof in proofs})
                    if inconsistent and action.wins:
                        errors.append(
                            LintError("E010", action_location, "정답의 증명 문맥이 증거 제출 전후에 모순됩니다.")
                        )
                    if not action.wins:
                        if proofs:
                            verdict_errors.append(LintError(
                                "E000", action_location,
                                "대사 판정과 증명이 일치하지 않습니다. 오답으로 설정됐지만 증명이 성립합니다.",
                            ))
                        continue
                    marker = _perjury_marker(proposed, link.speaker_id, perjury=action.zero_evidence)
                    if not proofs:
                        if visible is not None and action.zero_evidence and not inconsistent:
                            errors.extend(_zero_evidence_visibility_errors(
                                action_location, proposed, context, visible, marker,
                            ))
                        if not uses_rfc002:
                            if not _satisfiable([*context, target]):
                                message = "카드 제출 전 이미 칠판(proven)과 모순됩니다."
                            elif action.combo is not None:
                                message = f"2단 콤보({action.combo.mode})를 완성하는 카드 쌍이 없습니다."
                            else:
                                message = "칠판(proven)과 어떤 카드를 결합해도 주장이 깨지지 않습니다."
                        elif not action.zero_evidence and not _satisfiable([*context, target]):
                            message = "카드 제출 전 이미 칠판(proven)에서 해당 판정이 성립합니다."
                        else:
                            message = "칠판(proven)과 사용 가능한 증거로 지정된 정답을 증명할 수 없습니다."
                        errors.append(LintError("E000", action_location, message))
                        continue

                    justified: list[tuple[_Proof, list[str]]] = []
                    if proposed:
                        for proof in proofs:
                            submitted = [held[name] for name in proof.cards]
                            failures = _publication_errors(proposed, [*context, *submitted], proof.cards, marker)
                            errors.extend(failures)
                            if not failures:
                                justified.append((proof, submitted))
                            if visible_context is not None:
                                publication_visibility_errors.extend(
                                    LintError(
                                        "E003", error.location,
                                        "미선언 전제(UNDEFINED_PREMISE): 공개 전제와 제출 카드만으로 "
                                        f"공개 내용을 정당화할 수 없습니다. {error.message}",
                                    )
                                    for error in _publication_errors(
                                        proposed, [*visible_context.program, *submitted], proof.cards, marker,
                                    )
                                )
                    if guilty_atom is not None and debate_index == len(debates) - 1 and can_finish:
                        final_proofs.extend(proofs)
                    if guilty_atom is not None:
                        for name in dict.fromkeys(name for proof in proofs for name in proof.cards):
                            if name not in card_eliminations:
                                card_eliminations[name] = (
                                    survivors - _surviving_suspects([*context, held[name]], player)
                                    if len(survivors) >= _BULK_SWEEP_SIZE else set()
                                )
                            removed = card_eliminations[name]
                            if len(removed) >= _BULK_SWEEP_SIZE:
                                errors.append(LintError(
                                    "E011", action_location,
                                    f"용의자 일괄 소거(BULK_ALIBI_SWEEP): 카드 {name!r} 한 장이 "
                                    f"용의자 {len(removed)}명을 제외합니다({', '.join(sorted(removed))}).",
                                ))

                    single_refute = not agree and not action.zero_evidence and action.combo is None
                    intro_exempt = single_refute and allow_intro_silver_bullet and debate_index == 0
                    if single_refute and not intro_exempt:
                        errors.extend(_single_card_refute_errors(proofs, held, base_rules, action_location))
                    if any(
                        _action_is_shallow(
                            proof, held, core_open_rules, rule_asps, open_facts, proven, intro_exempt=intro_exempt,
                        )
                        for proof in proofs
                    ):
                        errors.append(
                            LintError(
                                "E004", action_location,
                                "얕은 도출(SHALLOW_DERIVATION): 독립 사실 2개와 사건 규칙이 필요합니다.",
                            )
                        )

                    if visible_context is not None:
                        errors.extend(
                            _visibility_errors(
                                action_location, proofs, held, core, open_statements, rules, proven, visible_context,
                                exact=uses_rfc002,
                            )
                        )
                    for fact in path:
                        if not fact.needs_use or fact in used_facts:
                            continue
                        ablated = [*base_rules, *(entry.asp for entry in path if entry != fact)]
                        if any(not proof.holds(ablated, held, exact=uses_rfc002) for proof in proofs) or any(
                            _publication_errors(proposed, [*ablated, *submitted], proof.cards, marker)
                            for proof, submitted in justified
                        ):
                            used_facts.add(fact)

                    winners.append(facts)
                    if action.zero_evidence and guilty_atom is None:
                        errors.append(
                            LintError("E005", action_location, "탈출 가설을 판정할 진범을 식별할 수 없습니다.")
                        )
                    # E012 requires publications to be entailed except for the
                    # courtroom's new perjury fact. An entailed conclusion alone
                    # cannot contract the escape worlds within the same context.
                    if action.zero_evidence and guilty_atom is not None:
                        link_added = tuple(fact for fact in facts if fact in publishable)
                        error = _perjury_contraction_error(
                            base_rules, proven, [fact.asp for fact in link_added], guilty_atom, action_location,
                            projection=projection,
                        )
                        if error:
                            errors.append(error)
                        else:
                            contractions[path, link_added] = action_location

                if len(evidence_by_action) == 2 and evidence_by_action[0] & evidence_by_action[1]:
                    errors.append(LintError("E010", location, "같은 증거로 반박과 동의가 모두 성립합니다."))

            non_sweeping_cards = tuple(
                held[name] for name, removed in card_eliminations.items() if len(removed) < _BULK_SWEEP_SIZE
            )
            if path and non_sweeping_cards:
                card_checks.append((path, survivors, non_sweeping_cards))

            # Only the solved link publishes its facts. An invalid round still
            # contributes its shared facts so later rounds can be diagnosed.
            for facts in dict.fromkeys(winners or [()]):
                added = tuple(fact for fact in (*facts, *debate.establishes) if fact in publishable)
                staged_facts.update(dict.fromkeys(added, debate_index))
                next_paths.append((*path, *added))
                consistent = not added or _satisfiable([*context, *(fact.asp for fact in added)])
                if not consistent:
                    errors.append(
                        LintError("E000", f"{round_location}.establishes", "누적된 칠판(proven)이 규칙과 모순됩니다.")
                    )
                if debate_index < len(debates) - 1 and not added:
                    errors.append(
                        LintError(
                            "E002", round_location, "미사용 확정 사실(DEAD_FACT): 비최종 라운드에 establishes가 비어 있습니다.",
                        )
                    )
                if guilty_atom is not None:
                    error = _contraction_error(
                        base_rules, proven, [fact.asp for fact in added], guilty_atom,
                        round_location, projection=projection,
                    )
                    if error:
                        errors.append(error)
                    elif consistent:
                        contractions[path, added] = round_location
        paths = list(dict.fromkeys(next_paths))

    if final_proofs and all(
        proof.cards and all(cards[name].role == "alibi" for name in proof.cards)
        for proof in final_proofs
    ):
        errors.append(LintError(
            "E011", f"debates[{len(debates) - 1}]",
            "용의자 일괄 소거(BULK_ALIBI_SWEEP): 최종 토론의 모든 정답이 알리바이 카드만 사용합니다.",
        ))

    # Every path that can finish the case must eliminate the remaining escape worlds.
    checkmate_paths: list[_FactPath] = []
    checkmate_errors: list[LintError] = []
    visible_checkmate_paths: list[_VisibleCheckmateCheck] = []
    visible_checkmate = partial(
        _visible_checkmate_errors, core, open_statements if uses_rfc002 else open_text,
        rules, scenes, final_held, card_exposes, len(debates) - 1,
    )
    if guilty_atom is not None:
        for path in paths:
            final_proven = [fact.asp for fact in path]
            board_error = _checkmate_error([*base_rules, *final_proven], guilty_atom)
            card_error = _checkmate_error(
                [*base_rules, *collected_cards, *final_proven], guilty_atom, with_cards=True,
            )
            if board_error or card_error:
                checkmate_errors.extend(error for error in (board_error, card_error) if error is not None)
            else:
                checkmate_paths.append(path)

            visible_errors = visible_checkmate(path, guilty_atom) if debates else None
            if visible_errors is not None:
                visible_board_error, visible_card_error = visible_errors
                passed = (visible_board_error is None, visible_card_error is None)
                if any(passed):
                    visible_checkmate_paths.append((path, passed))
                for authoritative_error, visible_error in zip((board_error, card_error), visible_errors, strict=True):
                    if authoritative_error is None and visible_error is not None:
                        checkmate_errors.append(visible_error)

    if not legacy_case_consistent:
        return list(dict.fromkeys([
            inconsistent_case, *input_errors, *verdict_errors, *publication_visibility_errors, *checkmate_errors,
            *(error for error in errors if error.code in {"E010", "E012"}),
        ]))

    for fact, debate_index in staged_facts.items():
        if not fact.needs_use or fact in used_facts:
            continue
        non_final = debate_index < len(debates) - 1
        if non_final and guilty_atom is not None and (
            _supports_world_elimination(
                fact, base_rules, collected_cards, guilty_atom, player, projection,
                checkmate_paths, contractions, card_checks,
            )
            or _supports_visible_checkmate(fact, guilty_atom, visible_checkmate_paths, visible_checkmate)
        ):
            continue
        purpose = "이후 라운드 증명" if uses_rfc002 else "이후 라운드 모순 증명"
        if non_final and guilty_atom is not None:
            purpose += ", 탈출 세계 축소 또는 용의자 좁히기"
        errors.append(
            LintError(
                "E002", fact.location,
                f"미사용 확정 사실(DEAD_FACT): {fact.asp!r}가 {purpose}에 기여하지 않습니다.",
            )
        )

    if uses_rfc002 and any(
        not _satisfiable([*base_rules, *all_card_asps, *(fact.asp for fact in path)])
        for path in paths
    ):
        errors.insert(0, inconsistent_case)
    errors.extend(checkmate_errors)
    errors.extend(verdict_errors)
    errors.extend(publication_visibility_errors)

    # E007 (SIMPLE_ELIMINATION): culprit must not be forced by alibi/location cards alone without trick/meta/negative evidence.
    if guilty_atom is not None:
        tagged = [spec for spec in cards.values() if spec.role is not None]
        if tagged:
            alibi_asps = [spec.asp for spec in cards.values() if spec.role == "alibi"]
            non_trick_asps = [
                spec.asp for spec in cards.values() if spec.role not in {"trick", "meta", "negative"}
            ]
            if alibi_asps and not _satisfiable([*base_rules, *alibi_asps, f":- {guilty_atom}."]):
                errors.append(
                    LintError(
                        "E007",
                        "case",
                        "단순 알리바이 소거(SIMPLE_ELIMINATION): 트릭·메타·부재 증거 없이 알리바이 카드만으로 진범이 확정됩니다.",
                    )
                )
            elif not _satisfiable([*base_rules, *non_trick_asps, f":- {guilty_atom}."]):
                errors.append(
                    LintError(
                        "E007",
                        "case",
                        "단순 알리바이 소거(SIMPLE_ELIMINATION): trick/meta/negative 증거를 모두 빼도 진범이 확정됩니다.",
                    )
                )

    return list(dict.fromkeys(errors))
