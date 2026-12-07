"""`make gen-client`: write the API's OpenAPI schema as JSON (T1.13).

Builds the routes without settings or connections, so it runs anywhere.
Run: `uv run python -m app.openapi_export <output.json>` (from backend/).
"""

import json
import sys
from pathlib import Path

from fastapi import FastAPI

from app.main import add_routes


def schema() -> dict[str, object]:
    app = FastAPI(title="Healthcare Credentials Management System")
    add_routes(app)
    return app.openapi()


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(json.dumps(schema(), indent=2) + "\n", encoding="utf-8")
