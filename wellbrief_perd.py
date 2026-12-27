"""Wellbrief for PERD, the method without PERD.

This module wraps the wellbrief package of Andrii Boiko, kept unchanged in ``src/wellbrief``. It builds a wellbrief workspace in a temporary folder, either from the synthetic demo field of the original or from report files given as records, and then answers questions with verified citations and writes pre-spud risk briefs with the offline narrator. It also runs the evaluation suites and the retrieval ablation of the original. Nothing here opens a network connection, and no language model is used.

The records of a report archive have the fields ``name`` and ``text``, or ``name`` and ``base64`` for a PDF or a Word file. A record named ``wellbrief.toml`` holds the label mapping of a report template that differs from the default one.
"""

from __future__ import annotations

import base64
import binascii
import re
import shutil
import sys
import tempfile
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
_SRC = ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

DEFAULT_SEED = 20260731
"""The corpus seed of the original. Its risk thresholds were chosen on this seed."""

HELD_OUT_SEEDS = (7, 42)
"""Corpus seeds that the original ran only after its thresholds were frozen."""

FORMATS = ("txt", "mixed")
SUITES = ("original", "extended", "brief-precision", "verifier-faults")
READ_EXTENSIONS = (".txt", ".md", ".pdf", ".docx", ".csv")
BINARY_EXTENSIONS = (".pdf", ".docx")
MAX_FILES = 20_000
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 400 * 1024 * 1024
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()+-]{0,150}$")

DISCLAIMER = "Decision support built from the offset archive. Review by a qualified drilling engineer is required."


# --------------------------------------------------------------------- records
def write_records(records: Iterable[Any], folder: Path) -> int:
    """Write report records to ``folder`` as files and return their number.

    Raises ``ValueError`` that names the record and the problem for a record that is not an object, lacks a valid ``name``, has a type of file that wellbrief cannot read, or has neither ``text`` nor ``base64``.
    """
    folder.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    total = 0
    count = 0
    for number, record in enumerate(records, 1):
        where = f"Record {number}"
        if not isinstance(record, dict):
            raise ValueError(f"{where} is not an object. Use objects with the fields name and text.")
        name = record.get("name")
        if not isinstance(name, str) or not _NAME.match(name) or ".." in name:
            raise ValueError(f"{where} has no valid name. Give a plain file name such as DDR-ABC-101-001.txt, without folders.")
        where = f"Record {number} ({name})"
        suffix = Path(name).suffix.lower()
        if name != "wellbrief.toml" and suffix not in READ_EXTENSIONS:
            raise ValueError(f"{where} has the extension {suffix or 'none'}. Use .txt, .md, .pdf, .docx, .csv or a record named wellbrief.toml.")
        if name.lower() in seen:
            raise ValueError(f"{where} repeats a file name. Give the files distinct names.")
        seen.add(name.lower())
        text, b64 = record.get("text"), record.get("base64")
        if isinstance(b64, str) and b64:
            try:
                raw = base64.b64decode(b64, validate=True)
            except (binascii.Error, ValueError):
                raise ValueError(f"{where} has a base64 field that is not valid base64. Encode the file again with tools/to_json.py.") from None
        elif isinstance(text, str):
            if suffix in BINARY_EXTENSIONS:
                raise ValueError(f"{where} is a {suffix} file given as text. Give it as base64, as tools/to_json.py does.")
            raw = text.encode("utf-8")
        else:
            raise ValueError(f"{where} has neither text nor base64. Give the content of the file in one of the two fields.")
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError(f"{where} is larger than {MAX_FILE_BYTES // 2**20} MiB. Split it or leave it out.")
        total += len(raw)
        count += 1
        if total > MAX_TOTAL_BYTES or count > MAX_FILES:
            raise ValueError(f"The archive exceeds {MAX_FILES:,} files or {MAX_TOTAL_BYTES // 2**20} MiB. Give the reports of one field at a time.")
        (folder / name).write_bytes(raw)
    if count == 0:
        raise ValueError("The archive has no records. Give at least one report as a record with the fields name and text.")
    return count


