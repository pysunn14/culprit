"""Verification report shared by case and narration checks."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Issue:
    check: str  # stable check name, e.g. "refutation"; fed back to the dialogue writer verbatim
    message: str
    refs: tuple[str, ...] = ()
    world: dict[str, object] | None = None


@dataclass
class Report:
    issues: list[Issue] = field(default_factory=list)
    metrics: dict[str, object] = field(default_factory=dict)  # counts, and per step how deep it is

    @property
    def ok(self) -> bool:
        return not self.issues

    def add(self, check: str, message: str, *refs: str, world: dict[str, object] | None = None) -> None:
        self.issues.append(Issue(check, message, tuple(refs), world))

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "issues": [
                {"check": i.check, "message": i.message, "refs": list(i.refs),
                 **({"world": i.world} if i.world is not None else {})}
                for i in self.issues
            ],
            "metrics": self.metrics,
        }
