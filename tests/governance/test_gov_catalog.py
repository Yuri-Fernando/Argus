"""Catálogo: descoberta, governança, escrita autorizada, provedores (Local, Unity, OpenMetadata)."""
from types import SimpleNamespace as NS

import pytest

from governance.control_plane.catalog.local import LocalCatalogProvider
from governance.control_plane.catalog.openmetadata import OpenMetadataProvider
from governance.control_plane.catalog.provider import ProviderUnavailable
from governance.control_plane.catalog.service import CatalogError
from governance.control_plane.catalog.unity import UnityCatalogProvider
from governance.control_plane.domain import Asset, AssetType, GovernanceState


# ------------------------------------------------------------ descoberta e governança
def test_existing_assets_are_discovered_automatically(cp):
    ids = {a.asset_id for a in cp.catalog.list_assets()}
    assert {"silver.payment_finance", "silver.crm_customer", "customer-360", "revenue", "risk",
            "churn-scores"} <= ids


def test_no_dataset_is_governed_without_owner(cp):
    for a in cp.catalog.list_assets():
        if not a.data_owner:
            assert a.state is GovernanceState.UNOWNED
    unowned = [a for a in cp.catalog.list_assets() if a.asset_type is AssetType.REFERENCE]
    assert unowned and all(a.state is GovernanceState.UNOWNED for a in unowned)


def test_missing_steward_or_classification_are_pending(cp):
    pending = {p["asset_id"]: p for p in cp.catalog.pending()}
    assert pending["silver.web_event"]["missing"] == ["data_steward", "classification"]
    assert pending["risk"]["missing"] == ["data_steward"]
    assert "silver.payment_finance" not in pending      # owner + steward + classificação declarados


def test_asset_has_required_metadata_fields(cp):
    a = cp.catalog.get("silver.payment_finance")
    assert a.asset_id and a.name and a.domain == "payments" and a.asset_type is AssetType.TABLE
    assert a.data_owner and a.data_steward and a.technical_owner and a.classification
    assert a.location and a.columns and a.quality_sla["min_rows"] and a.retention_policy
    assert a.last_updated and a.state is GovernanceState.GOVERNED
    p = cp.catalog.get("risk")
    assert p.upstream and p.access_policy["masking"] == ["fiscal_discrepancy"]
    assert "risk" in cp.catalog.get("customer-360").consumers


def test_search_and_filter(cp):
    assert "revenue" in [a.asset_id for a in cp.catalog.search("receita")]
    assert [a.asset_id for a in cp.catalog.search("settled_at")] == ["silver.payment_finance"]
    conf = {a.asset_id for a in cp.catalog.filter(classification="confidential")}
    assert {"silver.payment_finance", "revenue", "risk"} <= conf
    assert all(a.state is GovernanceState.PENDING for a in cp.catalog.filter(state="PENDING"))
    assert [a.asset_id for a in cp.catalog.filter(domain="payments")] == ["silver.payment_finance"]


def test_validation_issues(cp):
    issues = {i.code for i in cp.catalog.validate(Asset("Bad Id", "x"))}
    assert {"INVALID_ID", "NO_OWNER", "NO_STEWARD", "NO_CLASSIFICATION"} <= issues
    prod = Asset("p", "p", asset_type=AssetType.DATA_PRODUCT, data_owner="t")
    assert "NO_FRESHNESS_SLA" in {i.code for i in cp.catalog.validate(prod)}


def test_coverage_counts(cp):
    c = cp.catalog.coverage()
    assert c["total"] >= 16 and c["governed"] < c["total"] and c["pct_governed"] is not None


# ------------------------------------------------------------ escrita, autorização e auditoria
def _product(owner="finance-data@argus"):
    return Asset("payments_demo", "payments_demo", asset_type=AssetType.DATA_PRODUCT, data_owner=owner,
                 domain="payments", quality_sla={"freshness": "24h"}, columns=(("id", "string"),))


def test_register_requires_owner_and_authorization(cp, who):
    with pytest.raises(CatalogError, match="NO_OWNER"):
        cp.catalog.register_asset(who("carla.steward"), Asset("sem_owner", "x"))
    with pytest.raises(CatalogError, match="NOT_ALLOWED"):
        cp.catalog.register_asset(who("ana.analista"), _product())
    with pytest.raises(CatalogError, match="NOT_ALLOWED"):
        cp.catalog.register_asset(who("rui.sales"), _product())          # dono de outro domínio
    created = cp.catalog.register_asset(who("carla.steward"), _product())
    assert created.state is GovernanceState.PENDING
    assert cp.catalog.get("payments_demo")
    with pytest.raises(CatalogError, match="já registrado"):
        cp.catalog.register_asset(who("carla.steward"), _product())


def test_update_changes_state_and_is_audited(cp, who):
    cp.catalog.register_asset(who("carla.steward"), _product())
    cp.catalog.update_asset(who("carla.steward"), "payments_demo", data_steward="carla.steward")
    updated = cp.catalog.update_asset(who("carla.steward"), "payments_demo", classification="confidential")
    assert updated.state is GovernanceState.GOVERNED
    ev = cp.audit.events(action="catalog.updated")[-1]
    assert ev.detail["state_before"] == "PENDING" and ev.detail["state_after"] == "GOVERNED"
    with pytest.raises(CatalogError, match="não atualizáveis"):
        cp.catalog.update_asset(who("carla.steward"), "payments_demo", name="outro")
    with pytest.raises(CatalogError, match="NOT_ALLOWED"):
        cp.catalog.update_asset(who("ana.analista"), "payments_demo", description="x")


