"""Tests of the operations, as PERD calls them."""

import asyncio
import json
from pathlib import Path

import pytest
from perd_worker import WorkflowData

import workflow

ROOT = Path(__file__).resolve().parents[1]


def collect(stream):
    async def run():
        return [item async for item in stream]

    return asyncio.run(run())


async def items(values):
    for value in values:
        yield value


def types_of(name):
    return workflow.workflow.ops[name].output_item_types


def test_the_six_operations_are_registered():
    assert sorted(workflow.workflow.ops) == ["ask", "ask_many", "benchmark", "brief", "evaluate", "ledger"]


def test_ask_streams_an_answer_figures_and_verified_citations():
    rows = collect(workflow.ask())
    assert all(tuple(type(v) for v in row) == types_of("ask") for row in rows)
    kinds = [row[0] for row in rows]
    assert kinds[0] == "status" and kinds[-1] == "check"
    answer = next(row for row in rows if row[0] == "answer")
    assert answer[2] == "answered" and answer[1].startswith("20 NPT entries on 10 wells")
    figures = {row[1]: row[4] for row in rows if row[0] == "figure"}
    assert figures["NPT hours"] == pytest.approx(280.5) and figures["Wells"] == 10
    check = rows[-1]
    assert check[1] == "Citations checked word for word" and check[4] == kinds.count("citation")


def test_ask_reads_the_users_report_archive():
    data = WorkflowData.from_records(json.loads((ROOT / "examples" / "alt-template.json").read_text()))
    rows = collect(workflow.ask(question="What caused stuck pipe on Marrow Deep wells?", data=data))
    assert rows[0][0] == "status" and "Read 4 reports" in rows[0][1]
    assert json.loads(next(row for row in rows if row[0] == "fields")[1]) == {"Marrow Deep": ["MRD-201", "MRD-202", "MRD-203"]}
    assert rows[-1][1] == "Citations checked word for word"


def test_ask_names_a_wrong_record():
    data = WorkflowData.from_records([{"name": "notes.exe", "text": "x"}])
    with pytest.raises(ValueError, match="extension .exe"):
        collect(workflow.ask(data=data))


def test_ask_refuses_an_empty_question():
    with pytest.raises(ValueError, match="empty"):
        collect(workflow.ask(question=" "))


def test_brief_streams_risks_and_a_verified_markdown_brief():
    rows = collect(workflow.brief())
    assert all(tuple(type(v) for v in row) == types_of("brief") for row in rows)
    summary = next(row for row in rows if row[0] == "summary")
    assert summary[1:3] == ("ORD-NEXT", "Orrindale") and summary[5] == pytest.approx(32.9) and summary[7] == 28
    risks = [row for row in rows if row[0] == "risk"]
    assert [row[4] for row in risks] == [1.0, 2.0, 3.0]
    check = next(row for row in rows if row[0] == "check")
    assert check[1] == "all citations verbatim" and check[4] == 21
    assert rows[-1][0] == "markdown"


def test_brief_names_an_unknown_field():
    with pytest.raises(ValueError, match="no field 'Atlantis'"):
        collect(workflow.brief(field="Atlantis"))


def test_brief_refuses_a_wrong_depth():
    with pytest.raises(ValueError, match="td_m"):
        collect(workflow.brief(td_m=5.0))


def test_evaluate_streams_cases_and_summaries():
    rows = collect(workflow.evaluate(seeds="42", suites="verifier-faults"))
    assert all(tuple(type(v) for v in row) == types_of("evaluate") for row in rows)
    cases = [row for row in rows if row[0] == "case"]
    assert len(cases) == 5 and all(row[5] == 1.0 for row in cases)
    summary = next(row for row in rows if row[0] == "summary")
    assert summary[1:3] == ("verifier-faults", "5/5 passed")


def test_evaluate_refuses_unknown_suites():
    with pytest.raises(ValueError, match="suites are"):
        collect(workflow.evaluate(suites="everything"))


def test_ask_many_answers_each_question():
    out = collect(workflow.ask_many(items(["What caused stuck pipe on Orrindale wells?", ("What happened on well XYZ-999?",), ""])))
    assert [row[0] for row in out] == ["What caused stuck pipe on Orrindale wells?", "What happened on well XYZ-999?", ""]
    assert out[0][2] > 0 and out[0][3] is True
    assert out[1][2] == 0


def test_ledger_totals_rows_by_code():
    rows = [("A-1", "2024-01-02", "STUCK_PIPE", 12.0), ("B-2", "2024-02-01", "LOST_CIRCULATION", 6.0)]
    out = json.loads(asyncio.run(workflow.ledger(items(rows), spread_rate=24000.0)))
    assert out["summary"]["hours"] == pytest.approx(18.0)
    assert {r["key"]: r["cost_usd"] for r in out["by_code"]} == {"STUCK_PIPE": 12000.0, "LOST_CIRCULATION": 6000.0}


def test_ledger_names_a_short_row():
    with pytest.raises(ValueError, match="four values"):
        asyncio.run(workflow.ledger(items([("A-1", "2024-01-02")])))


def test_the_result_layouts_render_without_and_with_outputs():
    from perdlit._runs import Run
    from perdlit.results import check_results, render

    assert len(check_results(workflow.workflow)) == 3
    layout = next(layout for layout in workflow.workflow.results if layout.operation == "brief")
    run = Run(id="r", button_id="b", label="brief", state="done", outputs=collect(workflow.brief()))
    document = json.loads(render(layout, run))
    assert document["title"] == "Offset-well risk brief" and len(document["visuals"]) == 6
