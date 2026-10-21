# Avaliação da PoC "Lakebridge Migration PoC" e do plano de melhoria

Entradas avaliadas (recebidas na raiz): `melhoria.md` (conversa + plano), `README2.md`, `ROADMAP2.md`,
`CLAUDE_HANDOFF.txt` e `Lakebridge_Teradata_Databricks_PoC.zip` (29 arquivos, ~1.100 linhas).

## Veredito do plano (`melhoria.md`)

**Correto e adotado:** evoluir o Argus em vez de criar repositório; distinguir implementado ×
testado × planejado; Spark/Delta real primeiro (P0); não alegar experiência de produção.
Ressalva: o plano cita "Lakebridge oficial como baseline"; a conversão aqui é própria
(SQLGlot + regras), e comparar com o Lakebridge fica como trabalho futuro (não foi executado).

## Defeitos encontrados na PoC (e correção)

| # | Achado | Gravidade | Correção |
|---|---|---|---|
| 1 | Ordem do CDC por `(event_ts, event_id)`: update com mesmo timestamp ou timestamp antigo mas commit posterior resolvia errado | Alta | `commit_seq` (posição de commit) como ordem; teste dedicado |
| 2 | Sem watermark de snapshot: eventos já refletidos no snapshot eram reaplicados | Alta | `source_watermark` no manifesto; `covered_by_snapshot` |
| 3 | Sem detecção de gaps nem checkpoint de CDC | Alta | `cdc_gaps`, checkpoint contíguo, `gap_policy` (fail/record) |
| 4 | `reconcile` comparava Silver coluna a coluna e Gold por join, mas sem hash por chave, checksum de tabela, KPIs nem condições operacionais (quarentena/gaps) | Média | Reconciliação com hash por chave, checksum independente de ordem, KPIs e gate |
| 5 | Gold sobrescrita direto: falha deixava consumidores com Gold inconsistente | Alta | `gold_staging` + publicação versionada só após o gate |
| 6 | Validação de entrada só `FAILFAST`/regras ad hoc; sem quarentena nem drift | Média | Contrato tipado; quarentena rastreável; drift aditivo/breaking |
| 7 | Sem manifesto/checksum de arquivos extraídos | Média | `_manifest.json` (linhas, bytes, sha256, watermark) verificado antes do ingest |
| 8 | Transpilador aceitava saídas **erradas** do SQLGlot sem erro (`SAMPLE`→`TABLESAMPLE ()`, `ANY`→lambda tautológica, `CAST FORMAT` descartado, `INDEX()` repassado) | Alta | Guarda pós-conversão + regras MANUAL; medido com SQLGlot 29.0.1 |
| 9 | Regex de `;` sem parser de statements (macros/procedures/strings) | Média | Splitter com aspas, comentários, parênteses e blocos |
| 10 | Sem audit trail, sem retry testado | Média | `audit_log`, falha injetada + rollback/convergência |
| 11 | Pipeline com diretório sem origem "passava" | Média | Falha explícita se não há manifestos (achado deste trabalho, teste CLI) |
| 12 | Template de job Databricks com placeholders e sem gate | Baixa | Bundle com variáveis; **continua não implantado** |

## O que a PoC original tinha de bom (mantido)

Honestidade nos limites (SQLite ≠ Databricks), fail-closed em colisão de `event_id`, tombstones,
SQL "manual review" obrigatório, inventário DBC só de metadados.
