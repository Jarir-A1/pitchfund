"""One decorator per endpoint: who may call it, its transaction, its parameters and its
response model.

    bp = PFBlueprint("campaigns", __name__, tag="campaigns")

    @bp.post("/campaigns/<campaign_id>/transition", response_model=TransitionResult,
             roles=LECTURER, summary="Move the campaign to its next lifecycle state")
    async def transition_campaign(s: Scope, path: CampaignPath, body: TransitionRequest) -> TransitionResult:
        ...

What the decorator does for every request, in this order (the same order as before, so the
same request gets the same answer):
  1. `roles` - None: anyone; (): any signed-in user; ("lecturer",): lecturers only.
     Not signed in -> 401, wrong role -> 403 (app/web/scope.py).
  2. With `transaction=True` (the default) one database transaction is opened for the whole
     request and passed as `s: Scope`; it commits before the response is sent. Views that
     call a language model use `transaction=False` and receive `user: CurrentUser` instead,
     opening short transactions themselves (SPEC 3: never hold one across a model call).
  3. The parameters named `path`, `query`, `body` (JSON) and `form` (multipart) are
     validated against the pydantic models in their annotations; every problem is reported
     at once as 422 VALIDATION_ERROR (app/web/errors.py).
  4. The view's return value is serialized with `response_model` (only its fields, by
     alias, in field order) with `status_code`. A view may also return a Flask Response
     (file downloads, cookies).

flask-openapi3 reads the same annotations and models to write the OpenAPI document, so the
documentation always matches what is validated.
"""

from __future__ import annotations

import functools
import inspect
import json
import re
from collections.abc import Callable
from typing import Any, get_type_hints

from flask import Response, request
from flask_openapi3 import APIBlueprint, Tag
from flask_openapi3.utils import parse_rule
from pydantic import BaseModel, TypeAdapter, ValidationError
from werkzeug.datastructures import FileStorage

from app.web.errors import RequestValidationFailed
from app.web.scope import Roles, request_scope, signed_in_user

# Who may call an endpoint (the `roles` argument).
PUBLIC: Roles = None
SIGNED_IN: Roles = ()
LECTURER: Roles = ("lecturer",)
STUDENT: Roles = ("student",)
ADMIN: Roles = ("admin",)
PARTICIPANT: Roles = ("student", "investor")
ROOM: Roles = ("lecturer", "student")
MEMBER: Roles = ("lecturer", "student", "investor")

_ADAPTERS: dict[Any, TypeAdapter[Any]] = {}


def _adapter(model: Any) -> TypeAdapter[Any]:
    if model not in _ADAPTERS:
        _ADAPTERS[model] = TypeAdapter(model)
    return _ADAPTERS[model]


