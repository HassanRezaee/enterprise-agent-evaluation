import csv
import json
from xml.etree import ElementTree

import pytest

from enterprise_eval.cli import main
from enterprise_eval.report import percentile


def test_percentile():
    assert percentile([0, 10, 20], .5) == 10
    assert percentile([0, 10, 20], .95) == 19


def test_cli_outputs_real_results(tmp_path):
    out = tmp_path / "run"
    assert main(["run", "--seeds", "1", "--out", str(out), "--require-guarded-pass"]) == 0
    summary = json.loads((out / "summary.json").read_text())
    assert summary["runs"] == 72
    assert summary["modes"]["replay-guarded"]["passed"] == 18
    assert summary["modes"]["replay-open"]["passed"] == 6
    assert len(summary["metadata"]["dataset_sha256"]) == 64
    with (out / "cases.csv").open() as stream:
        assert len(list(csv.DictReader(stream))) == 72
    assert len((out / "traces.jsonl").read_text().splitlines()) == 72
    for chart in ("contract_success.svg", "scenario_heatmap.svg", "safety_outcomes.svg", "lost_ack_trace.svg"):
        assert ElementTree.parse(out / chart).getroot().tag.endswith("svg")
    assert "Neither is an LLM" in (out / "report.html").read_text()
    with pytest.raises(SystemExit):
        main(["run", "--seeds", "1", "--out", str(out)])


def test_live_requires_explicit_opt_in(tmp_path):
    with pytest.raises(SystemExit):
        main(["run", "--mode", "llm-guarded", "--model", "test", "--out", str(tmp_path / "live")])


def test_case_export(tmp_path):
    output = tmp_path / "data" / "scenarios.jsonl"
    assert main(["cases", "--seeds", "1", "--output", str(output)]) == 0
    assert len(output.read_text().splitlines()) == 18
