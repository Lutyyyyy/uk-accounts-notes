# Notes to company accounts, from scans to data

A pipeline that turns scanned company accounts into tables: every note with its heading, text and tables, every figure with its row and column name. It runs on one Mac, almost without paid services, and says for each note how far it can be trusted.

First dataset: the notes of UK Companies House accounts, 2009–2015.

## How it works

![Scans are read by Tesseract and Apple Vision, compared, turned into notes and tables by rules, checked and exported, all on one Mac; an LLM outside it answers questions about doubtful spots only](docs/pipeline.svg)

One real note on its way from the scan to the data:

![A scanned note on debtors and the six rows of data made from it](docs/example_compact.png)

The same note in [seven steps](docs/how_it_works.png).

- **Two independent readings.** Where they differ, the spot is enlarged and read again. A figure on which they cannot agree is marked.
- **Rules, not a language model, build the data.** A new rule needs a fault seen in at least three companies and must pass fixed tests before it is kept.
- **Every note has a label.** `good`: both readings give the same note. `likely`: no fault found, not fully confirmed. `check`: a fault is suspected. In the hand check 96 %, 88 % and 40 % of them were fully correct.
- **A language model may only choose, never invent.** Claude Haiku, a small model, saw only the doubtful spots. A figure or name from it is used only if our own readings of the page or a sum support it. It may also correct where a note begins and settle a warning. Changes are marked in the data.
- **Accuracy is measured on companies kept aside** while the rules were written.

## Results

<table>
<tr><td>Filings</td><td>170,804 scanned PDFs of 33,473 companies, 1,006,817 pages</td></tr>
<tr><td>Found</td><td>647,314 notes, 2.8 million table figures</td></tr>
<tr><td>Filings with notes found</td><td>97.8 %</td></tr>
<tr><td>Notes found, of those known to exist</td><td>98.8 %</td></tr>
<tr><td>Notes fully correct, checked by a person</td><td><b>89 %</b> (range 84–94 %) of 150 notes</td></tr>
<tr><td>Notes fully correct, against exact answer keys</td><td><b>79 %</b> (range 68–88 %, weighted) of 123 notes</td></tr>
<tr><td>Figures with the right value, same keys</td><td><b>97 %</b> of 556</td></tr>
<tr><td>Figures also under exactly the right row and column name</td><td><b>82 %</b> of 556</td></tr>
</table>

"Fully correct" is strict: heading, borders, text, every figure and every name. One wrong column name makes a note wrong.

- **Filings without notes** are mostly dormant or micro-entity accounts.
- **Check by a person:** 150 random notes of 150 companies; three tiny slips were let through.
- **Answer keys:** 90 of the 123 notes were fully correct; 79 % is weighted by how common each label is.
- **Row and column names:** 93 % instead of 82 % without one unusual filing.

## Limits

- This repository holds the code and the results. The dataset and the scans are not in it.
- Row and column names are copied as printed, not standardised.
- Unusual layouts lose column names or subheadings: the most common faults ([what each part does, and where it goes wrong](docs/what_each_part_does.png)).
- The answer keys are small: 123 notes of 30 filings for the final test, made by two AI readings of the scans; a person settled the differences. Seven of them were first counted as wrong only because the key wrote the same thing differently ("1." for "1"); the scorer was corrected after the final test. Before the correction: 83 of 123, or 73 % weighted.
- The rules are made for UK accounts. Other documents need their own profile (`ARCHITECTURE.md`).

## Use

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt     # also: brew install tesseract
.venv/bin/python -m pipeline index    --config runs/<run>.yaml
.venv/bin/python -m pipeline run      --config runs/<run>.yaml         # read, build, export
.venv/bin/python -m pytest -q
```

Settings of a run: copy `runs/example.yaml`. How the code is built, and how to add other documents: `ARCHITECTURE.md`. How the accuracy was measured: `evaluation/` and `release/hand_check.py`. The second reading needs macOS; elsewhere set `second_ocr: mode: off`, at a clear loss of quality.