# ------------------------------------------------------------------- workspaces
class Archive:
    """A built wellbrief workspace in a temporary folder, ready for questions and briefs."""

    def __init__(self, root: Path, label: str, coverage: dict[str, Any] | None = None):
        from wellbrief.workspace import Workspace

        self.root = root
        self.label = label
        self.coverage = coverage or {}
        self.workspace = Workspace.resolve("archive", home=root)

    @classmethod
    def build(cls, corpus: Path, root: Path, label: str, field: str | None = None) -> Archive:
        """Ingest the report folder ``corpus`` and build the indexes of all its fields."""
        from wellbrief.ingest import ingest_folder
        from wellbrief.settings import resolve_settings
        from wellbrief.workspace import check_field_slugs, rebuild_field_index

        archive = cls(root, label)
        ws = archive.workspace
        store = ws.open_store()
        try:
            coverage = ingest_folder(store, corpus, field=field or None, workspace_root=ws.root)
            archive.coverage = coverage.to_dict()
            known = store.field_names()
            check_field_slugs(known)
            settings = resolve_settings(workspace_root=ws.root, ingest_folder=corpus)
            for name in sorted(known):
                rebuild_field_index(ws, store, name, bm25_k1=settings.retrieval.k1, bm25_b=settings.retrieval.b)
        finally:
            store.close()
        if (corpus / "wellbrief.toml").is_file():
            shutil.copy(corpus / "wellbrief.toml", ws.root / "wellbrief.toml")
        return archive

    @contextmanager
    def session(self) -> Iterator[tuple[Any, Any, Any]]:
        """The store, the searcher and the settings, with the store closed afterwards."""
        from wellbrief.settings import resolve_settings
        from wellbrief.workspace import wire_searcher

        store = self.workspace.open_store()
        try:
            settings = resolve_settings(workspace_root=self.workspace.root)
            yield store, wire_searcher(self.workspace, store, settings), settings
        finally:
            store.close()

    def fields(self) -> dict[str, list[str]]:
        """The fields of the archive and the names of their wells."""
        store = self.workspace.open_store()
        try:
            return {f: sorted(w.name for w in store.wells(f)) for f in sorted(store.field_names())}
        finally:
            store.close()

    def documents(self) -> int:
        store = self.workspace.open_store()
        try:
            return sum(store.field_counts(f)["documents"] for f in store.field_names())
        finally:
            store.close()


_cache: OrderedDict[tuple[int, str], Archive] = OrderedDict()
_cache_lock = threading.Lock()
_CACHE_SIZE = 2


def check_seed(seed: int) -> int:
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**31:
        raise ValueError(f"The seed must be a whole number from 0 to {2**31 - 1}, not {seed!r}.")
    return seed


def demo_archive(seed: int = DEFAULT_SEED, formats: str = "txt") -> Archive:
    """The synthetic demo field of the original for ``seed``, built once per process and kept.

    ``formats`` is ``txt`` for plain text reports or ``mixed`` for the mix of text, PDF, Word and CSV files of the original demo.
    """
    check_seed(seed)
    if formats not in FORMATS:
        raise ValueError(f"The formats must be one of {', '.join(FORMATS)}, not {formats!r}.")
    key = (seed, formats)
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
        from wellbrief.corpus import build_corpus, write_corpus

        root = Path(tempfile.mkdtemp(prefix="wellbrief-demo-"))
        corpus = root / "corpus"
        write_corpus(build_corpus(seed=seed, scale=1), corpus, formats)
        archive = Archive.build(corpus, root / "home", f"synthetic demo field, seed {seed}")
        shutil.rmtree(corpus, ignore_errors=True)
        _cache[key] = archive
        while len(_cache) > _CACHE_SIZE:
            _, old = _cache.popitem(last=False)
            shutil.rmtree(old.root.parent, ignore_errors=True)
        return archive


@contextmanager
def records_archive(records: Iterable[Any], field: str = "") -> Iterator[Archive]:
    """A workspace built from report records, removed when the block ends.

    ``field`` names the field of reports whose header names none.
    """
    root = Path(tempfile.mkdtemp(prefix="wellbrief-user-"))
    try:
        corpus = root / "corpus"
        count = write_records(records, corpus)
        archive = Archive.build(corpus, root / "home", f"{count} files of the user", field=field.strip() or None)
        shutil.rmtree(corpus, ignore_errors=True)
        if archive.documents() == 0:
            skipped = "; ".join(f"{s['path']}: {s['reason']}" for s in archive.coverage.get("skipped", [])[:5])
            raise ValueError(f"No report in the archive could be read. {skipped or 'Check the file contents.'}")
        yield archive
    finally:
        shutil.rmtree(root, ignore_errors=True)


