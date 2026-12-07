import httpx
import pytest

from agentos.core.config import Config
from agentos.core.router import Router


@pytest.fixture
def cfg(tmp_path):
    c = Config.model_validate({
        "roles": {
            "fast": {"model": "m-fast", "num_ctx": 1000, "temperature": 0.2, "timeout_s": 5},
            "heavy": {"model": "m-heavy", "num_ctx": 1000, "think": True, "timeout_s": 5},
            "embed": {"model": "m-embed", "num_ctx": 512},
        },
        "cloud": {"enabled": True, "api_key_env": "TEST_CLOUD_KEY", "model": "cloud-m"},
        "projects": {"sensitive_terms": ["Project-Phoenix"]},
    })
    c.root = tmp_path
    return c


def make_router(cfg, handler):
    """Роутер поверх поддельного сервера: реальные модели не нужны."""
    return Router(cfg, client=httpx.Client(transport=httpx.MockTransport(handler)))
