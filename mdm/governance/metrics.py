"""False-merge / false-split rate, measured against the real ground truth
(`data/synthetic/crm/crm_customers_ground_truth.csv`).

`mdm/entity_resolution/evaluation/evaluate.py` already reports pair-level
precision/recall/F1 against the same ground truth -- this module reports a
*different, entity-level* pair of metrics the audit specifically asked
for ("false merge/split metrics", distinct from "só precision/recall
genérico"):

- **False merge rate**: of the predicted clusters with >=2 members, what
  fraction contain records belonging to *more than one* true entity (a
  "contaminated" cluster -- two or more genuinely different people wrongly
  joined into one golden record). This is an entity-contamination rate,
  not the pair-level false-positive-pairs/predicted-pairs ratio
  `evaluate.py` already reports (a single contaminated cluster of size 5
  can contain many false-positive pairs but is one false merge, not five).
- **False split rate**: of the true entities that have >=2 member records
  in the ground truth, what fraction got scattered across more than one
  predicted cluster (a true duplicate pair the pipeline failed to merge).

Both are computed from the same predicted-clusters input
`mdm/entity_resolution/evaluation/evaluate.py::evaluate_clusters()`
takes, so this is a drop-in companion, not a replacement.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
GROUND_TRUTH_PATH = ROOT / "data" / "synthetic" / "crm" / "crm_customers_ground_truth.csv"


class _TrueEntityUnionFind:
    def __init__(self, ids: set[str]):
        self.parent = {i: i for i in ids}

    def find(self, x: str) -> str:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


def build_true_entities(
    true_pairs: set[tuple[str, str]], ids_present: set[str]
) -> dict[str, str]:
    """Union-find over the ground-truth duplicate pairs -> {id: true_entity_root}.
    Every id in `ids_present` gets an entry, singletons included (their own
    root)."""
    uf = _TrueEntityUnionFind(ids_present)
    for a, b in true_pairs:
        if a in ids_present and b in ids_present:
            uf.union(a, b)
    return {i: uf.find(i) for i in ids_present}


def load_true_pairs(ids_present: set[str] | None = None) -> set[tuple[str, str]]:
    gt = pd.read_csv(GROUND_TRUTH_PATH, dtype=str)
    pairs = set()
    for row in gt.itertuples():
        a, b = row.customer_id, row.duplicate_of_customer_id
        if ids_present is not None and (a not in ids_present or b not in ids_present):
            continue
        pairs.add(tuple(sorted((a, b))))
    return pairs


def false_merge_and_split_rates(
    clusters: dict[str, list[str]],
    true_pairs: set[tuple[str, str]],
    ids_present: set[str] | None = None,
) -> dict:
    """`clusters`: {master_customer_id: [crm_customer_id, ...]}, exactly the
    shape `mdm/entity_resolution/run.py::run()` produces and
    `evaluate_clusters()` already consumes.
    """
    if ids_present is None:
        ids_present = {cid for members in clusters.values() for cid in members}

    true_entity_of = build_true_entities(true_pairs, ids_present)

    # --- False merge: predicted multi-member clusters spanning >1 true entity ---
    multi_clusters = {mid: members for mid, members in clusters.items() if len(members) >= 2}
    contaminated = []
    for mid, members in multi_clusters.items():
        true_roots = {true_entity_of[m] for m in members if m in true_entity_of}
        if len(true_roots) > 1:
            contaminated.append(mid)
    false_merge_rate = len(contaminated) / len(multi_clusters) if multi_clusters else 0.0

    # --- False split: true multi-record entities scattered across >1 predicted cluster ---
    predicted_cluster_of: dict[str, str] = {
        cid: mid for mid, members in clusters.items() for cid in members
    }
    true_entity_members: dict[str, list[str]] = {}
    for cid, root in true_entity_of.items():
        true_entity_members.setdefault(root, []).append(cid)
    true_multi_entities = {root: members for root, members in true_entity_members.items() if len(members) >= 2}

    split_entities = []
    for root, members in true_multi_entities.items():
        predicted_clusters_hit = {predicted_cluster_of[m] for m in members if m in predicted_cluster_of}
        if len(predicted_clusters_hit) > 1:
            split_entities.append(root)
    false_split_rate = len(split_entities) / len(true_multi_entities) if true_multi_entities else 0.0

    return {
        "n_predicted_multi_clusters": len(multi_clusters),
        "n_contaminated_clusters": len(contaminated),
        "false_merge_rate": false_merge_rate,
        "contaminated_cluster_examples": sorted(contaminated)[:10],
        "n_true_multi_entities": len(true_multi_entities),
        "n_split_entities": len(split_entities),
        "false_split_rate": false_split_rate,
        "split_entity_examples": sorted(split_entities)[:10],
    }


def compute_from_pipeline_output(
    clusters_parquet: Path | None = None,
) -> dict:
    """Convenience wrapper: load the real `data/mdm/clusters.parquet`
    (produced by `make mdm`) and compute the metrics against the real
    ground truth. Used by the integration-style test / CLI, not by the
    pure-logic unit tests (which pass small constructed fixtures directly
    to `false_merge_and_split_rates`)."""
    clusters_parquet = clusters_parquet or (ROOT / "data" / "mdm" / "clusters.parquet")
    clusters_df = pd.read_parquet(clusters_parquet)
    ids_present = set(clusters_df["crm_customer_id"])
    clusters: dict[str, list[str]] = (
        clusters_df.groupby("master_customer_id")["crm_customer_id"].apply(list).to_dict()
    )
    true_pairs = load_true_pairs(ids_present)
    return false_merge_and_split_rates(clusters, true_pairs, ids_present)


def print_report(metrics: dict) -> None:
    print("\n=== False merge / false split rates (entity-level, vs. ground truth) ===")
    print(
        f"Predicted multi-member clusters: {metrics['n_predicted_multi_clusters']} -- "
        f"{metrics['n_contaminated_clusters']} contaminated (span >1 true entity)"
    )
    print(f"False merge rate: {metrics['false_merge_rate']:.4f}")
    print(
        f"True multi-record entities: {metrics['n_true_multi_entities']} -- "
        f"{metrics['n_split_entities']} split across predicted clusters"
    )
    print(f"False split rate: {metrics['false_split_rate']:.4f}")
    if metrics["contaminated_cluster_examples"]:
        print(f"Sample contaminated clusters: {metrics['contaminated_cluster_examples'][:5]}")
    if metrics["split_entity_examples"]:
        print(f"Sample split true entities: {metrics['split_entity_examples'][:5]}")


if __name__ == "__main__":
    print_report(compute_from_pipeline_output())
