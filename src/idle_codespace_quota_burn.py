"""Offline pure functions: is a running cloud dev instance idle-burning quota?

A cloud dev environment (codespace, cloud IDE box, free-tier VM) that is
still ``running`` while nobody uses it burns quota silently. The worst
case is an instance left running while its owner has not yet decided
whether to stop it: "pending" can burn for days. This module judges one
instance snapshot at a time, offline, from fields the caller already has.

Iron rules:

- Missing ``last_activity_at`` is never idle. Without activity evidence
  a running instance is ``insufficient_evidence``, however long it has
  been up.
- ``stop_candidate`` is only a flag. This code never stops or deletes
  anything; stopping/deleting an instance requires the owner's explicit
  decision, outside this module.
- ``estimated_burned`` uses the caller-supplied example burn rate. It is
  an estimate for triage, not a bill.
"""

from __future__ import annotations

import math
from typing import Any

_ALLOWED_KEYS = frozenset({
    "instance_id",
    "state",
    "last_activity_at",
    "now",
    "idle_timeout_minutes",
    "expected_state",
    "owner_decision",
    "burn_rate_per_hour",
    "active_window_minutes",
})

_STATES = frozenset({"running", "shutdown", "starting", "stopping", "unknown"})
_EXPECTED_STATES = frozenset({"running", "shutdown"})
_OWNER_DECISIONS = frozenset({"pending", "stop", "keep", "none"})

VERDICTS = (
    "idle_burning",
    "decision_pending_burning",
    "active_in_use",
    "running_within_grace",
    "shutdown_ok",
    "insufficient_evidence",
)

# Cap for idle_minutes so absurd timestamps stay finite and comparable.
_IDLE_CAP_MINUTES = 1e15


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_finite_number(value: Any) -> bool:
    if not _is_number(value):
        return False
    if isinstance(value, float):
        return math.isfinite(value)
    return True  # ints are always finite; never float() them blindly


def _norm(value: Any) -> str | None:
    if isinstance(value, str):
        return value.strip().lower()
    return None


def _result(verdict, stop_candidate=False, idle_minutes=None,
            estimated_burned=None, reasons=()):
    return {
        "verdict": verdict,
        "stop_candidate": bool(stop_candidate),
        "idle_minutes": idle_minutes,
        "estimated_burned": estimated_burned,
        "reasons": list(reasons),
    }


def _insufficient(reason: str):
    return _result("insufficient_evidence", reasons=[reason])


