from pipeline.model import Document, Line, Mark, Page, Word
from pipeline.structure import build_notes
from pipeline.structure.words import correct_text


def _line(text: str, y: float, x: float = 100) -> Line:
    words = []
    for token in text.split():
        words.append(Word(token, x, y, x + max(10, len(token) * 7), y + 18))
        x = words[-1].x1 + 8
    return Line(words)


def test_repairs_one_unique_mixup_and_leaves_lookalikes_alone():
    text = "Depreciation 1s provided; £1s paid; arc lamps; Rareword 2011s https://x.test/penod"
    assert correct_text(text) == (
        "Depreciation is provided; £1s paid; arc lamps; Rareword 2011s https://x.test/penod"
    )

    assert correct_text("1s listed") == "1s listed"


def test_repairs_general_single_mixups_only_when_unique():
    assert correct_text("penod liabilitics carned tts followimg nght") == (
        "period liabilities carned its following right"
    )


def test_build_changes_text_but_not_heading():
    page = Page(
        1,
        1000,
        1400,
        [
            _line("1 Penod policies", 100, 50),
            _line("Depreciation 1s provided", 170),
        ],
    )
    doc = Document("synthetic", "pdf", [page])
    note = build_notes(doc, [Mark("note", 1, 0, "1", "Penod policies")], {})[0]

    assert note.title == "Penod policies"
    assert note.blocks[0].text == "Depreciation is provided"


def test_build_leaves_a_one_word_heading_like_block_alone():
    page = Page(1, 1000, 1400, [_line("1 Policies", 100, 50), _line("penod", 170)])
    doc = Document("synthetic", "pdf", [page])

    note = build_notes(doc, [Mark("note", 1, 0, "1", "Policies")], {})[0]

    assert note.blocks[0].text == "penod"
