"""Own-account projection extracted from ranepa_personal.personal_student_rows.

No peer rows, historical memory, LMS links or old storage. Only confirmed LK cards.
"""
import re

from studgroup.ranepa_schedule import (
    has_unverified_subgroup_hint,
    is_choice_subject,
    normalized,
)


def explicit_choice_hint(value):
    return bool(
        re.search(r"\bподгрупп\w*|\bпоток\s+[\w-]+", normalized(value))
        and has_unverified_subgroup_hint(value)
    )


def personal_student_rows(rows):
    groups = {}
    for row in rows:
        slot = (row["day"], row["starts"], row["ends"], normalized(row["subject"]))
        groups.setdefault(slot, []).append(row)
    result = []
    for variants in groups.values():
        streams = {normalized(row.get("stream_label")) for row in variants if row.get("stream_label")}
        if len(streams) <= 1 and not any(
            is_choice_subject(row["subject"]) or explicit_choice_hint(row.get("stream_label"))
            for row in variants
        ):
            result.extend(variants)
            continue
        own = [row for row in variants if row.get("personal_verified") and not row.get("choice_generic")]
        distinct = {}
        for row in own:
            identity = tuple(normalized(row.get(field)) for field in ("teacher", "room", "stream_label"))
            distinct.setdefault((identity, bool(row.get("cancelled"))), row)
        if len(distinct) == 1:
            selected = dict(next(iter(distinct.values())))
        else:
            active = [row for row in variants if not row.get("cancelled")]
            representative = active[0] if active else variants[0]
            selected = {k: representative[k] for k in ("day", "starts", "ends", "subject")}
            selected.update(teacher=None, room=None, stream_label=None, choice_generic=True,
                            cancelled=not active, lesson_type=representative.get("lesson_type"))
        selected["choice_slot"] = True
        result.append(selected)
    return sorted(result, key=lambda row: (row["day"], row["starts"], row["subject"]))
