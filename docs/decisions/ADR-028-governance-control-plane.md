# ADR-028 — Argus Governance Control Plane (governança operacional de dados e IA)

**Status:** Aceito · **Data:** 2026-11-04

## Contexto

O Argus tinha peças de governança isoladas (contratos, qualidade, lineage, MDM) e documentos de política,
mas nada que as ligasse em controles verificáveis: o recurso MCP de catálogo devolvia estruturas vazias,
as políticas de acesso eram só Markdown, não havia gestão de incidentes, análise de impacto, FinOps nem
inventário de IA. Auditoria completa em [AUDITORIA_REUSO.md](../governance/AUDITORIA_REUSO.md).

## Decisões

1. **Reutilizar, não duplicar.** O control plane (`governance/control_plane/`) lê contratos de dados e de
   Data Product, resultados do motor de qualidade e eventos OpenLineage existentes. Nenhum motor de
   qualidade, glossário MDM, emissor de lineage ou contrato foi reescrito; `lakehouse/run_pipeline.py` não mudou.
2. **Local-first.** Funciona 100% offline (SQLite + YAML). Unity Catalog e OpenMetadata são provedores
   opcionais, somente leitura, desabilitados sem configuração válida e **nunca** devolvem "catálogo vazio"
   quando não conseguem consultar (`ProviderUnavailable`).
3. **Autorização server-side e deny by default.** Contexto de autenticação assinado (HMAC) emitido a partir
   do registro de identidades do servidor; papéis vindos de cliente/LLM ou contexto adulterado são
   rejeitados. Agentes herdam a **interseção** com o humano que representam e nunca executam aprovações,
   revogações, mudança de política, atualização de catálogo, leitura sem máscara ou escrita.
4. **Concessões temporárias com prazo por classificação**, justificativa obrigatória, aprovação no escopo do
   ativo, segregação de funções (ninguém aprova a própria solicitação) e expiração/revisão/privilégios excessivos.
5. **Auditoria com hash encadeado** (tamper-evident), correlation ID e redação de segredos/CPF/e-mail.
   Não afirmamos imutabilidade: o hash da ponta deve ser ancorado fora do banco.
6. **Proveniência explícita no lineage** (arestas `observed` / `declared` / `unknown`; `inferred` reservado) e impacto em
   dois níveis (`likely` por coluna de mesmo nome — inferência heurística —, `possible` por dependência de tabela); sem afirmar linhagem
   ponta a ponta Databricks↔Snowflake.
7. **KPIs sempre com numerador, denominador, janela e origem; `N/A` sem dados.** FinOps separa custo
   observado, estimado, compartilhado e não alocado, e reconcilia `total = alocado + não alocado`.
8. **Agentes de IA sugerem; humanos decidem.** Aprovação de sistemas de IA exige `ai.approve` humano.
9. **Integração com AegisLLM/ThemisAI/RiskCredit por contrato tipado** (`ExternalAIGovernanceSource`),
   sem copiar código nem acoplar repositórios.

## Consequências e limites

- Autorização é **simulação local determinística**; o enforcement efetivo no cloud depende do que for aplicado
  no Unity Catalog/Snowflake. O relatório de Terraform compara intenção × **declarado** (nada foi aplicado).
- `UnityCatalogProvider` e `OpenMetadataProvider` estão codificados e testados com clientes falsos; **não** foram
  executados contra um workspace/servidor reais.
- Custos são sintéticos (fixture + tabela de preços de premissa).
- Conformidade (LGPD/BACEN) é mapeamento de controles e evidências, não certificação.
- A chave de assinatura da demo é fixa para tornar o relatório reproduzível; em uso real vem de
  `ARGUS_GOV_SIGNING_KEY` e a identidade vem de um IdP, não do YAML de fixture.
