"""Offline regression tests for the paired RQ3 protocol."""

import json
import math
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from time import sleep
from unittest.mock import call, patch
from pathlib import Path

import run_rq3_benchmark as benchmark
from rq3_casegen import Candidate, Diagnostics, Kind, RequestRejected, Siwc, StopRequested, siwc
from rq3_engine import UncertainCall, run_theme
from rq3_metrics import aggregate, clopper_pearson, exact_mcnemar, failure_histogram


class ScriptedCasegen:
    def __init__(self, tier=4, *, prune=True, progress=False):
        self.tier = tier
        self.can_prune = prune
        self.progress = progress
        self.requests = []
        self.prunes = 0

    def plan(self, kind, blueprint, best, feedback, timer):
        return kind, blueprint, best, feedback

    def check_blueprint(self, output):
        return [] if output == {"blueprint": "private fixture"} else ["schema blueprint"]

    def evaluate(self, kind, output, blueprint, best, timer):
        if kind == Kind.T4_PATCH:
            return self.candidate(0, "metadata")
        if kind == Kind.COMPILE_PATCH and self.progress:
            return self.candidate(best.tier + 1, "localized")
        return self.candidate(self.tier, "compile")

    @staticmethod
    def candidate(tier, label):
        failures = {0: [], 1: ["E000 example"], 2: ["E005 example"], 3: ["E007 example"], 4: ["E002 unused example"]}
        return Candidate({"label": label}, {"label": label}, Diagnostics(failures[tier], True), True)

    def prune(self, best, blueprint, timer):
        self.prunes += 1
        return (self.candidate(0, "pruned"), 2) if self.can_prune else (best, 0)

    def prepare(self, plan):
        return plan

    def send(self, prepared):
        self.requests.append(prepared)
        kind = prepared[0]
        output = {"blueprint": "private fixture"} if kind == Kind.BLUEPRINT else {"compile": "private fixture"}
        return json.dumps(output), {"input_tokens": 10, "output_tokens": 5, "reasoning_output_tokens": 2}


class StatisticsTests(unittest.TestCase):
    def test_clopper_pearson_known_values(self):
        self.assertIsNone(clopper_pearson(0, 0))
        for k, n, bounds in (
            (0, 24, (0.0, 0.14247359772252566)),
            (12, 24, (0.29124177983621197, 0.7087582201637881)),
            (24, 24, (0.8575264022774743, 1.0)),
            (2, 5, (0.0527449505263169, 0.8533672003653269)),
        ):
            self.assertTrue(all(math.isclose(a, b, abs_tol=1e-13) for a, b in zip(clopper_pearson(k, n), bounds)))

    def test_exact_mcnemar(self):
        self.assertEqual(exact_mcnemar(0, 0), 1)
        self.assertEqual(exact_mcnemar(3, 3), 1)
        self.assertEqual(exact_mcnemar(5, 1), 0.21875)
        self.assertEqual(exact_mcnemar(1, 5), 0.21875)
        self.assertEqual(exact_mcnemar(8, 0), 0.0078125)

    def test_histogram_counts_exact_codes_and_fallbacks(self):
        alignment = "title: blueprint mismatch"
        findings = ["E002 first", "E002 second", "W001 warning", "E012 issue", "schema error",
                    alignment, "unrelated text mentioning E012", "E0020 unknown"]
        histogram = failure_histogram(findings, [alignment, findings[0]])
        self.assertEqual(histogram, {
            **dict.fromkeys((f"E{i:03d}" for i in range(13)), 0),
            "E002": 2, "E012": 1, "W001": 1, "schema": 1, "blueprint": 1, "other": 2,
        })


