# Evidências e limites — migration/teradata

Data da medição: 2026-10-20/21 · Windows 11, Python 3.10.8 (offline) · container `argus-spark-delta:3.5`
(Python 3.10, OpenJDK 17, **PySpark 3.5.3, delta-spark 3.2.1**, `local[2]`) · SQLGlot 29.0.1.

## (B) Executado e testado

| Evidência | Resultado |
|---|---|
| `pytest tests/migration` offline (sem JVM) | 51 passed, 8 skipped (Spark) |
| `RUN_DELTA_TESTS=1` no container (Spark/Delta reais) | **59 passed** (51 + 8 Spark), 29 min* |
| `ruff check` em `migration/`, `tests/migration/`, benchmark | limpo |
| Paridade SQLite × Delta (cenários clean/late/dirty) | checksum de tabela, contadores por batch e hash do estado Silver **idênticos** |
| Replay idempotente (todos os batches reaplicados) | `replay_skipped`, Gold sem nova versão |
| Falha injetada no meio do batch | SQLite: rollback total; Delta: sem marcador de commit; retry converge |
| Silver corrompida → gate | reconciliação reprova, Gold anterior preservada, evento de auditoria |
| Quarentena + drift aditivo + remediação por batch posterior | coberto em ambos os engines |
| CDC tardio (gap → resolvido) e tombstone não ressuscitado | coberto em ambos os engines |
| Conversão SQL: 9 padrões em que o SQLGlot 29 erra sem exceção | todos bloqueados (MANUAL/FAILED) |

\* A duração é dominada por startup de JVM/Spark e I/O de volume montado no Windows, não é métrica de desempenho.

**Observação de desempenho (Delta, medida):** o demo `late` (4 batches, ~35 eventos) levou ~220 s só
na etapa de ingestão no container (volume montado do Windows, `local[2]`). O custo é de overhead por
batch (muitos jobs Spark pequenos: contagens, joins de checagem, MERGEs), não de volume. O engine
Delta está correto, mas **não está otimizado** para batches pequenos; reduzir ações `count()/collect()`
por batch é trabalho pendente.

### Benchmark local (dados sintéticos, SQLite, uma máquina) — `benchmarks/teradata_migration_results.json`

| Linhas | Eventos | Pipeline | Eventos/s |
|---:|---:|---:|---:|
| 2.000 | ~3.000 | 1,58 s | ~1.900 |
| 20.000 | ~30.000 | 7,94 s | ~3.800 |

Isso mede o **engine de referência**. Não houve benchmark Spark/Delta nem em Databricks;
não existe afirmação de desempenho de Teradata ou Databricks neste repositório.

## (A) Implementado, mas NÃO executado contra o sistema real

- `extraction/tpt/export_orders.tpt`, `extraction/dbc_inventory.py` (sem Teradata/`teradatasql`).
- `governance.py` gera DDL do Unity Catalog; testado como texto/comportamento da máscara, não aplicado.
- `databricks/databricks.yml` + `resources/migration_job.yml` (nenhum `bundle validate/deploy`).
- `.github/workflows/migration.yml` (ainda não rodou no GitHub Actions).
- `optimization.py` (heurísticas; `SparkEngine.explain()` gera planos, mas sem volume representativo).

## (C) Apenas planejado

Execução em Databricks Runtime/Spark 4, Auto Loader/COPY INTO, TPT real, CDC de log da origem,
comparação com o Lakebridge oficial, benchmark de custo/performance em volume representativo,
Lakeflow/AUTO CDC (SCD1/SCD2), lineage via Unity Catalog, shadow-run e cutover.

## Premissas e riscos conhecidos

- `TIMESTAMP(0)` sem fuso é tratado como UTC; precisa ser confirmado na origem real.
- `commit_seq` denso por tabela é premissa do contrato; sem isso a detecção de gap não vale.
- A estimativa de esforço do assessment (horas por status) é heurística de planejamento.
- Delta sem transação multi-tabela: consistência vem do marcador de commit por último + reaplicação.
