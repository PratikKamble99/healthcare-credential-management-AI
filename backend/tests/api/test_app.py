from collections.abc import Callable
from typing import Annotated

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from app.core.config import Settings, SettingsError, get_settings
from app.main import create_app


def test_health_is_public_and_says_ok(settings: Settings) -> None:
    client = TestClient(create_app(settings))

    response = client.get("/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_routes_receive_the_settings_the_app_was_built_with(settings: Settings) -> None:
    app = create_app(settings)

    @app.get("/probe")
    async def probe(injected: Annotated[Settings, Depends(get_settings)]) -> dict[str, bool]:
        return {"same": injected is settings}

    assert TestClient(app).get("/probe").json() == {"same": True}


def test_bad_configuration_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setattr(Settings, "model_config", {**Settings.model_config, "env_file": None})

    with pytest.raises(SettingsError, match="DATABASE_URL"):
        create_app()


def test_get_settings_fails_loudly_when_app_was_not_built_by_create_app(
    settings: Settings, capture_logs: Callable[[], Callable[[], list[dict[str, object]]]]
) -> None:
    app = create_app(settings)
    read_logs = capture_logs()
    del app.state.settings

    @app.get("/probe")
    async def probe(injected: Annotated[Settings, Depends(get_settings)]) -> None:
        return None

    response = TestClient(app).get("/probe")

    assert response.status_code == 500
    [error] = [line for line in read_logs() if line["event"] == "request.unhandled_error"]
    assert "create_app" in str(error["exception"])  # the logged traceback explains the cause
