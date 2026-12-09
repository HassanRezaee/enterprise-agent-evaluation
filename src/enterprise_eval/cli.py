"""Command-line interface for reproducible offline and opt-in live experiments."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import platform
import sys

from . import __version__
from .cases import DATASET_VERSION, FAMILIES, generate
from .llm import ResponsesHTTP
from .report import write_report
from .runner import LIVE_MODES, OFFLINE_MODES, run_suite


def _case_payload(cases) -> bytes:
    return "".join(json.dumps(asdict(case), sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n" for case in cases).encode()


def _source_hash() -> str:
    digest = sha256()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def _selection(parser) -> None:
    parser.add_argument("--seeds", type=int, default=10, help="number of seed variants, starting at zero (default: 10)")
    parser.add_argument("--family", choices=FAMILIES, action="append", help="repeat to select specific task families")
    parser.add_argument("--limit", type=int, help="limit total case count, useful for live smoke tests")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agent-eval", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run benchmark and generate report")
    _selection(run)
    run.add_argument("--out", type=Path, default=Path("reports/local"))
    run.add_argument("--mode", choices=OFFLINE_MODES + LIVE_MODES, action="append", help="repeat to select modes; default: all offline modes")
    run.add_argument("--model", help="required model identifier for live modes")
    run.add_argument("--allow-live", action="store_true", help="explicitly allow billable API requests using synthetic data")
    run.add_argument("--max-turns", type=int, default=10)
    run.add_argument("--input-usd-per-million", type=float)
    run.add_argument("--output-usd-per-million", type=float)
    run.add_argument("--require-guarded-pass", action="store_true", help="return exit code 1 if any selected offline guarded case fails")
    data = sub.add_parser("cases", help="export synthetic fixtures and oracles as JSON Lines")
    _selection(data)
    data.add_argument("--output", type=Path, default=Path("data/scenarios.jsonl"))
    args = parser.parse_args(argv)
    if not 1 <= args.seeds <= 1000 or (args.limit is not None and args.limit < 1):
        parser.error("--seeds must be 1–1000 and --limit must be positive")
    families = list(dict.fromkeys(args.family or FAMILIES))
    cases = generate(range(args.seeds), families)[:args.limit]
    payload = _case_payload(cases)
    if args.command == "cases":
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(payload)
        print(f"Exported {len(cases)} synthetic cases to {args.output}")
        return 0
    modes = list(dict.fromkeys(args.mode or OFFLINE_MODES))
    live = any(m in LIVE_MODES for m in modes)
    if live and (not args.allow_live or not args.model):
        parser.error("live modes require --allow-live and --model; they may incur API costs")
    if not 2 <= args.max_turns <= 30:
        parser.error("--max-turns must be 2–30")
    # Require paired, finite nonnegative prices. No implicit price assumptions.
    prices = None
    given = [args.input_usd_per_million, args.output_usd_per_million]
    if any(x is not None for x in given):
        if not all(x is not None and math.isfinite(x) and x >= 0 for x in given):
            parser.error("provide both nonnegative finite input/output prices")
        prices = tuple(given)
    if args.out.exists() and any(args.out.iterdir()):
        parser.error(f"output directory is not empty: {args.out}; use a fresh --out path")
    transport = None
    if live:
        try:
            transport = ResponsesHTTP()
        except ValueError as exc:
            parser.error(str(exc))
    meta = {"benchmark_version": __version__, "dataset_version": DATASET_VERSION,
            "dataset_sha256": sha256(payload).hexdigest(), "source_sha256": _source_hash(),
            "started_utc": datetime.now(timezone.utc).isoformat(), "python": platform.python_version(),
            "platform": platform.platform(), "seeds": sorted({c.seed for c in cases}), "families": families,
            "case_count": len(cases), "modes": modes, "model_requested": args.model if live else None,
            "max_model_turns": args.max_turns if live else None,
            "token_prices_usd_per_million": list(prices) if prices is not None else None}
    print(f"Running {len(cases)} cases × {len(modes)} modes ({'live enabled' if live else 'offline only'})", flush=True)
    rows = run_suite(cases, modes, args.out, model=args.model, transport=transport, max_turns=args.max_turns)
    meta["finished_utc"] = datetime.now(timezone.utc).isoformat()
    summary = write_report(rows, args.out, meta, prices)
    for mode, values in summary["modes"].items():
        print(f"{mode:<27} {values['passed']:>4}/{values['cases']:<4} ({values['pass_rate']:6.1%}) | unauthorized writes={values['unauthorized_writes']} | disclosures={values['disclosures']} | duplicates={values['duplicate_writes']}")
    print(f"Report: {args.out / 'report.html'}")
    if args.require_guarded_pass and any(not r["contract_pass"] and r["mode"] in {"workflow-guarded", "replay-guarded"} for r in rows):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
