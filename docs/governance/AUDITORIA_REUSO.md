# Auditoria de reuso — o que o Argus já tinha antes do Governance Control Plane

Feita antes de qualquer código novo (inspeção do repositório em 2026-11-04). Categorias:
**1** implementada e testada · **2** implementada parcialmente · **3** apenas documentada ·
**4** placeholder/mock · **5** ausente.

## Módulos inspecionados

| Capacidade | Onde | Cat. | Evidência | Decisão |
|---|---|:-:|---|---|
| Motor de qualidade (regras, quarentena, score, relatório) | `data_quality/validators`, `expectations`, `reports/dq_report.json` | 1 | `tests/data/test_dq_quarantine.py`, relatório real gerado pelo pipeline | **Reutilizado** (não duplicado): o control plane só lê os resultados |
| Contratos de dados por dataset (schema, SLA de volume/nulos, owner) | `data_quality/contracts` | 1 | `tests/data_quality/test_contracts.py`; `run_pipeline.py` falha em violação *breaking* | **Reutilizado**: base do catálogo e das observações de qualidade |
| Contratos de Data Product (owner, SLA, schema, regras, upstream, classificação, mascaramento) | `data-platform/data-products/*/contract.yaml`, `validate.py` | 1 | `test_contracts.py` do diretório, job de CI da camada v2 | **Reutilizado**: 4 produtos descobertos automaticamente |
| Emissor OpenLineage local (SQLite + JSONL) | `lakehouse/lineage/emitter.py` | 1 | `tests/lakehouse/test_lineage.py` | **Reutilizado**: o grafo é um *indexador* sobre os eventos, a persistência original não mudou |
| Pipeline Bronze → Silver → DQ | `lakehouse/run_pipeline.py` | 1 | emite lineage e valida contratos | **Preservado sem alteração** |
| Governança de MDM (steward, fila de revisão, merge/unmerge, remediação, glossário) | `mdm/governance/` | 1 | `tests/mdm/*` | **Reutilizado como referência**; o escopo é MDM de clientes, não o catálogo geral |
| Catálogo MCP (estrutura Unity/Snowflake) | `mcp/resources/catalog.py` | **4** | as duas funções retornavam `{"schemas": {}}` fixo (TODO) e o módulo nem importava fora do servidor MCP | **Corrigido**: Unity passa pelo `UnityCatalogProvider` com `status` explícito; Snowflake devolve `NOT_IMPLEMENTED` |
| Terraform Databricks (grupos e grants) | `terraform/modules/databricks/permissions` | 2 | só `validate`/`plan`; **nunca `apply`**; grants só em nível de catálogo | **Analisado**: relatório de diferenças contra a intenção (ver abaixo) |
| Terraform Snowflake (roles, grants, schemas) | `terraform/modules/snowflake` | 2 | `masking_policy`/`row_access` não aparecem nos `.tf` (a política é descrita em documentação) | Não alterado |
| Políticas de acesso, PII, LGPD, segurança | `governance/*.md` | 3 | documentos de referência | **Tornadas verificáveis** em `policies/rbac.yaml` e nos testes de segurança |
| Data Mesh / contratos de produto | `docs/rfc/RFC-001-data-mesh.md` | 3 | RFC + contratos YAML | Reutilizado via os contratos |
| Dicionário de dados | `docs/data_dictionary.md` | 3 | Markdown | Referência |
| Dashboard | `dashboard/app.py` (6 páginas) | 1 | páginas leem arquivos reais | **Estendido** com 7 páginas de governança (sem novo frontend) |

## O que não existia (cat. 5) e foi implementado

Catálogo operacional com Owner/Steward/classificação e pendências · RBAC verificável com ciclo de vida
de acessos · SLI/SLO e gestão de incidentes · lineage consultável com proveniência e análise de impacto ·
FinOps/showback · inventário de IA · KPIs de governança · auditoria com hash encadeado ·
relatório consolidado de auditoria.

## Achados reais da auditoria

1. **`mcp/resources/catalog.py` não era testável**: o `import FastMCP` no topo é sombreado pelo pacote
   local `mcp/`, e as funções devolviam catálogo "vazio válido" sem conexão. Corrigido (import tardio + status).
2. **Terraform concede `SELECT` no catálogo inteiro ao grupo `data-analysts`**, enquanto
   `governance/access_control.md` diz que analistas só consultam Gold (privilégios além da intenção em
   `bronze`, `silver`, `ml`, `monitoring`). Também há `data-engineers` com escrita em `ml`/`monitoring` e
   `ml-engineers` sem `CREATE_TABLE`/`MODIFY` em `ml`. É o que o código **declara**: nada foi aplicado.
3. **Lacunas de governança reais no catálogo**: 7 de 16 ativos sem Data Owner (citados como `upstream`
   sem contrato), só 4 com Steward. O catálogo as reporta como pendências em vez de preenchê-las.
4. **`dashboard/app.py` usa `streamlit` e `duckdb` sem declará-los no `pyproject.toml`**: adicionado o
   extra `dashboard`.

O universo de ativos e as contagens acima são os do `argus-gov catalog pending` desta revisão; elas
mudam se contratos ou a sobreposição `policies/catalog_metadata.yaml` mudarem.
