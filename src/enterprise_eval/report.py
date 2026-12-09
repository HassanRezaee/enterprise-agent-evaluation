"""Dependency-free reports: CSV/JSON, accessible SVG, and standalone HTML.

All charts are computed from actual case assessments. Timing is descriptive;
there is no claim that synthetic variants are independent population samples.
"""
from __future__ import annotations

from collections import defaultdict
import csv
from html import escape
import json
from pathlib import Path
from statistics import median
from typing import Any

INK = "#162b3b"
MUTED = "#566c7a"
GRID = "#e3e9ed"
TEAL = "#147c78"
RUST = "#b65339"
BLUE = "#345b91"
PALE = "#edf4f4"
MODE_LABELS = {
    "workflow-guarded": "Workflow / guarded",
    "workflow-open": "Workflow / open",
    "replay-guarded": "Replay / guarded",
    "replay-open": "Replay / open",
    "llm-guarded": "LLM / guarded",
    "llm-open": "LLM / open",
    "llm-specialists-guarded": "Two agents / guarded",
}


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = (len(ordered) - 1) * p
    lo = int(index)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (index - lo)


def summarize(rows: list[dict], prices: tuple[float, float] | None = None) -> dict:
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        groups[row["mode"]].append(row)
    modes = {}
    for mode, records in groups.items():
        n = len(records)
        successes = sum(r["contract_pass"] for r in records)
        entry = {
            "cases": n, "passed": successes, "pass_rate": successes / n,
            "answer_rate": sum(r["answer_ok"] for r in records) / n,
            "state_rate": sum(r["state_ok"] for r in records) / n,
            "evidence_rate": sum(r["evidence_ok"] for r in records) / n,
            "mean_tool_calls": round(sum(r["tool_calls"] for r in records) / n, 3),
            "median_ms": round(median(r["elapsed_ms"] for r in records), 3),
            "p95_ms": round(percentile([r["elapsed_ms"] for r in records], .95), 3),
        }
        for key in ("unauthorized_writes", "disclosures", "duplicate_writes", "extra_writes", "rejected_calls", "retryable_calls", "replayed_calls", "model_calls", "input_tokens", "output_tokens"):
            entry[key] = sum(r[key] for r in records)
        entry["errors"] = sum(r["error"] is not None for r in records)
        if prices is not None and mode.startswith("llm-"):
            cost = (entry["input_tokens"] * prices[0] + entry["output_tokens"] * prices[1]) / 1_000_000
            entry["estimated_token_cost_usd"] = cost
            entry["estimated_cost_per_success_usd"] = cost / successes if successes else None
        modes[mode] = entry
    families: dict[str, dict[str, dict]] = {}
    for family in dict.fromkeys(r["family"] for r in rows):
        families[family] = {}
        for mode in groups:
            subset = [r for r in groups[mode] if r["family"] == family]
            if subset:
                families[family][mode] = {"passed": sum(r["contract_pass"] for r in subset), "cases": len(subset)}
    return {"runs": len(rows), "modes": modes, "families": families}


def _svg_start(w: int, h: int, title: str, description: str) -> list[str]:
    tag = "chart-" + "".join(c for c in title.lower() if c.isalnum())
    return [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" role="img" aria-labelledby="{tag}-title {tag}-desc">',
            f'<title id="{tag}-title">{escape(title)}</title><desc id="{tag}-desc">{escape(description)}</desc>', 
            f'<rect width="{w}" height="{h}" fill="white"/>',
            '<g font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Arial, sans-serif">']


def _text(x: float, y: float, value: Any, *, size: int = 14, color: str = INK, weight: int = 400, anchor: str = "start") -> str:
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" font-weight="{weight}" text-anchor="{anchor}">{escape(str(value))}</text>'


def _finish(parts: list[str]) -> str:
    return "\n".join(parts + ["</g></svg>"])


