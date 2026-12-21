# IBM Bob on Terminal-Bench 4.0

IBM Bob Shell 2.1.0 evaluated on Terminal-Bench **4.0.0** with Harbor 0.22.0.

| Scope | Tasks passed | Score |
| --- | ---: | ---: |
| Full benchmark denominator | 30 / 66 | **45.45%** |
| Non-GPU subset | 30 / 63 | 47.62% |

The published result counts a task once if any recorded verifier attempt awarded a reward of `1.0`. The campaign used more than one agent configuration and attempt counts varied by task. Verifier results were available for 62 tasks; the three GPU tasks were unrun and count as not passed on the full denominator.

Reports: [Vals AI comparison](reports/IBM-BOB-TB40-Score-Report.pdf) · [Artificial Analysis comparison](reports/IBM-BOB-TB40-Artificial-Analysis.pdf).

## Reproduce

Recompute the published scores directly from [the per-task verifier counts](results/tb40.csv). The CSV contains counts only; it does not include trial logs or task artifacts.

```bash
python3 scripts/score_tb40.py
```

To run the included `music-harmony` sample, use Linux with Docker, [uv](https://docs.astral.sh/uv/), and an IBM Bob inference API key:

```bash
uv sync --locked
cp .env.example .env  # Set BOB_API_KEY in .env
bash scripts/run_tb40_sample.sh
```

The sample uses `terminal-bench/terminal-bench@4.0.0` from Harbor Hub, Node.js 24.19.0, and the final campaign’s agent limits (160 turns, 30 Bobcoins, 2 GiB Node heap). It enables Bob’s native web tools and loads the bundled workflow skill. The campaign used entitled Java and IBM Z extensions; set `BOB_EXTENSIONS_DIR` to a directory with those VSIX files to include them. The sample writes its results to `jobs/bob-tb40-sample/`. It exercises the same integration on one task; it does not replay the historical campaign. Bob’s backend is service-routed, so new runs can produce different results.
