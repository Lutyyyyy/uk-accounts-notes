from pipeline.model import Document, Line, Mark, Page, Word
from pipeline.structure import build_notes
from pipeline.structure.words import correct_heading


def _line(text: str, y: float) -> Line:
    words = []
    x = 50
    for token in text.split():
        words.append(Word(token, x, y, x + max(10, len(token) * 7), y + 18))
        x = words[-1].x1 + 8
    return Line(words)


def test_repairs_one_heading_glyph_mixup_and_preserves_case():
    assert correct_heading("ACCOUNTING POLICTES") == "ACCOUNTING POLICIES"
    assert correct_heading("TANGIBLE FLXED ASSETS") == "TANGIBLE FIXED ASSETS"
    assert correct_heading("FEXED ASSETS") == "FIXED ASSETS"
    assert correct_heading("Accounting pohcies") == "Accounting policies"
    assert correct_heading("Tangibie fixed assets") == "Tangible fixed assets"
    assert correct_heading("Protit and loss account") == "Profit and loss account"
    assert correct_heading("Uitimate controlling party") == "Ultimate controlling party"
    assert correct_heading("GREDITORS AMOUNTS FALLING DUE") == "CREDITORS AMOUNTS FALLING DUE"


def test_leaves_non_dictionary_words_typographical_errors_and_numbers_alone():
    unchanged = (
        "Montgomery and Bulloch",
        "Authorised judgements",
        "Transcations and committments",
        "Sharecapital 2011",
        "MiXeD accounting",
    )
    for heading in unchanged:
        assert correct_heading(heading) == heading


def test_only_note_and_subsection_headings_are_repaired():
    page = Page(
        1,
        1000,
        1400,
        [
            _line("1 Protit and loss account", 100),
            _line("Protit in body text", 170),
            _line("a Tangibie fixed assets", 240),
            _line("Transcations remain", 310),
        ],
    )
    marks = [
        Mark("note", 1, 0, "1", "Protit and loss account"),
        Mark("subsection", 1, 2, "a", "Tangibie fixed assets"),
    ]

    note = build_notes(Document("synthetic", "pdf", [page]), marks, {})[0]

    assert note.title == "Profit and loss account"
    assert note.blocks[0].text == "Protit in body text"
    assert note.subsections[0].heading == "a Tangible fixed assets"
    assert note.subsections[0].blocks[0].text == "Transcations remain"
