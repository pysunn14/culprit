"""Reusable ASP Negation-as-Failure (NAF) default rule templates for non-monotonic reversals."""

from __future__ import annotations

from collections.abc import Iterable


def default_rule(head: str, conditions: Iterable[str], exceptions: Iterable[str]) -> str:
    """Build an ASP default rule: `head :- <conditions>, not <exception_1>, ... .`"""
    body = [*(c.strip().rstrip(".") for c in conditions if c.strip()),
            *(f"not {e.strip().rstrip('.')}" for e in exceptions if e.strip())]
    if not body:
        raise ValueError("a NAF default rule requires at least one condition or exception")
    return f"{head.strip().rstrip('.')} :- {', '.join(body)}."


def locked_room_default(
    room_var: str = "R",
    *,
    exceptions: Iterable[str] = ("hidden_passage_usable(R)", "key_trick_proven(R)"),
) -> str:
    """Default locked-room premise retracted once a secret passage or lock trick is established."""
    return default_rule(f"locked_room({room_var})", [f"door_locked({room_var})"], exceptions)


def alibi_default(
    person_var: str = "P",
    slot_var: str = "T",
    *,
    exceptions: Iterable[str] = ("alibi_faked(P,T)", "clock_tampered(T)", "decoy_signal_proven(T)"),
) -> str:
    """Default alibi validity retracted when time tampering, decoy signals, or forgery are proven."""
    return default_rule(
        f"alibi_valid({person_var},{slot_var})",
        [f"alibi_claimed({person_var},{slot_var})"],
        exceptions,
    )


def genre_disguise_default(
    label: str,
    trigger: str,
    *,
    exceptions: Iterable[str],
) -> str:
    """Default staged-genre assumption (e.g. external intrusion, accident, suicide) retracted by proof."""
    return default_rule(label, [trigger], exceptions)


NAF_TEMPLATES: dict[str, str] = {
    "locked_room": locked_room_default(),
    "alibi_valid": alibi_default(),
    "appears_external": genre_disguise_default(
        "appears_external",
        "forced_entry_staged",
        exceptions=("negative_evidence_proven", "staging_exposed"),
    ),
    "appears_accident": genre_disguise_default(
        "appears_accident",
        "accident_staged",
        exceptions=("weapon_mismatch_proven", "staging_exposed"),
    ),
    "appears_suicide": genre_disguise_default(
        "appears_suicide",
        "suicide_staged",
        exceptions=("defense_wound_proven", "staging_exposed"),
    ),
}
