# Architecture

Turns scanned financial statements (image-only PDFs) into a dataset: JSON per filing as the master, CSV and Excel as exports.
The first application is UK Companies House annual accounts, notes to the financial statements (dataset version 2). What it reached and how to run it: `README.md`.

```
 SOURCE            CATALOG          READING             LAYOUT              PROFILE              CHECKS             EXPORT
 where filings ->  one table of ->  OCR x2 + tie-  ->   lines, paragraphs,  where sections  ->   sums, last year, -> JSON master,
 come from         filings          break, dashes       TABLE ENGINE        start/end, which     figure repair,      CSV, Excel
 (sources/)        (catalog.py)     (ingest/)           (structure/)        headings count       good/likely/check  (quality/export)
                                                                            (profiles/)          (quality/)
                                                                                 ^
                                                        DECIDER (decider/, off): settles notes labelled "check"
```

## What is general and what is specific

| Part | Folder | General? |
|---|---|---|
| Source | `sources/ch_folder/` | Specific: a folder of PDFs named `CRN_year_transaction.pdf` plus the Companies House filing-history CSV. |
| Catalog | `catalog.py` | General mechanism: the SQLite table of filings, the preferred filing per company and period, and the OCR state. Its columns are Companies House-shaped (`crn`, `barcode`, `paper_filed`, `account_type`). |
| Reading | `ingest/` | General: Tesseract, Apple Vision (Mac only), merge, tie-breaker, nil dashes. |
| Layout | `structure/` | General code. Its thresholds are in the profile because they were measured on these scans. |
| Profile | `profiles/uk_notes/` | Specific: what a note heading looks like, where the notes start and end, directors' sections, topic words, thresholds. |
| Checks | `quality/` | General: table sums, this year against last year, confirmed digit repair, labels, scoring. |
| Decider | `decider/` | General mechanism, off. `decider/repair.py` holds a Haiku prompt that re-marks note headings, budget-capped and never run. |
| Export | `quality/export.py` | General writer. Topic columns (DirectorTransactions, Convertible) come from the profile. |

## The two plug-in points

**Source** (`sources/base.py`): `build_index(cfg)` fills the catalog; `company_for(doc, others)` reads the company name from the pages.
Chosen by `source:` in `pipeline/config.yaml`.

**Profile** (`profiles/base.py`, all required):
- `find_marks(doc, cfg)`, `find_directors(doc, cfg, marks)`;
- `flag_topics(notes, statements, report)`: today convertible debt, written to `mentions_convertible` / `convertible_sentences`;
- `NOTES_HEADER`, `PERIOD_HEADER`: page-header patterns that `structure/build.py` removes as furniture;
- `director_notes(notes)`, `directors_transactions(text, *titles)`: used by the export for the director columns;
- `profile.yaml`: its `structure:` block replaces `cfg["structure"]` (a `structure:` block in `config.yaml` is ignored), and its `checks:` keys are added to `cfg["checks"]`.

Chosen by `profile:` in `pipeline/config.yaml`. A profile with no directors' sections or topics returns empty lists and `(False, [])`.

## Adding a new source (for example the Companies House API)

1. Create `sources/<name>/__init__.py` exposing `build_index` and `company_for`.
2. `build_index` downloads or finds the PDFs, then writes one row per filing into the catalog: `catalog.connect`, `ensure_schema`, an insert, then `set_preferred`.
3. Set `source: <name>`. Add retries and a list of failed downloads; keys only in the local `.env`.

## Adding a new profile (for example assets statements)

1. Copy `profiles/uk_notes/` to `profiles/<name>/` and rewrite `find_marks` and `words.py` for the new documents. Return empty lists where a part does not apply.
2. Start `profile.yaml` from the uk_notes values; re-measure the thresholds on 20–50 hand-checked documents.
3. Set `profile: <name>`, and hand-check a fresh sample before quoting any quality figure.

## Known leaks (left on purpose)

- `structure/tidy.py:114–177`: "nominal value" handling for share-capital tables, woven into header repair.
- `structure/build.py:19–23`: Companies House page furniture ("delivered using electronic communications", Companies Act 2006, DocuSign).
- The JSON and CSV schema, `FilingMeta` and the catalog keep Companies House names (`crn`, `barcode`, `paper_filed`, `directors_report`, `mentions_convertible`), because changing them would change the dataset.
- `flag_topics` is tied to one topic (convertible) through those field names.
- Results and page files are sharded by the first two characters of the CRN (`extract.py`, `ingest/run.py`, `ingest/ocr.py`).
- `ingest/sample.py` (micro/dormant strata, barcode test, 2009–2014 split) and `__main__._summary` (2009–2014 split) are this project's sampling, not general.
- `quality/export.py`: £, $ and € in amount and currency parsing.
- `quality/figures.py`, `quality/sums.py`: "nominal", "per share" in the lists of non-money columns. These are general accounting words.

## Rules that keep it honest

- **Byte-identical check:** rebuild the dataset after any refactor and compare it with the earlier one.
- **Raw and final results (since version 2.1):** extract writes `data/results_raw/`; nothing else rewrites it. The compare step reads the raw results of every company it touches and writes `data/results/`, so for the same raw files it gives the same bytes however often it runs. With `checks.compare_years: false` it copies raw to final instead. `extract` and `run` always end with this step.
- **Quality figures:** only from a fresh hand-checked sample, never from data used for tuning.

## Next (each needs its own plan)

- **Decider ladder:** rules, then a local model, then a cheap API model, run only on notes labelled "check". The model may only choose between existing readings or say "unsure". Measure it on about 200 check notes first.
- **Match doubts by cell, not by printed text** (needs row and column in the issue: a format change).

## Around the pipeline

| Folder | What it does |
|---|---|
| `helper/` in `pipeline/` | Optional: Haiku looks at doubtful and missing notes. Its answer counts only if a reading or a sum confirms it. |
| `release/` | From a finished export to a package: Stata files, hand check, info sheet, README, zip. Settings in the `release:` block of the run file. |
| `evaluation/` | How accuracy was measured: setting companies aside (`tiles.py`, `draw_sealed.py`), scoring against answer keys (`evaluate.py`), the page for checking by hand (`check_page.py`), what each part is worth (`measure_parts.py`, `measure_page.py`). |
