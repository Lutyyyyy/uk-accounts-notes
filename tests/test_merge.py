"""Joining two OCR readings: gaps are filled, forms improved, doubts noted; nothing else changes."""
import pymupdf
import pytest

from pipeline.ingest.merge import merge
from pipeline.ingest.vision import available, parse, vision_pdf
from pipeline.ingest.tiebreak import settle
from pipeline.model import Document, Line, Page, Reread, Rereads, Word

CFG = {"second_ocr": {"margin_width_share": .24, "min_overlap": .5}}


def word(text, x0, y0=100, width=None):
    return Word(text, x0, y0, x0 + (width or 12 * len(text)), y0 + 20)


def run(first, second):
    def doc(rows):
        return Document("X", "pdf", [Page(1, 1000, 1400, [Line(list(r)) for r in rows])], engine="e")
    joined, done = merge(doc(first), doc(second), CFG)
    return joined.pages[0].lines, done


def test_lost_note_number_is_added():
    lines, done = run([[word("Debtors", 200)]], [[word("8", 100), word("Debtors", 200)]])
    assert lines[0].text == "8 Debtors" and done["note number"] == 1


def test_lone_number_beside_a_figure_or_without_a_line_is_not_added():
    lines, _ = run([[word("1,234", 200)]], [[word("8", 100), word("9", 100, 900)]])
    assert [l.text for l in lines] == ["1,234"]


def test_text_outside_the_margin_and_words_are_not_added():
    lines, _ = run([[word("Debtors", 200)]], [[word("8", 500), word("extra", 600)]])
    assert lines[0].text == "Debtors"


def test_missed_amount_is_added():
    lines, _ = run([[word("Trade debtors", 200)]], [[word("12,345", 700)]])
    assert lines[0].text == "Trade debtors 12,345"


@pytest.mark.parametrize("digit", ["1", "£1"])
def test_missed_single_digit_in_a_numeric_column_is_added(digit):
    lines, done = run(
        [[word("Ordinary shares", 200, 100)]],
        [[word("2010", 820, 60, 40)], [word("Ordinary shares", 200, 100), word(digit, 840, 100, 20)]],
    )
    assert [l.text for l in lines] == [f"Ordinary shares {digit}"] and done["single digit"] == 1


def test_page_number_and_running_text_digit_are_not_added():
    lines, done = run(
        [[word("2010", 770, 60, 40)], [word("The company had", 600, 100)], [word("Page", 800, 900)]],
        [[word("2010", 770, 60, 40)],
         [word("The company had", 600, 100), word("1", 790, 100, 20)],
         [word("Page", 800, 900), word("3", 850, 900, 10)]],
    )
    assert [l.text for l in lines] == ["2010", "The company had", "Page"] and not done


def test_single_digit_far_from_a_numeric_column_is_not_added():
    lines, done = run([[word("Share capital", 200)]], [[word("Share capital", 200), word("2", 700, width=10)]])
    assert [l.text for l in lines] == ["Share capital"] and not done


def test_an_unsure_sign_gives_way_to_a_digit_of_the_second_reading():
    def read(conf):
        ours = word("|", 820, 100, 75)
        ours.conf = conf
        return run([[word("Total share capital:", 100, 100), ours]], [[word("2", 870, 100, 15)]])[0][0].text
    assert read(5) == "Total share capital: 2"
    assert read(90) == "Total share capital: |"


def test_same_digits_take_the_better_form_and_keep_the_other():
    for ours, theirs in (("2.076", "2,076"), ("{3,186}", "(3,186)"), ("16643", "16,643"), ("|", "1")):
        lines, _ = run([[word(ours, 700, width=60)]], [[word(theirs, 700, width=60)]])
        assert (lines[0].words[0].text, lines[0].words[0].alt) == (theirs, ours)


def test_good_form_is_not_made_worse():
    lines, _ = run([[word("38,251", 700)]], [[word("38.251", 700)]])
    assert (lines[0].words[0].text, lines[0].words[0].alt) == ("38,251", "")


def test_other_digits_are_only_marked():
    lines, done = run([[word("41,325", 700)]], [[word("1,325", 700, width=72)]])
    assert (lines[0].words[0].text, lines[0].words[0].alt) == ("41,325", "1,325") and done["doubt"] == 1


def test_split_figure_is_joined_but_the_next_columns_dash_stays():
    lines, _ = run([[word("9,", 700, width=20), word("036", 725, width=40), word("-", 772, width=8)]], [[word("9,036", 700, width=85)]])
    assert [w.text for w in lines[0].words] == ["9,036", "-"]


def test_words_with_letters_are_left_alone():
    lines, done = run([[word("1s", 300)]], [[word("15", 300)]])
    assert lines[0].words[0].alt == "" and not done


def test_parse_tool_output():
    pages = parse("1\t1.0\t0.1\t0.2\t0.1\t0.01\tDebtors\n", [(1000, 1400), (1000, 1400)])
    assert pages[0] == [] and (pages[1][0].text, pages[1][0].x0, pages[1][0].y0) == ("Debtors", 100, 280)


@pytest.mark.skipif(not available(), reason="Apple Vision needs macOS")
def test_second_ocr_reads_a_page_in_the_units_of_the_first(tmp_path):
    pdf = tmp_path / "x.pdf"
    with pymupdf.open() as d:
        d.new_page(width=595, height=842).insert_text((100, 200), "Trade debtors 12,345", fontsize=14)
        d.save(pdf)
    first = Document("x", "pdf", [Page(1, 1653, 2339)])
    second = vision_pdf(pdf, first, {"paths": {"data_dir": tmp_path}, "second_ocr": {"dpi": 200}})
    words = [w for l in second.pages[0].lines for w in l.words]
    assert [w.text for w in words] == ["Trade", "debtors", "12,345"]
    assert abs(words[0].x0 - 100 * 200 / 72) < 15 and words[0].x1 < words[2].x0


def test_obvious_slip_of_the_second_ocr_is_ignored():
    for ours, theirs in (("386,382", "86,38"), ("2011", "201"), ("£107,000)", "107,00)")):
        lines, done = run([[word(ours, 700, width=80)]], [[word(theirs, 700, width=80)]])
        assert not lines[0].words[0].doubt and done["slip ignored"] == 1


def _settled(tesseract, vision, text="4,325", alt="1,325"):
    w = Word(text, 700, 100, 760, 120, alt=alt, doubt=True)
    doc = Document("X", "pdf", [Page(1, 1000, 1400, [Line([w])])])
    settle(doc, Rereads("X", [Reread(1, 700, 100, text, alt, tesseract, vision)]))
    return w.text, w.doubt


def test_third_reading_needs_both_programs():
    assert _settled(["1,325", "1,325"], "1,325") == ("1,325", False)
    assert _settled(["4,325", "4,325"], "4,325") == ("4,325", False)
    assert _settled(["4,325", "4,325"], "1,325") == ("4,325", True)       # each repeats itself
    assert _settled(["1999", "| 999"], "666|", "999", "666") == ("999", True)
    assert _settled(["57,739"], "57 739", "37,739", "57,739") == ("57,739", False)
    assert _settled(["1,325"], "4,325") == ("4,325", True)                # they swapped sides
    assert _settled(["11,325"], "11,325") == ("4,325", True)              # a third figure


def test_figure_read_alike_by_both_is_trusted_whatever_the_first_confidence():
    first, second = word("13,676", 100), word("13,676", 100)
    first.conf = 20
    lines, _ = run([[first]], [[second]])
    assert lines[0].words[0].conf >= 90
