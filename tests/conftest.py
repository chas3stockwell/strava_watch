import pytest

from strava_watch import api
from strava_watch.cache import ProjectionCache


@pytest.fixture(autouse=True)
def reset_api_state():
    api.reset_runtime(cache_backend=ProjectionCache())
    yield
    api.reset_runtime(cache_backend=ProjectionCache())
