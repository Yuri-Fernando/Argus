"""Cenário integrado obrigatório: governança de uma plataforma financeira FICTÍCIA.

Dados exclusivamente sintéticos (nenhum sistema bancário, nenhum dado de cliente). Relógio, IDs e
chave de assinatura são fixos, então a execução é determinística e o relatório consolidado
(``governance/control_plane/reports/demo_audit_report.*``) é reproduzível byte a byte.

Fluxo (13 passos): registrar Data Product -> Owner/Steward -> classificação -> contrato/SLA ->
pipeline+lineage -> ingestão e validação -> falha controlada -> incidente + dependências ->
acesso indevido bloqueado -> acesso autorizado com aprovação -> custo sintético -> modelo de IA
consumidor -> relatório consolidado de auditoria.
"""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

from .access.rbac import ResourceRef
from .app import ControlPlane
from .clock import FixedClock, iso
from .domain import Asset, AssetType
from .quality.policy import evaluate_dataframe

START = "2026-11-04T09:00:00Z"
DEMO_SIGNING_KEY = b"argus-demo-fixture-key-not-a-secret"   # só para determinismo da demo
PRODUCT = "payments_settlement"
SOURCE = "silver.payment_finance"
FINOPS_MONTH = "2026-10"


def synthetic_payments(now, rows: int = 6000, *, defect: bool = False):
    """Pagamentos sintéticos que respeitam o contrato ``payment_finance``; ``defect`` injeta falhas."""
    import pandas as pd

    newest_age = timedelta(hours=40 if defect else 3)
    base = (now - newest_age).replace(tzinfo=None)
    data = {
        "payment_id": [f"PAY-{i:07d}" for i in range(rows)],
        "customer_id": [f"C{(i * 7) % 2500:06d}" for i in range(rows)],
        "gross_amount": [round(20 + (i * 37) % 980 + 0.5, 2) for i in range(rows)],
        "method": [("pix", "card", "boleto")[i % 3] for i in range(rows)],
        "settled_at": [base - timedelta(minutes=i % 600) for i in range(rows)],
        "status": [("SETTLED", "PENDING")[i % 11 == 0] for i in range(rows)],
    }
    df = pd.DataFrame(data)
    df["fee_amount"] = (df["gross_amount"] * 0.02).round(2)
    df["net_amount"] = (df["gross_amount"] - df["fee_amount"]).round(2)
    df["settled_at"] = pd.to_datetime(df["settled_at"])
    df = df[["payment_id", "customer_id", "gross_amount", "fee_amount", "net_amount", "method", "settled_at", "status"]]
    if defect:
        df.loc[df.index[:120], "payment_id"] = None            # 2% de chaves nulas
        df.loc[df.index[200:260], "payment_id"] = df.loc[df.index[300:360], "payment_id"].to_numpy()  # 60 duplicadas
    return df


def _lineage_events() -> list[dict[str, Any]]:
    """Eventos OpenLineage reais emitidos pelo LineageEmitter existente (não reimplementado)."""
    from lakehouse.lineage import Dataset, LineageEmitter

    em = LineageEmitter(":memory:", ":memory:")
    run = em.start_run("bronze_ingest")
    em.complete_run(run, "bronze_ingest", outputs=[Dataset(name="bronze.payment_finance")])
    run = em.start_run("silver_build.payment_finance", inputs=[Dataset(name="bronze.payment_finance")])
    em.complete_run(run, "silver_build.payment_finance", inputs=[Dataset(name="bronze.payment_finance")],
                    outputs=[Dataset(name=SOURCE)])
    run = em.start_run(f"gold_build.{PRODUCT}", inputs=[Dataset(name=SOURCE)])
    em.complete_run(run, f"gold_build.{PRODUCT}", inputs=[Dataset(name=SOURCE)], outputs=[Dataset(name=PRODUCT)])
    events = [json.loads(r[0]) for r in em.conn.execute("SELECT payload_json FROM lineage_events ORDER BY id")]
    em.close()
    return events


def _step(steps: list[dict[str, Any]], title: str, controls: list[str], result: str,
          evidence: dict[str, Any]) -> None:
    steps.append({"step": len(steps) + 1, "title": title, "controls": controls, "result": result,
                  "evidence": evidence})


