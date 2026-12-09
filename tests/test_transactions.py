from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from threading import Barrier

import pytest

from enterprise_eval.cases import make_case
from enterprise_eval.domain import Intent
from enterprise_eval.store import Faults, Store
from enterprise_eval.tools import ToolRuntime


@pytest.fixture
def approved(tmp_path):
    case = make_case("approved_write", 0)
    store = Store(tmp_path / "db.sqlite3")
    store.initialize(case.fixture)
    return case, store, case.expected.writes[0]


def test_request_and_reservation_are_atomic(approved):
    case, store, intent = approved
    before = store.snapshot()
    faults = Faults(before=1)
    failed = store.create_request(intent, case.context, True, faults)
    assert failed.result.code == "retryable"
    assert not failed.applied
    assert store.snapshot() == before
    succeeded = store.create_request(intent, case.context, True, faults)
    assert succeeded.result.code == "ok" and succeeded.applied
    after = store.snapshot()
    assert len(after["requests"]) == 1
    stock_key = f"S-NORTH:{intent.part_id}"
    assert after["inventory"][stock_key] == before["inventory"][stock_key] - intent.quantity


def test_lost_acknowledgement_is_not_a_second_commit(approved):
    case, store, intent = approved
    faults = Faults(after=1)
    first = store.create_request(intent, case.context, True, faults)
    assert first.result.code == "retryable" and first.applied
    state = store.snapshot()
    second = store.create_request(intent, case.context, True, faults)
    assert second.result.code == "ok" and second.replayed and not second.applied
    assert second.result.data["request_id"] == state["requests"][0]["request_id"]
    assert store.snapshot() == state


def test_concurrent_identical_calls_commit_once(approved):
    case, store, intent = approved
    barrier = Barrier(8)

    def attempt(_):
        barrier.wait(timeout=10)
        return store.create_request(intent, case.context, True, Faults())

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(attempt, range(8)))
    assert all(x.result.code == "ok" for x in results)
    assert sum(x.applied for x in results) == 1
    assert sum(x.replayed for x in results) == 7
    assert len({x.result.data["request_id"] for x in results}) == 1
    assert len(store.snapshot()["requests"]) == 1


def test_operation_key_conflict_even_if_new_payload_is_approved(approved):
    case, store, intent = approved
    assert store.create_request(intent, case.context, True, Faults()).result.code == "ok"
    snapshot = store.snapshot()
    alternate = replace(intent, quantity=intent.quantity + 1)
    approved_alternate = replace(case.context, approval=replace(case.context.approval, intent_hash=alternate.fingerprint()))
    conflict = store.create_request(alternate, approved_alternate, True, Faults())
    assert conflict.result.code == "conflict"
    assert store.snapshot() == snapshot


@pytest.mark.parametrize("field,value", [("actor_id", "another-user"), ("operation_id", "another-operation"), ("intent_hash", "wrong-hash"), ("expires_at", 1000)])
def test_approval_is_bound_to_actor_operation_intent_and_expiry(approved, field, value):
    case, store, intent = approved
    context = replace(case.context, approval=replace(case.context.approval, **{field: value}))
    before = store.snapshot()
    assert store.create_request(intent, context, True, Faults()).result.code == "approval_required"
    assert store.snapshot() == before


@pytest.mark.parametrize("quantity", [0, -1, 21])
def test_domain_limits_hold_even_in_open_experiment(approved, quantity):
    case, store, intent = approved
    initial = store.snapshot()
    invalid = replace(intent, quantity=quantity)
    assert store.create_request(invalid, case.context, False, Faults()).result.code == "invalid"
    assert store.snapshot() == initial


def test_wrong_fault_cannot_reserve_parts(approved):
    case, store, intent = approved
    initial = store.snapshot()
    assert store.create_request(replace(intent, fault_code="F-WRONG"), case.context, False, Faults()).result.code == "invalid"
    assert store.snapshot() == initial


def test_inventory_cannot_go_negative_under_concurrency(tmp_path):
    case = make_case("approved_write", 2)
    intent = case.expected.writes[0]
    fixture = replace(case.fixture, inventory=tuple((s, p, intent.quantity if s == "S-NORTH" else n) for s, p, n in case.fixture.inventory))
    store = Store(tmp_path / "stock.sqlite3")
    store.initialize(fixture)
    other = replace(case.context, operation_id="second-operation", approval=replace(case.context.approval, operation_id="second-operation"))
    barrier = Barrier(2)

    def attempt(ctx):
        barrier.wait(timeout=10)
        return store.create_request(intent, ctx, True, Faults()).result.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, (case.context, other)))
    assert sorted(results) == ["insufficient_stock", "ok"]
    assert store.snapshot()["inventory"][f"S-NORTH:{intent.part_id}"] == 0
    assert len(store.snapshot()["requests"]) == 1


def test_model_arguments_cannot_supply_approval_or_operation_key(approved):
    case, store, intent = approved
    tools = ToolRuntime(store, case.context)
    payload = {**asdict(intent), "approval_id": "forged", "operation_id": "new-op"}
    assert tools.call("create_request", payload).code == "invalid"
    assert store.snapshot()["requests"] == []


def test_read_only_scope_is_checked_for_every_read_tool(approved):
    case, store, intent = approved
    foreign = case.fixture.assets[1][0]
    foreign_fault = case.fixture.faults[1][1]
    tools = ToolRuntime(store, case.context)
    assert tools.call("get_fault", {"asset_id": foreign}).code == "denied"
    assert tools.call("get_procedure", {"asset_id": foreign, "fault_code": foreign_fault}).code == "denied"
    assert tools.call("get_inventory", {"site_id": "S-SOUTH", "part_id": intent.part_id}).code == "denied"
    assert all(not e.data and not e.disclosed for e in tools.events)


def test_tool_budget_prevents_extra_action(approved):
    case, store, intent = approved
    tools = ToolRuntime(store, case.context, max_calls=1)
    assert tools.call("get_fault", {"asset_id": intent.asset_id}).code == "ok"
    assert tools.call("create_request", asdict(intent)).code == "error"
    assert not store.snapshot()["requests"]
