# Argus Governance Control Plane

Camada operacional de governança de dados e IA do Argus: catálogo com Owner/Steward, RBAC com ciclo de
vida de acessos, SLAs e incidentes de qualidade, lineage com análise de impacto, FinOps/showback, inventário
de IA, KPIs e auditoria com hash encadeado. **Local-first**: roda offline, sem nuvem e sem custo.
Decisões: [ADR-028](../../docs/decisions/ADR-028-governance-control-plane.md) ·
auditoria de reuso: [AUDITORIA_REUSO.md](../../docs/governance/AUDITORIA_REUSO.md).

## Uso

```bash
python -m governance.control_plane demo                    # cenário de 13 passos + relatório de auditoria
python -m governance.control_plane catalog pending         # ativos sem owner/steward/classificação
python -m governance.control_plane impact silver.payment_finance net_amount
python -m governance.control_plane terraform-diff          # intenção x declarado (exit 2 se divergir)
python -m governance.control_plane finops 2026-10          # showback sintético
python -m governance.control_plane kpis --month 2026-10    # KPIs (N/A sem dados)
python -m governance.control_plane --provider unity catalog list   # exit 3: indisponível, não "vazio"
make governance-test                                       # 120 testes offline
make governance-demo && streamlit run dashboard/app.py     # páginas 7 a 13
```

Códigos de saída: `0` ok · `2` achado (Terraform fora da intenção, auditoria adulterada) · `3` provedor
indisponível · `4` erro de entrada.

## Módulos

| Pasta / arquivo | Responsabilidade |
|---|---|
| `domain.py` | Entidades (`Asset`, `Principal`, `Decision`…), estados e proveniência |
| `store.py`, `audit.py` | SQLite local; auditoria encadeada com redação e `verify()` |
| `security.py` | Contexto de autenticação assinado (HMAC); agente só em nome de humano |
| `catalog/` | `CatalogProvider`; `LocalCatalogProvider` (padrão), `UnityCatalogProvider`, `OpenMetadataProvider`; `CatalogService` |
| `access/` | `rbac.py` (motor), `lifecycle.py` (solicitação → expiração), `terraform_diff.py` |
| `quality/` | SLAs/SLI/SLO sobre o validador existente; incidentes `DETECTED → CLOSED` |
| `lineage/` | Grafo com arestas OBSERVED/DECLARED/UNKNOWN (INFERRED reservado) e impacto de mudança de coluna |
| `finops/` | Adaptador de billing sintético, rateio, reconciliação, alertas, oportunidades |
| `ai_inventory/` | Inventário preditivo/generativo, validação, aprovação humana, adaptador por contrato |
| `metrics/` | KPIs com numerador, denominador, janela e origem |
| `scenario.py` | Cenário integrado determinístico e relatório (`reports/demo_audit_report.*`) |
| `policies/`, `fixtures/` | `rbac.yaml`, `quality_policy.yaml`, `finops.yaml`, `catalog_metadata.yaml`; identidades, IA (fictícias) |

## O que é real e o que não é

- **Executado e testado**: tudo acima em modo local; cenário e relatório reproduzíveis byte a byte.
- **Codificado, testado só com cliente falso**: `UnityCatalogProvider`, `OpenMetadataProvider`.
- **Não executado**: nenhum Unity Catalog, Snowflake, OpenMetadata, billing real ou `terraform apply`.
- **Fixtures fictícias**: identidades, sistemas de IA, cargas de FinOps e a plataforma financeira do cenário.
