import pytest

from migration.teradata.assessment import Assessment, assess_script, plan_waves, to_csv, to_html
from migration.teradata.sql_conversion.converter import (
    AUTO, FAILED, MANUAL, REVIEW, convert_statement,
)
from migration.teradata.sql_conversion.splitter import split_script
from migration.teradata.sql_conversion.type_mapping import map_type

pytest.importorskip("sqlglot")


def test_splitter_handles_bteq_macro_procedure_and_literals():
    s = (".LOGON h/u,p;\nSELECT 'a;b' FROM t; /* ; */\nREPLACE MACRO m AS (SELECT 1; SELECT 2;);\n"
         "CREATE PROCEDURE p() BEGIN IF 1=1 THEN SET a=1; END IF; END;\nSELECT 3;\n.QUIT\n")
    kinds = [(u.kind, u.text.split()[0].upper()) for u in split_script(s)]
    assert kinds == [("bteq", ".LOGON"), ("sql", "SELECT"), ("sql", "/*"), ("sql", "CREATE"),
                     ("sql", "SELECT"), ("bteq", ".QUIT")]


@pytest.mark.parametrize("sql", [
    "SELECT CAST(x AS DATE FORMAT 'YYYY-MM-DD') FROM t",
    "SELECT x FROM t SAMPLE 10",
    "SELECT * FROM t WHERE x = ANY (1, 2)",
    "UPDATE t FROM s SET a = s.a WHERE t.id = s.id",
    "CREATE VOLATILE TABLE v AS (SELECT 1 AS x) WITH DATA ON COMMIT PRESERVE ROWS",
    "SELECT INDEX(s, 'a') FROM t",
    "REPLACE MACRO m AS (SELECT 1;)",
    "CREATE PROCEDURE p() BEGIN SELECT 1; END",
    "SELECT TOP 5 WITH TIES a FROM t ORDER BY a",
])
def test_silently_wrong_sqlglot_output_is_blocked(sql):
    c = convert_statement(sql)
    assert c.status in (MANUAL, FAILED) and c.converted is None and c.warnings


def test_supported_constructs_convert():
    c = convert_statement("SEL a FROM t QUALIFY ROW_NUMBER() OVER (PARTITION BY a ORDER BY b) = 1")
    assert c.status == AUTO and "SELECT" in c.converted and "QUALIFY" in c.converted
    c = convert_statement("SELECT TOP 3 a FROM t ORDER BY a")
    assert c.status == AUTO and "LIMIT 3" in c.converted
    c = convert_statement("COLLECT STATISTICS ON db.t COLUMN (a, b)")
    assert c.converted == "ANALYZE TABLE db.t COMPUTE STATISTICS FOR COLUMNS a, b;"


def test_date_arithmetic_flagged_for_review():
    assert convert_statement("SELECT d - DATE '2020-01-01' FROM t").status == REVIEW


def test_create_table_maps_types_and_drops_physical_clauses():
    c = convert_statement(
        "CREATE MULTISET TABLE DB.T (id VARCHAR(5) NOT CASESPECIFIC NOT NULL, "
        "r CHAR(2) COMPRESS ('SP'), a DECIMAL(18,2) FORMAT 'ZZ9.99') UNIQUE PRIMARY INDEX (id)",
        "cat.sch")
    assert c.status == REVIEW
    assert "cat.sch.t" in c.converted and "a DECIMAL(18,2)" in c.converted
    body = c.converted.split("\n", 1)[1]
    assert "PRIMARY INDEX" not in body and "USING DELTA" in body
    assert any("CHAR(n)" in w for w in c.warnings)


def test_create_set_table_and_period_column():
    assert any("DEFAULT_SET_TABLE" in w
               for w in convert_statement("CREATE TABLE d.t (a INT)").warnings)
    assert convert_statement("CREATE SET TABLE d.t (a INT, p PERIOD(DATE))").status == MANUAL


def test_string_literals_do_not_trigger_rules():
    assert convert_statement("SELECT 'VOLATILE TABLE SAMPLE 10' AS x FROM t").status == AUTO


def test_type_mapping_table():
    assert map_type("DECIMAL(18,2)").target == "DECIMAL(18,2)"
    assert map_type("DECIMAL(40,2)").severity == "manual"
    assert map_type("CHAR(2)").severity == "review"
    assert map_type("TIME").target is None
    assert map_type("MYSTERY").severity == "manual"


def test_assessment_waves_reports_and_bteq():
    entries = assess_script("x.bteq", ".LOGON h/u,p;\nSELECT 1;\n.IF ERRORCODE <> 0 THEN .GOTO F\n"
                                      "UPDATE a FROM b SET x = 1 WHERE a.i = b.i;\n")
    a = Assessment(1, entries)
    by = {e.name: e for e in entries}
    assert by[".LOGON"].status == "BTEQ" and by[".IF"].status == MANUAL
    assert any(e.wave == 3 for e in entries) and plan_waves(a)
    assert a.summary()["objects"] == len(entries)
    assert "x.bteq" in to_csv(a) and "<table>" in to_html(a)
