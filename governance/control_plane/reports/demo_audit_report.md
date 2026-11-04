# Relatório consolidado de auditoria — Argus Governance Control Plane

Cenário: **plataforma financeira fictícia (dados 100% sintéticos)**. Execução determinística (relógio, IDs e chave fixos): `2026-11-04T09:00:00Z` → `2026-11-12T14:35:00Z`.

> Dados 100% sintéticos. Autorização local é simulação determinística, não enforcement no cloud; custos são sintéticos; conformidade é mapeamento de controles, não certificação.

## 1. O que aconteceu (13 passos)

### 1. Registrar Data Product financeiro no catálogo

- **Resultado:** registrado com estado PENDING; pendências: ['data_steward', 'classification']
- **Controles:** autorização catalog.update com escopo do dono; validação de metadados; auditoria
- **Evidência:** `{"asset_id": "payments_settlement", "missing": ["data_steward", "classification"], "state": "PENDING"}`

### 2. Associar Owner e Steward

- **Resultado:** Owner=finance-data@argus, Steward=carla.steward; estado PENDING
- **Controles:** owner obrigatório (sem owner = UNOWNED); steward nomeado
- **Evidência:** `{"data_owner": "finance-data@argus", "data_steward": "carla.steward", "state": "PENDING", "still_missing": ["classification"]}`

### 3. Aplicar classificação de sensibilidade

- **Resultado:** classificado como confidential; estado GOVERNED
- **Controles:** classificação obrigatória para GOVERNED; retenção declarada
- **Evidência:** `{"classification": "confidential", "state": "GOVERNED"}`

### 4. Definir contrato e SLA

- **Resultado:** contrato v1 (min_rows=5000); SLA freshness 24h, completude >= 0.99, chave única payment_id
- **Controles:** contrato data_quality/contracts/payment_finance.yaml (reutilizado); SLA de freshness/completude/unicidade
- **Evidência:** `{"contract": "payment_finance", "max_null_rate": {"payment_id": 0.0}, "min_rows": 5000, "sla": {"completeness_min": 0.99, "freshness_column": "settled_at", "freshness_max_hours": 24, "uniqueness_key": "payment_id"}}`

### 5. Registrar pipeline e linhagem

- **Resultado:** 3 arestas ligadas ao fluxo de pagamentos; proveniência explícita em cada uma
- **Controles:** eventos OpenLineage do LineageEmitter existente; arestas OBSERVED x DECLARED x INFERRED x UNKNOWN
- **Evidência:** `{"edges": {"bronze.payment_finance->silver.payment_finance": "observed", "payments_settlement->risk": "declared", "silver.payment_finance->payments_settlement": "observed"}, "jobs": ["bronze_ingest", "gold_build.payments_settlement", "silver_build.payment_finance"]}`

### 6. Executar ingestão e validação (carga saudável)

- **Resultado:** 4/4 verificações aprovadas; incidentes abertos: 0
- **Controles:** validate_contract (existente); completude, unicidade, freshness; SLI com janela e denominador
- **Evidência:** `{"observations": {"completeness": true, "contract": true, "freshness": true, "uniqueness": true}, "sli": {"dataset": "silver.payment_finance", "denominator": 4, "numerator": 4, "status": "OK", "target": 0.99, "value": 1.0, "window_days": 30}}`

### 7. Provocar falha controlada de qualidade

- **Resultado:** 4 violações detectadas: contract, completeness, uniqueness, freshness
- **Controles:** mesmas regras e SLAs da carga saudável
- **Evidência:** `{"violations": [{"rule": "contract", "severity": "critical", "threshold": 0, "value": 1}, {"rule": "completeness", "severity": "high", "threshold": 0.99, "value": 0.98}, {"rule": "uniqueness", "severity": "high", "threshold": 0, "value": 179}, {"rule": "freshness", "severity": "high", "threshold": 24, "value": 40.0}]}`

### 8. Gerar incidente e analisar dependências