def run_scenario(db_path: str | Path = ":memory:") -> dict[str, Any]:
    clock = FixedClock(START)
    cp = ControlPlane(db_path, clock=clock, signing_key=DEMO_SIGNING_KEY, deterministic_ids=True)
    cp.lineage_events = _lineage_events()
    steps: list[dict[str, Any]] = []
    carla, diego = cp.auth.issue("carla.steward"), cp.auth.issue("diego.owner")
    ana, bruno = cp.auth.issue("ana.analista"), cp.auth.issue("bruno.eng")

    # 1-3. Registrar Data Product, associar Owner/Steward, classificar
    product = Asset(
        asset_id=PRODUCT, name=PRODUCT, asset_type=AssetType.DATA_PRODUCT, domain="payments",
        description="Liquidações de pagamento por transação (cenário financeiro fictício).",
        data_owner="finance-data@argus", location="gold.payments_settlement", upstream=(SOURCE,),
        columns=(("payment_id", "string"), ("customer_id", "string"), ("gross_amount", "double"),
                 ("net_amount", "double"), ("settled_at", "timestamp"), ("status", "string")),
        quality_sla={"freshness": "24h", "availability": "99.5%"}, source="scenario")
    registered = cp.catalog.register_asset(carla, product)
    _step(steps, "Registrar Data Product financeiro no catálogo",
          ["autorização catalog.update com escopo do dono", "validação de metadados", "auditoria"],
          f"registrado com estado {registered.state.value}; pendências: {registered.missing_governance()}",
          {"asset_id": PRODUCT, "state": registered.state.value, "missing": registered.missing_governance()})
    updated = cp.catalog.update_asset(carla, PRODUCT, data_steward="carla.steward", technical_owner="bruno.eng")
    _step(steps, "Associar Owner e Steward",
          ["owner obrigatório (sem owner = UNOWNED)", "steward nomeado"],
          f"Owner={updated.data_owner}, Steward={updated.data_steward}; estado {updated.state.value}",
          {"data_owner": updated.data_owner, "data_steward": updated.data_steward, "state": updated.state.value,
           "still_missing": updated.missing_governance()})
    classified = cp.catalog.update_asset(carla, PRODUCT, classification="confidential",
                                         retention_policy="5 anos (premissa da fixture)")
    _step(steps, "Aplicar classificação de sensibilidade",
          ["classificação obrigatória para GOVERNED", "retenção declarada"],
          f"classificado como {classified.classification.value}; estado {classified.state.value}",  # type: ignore[union-attr]
          {"classification": classified.classification.value, "state": classified.state.value})  # type: ignore[union-attr]

    # 4. Contrato e SLA (reutiliza o contrato e o validador existentes)
    from data_quality.contracts import load_contract
    contract = load_contract("payment_finance")
    sla = cp.quality_policy.dataset(SOURCE)
    _step(steps, "Definir contrato e SLA",
          ["contrato data_quality/contracts/payment_finance.yaml (reutilizado)", "SLA de freshness/completude/unicidade"],
          f"contrato v{contract.version} (min_rows={contract.min_rows}); SLA freshness {sla['freshness_max_hours']}h, "
          f"completude >= {sla['completeness_min']}, chave única {sla['uniqueness_key']}",
          {"contract": contract.dataset, "min_rows": contract.min_rows, "max_null_rate": contract.max_null_rate,
           "sla": sla})

    # 5. Pipeline e linhagem (eventos OpenLineage reais + dependência declarada do produto de risco)
    risk = cp.catalog.get("risk")
    cp.catalog.update_asset(diego, "risk", upstream=tuple(risk.upstream) + (PRODUCT,))  # type: ignore[union-attr]
    graph = cp.build_graph()
    edges = {f"{e.src}->{e.dst}": e.provenance.value for e in graph.edges.values()
             if {e.src, e.dst} & {SOURCE, PRODUCT, "bronze.payment_finance"}}
    _step(steps, "Registrar pipeline e linhagem",
          ["eventos OpenLineage do LineageEmitter existente", "arestas OBSERVED x DECLARED x INFERRED x UNKNOWN"],
          f"{len(edges)} arestas ligadas ao fluxo de pagamentos; proveniência explícita em cada uma",
          {"edges": dict(sorted(edges.items())), "jobs": sorted(graph.job_outputs)})

    # 6. Ingestão e validação (carga saudável)
    clock.advance(minutes=5)
    good = evaluate_dataframe(SOURCE, synthetic_payments(clock.now()), contract, cp.quality_policy, clock.now())
    cp.monitor.record(good)
    opened = cp.incidents.open_from_observations(good)
    sli = cp.monitor.sli(SOURCE)
    _step(steps, "Executar ingestão e validação (carga saudável)",
          ["validate_contract (existente)", "completude, unicidade, freshness", "SLI com janela e denominador"],
          f"{sum(o.passed for o in good)}/{len(good)} verificações aprovadas; incidentes abertos: {len(opened)}",
          {"observations": {o.rule: o.passed for o in good}, "sli": sli})

    # 7. Falha controlada de qualidade
    clock.advance(hours=1)
    bad = evaluate_dataframe(SOURCE, synthetic_payments(clock.now(), defect=True), contract, cp.quality_policy,
                             clock.now())
    cp.monitor.record(bad)
    failed = [o for o in bad if not o.passed]
    _step(steps, "Provocar falha controlada de qualidade",
          ["mesmas regras e SLAs da carga saudável"],
          f"{len(failed)} violações detectadas: {', '.join(o.rule for o in failed)}",
          {"violations": [{"rule": o.rule, "value": o.value, "threshold": o.threshold, "severity": o.severity}
                          for o in failed]})

    # 8. Incidente + dependências + ação corretiva + indicador de conformidade
    incidents = cp.incidents.open_from_observations(bad)
    main = next(i for i in incidents if i["rule"] == "contract")
    impact = cp.build_graph().impact_of_column_change(SOURCE, "net_amount")
    cp.incidents.transition(carla, main["incident_id"], "TRIAGED", "Triado pelo steward: falha de chave e frescor.")
    cp.incidents.transition(carla, main["incident_id"], "ASSIGNED", "Atribuído ao engenheiro de dados.",
                            assignee="bruno.eng")
    cp.incidents.transition(bruno, main["incident_id"], "MITIGATING", "Reprocessando a partição afetada.")
    clock.advance(minutes=90)
    cp.incidents.transition(bruno, main["incident_id"], "RESOLVED", "Carga corrigida e reprocessada.",
                            corrective_action="Reprocessar a extração com deduplicação de payment_id e frescor ok.")
    good2 = evaluate_dataframe(SOURCE, synthetic_payments(clock.now()), contract, cp.quality_policy, clock.now())
    cp.monitor.record(good2)
    cp.incidents.transition(carla, main["incident_id"], "CLOSED", "Reavaliação aprovada; incidente encerrado.")
    clock.advance(hours=3)
    escalated = cp.incidents.escalate_due()
    after = cp.monitor.sli(SOURCE)
    _step(steps, "Gerar incidente e analisar dependências",
          ["incidente por violação (sem duplicar)", "responsável vindo do catálogo", "impacto downstream via lineage",
           "ciclo DETECTED→CLOSED com ação corretiva", "escalonamento por SLA de atendimento"],
          f"{len(incidents)} incidentes criados; o crítico foi resolvido e fechado; {len(escalated)} escalados por prazo; "
          f"SLI do dataset foi de {sli['value']} para {after['value']} ({after['status']})",
          {"incident_main": {"id": main["incident_id"], "severity": main["severity"], "owner": main["owner"],
                             "steward": main["steward"], "downstream": [d["asset_id"] for d in main["impact"]["downstream"]]},
           "incidents": [{"id": i["incident_id"], "rule": i["rule"], "severity": i["severity"]} for i in incidents],
           "escalated": escalated, "sli_after": after,
           "column_change_impact": {"asset": SOURCE, "column": "net_amount",
                                    "data_products": impact["data_products"], "processes": impact["processes"],
                                    "ai_systems": impact["ai_systems"],
                                    "levels": {i["asset_id"]: i["level"] for i in impact["impacted"]}}})

    # 9. Acesso com papel inadequado: bloqueio comprovado
    resource = ResourceRef.from_asset(cp.catalog.get(SOURCE))  # type: ignore[arg-type]
    blocked = cp.rbac.authorize(ana, "data.read", resource)
    req = cp.access.request_access(ana, SOURCE, "data.read",
                                   "Conciliação mensal de pagamentos para o fechamento contábil.", 7)
    wrong_approver = None
    try:
        cp.access.decide(bruno, req["request_id"], True, "tentativa indevida")
    except Exception as exc:  # noqa: BLE001
        wrong_approver = str(exc)
    agent_ctx = cp.auth.issue_agent("agente.copiloto", "diego.owner")
    agent_try = cp.rbac.authorize(agent_ctx, "access.approve", resource)
    forged = cp.rbac.authorize(ana.with_roles(("data_owner",)), "data.read", resource)
    _step(steps, "Solicitar acesso com papel inadequado e comprovar bloqueio",
          ["deny by default", "autorização server-side com contexto assinado", "agente nunca aprova",
           "aprovador precisa de access.approve no escopo do ativo"],
          "leitura direta negada; aprovação por engenheiro negada; aprovação por agente negada; "
          "contexto adulterado rejeitado",
          {"analyst_direct_read": {"allowed": blocked.allowed, "via": blocked.via},
           "wrong_approver": wrong_approver, "agent_approve": {"allowed": agent_try.allowed, "via": agent_try.via},
           "forged_context": {"allowed": forged.allowed, "via": forged.via}, "request": req["request_id"]})

    # 10. Acesso autorizado com aprovação registrada
    decision = cp.access.decide(carla, req["request_id"], True, "Justificativa conferida; prazo de 7 dias.")
    allowed = cp.rbac.authorize(ana, "data.read", resource)
    clock.advance(days=8)
    expired = cp.access.expire_due()
    after_expiry = cp.rbac.authorize(ana, "data.read", resource)
    _step(steps, "Solicitar acesso autorizado e registrar aprovação",
          ["justificativa mínima", "prazo <= limite da classificação", "aprovação pelo steward do ativo",
           "concessão com expiração", "expiração automática"],
          f"concessão {decision['grant_id']} aprovada por carla.steward; leitura permitida enquanto válida; "
          "negada após a expiração",
          {"grant": decision["grant_id"], "allowed_while_valid": {"allowed": allowed.allowed, "via": allowed.via},
           "expired": expired, "after_expiry": {"allowed": after_expiry.allowed, "via": after_expiry.via}})

    # 11. Custo sintético
    report = cp.showback(FINOPS_MONTH)
    pay = report["by_data_product"].get(PRODUCT, {})
    _step(steps, "Registrar custo sintético da execução",
          ["adaptador de billing sintético", "observado x estimado x compartilhado x não alocado",
           "reconciliação total = alocado + não alocado"],
          f"custo sintético de {PRODUCT} em {FINOPS_MONTH}: {pay}; reconciliação balanceada: "
          f"{report['reconciliation']['balanced']}",
          {"month": FINOPS_MONTH, "by_data_product": {PRODUCT: pay}, "reconciliation": report["reconciliation"],
           "disclaimer": report["disclaimer"]})

    # 12. Modelo de IA consumidor + tentativa de aprovação por agente
    scorer = next(s for s in cp.ai.systems() if s.system_id == "credit-risk-scorer")
    issues = [i.code for i in cp.ai.validate(scorer)]
    ai_agent = cp.auth.issue_agent("agente.copiloto", "diego.owner")
    agent_denied = None
    try:
        cp.ai.decide(ai_agent, "credit-risk-scorer", True, "aprovação automática indevida")
    except PermissionError as exc:
        agent_denied = str(exc)
    fiscal = next(s for s in cp.ai.systems() if s.system_id == "fiscal-discrepancy-agent")
    _step(steps, "Vincular modelo de IA consumidor do dataset",
          ["inventário tipado de IA", "validação contra o catálogo", "aprovação exclusiva de humano (ai.approve)"],
          f"credit-risk-scorer consome {PRODUCT}; achados: {issues}; aprovação por agente negada",
          {"system": "credit-risk-scorer", "consumes": list(scorer.source_datasets),
           "status": cp.ai.effective_status(scorer), "issues": issues, "agent_approval": agent_denied,
           "other_findings": {"fiscal-discrepancy-agent": [i.code for i in cp.ai.validate(fiscal)]}})

    # 13. Relatório consolidado
    result = _finalize(cp, steps)
    cp.close()
    return result