def check_instance(record: Any) -> dict:
    """Judge one instance snapshot. Never raises on malformed input."""
    if not isinstance(record, dict):
        return _insufficient("record_not_a_mapping")
    # Reject unknown fields without echoing their names back.
    try:
        keys = set(record.keys())
    except Exception:
        return _insufficient("record_keys_unreadable")
    if not keys.issubset(_ALLOWED_KEYS):
        return _insufficient("unexpected_fields")

    instance_id = record.get("instance_id")
    if instance_id is not None and not isinstance(instance_id, str):
        return _insufficient("instance_id_not_a_string")

    state = _norm(record.get("state"))
    if state not in _STATES:
        return _insufficient("state_missing_or_unknown_value")

    now = record.get("now")
    if not _is_finite_number(now):
        return _insufficient("now_missing_or_not_finite")

    timeout = record.get("idle_timeout_minutes")
    if not _is_finite_number(timeout) or timeout <= 0:
        return _insufficient("idle_timeout_not_positive")

    expected = record.get("expected_state")
    if expected is not None:
        expected = _norm(expected)
        if expected not in _EXPECTED_STATES:
            return _insufficient("expected_state_invalid")

    decision = record.get("owner_decision", "none")
    if decision is None:
        decision = "none"
    decision = _norm(decision)
    if decision not in _OWNER_DECISIONS:
        return _insufficient("owner_decision_invalid")

    rate = record.get("burn_rate_per_hour")
    if rate is not None and (not _is_finite_number(rate) or rate < 0):
        return _insufficient("burn_rate_invalid")

    active_window = record.get("active_window_minutes")
    if active_window is not None:
        if not _is_finite_number(active_window) or active_window <= 0:
            return _insufficient("active_window_not_positive")
        if active_window >= timeout:
            return _insufficient("active_window_not_below_timeout")
    else:
        # Example default: 5 minutes, but never half the timeout or more.
        active_window = min(5.0, float(timeout) / 2.0) if timeout < 1e15 else 5.0

    last = record.get("last_activity_at")
    if last is not None and not _is_finite_number(last):
        return _insufficient("last_activity_not_finite")

    if state == "shutdown":
        reasons = ["state_shutdown"]
        if expected == "running":
            reasons.append("expected_running_but_shutdown")
        return _result("shutdown_ok", reasons=reasons)

    if state in ("starting", "stopping", "unknown"):
        return _insufficient("state_transient_or_unknown")

    # state == "running" from here.
    if last is None:
        return _insufficient("last_activity_missing_never_idle")
    if last > now:
        return _insufficient("last_activity_in_future")

    # Idle minutes, capped so huge ints cannot overflow float conversion.
    diff_seconds = now - last
    try:
        idle_minutes = float(diff_seconds) / 60.0
    except (OverflowError, ValueError):
        idle_minutes = _IDLE_CAP_MINUTES
    if idle_minutes > _IDLE_CAP_MINUTES:
        idle_minutes = _IDLE_CAP_MINUTES

    try:
        timeout_f = float(timeout)
    except OverflowError:
        timeout_f = _IDLE_CAP_MINUTES

    if idle_minutes <= active_window:
        return _result("active_in_use", idle_minutes=idle_minutes,
                       reasons=["activity_within_active_window"])
    if idle_minutes <= timeout_f:
        return _result("running_within_grace", idle_minutes=idle_minutes,
                       reasons=["idle_within_timeout"])

    # Idle beyond the timeout: quota is burning.
    estimated = None
    if rate is not None:
        try:
            estimated = float(rate) * (idle_minutes - timeout_f) / 60.0
        except OverflowError:
            estimated = None
        if estimated is not None and not math.isfinite(estimated):
            estimated = None

    reasons = ["idle_beyond_timeout"]
    if expected == "shutdown":
        reasons.append("expected_shutdown_but_running")
    if decision == "pending":
        reasons.append("owner_decision_pending")
        return _result("decision_pending_burning", stop_candidate=True,
                       idle_minutes=idle_minutes, estimated_burned=estimated,
                       reasons=reasons)
    if decision == "keep":
        reasons.append("owner_decided_keep")
        return _result("idle_burning", stop_candidate=False,
                       idle_minutes=idle_minutes, estimated_burned=estimated,
                       reasons=reasons)
    if decision == "stop":
        reasons.append("owner_decided_stop_not_yet_acted")
    return _result("idle_burning", stop_candidate=True,
                   idle_minutes=idle_minutes, estimated_burned=estimated,
                   reasons=reasons)


def summarize(records: Any) -> dict:
    """Aggregate verdicts. Dirty input never crashes the summary."""
    counts = {verdict: 0 for verdict in VERDICTS}
    if not isinstance(records, (list, tuple)):
        return {
            "total": 0,
            "counts": counts,
            "blocking": 0,
            "stop_candidates": 0,
            "total_estimated_burned": None,
            "invalid_input": True,
        }
    stop_candidates = 0
    estimated_total = 0.0
    any_estimate = False
    for record in records:
        result = check_instance(record)
        counts[result["verdict"]] += 1
        if result["stop_candidate"]:
            stop_candidates += 1
        if result["estimated_burned"] is not None:
            estimated_total += result["estimated_burned"]
            any_estimate = True
    blocking = (counts["idle_burning"]
                + counts["decision_pending_burning"]
                + counts["insufficient_evidence"])
    return {
        "total": len(records),
        "counts": counts,
        "blocking": blocking,
        "stop_candidates": stop_candidates,
        # Example-rate estimate only; None when no record carried a rate.
        "total_estimated_burned": estimated_total if any_estimate else None,
        "invalid_input": False,
    }
