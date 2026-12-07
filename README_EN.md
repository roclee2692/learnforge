# LearnForge v0.2

[简体中文](README.md) · **English** · [Deutsch](README_DE.md)

**A local-first learning engine.** Keep your question bank, attempts, error notes and study notes in a directory you control. You can switch chat hosts without moving your study history. Code handles objective grading, answer verification, record keeping and review priorities. AI is optional for explanations, coaching and rubric-based grading of written answers. The first two subject packs cover operating systems (OS) and database principles (DB).

## Try it in five minutes, no model account required

Install Git and uv, then run the commands below. The project requires Python 3.11 or newer; the example selects 3.13. The optional `book` extra reads PDFs with a text layer. Keep the checkout because this is an editable installation.

```bash
git clone https://github.com/roclee2692/learnforge.git
cd learnforge
uv tool install --python 3.13 -e '.[book]'
```

If your shell cannot find `lf`, run `uv tool update-shell` and reopen the terminal. Run `lf init-data` only for first-time setup: it installs the two Chinese-language packs and diagnostic papers and rewrites your user-level LearnForge configuration (setting the default data location and removing any global model settings). **If you already have data, skip initialization.** Run from your existing data directory, or use `LF_DATA=/path/to/existing-data lf where` to confirm the path and set the same variable when starting the web app.

```bash
lf init-data "$HOME/learnforge-data"
lf serve --open
```

If the browser does not open, go directly to the [single-question demo](http://127.0.0.1:8765/?view=quiz&ids=os-seed-0001). Submit an answer, then open the review panel («复习面板») to see the scoring and recording flow. The server listens locally. If the default port is busy, run `lf serve --open --port 8766` and change the port in the link to 8766. Press Ctrl+C to stop the server. The interface and bundled questions are primarily in Chinese; the three languages refer to the documentation.

## One engine, one data directory, several ways to use it

| Entry point | How to start |
| --- | --- |
| Local web app | Run `lf serve --open`; no chat host required. |
| Command line | Run `lf --help` for commands and `lf where` for the active data location. |
| MCP chat host | Configure a host that supports local stdio MCP to run `lf` (an absolute path if needed) with the argument `mcp`. The [desktop extension sources](packaging/mcpb/) launch an installed engine but do not install it. In-chat question cards depend on host support. |

When optional AI features are used with a configured compatible API, the web app can send questions, answers or grading materials to that provider. Without an API key, you can inspect the prompt before copying it. A chat host can also process tool output. **Local-first describes data storage and core study workflows; it does not mean all content stays on your device when you use AI.**

## How learning works, and what the scores mean

- **Attempt before revealing.** Practice cards hide the answer by default. Use hints in order where available. Each diagnostic paper has 20 questions worth 100 points in total; written answers can remain pending.
- **Verify before explaining.** Calculators can check supported exercises. SQL grading runs queries against the SQLite fixtures configured for the pack; passing them is not proof of equivalence on every dataset or database.
- **Use attempts to plan review, not to predict exam grades.** Attempts and corrections are recorded as events. Work on the same skill on the same day is aggregated. Recommendations appear on demand, and `--minutes` is a target rather than a hard limit. Dashboard mastery is an estimate, not the score earned on the diagnostic paper.
- **Keep practice separate from assessment.** Reserve past papers you can use for an independent holdout instead of adding them to practice. The separation depends on engine access paths and host rules; it is not an operating-system sandbox. In v0.2, imports report verification after writing, not as a pre-import gate. Automated generation, deduplication and stronger holdout isolation are future work.

## Command examples

Run these examples individually as needed, not as an installation script. The exam-date example changes the current pack settings. Before running a holdout, import a separately prepared JSONL paper with `lf holdout add os ./held-out-paper.jsonl`. Take the test on your own in the terminal rather than sending the paper to a chat host.

```bash
lf today --minutes 60
lf stats --pack os
lf paper db
lf calc os.page_replace '{"frames":3,"refs":[1,2,3,1,4],"algo":"LRU"}'
lf sql db "SELECT Sname FROM Student WHERE NOT EXISTS (SELECT 1 FROM SC WHERE SC.Sno=Student.Sno AND Cno='1')" --dataset school_edge
lf pack os set exam_date 2027-01-10
lf book add os ./textbook.pdf --name os-textbook --offset 12
lf book find os "银行家算法" --json
lf holdout run os
```

The book example uses a PDF with a text layer that you are authorized to use. Printed page = PDF viewer page − offset. The example value `12` applies when printed page 1 is viewer page 13. Run OCR on scanned pages first and use `book find` to check the citation. The included exam topic weights are estimates; adjust them for your own textbook and syllabus.

## Development and project notes

From the checkout, run the commands below. `lf verify` checks questions with available verifiers in the selected data directory; it does not test every question.

```bash
uv run --python 3.13 python -m unittest discover tests
lf verify --json
```

- [Project context and design goals](CONTEXT.md) · [Design decisions and historical host notes](docs/decisions.md)
- [Engine](src/learnforge/) · [Tests](tests/) · [Practice](skills/lf-quiz/SKILL.md) · [Teaching](skills/lf-teach/SKILL.md) · [Review](skills/lf-review/SKILL.md) · [Study planning](skills/lf-plan/SKILL.md)
- Subject pack references: [Operating systems](src/learnforge/packs/os/sources.md) · [Database principles](src/learnforge/packs/db/sources.md)
