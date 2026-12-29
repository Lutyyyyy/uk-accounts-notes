import numpy
import pymupdf

from pipeline.ingest.dashes import add_dashes, dash_in, empty_cells, find_dashes
from pipeline.model import Document, Line, Page, Rereads, Word

W, H = 2480, 3508
K = 72 / 300


def word(text, x0, y, x1):
    return Word(text, x0, y, x1, y + 30, 90)


def page(*extra):
    return Document("f", "pdf", [Page(1, W, H, [
        Line([word("2012", 1500, 100, 1580), word("2011", 1900, 100, 1980)]),
        Line([word("Trade", 200, 200, 300), word("1,000", 1490, 200, 1580), word("2,000", 1890, 200, 1980)]),
        Line([word("Other", 200, 300, 300), word("500", 1520, 300, 1580), *extra]),
        Line([word("Total", 200, 400, 300), word("1,500", 1490, 400, 1580), word("2,000", 1890, 400, 1980)]),
    ], None)])


def pdf(tmp_path, *boxes):
    d = pymupdf.open(); p = d.new_page(width=W * K, height=H * K)
    for box in boxes:
        p.draw_rect(pymupdf.Rect(*[v * K for v in box]), color=None, fill=(0, 0, 0))
    d.save(tmp_path / "f.pdf")
    return tmp_path / "f.pdf"


def test_only_the_empty_cell_is_looked_at():
    cells = empty_cells(page().pages[0])
    assert len(cells) == 1 and cells[0][0] < 1890 and cells[0][1] == 300
    assert empty_cells(page(word("7", 1960, 300, 1975)).pages[0]) == []


def test_printed_dash_is_found_and_added_also_over_a_rule(tmp_path):
    doc = page()
    found = find_dashes(pdf(tmp_path, (1960, 314, 1972, 318), (1850, 328, 1990, 331)), doc)
    assert len(found) == 1 and add_dashes(doc, Rereads("f", [], found)) == 1
    assert [w.text for w in doc.pages[0].lines[2].words] == ["Other", "500", "-"]


def test_misread_mark_gives_way_to_the_dash(tmp_path):
    doc = page(word(":", 1960, 300, 1972))
    assert add_dashes(doc, Rereads("f", [], find_dashes(pdf(tmp_path, (1960, 314, 1972, 318)), doc))) == 1
    assert [w.text for w in doc.pages[0].lines[2].words][-1] == "-"


def test_nothing_is_invented(tmp_path):
    for boxes in ([], [(1960, 314, 1964, 317)], [(1850, 314, 1990, 317)], [(1960, 314, 1972, 318), (1920, 310, 1930, 320)], [(1960, 302, 1972, 328)]):
        assert find_dashes(pdf(tmp_path, *boxes), page()) == [], boxes
    assert dash_in(numpy.zeros((0, 0), dtype=bool), 30) is None
