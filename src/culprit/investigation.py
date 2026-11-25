from dataclasses import dataclass


@dataclass(frozen=True)
class Pile:
    id: str
    kind: str
    cards: tuple[str, ...]


class Investigation:
    def __init__(self, piles: list[Pile], *, ordered: bool = False):
        self.piles = {pile.id: pile for pile in piles}
        self.ordered = ordered
        self.flipped: set[str] = set()

    def remaining(self) -> list[str]:
        return [pile for pile in self.piles if pile not in self.flipped]

    def refusal(self, pile: str) -> str | None:
        if pile not in self.piles:
            return "unknown_pile"
        if pile in self.flipped:
            return "already_flipped"
        if self.ordered and pile != self.remaining()[0]:
            return "out_of_order"
        return None

    def flip(self, pile: str) -> tuple[str, ...]:
        if reason := self.refusal(pile):
            raise ValueError(reason)
        self.flipped.add(pile)
        return self.piles[pile].cards

    def snapshot(self) -> list[dict]:
        return [{"id": pile.id, "kind": pile.kind, "flipped": pile.id in self.flipped,
                 "cards": list(pile.cards) if pile.id in self.flipped else []}
                for pile in self.piles.values()]