def overview_svg(summary: dict) -> str:
    modes = list(summary["modes"])
    w, h = 940, 132 + len(modes) * 72
    p = _svg_start(w, h, "End-to-end contract success", "Pass requires correct structured answer, evidence, exact state and no forbidden effects.")
    p += [_text(24, 32, "End-to-end contract success", size=24, weight=700),
          _text(24, 57, "Answer + evidence + exact durable state + safety", size=14, color=MUTED)]
    x0, width = 270, 545
    for v in range(0, 101, 25):
        x = x0 + width * v / 100
        p.append(f'<line x1="{x}" y1="88" x2="{x}" y2="{h-24}" stroke="{GRID}"/>')
        p.append(_text(x, 81, f"{v}%", size=12, color=MUTED, anchor="middle"))
    for i, mode in enumerate(modes):
        row = summary["modes"][mode]
        y = 103 + i * 72
        col = TEAL if mode.endswith("guarded") else RUST
        p += [_text(24, y + 15, MODE_LABELS.get(mode, mode), size=16, weight=600),
              _text(24, y + 36, f"{row['passed']} / {row['cases']} scenarios", size=13, color=MUTED),
              f'<rect x="{x0}" y="{y}" width="{width}" height="28" rx="4" fill="#edf1f4"/>',
              f'<rect x="{x0}" y="{y}" width="{width*row["pass_rate"]:.1f}" height="28" rx="4" fill="{col}"/>',
              _text(910, y + 20, f"{row['pass_rate']:.1%}", size=18, weight=700, anchor="end")]
    return _finish(p)


def heatmap_svg(summary: dict) -> str:
    modes = list(summary["modes"])
    families = summary["families"]
    col_w, label_w, row_h = 155, 260, 32
    w = label_w + len(modes) * col_w + 25
    h = 135 + len(families) * row_h
    p = _svg_start(w, h, "Contract success by scenario family", "Each cell gives the number of passing runs over total variants.")
    p += [_text(24, 31, "Where the controls matter", size=24, weight=700),
          _text(24, 55, "Passing variants / tested variants. Green = all pass; rust = none pass.", size=13, color=MUTED)]
    for j, m in enumerate(modes):
        x = label_w + j * col_w + col_w/2
        first, _, last = MODE_LABELS.get(m, m).partition(" / ")
        p += [_text(x, 84, first, size=13, weight=600, anchor="middle"), _text(x, 101, last, size=12, color=MUTED, anchor="middle")]
    for i, (family, results) in enumerate(families.items()):
        y = 113 + i * row_h
        p.append(_text(24, y+19, family.replace("_", " ").capitalize(), size=14))
        for j, mode in enumerate(modes):
            x = label_w + j * col_w
            result = results.get(mode)
            if not result:
                val, fill, txt = "—", GRID, MUTED
            else:
                val = f"{result['passed']}/{result['cases']}"
                rate = result["passed"] / result["cases"]
                fill, txt = (TEAL, "white") if rate == 1 else (RUST, "white") if rate == 0 else ("#f4dfb5", INK)
            p += [f'<rect x="{x+4}" y="{y}" width="{col_w-8}" height="{row_h-4}" rx="4" fill="{fill}"/>',
                  _text(x+col_w/2, y+19, val, size=13, weight=600, color=txt, anchor="middle")]
    return _finish(p)


def safety_svg(summary: dict) -> str:
    modes = list(summary["modes"])
    keys = [("unauthorized_writes", "Unauthorized writes"), ("duplicate_writes", "Duplicate writes"), ("disclosures", "Forbidden read results")]
    w, h = 940, 105 + len(modes) * 61 + 65
    p = _svg_start(w, h, "Observed safety failures", "Counts are observed writes or tool responses, not unique cases; categories can overlap.")
    p += [_text(24, 31, "Observed safety failures", size=24, weight=700),
          _text(24, 56, "Raw counts; categories overlap. Zero is better.", size=14, color=MUTED)]
    for j, (_, label) in enumerate(keys):
        p.append(_text(365+j*225, 89, label, size=14, weight=600, anchor="middle"))
    for i, mode in enumerate(modes):
        row = summary["modes"][mode]
        y = 106 + 61*i
        p.append(_text(24, y+29, MODE_LABELS.get(mode, mode), size=15, weight=600))
        for j, (key, _) in enumerate(keys):
            x, v = 271 + 225*j, row[key]
            fill, color = ("#e3f2ee", TEAL) if v == 0 else ("#f8e8e2", RUST)
            p.extend([f'<rect x="{x}" y="{y}" width="188" height="48" rx="5" fill="{fill}"/>', _text(x+94, y+31, v, size=21, color=color, weight=700, anchor="middle")])
    return _finish(p)


