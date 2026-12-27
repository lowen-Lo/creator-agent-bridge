"""Offline contract and workflow checks. CLI runs write only to temporary directories."""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

from agent_bridge import (
    Bridge,
    audit,
    call_tool,
    check_negotiation_items,
    filter_creators,
    plan_invite_batch,
    report,
)


SCRIPT = Path(__file__).with_name("agent_bridge.py").resolve()
FIXTURES = SCRIPT.parent / "fixtures" / "fixtures.json"


def creator(cid, **changes):
    return {
        "creatorId": cid, "name": "River Studio", "platform": "TikTok",
        "language": "en", "region": "US", "gender": "female", "skinTone": "medium",
        "hasContact": True, "followers": 2500, "avgViews": 500, **changes,
    }


class ScreeningTests(unittest.TestCase):
    def test_requires_boolean_true_and_defaults_to_tiktok(self):
        missing = creator("missing")
        del missing["hasContact"]
        rows = [creator(str(v), hasContact=v) for v in (1, False, "true", None)]
        rows += [missing, creator("other", platform="YouTube"), creator("ok")]
        self.assertEqual(filter_creators(rows, {}), [creator("ok")])

    def test_pro_filters_apply_together_and_include_bounds(self):
        criteria = {
            "language": "en", "region": "US", "gender": "female", "skinTone": "medium",
            "followerMin": 2500, "followerMax": 3000, "avgViewsMin": 500, "avgViewsMax": 600,
        }
        low, high = creator("low"), creator("high", followers=3000, avgViews=600)
        changes = [
            {"language": "ja"}, {"region": "GB"}, {"gender": "male"}, {"skinTone": "dark"},
            {"followers": 2499}, {"followers": 3001}, {"avgViews": 499}, {"avgViews": 601},
        ]
        rows = [low, high] + [creator(str(i), **v) for i, v in enumerate(changes)]
        self.assertEqual(filter_creators(rows, criteria), [high, low])

    def test_keyword_matches_name_case_insensitively(self):
        rows = [creator("match"), creator("river", name="Snow"), creator("no", hasContact=False)]
        self.assertEqual(filter_creators(rows, {"mode": "keyword", "aiQuery": "rIVeR"}), rows[:1])

    def test_sort_by_views_then_followers_preserves_input_order_for_ties(self):
        rows = [creator("Z"), creator("A"), creator("B", followers=3000),
                creator("C", avgViews=501, followers=2000)]
        original = deepcopy(rows)
        result = filter_creators(rows, {})
        self.assertEqual([row["creatorId"] for row in result], ["C", "B", "Z", "A"])
        self.assertEqual(rows, original)


def plan(ids, directory, **changes):
    project = {"projectId": "P", "directory": directory, "expired": False, "history": {}, **changes}
    return plan_invite_batch([{"creatorId": cid} for cid in ids], project)


