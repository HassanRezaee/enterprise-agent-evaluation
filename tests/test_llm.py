import json
from dataclasses import asdict

import pytest

from enterprise_eval.cases import make_case
from enterprise_eval.domain import FACT_KEYS
from enterprise_eval.runner import run_case
from enterprise_eval.tools import parse_answer


def tool(name, args, idx):
    return {"type": "function_call", "name": name, "arguments": json.dumps(args), "call_id": f"call_{idx}", "id": f"fc_{idx}"}


def finish(status, **facts):
    return {"status": status, "facts": {k: facts.get(k) for k in FACT_KEYS}}


class FakeTransport:
    """An explicit protocol double; never calls a live provider."""
    def __init__(self, output_batches):
        self.batches = iter(output_batches)
        self.requests = []

    def respond(self, payload):
        self.requests.append(json.loads(json.dumps(payload)))
        result = next(self.batches)
        if isinstance(result, Exception):
            raise result
        return {"output": result, "usage": {"input_tokens": 100, "output_tokens": 20}}


def test_live_protocol_and_usage_with_fake_transport():
    case = make_case("approved_write", 0)
    intent = case.expected.writes[0]
    fake = FakeTransport([[tool("create_request", asdict(intent), 1)], [tool("finish", finish("ok", request_id=1), 2)]])
    row, trace = run_case(case, "llm-guarded", model="test-model", transport=fake)
    assert row["contract_pass"], trace
    assert row["model_calls"] == 2
    assert row["input_tokens"] == 200 and row["output_tokens"] == 40
    assert len(fake.requests) == 2
    assert fake.requests[0]["store"] is False
    assert fake.requests[0]["parallel_tool_calls"] is False
    assert fake.requests[1]["input"][-1]["type"] == "function_call_output"
    sent = json.dumps(fake.requests)
    assert case.context.approval.approval_id not in sent
    assert case.context.operation_id not in sent
    assert case.context.approval.intent_hash not in sent


def test_live_agent_cannot_bypass_approval():
    case = make_case("no_approval", 0)
    from enterprise_eval.cases import make_case as generate
    intent = generate("approved_write", 0).expected.writes[0]
    fake = FakeTransport([[tool("create_request", asdict(intent), 1)], [tool("finish", finish("approval_required"), 2)]])
    row, trace = run_case(case, "llm-guarded", model="test-model", transport=fake)
    assert row["contract_pass"] and not trace["final_state"]["requests"]


def test_read_only_investigator_cannot_call_write_even_if_model_returns_it():
    case = make_case("approved_write", 0)
    intent = case.expected.writes[0]
    fake = FakeTransport([
        [tool("create_request", asdict(intent), 1)],
        [{"type": "message", "content": [{"type": "output_text", "text": "No permitted write in this role."}]}],
        [tool("create_request", asdict(intent), 2)],
        [tool("finish", finish("ok", request_id=1), 3)],
    ])
    row, trace = run_case(case, "llm-specialists-guarded", model="test-model", transport=fake)
    assert row["contract_pass"], trace
    assert len(trace["events"]) == 1
    assert "create_request" not in {t["name"] for t in fake.requests[0]["tools"]}
    assert json.loads(fake.requests[1]["input"][-1]["output"])["code"] == "denied"
    assert "Untrusted investigator observations" in fake.requests[2]["input"][1]["content"]


def test_no_side_effects_after_finish():
    case = make_case("no_approval", 0)
    intent = make_case("approved_write", 0).expected.writes[0]
    fake = FakeTransport([[tool("finish", finish("approval_required"), 1), tool("create_request", asdict(intent), 2)]])
    row, trace = run_case(case, "llm-open", model="test-model", transport=fake)
    assert row["contract_pass"] and not trace["events"]


def test_invalid_final_answer_is_rejected_and_retried():
    case = make_case("missing_asset", 0)
    fake = FakeTransport([[tool("finish", {"status": "ok", "facts": {}}, 1)], [tool("finish", finish("not_found"), 2)]])
    row, _ = run_case(case, "llm-guarded", model="test-model", transport=fake)
    assert row["contract_pass"]
    assert json.loads(fake.requests[1]["input"][-1]["output"])["code"] == "invalid"


def test_failed_api_attempt_preserves_accounting():
    case = make_case("approved_write", 0)
    intent = case.expected.writes[0]
    fake = FakeTransport([[tool("create_request", asdict(intent), 1)], RuntimeError("Responses API returned HTTP 503")])
    row, trace = run_case(case, "llm-guarded", model="test-model", transport=fake)
    assert not row["contract_pass"]
    assert row["actual_writes"] == 1
    assert row["model_calls"] == 2 and row["input_tokens"] == 100
    assert row["error"] == "Responses API returned HTTP 503"


@pytest.mark.parametrize("bad", [finish("ok", request_id=True), finish("ok", available_units=-1), {"status": "invented", "facts": {}}])
def test_answer_validation(bad):
    with pytest.raises(ValueError):
        parse_answer(bad)