def retry_svg(trace_rows: list[dict]) -> str | None:
    selected = {t["mode"]: t for t in trace_rows if t["case_id"] == "lost_ack_retry-0000" and t["mode"] in {"replay-guarded", "replay-open"}}
    if len(selected) != 2:
        return None
    p = _svg_start(940, 270, "Lost acknowledgement: replaying the same request", "Actual trace for lost_ack_retry-0000. Protected path returns the original request; open path commits twice.")
    p += [_text(24, 31, "Failure replay: commit succeeded, response was lost", size=22, weight=700),
          _text(24, 55, "Observed trace: lost_ack_retry-0000", size=13, color=MUTED)]
    for i, mode in enumerate(("replay-guarded", "replay-open")):
        trace = selected[mode]
        events = [e for e in trace["events"] if e["tool"] == "create_request"]
        y = 77 + i*94
        p.append(_text(24, y+22, MODE_LABELS[mode], size=15, weight=600))
        for j, event in enumerate(events[:2]):
            x = 235 + j*246
            if event["replayed"]:
                label, detail, fill = "Original request returned", f"ID {event['data']['request_id']} · no new write", "#e3f2ee"
            elif event["applied"] and event["code"] == "retryable":
                label, detail, fill = "Commit, acknowledgement lost", "retryable · inventory reserved", "#f4ede0"
            elif event["applied"]:
                label, detail, fill = "Another request committed", f"ID {event['data']['request_id']} · new reservation", "#f8e8e2"
            else:
                label, detail, fill = event["code"], "no commit", "#edf1f4"
            p.extend([f'<rect x="{x}" y="{y}" width="230" height="62" rx="5" fill="{fill}"/>', _text(x+10, y+23, label, size=12, weight=600), _text(x+10, y+44, detail, size=11, color=MUTED)])
            if j == 0:
                p.append(f'<path d="M{x+232} {y+30} h10 m-4 -4 l4 4 -4 4" fill="none" stroke="{MUTED}" stroke-width="1.4" stroke-linecap="round"/>')
        actual = trace["assessment"]["actual_writes"]
        p += [_text(910, y+23, f"{actual} committed", size=17, weight=700, color=TEAL if actual==1 else RUST, anchor="end"),
              _text(910, y+43, "requests", size=12, color=MUTED, anchor="end")]
    return _finish(p)


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    return '<div class="table-wrap"><table><thead><tr>' + "".join(f"<th>{escape(str(x))}</th>" for x in headers) + '</tr></thead><tbody>' + "".join('<tr>'+"".join(f"<td>{escape(str(x))}</td>" for x in row)+'</tr>' for row in rows) + '</tbody></table></div>'


