"""/api/openapi.json and /api/docs, served only when app.core.startup.api_docs_enabled()
says so (off in production unless API_DOCS_ENABLED=true): a full map of the API only helps
an attacker on a live server. The frontend's TypeScript types are generated from the JSON
document (`npm run gen:api` in frontend/)."""

from __future__ import annotations

import copy
import json
from typing import Any

from flask import Response
from flask_openapi3 import OpenAPI

from app.schemas.errors import ErrorResponse

SWAGGER_UI_VERSION = "5.17.14"
_SWAGGER_PAGE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>PitchFund API</title>
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@{version}/swagger-ui.css">
</head>
<body>
  <div id="swagger-ui"></div>
  <script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@{version}/swagger-ui-bundle.js"></script>
  <script>
    SwaggerUIBundle({{url: "/api/openapi.json", dom_id: "#swagger-ui", deepLinking: true}});
  </script>
</body>
</html>
"""
_ERROR_REF = {"$ref": f"#/components/schemas/{ErrorResponse.__name__}"}


def _tidy(node: Any) -> Any:
    """Write schemas the way the document always did, so the generated TypeScript types do
    not change: no `"default": null` (openapi-typescript would make such fields required)
    and uploaded files as `contentMediaType` (OpenAPI 3.1) instead of `format: binary`."""
    if isinstance(node, dict):
        if node.get("default", ...) is None:
            node.pop("default")
        if node.get("type") == "string" and node.get("format") == "binary":
            node.pop("format")
            node["contentMediaType"] = "application/octet-stream"
        for value in node.values():
            _tidy(value)
    elif isinstance(node, list):
        for value in node:
            _tidy(value)
    return node


def openapi_document(app: OpenAPI) -> dict[str, Any]:
    """flask-openapi3's document, tidied (see _tidy), written the way it always was:

    * a 422 answer only where something is validated (parameters or a body), described as
      what the API really sends: one ErrorResponse object;
    * an optional JSON body may also be `null` (the generated type is `Model | null`)."""
    spec = _tidy(copy.deepcopy(app.api_doc))
    for path_item in spec.get("paths", {}).values():
        for operation in path_item.values():
            responses = operation.get("responses", {})
            if "422" in responses:
                if not operation.get("parameters") and "requestBody" not in operation:
                    del responses["422"]
                else:
                    responses["422"] = {"description": "Validation Error", "content": {"application/json": {"schema": _ERROR_REF}}}
            body = operation.get("requestBody")
            if body is not None and body.get("required") is False and "application/json" in body.get("content", {}):
                media = body["content"]["application/json"]
                media["schema"] = {"anyOf": [media["schema"], {"type": "null"}], "title": "Body"}
    return spec


def install_docs(app: OpenAPI) -> None:
    def openapi_json() -> Response:
        return Response(json.dumps(openapi_document(app)), mimetype="application/json")

    def swagger_ui() -> Response:
        return Response(_SWAGGER_PAGE.format(version=SWAGGER_UI_VERSION), mimetype="text/html")

    app.add_url_rule("/api/openapi.json", "openapi_json", openapi_json, methods=["GET"])
    app.add_url_rule("/api/docs", "swagger_ui", swagger_ui, methods=["GET"])
