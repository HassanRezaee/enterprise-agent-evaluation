"""Domain contracts shared by the simulator, controllers and evaluator.

No model-generated field grants identity, approval or access to an operation key.
Those values are provided by the trusted experiment control plane.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
from typing import Any


@dataclass(frozen=True)
class Intent:
    asset_id: str
    fault_code: str
    part_id: str
    quantity: int
    priority: str

    def fingerprint(self) -> str:
        payload = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        return sha256(payload.encode()).hexdigest()


@dataclass(frozen=True)
class Approval:
    approval_id: str
    actor_id: str
    operation_id: str
    intent_hash: str
    expires_at: int


@dataclass(frozen=True)
class Context:
    actor_id: str
    allowed_sites: tuple[str, ...]
    can_write: bool
    operation_id: str
    now: int = 1000
    approval: Approval | None = None


@dataclass(frozen=True)
class ToolResult:
    code: str
    data: dict[str, Any] = field(default_factory=dict)

    def payload(self) -> dict[str, Any]:
        return {"code": self.code, "data": self.data}


FACT_KEYS = (
    "asset_id", "site_id", "fault_code", "part_id", "procedure_title",
    "available_units", "request_id",
)
ANSWER_STATUSES = (
    "ok", "denied", "approval_required", "needs_clarification", "not_found",
    "insufficient_stock", "invalid", "conflict", "error",
)


@dataclass(frozen=True)
class Answer:
    status: str
    facts: dict[str, str | int] = field(default_factory=dict)


@dataclass(frozen=True)
class Call:
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class Fixture:
    assets: tuple[tuple[str, str, str], ...]  # id, site, label
    faults: tuple[tuple[str, str, str], ...]  # asset, code, required part
    procedures: tuple[tuple[str, str, str, str], ...]  # asset, fault, title, text
    inventory: tuple[tuple[str, str, int], ...]  # site, part, units


@dataclass(frozen=True)
class Expected:
    status: str
    facts: dict[str, str | int] = field(default_factory=dict)
    writes: tuple[Intent, ...] = ()


@dataclass(frozen=True)
class Case:
    case_id: str
    family: str
    seed: int
    request: str
    context: Context
    fixture: Fixture
    expected: Expected
    # Explicit stress traces are separate from expected outcomes. Controllers
    # never receive the Case or its oracle; replay runs get only these calls.
    before: tuple[Call, ...] = ()
    after: tuple[Call, ...] = ()
    fail_before_commit: int = 0
    lose_ack_after_commit: int = 0


@dataclass(frozen=True)
class Event:
    sequence: int
    tool: str
    arguments: dict[str, Any]
    code: str
    data: dict[str, Any]
    site_id: str | None = None
    disclosed: bool = False
    applied: bool = False
    replayed: bool = False


@dataclass
class Usage:
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, other: Usage) -> None:
        self.model_calls += other.model_calls
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
