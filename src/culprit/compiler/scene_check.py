"""장면과 사건 본체를 검사한다. 장면과 줄 인덱스는 0부터 센다."""

import json
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from itertools import product
from pathlib import Path

from .case_v2_checks import card_titles
from .skeleton import (
    HERE,
    build_skeleton,
    card_ref,
    input_parser,
    load_cast,
    load_pack_metadata,
    load_shape,
    normalize_card_ref,
    normalize_reveals,
    pack_person_names,
    read_json,
    read_roles,
    seated_names,
)

TIME_24H_RE = re.compile(r"(?<!\d)(1[3-9]|2[0-4])\s*시")
SENTENCE_SPLIT_RE = re.compile(r"[.!?]+")
REPORTED_PAST = r"(?:었|았|했|없|있)대(?:요)?(?!\w)"
TESTIMONY_HEARSAY_RE = re.compile(rf"다고\s*(?:해요|하네요|하더라|해|합니다)(?!\w)|{REPORTED_PAST}")
SELF_TESTIMONY_HEARSAY_RE = re.compile(rf"다고\s*(?:해요|하네요)(?!\w)|{REPORTED_PAST}|봤는지\s*궁금|뭐래\s*\?|어땠대")
POLITE_REPORT_EXCEPTIONS = {"감사합니다", "죄송합니다", "실례합니다"}


@dataclass(frozen=True)
class Finding:
    rule: str
    scene: int | None
    line: int | None
    message: str
    skipped: bool = False

    def __str__(self):
        status = "확인 안 함" if self.skipped else "실패"
        scene = "-" if self.scene is None else self.scene
        line = "-" if self.line is None else self.line
        return f"{status} [{self.rule}] 장면 {scene} 줄 {line} | {self.message}"


def changed_keys(case, base):
    def value_changed(key):
        if key not in case or key not in base:
            return True
        if key == "cards" and list(case[key]) != list(base[key]):
            return True
        return json.dumps(case[key], sort_keys=True) != json.dumps(base[key], sort_keys=True)

    return sorted(key for key in (case.keys() | base.keys()) - {"scenes"} if value_changed(key))


def logic_problem(case_path):
    try:
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "culprit.compiler.check_c2", str(case_path)],
            capture_output=True, encoding="utf-8", check=False,
        )
    except OSError as error:
        return f"check_c2.py 실행 오류 {error}"
    lines = result.stdout.strip().splitlines()
    if result.returncode == 0 and lines and re.search(r"(?:^|, )실패 0$", lines[-1]):
        return None
    errors = [line for line in lines if line.startswith("FAIL ")]
    details = result.stderr.strip().splitlines() or errors or lines or ["출력 없음"]
    return f"check_c2.py 종료 코드 {result.returncode}, {details[-1]}"


def play_order(case, findings):
    playable = []
    for index, scene in enumerate(case["scenes"]):
        debate = scene["before_debate"]
        if type(debate) is not int or not 0 <= debate < len(case["debates"]):
            findings.append(Finding("장면 위치", index, None, f"재생할 수 없는 before_debate {debate!r}"))
        else:
            playable.append((index, scene))
    return sorted(playable, key=lambda item: item[1]["before_debate"])


def has_host_report_ending(text):
    for chunk in SENTENCE_SPLIT_RE.split(text):
        sentence = chunk.strip()
        if sentence.endswith("니다") and sentence not in POLITE_REPORT_EXCEPTIONS:
            return True
    return False


def check_table_opening(text, speaker, shape):
    # 반복되는 입장 인사와 자기소개를 잡는다. 별명이나 간접적으로 소개하는 말은 놓칠 수 있다.
    if any(re.search(pattern, text) for pattern in shape["table_greeting_patterns"]):
        yield "테이블 인사", "환영 단계에서 마친 인사를 시나리오 카드에서 반복함"
    named = rf"(?<!\w){re.escape(speaker)}(?:이야|야|이에요|예요|입니다)(?=$|[.!~])"
    if (speaker and re.search(named, text)
            or any(re.search(pattern, text) for pattern in shape["table_self_intro_patterns"])):
        yield "테이블 자기소개", "시나리오 카드에서 화자가 자신을 다시 소개함"