def test_agent_cannot_update_catalog(cp, who):
    cp.catalog.register_asset(who("carla.steward"), _product())
    agent = cp.auth.issue_agent("agente.copiloto", "diego.owner")
    with pytest.raises(CatalogError, match="NOT_ALLOWED"):
        cp.catalog.update_asset(agent, "payments_demo", description="agente reescrevendo")


# ------------------------------------------------------------ provedores
def test_unavailable_provider_is_not_an_empty_catalog(cp):
    unity = UnityCatalogProvider(env={})
    assert not unity.status().available and "DATABRICKS_HOST" in unity.status().reason
    with pytest.raises(ProviderUnavailable):
        unity.list_assets()
    om = OpenMetadataProvider(env={})
    with pytest.raises(ProviderUnavailable):
        om.list_assets()
    cp.catalog.provider = unity
    with pytest.raises(ProviderUnavailable):               # o serviço propaga, nunca devolve []
        cp.catalog.list_assets()
    assert cp.catalog.lookup("x") is None                  # leitura tolerante interna não quebra o RBAC


def test_unity_requires_credentials_even_with_host():
    st = UnityCatalogProvider(env={"DATABRICKS_HOST": "https://x"}).status()
    assert not st.available and "credencial" in st.reason


def _tbl(cat, schema, name, owner="svc", props=None):
    return NS(full_name=f"{cat}.{schema}.{name}", name=name, comment=f"c {name}", owner=owner,
              properties=props or {}, updated_at=1_700_000_000_000,
              columns=[NS(name="id", type_text="string"), NS(name="v", type_text="double")])


class _FakeUC:
    """Cliente falso do SDK: iteradores que só entregam tudo se consumidos até o fim (paginação)."""

    def __init__(self, deny_schema=None):
        self.deny_schema = deny_schema
        self.catalogs = NS(list=lambda: iter([NS(name="main"), NS(name="other")]))
        self.schemas = NS(list=lambda catalog_name: iter(
            [NS(name="bronze"), NS(name="information_schema"), NS(name="gold")]))
        self.consumed = []

        def tables(catalog_name, schema_name):
            if schema_name == self.deny_schema:
                raise PermissionError("sem USE SCHEMA")
            self.consumed.append((catalog_name, schema_name))
            return iter([_tbl(catalog_name, schema_name, f"t{i}",
                              props={"data_owner": "team", "classification": "internal"} if i == 0 else None)
                         for i in range(150)])      # >100: exige iteração completa

        self.tables = NS(list=tables)


def test_unity_provider_maps_and_consumes_all_pages():
    fake = _FakeUC()
    assets = UnityCatalogProvider(client=fake).list_assets()
    assert len(assets) == 2 * 2 * 150                      # 2 catálogos x (bronze+gold) x 150
    assert all(schema != "information_schema" for _, schema in fake.consumed)
    first = next(a for a in assets if a.asset_id == "main.gold.t0")
    assert first.data_owner == "team" and first.classification.value == "internal"
    assert first.technical_owner == "svc" and first.columns == (("id", "string"), ("v", "double"))
    assert first.last_updated.endswith("Z") and first.source == "unity_catalog"
    assert next(a for a in assets if a.asset_id == "main.gold.t1").state is GovernanceState.UNOWNED


def test_unity_permission_errors_become_warnings_not_silent_gaps():
    uc = UnityCatalogProvider(catalog="main", client=_FakeUC(deny_schema="gold"))
    assets = uc.list_assets()
    assert all(".gold." not in a.asset_id for a in assets) and len(assets) == 150
    assert any("main.gold" in w for w in uc.last_warnings)


def test_unity_catalog_listing_failure_is_unavailable_not_empty():
    client = _FakeUC()
    client.catalogs = NS(list=lambda: (_ for _ in ()).throw(RuntimeError("401")))
    with pytest.raises(ProviderUnavailable):
        UnityCatalogProvider(client=client).list_assets()


def test_openmetadata_paginates_and_maps():
    pages = {None: {"data": [{"fullyQualifiedName": "svc.db.s.a", "name": "a", "owners": [{"name": "team-a"}],
                              "tags": [{"tagFQN": "Classification.Confidential"}], "domain": {"name": "payments"},
                              "columns": [{"name": "id", "dataType": "STRING"}]}],
                    "paging": {"after": "c1"}},
             "c1": {"data": [{"fullyQualifiedName": "svc.db.s.b", "name": "b"}], "paging": {}}}
    seen = []

    def http(url, headers):
        seen.append((url, headers))
        return pages["c1" if "after=c1" in url else None]

    om = OpenMetadataProvider(http_get=http, env={"OPENMETADATA_HOST": "http://om:8585", "OPENMETADATA_TOKEN": "t"})
    assets = om.list_assets()
    assert [a.asset_id for a in assets] == ["svc.db.s.a", "svc.db.s.b"]
    assert assets[0].data_owner == "team-a" and assets[0].classification.value == "confidential"
    assert assets[0].domain == "payments" and len(seen) == 2
    assert seen[0][1]["Authorization"] == "Bearer t"


def test_local_provider_is_default_and_offline(cp):
    assert isinstance(cp.catalog.provider, LocalCatalogProvider) and cp.catalog.provider.status().available


def test_mcp_catalog_resource_reports_unconfigured_not_empty_success(monkeypatch):
    from mcp.resources import catalog as mcp_catalog
    monkeypatch.delenv("DATABRICKS_HOST", raising=False)
    out = mcp_catalog.get_unity_catalog_structure()
    assert out["status"] == "NOT_CONFIGURED" and out["schemas"] == {} and out["catalog"] == "customer_intelligence"