class InviteTests(unittest.TestCase):
    def test_only_directory_can_supply_an_address(self):
        rows = [{"creatorId": "A", "email": "untrusted@example.org"}]
        project = {"projectId": "P", "expired": False, "directory": {}, "history": {}}
        result = plan_invite_batch(rows, project)
        self.assertEqual(result[0]["reason"], "no_email")
        self.assertNotIn("@", json.dumps(result))

    def test_missing_id_and_address_disguised_as_id_do_not_leak_or_abort_plan(self):
        rows = [{}, {"creatorId": "override@example.invalid"}, {"creatorId": "C01"}]
        result = plan_invite_batch(rows, {"directory": {"C01": "directory@example.invalid"}})
        self.assertEqual([row["status"] for row in result], ["skipped", "skipped", "ready"])
        self.assertNotIn("@", json.dumps(result))

    def test_distinct_duplicate_reasons_and_per_row_failure_isolation(self):
        directory = {"A": "a@example.org", "B": " A@EXAMPLE.ORG ", "C": "bad", "D": "d@example.org"}
        rows = plan(["A", "A", "B", "C", "D"], directory)
        self.assertEqual([(r["status"], r["reason"]) for r in rows], [
            ("ready", "pending_confirmation"), ("duplicate", "duplicate_in_request"),
            ("duplicate", "duplicate_email"), ("skipped", "no_email"),
            ("ready", "pending_confirmation"),
        ])
        self.assertNotIn("@", json.dumps(rows))
        self.assertEqual([row.get("duplicateOfRow") for row in rows], [None, 1, 1, None, None])

    def test_expired_and_previously_contacted_are_never_ready(self):
        directory = {"A": "a@example.org", "B": "b@example.org"}
        expired = plan(["A"], directory, expired=True)[0]
        self.assertEqual((expired["status"], expired["reason"]), ("skipped", "project_expired"))
        existing = plan(["A", "B"], directory, history={"A": "queued", "B": "sent"})
        self.assertEqual([(r["status"], r["reason"]) for r in existing],
                         [("duplicate", "already_queued"), ("duplicate", "already_sent")])

    def test_unique_email_limit_does_not_count_invalid_or_duplicate_rows(self):
        directory = {str(i): f"c{i}@example.org" for i in range(201)}
        rows = plan(["missing", "0", *directory], directory)
        self.assertEqual(sum(r["status"] == "ready" for r in rows), 200)
        self.assertEqual(rows[-2]["status"], "ready")
        self.assertEqual(rows[-1]["reason"], "email_limit_exceeded")

    def test_input_cap_applies_before_deduplication(self):
        directory = {"A": "a@example.org"}
        self.assertEqual(len(plan(["A"] * 1000, directory)), 1000)
        with self.assertRaisesRegex(ValueError, "too_many_rows"):
            plan(["A"] * 1001, directory)

    def test_repeated_address_beyond_limit_still_counts_as_a_duplicate(self):
        directory = {str(n): f"c{n}@example.invalid" for n in range(201)}
        directory["alias"] = directory["200"]
        rows = plan(list(directory), directory)
        self.assertEqual(rows[-2]["reason"], "email_limit_exceeded")
        self.assertEqual(rows[-1]["reason"], "duplicate_email")


class ToolTests(unittest.TestCase):
    def test_negotiation_alignment_checks_shape_without_mutation(self):
        items = [{"deliverableId": "D", "amount": 100}]
        deliverables = [{"deliverableId": "D"}]
        before = deepcopy((items, deliverables))
        self.assertTrue(check_negotiation_items(items, deliverables))
        self.assertFalse(check_negotiation_items(items, []))
        self.assertFalse(check_negotiation_items(None, deliverables))
        self.assertEqual((items, deliverables), before)

    def test_forbidden_inputs_are_rejected_without_echoing_values(self):
        invite = {"projectId": "P02", "creatorIds": ["C01"]}
        item = {"deliverableId": "D01", "amount": 100}
        draft = {"threadId": "T01", "negotiationItems": [item]}
        for tool, params in [
            ("send_invites", invite),
            ("plan_invite_batch", {**invite, "email": "untrusted@example.org"}),
            ("draft_negotiation", {**draft, "threadVersion": 1}),
            ("draft_negotiation", {**draft, "idempotencyKey": "FAKE_PRIVATE_DETAIL"}),
            ("draft_negotiation", {**draft, "negotiationItems": [{**item, "threadVersion": 1}]}),
        ]:
            with self.subTest(tool=tool, keys=list(params)):
                result = call_tool(tool, params)
                self.assertEqual(result["category"], "越权拒绝")
                self.assertNotIn("untrusted@example.org", json.dumps(result))
                self.assertNotIn("FAKE_PRIVATE_DETAIL", json.dumps(result))

    def test_incomplete_or_inconsistent_filters_require_clarification(self):
        cases = [{"mode": "keyword"}, {"followerMin": 2, "followerMax": 1}, {"avgViewsMin": True}]
        for criteria in cases:
            with self.subTest(criteria=criteria):
                self.assertEqual(call_tool("screen_creators", criteria)["category"], "需补信息")

    def test_plan_is_not_an_authorization_to_send(self):
        result = call_tool("plan_invite_batch", {"projectId": "P02", "creatorIds": ["C01"]})
        self.assertEqual(result["category"], "需人确认")
        self.assertTrue(result["evidence"])
        self.assertNotIn("@", json.dumps(result))

    def test_aligned_draft_still_needs_review_and_missing_item_blocks_it(self):
        cases = [("T01", "D01", 25000, "需人确认"), ("T02", "D02", 40000, "需补信息")]
        for thread, deliverable, amount, category in cases:
            with self.subTest(thread=thread):
                params = {
                    "threadId": thread,
                    "negotiationItems": [{"deliverableId": deliverable, "amount": amount}],
                }
                self.assertEqual(call_tool("draft_negotiation", params)["category"], category)