# ----------------------------------------------------------------- the method
def answer(archive: Archive, question: str) -> dict[str, Any]:
    """Answer ``question`` from the archive with the offline narrator.

    The result is the answer of the original as a dictionary, with the text, the citations, the figures from the NPT ledger and the mitigations, plus ``verification`` with the citation check of the original.
    """
    from wellbrief.narrate.offline import OfflineNarrator
    from wellbrief.qa import ask, verify_citations

    question = (question or "").strip()
    if not question:
        raise ValueError("The question is empty. Ask about a field, a well, a hole section or an NPT problem.")
    if len(question) > 2000:
        raise ValueError("The question is longer than 2,000 characters. Shorten it.")
    with archive.session() as (store, searcher, settings):
        result = ask(question, store, searcher, narrator=OfflineNarrator(), top_k=settings.retrieval.top_k,
                     spread_rate=settings.spread_rate_usd_per_day, keywords=settings.taxonomy.keywords)
        out = result.to_dict()
        problems = list(result.citation_warnings)
        for cite in result.citations:
            doc = store.get_document(cite.doc_id)
            if doc is None:
                problems.append(f"{cite.doc_id}: the cited document does not exist")
            elif not verbatim(cite.quote, doc.text):
                problems.append(f"{cite.doc_id}: the quote is not word for word in the document")
        pack = [{"doc_id": c.doc_id} for c in result.citations] + [{"doc_id": s["doc_id"]} for s in out.get("figure_sources", [])]
        problems += [] if result.abstained else verify_citations(result.text, pack, store)
    out["verification"] = {"citations_checked": len(result.citations), "problems": problems, "ok": not problems}
    return out


def verbatim(quote: str, source: str) -> bool:
    """Whether the quote appears in the source word for word, with runs of white space counted as one space."""
    squash = lambda text: re.sub(r"\s+", " ", text).strip()  # noqa: E731
    q = squash(quote)
    return bool(q) and q in squash(source)


def brief(archive: Archive, field: str, well: str, td_m: float, rig: str = "", mwd: str = "",
          spread_rate: float = 0.0) -> dict[str, Any]:
    """Write the pre-spud risk brief of a planned well from the offset wells of ``field``.

    The result is the brief of the original as a dictionary, with ``verification`` and ``markdown``. ``spread_rate`` in USD per day replaces the rate of the settings when it is positive.
    """
    from wellbrief import riskbrief
    from wellbrief.narrate.offline import OfflineNarrator

    fields = archive.fields()
    if field not in fields:
        raise ValueError(f"The archive has no field {field!r}. Its fields are {', '.join(fields) or 'none'}.")
    if not (well or "").strip():
        raise ValueError("The planned well needs a name, such as ORD-NEXT.")
    if not 100 <= td_m <= 15000:
        raise ValueError(f"The planned TD must lie between 100 and 15,000 m, not {td_m}.")
    if spread_rate < 0 or spread_rate > 5_000_000:
        raise ValueError(f"The spread rate must lie between 0 and 5,000,000 USD per day, not {spread_rate}.")
    with archive.session() as (store, _, settings):
        rate = spread_rate or settings.spread_rate_usd_per_day
        thresholds = asdict(settings.risk)
        check: dict[str, Any] = {}
        provenance = riskbrief.build_provenance(store, field, rate, "offline", check, risk_thresholds=thresholds)
        try:
            made = riskbrief.build_brief(
                store, well.strip(), field, float(td_m), spread_rate=rate, narrator=OfflineNarrator(),
                max_risks=settings.risk.max_risks, plan_rig=rig.strip() or None, plan_mwd=mwd.strip() or None,
                provenance=provenance, risk_thresholds={k: v for k, v in thresholds.items() if k != "max_risks"},
                keywords=settings.taxonomy.keywords,
            )
        except riskbrief.MissingDdrDataError as exc:
            raise ValueError(f"{exc} A brief needs daily drilling reports of the field.") from None
        check.update(riskbrief.verify_brief(made, store))
        out = riskbrief.brief_json(made, check)
        out["markdown"] = riskbrief.render_markdown(made, check)
    out["verification"] = check
    return out


