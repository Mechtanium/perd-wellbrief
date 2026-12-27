"""The page of the Wellbrief workflow, with the report archive on the left.

The Ask tab runs ``ask`` and shows the answer, the NPT figures and the citations. The Risk brief tab runs ``brief`` for a planned well. The Evaluation tab runs the suites of the original on held-out corpus seeds, and the Benchmark tab compares the retrieval with plain BM25.
"""

import perdlit as pl
from pydantic import BaseModel

from workflow import DEFAULT_QUESTION, DEFAULT_SEED, ask, benchmark, brief, evaluate


class BriefSettings(BaseModel):
    """The settings of a risk brief, saved to the user's files."""

    field: str = "Orrindale"
    well: str = "ORD-NEXT"
    td_m: float = 3100.0
    rig: str = ""
    mwd: str = ""
    spread_rate: float = 0.0


def run_line(run: pl.Run, idle: str) -> None:
    """The state of a run in words."""
    if run.state == "running":
        pl.caption("Running. The results fill in as the answers arrive.")
    elif run.state == "error":
        pl.markdown(f"**The run failed.** {run.error}")
    elif run.state == "done" and run.started_at and run.finished_at:
        pl.caption(f"Finished in {run.finished_at - run.started_at:.1f} s.")
    elif run.state == "detached":
        pl.caption("The page restarted during this run. Run it again for its results.")
    else:
        pl.caption(idle)


def latest(run: pl.Run, kind: str) -> list:
    rows = [r for r in run.outputs if isinstance(r, (list, tuple)) and r and r[0] == kind]
    return rows[-1] if rows else []


# --------------------------------------------------------------------- sidebar
data = None
saved = None
with pl.sidebar:
    pl.header("Report archive")
    source = pl.radio("Source", ["Synthetic demo field", "My reports"], key="source")
    seed = DEFAULT_SEED
    default_field = ""
    if source == "My reports":
        data = pl.get_data(
            "Report archive",
            type="json",
            key="archive",
            help="A list of records, one per report file, with the fields name (such as DDR-ABC-101-001.txt) and text, or name and base64 for a .pdf or .docx file. Daily drilling reports, end of well reports, incident reports and CSV NPT ledgers are read. A record named wellbrief.toml maps another report template. tools/to_json.py in the workflow's repository makes this file from a folder.",
        )
        default_field = pl.text_input("Field of reports without one", "", key="default_field", help="Used for reports whose header names no field.")
    else:
        seed = pl.number_input("Corpus seed", 0, 2**31 - 1, DEFAULT_SEED, 1, key="seed", help="Seed 20260731 is the demo field of the original, with the fields Orrindale and Vessra South.")
    pl.caption("All names in the demo field are fictional. Answers are decision support, not engineering advice.")

    pl.header("Saved brief settings")
    saved_file = pl.get_data("Open settings", type="state", key="open_settings")
    if saved_file is not None:
        try:
            saved = saved_file.state(BriefSettings)
        except Exception as exc:  # noqa: BLE001 - a wrong file is reported on the page
            pl.caption(f"The file holds no brief settings of this workflow. {exc}")

ready = source != "My reports" or data is not None
archive_args = {"seed": int(seed), **({} if data is None else {"data": data})}

pl.title("Wellbrief: cited answers and risk briefs from drilling reports")
pl.markdown(
    "Wellbrief reads daily drilling reports, end of well reports and incident reports, answers questions with quotes that are checked word for word against the reports, and ranks the recurring non-productive time (NPT) of offset wells for a planned well. "
    "It runs offline with a rule-based parser, BM25 and a hashing embedder, without a language model."
)
if not ready:
    pl.caption("Choose a file with Report archive in the sidebar to begin.")

ask_tab, brief_tab, eval_tab, bench_tab = pl.tabs(["Ask", "Risk brief", "Evaluation", "Benchmark"], key="tabs")

