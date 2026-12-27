"""Tests of the method module, without PERD."""

import base64
import json
from pathlib import Path

import pytest

import wellbrief_perd as w

ROOT = Path(__file__).resolve().parents[1]
QUESTION = 'What caused stuck pipe on Orrindale wells in the 17 1/2" section?'


@pytest.fixture(scope="module")
def demo():
    return w.demo_archive(w.DEFAULT_SEED)


def test_the_demo_field_has_the_two_fields_of_the_original(demo):
    fields = demo.fields()
    assert sorted(fields) == ["Orrindale", "Vessra South"]
    assert len(fields["Orrindale"]) == 28 and len(fields["Vessra South"]) == 14
    assert demo.documents() == 1446


def test_the_answer_reproduces_the_readme_figures_and_quotes_verbatim(demo):
    r = w.answer(demo, QUESTION)
    assert not r["abstained"]
    assert r["figures"]["event_count"] == 20 and r["figures"]["well_count"] == 10
    assert r["figures"]["total_hours"] == pytest.approx(280.5)
    assert r["figures"]["total_cost_usd"] == pytest.approx(561000.0)
    assert r["text"].startswith("20 NPT entries on 10 wells: 280.5 h")
    assert r["verification"]["ok"] and r["verification"]["citations_checked"] == len(r["citations"]) > 0
    assert any(m["text"].startswith("Raise mud weight to at least 1.42 sg") for m in r["mitigations"])


def test_an_unknown_well_abstains_without_citations(demo):
    r = w.answer(demo, "What happened on well XYZ-999?")
    assert r["abstained"] and r["citations"] == []


def test_the_brief_reproduces_the_readme_example(demo):
    b = w.brief(demo, "Orrindale", "ORD-NEXT", 3100)
    assert b["total_expected_npt_hours"] == pytest.approx(32.9)
    assert b["total_exposure_usd"] == pytest.approx(65918.0)
    assert b["risks"][0]["title"] == "Downhole tool failure on MWD Parvane Downhole PJ-3"
    assert b["risks"][0]["wells_affected"] == 14 and b["risks"][0]["wells_total"] == 15
    assert b["verification"] == {"citations_checked": 21, "problems": [], "ok": True}
    assert "ORD-NEXT" in b["markdown"]


def test_the_brief_scales_with_the_spread_rate(demo):
    b = w.brief(demo, "Orrindale", "ORD-NEXT", 3100, spread_rate=96000.0)
    assert b["total_exposure_usd"] == pytest.approx(2 * 65918.0, abs=2)


@pytest.mark.parametrize(
    "args, message",
    [
        (("Nowhere", "X-1", 3000), "no field 'Nowhere'"),
        (("Orrindale", " ", 3000), "needs a name"),
        (("Orrindale", "X-1", 50), "between 100 and 15,000"),
    ],
)
def test_the_brief_names_a_wrong_argument(demo, args, message):
    with pytest.raises(ValueError, match=message):
        w.brief(demo, *args)


def test_an_empty_question_is_refused(demo):
    with pytest.raises(ValueError, match="empty"):
        w.answer(demo, "   ")


def test_the_bundled_alternative_template_reads_through_records():
    records = json.loads((ROOT / "examples" / "alt-template.json").read_text())
    with w.records_archive(records) as archive:
        assert archive.fields() == {"Marrow Deep": ["MRD-201", "MRD-202", "MRD-203"]}
        r = w.answer(archive, "What caused stuck pipe on Marrow Deep wells?")
        assert r["figures"]["total_hours"] == pytest.approx(55.5)
        assert r["verification"]["ok"]
        root = archive.root
    assert not root.exists()


def test_pdf_and_word_records_in_base64_are_read(tmp_path):
    from wellbrief.corpus import build_corpus, write_corpus

    corpus = build_corpus(seed=w.DEFAULT_SEED, scale=1)
    write_corpus(corpus, tmp_path, "mixed")
    files = [sorted(tmp_path.glob("EOWR-*.pdf"))[0], sorted(tmp_path.glob("INC-*.docx"))[0]]
    records = [{"name": f.name, "base64": base64.b64encode(f.read_bytes()).decode()} for f in files]
    with w.records_archive(records) as archive:
        assert archive.documents() == 2


@pytest.mark.parametrize(
    "records, message",
    [
        ([], "no records"),
        (["text"], "not an object"),
        ([{"name": "../x.txt", "text": "a"}], "no valid name"),
        ([{"name": "a.exe", "text": "a"}], "extension .exe"),
        ([{"name": "a.txt"}], "neither text nor base64"),
        ([{"name": "a.pdf", "text": "a"}], "as base64"),
        ([{"name": "a.pdf", "base64": "%%%"}], "not valid base64"),
        ([{"name": "a.txt", "text": "a"}, {"name": "A.txt", "text": "b"}], "repeats a file name"),
    ],
)
def test_wrong_records_are_named(tmp_path, records, message):
    with pytest.raises(ValueError, match=message):
        w.write_records(records, tmp_path / "out")


def test_the_ledger_summary_maps_codes_and_prices_hours():
    out = w.ledger_summary([("A-1", "2024-01-02", "STUCK_PIPE", 12.0), ("A-1", "2024-01-05", "LOSSES", 3.5), ("B-2", "2024-02-01", "LOST_CIRCULATION", 6.0)])
    assert out["summary"]["hours"] == pytest.approx(21.5) and out["summary"]["wells"] == 2
    by_code = {row["key"]: row for row in out["by_code"]}
    assert set(by_code) == {"STUCK_PIPE", "LOST_CIRCULATION", "OTHER"}
    assert by_code["STUCK_PIPE"]["cost_usd"] == pytest.approx(24000.0)


def test_the_seeds_and_suites_are_checked():
    assert w.parse_seeds("7, 42") == [7, 42]
    assert w.parse_suites("all") == list(w.SUITES)
    with pytest.raises(ValueError, match="whole numbers"):
        w.parse_seeds("seven")
    with pytest.raises(ValueError, match="suites are"):
        w.parse_suites("bogus")


def test_the_verifier_faults_suite_catches_all_injected_faults():
    summaries = [item for kind, item in w.evaluate([w.DEFAULT_SEED], ["verifier-faults"]) if kind == "summary"]
    assert summaries == [{"suite": "verifier-faults", "seed": w.DEFAULT_SEED, "cases": 5, "passed": 5, "gated": 5, "gated_passed": 5, "informational": 0}]


def test_to_json_makes_the_bundled_archive_from_the_example_folder(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("to_json", ROOT / "tools" / "to_json.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    out = tmp_path / "archive.json"
    assert tool.main([str(ROOT / "examples" / "alt-template"), str(out)]) == 0
    assert json.loads(out.read_text()) == json.loads((ROOT / "examples" / "alt-template.json").read_text())
    assert tool.main([str(tmp_path / "missing"), str(out)]) == 2
