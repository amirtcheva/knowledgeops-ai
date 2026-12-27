import pytest

import api


@pytest.fixture(autouse=True)
def reset_process_local_rate_limits():
    """Keep process-local limiter state isolated between independent test cases."""
    api.rate_limiter.reset()
    yield
    api.rate_limiter.reset()
