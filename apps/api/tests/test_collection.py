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


def test_public_ordinary_lesson_uses_shared_source_and_lk_only_is_added():
    slot = dict(day="2026-12-28", starts="09:00", ends="10:30", subject="История", cancelled=False)
    shared = [dict(slot, room="Public room", teacher="Public teacher")]
    own = [dict(slot, personal_verified=True, room="Different room"),
           dict(slot, personal_verified=True, subject="Личный предмет", starts="11:00", ends="12:30"),
           dict(slot, personal_verified=False, subject="Неподтвержденный предмет")]
    result = merge_schedule(shared, own)
    assert len(result) == 2
    assert result[0]["source"] == "public" and result[0]["room"] == "Public room"
    assert result[1]["source"] == "lk" and result[1]["subject"] == "Личный предмет"
    assert shared == [dict(slot, room="Public room", teacher="Public teacher")]


def test_ambiguous_choice_without_explicit_subgroup_is_not_a_personal_variant():
    slot = dict(day="2026-12-28", starts="09:00", ends="10:30", subject="Английский", cancelled=False)
    shared = [dict(slot, has_alternatives=True, room="X", sdo="public-variant")]
    own = [dict(slot, personal_verified=True, room="Y"), dict(slot, personal_verified=True, room="Z")]
    result = merge_schedule(shared, own)
    assert len(result) == 1 and result[0]["source"] == "public"
    assert result[0]["choice_generic"] and not result[0].get("room") and "sdo" not in result[0]


def test_public_payload_must_be_materialized_and_scope_checked():
    import json
    from hashlib import sha256
    from uuid import uuid4

    from studgroup_api.domain.bootstrap import PublicResult, PublicTask, validate_public

    task = PublicTask(uuid4(), "ranepa", "TEST-GROUP")
    body = dict(source="public", group=str(uuid4()), code=task.group_code, confirmed=True,
                period=["2026-12-28", "2027-01-03"], lessons=[dict(day="2026-12-28", starts="09:00",
                ends="10:30", subject="History", cancelled=False, personal_verified=False)])
    def result(payload):
        blob = json.dumps(payload)
        return PublicResult(sha256(blob.encode()).hexdigest(), blob)
    validate_public(result(body), task, require_payload=True)
    with pytest.raises(BootstrapFailure):
        validate_public(PublicResult("receipt-only"), task, require_payload=True)
    for invalid in [dict(body, code="OTHER-GROUP"), dict(body, confirmed=False),
                    dict(body, lessons=[dict(body["lessons"][0], personal_verified=True)]),
                    dict(body, lessons=[dict(body["lessons"][0], student_id="private")]),
                    dict(body, period=["20261228", "20270103"]), dict(body, lessons=[])]:
        with pytest.raises(BootstrapFailure):
            validate_public(result(invalid), task, require_payload=True)


def test_exactly_one_lk_elective_replaces_generic_public_title():
    slot = dict(day="2026-12-28", starts="09:00", ends="10:30", cancelled=False)
    shared = [dict(slot, subject="Электив", choice_generic=True)]
    own = [dict(slot, subject="Волейбол", personal_verified=True, room="Sport hall")]
    result = merge_schedule(shared, own)
    assert len(result) == 1
    assert result[0]["subject"] == "Волейбол" and result[0]["source"] == "lk"


def test_verified_holiday_snapshot_can_be_saved_without_invented_lessons():
    from datetime import date, timedelta
    from hashlib import sha256
    from uuid import uuid4

    from studgroup.ranepa_schedule import WeekSnapshot

    from studgroup_api.adapters.ranepa_collection import pack, timetable
    from studgroup_api.domain.bootstrap import PublicResult, PublicTask, validate_public

    monday = date(2026, 12, 28)
    group = str(uuid4())
    weeks = [WeekSnapshot("TEST-GROUP", monday + timedelta(days=7 * i),
                          monday + timedelta(days=7 * i + 6), ()) for i in range(2)]
    data = timetable(weeks, "public", group)
    assert data["lessons"] == [] and data["empty_confirmed"] is True
    data["code"] = "TEST-GROUP"
    body = pack(data)
    validate_public(PublicResult(sha256(body.encode()).hexdigest(), body),
                    PublicTask(uuid4(), "ranepa", "TEST-GROUP"), require_payload=True)
    with pytest.raises(BootstrapFailure):
        timetable([], "public", group)
