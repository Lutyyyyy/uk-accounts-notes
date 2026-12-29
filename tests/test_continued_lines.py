from pipeline.model import Document, Line, Mark, Page, Word
from pipeline.structure import build_notes


def _line(text: str, y: float) -> Line:
    words = []
    x = 120.0
    for token in text.split():
        width = max(9, len(token) * 7)
        words.append(Word(token, x, y, x + width, y + 18, 100))
        x += width + 7
    return Line(words)


def _text(notes) -> str:
    return "\n".join(block.text for note in notes for block in note.blocks)


def test_page_continuation_furniture_is_removed_without_eating_prose_or_a_heading():
    pages = [
        Page(1, 1000, 1400, [
            _line("3. CREDITORS:", 100),
            _line("Amounts falling due within one year", 135),
            _line("The company continued to develop.", 220),
            _line("dependent upon continued support", 280),
        ]),
        Page(2, 1000, 1400, [
            _line("' NOTES TO THE ABBREVIATED ACCOUNTS (CONTINUED)", 80),
            _line("3. CREDITORS:", 130),
            _line("Amounts falling due within one year (continued)", 165),
            _line("seeeees .. continued", 210),
            _line("seee ote continued", 250),
            _line("continued...", 290),
            _line("continued impairment of fixed assets", 350),
            _line("Operating activities (continued)", 410),
            _line("Accounting policies (continued)", 1300),
        ]),
    ]
    doc = Document("synthetic", "pdf", pages)

    mark = Mark(
        "note", 1, 0, "3", "CREDITORS: Amounts falling due within one year", [2, 6]
    )
    text = _text(build_notes(doc, [mark], {}))

    assert "NOTES TO THE ABBREVIATED ACCOUNTS" not in text
    assert "Amounts falling due within one year" not in text
    assert "seeeees" not in text
    assert "seee ote" not in text
    assert "continued..." not in text
    assert "The company continued to develop." in text
    assert "dependent upon continued support" in text
    assert "continued impairment of fixed assets" in text
    assert "Operating activities (continued)" in text
    assert "Accounting policies (continued)" not in text