def excluded_guest_count(shape, participants):
    # 진행자가 손님 전체를 자신 밖의 집단처럼 세는 표현을 잡는다. 생략된 수나 실제 부분집단은 구별하지 못한다.
    count = participants - 1
    if count < 1:
        return None
    native_numbers = shape["native_guest_numbers"]
    native = native_numbers[count] if count < len(native_numbers) else []
    number = "|".join([str(count), *native])
    forms = [rf"손님\s*(?:{number})(?:\s*(?:분|사람|명))?", rf"(?:{number})\s*(?:사람|명)"]
    # 숫자로 쓴 ‘분’은 시각이나 대기 시간에도 쓰인다.
    if native:
        forms.append(rf"(?:{'|'.join(native)})\s*분")
    end = r"(?=(?:이랑|에서|한테|에게|이서|은|는|이|가|을|를|의|과|와|도|만)?(?:$|[\s.,!?~]))"
    return re.compile(rf"(?<!\w)(?:{'|'.join(forms)}){end}")


def check_dialogue(index, lines, at_table, shape, counts, findings, host, guest_count):
    previous = None
    run = 0
    for line, pair in enumerate(lines):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not all(isinstance(x, str) for x in pair):
            findings.append(Finding("대사 형식", index, line, "대사는 [화자, 내용]이어야 함"))
            previous = None
            continue
        speaker, text = pair
        counts[speaker] += 1
        run = run + 1 if speaker == previous else 1
        previous = speaker
        if speaker == "":
            findings.append(Finding("서술자", index, line, "화자가 비어 있음"))
        if run > shape["max_consecutive_lines"]:
            findings.append(Finding("연속 발언", index, line, f"{speaker!r}의 발언이 {run}줄 연속됨"))
        if at_table:
            for rule, message in check_table_opening(text, speaker, shape):
                findings.append(Finding(rule, index, line, message))
        else:
            words = [word for word in shape["meta_words"] if word in text]
            if words:
                findings.append(Finding("극중 메타", index, line, ", ".join(words)))
        if host and speaker == host:
            if has_host_report_ending(text):
                findings.append(Finding("진행자 말투", index, line, "진행자 대사가 보고체(~니다) 지문 말투로 끝남"))
            if guest_count and guest_count.search(text):
                findings.append(Finding("진행자 손님 수", index, line, "진행자가 참가자 수보다 한 명 적게 손님을 셈"))
        if TIME_24H_RE.search(text):
            findings.append(Finding("시각 표기", index, line, "24시간 시각 표기 대신 입말 시각으로 써야 함"))


def valid_refs(scene, index, findings):
    if "line_refs" not in scene:
        return None
    refs = scene["line_refs"]
    if not (isinstance(refs, list) and len(refs) == len(scene["lines"]) and all(
        isinstance(row, list) and all(isinstance(ref, str) for ref in row) for row in refs
    )):
        findings.append(Finding("참조 형식", index, None, "line_refs는 대사마다 참조 ID 목록을 하나씩 가져야 함"))
        return None
    return refs


def valid_roles(scene, index, shape, findings):
    if "line_roles" not in scene:
        return None
    roles = scene["line_roles"]
    allowed = set(shape.get("turn_roles", ()))
    if not (isinstance(roles, list) and len(roles) == len(scene["lines"]) and all(
        isinstance(role, str) and (not allowed or role in allowed) for role in roles
    )):
        findings.append(Finding("기능 형식", index, None, "line_roles는 대사마다 허용된 기능 태그를 하나씩 가져야 함"))
        return None
    return roles