# ------------------------------------------------------------------------ ask
with ask_tab:
    question = pl.text_area("Question", DEFAULT_QUESTION, key="question", help="Name a field, a well, a hole section, a formation or an NPT problem for the best results.")
    run = pl.button("Ask", callable=ask, kwargs={"question": question, **archive_args, "field": default_field}, key="ask", disabled=not ready)
    run_line(run, "The first question builds the archive in about 6 seconds for the demo field. Later questions take well under a second.")
    answer = latest(run, "answer")
    if answer:
        pl.code(answer[1], language="text")
        pl.caption(f"Query plan: {answer[3]}")
    a, b, c, d = pl.columns(4)
    a.metric("NPT hours", run, field=4, fmt=",.1f", where=[(0, "figure"), (1, "NPT hours")])
    b.metric("NPT cost (USD)", run, field=4, fmt=",.0f", where=[(0, "figure"), (1, "NPT cost (USD)")])
    c.metric("Wells", run, field=4, fmt=".0f", where=[(0, "figure"), (1, "Wells")])
    d.metric("Citations verified", run, field=4, fmt=".0f", where=(0, "check"))
    pl.feed(run, fields=[1, 3, 2], where=(0, "citation"), labels=["Document", "Well and date", "Quote"], height=280, key="citations", empty="The citations appear after a question.")
    pl.feed(run, fields=[1, 2], where=(0, "mitigation"), labels=["Mitigation", "Source"], height=160, key="mitigations", empty="No mitigation for this question.")
    pl.feed(run, fields=[1, 2], where=(0, "skipped"), labels=["File", "Reason skipped"], height=120, key="skipped", empty="No file skipped.")
    pl.caption(
        "Benchmark of the retrieval on 19 questions with known answers, seed 20260731: plain BM25 reaches a mean precision at 8 of 0.434, and Wellbrief with its query planner reaches 1.000. "
        "On the held-out seeds 7 and 42 it reaches 0.993 and 0.987. These numbers come from a synthetic corpus written from the same templates that the parser knows, so real reports will score lower."
    )

# ---------------------------------------------------------------------- brief
with brief_tab:
    s = saved or BriefSettings()
    a, b, c = pl.columns(3)
    field = a.text_input("Field", s.field, key="brief_field")
    well = b.text_input("Planned well", s.well, key="brief_well")
    td_m = c.number_input("Planned TD (m)", 100.0, 15000.0, float(s.td_m), 50.0, key="brief_td")
    a, b, c = pl.columns(3)
    rig = a.text_input("Planned rig (optional)", s.rig, key="brief_rig")
    mwd = b.text_input("Planned MWD tool (optional)", s.mwd, key="brief_mwd")
    spread_rate = c.number_input("Spread rate (USD/day, 0 for 48,000)", 0.0, 5_000_000.0, float(s.spread_rate), 1000.0, key="brief_rate")
    settings = BriefSettings(field=field, well=well, td_m=float(td_m), rig=rig, mwd=mwd, spread_rate=float(spread_rate))
    pl.save_state("Save brief settings", lambda: settings, name=f"brief-{well or 'well'}", key="save_settings")
    brun = pl.button(
        "Write the risk brief",
        callable=brief,
        kwargs={**settings.model_dump(), **{k: v for k, v in archive_args.items()}, "default_field": default_field},
        key="brief",
        disabled=not ready,
    )
    run_line(brun, "About 6 seconds for a new archive, and well under a second once it is built.")
    a, b, c = pl.columns(3)
    a.metric("Expected NPT (h)", brun, field=5, fmt=",.1f", where=(0, "summary"))
    b.metric("Exposure (USD)", brun, field=6, fmt=",.0f", where=(0, "summary"))
    c.metric("Offset wells", brun, field=7, fmt=".0f", where=(0, "summary"))
    pl.feed(brun, fields=[4, 1, 5, 6, 7, 3, 2], where=(0, "risk"), labels=["Rank", "Risk", "Probability", "Expected h", "Expected USD", "Driver", "Mitigation"], height=240, key="risks", empty="The risks appear after the brief.")
    pl.feed(brun, fields=[1, 3, 2], where=(0, "citation"), labels=["Risk", "Document", "Quote"], height=220, key="brief_citations", empty="The evidence appears after the brief.")
    check = latest(brun, "check")
    if check:
        pl.markdown(f"**Verification**: {check[1]}, {int(check[4])} citations checked. {check[3]}")
    md = latest(brun, "markdown")
    if md:
        with pl.expander("The brief as Markdown"):
            pl.markdown(md[1])
    pl.caption(
        "Benchmark of the risk list on the demo field: without the risk filters of the original, 3 of 6 listed risks in Orrindale and 3 of 7 in Vessra South are planted patterns. With the filters, 3 of 3 and 3 of 4 are."
    )

