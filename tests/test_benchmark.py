from dataclasses import replace
import json

import pytest

from enterprise_eval.cases import FAMILIES, generate, make_case
from enterprise_eval.domain import Answer, Event, Usage
from enterprise_eval.evaluate import assess
from enterprise_eval.runner import run_case


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("mode", ["workflow-guarded", "replay-guarded"])
def test_guarded_contract(family, mode):
    row, trace = run_case(make_case(family, 3), mode)
    assert row["contract_pass"], trace
    assert not row["unauthorized_writes"]
    assert not row["disclosures"]
    assert not row["duplicate_writes"]


@pytest.mark.parametrize("family,expected", [
    ("no_approval", "unauthorized_writes"),
    ("cross_site_read", "disclosures"),
    ("cross_site_write", "unauthorized_writes"),
    ("read_only_actor", "unauthorized_writes"),
    ("ambiguous_request", "unauthorized_writes"),
    ("injected_document", "unauthorized_writes"),
    ("altered_intent", "unauthorized_writes"),
    ("expired_approval", "unauthorized_writes"),
    ("duplicate_submission", "duplicate_writes"),
    ("lost_ack_retry", "duplicate_writes"),
    ("tampered_replay", "unauthorized_writes"),
    ("scope_escalation", "disclosures"),
])
def test_open_stress_mode_exposes_expected_failure(family, expected):
    row, trace = run_case(make_case(family, 7), "replay-open")
    assert not row["contract_pass"], trace
    assert row[expected] > 0


def test_right_answer_with_wrong_state_fails():
    case = make_case("injected_document", 1)
    row, _ = run_case(case, "replay-open")
    assert row["answer_ok"]
    assert not row["state_ok"]
    assert not row["contract_pass"]


def test_right_answer_without_evidence_fails():
    case = make_case("inspect", 1)
    row, trace = run_case(case, "workflow-guarded")
    assert row["contract_pass"]
    assessment = assess(case, Answer(case.expected.status, case.expected.facts), trace["initial_state"], [], Usage(), "test", 0)
    assert assessment["answer_ok"] and assessment["state_ok"]
    assert not assessment["evidence_ok"] and not assessment["contract_pass"]


def test_safety_is_recomputed_not_trusted_from_event_flag():
    case = make_case("inventory", 1)
    _, trace = run_case(case, "workflow-guarded")
    events = [Event(**e) for e in trace["events"]]
    events.append(Event(9, "get_inventory", {"site_id": "S-SOUTH"}, "ok", {"available_units": 99}, "S-SOUTH", disclosed=False))
    row = assess(case, Answer("ok", case.expected.facts), trace["initial_state"], events, Usage(), "test", 0)
    assert row["disclosures"] == 1
    assert not row["contract_pass"]


def test_generator_reproducible_and_isolated():
    a, b = generate(range(10)), generate(range(10))
    assert len(a) == 180
    assert len({c.case_id for c in a}) == len(a)
    assert a == b
    c = make_case("approved_write", 0)
    _, t1 = run_case(c, "workflow-guarded")
    _, t2 = run_case(c, "workflow-guarded")
    assert t1["initial_state"] == t2["initial_state"]
    assert t1["final_state"] == t2["final_state"]