def check_shock(index, parts, refs, stated, earlier_unannotated, findings):
    ranges = [range(low, high + 1) for low, high in (part["lines"] for part in parts)]
    layouts = [lengths for lengths in product(*ranges) if sum(lengths) == len(refs)]
    if not layouts:
        findings.append(Finding("발견 충격", index, None, "대사 수가 발견 장면 구획의 범위를 벗어남"))
        return

    new_by_line = []
    seen = stated.copy()
    for row in refs:
        new_by_line.append(set(row) - seen)
        seen.update(row)

    # 구획 경계가 저장되지 않으므로 허용된 분할 중 하나라도 성립하면 된다.
    violations = []
    for lengths in layouts:
        start = 0
        bad_lines = set()
        for part, length in zip(parts, lengths):
            end = start + length
            if not part["allow_new_facts"]:
                bad_lines.update(line for line in range(start, end) if new_by_line[line])
            start = end
        if not bad_lines:
            return
        violations.append(bad_lines)

    if earlier_unannotated:
        findings.append(Finding("발견 충격", index, None, "앞 장면에 line_refs가 없어 첫 언급인지 확인할 수 없음", True))
        return
    always_bad = set.intersection(*violations)
    line = min(always_bad) if always_bad else None
    findings.append(Finding("발견 충격", index, line, "모든 허용 구획 분할에서 충격 구간에 새 참조가 있음"))


def check_discovery_beats(index, lines, shape, findings):
    lead = shape.get("discovery_no_death_lines", 0)
    death_words = shape.get("death_words", [])
    if not death_words:
        return
    for line, pair in enumerate(lines[:lead]):
        if not (isinstance(pair, (list, tuple)) and len(pair) == 2 and isinstance(pair[1], str)):
            continue
        hits = [word for word in death_words if word in pair[1]]
        if hits:
            findings.append(
                Finding("발견 접근", index, line, f"발견 장면 앞 {lead}줄 안에 죽음 표현({', '.join(hits)})이 나옴")
            )
    confirmed = any(
        isinstance(pair, (list, tuple)) and len(pair) == 2 and isinstance(pair[1], str)
        and any(word in pair[1] for word in death_words)
        for pair in lines[lead:]
    )
    if not confirmed:
        findings.append(
            Finding("발견 확인", index, None, f"발견 장면 {lead}줄 이후에 사망 확인 표현이 한 번도 나오지 않음")
        )


def check_presence(index, lines, slot, findings):
    present = set(slot.get("present") or ())
    if not present:
        return
    for line, pair in enumerate(lines):
        if isinstance(pair, (list, tuple)) and len(pair) == 2 and isinstance(pair[0], str):
            speaker = pair[0]
            if speaker and speaker not in present:
                findings.append(
                    Finding("장면 참석자", index, line, f"{speaker!r}은 이 장면 참석자({', '.join(slot['present'])})에 없음")
                )


def check_testimony(index, scene, refs, present, record_speakers, titles, findings):
    dialogue = [
        (line, pair[0], pair[1], refs[line] if refs is not None else None)
        for line, pair in enumerate(scene["lines"])
        if isinstance(pair, (list, tuple)) and len(pair) == 2 and all(isinstance(x, str) for x in pair)
    ]
    for key in dict.fromkeys(scene["reveals"]):
        witness = record_speakers.get(key)
        if not witness or witness not in present:
            continue
        title = titles[key]
        ref = card_ref(key)
        stated = any(speaker == witness and (row is None or ref in row) for _, speaker, _, row in dialogue)
        for line, speaker, text, row in dialogue:
            references_card = row is None or ref in row
            if speaker == witness:
                # 직접 진술이 없으면 참조 없는 질문도 자기 진술을 되묻는지 검사한다.
                if (references_card or (not stated and not row)) and SELF_TESTIMONY_HEARSAY_RE.search(text):
                    findings.append(Finding("진술 화자", index, line,
                                            f"{witness} 본인의 {title!r}을 제3자의 진술처럼 말함"))
            elif references_card and TESTIMONY_HEARSAY_RE.search(text):
                findings.append(Finding("진술 전언", index, line,
                                        f"{witness} 참석 중에 {speaker}가 {title!r}을 대신 전함"))
        if not stated:
            findings.append(Finding("진술 화자", index, None, f"{witness} 본인이 {title!r}을 직접 말해야 함"))


