# Changelog

## 0.1.0

- First version as a PERD workflow, built on wellbrief by Andrii Boiko at commit 8dd3b8d.
- The operations `ask` and `brief` answer questions with verified citations and write pre-spud risk briefs with the offline narrator, on the synthetic demo field or on the user's own report archive.
- The operations `evaluate` and `benchmark` run the evaluation suites and the retrieval ablation of the original, with the held-out seeds 7 and 42 as the default.
- The operations `ask_many` and `ledger` answer a stream of questions and total a stream of NPT ledger rows.
- `tools/to_json.py` turns a folder of well files into a report archive for PERD's file manager.
