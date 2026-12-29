import pytest

from pipeline.model import Block, Document, Note
from pipeline.quality.checks import check
from pipeline.quality.labels import label_notes


def issues_for(*names):
    table = Block("table", 7, headers=["", "2011"], rows=[[name, "1"] for name in names])
    note = Note("2", "Fixed assets", 7, [table])
    issues = check(Document("filing", "pdf", []), [note], {})
    return note, [issue for issue in issues if issue.code == "impossible_date"]


@pytest.mark.parametrize("name", [
    "At 34 March 2011",
    "At 3tst July 2010",
    "At 0 January",
    "Asat 34 March 2011",
    "At 34st March 2011",
    "At 31 April 2012",
    "1 January 2011 and 34 December 2011",
    "60 March 2011",
    "At 34 aprıl 2012",
])
def test_impossible_date_in_a_row_name_warns(name):
    _, issues = issues_for(name)
    assert [(issue.detail, issue.severity, issue.page, issue.note) for issue in issues] == [
        (name, "warn", 7, 0),
    ]


@pytest.mark.parametrize("name", [
    "At 31 March 2011",
    "At 29 February 2011",
    "At 3lst July 2010",
    "At Ist March 2013",
    "At 3Ist March 2013",
    "At 3l March 2013",
    "At31 March 2013",
    "Asat1 April 2010",
    "AL31 March 2013",
    "As at 31st March 2011",
    "60 March tickets",
    "Tickets 60 March",
    "December 2012 December 2012",
])
def test_date_lookalikes_stay_unchanged(name):
    _, issues = issues_for(name)
    assert issues == []


def test_only_row_names_are_checked_and_reason_changes_the_label():
    table = Block("table", 7, text="At 34 March 2011", headers=["At 34 March 2011", "2011"],
                  rows=[["At 34 March 2011", "1"]])
    note = Note("2", "At 34 March 2011", 7, [Block("text", 7, "At 34 March 2011"), table])
    issues = check(Document("filing", "pdf", []), [note], {})
    found = [issue for issue in issues if issue.code == "impossible_date"]
    assert len(found) == 1
    label_notes([note], issues)
    assert (note.label, note.reasons) == ("check", ["date that does not exist: At 34 March 2011"])
