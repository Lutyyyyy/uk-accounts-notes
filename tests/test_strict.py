from copy import deepcopy

import pytest

from pipeline.model import Block, Issue, Note, Subsection
from pipeline.quality.labels import label_notes
from pipeline.quality.strict import doubts


def note(**changes):
    values = dict(title="Tangible fixed assets", text="Fixed assets are stated at cost less depreciation.",
                  headers=["", "2013 £", "2012 £"], rows=[["Cost", "", ""], ["At 31 March 2013", "1,200", "900"]], subs=[])
    values.update(changes)
    return Note("2", values["title"], 3, [Block("text", 3, values["text"]),
                Block("table", 3, headers=values["headers"], rows=values["rows"])],
                [Subsection(heading, 3) for heading in values["subs"]])


def label(first, second="same", issues=()):
    notes = [first]
    others = [deepcopy(first)] if second == "same" else second
    issues = [*issues, *doubts(notes, others)]
    label_notes(notes, issues)
    return first.label, first.reasons


def test_a_note_which_both_readings_give_is_good():
    assert label(note()) == ("good", [])


@pytest.mark.parametrize("changes, part", [
    ({"rows": [["Cost", "", ""], ["At 31 March 2013", "1,200", "400"]]}, "figures"),
    ({"rows": [["At 31 March 2013", "1,200", "900"]]}, "rows"),
    ({"subs": ["Goodwill"]}, "subheadings"),
    ({"text": "Something else is printed here about the depreciation."}, "text"),
])
def test_a_difference_between_the_readings_makes_it_likely(changes, part):
    assert label(note(), [note(**changes)]) == ("likely", [f"the two readings differ: {part}"])


def test_missing_second_reading_or_partner_makes_it_likely():
    assert label(note(), None) == ("likely", ["read only once"])
    assert label(note(), [])[0] == "likely"


@pytest.mark.parametrize("changes, reason", [
    ({"title": "Protit and loss account"}, "unusual word: Protit"),
    ({"title": "TANGIBLE FLXED ASSETS"}, "unusual word: FLXED"),
    ({"text": "Fixed assets are stated at cost less depreciatton."}, "unusual word: depreciatton"),
    ({"rows": [["At 3L March 2013", "1,200", "900"]]}, "unusual date: At 3L March 2013"),
    ({"rows": [["At 31 May 201!", "1,200", "900"]]}, "unusual date: At 31 May 201!"),
    ({"rows": [["Additions", "53]", "900"]]}, "unusual sign in a figure"),
    ({"rows": [["Disposals )", "", ""], ["Additions", "5", "900"]]}, "a figure may be lost"),
    ({"text": "a"}, "very short text"),
])
def test_signs_of_a_misreading_make_it_likely_even_if_both_readings_agree(changes, reason):
    assert label(note(**changes)) == ("likely", [reason])


@pytest.mark.parametrize("changes", [
    {"title": "Related party: Montgomery Holdings Limited"},          # a name, no look-alike of a known word
    {"rows": [["At 1st March 2013", "1,200", "(900)"]]},
    {"rows": [["At 31 March 2013", "-", "12.5%"]]},
    {"rows": [["Ordinary shares (note 4)", "", ""], ["Additions", "£5", "900"]]},
    {"text": "Balances:"},
])
def test_usual_printing_stays_good(changes):
    assert label(note(**changes)) == ("good", [])


def test_a_found_fault_stays_check_and_keeps_its_own_reason():
    fault = Issue("wrong_sum", "Total", "warn", 3, 0)
    assert label(note(title="Protit and loss account"), None, [fault]) == ("check", ["does not add up: Total"])


def test_labels_can_be_set_again_from_the_issues():
    first = note(title="Protit and loss account")
    issues = doubts([first], [deepcopy(first)])
    for _ in range(2):
        label_notes([first], issues)
    assert (first.label, first.reasons) == ("likely", ["unusual word: Protit"])
