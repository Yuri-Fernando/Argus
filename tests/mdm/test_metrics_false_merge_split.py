"""Tests for `mdm/governance/metrics.py` -- entity-level false
merge/split rates. Logic tests use small constructed fixtures (fast,
deterministic); one integration-style test at the bottom runs against the
real `data/synthetic/crm/crm_customers_ground_truth.csv` + the real, already
-materialized `data/mdm/clusters.parquet` pipeline output, skipping
gracefully if that output hasn't been generated yet (same convention as
`tests/data/test_gold_snowflake_parity.py`'s external-dependency skip).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from mdm.governance.metrics import (
    build_true_entities,
    compute_from_pipeline_output,
    false_merge_and_split_rates,
)

ROOT = Path(__file__).resolve().parents[2]


def test_build_true_entities_groups_transitively():
    true_pairs = {("a", "b"), ("b", "c")}
    ids_present = {"a", "b", "c", "d"}
    entities = build_true_entities(true_pairs, ids_present)
    assert entities["a"] == entities["b"] == entities["c"]
    assert entities["d"] != entities["a"]  # singleton, own root


def test_perfect_clustering_has_zero_false_merge_and_split():
    true_pairs = {("a", "b")}
    clusters = {"M1": ["a", "b"], "M2": ["c"]}
    metrics = false_merge_and_split_rates(clusters, true_pairs, {"a", "b", "c"})

    assert metrics["false_merge_rate"] == 0.0
    assert metrics["false_split_rate"] == 0.0
    assert metrics["n_predicted_multi_clusters"] == 1
    assert metrics["n_contaminated_clusters"] == 0


def test_detects_false_merge_when_cluster_spans_two_true_entities():
    # a/b are a true duplicate pair; c is unrelated to both -- but the
    # pipeline wrongly merged all three into one cluster.
    true_pairs = {("a", "b")}
    clusters = {"M1": ["a", "b", "c"]}
    metrics = false_merge_and_split_rates(clusters, true_pairs, {"a", "b", "c"})

    assert metrics["n_predicted_multi_clusters"] == 1
    assert metrics["n_contaminated_clusters"] == 1
    assert metrics["false_merge_rate"] == 1.0
    assert metrics["contaminated_cluster_examples"] == ["M1"]


def test_detects_false_split_when_true_entity_scattered_across_clusters():
    # a/b/c are all the same real person (ground truth) but the pipeline
    # put them in two different clusters.
    true_pairs = {("a", "b"), ("b", "c")}
    clusters = {"M1": ["a", "b"], "M2": ["c"]}
    metrics = false_merge_and_split_rates(clusters, true_pairs, {"a", "b", "c"})

    assert metrics["n_true_multi_entities"] == 1
    assert metrics["n_split_entities"] == 1
    assert metrics["false_split_rate"] == 1.0


def test_false_merge_and_false_split_are_independent_axes():
    """A deliberately mixed scenario: one false merge, one false split,
    one correct cluster -- each metric should only count what it's
    supposed to, not conflate the two failure modes."""
    true_pairs = {("a", "b"), ("x", "y")}  # two true duplicate pairs/entities
    clusters = {
        "M1": ["a", "b", "z"],  # false merge: z doesn't belong (contaminated); a/b correctly kept together
        "M2": ["x"],            # false split: x/y should be together
        "M3": ["y"],
    }
    ids_present = {"a", "b", "x", "y", "z"}
    metrics = false_merge_and_split_rates(clusters, true_pairs, ids_present)

    assert metrics["n_contaminated_clusters"] == 1
    assert metrics["false_merge_rate"] == 1.0  # M1 is the only multi-member cluster, and it's contaminated
    # Two true multi-record entities exist ((a,b) and (x,y)); only (x,y) is split
    # across clusters -- (a,b) stayed together despite M1 also absorbing z.
    assert metrics["n_true_multi_entities"] == 2
    assert metrics["n_split_entities"] == 1
    assert metrics["false_split_rate"] == 0.5


def test_no_predicted_multi_clusters_gives_zero_false_merge_rate():
    clusters = {"M1": ["a"], "M2": ["b"]}
    metrics = false_merge_and_split_rates(clusters, set(), {"a", "b"})
    assert metrics["n_predicted_multi_clusters"] == 0
    assert metrics["false_merge_rate"] == 0.0


def test_no_true_multi_entities_gives_zero_false_split_rate():
    clusters = {"M1": ["a", "b"]}
    metrics = false_merge_and_split_rates(clusters, set(), {"a", "b"})
    assert metrics["n_true_multi_entities"] == 0
    assert metrics["false_split_rate"] == 0.0


@pytest.mark.skipif(
    not (ROOT / "data" / "mdm" / "clusters.parquet").exists(),
    reason="requires a prior `make mdm` run to have materialized data/mdm/clusters.parquet",
)
def test_real_pipeline_output_false_merge_and_split_rates_are_measured_honestly():
    """Not a correctness assertion on a fixed golden number (the pipeline
    is allowed to improve/regress across sessions) -- this asserts the
    metric is computable end-to-end against the real ground truth and
    both rates land in [0, 1], i.e. the function doesn't silently produce
    nonsense (e.g. >1.0 from a division bug) on the full ~10k-row dataset."""
    metrics = compute_from_pipeline_output()
    assert 0.0 <= metrics["false_merge_rate"] <= 1.0
    assert 0.0 <= metrics["false_split_rate"] <= 1.0
    assert metrics["n_true_multi_entities"] > 0  # the ground truth does have real duplicate pairs
