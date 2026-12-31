from dataclasses import replace
import pytest
from raahi.models import ScenarioSettings
from raahi.travel import validate_public_routing_settings

def test_offline_finale_blocks_external_routing(monkeypatch):
    monkeypatch.setenv("RAAHI_OFFLINE_DEMO","1")
    monkeypatch.setenv("RAAHI_PUBLIC_DEMO","0")
    settings=ScenarioSettings()
    validate_public_routing_settings(settings)
    with pytest.raises(ValueError,match="disabled in offline finale"):
        validate_public_routing_settings(replace(settings,routing_provider="osrm"))
    monkeypatch.setenv("RAAHI_OFFLINE_DEMO","0")
    validate_public_routing_settings(replace(settings,routing_provider="osrm"))