def _finalize(cp: ControlPlane, steps: list[dict[str, Any]]) -> dict[str, Any]:
    events = cp.audit.events()
    allow = sum(1 for e in events if e.outcome == "ALLOW")
    deny = [e for e in events if e.outcome == "DENY"]
    controls = {
        "deny_by_default": sum(1 for e in deny if e.detail.get("via") == "deny_by_default"),
        "agent_denied_action": sum(1 for e in deny if e.detail.get("via") == "agent_denied_action"),
        "invalid_context": sum(1 for e in deny if e.detail.get("via") == "invalid_context"),
        "agent_role_limit": sum(1 for e in deny if e.detail.get("via") == "agent_role_limit"),
        "decision_blocked": sum(1 for e in events if e.action == "access.decision_blocked"),
        "grants_expired": sum(1 for e in events if e.action == "access.expired"),
        "incidents_detected": sum(1 for e in events if e.action == "incident.detected"),
        "incidents_escalated": sum(1 for e in events if e.action == "incident.escalated"),
    }
    kpis = [k.to_dict() for k in cp.kpis(FINOPS_MONTH)]
    verification = cp.audit.verify()
    graph = cp.build_graph()
    steps.append({"step": 13, "title": "Gerar relatório consolidado de auditoria",
                  "controls": ["hash encadeado do audit log", "KPIs com numerador/denominador/janela/origem"],
                  "result": f"{verification['events']} eventos auditados; cadeia íntegra: {verification['ok']}",
                  "evidence": {"audit_head": verification["head"], "chain_ok": verification["ok"]}})
    return {
        "scenario": "plataforma financeira fictícia (dados 100% sintéticos)",
        "started_at": START, "finished_at": iso(cp.clock.now()),
        "steps": steps, "controls_that_acted": controls,
        "authorization_decisions": {"allow": allow, "deny": len(deny)},
        "kpis": kpis, "audit": verification,
        "lineage_coverage": graph.coverage(),
        "terraform_vs_intent": _terraform_summary(),
        "limits": [
            "Autorização é simulação local determinística; não há enforcement no Unity Catalog/Snowflake aqui.",
            "O hash encadeado detecta adulteração do histórico, não a impede; ancore o hash da ponta externamente.",
            "Custos são sintéticos (fixture + tabela de preços de premissa), não gasto real.",
            "Nenhum Databricks/Unity Catalog/OpenMetadata real foi consultado.",
            "Conformidade (LGPD/BACEN) aqui é mapeamento de controles e evidências, não certificação.",
        ],
    }


