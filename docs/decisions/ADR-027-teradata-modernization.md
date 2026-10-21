# ADR-027 — Domínio de modernização Teradata → Databricks (`migration/teradata`)

**Status:** Aceito · **Data:** 2026-10-20

## Contexto

O Argus já tinha Lakehouse, CDC por snapshot-diff, contratos, linhagem e dbt, mas o
processamento era local (pandas/Parquet) e não havia caminho para modernizar um Data Warehouse
legado. Uma PoC isolada (Lakebridge Migration PoC) foi avaliada e **incorporada** ao Argus em vez
de virar um repositório novo (ver `docs/migration/AVALIACAO_POC.md`).

## Decisões

1. **Domínio novo, módulos existentes intocados.** Código em `migration/teradata/`, testes em
   `tests/migration/`, bundle em `databricks/`. Nenhum módulo anterior foi alterado.
2. **Ordem do CDC = posição de commit na origem (`commit_seq`)**, não `event_ts`. O snapshot é
   consistente em um `source_watermark`; eventos com `commit_seq <= watermark` ficam no Bronze mas
   não são reaplicados. A PoC original ordenava por `(event_ts, event_id)`, o que erra updates com
   mesmo timestamp ou timestamp antigo/commit posterior.
3. **Dois engines com a mesma semântica e testes de paridade**: SQLite (referência, transação
   única por batch) e Spark/Delta (MERGE). Divergência de checksum/hash de estado quebra o teste.
4. **Contrato tipado como fonte única de schema** (DECIMAL/TIMESTAMP/NULL/domínio); violação vai
   para quarentena, nunca é arredondada; coluna a menos = falha; coluna a mais = drift aditivo.
5. **Conversão SQL determinística e conservadora**: AST (SQLGlot) + regras + guarda pós-conversão.
   SQLGlot 29 produz, **sem erro**, saídas inválidas ou erradas para `SAMPLE`, `CAST ... FORMAT`,
   `= ANY (...)`, `(FORMAT '..')`, `INDEX()`; tudo isso é bloqueado (MANUAL). LLM não converte.
6. **Reconciliação independente** (esperado calculado só dos arquivos de origem) e **gate**: a Gold
   só é publicada (`gold_staging` → `gold`, versionada) se Silver, Gold, KPIs, quarentena e gaps
   estiverem íntegros.
7. **Delta não tem transação multi-tabela**: o marcador de commit do batch (checkpoint + `batches`)
   é escrito por último; retry reaplica com segurança (Bronze deduplica, MERGE da Silver tem guarda
   de sequência). Testado com falha injetada.

## Consequências / limites

- Nenhum Teradata real e nenhum workspace Databricks foram usados: ingestão (TPT), inventário DBC,
  governança Unity Catalog e o bundle são **escritos, não executados** contra os sistemas reais.
- Spark/Delta rodou **localmente em container** (Spark 3.5.3, Delta 3.2.1), não em Databricks
  Runtime nem Spark 4.
- Throughput medido é de dados sintéticos em uma máquina (ver `benchmarks/`), não de Teradata.
