"""OpenLineage gap closure (Auditoria... §3): real lineage events emitted
for Bronze->Silver(->DQ) pipeline steps, persisted locally, following the
OpenLineage RunEvent shape (see `lakehouse/lineage/__init__.py` for the
documented limitation of not using the official client/backend).

No mocks of the core logic: real `LineageEmitter` over a throwaway SQLite
file + JSONL mirror.
"""
from __future__ import annotations

import json

import pytest

from lakehouse.lineage.emitter import Dataset, LineageEmitter, row_count_facet, schema_facet


@pytest.fixture
def emitter(tmp_path):
    e = LineageEmitter(db_path=tmp_path / "lineage.db", jsonl_path=tmp_path / "events.jsonl")
    yield e
    e.close()


def test_start_then_complete_share_run_id_and_order(emitter):
    run_id = emitter.start_run("bronze_ingest")
    emitter.complete_run(run_id, "bronze_ingest", outputs=[Dataset(name="bronze.crm_customer")])

    events = emitter.events_for_run(run_id)
    assert [e["event_type"] for e in events] == ["START", "COMPLETE"]
    assert all(e["run_id"] == run_id for e in events)
    assert all(e["job_name"] == "bronze_ingest" for e in events)


def test_complete_event_carries_input_output_datasets_with_facets(emitter):
    run_id = emitter.start_run("silver_build.crm_customer", inputs=[Dataset(name="bronze.crm_customer")])
    emitter.complete_run(
        run_id,
        "silver_build.crm_customer",
        inputs=[Dataset(name="bronze.crm_customer")],
        outputs=[Dataset(name="silver.crm_customer", facets=row_count_facet(9384))],
    )

    events = emitter.events_for_run(run_id)
    complete_payload = json.loads(events[-1]["payload_json"])

    assert complete_payload["eventType"] == "COMPLETE"
    assert complete_payload["inputs"][0]["name"] == "bronze.crm_customer"
    assert complete_payload["outputs"][0]["name"] == "silver.crm_customer"
    assert complete_payload["outputs"][0]["facets"]["outputStatistics"]["rowCount"] == 9384
    # Spec-shaped envelope -- a real OpenLineage backend expects these keys.
    for key in ("eventType", "eventTime", "producer", "run", "job", "inputs", "outputs"):
        assert key in complete_payload


def test_fail_run_records_fail_event_with_error_message(emitter):
    run_id = emitter.start_run("silver_build.web_event")
    try:
        raise ValueError("schema enforcement blew up")
    except ValueError as exc:
        emitter.fail_run(run_id, "silver_build.web_event", str(exc))

    events = emitter.events_for_run(run_id)
    assert events[-1]["event_type"] == "FAIL"
    payload = json.loads(events[-1]["payload_json"])
    assert payload["run"]["facets"]["errorMessage"]["message"] == "schema enforcement blew up"


def test_events_persisted_to_jsonl_mirror_verbatim(tmp_path):
    jsonl_path = tmp_path / "events.jsonl"
    emitter = LineageEmitter(db_path=tmp_path / "lineage.db", jsonl_path=jsonl_path)
    run_id = emitter.start_run("bronze_ingest")
    emitter.complete_run(run_id, "bronze_ingest", outputs=[Dataset(name="bronze.crm_customer")])
    emitter.close()

    lines = jsonl_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    parsed = [json.loads(line) for line in lines]
    assert parsed[0]["eventType"] == "START"
    assert parsed[1]["eventType"] == "COMPLETE"


def test_schema_facet_lists_columns_and_types():
    facet = schema_facet(["id", "amount"], ["string", "float64"])
    assert facet["schema"]["fields"] == [
        {"name": "id", "type": "string"},
        {"name": "amount", "type": "float64"},
    ]


def test_events_for_job_spans_multiple_runs(emitter):
    run_1 = emitter.start_run("silver_build.crm_customer")
    emitter.complete_run(run_1, "silver_build.crm_customer")
    run_2 = emitter.start_run("silver_build.crm_customer")
    emitter.complete_run(run_2, "silver_build.crm_customer")

    events = emitter.events_for_job("silver_build.crm_customer")
    assert len(events) == 4
    assert {e["run_id"] for e in events} == {run_1, run_2}
