{{title}}: HOW TO USE THE DATASET
{{version}}

Start with info_sheet.pdf: one page on what this is and how far to trust it.


1. FILES

  info_sheet.pdf   overview on one page
  README.txt       this file
  filings.xlsx     the filings table for Excel
  csv/             filings.csv, notes.csv, note_figures.csv
  stata/           filings.dta, notes.dta, note_figures.dta (Stata 14 or newer)

The CSV and Stata files hold the same data. Use one of them.

  filings        {{filings}} rows    one row per filing
  notes          {{note_rows}} rows  one row per note, or per part of a note that has subheadings
  note_figures   {{figure_rows}} rows  one row per figure in a table

FilingID links the three tables.


2. BEFORE YOU USE IT

- Labels. Each note is labelled:
    good     two separate readings of the page give the same note, no fault found
    likely   no fault found or the doubt was settled, but the note is not fully confirmed
    check    a fault is suspected; see Reasons, and look at the scan
    missing  the note must exist but was not found (a row in notes without text)
  An empty label means a directors' report or statement, not a note.
<!--if measured-->
- Accuracy. A person compared {{checked}} random notes from {{checked}} companies with the scans,
  without seeing the labels. A wrong figure, name or text made a note
  wrong{{slips}}. Fully correct:
    good     {{good_count}}   {{good_right}}  (likely range {{good_range}})
    likely   {{likely_count}}   {{likely_right}}  ({{likely_range}})
    check    {{check_count}}   {{check_right}}  ({{check_range}})
    all notes, weighted by how common each label is: {{all}} ({{all_range}})
<!--end-->
<!--if strict-->
  A stricter test, against exact answer keys for {{strict_filings}} other filings, gave less: {{strict_right}} of
  {{strict_notes}} notes ({{strict_share}}) fully correct, or {{strict_weighted}} weighted by label (likely range {{strict_range}}). It
  compares every row and column name with the key, so it also catches slips that are
  easy to miss by eye. Check the scan where a single figure or name matters.{{strict_note}}
<!--end-->
<!--if helper-->
- Status of a filing was set before Haiku was used and was not updated afterwards.
<!--end-->
- A filing with Status "ok" can still contain notes labelled check. To choose
  notes, use the label of the note, not the status of the filing.
- Thousands. Value is the number as printed. Where Unit shows thousands (such as
  £000 or £'000), multiply by 1,000 yourself. Most figures are in single pounds.
- Several filings for the same period. Keep Preferred = 1 (True in the CSV) for one
  filing per company and period.
- Names are as printed. "Trade debtors" and "Debtors: trade" are not merged.
- Totals are rows like any other. Do not add them to the items they sum.
- CRN and FilingID are text. Read them as text, or leading zeros are lost.


3. OPENING THE FILES

Stata:
  use stata/note_figures.dta, clear
  merge m:1 FilingID using stata/filings.dta, keepusing(Status Preferred PeriodEnd) keep(match) nogenerate
  keep if Preferred == 1 & inlist(NoteLabel, "good", "likely")

Python:
  import pandas as pd
  figures = pd.read_csv("csv/note_figures.csv", dtype={"CRN": str, "FilingID": str, "Number": str}, low_memory=False)

R:
  library(data.table)
  figures <- fread("csv/note_figures.csv", colClasses = list(character = c("CRN", "FilingID", "Number")), encoding = "UTF-8")

Excel: open filings.xlsx. The other two tables have more rows than an Excel sheet can hold.

The CSV files are UTF-8, separated by commas. Texts in notes.csv contain line breaks
inside quotes, so read them with a proper CSV reader, not line by line.


4. COLUMNS

In all three tables
  FilingID        the filing
  Name, CRN       company name and Companies House number
  Year            year in which the accounting period ends

filings
  PeriodEnd       end of the accounting period
  Source          where the text came from (always pdf here)
  Status          ok; needs_review = at least one check on the filing failed; no_notes = no notes found
  NotesGood, NotesLikely, NotesCheck   number of notes with each label
  MissingNotes    numbers of the notes that must exist but were not found
  DirectorTransactionNotes   notes that are about, or mention, transactions with directors
  Preferred       the filing to use for this company and period
  SplitBy         how the notes were separated (always rules here)
  IssueCodes, IssueDetails   the doubts found, as codes and in words
  MentionsConvertible, ConvertibleSentence   whether "convertible" is mentioned, and where

notes
  Number          note number (empty if none was printed or read)
  Section         heading of the note
  Subsection      subheading inside the note
  Text            full text, tables included
  PeriodEnd, Source, Preferred   as in filings
  Page            page of the PDF
  Label, Reasons  the label and the reasons for it
  DirectorTransactions   note = the heading is about transactions with directors or
                  related parties; mentioned = only the text mentions them

note_figures
  Number, Section, Subsection, Page   as in notes
  TableLabel      text that belongs to the table
  LineItem        row name (empty where none was printed or read)
  Column          column name
  ColumnYear      year in the column name, if there is one
  Amount          the figure as printed
  Value           the figure as a number: (1,000) becomes -1000 and a dash becomes 0;
                  empty in {{value_empty}} rows where this was not possible
  Unit, Currency  unit as printed; GBP, EUR or USD where a currency sign was found
  NoteLabel       label of the note the figure belongs to

<!--if helper-->
Marks of the language model
  Helper          (filings, notes) what Haiku confirmed, changed or suggested
  HelperDid       (note_figures) what was done to this figure, such as "changed from 4"
  HelperSuggests  (note_figures) a reading Haiku suggested that was NOT used
  Empty = nothing. Haiku saw only doubtful and missing notes. A figure was accepted only
  if one of our own readings or a sum confirmed it. A note settled with its help is
  labelled likely, never good.
<!--end-->