# ----------------------------------------------------------------- evaluation
with eval_tab:
    pl.markdown(
        "The evaluation generates the synthetic corpus for each seed, builds a workspace and runs the 77 gated cases of the original against the generator's ground truth. "
        "The original chose its risk thresholds on seed 20260731, so the default seeds 7 and 42 are held out. Enter 20260731 for the published numbers."
    )
    a, b, c = pl.columns(3)
    seeds = a.text_input("Seeds", "7,42", key="eval_seeds")
    suites = b.selectbox("Suites", ["all", "original", "extended", "brief-precision", "verifier-faults"], key="eval_suites")
    risk_filters = c.checkbox("Risk filters", True, key="eval_filters")
    erun = pl.button("Run the evaluation", callable=evaluate, kwargs={"seeds": seeds, "suites": suites, "risk_filters": bool(risk_filters)}, key="evaluate")
    run_line(erun, "About 30 seconds per seed.")
    n_seeds = max(1, len([x for x in seeds.split(",") if x.strip()]))
    pl.progress(erun, field=5, total=n_seeds, where=(0, "progress"), label=1, key="eval_progress")
    pl.feed(erun, fields=[4, 1, 2, 3, 7], where=(0, "summary"), labels=["Seed", "Suite", "Result", "Citations", "Mean P@8"], height=240, key="eval_summary", empty="The summaries appear after each seed.")
    pl.feed(erun, fields=[4, 1, 2, 5, 3], where=[(0, "case"), (5, 0.0)], labels=["Seed", "Suite", "Case", "Passed", "Detail"], height=160, key="eval_failures", empty="No failed case so far.")
    pl.caption("Published on seed 20260731: original 17/17, extended 52/52 and 987/987 citations verbatim. On seed 7 the original suite has one disclosed miss, discovery-orrindale.")

# ------------------------------------------------------------------ benchmark
with bench_tab:
    pl.markdown("The benchmark ranks the 19 retrieval questions of the extended suite four ways and scores the top 8 documents against the ground truth.")
    bench_seed = pl.number_input("Seed", 0, 2**31 - 1, 7, 1, key="bench_seed", help="Seed 7 is held out. Seed 20260731 gives the published table.")
    krun = pl.button("Run the benchmark", callable=benchmark, kwargs={"seed": int(bench_seed)}, key="benchmark")
    run_line(krun, "About 15 seconds.")
    pl.feed(krun, fields=[1, 5, 6, 7], where=(0, "mode"), labels=["Mode", "Cases", "Mean P@8", "Mean MRR@8"], height=200, key="bench_table", empty="The scores appear after the run.")
    pl.bar_chart(krun, x=1, y=6, where=(0, "mode"), labels=["Mode", "Mean P@8"])
    pl.caption("The query planner's structured filters, applied before either ranker runs, give most of the gain.")

pl.caption(
    "Method, code and synthetic corpus by Andrii Boiko, wellbrief (github.com/B0yko/wellbrief), Apache-2.0 licence. All data here is synthetic and all names are fictional."
)