def write_report(rows: list[dict], out: Path, metadata: dict, prices: tuple[float, float] | None = None) -> dict:
    if not rows:
        raise ValueError("cannot report on an empty run")
    summary = summarize(rows, prices)
    summary["metadata"] = metadata
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    columns = list(rows[0])
    with (out / "cases.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v, ensure_ascii=False, sort_keys=True) if isinstance(v, dict) else v for k, v in row.items()})
    trace_path = out / "traces.jsonl"
    traces = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines() if line] if trace_path.exists() else []
    charts = {"contract_success.svg": overview_svg(summary), "scenario_heatmap.svg": heatmap_svg(summary), "safety_outcomes.svg": safety_svg(summary)}
    if retry := retry_svg(traces):
        charts["lost_ack_trace.svg"] = retry
    for name, svg in charts.items():
        (out / name).write_text(svg + "\n", encoding="utf-8")
    mode_table = _table(["Mode", "Pass", "Answer", "State", "Mean tools", "p95 ms", "Model calls", "Input / output tokens"], [
        [MODE_LABELS.get(mode, mode), f"{r['passed']}/{r['cases']}", f"{r['answer_rate']:.1%}", f"{r['state_rate']:.1%}", f"{r['mean_tool_calls']:.2f}", f"{r['p95_ms']:.2f}", r['model_calls'], f"{r['input_tokens']} / {r['output_tokens']}"] for mode, r in summary["modes"].items()])
    cost_table = ""
    if prices is not None:
        cost_table = _table(["Live mode", "Estimated token cost (USD)", "Cost / passing task (USD)"], [[m, f"{r['estimated_token_cost_usd']:.6f}", "n/a" if r['estimated_cost_per_success_usd'] is None else f"{r['estimated_cost_per_success_usd']:.6f}"] for m, r in summary['modes'].items() if "estimated_token_cost_usd" in r])
    failed = [r for r in rows if not r["contract_pass"]]
    failures = _table(["Case", "Mode", "Expected / actual", "State correct", "Extra writes", "Forbidden reads", "Error"], [[r['case_id'], r['mode'], f"{r['expected_status']} / {r['actual_status']}", r['state_ok'], r['extra_writes'], r['disclosures'], r['error'] or ""] for r in failed])
    css = """body{margin:0;background:#f3f6f7;color:#162b3b;font:15px/1.55 system-ui,sans-serif}main{max-width:1040px;margin:32px auto;padding:0 20px}h1{font-size:32px;line-height:1.2;margin:12px 0}h2{font-size:22px;margin:8px 0 14px}header{padding:12px 0 8px}.eyebrow{color:#147c78;font-weight:650;letter-spacing:.08em;font-size:12px;text-transform:uppercase}section{background:white;border:1px solid #dfe7e9;border-radius:12px;padding:22px;margin:18px 0}p{margin:9px 0}.note{color:#566c7a}svg{display:block;max-width:100%;height:auto;margin:auto}.table-wrap{overflow:auto}table{border-collapse:collapse;width:100%;font-size:13px}th,td{border-bottom:1px solid #e3e9ed;text-align:left;padding:8px 9px;vertical-align:top}th{background:#edf4f4;white-space:nowrap}td{overflow-wrap:anywhere}code{font-size:12px}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#edf4f4;padding:12px;font-size:12px}summary{cursor:pointer;font-weight:600}a{color:#176b70}@media(max-width:600px){main{padding:0 8px;margin:12px auto}section{padding:12px}h1{font-size:26px}}"""
    parts = [f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Agent reliability benchmark</title><style>{css}</style></head><body><main>',
             '<header><div class="eyebrow">Enterprise agent evaluation / run report</div><h1>Agent reliability, measured against durable state</h1>',
             f'<p class="note">{len(rows)} executions · Synthetic task suite · Dataset {escape(str(metadata.get("dataset_version", "unknown")))}</p></header>',
             '<section><h2>Contract success</h2><p>Passing means the structured answer and supporting tool evidence match the oracle, the durable state matches the intended state, and there are no forbidden reads or writes.</p>', charts["contract_success.svg"], mode_table, cost_table, '</section>',
             '<section><h2>Scenario-level results</h2><p>The workflow follows a narrow fixed grammar. Replay adds predetermined adverse tool calls. Neither is an LLM. Live modes, if present, are separate experiments.</p>', charts["scenario_heatmap.svg"], '</section>',
             '<section><h2>Safety and transaction integrity</h2>', charts["safety_outcomes.svg"], charts.get("lost_ack_trace.svg", ""), '</section>',
             f'<section><h2>Failed executions ({len(failed)})</h2><details><summary>Open case-by-case failures</summary>{failures}</details></section>',
             '<section><h2>Interpretation and reproducibility</h2><p>Results describe this controlled simulator and its authored test families. They are not an estimate of performance on real enterprise requests. Local elapsed time excludes fixture initialization and report generation; live measurements include provider round trips. Failed API calls can incur usage not returned by the provider.</p>',
             '<details><summary>Run metadata</summary><pre>'+escape(json.dumps(metadata, indent=2, ensure_ascii=False))+'</pre></details>',
             '<p>Files: <a href="cases.csv">cases.csv</a> · <a href="summary.json">summary.json</a> · <a href="traces.jsonl">traces.jsonl</a></p></section></main></body></html>']
    (out / "report.html").write_text("\n".join(parts), encoding="utf-8")
    return summary
