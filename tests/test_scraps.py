import pytest

from pipeline.structure.words import correct_text, drop_scrap


@pytest.mark.parametrize("text, expected", [
    ("Payable under the rules of the scheme. s", "Payable under the rules of the scheme."),
    ("A right to pay less or to receive more. tas", "A right to pay less or to receive more."),
    ("a", ""),
    ("Stock, work in progress, etc", "Stock, work in progress, etc"),
    ("Goods, tools and so on. etc", "Goods, tools and so on. etc"),
    ("The rate is 20%. 5", "The rate is 20%. 5"),
    ("Due to J. Smith Ltd. A", "Due to J. Smith Ltd. A"),
    ("as set out below. and", "as set out below. and"),
    ("nil", "nil"),
])
def test_scraps_go_and_words_stay(text, expected):
    assert drop_scrap(text) == expected


def test_a_common_misreading_is_no_known_word():
    assert correct_text("creditors and other habilities") == "creditors and other liabilities"
