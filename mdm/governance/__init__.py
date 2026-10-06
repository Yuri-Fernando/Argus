"""MDM Governance: ownership, review queue, reversible merge, remediation.

Closes the "Data Governance / MDM" gap in
`Auditoria_Portfolio_Skills_Stacks_Repos_Certificacoes.txt` §8: the
Entity Resolution + Golden Record pipeline (`mdm/entity_resolution/`,
`mdm/golden_record/`, `mdm/matching/`, `mdm/survivorship/`) already builds
the Single Customer View; this package adds the governance layer around
it that a real MDM program needs on top of a correct matching pipeline:

- `stewardship.py` -- Data Owner/Steward assignment per domain/attribute,
  with full ownership-change history.
- `review_queue.py` -- a real, persistent queue of HUMAN_REVIEW-band
  candidate pairs (not an in-memory concept), with pending/approved/
  rejected states.
- `merge_ops.py` -- a real, reversible merge/unmerge operation: unmerge
  reconstructs the exact prior state from a stored snapshot, not "undo in
  memory".
- `remediation.py` -- open a case against a bad golden-record value,
  apply a correction, and have it tracked in history.
- `metrics.py` -- false-merge / false-split rates measured against the
  existing ground truth (`data/synthetic/crm/crm_customers_ground_truth.csv`),
  distinct from the generic pair-level precision/recall already reported
  in `mdm/entity_resolution/evaluation/evaluate.py`.
- `survivorship_config.py` -- makes the per-field survivorship strategy
  in `mdm/survivorship/rules.py` configurable (YAML) instead of hardcoded,
  and adds a genuine multi-source "source priority" strategy for datasets
  that (unlike this portfolio's CRM-only one) actually have >1 source.
- `db.py` -- the shared SQLite store (`data/mdm/governance.db` by
  default) all of the above persist to. SQLite, not another parquet/CSV
  file, because this layer's state is *mutable* (a review gets approved,
  a merge gets undone) rather than append-only -- same rationale as
  `services/inference-service/.../outbox.py`'s use of SQLite elsewhere in
  this repo.

Every mutating call in this package also writes a row to the
`lineage_events` table (`db.py`) -- real, automatically-captured lineage
for the operations implemented here (who changed what, when, via which
operation), the piece `governance/lineage.md` documents as a design for
the Databricks/Unity-Catalog side but that has no equivalent for the
MDM governance operations themselves until now.
"""