# --------------------------------------------------------------------------- parameters
def _check(model: type[BaseModel], data: Any, location: str, errors: list[dict[str, Any]]) -> BaseModel | None:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        errors.extend({"loc": (location, *e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors())
        return None


def _field_key(name: str, field: Any) -> str:
    return field.alias or name


def _is_list(field: Any) -> bool:
    return "list" in str(field.annotation)


def _query_data(model: type[BaseModel]) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for name, field in model.model_fields.items():
        key = _field_key(name, field)
        if key in request.args:
            data[key] = request.args.getlist(key) if _is_list(field) else request.args.get(key)
    return data


def _form_data(model: type[BaseModel]) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for name, field in model.model_fields.items():
        key = _field_key(name, field)
        is_file = inspect.isclass(field.annotation) and issubclass(field.annotation, FileStorage)
        source = request.files if is_file else request.form
        if key in source:
            data[key] = source.get(key)
    return data


def _json_body(errors: list[dict[str, Any]], *, optional: bool) -> tuple[bool, Any]:
    """(present, value) of the JSON body. A missing or null body is "missing"."""
    raw = request.get_data(cache=True)
    if not raw.strip():
        if not optional:
            errors.append({"loc": ("body",), "msg": "Field required", "type": "missing"})
        return False, None
    try:
        value = json.loads(raw)
    except ValueError as exc:
        position = getattr(exc, "pos", 0)
        errors.append({"loc": ("body", position), "msg": "JSON decode error", "type": "json_invalid"})
        return False, None
    if value is None:
        if not optional:
            errors.append({"loc": ("body",), "msg": "Field required", "type": "missing"})
        return False, None
    return True, value


def _parameters(view: _ViewSpec, path_kwargs: dict[str, Any]) -> dict[str, Any]:
    """Validate path, query and body/form (in that order, like before) and collect every error."""
    errors: list[dict[str, Any]] = []
    values: dict[str, Any] = {}
    if view.path is not None:
        values["path"] = _check(view.path, path_kwargs, "path", errors)
    if view.query is not None:
        values["query"] = _check(view.query, _query_data(view.query), "query", errors)
    if view.form is not None:
        values["form"] = _check(view.form, _form_data(view.form), "body", errors)
    if view.body is not None:
        present, data = _json_body(errors, optional=view.body_optional)
        values["body"] = _check(view.body, data, "body", errors) if present else None
    if errors:
        raise RequestValidationFailed(errors)
    return values


# --------------------------------------------------------------------------- responses
def respond(result: Any, response_model: Any, status_code: int) -> Response:
    if isinstance(result, Response):
        return result
    if response_model is not None:
        payload = _adapter(response_model).dump_json(
            result if isinstance(result, response_model) else response_model.model_validate(result), by_alias=True
        )
    elif isinstance(result, BaseModel):
        payload = result.model_dump_json(by_alias=True).encode()
    else:
        payload = json.dumps(result, ensure_ascii=False, default=str, separators=(",", ":")).encode()
    return Response(payload, status=status_code, mimetype="application/json")


# --------------------------------------------------------------------------- the decorator
class _ViewSpec:
    def __init__(self, func: Callable[..., Any], *, body_optional: bool) -> None:
        hints = get_type_hints(func)
        self.path = hints.get("path")
        self.query = hints.get("query")
        self.body = hints.get("body")
        self.form = hints.get("form")
        self.body_optional = body_optional
        params = inspect.signature(func).parameters
        self.wants_scope = "s" in params
        self.wants_user = "user" in params


def _make_view(
    func: Callable[..., Any], *, roles: Roles, transaction: bool, response_model: Any, status_code: int, body_optional: bool
) -> Callable[..., Any]:
    spec = _ViewSpec(func, body_optional=body_optional)
    if spec.wants_scope and not transaction:
        raise TypeError(f"{func.__name__}: a view without a transaction cannot take `s`")
    if spec.wants_user and roles is None:
        raise TypeError(f"{func.__name__}: `user` needs roles (the view must require a sign-in)")

    @functools.wraps(func)
    async def view(**path_kwargs: Any) -> Response:
        if transaction:
            async with request_scope(roles) as s:
                kwargs = _parameters(spec, path_kwargs)
                if spec.wants_scope:
                    kwargs["s"] = s
                result = await func(**kwargs)
                response = respond(result, response_model, status_code)
            return response
        user = await signed_in_user(roles) if roles is not None else None
        kwargs = _parameters(spec, path_kwargs)
        if spec.wants_user:
            kwargs["user"] = user
        return respond(await func(**kwargs), response_model, status_code)

    # flask-openapi3 must not validate again (it would answer in its own error format).
    view.__delay_validate_request__ = True  # type: ignore[attr-defined]
    return view


def operation_id(*, bp_name: str = "", name: str = "", path: str = "", method: str = "") -> str:
    """The OpenAPI operationId format the document has always used ("login_api_auth_login_post"),
    so tools generated from it keep their names."""
    uri = "/api" + re.sub(r"<(?:[^<:>]+:)?([^<>]+)>", lambda match: "{" + match.group(1) + "}", path)
    return re.sub(r"\W", "_", f"{name}{uri}") + f"_{method.lower()}"


class PFBlueprint(APIBlueprint):
    """APIBlueprint (flask-openapi3) whose get/post/put/patch/delete take the arguments
    described in the module docstring."""

    def __init__(self, name: str, import_name: str, *, tag: str) -> None:
        super().__init__(
            name, import_name, url_prefix="/api", abp_tags=[Tag(name=tag)], operation_id_callback=operation_id
        )

    def _endpoint(
        self,
        method: str,
        rule: str,
        *,
        summary: str,
        roles: Roles,
        response_model: Any = None,
        status_code: int = 200,
        transaction: bool = True,
        body_optional: bool = False,
        responses: dict[int, Any] | None = None,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            view = _make_view(
                func, roles=roles, transaction=transaction, response_model=response_model,
                status_code=status_code, body_optional=body_optional,
            )
            documented = responses or ({status_code: response_model} if response_model is not None else {})
            register = getattr(APIBlueprint, method.lower())
            register(self, rule, summary=summary, description=inspect.getdoc(func), responses=documented)(view)
            if body_optional:
                operation = getattr(self.paths[parse_rule(rule, url_prefix=self.url_prefix)], method.lower())
                operation.requestBody.required = False
            return func

        return decorator

    def get(self, rule: str, **options: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:  # type: ignore[override]
        return self._endpoint("GET", rule, **options)

    def post(self, rule: str, **options: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:  # type: ignore[override]
        return self._endpoint("POST", rule, **options)

    def put(self, rule: str, **options: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:  # type: ignore[override]
        return self._endpoint("PUT", rule, **options)

    def patch(self, rule: str, **options: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:  # type: ignore[override]
        return self._endpoint("PATCH", rule, **options)

    def delete(self, rule: str, **options: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:  # type: ignore[override]
        return self._endpoint("DELETE", rule, **options)
