"""Culprit compiler contracts and tool-free SIWC calls for the RQ3 benchmark."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from enum import IntEnum
from threading import Lock
from time import perf_counter

from culprit import llm, siwc
from culprit.compiler import generate_logic as synthesis, phase4_logic as phase4
from culprit.compiler.phase4_contracts import mark_debate_lines
from culprit.compiler.phase4_logic import Diagnostics

from rq3_protocol import EFFORT, MODEL

DEBATES = 3
REQUIREMENTS = {"require_zero_evidence": True, "require_agree": True}

MAX_PATCH_FAILURES = synthesis.MAX_PATCH_FAILURES
SOLVER_LOCK = Lock()
TOKEN_LOCK = Lock()


class Kind(IntEnum):
    BLUEPRINT = 1
    COMPILE = 2
    COMPILE_PATCH = 3
    T4_PATCH = 4


class RequestRejected(RuntimeError):
    """A known pre-generation rejection can safely release the reserved call."""


class StopRequested(RequestRejected):
    """The current worker can stop without starting a new generation."""


@dataclass(frozen=True)
class Candidate:
    output: dict | None
    case: dict | None
    diagnostics: Diagnostics
    blueprint_preserved: bool
    blueprint_failures: list[str] = field(default_factory=list)
    action_failures: list[str] = field(default_factory=list)

    @property
    def tier(self):
        return self.diagnostics.tier

    @property
    def passed(self):
        return (self.tier == 0 and not self.diagnostics.failures and self.blueprint_preserved
                and not self.action_failures)

    @classmethod
    def from_json(cls, saved):
        return cls(**{**saved, "diagnostics": Diagnostics(**saved["diagnostics"])})


@dataclass
class SolverTime:
    seconds: float = 0.0

    def run(self, operation, *args, **kwargs):
        # Serialize Clingo calls to avoid crashes observed during simultaneous solves.
        # Measure work inside the lock and keep queue time in end-to-end latency only.
        with SOLVER_LOCK:
            start = perf_counter()
            try:
                return operation(*args, **kwargs)
            finally:
                self.seconds += perf_counter() - start


def encode_logic(case):
    """Restore the compiler record representation after a decoded metadata edit."""
    records = {
        key: [{"id": name, **row} for name, row in case[key].items()]
        for key in ("roles", "rules", "readings", "cards")
    }
    records["premise_glosses"] = [{"id": key, "gloss": value} for key, value in case["premise_glosses"].items()]
    records["exposes_by_role"] = [{"id": key, "exposes": value} for key, value in case["exposes_by_role"].items()]
    return {**case, **records, "debates": mark_debate_lines(case["debates"])}


class Casegen:
    def __init__(self, pack, theme):
        self.pack = pack
        _, legacy, self.context = synthesis.logic_contract(pack.directory, DEBATES, theme)
        self.blueprint_prompt, self.blueprint_schema = phase4.blueprint_contract(legacy, self.context, **REQUIREMENTS)
        self.compile_prompt, self.compile_schema, self.compile_data = phase4.compile_contract(legacy, self.context)
        self.patch_schema = synthesis.compile_patch_schema(self.compile_schema)
        self.t4_schema = synthesis.t4_patch_schema(self.compile_schema)

    @property
    def schemas(self):
        return self.blueprint_schema, self.compile_schema, self.patch_schema, self.t4_schema

    def plan(self, kind, blueprint, best, feedback, timer):
        if kind == Kind.BLUEPRINT:
            data = {**self.context, **REQUIREMENTS}
            if feedback is not None:
                data["repair"] = {
                    "failures": feedback["failures"], "previous_output": feedback["output"],
                    "instruction": "실패한 설계도를 고치고 완전한 설계도를 반환한다.",
                }
            return self.blueprint_prompt, self.blueprint_schema, data
        if kind == Kind.T4_PATCH:
            active = best.diagnostics.active
            data = {"candidate": best.case, "failures": active, "blueprint": blueprint,
                    "replacement_fields": phase4.t4_replacement_fields(active),
                    "previous_patch_failures": feedback or []}
            return synthesis.T4_PATCH_INSTRUCTIONS, self.t4_schema, data

        data = {**self.compile_data, "blueprint": blueprint}
        if best is not None:
            diag = best.diagnostics
            # A frozen debate fact needs a compile edit if the T4 pruner could not remove it.
            if kind == Kind.COMPILE_PATCH and diag.tier == 4:
                diag = replace(diag, compile_dead_facts=True)
            args = (diag, best.output, best.case)
            repair = timer.run(synthesis.repair_context, *args) if diag.tier == 2 else synthesis.repair_context(*args)
            data["repair"] = repair
        if kind == Kind.COMPILE_PATCH:
            return synthesis.COMPILE_PATCH_INSTRUCTIONS, self.patch_schema, data
        if best is not None:
            data["repair"]["instruction"] = "현재 설계도를 지키고 반례를 고친 완전한 사건을 반환한다."
        return self.compile_prompt, self.compile_schema, data

    def check_blueprint(self, output):
        return phase4.check_blueprint(output, self.blueprint_schema, **REQUIREMENTS)

    def evaluate(self, kind, output, blueprint, best, timer):
        if kind == Kind.T4_PATCH:
            return self._evaluate_t4(output, blueprint, best, timer)
        if kind == Kind.COMPILE_PATCH:
            if failures := phase4.schema_failures(output, self.patch_schema, "patch"):
                return self._invalid(None, failures)
            try:
                output = synthesis.apply_compile_patch(best.output, output)
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                return self._invalid(None, [f"schema patch: {error}"])
        if failures := phase4.schema_failures(output, self.compile_schema):
            return self._invalid(output, failures)
        try:
            case = synthesis.decode_logic(output, DEBATES, scenario_emblems=self.context.get("scenario_emblems", ()),
                                          slo=True)
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            return self._invalid(output, [f"schema output: {error}"])
        return self._diagnose(output, case, blueprint, timer)

    def _evaluate_t4(self, output, blueprint, best, timer):
        active = best.diagnostics.active
        if isinstance(output, dict):
            inactive = phase4.T4_REPLACEMENT_LOCATIONS.keys() - set(phase4.t4_replacement_fields(active))
            output = {key: None if key in inactive else value for key, value in output.items()}
        if failures := phase4.schema_failures(output, self.t4_schema, "patch"):
            return self._invalid(None, failures)
        try:
            case = synthesis.apply_t4_patch(best.case, output, active_failures=active)
        except (ValueError, KeyError, TypeError) as error:
            return self._invalid(None, [f"schema patch: {error}"])
        if synthesis._frozen_logic(case) != synthesis._frozen_logic(best.case):
            return self._invalid(None, ["schema patch: changed frozen logic"])
        return self._diagnose(encode_logic(case), case, blueprint, timer)

    def _diagnose(self, output, case, blueprint, timer):
        diagnostics = timer.run(
            phase4.diagnose_compiled, case, self.pack.directory, blueprint=blueprint, board=self.pack.board,
            intro_slots=self.context["intro_slots"], person_ids=self.pack.ids("person"), allow_card_title_edits=True,
        )
        blueprint_failures = phase4._blueprint_alignment_failures(case, blueprint, allow_card_title_edits=True)
        # The premise placement check emits an E003 that also represents a blueprint mismatch.
        blueprint_failures.extend(failure for failure in diagnostics.failures
                                  if failure.startswith("E003 ") and failure.partition(": ")[2].startswith("설계도 포석 "))
        action_failures = phase4.action_requirement_failures(case, **REQUIREMENTS)
        failures = list(dict.fromkeys([*diagnostics.failures, *blueprint_failures,
                                      *(f"debates: {failure}" for failure in action_failures)]))
        return Candidate(output, case, replace(diagnostics, failures=failures), not blueprint_failures,
                         blueprint_failures, action_failures)

    @staticmethod
    def _invalid(output, failures):
        return Candidate(output, None, Diagnostics(failures), False)

    def prune(self, best, blueprint, timer):
        case, notes = timer.run(phase4.prune_t4_deterministic, best.case, self.pack.directory,
                                blueprint=blueprint, board=self.pack.board)
        if not notes:
            return best, 0
        return self._diagnose(encode_logic(case), case, blueprint, timer), len(notes)


def responses_payload(plan, *, model=MODEL, effort=EFFORT):
    instructions, schema, data = plan
    return siwc.responses_payload(model=model, effort=effort, instructions=llm.SYSTEM_PROMPT,
                                  prompt=instructions + "\n\n" + synthesis.json_text(data), schema=schema)


class Siwc:
    def __init__(self, stop, *, model=MODEL, effort=EFFORT):
        self.stop = stop
        self.model = model
        self.effort = effort

    def prepare(self, plan):
        if self.stop.is_set():
            raise StopRequested
        payload = responses_payload(plan, model=self.model, effort=self.effort)
        with TOKEN_LOCK:
            token = siwc.ensure_access_token(llm._home())
        return token, payload

    def send(self, prepared):
        token, payload = prepared
        retry_delays = iter((5, 15, 30, 60))
        retry_statuses = {429, 500, 502, 503, 504}
        retry_codes = {"server_is_overloaded", "stream_interrupted", "rate_limit_exceeded"}
        refreshed = False
        while True:
            if self.stop.is_set():
                raise StopRequested
            try:
                reply = siwc.stream_response(token, payload, timeout_s=1800)
            except siwc.SIWCError as error:
                if error.status == 401 and not refreshed:
                    # SIWC reuses a token already refreshed by another worker after the same 401.
                    try:
                        with TOKEN_LOCK:
                            token = siwc.ensure_access_token(llm._home(), rejected_access_token=token)
                    except siwc.SIWCError as refresh_error:
                        raise RequestRejected("authentication refresh failed") from refresh_error
                    refreshed = True
                    continue
                if error.code in {"incomplete", "max_output_tokens", "content_filter"}:
                    # The model already spent the reserved call. SIWC exposes no usage for incomplete streams.
                    return "", {}
                if error.code in retry_codes or error.status in retry_statuses:
                    # Keep transport retries inside the same checkpoint reservation.
                    delay = next(retry_delays, None)
                    if delay is not None:
                        if self.stop.wait(delay):
                            raise StopRequested
                        continue
                if error.status in {400, 401, 403, 404, 422} or error.status in retry_statuses:
                    raise RequestRejected(f"SIWC rejected the request (HTTP {error.status})") from error
                if error.code == "server_is_overloaded":
                    raise RequestRejected("SIWC rejected the request (server_is_overloaded)") from error
                raise
            return reply.text, reply.usage


def decode_response(text):
    try:
        return llm._parse_json_object(text)
    except (ValueError, RecursionError):
        return None


def validate_schema(schema):
    """Check the strict Structured Outputs subset used by the four compiler contracts."""
    def check(node):
        if "anyOf" in node:
            if set(node) != {"anyOf"} or not isinstance(node["anyOf"], list) or not node["anyOf"]:
                raise ValueError("invalid anyOf")
            for branch in node["anyOf"]:
                check(branch)
            return
        kind = node["type"]
        fields = {"object": {"properties", "required", "additionalProperties"},
                  "array": {"items", "minItems", "maxItems"}, "string": {"minLength", "maxLength", "pattern"},
                  "integer": {"minimum", "maximum"}, "boolean": set(), "null": set()}
        if kind not in fields or set(node) - fields[kind] - {"type", "enum"}:
            raise ValueError("unsupported schema type or property")
        if "enum" in node:
            values = node["enum"]
            if not isinstance(values, list) or not values or any(type(x) is not phase4.SCHEMA_TYPES[kind] for x in values):
                raise ValueError("invalid schema enum")
        if kind == "object":
            props, required = node["properties"], node["required"]
            if (not isinstance(props, dict) or not isinstance(required, list) or required != list(props)
                    or node["additionalProperties"] is not False):
                raise ValueError("non-strict object schema")
            for field_schema in props.values():
                check(field_schema)
        if kind == "array":
            check(node["items"])
        if "pattern" in node:
            re.compile(node["pattern"])
        for lower, upper in (("minimum", "maximum"), ("minItems", "maxItems"), ("minLength", "maxLength")):
            if any(type(node[key]) is not int for key in (lower, upper) if key in node):
                raise ValueError("non-integer schema bound")
            if lower in node and upper in node and node[lower] > node[upper]:
                raise ValueError("contradictory schema bounds")

    if schema.get("type") != "object":
        raise ValueError("structured response root must be an object")
    check(schema)