- **Resultado:** 4 incidentes criados; o crítico foi resolvido e fechado; 3 escalados por prazo; SLI do dataset foi de 1.0 para 0.6667 (VIOLATED)
- **Controles:** incidente por violação (sem duplicar); responsável vindo do catálogo; impacto downstream via lineage; ciclo DETECTED→CLOSED com ação corretiva; escalonamento por SLA de atendimento
- **Evidência:** `{"column_change_impact": {"ai_systems": ["credit-risk-scorer", "fiscal-discrepancy-agent"], "asset": "silver.payment_finance", "column": "net_amount", "data_products": ["payments_settlement", "risk"], "levels": {"payments_settlement": "likely", "risk": "possible"}, "processes": ["gold_build.payments_settlement", "silver_build.payment_finance"]}, "escalated": ["INC-0002", "INC-0003", "INC-0004"], "incident_main": {"downstream": ["payments_settlement", "risk"], "id": "INC-0001", "owner": "finance-data@argus", "severity": "critical", "steward": "carla.steward"}, "incidents": [{"id": "INC-0001", "rule": "contract", "severity": "critical"}, {"id": "INC-0002", "rule": "completeness", "severity": "high"}, {"id": "INC-0003", "rule": "uniqueness", "severity": "high"}, {"id": "INC-0004", "rule": "freshness", "severity": "high"}], "sli_after": {"dataset": "silver.payment_finance", "denominator": 12, "numerator": 8, "status": "VIOLATED", "target": 0.99, "value": 0.6667, "window_days": 30}}`

### 9. Solicitar acesso com papel inadequado e comprovar bloqueio

- **Resultado:** leitura direta negada; aprovação por engenheiro negada; aprovação por agente negada; contexto adulterado rejeitado
- **Controles:** deny by default; autorização server-side com contexto assinado; agente nunca aprova; aprovador precisa de access.approve no escopo do ativo
- **Evidência:** `{"agent_approve": {"allowed": false, "via": "agent_denied_action"}, "analyst_direct_read": {"allowed": false, "via": "deny_by_default"}, "forged_context": {"allowed": false, "via": "invalid_context"}, "request": "REQ-0001", "wrong_approver": "NOT_ALLOWED: nenhum papel ou concessão ativa cobre a ação (deny by default)"}`

### 10. Solicitar acesso autorizado e registrar aprovação

- **Resultado:** concessão GRT-0001 aprovada por carla.steward; leitura permitida enquanto válida; negada após a expiração
- **Controles:** justificativa mínima; prazo <= limite da classificação; aprovação pelo steward do ativo; concessão com expiração; expiração automática
- **Evidência:** `{"after_expiry": {"allowed": false, "via": "deny_by_default"}, "allowed_while_valid": {"allowed": true, "via": "grant:GRT-0001"}, "expired": ["GRT-0001"], "grant": "GRT-0001"}`

### 11. Registrar custo sintético da execução

- **Resultado:** custo sintético de payments_settlement em 2026-10: {'observed': '14.5632', 'estimated': '9.8175'}; reconciliação balanceada: True
- **Controles:** adaptador de billing sintético; observado x estimado x compartilhado x não alocado; reconciliação total = alocado + não alocado
- **Evidência:** `{"by_data_product": {"payments_settlement": {"estimated": "9.8175", "observed": "14.5632"}}, "disclaimer": "Valores SINTÉTICOS: 'observed' vem de fixture rotulada, 'estimated' = DBU-horas x tabela de preços (premissa). Nada aqui é gasto real.", "month": "2026-10", "reconciliation": {"allocated": "217.3461", "balanced": true, "total": "218.6661", "unallocated": "1.3200"}}`

### 12. Vincular modelo de IA consumidor do dataset

- **Resultado:** credit-risk-scorer consome payments_settlement; achados: ['NO_MONITORING_EVIDENCE']; aprovação por agente negada
- **Controles:** inventário tipado de IA; validação contra o catálogo; aprovação exclusiva de humano (ai.approve)
- **Evidência:** `{"agent_approval": "agentes nunca executam ai.approve", "consumes": ["payments_settlement", "risk"], "issues": ["NO_MONITORING_EVIDENCE"], "other_findings": {"fiscal-discrepancy-agent": ["NO_MONITORING_EVIDENCE", "REVIEW_OVERDUE", "HIGH_RISK_APPROVED_WITHOUT_MONITORING", "DECLARED_CLASSIFICATION_BELOW_ACTUAL"]}, "status": "PENDING", "system": "credit-risk-scorer"}`

### 13. Gerar relatório consolidado de auditoria

