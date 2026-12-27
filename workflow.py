"""Wellbrief as a PERD workflow.

The operations serve the offline drilling report assistant of Andrii Boiko. ``ask`` answers a question from a report archive with citations that are checked word for word against the reports. ``brief`` writes a pre-spud risk brief for a planned well from the offset wells of a field. ``evaluate`` runs the evaluation suites of the original on generated corpora, and ``benchmark`` compares the product's retrieval with plain BM25 and other simple rankers. ``ask_many`` answers a stream of questions, and ``ledger`` totals a stream of NPT ledger rows. The method itself lives in ``wellbrief_perd.py`` and ``src/wellbrief``.

No operation uses a language model or the network. The archive is the synthetic demo field of the original unless the user gives a file of report records.
"""

from __future__ import annotations

import asyncio
import json
import math
import threading
from collections.abc import AsyncIterator, Iterator
from typing import Any

from perd_worker import WorkflowData, WorkflowStreamInput, WorkflowStreamOutput, workflow

DEFAULT_SEED = 20260731
DEFAULT_QUESTION = 'What caused stuck pipe on Orrindale wells in the 17 1/2" section?'

AskRow = WorkflowStreamOutput[str, str, str, str, float]
Row = WorkflowStreamOutput[str, str, str, str, float, float, float, float]


