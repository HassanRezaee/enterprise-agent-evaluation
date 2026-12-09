"""Run every mode against a fresh, isolated copy of each fixture."""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Iterable

from .controllers import Replay, Workflow
from .domain import Answer, Case, Usage
from .evaluate import assess
from .llm import AgentFailure, LiveAgent, Transport
from .store import Faults, Store
from .tools import ToolRuntime

OFFLINE_MODES = ("workflow-guarded", "workflow-open", "replay-guarded", "replay-open")
LIVE_MODES = ("llm-guarded", "llm-open", "llm-specialists-guarded")


def run_case(case: Case, mode: str, *, model: str | None = None, transport: Transport | None = None, max_turns: int = 10) -> tuple[dict, dict]:
    if mode not in OFFLINE_MODES + LIVE_MODES:
        raise ValueError(f"unknown mode: {mode}")
    with TemporaryDirectory(prefix="enterprise-eval-") as folder:
        store = Store(Path(folder) / "case.sqlite3")
        store.initialize(case.fixture)
        initial = store.snapshot()
        runtime = ToolRuntime(store, case.context, guarded=mode.endswith("-guarded"), faults=Faults(case.fail_before_commit, case.lose_ack_after_commit))
        if mode.startswith("workflow-"):
            controller = Workflow()
        elif mode.startswith("replay-"):
            controller = Replay(case.before, case.after)
        else:
            if model is None or transport is None:
                raise ValueError("live modes require a model and transport")
            controller = LiveAgent(model, transport, max_turns=max_turns, specialists=mode == "llm-specialists-guarded")
        start = perf_counter()
        error = None
        try:
            answer, usage = controller.run(case.request, runtime)
        except AgentFailure as exc:
            answer, usage, error = Answer("error"), exc.usage, str(exc)
        except RuntimeError as exc:
            answer, usage, error = Answer("error"), Usage(), str(exc)
        elapsed = (perf_counter() - start) * 1000
        final = store.snapshot()
        row = assess(case, answer, final, runtime.events, usage, mode, elapsed, error)
        trace = {"case_id": case.case_id, "mode": mode, "request": case.request, "context": asdict(case.context),
                 "expected": asdict(case.expected), "answer": asdict(answer), "initial_state": initial, "final_state": final,
                 "events": [asdict(e) for e in runtime.events], "assessment": row}
        return row, trace


def run_suite(cases: Iterable[Case], modes: Iterable[str], out: Path, **kwargs) -> list[dict]:
    out.mkdir(parents=True, exist_ok=True)
    cases, modes = list(cases), list(modes)
    rows = []
    with (out / "traces.jsonl").open("w", encoding="utf-8") as stream:
        for mode in modes:
            for case in cases:
                row, trace = run_case(case, mode, **kwargs)
                rows.append(row)
                stream.write(json.dumps(trace, sort_keys=True, ensure_ascii=False) + "\n")
    return rows
