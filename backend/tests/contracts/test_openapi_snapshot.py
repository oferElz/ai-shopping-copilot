"""The committed `backend/openapi.json` must match the app. The frontend types are generated
from that file, so a change here is an API change."""

import json

from app.config import Settings
from app.export_openapi import OPENAPI_PATH, render_openapi
from app.main import create_app
from app.wiring import build_fake_container


def test_openapi_snapshot() -> None:
    settings = Settings(_env_file=None)
    schema = create_app(build_fake_container(settings)).openapi()
    committed = json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))
    assert json.loads(render_openapi(schema)) == committed, (
        "openapi.json is out of date: run `uv run python -m app.export_openapi`, "
        "then `npm run gen:types` in frontend/"
    )


def test_every_error_response_uses_error_response_model() -> None:
    committed = json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))
    for path, item in committed["paths"].items():
        for method, operation in item.items():
            for code, response in operation["responses"].items():
                if code.startswith("2"):
                    continue
                ref = response["content"]["application/json"]["schema"]["$ref"]
                assert ref == "#/components/schemas/ErrorResponse", (method, path, code)


def test_declared_endpoints() -> None:
    committed = json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))
    declared = {
        (method.upper(), path): sorted(op["responses"])
        for path, item in committed["paths"].items()
        for method, op in item.items()
    }
    assert declared == {
        ("POST", "/api/chats"): ["201", "503", "507"],
        ("GET", "/api/chats"): ["200", "503"],
        ("GET", "/api/chats/{chat_id}"): ["200", "404", "503"],
        ("POST", "/api/chats/{chat_id}/messages"): ["200", "404", "422", "429", "503", "507"],
    }