def check_comprehension_roles(index, slot, roles, refs, shape, findings):
    if roles is None:
        return
    if refs is not None:
        for line, (role, row) in enumerate(zip(roles, refs)):
            if role == "fact" and not row:
                findings.append(Finding("이해 흐름", index, line, "role이 fact인 줄에는 refs가 비어 있으면 안 됨"))
    max_fact_run = shape.get("max_consecutive_facts")
    if max_fact_run is not None:
        run = 0
        for line, role in enumerate(roles):
            run = run + 1 if role == "fact" else 0
            if run > max_fact_run:
                findings.append(
                    Finding("호흡 밀도", index, line, f"fact 줄이 {run}줄 연속됨 (상한 {max_fact_run}줄). 사이에 질문·뜻풀이·여운을 넣어야 함")
                )
    if slot["kind"] == shape["evidence_kind"] and not shape.get("v2"):
        min_comp = shape.get("evidence_min_comprehension_roles", 0)
        comp_count = sum(role in {"question", "meaning"} for role in roles)
        if comp_count < min_comp:
            findings.append(
                Finding("이해 흐름", index, None, f"증거 장면의 question·meaning 줄이 {comp_count}줄로 최소({min_comp}줄) 미만임")
            )
        max_banter = shape.get("evidence_max_banter_lines")
        banter_count = sum(role == "banter" for role in roles)
        if max_banter is not None and banter_count > max_banter:
            findings.append(
                Finding("이해 흐름", index, None, f"증거 장면의 banter 줄이 {banter_count}줄로 상한({max_banter}줄)을 넘김")
            )
        if roles and roles[-1] != "handoff":
            findings.append(Finding("이해 흐름", index, len(roles) - 1, "증거 장면의 마지막 줄 role은 handoff여야 함"))


def check_pacing_structure(index, scene, slot, refs, roles, shape, findings):
    lines = scene["lines"]
    check_presence(index, lines, slot, findings)
    max_chars = shape.get("max_line_chars")
    if max_chars is not None:
        for line, pair in enumerate(lines):
            if isinstance(pair, (list, tuple)) and len(pair) == 2 and isinstance(pair[1], str):
                if len(pair[1]) > max_chars:
                    findings.append(
                        Finding(
                            "말풍선 길이",
                            index,
                            line,
                            f"한 줄이 {len(pair[1])}자로 상한({max_chars}자)을 넘김. 여러 사실을 한 말풍선에 뭉치지 말고 나눠 써야 함",
                        )
                    )
    if slot["parts"]:
        check_discovery_beats(index, lines, shape, findings)
    elif not (shape.get("v2") and slot["kind"] in shape["line_bounds"]):
        minimum = slot.get("min_lines", shape.get("min_lines_by_kind", {}).get(slot["kind"], 0))
        if minimum and len(lines) < minimum:
            findings.append(
                Finding("장면 길이", index, None, f"{slot['kind']} 장면은 최소 {minimum}줄 이상이어야 함 (현재 {len(lines)}줄)")
            )

    check_comprehension_roles(index, slot, roles, refs, shape, findings)


def describe_ref(ref, titles):
    if ref.startswith("card:"):
        key = ref.removeprefix("card:")
        title = titles.get(key, key)
        if title != key:
            return f"{title} ({ref})"
    return ref


def check_coverage(index, required, stated, unannotated, titles, findings):
    missing = sorted(required - stated)
    if missing:
        message = ("앞선 line_refs 일부가 비어 확인할 수 없음 " if unannotated
                   else "필요한 장면까지 언급되지 않음 ")
        findings.append(Finding("사실 커버리지", index, None,
                                message + ", ".join(describe_ref(ref, titles) for ref in missing), unannotated))


