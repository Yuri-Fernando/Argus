"""As 7 páginas de governança renderizam sem exceção (Streamlit AppTest) e mostram N/A sem estado."""
from pathlib import Path

import pytest

st_testing = pytest.importorskip("streamlit.testing.v1")
pytest.importorskip("duckdb")   # dashboard/app.py importa snowflake.local_runner

APP = Path(__file__).resolve().parents[2] / "dashboard" / "app.py"
PAGES = ["7. Governance Overview", "8. Data Catalog", "9. Access Governance", "10. Quality & Incidents",
         "11. Lineage & Impact", "12. FinOps", "13. AI Governance"]


@pytest.mark.parametrize("page", PAGES)
def test_governance_page_renders(page):
    at = st_testing.AppTest.from_file(str(APP), default_timeout=120)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    at.sidebar.radio[0].set_value(page).run()
    assert not at.exception, (page, [e.value for e in at.exception])
    assert at.title and at.title[0].value
