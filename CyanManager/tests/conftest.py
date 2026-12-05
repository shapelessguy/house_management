import pytest

from cyanmanager.build import build
from cyanmanager.platform.fake import create


@pytest.fixture
def cm(tmp_path):
    return build(create(tmp_path))


@pytest.fixture(autouse=True)
def no_network_services(monkeypatch):
    """Tests never open the API server's real port (a CyanManager may be running here)."""
    from cyanmanager.services.api_server import ApiServerService
    monkeypatch.setattr(ApiServerService, "default_enabled", False)
