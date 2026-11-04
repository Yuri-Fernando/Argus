import pytest

from migration.teradata.contracts import ColumnType, ContractError, contract_from_dict


def norm(t, v):
    return ColumnType.parse(t).normalize(v)


def test_decimal_rejects_rounding_and_overflow():
    assert norm("DECIMAL(18,2)", "12.5") == "12.50"
    with pytest.raises(ValueError, match="escala"):
        norm("DECIMAL(18,2)", "12.345")
    with pytest.raises(ValueError, match="excede"):
        norm("DECIMAL(5,2)", "12345.00")
    with pytest.raises(ValueError):
        norm("DECIMAL(18,2)", "1e3")
    with pytest.raises(ValueError):
        norm("DECIMAL(18,2)", "NaN")


def test_timestamp_and_date_strict():
    assert norm("TIMESTAMP(0)", "2026-10-01T12:00:00") == "2026-10-01 12:00:00"
    with pytest.raises(ValueError):
        norm("TIMESTAMP(0)", "2026-13-01 12:00:00")
    with pytest.raises(ValueError):
        norm("TIMESTAMP(0)", "2026-10-01 12:00:00.123")
    with pytest.raises(ValueError):
        norm("DATE", "01/10/2026")


def test_char_trim_and_varchar_length():
    assert norm("CHAR(2)", "SP ") == "SP"
    with pytest.raises(ValueError):
        norm("VARCHAR(3)", "abcd")


def test_integer_ranges():
    assert norm("BIGINT", "9223372036854775807")
    with pytest.raises(ValueError):
        norm("SMALLINT", "40000")
    with pytest.raises(ValueError):
        norm("INTEGER", "1.5")


def test_unsupported_type_and_bad_sequence():
    with pytest.raises(ContractError):
        ColumnType.parse("PERIOD(DATE)")
    spec = {"name": "x", "version": 1, "key": "k", "sequence": "s", "event_id": "e", "op": "o",
            "columns": [{"name": n, "type": t} for n, t in
                        [("k", "VARCHAR(5)"), ("s", "VARCHAR(5)"), ("e", "VARCHAR(5)"),
                         ("o", "CHAR(1)")]]}
    with pytest.raises(ContractError, match="sequência"):
        contract_from_dict(spec)


def test_null_rules_delete_vs_insert(contract):
    base = {"order_id": "1", "commit_seq": "1001", "event_id": "e1",
            "event_ts": "2026-10-01 00:00:00"}
    _, bad = contract.validate({**base, "op": "I"})
    assert {v.column for v in bad} >= {"customer_id", "region", "amount", "status"}
    _, ok = contract.validate({**base, "op": "D"})
    assert ok == []


def test_domain_and_min(contract):
    row = {"order_id": "1", "customer_id": "c", "region": "SP", "amount": "-1.00",
           "status": "LOST", "event_ts": "2026-10-01 00:00:00", "commit_seq": "1",
           "event_id": "e", "op": "U"}
    _, violations = contract.validate(row)
    assert {v.column for v in violations} == {"amount", "status"}


def test_drift_detection(contract):
    d = contract.check_header(["order_id", "channel"])
    assert d.breaking and "customer_id" in d.missing and d.extra == ("channel",)