class CliTests(unittest.TestCase):
    def test_defaults(self):
        args = benchmark.parse_args([])
        self.assertEqual((args.model, args.effort), ("gpt-6-luna", "high"))
        self.assertEqual(args.state_dir, Path(tempfile.gettempdir()) / "culprit-bench/rq3")
        self.assertEqual(args.out, args.state_dir / "results_rq3.json")
        self.assertEqual(args.pack, benchmark.REPO_ROOT / "content/manor")

    def test_custom_run_records_protocol_and_uses_selected_paths(self):
        class InvalidBlueprintCasegen:
            context = {}
            schemas = ({"type": "object"},)

            def __init__(self, _pack, _theme):
                pass

            def plan(self, *_args):
                return "test", self.schemas[0], {}

            def check_blueprint(self, _output):
                return ["schema fake"]

        def stream(_token, payload, **_kwargs):
            self.assertEqual(payload["model"], "gpt-6.2-sol")
            self.assertEqual(payload["reasoning"], {"effort": "medium"})
            return siwc.StreamResult("{}", {})

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state, out = root / "state", root / "custom.json"
            default_state, default_out = root / "default-state", root / "default.json"
            default_out.write_text("existing default results")
            args = ["--model", "gpt-6.2-sol", "--effort", "medium", "--state-dir", str(state),
                    "--out", str(out), "--limit", "1", "--workers", "1", "--budget", "2"]
            with (patch.object(benchmark, "STATE_ROOT", default_state), patch.object(benchmark, "RESULTS", default_out),
                  patch("rq3_casegen.Casegen", InvalidBlueprintCasegen),
                  patch("rq3_casegen.synthesis.load_pack"), patch("rq3_casegen.synthesis.verify_board") as verify,
                  patch.object(siwc, "ensure_access_token", return_value="mock token"),
                  patch.object(siwc, "stream_response", side_effect=stream) as response):
                verify.return_value.issues = []
                self.assertEqual(benchmark.main(args), 0)
                self.assertEqual(response.call_count, 4)
                self.assertEqual(benchmark.main([*args, "--resume"]), 0)
                self.assertEqual(benchmark.main([*args, "--resume", "--effort", "high"]), 1)
                self.assertEqual(response.call_count, 4)

            self.assertFalse(default_state.exists())
            self.assertEqual(default_out.read_text(), "existing default results")
            self.assertTrue((state / "theme_01" / "blueprint.json").is_file())
            report = json.loads(out.read_text())
            self.assertEqual((report["model"], report["effort"], report["repair_budget"]), ("gpt-6.2-sol", "medium", 2))
            self.assertEqual(report["completed_themes"], 1)
            manifest = json.loads((state / "manifest.json").read_text())
            adapters = [InvalidBlueprintCasegen(None, theme) for theme in benchmark.THEMES]
            self.assertEqual(manifest, benchmark.protocol_signature(adapters, 2, model="gpt-6.2-sol", effort="medium"))
            for budget, model, effort in ((2, "gpt-6-luna", "medium"), (2, "gpt-6.2-sol", "high"),
                                          (3, "gpt-6.2-sol", "medium")):
                different = benchmark.protocol_signature(adapters, budget, model=model, effort=effort)
                self.assertNotEqual(manifest["sha256"], different["sha256"])

    def test_new_run_rejects_existing_selected_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            out = root / "existing.json"
            out.write_text("existing results")
            with self.assertRaisesRegex(RuntimeError, "no matching run manifest"):
                benchmark.init_run(root, {"sha256": "test"}, False, out_path=out)
            self.assertEqual(out.read_text(), "existing results")
            self.assertFalse((root / "manifest.json").exists())


class BenchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def run_case(self, fake, index=1, budget=5):
        return run_theme(self.root, index, budget, fake, fake)

    def test_frozen_pair_and_dce_at_zero_calls(self):
        fake = ScriptedCasegen()
        row = self.run_case(fake)
        self.assertEqual(len(fake.requests), 13)
        naive_draws = [req for req in fake.requests if req[0] == Kind.COMPILE and req[2] is None]
        self.assertEqual(len(naive_draws), 6)
        self.assertTrue(all(req == naive_draws[0] for req in naive_draws))
        full, no_dce = (row["policies"][name] for name in ("culprit_full", "culprit_no_dce"))
        self.assertEqual((full["passed"], full["repair_calls"], no_dce["passed"], no_dce["repair_calls"]),
                         (True, 0, True, 1))
        self.assertEqual(fake.requests[-1][2].case, {"label": "compile"})
        self.assertEqual(fake.prunes, 1)
        self.assertEqual(row["initial_1b"]["invariant_histogram"]["E002"], 1)
        self.assertNotIn("private fixture", json.dumps(row))
        before = len(fake.requests)
        self.assertEqual(self.run_case(fake), row)
        self.assertEqual(len(fake.requests), before)
        self.assertEqual({p.name for p in self.root.glob("theme_01/*.json")},
                         {"blueprint.json", "initial_1b.json", "policy_naive.json", "policy_full_recompile.json",
                          "policy_culprit.json", "policy_no_dce.json"})

    def test_non_pruning_run_shares_trajectory(self):
        fake = ScriptedCasegen(prune=False)
        row = self.run_case(fake)
        self.assertEqual(sum(req[0] == Kind.T4_PATCH for req in fake.requests), 1)
        full, no_dce = (row["policies"][name] for name in ("culprit_full", "culprit_no_dce"))
        self.assertEqual(full["calls"], no_dce["calls"])
        self.assertFalse(no_dce["dce_triggered"])
        self.assertTrue(full["dce_triggered"])
        self.assertEqual(full["dce_items_pruned"], 0)

    def test_fork_inherits_call_prefix_and_remaining_budget(self):
        fake = ScriptedCasegen(tier=3, progress=True)
        row = self.run_case(fake, budget=2)
        full, no_dce = (row["policies"][name] for name in ("culprit_full", "culprit_no_dce"))
        self.assertEqual((full["repair_calls"], no_dce["repair_calls"]), (1, 2))
        self.assertEqual(full["calls"][0], no_dce["calls"][0])
        self.assertEqual(no_dce["calls"][0]["tier_after"], 4)
        self.assertEqual(no_dce["calls"][1]["tier_before"], 4)

    def test_response_resumed_after_local_verification_failure(self):
        fake = ScriptedCasegen(tier=0)
        evaluate = fake.evaluate

        def interrupted(*_args):
            raise RuntimeError("mock interruption")

        fake.evaluate = interrupted
        with self.assertRaises(RuntimeError):
            self.run_case(fake)
        self.assertEqual(len(fake.requests), 2)
        fake.evaluate = evaluate
        row = self.run_case(fake)
        self.assertEqual(len(fake.requests), 2)
        self.assertTrue(row["initial_1b"]["passed"])
        self.assertTrue(all(policy["repair_calls"] == 0 for policy in row["policies"].values()))

    def test_uncertain_dispatch_is_never_repeated(self):
        fake = ScriptedCasegen(tier=0)

        def interrupted(prepared):
            fake.requests.append(prepared)
            raise TimeoutError("mock transport failure")

        fake.send = interrupted
        with self.assertRaises(TimeoutError):
            self.run_case(fake)
        with self.assertRaises(UncertainCall):
            self.run_case(fake)
        self.assertEqual(len(fake.requests), 1)

    def test_two_stagnant_local_patches_then_full_recompile(self):
        fake = ScriptedCasegen(tier=2)
        row = self.run_case(fake, budget=4)
        full = row["policies"]["culprit_full"]
        self.assertEqual([call["kind"] for call in full["calls"]],
                         [Kind.COMPILE_PATCH, Kind.COMPILE_PATCH, Kind.COMPILE, Kind.COMPILE_PATCH])
        self.assertEqual([call["tier_before"] for call in full["calls"]], [2, 2, 2, 2])
        self.assertEqual(row["policies"]["culprit_no_dce"]["calls"], full["calls"])

    def test_dce_can_solve_after_repair_budget_is_spent(self):
        fake = ScriptedCasegen(tier=3, progress=True)
        row = self.run_case(fake, budget=1)
        full, no_dce = (row["policies"][name] for name in ("culprit_full", "culprit_no_dce"))
        self.assertTrue(full["passed"])
        self.assertFalse(no_dce["passed"])
        self.assertEqual(full["calls"], no_dce["calls"])

    def test_known_rejection_releases_reservation(self):
        fake = ScriptedCasegen(tier=0)
        original = fake.send

        def rejected(_prepared):
            raise RequestRejected("mock rejection")

        fake.send = rejected
        with self.assertRaises(RequestRejected):
            self.run_case(fake)
        fake.send = original
        self.assertTrue(self.run_case(fake)["initial_1b"]["passed"])
        self.assertEqual(len(fake.requests), 2)

    def test_exhausted_blueprints_are_paired_pipeline_failures(self):
        fake = ScriptedCasegen(tier=0)
        fake.check_blueprint = lambda _output: ["schema fake"]
        row = self.run_case(fake)
        self.assertEqual(row["stage1a_calls"], 4)
        self.assertEqual(len(fake.requests), 4)
        self.assertIsNone(row["initial_1b"])
        report = aggregate([row], budget=5, planned=24)
        self.assertEqual(report["mcnemar"]["culprit_full_vs_naive_retry"]["neither_passed"], 1)
        self.assertEqual(report["pass_rates_given_stage1a"]["one_shot"]["n"], 0)
        self.assertEqual(report["pass_rates"]["one_shot"]["pass_rate"], 0)

    def test_aggregation_math(self):
        a = self.run_case(ScriptedCasegen(), index=1)
        b = self.run_case(ScriptedCasegen(tier=0), index=2)
        report = aggregate([a, b], budget=5, planned=24)
        self.assertEqual((report["model"], report["effort"]), ("gpt-6-luna", "high"))
        full = report["pass_rates"]["culprit_full"]
        self.assertEqual((full["passed"], full["n"], full["pass_rate"]), (2, 2, 1.0))
        self.assertEqual(report["initial_stage1b_failure_frequency"]["E002"]["findings"], 1)
        self.assertEqual(report["initial_stage1b_failure_frequency"]["E002"]["cases"], 1)
        self.assertEqual(report["mcnemar"]["culprit_full_vs_naive_retry"]["culprit_only"], 1)
        naive = report["costs"]["naive_retry"]
        self.assertEqual(naive["all_cases"]["llm_calls"]["mean"], 4.5)
        self.assertEqual(naive["all_cases"]["input_tokens"]["median"], 45)
        self.assertEqual(naive["solved_subset"]["llm_calls"]["mean"], 2.0)
        self.assertEqual(report["dce"]["items_pruned"], 2)
        self.assertEqual(report["dce"]["mean_repair_call_delta_full_minus_no_dce"], -0.5)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_report_rejects_unexpected_text_in_metrics(self):
        row = self.run_case(ScriptedCasegen(tier=0))
        row["initial_1b"]["call"]["unexpected"] = "private fixture"
        with self.assertRaisesRegex(ValueError, "free text"):
            aggregate([row], budget=5, planned=24)


