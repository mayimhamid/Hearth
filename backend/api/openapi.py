"""Serves the API description as OpenAPI 3.0, which the bundled offline Swagger page needs."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

OPENAPI_VERSION = "3.0.3"


def to_openapi_30(node: Any) -> Any:
    """Rewrite the JSON Schema constructs that OpenAPI 3.0 expresses differently."""
    if isinstance(node, list):
        return [to_openapi_30(item) for item in node]
    if not isinstance(node, dict):
        return node
    result = {key: to_openapi_30(value) for key, value in node.items()}
    options = result.get("anyOf")
    if isinstance(options, list) and {"type": "null"} in options:
        remaining = [option for option in options if option != {"type": "null"}]
        del result["anyOf"]
        if len(remaining) == 1 and "$ref" not in remaining[0]:
            result = {**remaining[0], **result}
        else:  # Siblings of a $ref are ignored in 3.0, so references need a wrapper.
            result["allOf" if len(remaining) == 1 else "anyOf"] = remaining
        result["nullable"] = True
    if "const" in result:
        result["enum"] = [result.pop("const")]
    for exclusive, limit in (("exclusiveMinimum", "minimum"), ("exclusiveMaximum", "maximum")):
        if isinstance(result.get(exclusive), int | float) and not isinstance(result[exclusive], bool):
            result[limit] = result[exclusive]
            result[exclusive] = True
    return result


def use_openapi_30(app: FastAPI) -> None:
    original = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None or app.openapi_schema.get("openapi") != OPENAPI_VERSION:
            app.openapi_schema = {**to_openapi_30(original()), "openapi": OPENAPI_VERSION}
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]