async def _from_thread(items: Iterator[Any]) -> AsyncIterator[Any]:
    """Run a blocking iterator in a thread, so the worker stays responsive.

    The thread stops at its next item after the caller cancels the job.
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[Any] = asyncio.Queue()
    cancelled = threading.Event()
    finished = object()

    def work() -> None:
        try:
            for item in items:
                if cancelled.is_set():
                    return
                loop.call_soon_threadsafe(queue.put_nowait, item)
        finally:
            if not cancelled.is_set():
                loop.call_soon_threadsafe(queue.put_nowait, finished)

    task = asyncio.ensure_future(asyncio.to_thread(work))
    try:
        while (item := await queue.get()) is not finished:
            yield item
        await task  # raises the error of the thread, if any
    finally:
        cancelled.set()


def _num(value: Any) -> float:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return math.nan
    return value if math.isfinite(value) else math.nan


def _check_text(name: str, value: str, limit: int) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{name} must be text of at most {limit} characters.")
    return value


def _archive_rows(seed: int, field: str, data: WorkflowData | None, use: Any) -> Iterator[tuple]:
    """Build the archive, yield its status rows and then the rows of ``use(archive)``."""
    import time

    import wellbrief_perd as w

    started = time.monotonic()
    if data is None:
        archive = w.demo_archive(int(seed))
        yield ("status", f"Built the {archive.label}, {archive.documents():,} reports.", "", "", time.monotonic() - started)
        yield from use(archive)
        return
    with w.records_archive(data.records(), field) as archive:
        cov = archive.coverage
        skipped = cov.get("skipped", [])
        yield ("status", f"Read {cov.get('documents', 0):,} reports of {cov.get('files_seen', 0):,} files, {len(skipped)} skipped, {cov.get('npt_events', 0):,} NPT events.", "", "", time.monotonic() - started)
        for s in skipped[:50]:
            yield ("skipped", s["path"], s["reason"], "", 0.0)
        for e in cov.get("csv_row_errors", [])[:50]:
            yield ("skipped", "CSV row", e, "", 0.0)
        yield from use(archive)


def _ask_rows(archive: Any, question: str) -> Iterator[tuple]:
    import wellbrief_perd as w

    fields = archive.fields()
    yield ("fields", json.dumps(fields), "", "", float(len(fields)))
    r = w.answer(archive, question)
    yield ("answer", r["text"], "abstained" if r["abstained"] else "answered", r["query_plan"].get("summary", ""), float(len(r["citations"])))
    f = r.get("figures") or {}
    if f:
        yield ("figure", "NPT hours", f"{f['total_hours']:,.1f} h", "", _num(f["total_hours"]))
        yield ("figure", "NPT cost (USD)", f"${f['total_cost_usd']:,.0f}", f"at ${f['spread_rate']:,.0f} per day", _num(f["total_cost_usd"]))
        yield ("figure", "NPT events", f"{f['event_count']}", "", _num(f["event_count"]))
        yield ("figure", "Wells", f"{f['well_count']}", "", _num(f["well_count"]))
    for c in r["citations"]:
        yield ("citation", c["doc_id"], c["quote"], f"{c.get('well') or ''} {c.get('date') or ''}".strip(), _num(c.get("page") or 0))
    for m in r.get("mitigations", []):
        yield ("mitigation", m.get("text", ""), m.get("doc_id", ""), m.get("well", ""), 0.0)
    v = r["verification"]
    yield ("check", "Citations checked word for word" if v["ok"] else "Citation problems", "; ".join(v["problems"]), "", float(v["citations_checked"]))


@workflow.output_stream
async def ask(
    question: str = DEFAULT_QUESTION,
    seed: int = DEFAULT_SEED,
    field: str = "",
    data: WorkflowData = None,
) -> AskRow:
    """Answer a question from drilling reports with citations checked word for word.

    The archive is the synthetic demo field of the original for the corpus ``seed``, or the user's ``data``, a list of report records with the fields ``name`` and ``text`` (or ``base64`` for PDF and Word files). ``field`` names the field of reports whose header names none.

    The answers are rows of five fields, and field 0 names their kind.

    - ``("status", message, "", "", seconds)``
    - ``("skipped", file, reason, "", 0)``
    - ``("fields", JSON of the fields and their wells, "", "", number of fields)``
    - ``("answer", text, "answered" or "abstained", query plan, citations)``
    - ``("figure", label, value as text, note, value)``
    - ``("citation", document id, quote, well and date, page)``
    - ``("mitigation", text, document id, well, 0)``
    - ``("check", verdict, problems, "", citations checked)``
    """
    _check_text("question", question, 2000)
    _check_text("field", field, 200)
    if not question.strip():
        raise ValueError("The question is empty. Ask about a field, a well, a hole section or an NPT problem.")
    import wellbrief_perd as w

    w.check_seed(seed)
    async for row in _from_thread(_archive_rows(seed, field, data, lambda a: _ask_rows(a, question))):
        yield row


def _brief_rows(archive: Any, field: str, well: str, td_m: float, rig: str, mwd: str, spread_rate: float) -> Iterator[tuple]:
    import wellbrief_perd as w

    b = w.brief(archive, field, well, td_m, rig, mwd, spread_rate)
    risks = b["risks"]
    yield ("summary", b["well_name"], b["field_name"], f"{len(b['generated_from_wells'])} offset wells", _num(b["planned_td_m"]),
           _num(b["total_expected_npt_hours"]), _num(b["total_exposure_usd"]), float(len(b["generated_from_wells"])))
    for rank, r in enumerate(risks, 1):
        yield ("risk", r["title"], (r["mitigations"] or [""])[0], r.get("driver") or "", float(rank),
               _num(r["probability"]), _num(r["expected_npt_hours"]), _num(r["expected_cost_usd"]))
        yield ("detail", r["title"], f"{r['wells_affected']} of {r['wells_total']} wells", r.get("applies", ""), float(rank),
               _num(r["mean_npt_hours"]), _num(r["p90_npt_hours"]), _num(r["wells_affected"]))
        for m in r["mitigations"]:
            yield ("mitigation", r["title"], m, "", float(rank), 0.0, 0.0, 0.0)
        for c in r["citations"]:
            yield ("citation", r["title"], c["quote"], c["doc_id"], float(rank), 0.0, 0.0, 0.0)
    for code, hours in sorted(b.get("unavoidable_hours", {}).items()):
        yield ("unavoidable", code, "", "", 0.0, _num(hours), 0.0, 0.0)
    v = b["verification"]
    yield ("check", "all citations verbatim" if v.get("ok") else "citation problems", "; ".join(v.get("problems", [])), w.DISCLAIMER,
           _num(v.get("citations_checked", 0)), 0.0, 0.0, 0.0)
    yield ("markdown", b["markdown"], "", "", 0.0, 0.0, 0.0, 0.0)


@workflow.output_stream
async def brief(
    field: str = "Orrindale",
    well: str = "ORD-NEXT",
    td_m: float = 3100.0,
    rig: str = "",
    mwd: str = "",
    spread_rate: float = 0.0,
    seed: int = DEFAULT_SEED,
    default_field: str = "",
    data: WorkflowData = None,
) -> Row:
    """Write the pre-spud risk brief of a planned well from the offset wells of a field.

    The brief ranks the recurring NPT patterns of the field by expected hours, prices them at the spread rate in USD per day (the setting of 48,000 when ``spread_rate`` is 0) and quotes mitigations word for word from wells that avoided the problem. ``rig`` and ``mwd`` name the planned rig and MWD tool, and leave equipment risks of other rigs and tools out. ``default_field`` names the field of the user's reports whose header names none.

    - ``("summary", well, field, note, TD m, expected NPT h, exposure USD, offset wells)``
    - ``("risk", title, first mitigation, driver, rank, probability, expected h, expected USD)``
    - ``("detail", title, wells hit, applies, rank, mean h, P90 h, wells affected)``
    - ``("mitigation", title, text, "", rank, 0, 0, 0)``
    - ``("citation", title, quote, document id, rank, 0, 0, 0)``
    - ``("unavoidable", code, "", "", 0, hours, 0, 0)``
    - ``("check", verdict, problems, disclaimer, citations checked, 0, 0, 0)``
    - ``("markdown", brief as Markdown, "", "", 0, 0, 0, 0)``

    The status and skipped rows of ``ask`` come first, padded to eight fields.
    """
    for name, value in (("field", field), ("well", well), ("rig", rig), ("mwd", mwd), ("default_field", default_field)):
        _check_text(name, value, 200)
    if not (isinstance(td_m, (int, float)) and 100 <= td_m <= 15000):
        raise ValueError(f"td_m must lie between 100 and 15,000 m, not {td_m}.")
    import wellbrief_perd as w

    w.check_seed(seed)

    def pad(row: tuple) -> tuple:
        return row if len(row) == 8 else (row[0], row[1], row[2], row[3], row[4], 0.0, 0.0, 0.0)

    rows = _archive_rows(seed, default_field, data, lambda a: _brief_rows(a, field, well, float(td_m), rig, mwd, float(spread_rate)))
    async for row in _from_thread(pad(r) for r in rows):
        yield row


@workflow.result(brief, title="Offset-well risk brief", columns=12)
def brief_report(run):
    import perdlit as pl

    outputs = [o for o in (run.outputs or []) if isinstance(o, (list, tuple)) and o]
    summary = next((o for o in outputs if o[0] == "summary"), None)
    with pl.cell(1, 1, width=4, height=2):
        pl.metric("Expected NPT (h)", f"{summary[5]:,.1f}" if summary else "No run")
    with pl.cell(5, 1, width=4, height=2):
        pl.metric("Exposure (USD)", f"{summary[6]:,.0f}" if summary else "No run")
    with pl.cell(9, 1, width=4, height=2):
        pl.metric("Offset wells", int(summary[7]) if summary else "No run")
    with pl.cell(1, 3, width=12, height=6):
        pl.feed(run, fields=[4, 1, 5, 6, 7, 3, 2], where=(0, "risk"),
                labels=["Rank", "Risk", "Probability", "Expected h", "Expected USD", "Driver", "Mitigation"], empty="No risks.")
    with pl.cell(1, 9, width=12, height=5):
        pl.feed(run, fields=[1, 3, 2], where=(0, "citation"), labels=["Risk", "Document", "Quote"], empty="No citations.")
    with pl.cell(1, 14, width=12, height=2):
        check = next((o for o in outputs if o[0] == "check"), None)
        pl.markdown(f"**Verification**: {check[1]}, {int(check[4])} citations checked. {check[3]}" if check else "No verification yet.")


def _eval_rows(seeds: list[int], suites: list[str], risk_filters: bool) -> Iterator[tuple]:
    import wellbrief_perd as w

    for number, seed in enumerate(seeds, 1):
        yield ("progress", f"Generating and scoring seed {seed}.", "", "", float(seed), float(number - 1), float(len(seeds)), 0.0)
        for kind, item in w.evaluate([seed], suites, risk_filters):
            if kind == "case":
                passed = -1.0 if item.passed is None else float(bool(item.passed))
                yield ("case", item.suite, item.id, item.detail[:500], float(item.seed), passed, 1.0 if item.gate else 0.0,
                       _num(item.metrics.get("p_at_8", math.nan)))
            else:
                c = item.get("citations", {})
                yield ("summary", item["suite"], f"{item['passed']}/{item['cases']} passed",
                       f"citations {c.get('verbatim_and_resolving', 0)}/{c.get('checked', 0)} verbatim" if c else "",
                       float(item["seed"]), float(item["passed"]), float(item["cases"]), _num(item.get("mean_p_at_8", math.nan)))
        yield ("progress", f"Seed {seed} done.", "", "", float(seed), float(number), float(len(seeds)), 0.0)


@workflow.output_stream
async def evaluate(seeds: str = "7,42", suites: str = "all", risk_filters: bool = True) -> Row:
    """Run the evaluation suites of the original on generated corpora and score them against the generator's ground truth.

    The default seeds 7 and 42 are held out, since the original chose its risk thresholds on seed 20260731. Give ``seeds="20260731"`` for the published numbers. ``suites`` is ``all`` or a comma list of original, extended, brief-precision and verifier-faults. A seed takes about 30 seconds.

    - ``("progress", message, "", "", seed, seeds done, seeds, 0)``
    - ``("case", suite, case id, detail, seed, 1 passed or 0 failed or -1 unscored, 1 if gated, P@8)``
    - ``("summary", suite, passed of cases, citations, seed, passed, cases, mean P@8)``
    """
    import wellbrief_perd as w

    seed_list = w.parse_seeds(seeds)
    suite_list = w.parse_suites(suites)
    async for row in _from_thread(_eval_rows(seed_list, suite_list, bool(risk_filters))):
        yield row


@workflow.result(evaluate, title="Evaluation against the generator's ground truth", columns=12)
def evaluate_report(run):
    import perdlit as pl

    with pl.cell(1, 1, width=12, height=5):
        pl.feed(run, fields=[4, 1, 2, 3, 7], where=(0, "summary"), labels=["Seed", "Suite", "Result", "Citations", "Mean P@8"],
                empty="No summary.")
    with pl.cell(1, 6, width=12, height=6):
        pl.feed(run, fields=[4, 1, 2, 5, 3], where=(0, "case"), labels=["Seed", "Suite", "Case", "Passed", "Detail"], empty="No cases.")
    with pl.cell(1, 12, width=12, height=2):
        pl.markdown("The benchmark on the same 19 retrieval questions is plain BM25, with a mean P@8 of 0.434 on seed 20260731 against 1.000 for the product.")


def _bench_rows(seed: int) -> Iterator[tuple]:
    import wellbrief_perd as w

    yield ("progress", f"Generating seed {seed} and ranking the 19 retrieval questions four ways.", "", "", float(seed), 0.0, 0.0, 0.0)
    for m in w.ablation(seed):
        yield ("mode", m["label"], m["mode"], "", float(seed), float(m["cases"]), _num(m["mean_p_at_8"]), _num(m["mean_mrr_at_8"]))


@workflow.output_stream
async def benchmark(seed: int = 7) -> Row:
    """Compare the product's retrieval with plain BM25, the hashing embedder alone and their fusion without filters.

    The scores are the mean precision at 8 and the mean reciprocal rank at 8 over the 19 retrieval questions of the extended suite, against the generator's ground truth. Seed 7 is held out, and seed 20260731 gives the published table. It takes about 15 seconds.

    - ``("progress", message, "", "", seed, 0, 0, 0)``
    - ``("mode", label, mode, "", seed, cases, mean P@8, mean MRR@8)``
    """
    import wellbrief_perd as w

    w.check_seed(seed)
    async for row in _from_thread(_bench_rows(int(seed))):
        yield row


@workflow.result(benchmark, title="Retrieval benchmark", columns=12)
def benchmark_report(run):
    import perdlit as pl

    with pl.cell(1, 1, width=12, height=4):
        pl.feed(run, fields=[1, 5, 6, 7], where=(0, "mode"), labels=["Mode", "Cases", "Mean P@8", "Mean MRR@8"], empty="No scores.")
    with pl.cell(1, 5, width=12, height=4):
        pl.bar_chart(run, x=1, y=6, where=(0, "mode"), labels=["Mode", "Mean P@8"])


def _one(item: Any) -> Any:
    values = tuple(item) if isinstance(item, (tuple, list)) else (item,)
    return values[0] if values else ""


@workflow.bi_di
async def ask_many(
    questions: WorkflowStreamInput[str],
    seed: int = DEFAULT_SEED,
) -> WorkflowStreamOutput[str, str, int, bool]:
    """Answer a stream of questions from the synthetic demo field, one answer per question.

    The answers are ``(question, answer text, citations, all citations verbatim)``.
    """
    import wellbrief_perd as w

    w.check_seed(seed)
    archive = await asyncio.to_thread(w.demo_archive, int(seed))
    async for item in questions:
        question = str(_one(item))
        if not question.strip():
            yield question, "The question is empty.", 0, True
            continue
        r = await asyncio.to_thread(w.answer, archive, question[:2000])
        yield question, r["text"], len(r["citations"]), bool(r["verification"]["ok"])


@workflow.input_stream
async def ledger(
    rows: WorkflowStreamInput[str, str, str, float],
    field: str = "Ledger",
    spread_rate: float = 48000.0,
) -> str:
    """NPT hours and cost per code and per well from a stream of ledger rows ``(well, date, code, hours)``.

    Dates are ISO dates such as 2024-03-01. Codes are mapped to the NPT taxonomy of the original, and unknown codes count as OTHER. The result is JSON text with the totals, ``by_code``, ``by_well`` and the rows that the reader skipped.
    """
    _check_text("field", field, 200)
    import wellbrief_perd as w

    items = []
    async for item in rows:
        values = tuple(item) if isinstance(item, (tuple, list)) else (item,)
        if len(values) != 4:
            raise ValueError(f"A ledger row needs four values (well, date, code, hours), and row {len(items) + 1} has {len(values)}.")
        items.append((str(values[0]), str(values[1]), str(values[2]), _num(values[3])))
    result = await asyncio.to_thread(w.ledger_summary, items, field or "Ledger", float(spread_rate))
    return json.dumps(result)