- **Resultado:** 38 eventos auditados; cadeia íntegra: True
- **Controles:** hash encadeado do audit log; KPIs com numerador/denominador/janela/origem
- **Evidência:** `{"audit_head": "2a54a9ffc432ef7b1a47b9dbd0b2c488e06b45a4f208a91683e4ccf91515aab9", "chain_ok": true}`

## 2. Controles que atuaram

| Controle | Ocorrências |
|---|---:|
| deny_by_default | 3 |
| agent_denied_action | 2 |
| invalid_context | 1 |
| agent_role_limit | 0 |
| decision_blocked | 1 |
| grants_expired | 1 |
| incidents_detected | 4 |
| incidents_escalated | 3 |

Decisões de autorização auditadas: **12 permitidas**, **7 negadas**.

## 3. Indicadores de governança (numerador / denominador / janela / origem)

| KPI | Valor | Num/Den | Janela | Origem |
|---|---|---|---|---|
| Ativos com Data Owner | 58.8 % | 10/17 | estado atual do catálogo | catalog.list_assets (todos os ativos, inclusive referenciados) |
| Ativos com Data Steward | 29.4 % | 5/17 | estado atual do catálogo | catalog.list_assets |
| Ativos com classificação de sensibilidade | 47.1 % | 8/17 | estado atual do catálogo | catalog.list_assets |
| Ativos com contrato de dados | 58.8 % | 10/17 | estado atual do catálogo | contratos em data_quality/ e data-platform/ (referências sem contrato contam no denominador) |
| Ativos catalogados com lineage (qualquer proveniência) | 60.0 % | 6/10 | estado atual do catálogo | LineageGraph (observed+declared+inferred+unknown) |
| Ativos catalogados com lineage OBSERVADO | 20.0 % | 2/10 | estado atual do catálogo | eventos OpenLineage emitidos pelo pipeline |
| Incidentes de qualidade abertos | 3 count | 3/4 | 30 dias | incidents (status != CLOSED) |
| Tempo médio de resolução (MTTR) | 90.0 min | 1/4 | 30 dias | incidents (detected_at -> resolved_at) |
| Datasets com SLO de qualidade violado | 1 datasets | 1/1 | 30 dias | quality_observations (SLI = aprovadas/executadas vs alvo da política) |
| Acessos expirados, em revisão vencida ou solicitações pendentes | 1 count | 1/1 | estado atual do catálogo | access_grants + access_requests |
| Custo SINTÉTICO por Data Product (observado+estimado) | {"churn-scores": "7.3620", "customer-360": "87.2064", "payments_settlement": "24.3807", "revenue": "53.2620", "risk": "26.9730"} USD (sintético) | — | 2026-10 | finops:synthetic-billing-fixture |
| Data Products com consumidor de IA inventariado | 60.0 % | 3/5 | estado atual do catálogo | ai_inventory |
| Modelos com revisão vencida | 25.0 % | 1/4 | estado atual do catálogo | ai_inventory.review_date |

## 4. Privilégios pretendidos x declarados no Terraform (Databricks)

Estado: `COMPUTED_FROM_IAC_ONLY` — alinhado: **False**. Compara a intenção (`rbac.yaml`) com o que o Terraform *declara*; nada foi aplicado em workspace.

- `data-analysts`: privilégios além da intenção em ['bronze', 'ml', 'monitoring', 'silver'] (['SELECT', 'USE_SCHEMA'])
- `data-engineers`: privilégios além da intenção em ['ml', 'monitoring'] (['CREATE_TABLE', 'MODIFY', 'SELECT', 'USE_SCHEMA'])
- `ml-engineers`: privilégios além da intenção em ['bronze', 'monitoring', 'silver'] (['SELECT', 'USE_SCHEMA'])

## 5. Integridade da trilha de auditoria

- Eventos: **38** · cadeia íntegra: **True**
- Hash da ponta (ancore fora do banco): `2a54a9ffc432ef7b1a47b9dbd0b2c488e06b45a4f208a91683e4ccf91515aab9`

## 6. Limites desta execução

- Autorização é simulação local determinística; não há enforcement no Unity Catalog/Snowflake aqui.
- O hash encadeado detecta adulteração do histórico, não a impede; ancore o hash da ponta externamente.
- Custos são sintéticos (fixture + tabela de preços de premissa), não gasto real.
- Nenhum Databricks/Unity Catalog/OpenMetadata real foi consultado.
- Conformidade (LGPD/BACEN) aqui é mapeamento de controles e evidências, não certificação.
