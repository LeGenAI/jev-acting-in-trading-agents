"""Integration and regression checks. Inputs never leave the test process."""

import unittest
from copy import deepcopy
from datetime import timedelta
import json

from jev import etf, guard, holdings, planner, stops, inference
from jev.__main__ import NOW, mild_reply, scenario
from jev.cycle import ReviewState, run_cycle
from jev.dispatch import Registry
from jev.replay import paired_case, project


class FundTests(unittest.TestCase):
    def test_model_inputs_separate_labels(self):
        data = json.loads((etf.EXAMPLES / "etf_observations.json").read_text(encoding="utf-8"))
        q = etf.quarterly_request("QQQ", data["facts"]["QQQ"])
        self.assertNotIn("spacex_check", q["state"])
        self.assertIn("spacex_check", q["questions"])
        q = etf.quarterly_request("QQQ", {}, dict(spacex="fail"))
        self.assertNotIn("spacex_check", q["questions"])
        self.assertIn("spacex_check", q["state"])
        self.assertTrue(etf.notice_flags("The fund will liquidate.")["floor"])

    def test_archived_scores(self):
        self.assertEqual(
            etf.evaluate(),
            dict(
                component=32,
                joint=2,
                composed=8,
                labels_only=8,
                numeric=14,
                text=28,
                hybrid=44,
                reviews=28,
                misses=0,
                false_alarms=4,
                raw=602,
                accepted=602,
                retained_errors=2,
            ),
        )

    def test_numerical_route_uses_facts(self):
        # Keeping labels out of the argument makes accidental label reuse fail.
        data = json.loads((etf.EXAMPLES / "etf_observations.json").read_text(encoding="utf-8"))
        criteria = json.loads((etf.EXAMPLES / "criteria.json").read_text(encoding="utf-8"))
        for row in data["events"]:
            if row["cond"] == "numeric":
                minimal = {"cond": "numeric", "change": row["change"]}
                prediction = etf.route(minimal, data["facts"][row["etf"]], criteria)
                self.assertEqual(prediction == "escalate", row["label_escalate"])

    def test_missing_field_and_priority(self):
        self.assertEqual(etf.own_rule({"a": "unknown", "b": "pass"}), "hold_judgment")
        self.assertEqual(etf.own_rule({"a": "unknown", "b": "fail"}), "watch")
        self.assertEqual(etf.own_rule({"a": "fail", "b": "fail"}), "replace_review")

    def test_file_reader_groups_share_classes(self):
        lines = ["ticker,name,weight", "AAA,Alpha A,0.4", "AAB,Alpha B,0.6"]
        answers = {}
        for name, label in dict(
            header_line="line_1",
            ticker_col="col_A",
            name_col="col_B",
            weight_col="col_C",
            weight_unit="fraction",
            line_002="other_company",
            line_003="other_company",
        ).items():
            answers[name] = answers[name + "_rev"] = dict(choice=label, probabilities={label: 1})
        answers.update(pair_002_003={"noul": 0.95}, pair_002_003_not={"noul": 0.05})
        out = holdings.read_holdings(lines, 2, answers, ["pair_002_003"], {})
        self.assertEqual(out["holdings"], {"AAA": 100.0})
        # A factor-of-100 unit mistake must refer the whole file.
        answers["weight_unit"] = answers["weight_unit_rev"] = dict(
            choice="percent_number", probabilities={"percent_number": 1}
        )
        self.assertIn("whole file", holdings.read_holdings(lines, 2, answers, [], {})["escalated"])


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.book, self.quotes, self.filings = scenario()
        self.state = ReviewState()

    def cycle(self, events=(), **options):
        opts = dict(prior_buys=7, window_open=True, consent=True)
        opts.update(options)
        return run_cycle(self.state, events, mild_reply, self.book, self.quotes, NOW, **opts)

    def test_shared_deadline_for_fallback(self):
        times = iter([0, 0, 1.5, 1.6])
        budgets = []

        def attempt(body, model, remaining):
            budgets.append(remaining)
            if len(budgets) == 1:
                return dict(ok=False, status=429, latency_ms=1500, capacity=True)
            return dict(ok=True, response={"model": model}, latency_ms=100)

        result = inference.send({"model": "first"}, attempt, lambda: next(times))
        self.assertEqual(budgets, [3.0, 1.5])
        self.assertTrue(result["transport"]["fallback"])

    def test_opaque_heading_hold_and_warning(self):
        first = self.cycle(self.filings)
        self.assertEqual(first["actions"]["ANT"], "escalate")
        self.assertEqual(first["events"][0]["p_pause"], 0.02)
        self.assertEqual(self.cycle()["actions"]["ANT"], "hold")
        warned = []

        def warn(msg):
            warned.append("ANT" in self.state.holds)
            return True

        self.state.clear("ANT", "source reviewed", warn)
        self.assertEqual(warned, [True])
        self.assertEqual([s["step"] for s in self.state.history], ["warning", "clear"])
        self.assertEqual(self.cycle(self.filings)["actions"]["ANT"], "normal")

    def test_stale_review_cannot_clear_replacement(self):
        self.cycle(self.filings)

        def replacement(msg):
            self.state.holds["ANT"]["event_id"] = "replacement"
            return True

        with self.assertRaises(RuntimeError):
            self.state.clear("ANT", "old verdict", replacement)
        self.assertEqual(self.state.holds["ANT"]["event_id"], "replacement")

    def test_overlapping_stop(self):
        self.cycle(self.filings)
        overlay = self.cycle(stop_actions={"ANT": "stopped"})
        self.assertEqual(overlay["before_stop"]["ANT"], "hold")
        self.assertEqual(overlay["actions"]["ANT"], "stopped")
        self.assertIn("ANT", overlay["hold_hours"])
        self.assertEqual(self.cycle()["actions"]["ANT"], "hold")
        self.assertEqual(stops.overlay({"X": "exit"}, {"X": "stopped"}), {"X": "exit"})

    def test_reentry_needs_a_rebound(self):
        sig = {"X": {"sigma": 0.01}}
        params = {"k_exit": 2, "k_reentry": 2}

        def step(state, price, check=True):
            return stops.step(state, ["X"], {"X": price}, {"X": 1}, sig, NOW, params, check)

        _, peak, _ = step({}, 100.0)
        action, out, _ = step(peak, 97.0)
        self.assertEqual(action, {"X": "stopped"})
        self.assertEqual(step(out, 100.0, False)[0], action)
        self.assertEqual(step(out, 100.0)[2][0]["event"], "reentry")

    def test_counterfactual_and_priority(self):
        self.cycle(self.filings)
        baseline = self.cycle()
        inputs = dict(
            **self.book,
            prices={s: v["price"] for s, v in self.quotes.items()},
            actions=baseline["actions"]
        )
        row = dict(
            inputs=inputs,
            kst=NOW.isoformat(),
            symbol="ANT",
            band=[7, 7],
            planned=project(baseline["planned"]),
            approved=project(baseline["approved"]),
            vetoed=project(baseline["rejected"]),
        )
        paired = paired_case(row)
        self.assertTrue(paired["changed"])
        self.assertEqual(paired["totals"], [40.98, 36.37, 40.98])
        self.assertEqual(paired["moved_last"], row["approved"])
        self.assertEqual(
            [t[0] for t in paired["alternative"]], ["ANT", "NASA", "NASA", "QQQ", "QQQ"]
        )
        self.assertEqual(inputs["actions"]["ANT"], "hold")

    def test_calendar_and_explicit_limits(self):
        for kw in [
            dict(window_open=False),
            dict(kill=True),
            dict(frozen={"reason": "test"}),
            dict(prior_buys=12),
            dict(buying_power=0.0),
        ]:
            with self.subTest(kw=kw):
                self.assertFalse(self.cycle(**kw)["approved"])
        for quote in self.quotes.values():
            quote["timestamp"] = (NOW - timedelta(days=1)).isoformat()
        self.assertFalse(self.cycle()["approved"])

    def test_absent_action_denied_in_both_planners(self):
        for band in [None, 0.025]:
            limits = {**self.book["limits"], "rebalance_band": band, "drift_band": 0.1}
            out = planner.plan_orders(
                self.book["book"], {s: 10 for s in self.quotes}, self.book["targets"], limits, {}
            )
            self.assertFalse([t for t in out["tickets"] if t["side"] == "BUY"])

    def test_unavailable_and_malformed_answers(self):
        for resp in [None, {"answers": {}}, {"answers": {"severity": {"score": "bad"}}}]:

            def answer(request):
                return dict(response=resp, transport=dict(ok=resp is not None, latency_ms=0))

            out = guard.judge(self.filings[0], self.book["targets"], answer)
            self.assertEqual(out["action"], "escalate")

    def test_confirmation_never_inferred_from_approval(self):
        result = self.cycle(consent=False)
        self.assertEqual(len(result["approved"]), 5)
        self.assertFalse(result["recorded"])

    def test_approval_bound_to_order_content_mode_sequence_and_use(self):
        batch = self.cycle()["approved"]
        gate = Registry({}, mode="live", dry_run=False)
        gate.bind(batch)
        with self.assertRaises(PermissionError):
            gate.record(batch[0], "live")
        with self.assertRaises(PermissionError):
            gate.confirm(batch[::-1], True)
        gate.confirm(batch, True)
        with self.assertRaises(PermissionError):
            gate.record(batch[1], "live")
        for original in batch:
            altered = deepcopy(original)
            altered["amount_usd"] += 0.01
            with self.assertRaises(PermissionError):
                gate.record(altered, "live")
            with self.assertRaises(PermissionError):
                gate.record(original, "paper")
            gate.record(original, "live")
            with self.assertRaises(PermissionError):
                gate.record(original, "live")
        self.assertEqual(gate.calls, batch)
