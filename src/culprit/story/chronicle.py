from collections import defaultdict

from .case import StoryCase


def chronicle_entries(case: StoryCase, *, phase: str, seen_scenes: set[int],
                      cards: list[str], solved_debates: set[int]) -> list[dict]:
    if case.chronicle:
        entries = []
        for entry in case.chronicle:
            gates = []
            if entry.after_scene is not None:
                gates.append(entry.after_scene in seen_scenes)
            if entry.after_card is not None:
                gates.append(entry.after_card in cards)
            if entry.after_debate is not None:
                gates.append(entry.after_debate in solved_debates)
            unlocked = all(gates) if gates else phase != "table"
            if unlocked:
                entries.append(entry.model_dump(include={"time", "place", "summary", "source"}))
        return entries

    by_debate = defaultdict(list)
    for index, scene in enumerate(case.scenes):
        if index in seen_scenes and scene.pile is None:
            by_debate[scene.before_debate].append({
                "time": scene.time_label, "place": scene.place, "summary": scene.title, "source": "scene",
            })
    entries = []
    for index, debate in enumerate(case.debates):
        entries.extend(by_debate[index])
        if index in solved_debates and debate.opens:
            entries.append({"time": "재판", "summary": debate.opens, "source": "debate"})
    return entries
