import importlib
import sys
import types

from evaluation import measure_parts


def test_every_part_names_something_that_exists():
    from pipeline.config import load_config
    cfg = load_config()
    names = [p[1] for p in measure_parts.PARTS]
    assert len(names) == len(set(names))
    for _, name, changes in measure_parts.PARTS:
        for target, _ in changes:
            if ":" in target:
                module, function = target.split(":")
                assert callable(getattr(importlib.import_module(f"pipeline.{module}"), function)), name
            elif not target.startswith("@"):
                section, key = target.split(".")
                assert key in cfg[section] or target == "structure.tidy", name


def test_swap_reaches_modules_that_imported_the_function(monkeypatch):
    def original(block):
        return "on"
    home, user = types.ModuleType("pipeline.fake_home"), types.ModuleType("pipeline.fake_user")
    for module in (home, user):                 # made-up modules: a swap of a real function would stay for the other tests
        module.work = original
        monkeypatch.setitem(sys.modules, module.__name__, module)
    measure_parts.swap("fake_home:work", lambda block: "off")
    assert home.work(None) == user.work(None) == "off"


def test_key_ids_drop_the_list_number(tmp_path):
    for name in ("01_00001111_2012_a.json", "00002222_2013_b.json"):
        (tmp_path / name).write_text("{}")
    assert measure_parts.key_ids(tmp_path) == {"00001111_2012_a", "00002222_2013_b"}


def test_stage_is_the_first_step_that_went_wrong():
    stage, names = measure_parts.stage, measure_parts.STAGES
    assert stage({"missing_note": ["not found"], "text": ["x"]}, set()) == names[0]
    assert stage({"subsections": ["x"], "name_wrong": ["x"]}, set()) == names[1]
    assert stage({"figure_wrong": ["unexpected text number 3 (1)"], "added": ["3"]}, set()) == names[2]
    assert stage({"row_missing": ["row 'Cash'"]}, {"cash"}) == names[3]
    assert stage({"row_missing": ["row 'Cash'"]}, set()) == names[4]
    assert stage({"added": ["qi"]}, set()) == names[5]
    assert stage({"text": ["similarity 90%"], "added": ["qi"]}, set()) == names[6]