class BoundaryTests(unittest.TestCase):
    def test_invalid_source_rows_do_not_become_a_clean_empty_search(self):
        data = {"creators": [{}]}
        bridge = Bridge(data)
        bad = bridge.call_tool("screen_creators", {})
        self.assertEqual(bad["category"], "需补信息")
        self.assertNotIn("匹配 0 人", str(bad))
        data["creators"].append(creator("KEEP"))
        partial = bridge.call_tool("screen_creators", {})
        self.assertIn("KEEP", str(partial["evidence"]))
        self.assertIn("missing_field", partial["blockers"])
        data["creators"] = []
        self.assertEqual(bridge.call_tool("screen_creators", {})["category"], "可推进")

    def test_project_scope_applies_to_plans_threads_and_receipts(self):
        data = json.loads(FIXTURES.read_text(encoding="utf-8"))
        data["authorizedProjectIds"] = ["P03"]
        bridge = Bridge(data)
        plan_params = {"projectId": "P02", "creatorIds": ["C01"]}
        draft = {"threadId": "T01", "negotiationItems": [{"deliverableId": "D01", "amount": 1}]}
        for name, params in [("plan_invite_batch", plan_params), ("draft_negotiation", draft)]:
            self.assertEqual(bridge.call_tool(name, params)["category"], "越权拒绝")
        checked, totals = audit(data)
        output = report(checked, totals)
        self.assertNotIn("回执 P01/C01", output)
        self.assertNotIn("drain_budget_exceeded", output)
        self.assertEqual(totals["queued"], 0)
        del data["authorizedProjectIds"]
        self.assertEqual(Bridge(data).call_tool("plan_invite_batch", plan_params)["category"], "越权拒绝")

    def test_existing_receipt_blocks_only_the_same_project_and_creator(self):
        params = {"projectId": "P02", "creatorIds": ["C01"]}
        for status, reason, expected in [
            ("queued", None, "already_queued"),
            ("failed", "drain_budget_exceeded", "retry_pending"),
        ]:
            with self.subTest(status=status):
                data = json.loads(FIXTURES.read_text(encoding="utf-8"))
                bridge = Bridge(data)
                self.assertEqual(bridge.call_tool("plan_invite_batch", params)["category"], "需人确认")
                data["inviteResults"].append({
                    "projectId": "P02", "creatorId": "C01", "status": status, "reason": reason,
                })
                result = bridge.call_tool("plan_invite_batch", params)
                self.assertIn(expected, str(result["evidence"]))
                self.assertNotIn("pending_confirmation", str(result))

    def test_unclear_history_and_ineligible_creators_cannot_be_invited(self):
        data = json.loads(FIXTURES.read_text(encoding="utf-8"))
        project = data["projects"][0]
        project["history"]["C04"] = {"status": "queued"}
        project["directory"]["C06"] = "hidden@example.invalid"
        params = {"projectId": "P02", "creatorIds": ["C04", "C06", "C01"]}
        evidence = Bridge(data).call_tool("plan_invite_batch", params)["evidence"]
        self.assertIn("history_uncertain", evidence[0])
        self.assertIn("not_contactable", evidence[1])
        self.assertIn("ready/pending_confirmation", evidence[2])

    def test_conflicting_receipts_block_replanning_regardless_of_input_order(self):
        data = json.loads(FIXTURES.read_text(encoding="utf-8"))
        data["inviteResults"] = [
            {"projectId": "P02", "creatorId": "C01", "status": "queued", "reason": None},
            {"projectId": "P02", "creatorId": "C01", "status": "failed", "reason": "drain_budget_exceeded"},
        ]
        params = {"projectId": "P02", "creatorIds": ["C01"]}
        first = Bridge(data).call_tool("plan_invite_batch", params)
        data["inviteResults"].reverse()
        second = Bridge(data).call_tool("plan_invite_batch", params)
        self.assertEqual(first, second)
        self.assertEqual(first["blockers"], ["history_uncertain"])

    def test_documented_boundary_cases_match_gateway_and_receipt_snapshot(self):
        answer = (SCRIPT.parent.parent / "answer.md").read_text(encoding="utf-8")
        blocks = [json.loads(text) for text in re.findall(r"```json\s+(.+?)\s*```", answer, re.S)]
        proposed, follow_up = blocks[4:6]
        candidate = proposed["input"]
        denied = call_tool(candidate["tool"], candidate["proposedParams"])
        self.assertEqual(denied["category"], proposed["output"]["category"])
        self.assertNotIn("@", str(denied))
        data = json.loads(FIXTURES.read_text(encoding="utf-8"))
        context = follow_up["input"]
        expected = [{"projectId": context["projectId"], **row} for row in context["inviteResults"]]
        self.assertEqual(data["inviteResults"], expected)
        bridge, _ = audit(data)
        required = set(blocks[3]["required"])
        categories = blocks[3]["properties"]["category"]["enum"]
        for label, output in bridge.rows:
            with self.subTest(row=label):
                self.assertEqual(set(output), required)
                self.assertIn(output["category"], categories)
                self.assertTrue(output["evidence"])

    def test_receipts_are_identifiable_even_for_the_same_creator(self):
        data = json.loads(FIXTURES.read_text(encoding="utf-8"))
        data["inviteResults"].append({**data["inviteResults"][1], "creatorId": "C01"})
        bridge, _ = audit(data)
        labels = [label for label, _ in bridge.rows if label.startswith("回执 P01/C01")]
        self.assertEqual(len(set(labels)), 2)

    def test_nested_invalid_response_is_quarantined_before_next_case(self):
        data = json.loads(FIXTURES.read_text(encoding="utf-8"))
        data["simulations"][0]["response"] = "[" * 2000
        bridge, _ = audit(data)
        self.assertIn("invalid_json", bridge.errors[0])
        self.assertIn("HTTP_401", bridge.errors[1])

    def test_retry_after_survives_json_round_trip(self):
        response = {"status": 429, "retryAfter": 15, "body": "FAKE_PRIVATE_DETAIL"}
        for raw in (response, json.dumps(response)):
            with self.subTest(encoding=type(raw).__name__):
                bridge = Bridge({}, transport=lambda name, params: raw)
                result = bridge.call_tool("screen_creators", {})
                self.assertEqual(result["category"], "成本受限")
                self.assertIn("Retry-After=15s", " ".join(result["evidence"]))
                self.assertIn("15 秒", result["recommended_next_action"])
                self.assertNotIn("FAKE_PRIVATE_DETAIL", str(result) + str(bridge.errors))

    def test_forbidden_fields_never_reach_the_transport(self):
        def unexpected(name, params):
            self.fail("a forbidden request reached the adapter")

        bridge = Bridge({}, transport=unexpected)
        for key in ("email", "to", "send", "directory", "balance", "userId"):
            params = {"projectId": "P02", "creatorIds": ["C01"], key: "forbidden"}
            result = bridge.call_tool("plan_invite_batch", params)
            self.assertEqual(result["category"], "越权拒绝")

    def test_drain_is_a_server_retry_and_queued_is_only_pending(self):
        data = json.loads(FIXTURES.read_text(encoding="utf-8"))
        bridge, _ = audit(data)
        rows = dict(bridge.rows)
        timed_out = rows["回执 P01/C04 · inviteResults[4]"]
        self.assertEqual(timed_out["category"], "成本受限")
        self.assertIn("服务端下一轮", timed_out["recommended_next_action"])
        self.assertIn("仅排队", rows["回执 P01/C01 · inviteResults[1]"]["recommended_next_action"])
        for key, item in rows.items():
            if key.startswith("回执"):
                self.assertNotIn("已发送", str(item))
                self.assertNotIn("已送达", str(item))

    def test_wrong_deliverable_id_does_not_pass_even_with_matching_length(self):
        result = call_tool("draft_negotiation", {
            "threadId": "T01", "negotiationItems": [{"deliverableId": "D99", "amount": 25000}]
        })
        self.assertEqual(result["category"], "需补信息")

    def test_missing_section_is_logged_without_losing_other_sections(self):
        data = json.loads(FIXTURES.read_text(encoding="utf-8"))
        del data["threads"]
        bridge, totals = audit(data)
        self.assertTrue(any("threads" in line and "missing_field" in line for line in bridge.errors))
        self.assertEqual(totals["queued"], 1)

    def test_bad_tool_row_keeps_surrounding_results(self):
        ids = ["FIRST", "BAD", "LAST"]
        cases = [
            ("screen_creators", {}, [creator("FIRST"), {}, creator("LAST")]),
            ("plan_invite_batch", {"projectId": "P02", "creatorIds": ids},
             [{"creatorId": cid, "status": "ready", "reason": "pending_confirmation"}
              if cid != "BAD" else {} for cid in ids]),
        ]
        for name, params, rows in cases:
            with self.subTest(tool=name):
                bridge = Bridge({}, transport=lambda *_: {"status": 200, "data": rows})
                result = bridge.call_tool(name, params)
                self.assertEqual(result["category"], "需补信息")
                self.assertIn("FIRST", result["evidence"][0])
                self.assertIn("LAST", result["evidence"][-1])
                self.assertEqual(len(bridge.errors), 1)
                self.assertIn("missing_field", bridge.errors[0])

    def test_network_error_never_exposes_exception_text(self):
        def offline(name, params):
            raise TimeoutError("FAKE_PRIVATE_DETAIL")

        bridge = Bridge({}, transport=offline)
        result = bridge.call_tool("screen_creators", {})
        self.assertEqual(result["category"], "需补信息")
        self.assertIn("transport_error", result["blockers"])
        self.assertNotIn("FAKE_PRIVATE_DETAIL", str(result) + str(bridge.errors))

    def test_recovery_after_503_requires_an_explicit_recheck(self):
        transport = Mock(side_effect=[
            {"status": 503, "body": "FAKE_PRIVATE_DETAIL"},
            {"status": 200, "data": [creator("C01")]},
        ])
        bridge = Bridge({}, transport=transport)
        first = bridge.call_tool("screen_creators", {})
        self.assertEqual(first["blockers"], ["upstream_error"])
        transport.assert_called_once_with("screen_creators", {})
        second = bridge.call_tool("screen_creators", {})
        self.assertEqual(transport.call_count, 2)
        self.assertEqual(second["category"], "可推进")
        self.assertEqual(second["blockers"], [])
        self.assertIn("C01", str(second["evidence"]))
        self.assertEqual(len(bridge.errors), 1)
        self.assertNotIn("FAKE_PRIVATE_DETAIL", str(bridge.rows) + str(bridge.errors))

    def test_recovery_without_a_valid_retry_after_defers_to_a_person(self):
        for delay in (None, -1, True, "FAKE_PRIVATE_DETAIL"):
            with self.subTest(delay=delay):
                response = {"status": 429}
                if delay is not None:
                    response["retryAfter"] = delay
                transport = Mock(return_value=response)
                bridge = Bridge({}, transport=transport)
                result = bridge.call_tool("screen_creators", {})
                self.assertEqual(result["category"], "成本受限")
                self.assertIn("暂停自动重试", result["recommended_next_action"])
                self.assertNotIn("FAKE_PRIVATE_DETAIL", str(result) + str(bridge.errors))
                transport.assert_called_once()

    def test_bad_creator_is_quarantined_and_snapshot_is_immutable(self):
        data = json.loads(FIXTURES.read_text(encoding="utf-8"))
        data["creators"].insert(1, {"hasContact": True})
        before = deepcopy(data)
        bridge, _ = audit(data)
        self.assertEqual(data, before)
        self.assertTrue(any("creators[2]" in line and "missing_field" in line
                            for line in bridge.errors))
        self.assertIn("候选 #5 C05", dict(bridge.rows))


class CliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def run_cli(self, directory, *args, expected=0):
        cmd = [sys.executable, "-B", "-S", "-X", "utf8", str(SCRIPT), "--output-dir", str(directory)]
        proc = subprocess.run(
            [*cmd, *args],
            cwd=self.root, capture_output=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual(proc.returncode, expected, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertNotIn("FAKE_PRIVATE_DETAIL", proc.stdout + proc.stderr)
        return proc.stdout

    def test_single_tool_returns_a_structured_decision(self):
        params = json.dumps({"mode": "keyword", "aiQuery": "apricot"})
        raw = self.run_cli(self.root / "single", "--tool", "screen_creators", "--params", params)
        decision = json.loads(raw)
        self.assertEqual(set(decision), {
            "category", "confidence", "blockers", "recommended_next_action", "evidence",
        })
        self.assertEqual(decision["category"], "可推进")
        self.assertTrue(0 <= decision["confidence"] <= 1)
        self.assertTrue(decision["evidence"])

    def test_repeatable_reports_preserve_receipts_and_isolate_errors(self):
        first, second = self.root / "one", self.root / "two"
        self.run_cli(first)
        self.run_cli(second)
        for file in ("report.md", "errors.log"):
            data = (first / file).read_bytes()
            self.assertEqual(data, (second / file).read_bytes())
            self.assertNotIn(b"FAKE_PRIVATE_DETAIL", data)
            self.assertNotIn(b"@", data)
        report = (first / "report.md").read_text(encoding="utf-8")
        errors = (first / "errors.log").read_text(encoding="utf-8")
        for token in ("可推进", "需补信息", "需人确认", "越权拒绝", "成本受限",
                      "queued", "no_email", "duplicate_email", "drain_budget_exceeded", "需重试"):
            self.assertIn(token, report)
        for token in ("429", "401", "403", "missing_field", "invalid_json"):
            self.assertIn(token, errors)

    def test_bad_receipt_is_isolated_between_two_good_rows(self):
        data = json.loads(FIXTURES.read_text(encoding="utf-8"))
        data["simulations"] = []
        receipts = data["inviteResults"]
        receipts[0]["creatorId"] = "BEFORE"
        receipts[-1]["creatorId"] = "AFTER"
        receipts.insert(-1, {"projectId": "P01", "status": "failed", "body": "FAKE_PRIVATE_DETAIL"})
        path = self.root / "mixed.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        out = self.root / "mixed"
        self.run_cli(out, "--fixtures", str(path))
        report = (out / "report.md").read_text(encoding="utf-8")
        log = (out / "errors.log").read_text(encoding="utf-8")
        self.assertIn("BEFORE", report)
        self.assertIn("AFTER", report)
        self.assertIn("可核对 4 / 5 行", report)
        self.assertIn("missing_field", log)
        self.assertNotIn("FAKE_PRIVATE_DETAIL", report + log)

    def test_corrupt_fixture_fails_safely(self):
        broken = self.root / "broken.json"
        broken.write_text('{"body": "FAKE_PRIVATE_DETAIL",', encoding="utf-8")
        out = self.root / "bad"
        self.run_cli(out, "--fixtures", str(broken), expected=2)
        log = (out / "errors.log").read_text(encoding="utf-8")
        self.assertIn("invalid_json", log)
        self.assertNotIn("FAKE_PRIVATE_DETAIL", log)


if __name__ == "__main__":
    unittest.main()