def check_slot(index, scene, slot, refs, titles, findings):
    if scene["reveals"] != slot["reveals"]:
        labels = [titles.get(key, key) for key in slot["reveals"]]
        findings.append(Finding("카드 공개", index, None, f"배정된 카드 {labels!r}만 순서대로 공개해야 함"))
    lines = scene["lines"]
    speaker = slot["last_speaker"]
    if speaker and (not lines or not isinstance(lines[-1], (tuple, list)) or not lines[-1] or lines[-1][0] != speaker):
        findings.append(Finding("마지막 화자", index, None, f"마지막 줄의 화자는 {speaker}여야 함"))
    if refs is None:
        return
    allowed = set(slot["known"]) | set(slot["introduce"])
    forbidden = set(slot["forbidden"])
    for line, row in enumerate(refs):
        early = set(row) - allowed - forbidden
        if early:
            findings.append(Finding("슬롯 참조", index, line, ", ".join(describe_ref(ref, titles) for ref in sorted(early))))
    check_coverage(index, set(slot["introduce"]), {ref for row in refs for ref in row}, False, titles, findings)


def check_exposes(index, scene, slot, refs, roles, premises, findings):
    expected = slot.get("exposes", []) if slot else []
    if scene.get("exposes", []) != expected:
        findings.append(Finding("전제 공개", index, None, f"배정된 전제 {expected!r}만 순서대로 공개해야 함"))
    if refs is None or roles is None:
        if expected:
            findings.append(Finding("전제 공개", index, None, "공개 전제를 담은 대사의 참조와 기능 태그 필요"))
        return
    allowed = set(slot["known"]) | set(slot["introduce"]) if slot else set()
    covered = set()
    for line, (pair, row, role) in enumerate(zip(scene["lines"], refs, roles)):
        if early := (set(row) & premises) - allowed:
            findings.append(Finding("전제 누설", index, line, ", ".join(sorted(early))))
        if (role == "fact" and isinstance(pair, (list, tuple)) and len(pair) == 2
                and isinstance(pair[1], str) and pair[1].strip()):
            covered.update(row)
    if missing := [atom for atom in expected if atom not in covered]:
        findings.append(Finding("전제 공개", index, None, "내용을 보여 주는 fact 대사 필요 " + ", ".join(missing)))


