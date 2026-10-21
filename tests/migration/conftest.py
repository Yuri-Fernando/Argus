import shutil

import pytest

from migration.teradata.contracts import DEFAULT_CONTRACT, load_contract
from migration.teradata.seed import generate


@pytest.fixture(scope="session")
def contract():
    return load_contract(DEFAULT_CONTRACT)


@pytest.fixture
def make_source(tmp_path, contract):
    def _make(scenario="clean", **kwargs):
        src = tmp_path / f"src_{scenario}"
        shutil.rmtree(src, ignore_errors=True)
        generate(src, contract, scenario=scenario, **kwargs)
        return src
    return _make
