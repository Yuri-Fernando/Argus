# migration/teradata — modernização Teradata → Databricks

Domínio do Argus que cobre assessment, conversão SQL, ingestão com contrato/manifesto, CDC
idempotente (Bronze/Silver/Gold em Delta), reconciliação com gate e governança.
Decisões: [ADR-027](../docs/decisions/ADR-027-teradata-modernization.md) ·
Avaliação da PoC de origem: [AVALIACAO_POC.md](../docs/migration/AVALIACAO_POC.md) ·
Evidências e limites: [EVIDENCE.md](../docs/migration/EVIDENCE.md).

## Estado (A implementado · B executado e testado · C apenas planejado)

| Capacidade | A | B | C |
|---|:-:|:-:|:-:|
| Engine SQLite de referência (transação por batch) | ✅ | ✅ | |
| Engine Spark/Delta (MERGE, quarentena, gaps, checkpoint, Gold versionada) | ✅ | ✅ container local (Spark 3.5.3 / Delta 3.2.1) | Databricks Runtime, Spark 4 |
| Contrato tipado + quarentena + drift | ✅ | ✅ | |
| Manifesto (linhas/bytes/sha256/watermark) | ✅ | ✅ | |
| Replay idempotente, falha/retry, tombstone, evento tardio, mesmo timestamp | ✅ | ✅ | |
| Reconciliação independente + gate de publicação | ✅ | ✅ | |
| Conversão SQL (AST + regras + guarda) e type mapping | ✅ | ✅ (SQLGlot 29.0.1) | validação contra Teradata/Databricks reais |
| Assessment: inventário, complexidade, ondas, relatório JSON/CSV/HTML | ✅ | ✅ | |
| CLI `inventory/plan/convert/validate/execute/demo` | ✅ | ✅ | |
| Governança Unity Catalog (tags, máscara PII, row filter, grants) | ✅ gerador | ✅ texto/validação | execução em workspace |
| Advisor de layout/skew/AQE + `explain` | ✅ | ✅ planos | benchmark em volume real |
| TPT / inventário DBC | ✅ template/código | ❌ | execução contra Teradata |
| Databricks Asset Bundle / job | ✅ | ❌ | `bundle validate/deploy` |
| CI (`.github/workflows/migration.yml`) | ✅ | ❌ ainda não rodou no GitHub | |

## Uso

```bash
pip install -e ".[migration]"                      # sqlglot + pyyaml
python -m migration.teradata plan                  # assessment dos SQLs legados de exemplo
python -m migration.teradata convert --schema main.legacy   # convertidos + BLOQUEADOS (exit 3)
python -m migration.teradata demo --scenario dirty          # unload sintético + DAG + gate
python -m migration.teradata execute <dir-com-manifestos> --engine delta   # exige Spark/Delta
make migration-spark-image && make migration-spark-test     # Spark/Delta reais em Docker
```

Códigos de saída: `0` ok · `2` gate/reconciliação reprovado · `3` conversão com itens bloqueados ·
`4` erro de entrada/contrato/integridade.

## Layout

```
migration/teradata/
  contracts.py  model.py  seed.py  pipeline.py  reconciliation.py  assessment.py
  governance.py  optimization.py  cli.py
  engines/{sqlite_engine,spark_engine}.py
  extraction/{manifest,dbc_inventory}.py  extraction/tpt/export_orders.tpt
  sql_conversion/{splitter,rules,type_mapping,converter}.py
  fixtures/{contracts,legacy_sql}/
migration/docker/Dockerfile.spark-delta       databricks/{databricks.yml,resources/}
tests/migration/                              benchmarks/run_migration_benchmark.py
```

## Limites que não mudam

Dados sintéticos; sem Teradata, sem TPT, sem workspace Databricks. Throughput medido aqui não diz
nada sobre Teradata ou Databricks. Toda conversão SQL exige revisão e teste diferencial.