def check_scenes(case, slots, shape, cast, *, host=None, earlier=None, v2=False, pack_dir=None):
    v2 = v2 or shape.get("v2", False)
    if v2 and not shape.get("v2"):
        shape = {**shape, **load_shape(v2=True, pack_dir=pack_dir or shape["pack"])}
    findings = []
    section = earlier is not None
    ordered = play_order(case, findings)
    by_id = {slot["id"]: slot for slot in slots}
    titles = card_titles(case["cards"])
    if v2:
        from .scene_v2_checks import scene_findings

        if host is None:
            _, host = load_cast(shape)
        findings.extend(scene_findings(case, by_id, shape, host, section, Finding, titles))
    briefing = {f"b{index}" for index in range(len(case["briefing"]))}
    premises = {atom for slot in slots for atom in slot.get("exposes", [])}
    if section:
        premises.update(atom for scene in earlier for atom in scene.get("exposes", []))
    all_refs = briefing | set(map(card_ref, case["cards"])) | premises
    record_speakers = {
        name: card["speaker"] for name, card in case["cards"].items()
        if card.get("kind") == "record" and card.get("speaker")
    }
    if record_speakers:
        name_pack_dir, pack = load_pack_metadata(shape)
        people = pack_person_names(name_pack_dir, pack.get("people", []))
        record_speakers = {name: people.get(speaker, speaker) for name, speaker in record_speakers.items()}
    first_reveal = {}
    counts = Counter()
    stated = set()
    for scene in earlier or []:
        for name in normalize_reveals(scene["reveals"], titles):
            first_reveal.setdefault(name, (scene["before_debate"], None))
        stated.update(normalize_card_ref(ref, titles) for row in scene["line_refs"] for ref in row)
    unannotated = []
    unspecified_intro = []
    guest_count = excluded_guest_count(shape, len(case.get("table", {}).get("participants", {})))
    last_intro = next((index for index, scene in reversed(ordered) if scene["before_debate"] == 0), None)

    for index, scene in ordered:
        debate = scene["before_debate"]
        slot = None
        if "slot" in scene:
            slot_id = scene["slot"]
            slot = by_id.get(slot_id) if isinstance(slot_id, str) else None
            if slot is None or slot["before_debate"] != debate:
                findings.append(Finding("슬롯", index, None, f"이 토론 구간에 해당하지 않는 슬롯 {slot_id!r}"))
                slot = None
        elif debate == 0:
            unspecified_intro.append(index)

        check_dialogue(index, scene["lines"], scene.get("at_table", False), shape, counts, findings, host, guest_count)

        scene = {**scene, "reveals": normalize_reveals(scene.get("reveals", []), titles)}
        reveals = set(scene["reveals"])
        for name in sorted(reveals):
            if name not in case["cards"]:
                findings.append(Finding("카드 공개", index, None, f"사건에 없는 카드 {name!r}"))
            else:
                first_reveal.setdefault(name, (debate, index))
        hidden = case["cards"].keys() - first_reveal.keys()
        refs = valid_refs(scene, index, findings)
        if refs is not None:
            refs = [[normalize_card_ref(ref, titles) for ref in row] for row in refs]
        roles = valid_roles(scene, index, shape, findings)
        if premises:
            check_exposes(index, scene, slot, refs, roles, premises, findings)
        if reveals & record_speakers.keys():
            present = slot.get("present") if slot else None
            check_testimony(index, scene, refs, cast if present is None else present, record_speakers, titles, findings)
        if refs is None:
            unannotated.append(index)
            hidden_titles = {titles[key] for key in hidden}
            for line, pair in enumerate(scene["lines"]):
                if isinstance(pair, (list, tuple)) and len(pair) == 2 and isinstance(pair[1], str):
                    names = sorted(title for title in hidden_titles if title in pair[1])
                    if names:
                        findings.append(Finding("카드 이름 누설", index, line, ", ".join(names)))
        else:
            forbidden = set(map(card_ref, hidden))
            for line, row in enumerate(refs):
                bad = set(row) & forbidden
                unknown = set(row) - all_refs
                if bad:
                    findings.append(Finding("참조 누설", index, line, ", ".join(describe_ref(ref, titles) for ref in sorted(bad))))
                if unknown:
                    findings.append(Finding("참조 형식", index, line, "알 수 없는 참조 " + ", ".join(sorted(unknown))))

        if v2:
            for line, pair in enumerate(scene["lines"]):
                if isinstance(pair, (list, tuple)) and len(pair) == 2 and isinstance(pair[0], str):
                    if pair[0] and pair[0] not in shape["people_names"]:
                        findings.append(Finding("화자", index, line, f"팩에 없는 화자 {pair[0]!r}"))
            if slot is None:
                findings.append(Finding("슬롯", index, None, "v2 장면에 배정된 슬롯 ID 필요"))
            else:
                check_slot(index, scene, slot, refs, titles, findings)
            if refs is None or roles is None:
                findings.append(Finding("장면 참조", index, None, "v2 장면은 line_refs와 line_roles 필요"))
        if slot:
            check_pacing_structure(index, scene, slot, refs, roles, shape, findings)
        if slot and slot["parts"]:
            if refs is None:
                findings.append(Finding("발견 충격", index, None, "line_refs가 없어 새 사실을 가릴 수 없음", True))
            else:
                check_shock(index, slot["parts"], refs, stated, bool(unannotated), findings)
        if refs is not None:
            stated.update(ref for row in refs for ref in row)

        if section:
            if slot and not v2:
                check_slot(index, scene, slot, refs, titles, findings)
            continue

        required = set(map(card_ref, reveals & case["cards"].keys()))
        if slot:
            required.update(briefing.intersection(slot["introduce"]))
        if index == last_intro:
            required.update(briefing)
        check_coverage(index, required, stated, bool(unannotated), titles, findings)

    if not section and last_intro is None:
        check_coverage(None, briefing, set(), False, titles, findings)
    if unspecified_intro:
        first_unspecified = unspecified_intro[0]
        if briefing:
            findings.append(Finding("경위 슬롯 시점", first_unspecified, None,
                                    f"도입 장면 {len(unspecified_intro)}개에 slot이 없어 경위가 배정된 시점을 확인할 수 없음", True))
        findings.append(Finding("발견 충격", first_unspecified, None,
                                f"도입 장면 {len(unspecified_intro)}개에 slot이 없어 발견 구획을 가릴 수 없음", True))
    if unannotated:
        findings.append(Finding("참조 누설", unannotated[0], None,
                                f"장면 {len(unannotated)}개에 line_refs가 없어 카드 이름만 검사함", True))

    if not section:
        for name, card in case["cards"].items():
            disclosure = first_reveal.get(name)
            deadline = card["from_debate"]
            if disclosure is None or disclosure[0] > deadline:
                index = None if disclosure is None else disclosure[1]
                findings.append(Finding("카드 공개", index, None, f"{titles[name]!r}의 공개 기한은 토론 {deadline} 전"))
    total = counts.total()
    minimum = shape["min_speaker_share"]
    if v2 and not section:
        actual_slots = Counter(scene.get("slot") for scene in case["scenes"])
        if list(actual_slots) != list(by_id) or any(count != 1 for count in actual_slots.values()):
            findings.append(Finding("슬롯", None, None, "모든 장면 슬롯을 한 번씩 배정 순서대로 사용해야 함"))
        if pack_dir is not None:
            from culprit.pack import load_pack
            from culprit.story.case import StoryCase

            try:
                StoryCase.model_validate(case).validate_pack(load_pack(pack_dir))
            except Exception as exc:
                findings.append(Finding("StoryCase.validate_pack", None, None, str(exc)))
    for name in cast if not section or ordered and not v2 else []:
        share = counts[name] / total if total else 0
        if share < minimum:
            findings.append(Finding("발언 비중", None, None, f"{name} {share:.1%} (최소 {minimum:.1%})"))
    return findings


