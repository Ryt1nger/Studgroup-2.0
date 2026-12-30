import pytest

from studgroup_api.adapters.ranepa_collection import attendance, grades
from studgroup_api.application.academic_data import merge_schedule
from studgroup_api.domain.bootstrap import BootstrapFailure


def test_unmarked_is_distinct():
    metrics = [
        ("Присутствовал", "15"),
        ("Уважительные", "3"),
        ("Неуважительные", "1"),
        ("Не отмечен", "4"),
    ]
    states = attendance([dict(subject="A", metrics=metrics)])[0]["states"]
    assert states == dict(present="15", excused="3", unexcused="1", unmarked="4")
    with pytest.raises(BootstrapFailure):
        attendance([dict(subject="A", metrics=metrics[:-1])])


def test_grades_are_bounded_and_zero_is_data():
    assert [r["score"] for r in grades([["A", "0"], ["B", "90,5"], ["C", "100"]])] == [0, 90.5, 100]
    for value in ["", "-", "101", "-1"]:
        with pytest.raises(BootstrapFailure):
            grades([["A", value]])


def test_private_choices_never_modify_public_or_guess():
    slot = dict(day="2026-12-28", starts="09:00", ends="10:30", subject="Электив", cancelled=False)
    shared = [dict(slot, has_alternatives=True, room="X")]
    own = dict(slot, personal_verified=True, stream_label="Подгруппа 2", room="Y")
    assert [r["room"] for r in merge_schedule(shared, [own, own])] == ["Y"]
    assert shared[0]["room"] == "X"
    assert "room" not in merge_schedule(shared, [])[0]
    ambiguous = merge_schedule(shared, [own, dict(own, room="Z")])
    assert len(ambiguous) == 1 and ambiguous[0]["choice_generic"] and not ambiguous[0]["room"]
