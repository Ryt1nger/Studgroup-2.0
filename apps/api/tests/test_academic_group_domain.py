import pytest

from studgroup_api.domain.academic_group import normalize_group_code, valid_institution_id
from studgroup_api.domain.registration import RegistrationCode, RegistrationError
from studgroup_api.storage.ydb_schema import VERSIONS, ledger_prefix, load_schema


@pytest.mark.parametrize(("raw", "expected"), [
    ("  demo-01.2  ", "DEMO-01.2"),
    ("аб\u00a0 99.7", "АБ 99.7"),
    ("е\u0308-01", "Ё-01"),
    ("a01", "A01"),
    ("а01", "А01"),
    ("A001", "A001"),
    ("A01/2", "A01/2"),
    ("A" * 64, "A" * 64),
])
def test_group_code_normalization(raw, expected):
    assert normalize_group_code(raw) == expected
    assert normalize_group_code(expected) == expected


@pytest.mark.parametrize("raw", [
    "", " ", "A" * 65, " " * 129, "A\n1", "A\t1", "A\u200b1", "A\u202e1",
    "A--1", "/A", "A/", "A -1", "Ａ01", "A١", "А–1", "A😀", "Aß", 42,
])
def test_group_code_rejects_ambiguous_or_invalid_syntax(raw):
    with pytest.raises(RegistrationError) as error:
        normalize_group_code(raw)
    assert error.value.code == RegistrationCode.GROUP_CODE_INVALID


def test_institution_slug():
    assert valid_institution_id("ranepa")
    for value in ("RANEPA", "РАНХиГС", " ranepa", "", "a" * 33, "a/b"):
        assert not valid_institution_id(value)


def test_sequential_ledger_and_immutable_checksums():
    rows = [{"version": v.version, "checksum": v.checksum, "applied_at": 1} for v in VERSIONS]
    assert VERSIONS[0].checksum == "920dd42f59cd4b55aa25e71bcf200a5feac8c3842f870bf09cfd38a8540b7cb1"
    assert ledger_prefix([]) == 0
    assert ledger_prefix(rows[:1]) == 1
    assert ledger_prefix(rows) == len(VERSIONS)
    for invalid in (
        rows[1:], [dict(rows[0], checksum="drift")], [dict(rows[0], applied_at=None)],
        [dict(rows[0], version=0)], rows + [dict(rows[-1], version=99)],
        [rows[0], dict(rows[1], version=3)],
    ):
        with pytest.raises(RuntimeError):
            ledger_prefix(invalid)


def test_future_additive_composite_key_metadata_parser(tmp_path):
    path = tmp_path / "synthetic.yql"
    path.write_text(
        "CREATE TABLE IF NOT EXISTS example (user_id Utf8 NOT NULL, seq Uint64 NOT NULL,"
        " evidence Int64, flag Bool, PRIMARY KEY (user_id, seq));\n",
        encoding="utf-8",
    )
    _, tables = load_schema(path)
    assert tables["example"].keys == ("user_id", "seq")
    assert tables["example"].columns["flag"] == "Bool"
    with pytest.raises(RuntimeError):
        _ = tables["example"].key
