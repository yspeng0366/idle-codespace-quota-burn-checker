import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from idle_codespace_quota_burn import check_instance, summarize

NOW = 100000  # example epoch seconds


def rec(**over):
    base = {
        "instance_id": "example-instance",
        "state": "running",
        "last_activity_at": NOW - 60,
        "now": NOW,
        "idle_timeout_minutes": 30,  # example threshold
    }
    base.update(over)
    return base


class TestVerdicts(unittest.TestCase):
    def test_active_in_use(self):
        self.assertEqual(check_instance(rec())["verdict"], "active_in_use")

    def test_active_boundary_equal(self):
        r = rec(last_activity_at=NOW - 5 * 60)
        self.assertEqual(check_instance(r)["verdict"], "active_in_use")

    def test_running_within_grace(self):
        r = rec(last_activity_at=NOW - 20 * 60)
        self.assertEqual(check_instance(r)["verdict"], "running_within_grace")

    def test_timeout_boundary_equal_is_grace_not_burning(self):
        r = rec(last_activity_at=NOW - 30 * 60)
        self.assertEqual(check_instance(r)["verdict"], "running_within_grace")

    def test_idle_burning(self):
        r = rec(last_activity_at=NOW - 31 * 60)
        out = check_instance(r)
        self.assertEqual(out["verdict"], "idle_burning")
        self.assertTrue(out["stop_candidate"])

    def test_decision_pending_burning(self):
        r = rec(last_activity_at=NOW - 600 * 60, owner_decision="pending")
        out = check_instance(r)
        self.assertEqual(out["verdict"], "decision_pending_burning")
        self.assertTrue(out["stop_candidate"])

    def test_pending_within_grace_is_not_burning(self):
        r = rec(last_activity_at=NOW - 20 * 60, owner_decision="pending")
        self.assertEqual(check_instance(r)["verdict"], "running_within_grace")

    def test_owner_keep_still_burning_but_no_stop_candidate(self):
        r = rec(last_activity_at=NOW - 600 * 60, owner_decision="keep")
        out = check_instance(r)
        self.assertEqual(out["verdict"], "idle_burning")
        self.assertFalse(out["stop_candidate"])

    def test_owner_stop_is_candidate_but_never_auto_acted(self):
        r = rec(last_activity_at=NOW - 600 * 60, owner_decision="stop")
        out = check_instance(r)
        self.assertEqual(out["verdict"], "idle_burning")
        self.assertTrue(out["stop_candidate"])
        self.assertIn("owner_decided_stop_not_yet_acted", out["reasons"])

    def test_shutdown_ok(self):
        self.assertEqual(check_instance(rec(state="shutdown"))["verdict"],
                         "shutdown_ok")

    def test_shutdown_ok_without_activity(self):
        r = rec(state="shutdown", last_activity_at=None)
        self.assertEqual(check_instance(r)["verdict"], "shutdown_ok")

    def test_shutdown_expected_running_flagged_in_reasons(self):
        r = rec(state="shutdown", expected_state="running")
        out = check_instance(r)
        self.assertEqual(out["verdict"], "shutdown_ok")
        self.assertIn("expected_running_but_shutdown", out["reasons"])

    def test_expected_shutdown_but_running_idle(self):
        r = rec(last_activity_at=NOW - 600 * 60, expected_state="shutdown")
        out = check_instance(r)
        self.assertEqual(out["verdict"], "idle_burning")
        self.assertIn("expected_shutdown_but_running", out["reasons"])

    def test_state_case_and_space_normalized(self):
        self.assertEqual(check_instance(rec(state=" Running "))["verdict"],
                         "active_in_use")


