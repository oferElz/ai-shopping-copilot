"""Write `backend/openapi.json` (sorted keys, stable output).

Run from `backend/`: `uv run python -m app.export_openapi`.
"""

import json
from pathlib import Path
from typing import Any

from app.config import BACKEND_DIR, Settings
from app.main import create_app
from app.wiring import build_fake_container

OPENAPI_PATH = BACKEND_DIR / "openapi.json"


def build_openapi() -> dict[str, Any]:
    # `.env` is not read: the schema must not depend on local settings.
    settings = Settings(_env_file=None)
    return create_app(build_fake_container(settings)).openapi()


def render_openapi(schema: dict[str, Any]) -> str:
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(path: Path = OPENAPI_PATH) -> None:
    path.write_text(render_openapi(build_openapi()), encoding="utf-8", newline="\n")
    print(f"Wrote {path}")


if __name__ == "__main__":
    main()
