import pytest

from governance.control_plane.access.rbac import ResourceRef
from governance.control_plane.app import ControlPlane
from governance.control_plane.clock import FixedClock


@pytest.fixture
def clock():
    return FixedClock("2026-11-04T09:00:00Z")


@pytest.fixture
def cp(clock):
    plane = ControlPlane(":memory:", clock=clock, signing_key=b"test-signing-key-000000000000000",
                         deterministic_ids=True)
    yield plane
    plane.close()


@pytest.fixture
def who(cp):
    """Emite contexto autenticado (assinado no servidor) por id de identidade."""
    return cp.auth.issue


@pytest.fixture
def resource(cp):
    return lambda asset_id: ResourceRef.from_asset(cp.catalog.get(asset_id))