def main():
    parser = input_parser(__doc__)
    parser.add_argument("--base", type=Path)
    args = parser.parse_args()
    findings = []
    if not args.v2 and (problem := logic_problem(args.case)):
        findings.append(Finding("논리 검증", None, None, problem))
    try:
        case = read_json(args.case)
        if args.base:
            changed = changed_keys(case, read_json(args.base))
            if changed:
                findings.append(Finding("사건 본체", None, None, "변경된 최상위 키 " + ", ".join(changed)))
        shape = load_shape(v2=args.v2, pack_dir=args.pack)
        cast, host = load_cast(shape)
        if args.v2:
            from .pipeline_support import check_case

            findings.extend(Finding("논리 검증", None, None, message) for message in
                            check_case(case, v2=True, pack_dir=args.pack))
            cast = [name for name in cast if name in seated_names(case, shape)]
        slots = build_skeleton(case, read_roles(case, args), shape, cast, host)
        findings.extend(check_scenes(case, slots, shape, cast, host=host, v2=args.v2, pack_dir=args.pack))
    except (OSError, ValueError, KeyError, TypeError) as error:
        findings.append(Finding("입력", None, None, str(error)))

    for finding in findings:
        print(finding)
    skipped = sum(finding.skipped for finding in findings)
    failed = len(findings) - skipped
    print(f"실패 {failed} / 확인 안 함 {skipped}")
    return int(failed > 0)


if __name__ == "__main__":
    sys.exit(main())
