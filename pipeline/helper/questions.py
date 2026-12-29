"""The wording of the questions. Every one of them was tested against scans before use."""
from __future__ import annotations

FIGURE = """One figure on this scan is marked with a red box. Which characters are printed inside the box? Copy them exactly, with commas, brackets, pound sign and minus or dash. The red box itself is not part of the scan.
Answer: {"figure": "..."} or {"figure": "unreadable"}"""

COLUMNS = """The picture shows one note. Our program read this table from it, but its column names are missing or wrong:
%s
The table has %d columns after the row name. Which name is printed over each of them, from left to right? A name can stand on several lines ("2014" above "£" gives "2014 £"), or once over two columns (then give it to both). Copy only what is printed directly over that column; a line that introduces the whole table ("Allotted, issued and fully paid") is no column name. If nothing is printed over a column, use "". If our table has the wrong number of columns, answer {"names": "wrong table"}.
Answer: {"names": ["...", ...]}"""

MISSING = """The pictures show the pages %s of the notes to the accounts. Our program found these notes: %s. It did not find a note with the number %s.
Below are the lines our program read on these pages, each with its page:line. Is the heading of note %s printed on these pages? The number may be misread in our lines, or printed on its own line. Say which line holds the heading and copy the heading from the picture, without the number. If the number %s is not used, or the note is not on these pages, say so; gaps in the numbering are common.
Answer: {"line": "page:line", "heading": "..."} or {"line": null}

%s"""

TABLE = """The picture shows one note of the accounts, "%s". Copy its table. Give every printed row from top to bottom, also heading rows without figures (then the figures are "") and totals without a name (then the name is ""). A row name printed on two lines is one row. Copy every figure exactly, with commas and brackets; a printed dash is "-"; an empty place is "". Do not add up, do not fill in, do not leave out a column. If a figure cannot be read with certainty, write "?".
Answer: {"columns": ["name over column 1", ...], "rows": [["row name", "figure in column 1", ...], ...]}; "columns" does not count the row names."""

NUMBER = """One line on this scan of the notes to the accounts is marked with a red box. The red box is not part of the scan. Is this line the heading of a note of its own, and which note number is printed in front of it (or just above it)? Notes found before it: %s. Notes found after it: %s.
"note" = a heading of its own with a printed note number; "unnumbered" = a heading of its own, but no number is printed; "part" = a subheading, a person, a row or column name, or any other text inside a note; "other" = not in the notes at all.
Answer: {"kind": "note" or "unnumbered" or "part" or "other", "number": "the printed number" or null}"""

EMPTY = """The first picture begins with the heading of a note, "%s". Our program found no text for this note. Below are the lines our program read from that heading on, each with its page:line. Which lines belong to this note? The note ends where the next note's heading begins; page numbers, page headers and footers do not belong to it. A subheading, a table or its total still belongs to it.
Answer: {"from": "page:line", "to": "page:line"} without the heading itself, or {"from": null} if nothing is printed under this heading before the next one.

%s"""

ROW = """One row of a table on this scan is marked with a red box. The red box is not part of the scan. Our program read no figures in this row. The table has %d column(s) after the row name: %s. Which figures are printed in this row, from left to right? Copy them exactly, with commas and brackets; a printed dash is "-"; an empty place is "". A row name can go on in the next line, with the figures there; then give those figures and set "continues" to true. Figures of other rows do not count. If a figure cannot be read with certainty, write "?".
Answer: {"figures": ["...", ...], "continues": true or false}"""