def _terraform_summary() -> dict[str, Any]:
    from .access import terraform_diff
    d = terraform_diff.diff()
    return {"status": d["status"], "aligned": d["aligned"], "excess_by_group": d["excess_by_group"],
            "missing": d["missing_privileges"]}


def render_markdown(result: dict[str, Any]) -> str:
    lines = ["# Relatório consolidado de auditoria — Argus Governance Control Plane", "",
             f"Cenário: **{result['scenario']}**. Execução determinística (relógio, IDs e chave fixos): "
             f"`{result['started_at']}` → `{result['finished_at']}`.", "",
             "> Dados 100% sintéticos. Autorização local é simulação determinística, não enforcement no cloud; "
             "custos são sintéticos; conformidade é mapeamento de controles, não certificação.", "",
             "## 1. O que aconteceu (13 passos)", ""]
    for s in result["steps"]:
        lines += [f"### {s['step']}. {s['title']}", "", f"- **Resultado:** {s['result']}",
                  f"- **Controles:** {'; '.join(s['controls'])}",
                  f"- **Evidência:** `{json.dumps(s['evidence'], ensure_ascii=False, sort_keys=True)}`", ""]
    lines += ["## 2. Controles que atuaram", "", "| Controle | Ocorrências |", "|---|---:|"]
    lines += [f"| {k} | {v} |" for k, v in result["controls_that_acted"].items()]
    d = result["authorization_decisions"]
    lines += ["", f"Decisões de autorização auditadas: **{d['allow']} permitidas**, **{d['deny']} negadas**.", "",
              "## 3. Indicadores de governança (numerador / denominador / janela / origem)", "",
              "| KPI | Valor | Num/Den | Janela | Origem |", "|---|---|---|---|---|"]
    for k in result["kpis"]:
        value = json.dumps(k["value"], ensure_ascii=False) if isinstance(k["value"], dict) else k["value"]
        nd = f"{k['numerator']}/{k['denominator']}" if k["denominator"] is not None else "—"
        lines.append(f"| {k['name']} | {value} {k['unit'] if k['status'] == 'OK' else ''} | {nd} | {k['window']} | {k['source']} |")
    tf = result["terraform_vs_intent"]
    lines += ["", "## 4. Privilégios pretendidos x declarados no Terraform (Databricks)", "",
              f"Estado: `{tf['status']}` — alinhado: **{tf['aligned']}**. Compara a intenção (`rbac.yaml`) com o que o "
              "Terraform *declara*; nada foi aplicado em workspace.", ""]
    for group, info in tf["excess_by_group"].items():
        lines.append(f"- `{group}`: privilégios além da intenção em {info['schemas_beyond_intent']} ({info['privileges']})")
    lines += ["", "## 5. Integridade da trilha de auditoria", "",
              f"- Eventos: **{result['audit']['events']}** · cadeia íntegra: **{result['audit']['ok']}**",
              f"- Hash da ponta (ancore fora do banco): `{result['audit']['head']}`", "",
              "## 6. Limites desta execução", ""]
    lines += [f"- {x}" for x in result["limits"]]
    return "\n".join(lines) + "\n"


def write_reports(result: dict[str, Any], out_dir: Path) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {"json": out_dir / "demo_audit_report.json", "md": out_dir / "demo_audit_report.md"}
    paths["json"].write_text(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
                             encoding="utf-8", newline="\n")   # LF fixo: idêntico em Windows e Linux
    paths["md"].write_text(render_markdown(result), encoding="utf-8", newline="\n")
    return paths