def ledger_summary(rows: Iterable[tuple[str, str, str, float]], field: str = "Ledger",
                   spread_rate: float = 48_000.0) -> dict[str, Any]:
    """NPT hours and cost per code and per well from ledger rows ``(well, date, code, hours)``.

    The rows pass through the CSV ledger reader of the original, so codes are mapped to its taxonomy and unknown codes become ``OTHER``.
    """
    import csv

    from wellbrief.config import AVOIDABLE_CODES, hours_to_usd
    from wellbrief.ingest import ingest_folder
    from wellbrief.workspace import Workspace

    if not 0 < spread_rate <= 5_000_000:
        raise ValueError(f"The spread rate must lie between 0 and 5,000,000 USD per day, not {spread_rate}.")
    root = Path(tempfile.mkdtemp(prefix="wellbrief-ledger-"))
    try:
        (root / "corpus").mkdir()
        count = 0
        with open(root / "corpus" / "ledger.csv", "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["well", "date", "code", "hours", "field"])
            for number, (well, date, code, hours) in enumerate(rows, 1):
                if not well or not code or not date:
                    raise ValueError(f"Ledger row {number} lacks a well, a date or a code. Fill in all three.")
                if not (hours == hours) or hours < 0 or hours > 24 * 365:
                    raise ValueError(f"Ledger row {number} ({well}, {date}) has {hours} hours. Give a number from 0 to 8,760.")
                writer.writerow([well, date, code, hours, field])
                count += 1
        if count == 0:
            raise ValueError("The ledger has no rows. Give records with the fields well, date, code and hours.")
        ws = Workspace.resolve("ledger", home=root / "home")
        store = ws.open_store()
        try:
            coverage = ingest_folder(store, root / "corpus", field=field)
            events = store.npt()
            by_code = store.npt_breakdown("code")
            by_well = store.npt_breakdown("well")
            summary = store.npt_summary(AVOIDABLE_CODES)
        finally:
            store.close()
    finally:
        shutil.rmtree(root, ignore_errors=True)
    for row in by_code + by_well:
        row["cost_usd"] = round(hours_to_usd(float(row.get("hours", 0.0)), spread_rate), 2)
    skipped = coverage.to_dict().get("skipped", [])
    return {"rows": count, "events": len(events), "summary": summary, "by_code": by_code, "by_well": by_well,
            "spread_rate_usd_per_day": spread_rate, "skipped": skipped}


# ----------------------------------------------------------------- evaluation
def parse_seeds(text: str) -> list[int]:
    try:
        seeds = [int(part) for part in str(text).replace(" ", "").split(",") if part]
    except ValueError:
        raise ValueError(f"The seeds must be whole numbers separated by commas, such as 7,42, not {text!r}.") from None
    if not 1 <= len(seeds) <= 10:
        raise ValueError("Give between one and ten seeds, separated by commas.")
    return [check_seed(s) for s in seeds]


def parse_suites(text: str) -> list[str]:
    names = [part.strip() for part in str(text).split(",") if part.strip()]
    if names == ["all"]:
        return list(SUITES)
    unknown = [n for n in names if n not in SUITES]
    if not names or unknown:
        raise ValueError(f"The suites are all, or a list of {', '.join(SUITES)}, not {text!r}.")
    return names


def evaluate(seeds: list[int], suites: list[str], risk_filters: bool = True,
             on_case: Callable[[Any], None] | None = None) -> Iterator[tuple[str, Any]]:
    """Run the evaluation suites of the original on the generated corpora of ``seeds``.

    Yields ``("case", CaseResult)`` for the cases and ``("summary", dict)`` per suite and seed, as ``wellbrief eval`` reports them. Gold answers come from the ground truth of the generator, kept apart from the product's own database.
    """
    from wellbrief.evals import runner
    from wellbrief.evals.cases import default_dir, load_suite

    cases_dir = default_dir()
    suite_cases = {name: load_suite(cases_dir, name) for name in suites}
    for seed in seeds:
        rows, citations = runner.run_seed(seed, suite_cases, risk_filters, "offline", lambda line: None)
        for row in rows:
            yield "case", row
        for entry in runner.summarise(rows, {(suite, seed): stats for suite, stats in citations.items()}):
            yield "summary", entry


def ablation(seed: int) -> list[dict[str, Any]]:
    """Mean P@8 and MRR@8 of the 19 retrieval cases under the four search modes of the original."""
    from statistics import fmean

    from wellbrief.evals import ablation as abl
    from wellbrief.evals.adapter import ABLATION_MODES, MODE_LABELS
    from wellbrief.evals.cases import default_dir, load_suite

    check_seed(seed)
    cases = [c for c in load_suite(default_dir(), "extended") if c.category == "retrieval-precision"]
    scores = abl._seed_scores(seed, cases)
    return [{
        "mode": mode, "label": MODE_LABELS[mode], "cases": len(scores[mode]),
        "mean_p_at_8": round(fmean(s["p_at_8"] for s in scores[mode]), 4) if scores[mode] else 0.0,
        "mean_mrr_at_8": round(fmean(s["mrr_at_8"] for s in scores[mode]), 4) if scores[mode] else 0.0,
    } for mode in ABLATION_MODES]


__all__ = [
    "DEFAULT_SEED", "DISCLAIMER", "HELD_OUT_SEEDS", "SUITES", "Archive", "ablation", "answer", "brief", "demo_archive",
    "evaluate", "ledger_summary", "parse_seeds", "parse_suites", "records_archive", "write_records",
]
