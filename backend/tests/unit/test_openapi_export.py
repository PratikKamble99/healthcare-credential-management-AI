"""The frontend's checked-in OpenAPI schema matches the API (T1.13): run `make gen-client`
after changing a route or schema."""

import json

from app.core.config import REPO_ROOT
from app.main import create_app
from app.openapi_export import schema
from tests.conftest import make_settings


def test_export_has_the_same_routes_as_the_app() -> None:
    assert schema()["paths"] == create_app(make_settings()).openapi()["paths"]


def test_frontend_schema_is_up_to_date() -> None:
    checked_in = REPO_ROOT / "frontend" / "src" / "api" / "openapi.json"

    assert json.loads(checked_in.read_text(encoding="utf-8")) == schema(), "run `make gen-client`"
