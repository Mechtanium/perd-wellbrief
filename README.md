# Wellbrief

Wellbrief answers questions over drilling reports with citations that are checked word for word against the reports, and writes a pre-spud risk brief for a planned well from the non-productive time (NPT) of its offset wells. It runs offline, with a rule-based report parser, BM25, a hashing embedder and SQL over the NPT ledger, and it uses no language model.

This workflow is built on [wellbrief](https://github.com/B0yko/wellbrief) by Andrii Boiko, at commit 8dd3b8d, under the Apache-2.0 licence. The code of the original is kept unchanged in `src/wellbrief`, its README is in `docs/UPSTREAM_README.md` and its changelog in `docs/UPSTREAM_CHANGELOG.md`. All credit for the method, the evaluation suites and the synthetic corpus goes to the author.

All data in this workflow is synthetic, and all operator, field, well, rig, formation and tool names are fictional. Wellbrief is decision support and not engineering advice. A qualified drilling engineer must review any brief.

## Operations

| Operation | Kind | Purpose |
| --- | --- | --- |
| `ask` | output stream | Answer one question with figures from the NPT ledger, quotes, mitigations and a citation check |
| `brief` | output stream | Rank the NPT risks of a planned well from the offset wells of a field, priced at a spread rate |
| `evaluate` | output stream | Run the evaluation suites of the original on generated corpora against the generator's ground truth |
| `benchmark` | output stream | Compare the retrieval with plain BM25, the hashing embedder alone and their fusion without filters |
| `ask_many` | bidirectional stream | Answer a stream of questions from the demo field |
| `ledger` | input stream | Total a stream of NPT ledger rows (well, date, code, hours) by code and by well |

The page has four tabs, Ask, Risk brief, Evaluation and Benchmark. The first question builds the archive in about 6 seconds, and later questions take well under a second. An evaluation takes about 30 seconds per seed.

## Method

The original ingests daily drilling reports (DDR), end of well reports (EOWR), incident reports and CSV NPT ledgers. A parser driven by labels in `wellbrief.toml` extracts the NPT events with their depth, hole section, formation, code and hours into SQLite. A question passes through a query planner that finds the field, wells, hole sections, formations and NPT codes it names and applies them as filters. BM25 and a 512-dimension hashing embedder rank the filtered chunks, and reciprocal rank fusion combines the two rankings,

$$s(d) = \sum_{r \in R} \frac{1}{k + \mathrm{rank}_r(d)}$$

where:

- $s(d)$ is the fused score of document $d$,
- $R$ is the set of the two rankings, BM25 and the hashing embedder,
- $\mathrm{rank}_r(d)$ is the position of $d$ in ranking $r$,
- $k = 60$ is the damping constant.

The figures in an answer come from SQL over the ledger, never from the retrieval. Mitigations are sentences of practice from wells that avoided the problem, or corrective actions of incident reports with the same NPT code. A risk brief ranks the recurring patterns of a field by expected hours, the probability that an offset well was hit times the mean hours of the hit wells, and prices them at the spread rate. A verifier checks that the quotes are verbatim and that the cited documents exist.

## Results

The evaluation suites of the original generate a synthetic field from a seed, ingest it and score the product against the generator's own ground truth, which the product never reads.

| Check | Published (seed 20260731) | Reproduced (seed 20260731) | Held out (seeds 7 and 42) |
| --- | --- | --- | --- |
| Original suite | 17/17 | 17/17 | 16/17 and 17/17 |
| Extended suite | 52/52, mean P@8 1.000 | 52/52, mean P@8 1.000 | 52/52 (0.993) and 52/52 (0.987) |
| Brief precision, filtered | 1.00 and 0.75 | 1.00 and 0.75 | 3/3 cases passed on both |
| Citations verbatim and resolving | 987/987 | 987/987 | 922/922 and 1,004/1,004 |
| Verifier catch rate | 20/20 | 20/20 | 20/20 on both |

The original chose its risk thresholds on seed 20260731, so `evaluate` scores the seeds 7 and 42 by default. The miss on seed 7 is `discovery-orrindale`, which the original also reports. On that corpus wellbore instability edges out stuck pipe as the largest NPT pattern in the Keldra Salt.

The simple benchmark is plain BM25 on the same 19 retrieval questions with known answers.

| Retrieval mode | Mean P@8 | Mean MRR@8 |
| --- | --- | --- |
| BM25 only | 0.434 | 0.747 |
| Hashing embedder only | 0.421 | 0.649 |
| Fusion without the planner's filters | 0.447 | 0.711 |
| Fusion with the planner's filters (Wellbrief) | 1.000 | 1.000 |

These numbers are for seed 20260731, and `benchmark` gives the same table for any seed. For the risk list, a brief without the risk filters lists 3 planted patterns of 6 risks in Orrindale and 3 of 7 in Vessra South, against 3 of 3 and 3 of 4 with the filters.

The method is deterministic, so there are no random weights and no spread over training seeds. The spread over corpus seeds is shown above.

The scores are high because the corpus generator and the parser share the same report templates. The original says so itself. Its sentence classifier reaches 357/357 on the corpus because its phrase lists were written for the 81 sentence templates of the generator. Real reports in other wording will score lower, and an unmapped report template yields no NPT events until its labels are mapped in `wellbrief.toml`.

## Your own reports

The page asks for a **Report archive** of the type `json`. It is a list of records, one per report file, with the fields `name` and `text`, or `name` and `base64` for a `.pdf` or `.docx` file.

```json
[
  {"name": "DDR-ABC-101-001.txt", "text": "DAILY DRILLING REPORT\nField: ...\n"},
  {"name": "EOWR-ABC-101.pdf", "base64": "JVBERi0xLjQK..."},
  {"name": "wellbrief.toml", "text": "[parse.ddr.labels]\nweight = \"Mud weight\"\n"}
]
```

`tools/to_json.py` makes such a file from a folder of well files, as `python tools/to_json.py path/to/well-files archive.json`. The readable files are `.txt`, `.md`, `.pdf` with a text layer, `.docx` and `.csv`. A record named `wellbrief.toml` maps a report template with other labels, as described in `docs/UPSTREAM_README.md`. `examples/alt-template.json` is a small archive of four reports in such a template, made with the tool from `examples/alt-template/`. The page names the files that it skipped and the reason. Reports whose header names no field go to the field given in the sidebar.

The `ledger` operation takes records with the fields `well`, `date` (ISO, such as 2024-03-01), `code` and `hours`. Codes outside the taxonomy of the original count as OTHER.

## Differences from the original

- The command line, the local web server and the optional language model narrator are not offered. The workflow uses the offline narrator alone, so it never reads an API key or opens a network connection. The network guard of the original is not installed, because it would patch the sockets of the PERD worker.
- The workspaces live in temporary folders, and the demo field is built once per worker process.
- The tests of the original moved from `tests/` to `upstream_tests/`, because `tests/` holds the checks of PERD. They run with `PYTHONPATH=src python -m pytest upstream_tests`.

## Data and licence

The demo corpus is generated at run time by the code of the original, from the seed, and is part of the Apache-2.0 repository. No real well data is bundled, downloaded or referenced. The code is under the Apache-2.0 licence in `LICENSE`, and its author is Andrii Boiko. The one runtime dependency of the method, pypdf, is under the BSD-3-Clause licence.