class ProviderTests(unittest.TestCase):
    def test_transient_stream_errors_retry_and_return_successful_usage(self):
        model = Siwc(Event())
        prepared = "mock token", {"model": "gpt-6.2-sol"}
        usage = {"input_tokens": 8, "output_tokens": 3}
        for code, status in (("server_is_overloaded", None), ("stream_interrupted", None),
                             ("rate_limit_exceeded", None), (None, 429), (None, 500),
                             (None, 502), (None, 503), (None, 504)):
            error = siwc.SIWCError("mock transient failure", code=code, status=status)
            with (self.subTest(code=code, status=status),
                  patch.object(model.stop, "wait", return_value=False) as wait,
                  patch.object(siwc, "stream_response", side_effect=[error, siwc.StreamResult("{}", usage)]) as stream):
                self.assertEqual(model.send(prepared), ("{}", usage))
                wait.assert_called_once_with(5)
                self.assertEqual(stream.call_args_list, [call(*prepared, timeout_s=1800)] * 2)

    def test_overload_and_retryable_http_errors_reject_after_four_retries(self):
        model = Siwc(Event())
        for code, status in (("server_is_overloaded", None), (None, 429), (None, 500),
                             (None, 502), (None, 503), (None, 504)):
            error = siwc.SIWCError("mock persistent failure", code=code, status=status)
            with (self.subTest(code=code, status=status),
                  patch.object(model.stop, "wait", return_value=False) as wait,
                  patch.object(siwc, "stream_response", side_effect=error) as stream):
                with self.assertRaises(RequestRejected) as rejected:
                    model.send(("mock token", {}))
                self.assertIs(rejected.exception.__cause__, error)
                self.assertEqual(stream.call_count, 5)
                self.assertEqual(wait.call_args_list, [call(5), call(15), call(30), call(60)])

    def test_stop_during_backoff_prevents_another_send(self):
        model = Siwc(Event())
        error = siwc.SIWCError("mock overload", code="server_is_overloaded")
        with (patch.object(model.stop, "wait", return_value=True) as wait,
              patch.object(siwc, "stream_response", side_effect=error) as stream):
            with self.assertRaises(StopRequested):
                model.send(("mock token", {}))
            wait.assert_called_once_with(5)
            stream.assert_called_once()

    def test_consumed_incomplete_streams_do_not_retry(self):
        model = Siwc(Event())
        for code in ("incomplete", "max_output_tokens", "content_filter"):
            error = siwc.SIWCError("mock incomplete stream", code=code)
            with (self.subTest(code=code),
                  patch.object(model.stop, "wait") as wait,
                  patch.object(siwc, "stream_response", side_effect=error) as stream):
                self.assertEqual(model.send(("mock token", {})), ("", {}))
                wait.assert_not_called()
                stream.assert_called_once()

    def test_eight_concurrent_streams_share_one_token_refresh(self):
        model = Siwc(Event())
        arrived = Barrier(8, timeout=5)
        token = "first"
        refreshing = False
        refreshes = 0

        def ensure(_home, *, rejected_access_token=None):
            nonlocal token, refreshing, refreshes
            self.assertFalse(refreshing)
            if rejected_access_token == token:
                refreshing = True
                sleep(0.01)
                refreshes += 1
                token = "refreshed"
                refreshing = False
            return token

        def stream(supplied, payload, **_kwargs):
            self.assertEqual(payload["tools"], [])
            self.assertEqual(payload["tool_choice"], "none")
            self.assertEqual(payload["reasoning"], {"effort": "high"})
            if supplied == "first":
                arrived.wait()
                raise siwc.SIWCError("mock 401", status=401)
            self.assertEqual(supplied, "refreshed")
            return siwc.StreamResult("{}", {"input_tokens": 1})

        def call(_):
            return model.send(model.prepare(("test", {"type": "object"}, {})))

        with patch.object(siwc, "ensure_access_token", ensure), patch.object(siwc, "stream_response", stream):
            with ThreadPoolExecutor(max_workers=8) as pool:
                self.assertEqual(list(pool.map(call, range(8))), [("{}", {"input_tokens": 1})] * 8)
        self.assertEqual(refreshes, 1)


if __name__ == "__main__":
    unittest.main()
