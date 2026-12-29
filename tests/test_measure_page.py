import csv

import pytest

from evaluation import measure_page


def write(path, rows):
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def test_page_adds_the_sets_and_names_parts_without_effect(tmp_path):
    part = lambda s, name, right, error="": {"set": s, "part": name, "notes": 10, "right": right, "error": error}
    write(tmp_path / "parts.csv", [part("a", "full pipeline", 8), part("b", "full pipeline", 7), part("a", "sums", 5), part("b", "sums", 7),
                                   part("a", "ones", 8), part("b", "ones", 7)])
    write(tmp_path / "trace.csv", [{"set": "a", "right": 8, "subheadings": 2, "title or words of the text misread": 3, "figures": 100, "figures_wrong": 6, "value_wrong": 2}])
    page = measure_page.page(tmp_path)
    assert "sums: 15 notes right with it, 12 without it" in page
    assert "No loss on these notes:</b> ones." in page
    assert "In 2 of them (40%)" in page and "98% have the right value" in page
    write(tmp_path / "parts.csv", [part("a", "full pipeline", 8), part("a", "sums", "", "KeyError")])
    with pytest.raises(SystemExit):
        measure_page.page(tmp_path)
