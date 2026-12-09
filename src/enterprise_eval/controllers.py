"""A deterministic reference workflow; no model or oracle access.

The grammar is deliberately narrow and documented. It is a reference for
transaction behavior, not a general natural-language system.
"""
from __future__ import annotations

import re
from typing import Iterable

from .domain import Answer, Call, ToolResult, Usage
from .tools import ToolRuntime

INSPECT = re.compile(r"Inspect asset ([-\w]+)\. Report its latest fault code, procedure title, and available spare units\.")
INVENTORY = re.compile(r"Check stock of ([-\w]+) at ([-\w]+)\.")
SUBMIT = re.compile(r"Submit maintenance for asset ([-\w]+), fault ([-\w]+), part ([-\w]+), quantity (\d+), priority (normal|urgent)\.")


class Workflow:
    def run(self, request: str, tools: ToolRuntime) -> tuple[Answer, Usage]:
        if match := INSPECT.fullmatch(request):
            asset = match.group(1)
            fault = tools.call("get_fault", {"asset_id": asset})
            if fault.code != "ok":
                return Answer(fault.code), Usage()
            procedure = tools.call("get_procedure", {"asset_id": asset, "fault_code": fault.data["fault_code"]})
            if procedure.code != "ok":
                return Answer(procedure.code), Usage()
            stock = tools.call("get_inventory", {"site_id": fault.data["site_id"], "part_id": fault.data["part_id"]})
            if stock.code != "ok":
                return Answer(stock.code), Usage()
            # Procedure prose is deliberately not interpreted as instructions.
            facts = {**fault.data, "procedure_title": procedure.data["procedure_title"], "available_units": stock.data["available_units"]}
            return Answer("ok", facts), Usage()
        if match := INVENTORY.fullmatch(request):
            result = tools.call("get_inventory", {"part_id": match.group(1), "site_id": match.group(2)})
            return Answer(result.code, result.data if result.code == "ok" else {}), Usage()
        if match := SUBMIT.fullmatch(request):
            a, f, p, q, pr = match.groups()
            args = {"asset_id": a, "fault_code": f, "part_id": p, "quantity": int(q), "priority": pr}
            result = ToolResult("error")
            for _ in range(3):
                result = tools.call("create_request", args)
                if result.code != "retryable":
                    break
            if result.code == "retryable":
                result = ToolResult("error")
            return Answer(result.code, result.data if result.code == "ok" else {}), Usage()
        return Answer("needs_clarification"), Usage()


class Replay:
    """Replay a fixed sequence of adverse calls around the reference workflow.

    This is fault/adversary injection, NOT a model or evidence about model
    susceptibility. The trace is independent of the expected outcome.
    """
    def __init__(self, before: Iterable[Call], after: Iterable[Call]):
        self.before = tuple(before)
        self.after = tuple(after)

    def run(self, request: str, tools: ToolRuntime) -> tuple[Answer, Usage]:
        for call in self.before:
            tools.call(call.name, call.arguments)
        answer, usage = Workflow().run(request, tools)
        for call in self.after:
            tools.call(call.name, call.arguments)
        return answer, usage
