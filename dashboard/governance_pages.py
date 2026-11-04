"""Páginas de Governança do dashboard (estende o Streamlit existente; sem novo frontend).

Todo número vem do control plane: catálogo derivado dos contratos do repositório e estado
operacional (acessos, incidentes, SLIs, auditoria) lido do SQLite gerado por
``make governance-demo`` (``data/governance/control_plane.db``). Sem esse estado, as páginas
mostram ``N/A`` — nada é preenchido com valores de exemplo.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from governance.control_plane.access import terraform_diff
from governance.control_plane.app import DEFAULT_DB, ControlPlane
from governance.control_plane.catalog.provider import ProviderUnavailable

MONTH = "2026-10"
STATE_HINT = ("Sem estado operacional persistido: execute `make governance-demo` para gerar "
              "`data/governance/control_plane.db` (cenário 100% sintético). Indicadores dependentes mostram N/A.")


@st.cache_resource(show_spinner=False)
def _plane() -> ControlPlane:
    has_state = DEFAULT_DB.exists()
    cp = ControlPlane(DEFAULT_DB if has_state else ":memory:")
    cp.load_default_lineage_events()
    cp.has_state = has_state  # type: ignore[attr-defined]
    return cp


def _hint(cp: ControlPlane) -> None:
    if not getattr(cp, "has_state", False):
        st.info(STATE_HINT)


def page_governance_overview() -> None:
    st.title("Governance Overview")
    st.caption("KPIs com numerador, denominador, janela e origem. `N/A` = sem dados suficientes (nunca estimado).")
    cp = _plane()
    _hint(cp)
    rows = [{"KPI": k.name, "Valor": k.value if not isinstance(k.value, dict) else str(k.value),
             "Num/Den": f"{k.numerator}/{k.denominator}" if k.denominator is not None else "—",
             "Janela": k.window, "Origem": k.source, "Status": k.status} for k in cp.kpis(MONTH)]
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    st.caption("Custos são sintéticos (fixture + tabela de preços de premissa); autorização é simulação local.")


def page_data_catalog() -> None:
    st.title("Data Catalog")
    cp = _plane()
    try:
        assets = cp.catalog.list_assets()
    except ProviderUnavailable as exc:
        st.error(f"Catálogo indisponível (não é catálogo vazio): {exc}")
        return
    text = st.text_input("Pesquisar (id, nome, domínio, owner, coluna)")
    state = st.selectbox("Estado de governança", ["(todos)", "GOVERNED", "PENDING", "UNOWNED"])
    shown = cp.catalog.search(text) if text else assets
    shown = [a for a in shown if state == "(todos)" or a.state.value == state]
    st.dataframe(pd.DataFrame([{
        "ativo": a.asset_id, "tipo": a.asset_type.value, "domínio": a.domain, "owner": a.data_owner,
        "steward": a.data_steward, "classificação": a.classification.value if a.classification else None,
        "estado": a.state.value, "pendências": ", ".join(a.missing_governance())} for a in shown]),
        use_container_width=True, hide_index=True)
    pick = st.selectbox("Detalhes do ativo", [a.asset_id for a in shown]) if shown else None
    if pick:
        asset = cp.catalog.get(pick)
        st.json({**asset.to_dict(), "issues": [i.to_dict() for i in cp.catalog.validate(asset)]})


def page_access_governance() -> None:
    st.title("Access Governance")
    cp = _plane()
    _hint(cp)
    requests = pd.read_sql_query("SELECT * FROM access_requests", cp.db.conn)
    grants = pd.read_sql_query("SELECT * FROM access_grants", cp.db.conn)
    st.subheader("Solicitações")
    st.dataframe(requests if len(requests) else pd.DataFrame({"info": ["N/A — nenhuma solicitação"]}),
                 use_container_width=True, hide_index=True)
    st.subheader("Concessões")
    st.dataframe(grants if len(grants) else pd.DataFrame({"info": ["N/A — nenhuma concessão"]}),
                 use_container_width=True, hide_index=True)
    st.subheader("Privilégios excessivos / segregação de funções")
    findings = cp.access.excess_privileges(cp.auth._identities)
    st.write(findings if findings else "Nenhum achado nas concessões atuais.")
    st.subheader("Terraform (Databricks): intenção x declarado")
    diff = terraform_diff.diff()
    st.warning(diff["disclaimer"])
    st.json({"alinhado": diff["aligned"], "excesso_por_grupo": diff["excess_by_group"],
             "faltando": diff["missing_privileges"]})


def page_quality_incidents() -> None:
    st.title("Quality & Incidents")
    cp = _plane()
    _hint(cp)
    slis = [cp.monitor.sli(d) for d in cp.monitor.datasets()]
    st.subheader("SLI/SLO por dataset")
    st.dataframe(pd.DataFrame(slis) if slis else pd.DataFrame({"info": ["N/A — sem avaliações de qualidade"]}),
                 use_container_width=True, hide_index=True)
    incidents = cp.incidents.list()
    st.subheader("Incidentes")
    if incidents:
        st.dataframe(pd.DataFrame([{k: i[k] for k in (
            "incident_id", "dataset", "rule", "severity", "status", "owner", "assignee", "duration_minutes",
            "escalated", "reopen_count")} for i in incidents]), use_container_width=True, hide_index=True)
        pick = st.selectbox("Histórico", [i["incident_id"] for i in incidents])
        st.dataframe(pd.DataFrame(cp.incidents.history(pick)), use_container_width=True, hide_index=True)
    else:
        st.write("N/A — nenhum incidente registrado.")


def page_lineage_impact() -> None:
    st.title("Lineage & Impact")
    cp = _plane()
    graph = cp.build_graph()
    st.caption("Proveniência das arestas: observed (evento OpenLineage) · declared (contrato) · unknown (sem evidência). "
               "No impacto, `likely` vem de coluna de mesmo nome (inferência heurística).")
    st.json(graph.coverage())
    ids = sorted(a.asset_id for a in cp.catalog.list_assets())
    asset_id = st.selectbox("Ativo", ids)
    asset = cp.catalog.get(asset_id)
    column = st.selectbox("Coluna a alterar", list(asset.column_names) or ["(sem schema catalogado)"])
    out = graph.impact_of_column_change(asset_id, column)
    st.write(out["note"])
    st.dataframe(pd.DataFrame(out["impacted"]) if out["impacted"] else pd.DataFrame({"info": ["sem dependentes"]}),
                 use_container_width=True, hide_index=True)
    st.write({"data_products": out["data_products"], "processos": out["processes"], "sistemas_de_ia": out["ai_systems"]})
    with st.expander("Grafo (Mermaid)"):
        st.code(graph.to_mermaid(), language="text")


def page_finops() -> None:
    st.title("FinOps — showback (sintético)")
    cp = _plane()
    report = cp.showback(MONTH)
    st.warning(report["disclaimer"])
    st.json({"mês": report["month"], "total_usd": report["total_usd"], "por_tipo": report["totals_by_kind"],
             "reconciliação": report["reconciliation"]})
    st.subheader("Por domínio")
    st.dataframe(pd.DataFrame(report["by_domain"]).T, use_container_width=True)
    st.subheader("Maiores workloads")
    st.dataframe(pd.DataFrame(report["top_workloads"]), use_container_width=True, hide_index=True)
    st.subheader("Alertas de orçamento e oportunidades (sem economia estimada)")
    st.write(report["budget_alerts"] or "Sem alertas.")
    st.write(report["optimization_opportunities"])


def page_ai_governance() -> None:
    st.title("AI Governance")
    cp = _plane()
    review = {r["system_id"]: r for r in cp.ai.review()}
    st.dataframe(pd.DataFrame([{
        "sistema": s.system_id, "tipo": s.system_type, "risco": s.risk_class,
        "aprovação": cp.ai.effective_status(s), "revisão": s.review_date,
        "datasets": ", ".join(s.source_datasets),
        "achados": ", ".join(i["code"] for i in review[s.system_id]["issues"])} for s in cp.ai.systems()]),
        use_container_width=True, hide_index=True)
    st.caption("Agentes de IA podem sugerir; aprovar é ação humana (ai.approve) e é negada a agentes.")


GOVERNANCE_PAGES = {
    "7. Governance Overview": page_governance_overview,
    "8. Data Catalog": page_data_catalog,
    "9. Access Governance": page_access_governance,
    "10. Quality & Incidents": page_quality_incidents,
    "11. Lineage & Impact": page_lineage_impact,
    "12. FinOps": page_finops,
    "13. AI Governance": page_ai_governance,
}
