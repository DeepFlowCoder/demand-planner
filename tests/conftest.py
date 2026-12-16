import pytest

from demand_planner.data import generate
from demand_planner.data.simulate import Config


@pytest.fixture(scope="session")
def cfg():
    return Config()


@pytest.fixture(scope="session")
def areas():
    """The real trade areas with the provenance verified when they were read."""
    return generate.load_areas()


@pytest.fixture(scope="session")
def tables(cfg, areas):
    """The real chain on the real trade areas, generated once for the session."""
    return generate.build(cfg, areas[0])


@pytest.fixture(scope="session")
def live_chain(cfg, areas):
    """The history and the chain that continues it, generated once for the session."""
    from demand_planner.data.catalog import build_catalog
    from demand_planner.data.simulate import simulate_chain

    return simulate_chain(areas[0], build_catalog(cfg.seed), cfg)