class TestInsufficientEvidence(unittest.TestCase):
    def test_missing_activity_never_idle(self):
        out = check_instance(rec(last_activity_at=None))
        self.assertEqual(out["verdict"], "insufficient_evidence")
        self.assertFalse(out["stop_candidate"])

    def test_absent_activity_key_never_idle(self):
        r = rec()
        del r["last_activity_at"]
        self.assertEqual(check_instance(r)["verdict"], "insufficient_evidence")

    def test_future_activity(self):
        r = rec(last_activity_at=NOW + 60)
        self.assertEqual(check_instance(r)["verdict"], "insufficient_evidence")

    def test_starting_is_insufficient(self):
        self.assertEqual(check_instance(rec(state="starting"))["verdict"],
                         "insufficient_evidence")

    def test_stopping_is_insufficient(self):
        self.assertEqual(check_instance(rec(state="stopping"))["verdict"],
                         "insufficient_evidence")

    def test_unknown_state_value(self):
        self.assertEqual(check_instance(rec(state="unknown"))["verdict"],
                         "insufficient_evidence")

    def test_bogus_state(self):
        self.assertEqual(check_instance(rec(state="paused"))["verdict"],
                         "insufficient_evidence")

    def test_non_dict_record(self):
        for bad in (None, 42, "running", [1, 2], {1, 2}):
            self.assertEqual(check_instance(bad)["verdict"],
                             "insufficient_evidence")

    def test_unexpected_field_rejected_without_echo(self):
        r = rec(secret_field_name="x")
        out = check_instance(r)
        self.assertEqual(out["verdict"], "insufficient_evidence")
        self.assertNotIn("secret_field_name", str(out))

    def test_unhashable_field_value_does_not_crash(self):
        r = rec(state=["running"])
        self.assertEqual(check_instance(r)["verdict"], "insufficient_evidence")

    def test_unhashable_owner_decision(self):
        r = rec(owner_decision={"pending": True})
        self.assertEqual(check_instance(r)["verdict"], "insufficient_evidence")

    def test_bool_now_rejected(self):
        self.assertEqual(check_instance(rec(now=True))["verdict"],
                         "insufficient_evidence")

    def test_bool_timeout_rejected(self):
        self.assertEqual(check_instance(rec(idle_timeout_minutes=True))["verdict"],
                         "insufficient_evidence")

    def test_zero_and_negative_timeout(self):
        for bad in (0, -5):
            self.assertEqual(
                check_instance(rec(idle_timeout_minutes=bad))["verdict"],
                "insufficient_evidence")

    def test_nan_and_inf_rejected(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            self.assertEqual(check_instance(rec(now=bad))["verdict"],
                             "insufficient_evidence")

    def test_negative_burn_rate(self):
        r = rec(burn_rate_per_hour=-1)
        self.assertEqual(check_instance(r)["verdict"], "insufficient_evidence")

    def test_active_window_not_below_timeout(self):
        r = rec(active_window_minutes=30)
        self.assertEqual(check_instance(r)["verdict"], "insufficient_evidence")

    def test_huge_int_timestamps_do_not_overflow(self):
        r = rec(now=10 ** 400, last_activity_at=0)
        out = check_instance(r)
        self.assertEqual(out["verdict"], "idle_burning")
        self.assertTrue(out["idle_minutes"] <= 1e15)

    def test_huge_int_timeout(self):
        r = rec(idle_timeout_minutes=10 ** 400)
        self.assertEqual(check_instance(r)["verdict"], "active_in_use")

    def test_instance_id_wrong_type(self):
        self.assertEqual(check_instance(rec(instance_id=123))["verdict"],
                         "insufficient_evidence")


class TestEstimate(unittest.TestCase):
    def test_estimate_only_beyond_timeout(self):
        # example rate 2/hour, idle 90 min, timeout 30 -> 1 extra hour -> 2.0
        r = rec(last_activity_at=NOW - 90 * 60, burn_rate_per_hour=2)
        self.assertAlmostEqual(check_instance(r)["estimated_burned"], 2.0)

    def test_no_rate_no_estimate(self):
        r = rec(last_activity_at=NOW - 90 * 60)
        self.assertIsNone(check_instance(r)["estimated_burned"])

    def test_no_estimate_within_grace(self):
        r = rec(last_activity_at=NOW - 20 * 60, burn_rate_per_hour=2)
        self.assertIsNone(check_instance(r)["estimated_burned"])


class TestSummarize(unittest.TestCase):
    def test_counts_and_blocking(self):
        records = [
            rec(),
            rec(last_activity_at=NOW - 600 * 60),
            rec(last_activity_at=NOW - 600 * 60, owner_decision="pending"),
            rec(state="shutdown"),
            rec(last_activity_at=None),
        ]
        out = summarize(records)
        self.assertEqual(out["total"], 5)
        self.assertEqual(out["counts"]["active_in_use"], 1)
        self.assertEqual(out["counts"]["idle_burning"], 1)
        self.assertEqual(out["counts"]["decision_pending_burning"], 1)
        self.assertEqual(out["blocking"], 3)
        self.assertEqual(out["stop_candidates"], 2)
        self.assertFalse(out["invalid_input"])

    def test_summarize_dirty_items(self):
        out = summarize([None, 42, "x", rec()])
        self.assertEqual(out["total"], 4)
        self.assertEqual(out["counts"]["insufficient_evidence"], 3)

    def test_summarize_non_list(self):
        for bad in (None, 42, "records", {"a": 1}):
            out = summarize(bad)
            self.assertEqual(out["total"], 0)
            self.assertTrue(out["invalid_input"])

    def test_summarize_estimate_total(self):
        records = [
            rec(last_activity_at=NOW - 90 * 60, burn_rate_per_hour=2),
            rec(last_activity_at=NOW - 90 * 60, burn_rate_per_hour=2),
            rec(),
        ]
        self.assertAlmostEqual(summarize(records)["total_estimated_burned"], 4.0)

    def test_summarize_no_estimate_is_none(self):
        self.assertIsNone(summarize([rec()])["total_estimated_burned"])

    def test_summarize_empty(self):
        out = summarize([])
        self.assertEqual(out["total"], 0)
        self.assertEqual(out["blocking"], 0)


if __name__ == "__main__":
    unittest.main()
