"""Deterministic OpenAPI parsing.

Principle: never ask an LLM to do what a parser can do reliably. This module
turns OpenAPI 2 (Swagger) and OpenAPI 3.x documents into normalized
`ParsedAPI` models. The agentic layer only steps in for curation/naming, or
when the input is unstructured prose instead of a spec.
"""

from __future__ import annotations

import json
from typing import Any, Optional

import httpx
import yaml

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.schemas import (
    AuthType,
    Endpoint,
    EndpointParam,
    ParamLocation,
    ParsedAPI,
)

logger = get_logger(__name__)

_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}


class SpecError(Exception):
    """Raised when a spec can't be fetched or parsed as OpenAPI."""


# ---------------------------------------------------------------------------
# Fetching / loading
# ---------------------------------------------------------------------------

def fetch_spec(url: str) -> str:
    """Fetch raw spec text from a URL with size/time limits."""
    settings = get_settings()
    try:
        with httpx.Client(timeout=settings.request_timeout_seconds, follow_redirects=True) as client:
            resp = client.get(url)
            resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise SpecError(f"Could not fetch spec from {url}: {exc}") from exc

    if len(resp.content) > settings.max_spec_bytes:
        raise SpecError(f"Spec is larger than {settings.max_spec_bytes} bytes — refusing to parse.")
    return resp.text


def load_document(text: str) -> Optional[dict[str, Any]]:
    """Try to load text as JSON, then YAML. Returns None if neither works."""
    text = text.strip()
    if not text:
        return None
    try:
        doc = json.loads(text)
        return doc if isinstance(doc, dict) else None
    except json.JSONDecodeError:
        pass
    try:
        doc = yaml.safe_load(text)
        return doc if isinstance(doc, dict) else None
    except yaml.YAMLError:
        return None


def looks_like_openapi(doc: dict[str, Any]) -> bool:
    return "openapi" in doc or "swagger" in doc


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def parse_openapi(doc: dict[str, Any]) -> ParsedAPI:
    """Parse an OpenAPI 2/3 document into a ParsedAPI."""
    if not looks_like_openapi(doc):
        raise SpecError("Document does not look like an OpenAPI/Swagger spec.")

    info = doc.get("info", {}) or {}
    api = ParsedAPI(
        title=info.get("title", "Untitled API"),
        version=str(info.get("version", "")),
        description=(info.get("description") or "")[:2000],
        base_url=_extract_base_url(doc),
        source="openapi",
    )
    api.auth_type, api.auth_detail = _extract_auth(doc)

    components = doc.get("components", {}).get("schemas", {}) or doc.get("definitions", {}) or {}

    for path, path_item in (doc.get("paths") or {}).items():
        if not isinstance(path_item, dict):
            continue
        shared_params = path_item.get("parameters", []) or []
        for method, op in path_item.items():
            if method.lower() not in _HTTP_METHODS or not isinstance(op, dict):
                continue
            endpoint = _parse_operation(method.upper(), path, op, shared_params, components)
            api.endpoints.append(endpoint)

    logger.info("Parsed OpenAPI spec '%s': %d endpoints", api.title, len(api.endpoints))
    return api


def _extract_base_url(doc: dict[str, Any]) -> str:
    # OpenAPI 3
    servers = doc.get("servers") or []
    if servers and isinstance(servers[0], dict):
        return str(servers[0].get("url", "")).rstrip("/")
    # Swagger 2
    host = doc.get("host")
    if host:
        scheme = (doc.get("schemes") or ["https"])[0]
        base_path = doc.get("basePath", "")
        return f"{scheme}://{host}{base_path}".rstrip("/")
    return ""


def _extract_auth(doc: dict[str, Any]) -> tuple[AuthType, str]:
    schemes = (doc.get("components", {}) or {}).get("securitySchemes") or doc.get("securityDefinitions") or {}
    for _, scheme in schemes.items():
        if not isinstance(scheme, dict):
            continue
        stype = scheme.get("type", "")
        if stype == "apiKey":
            loc = scheme.get("in", "header")
            name = scheme.get("name", "X-API-Key")
            return (
                AuthType.API_KEY_HEADER if loc == "header" else AuthType.API_KEY_QUERY,
                name,
            )
        if stype == "http":
            if scheme.get("scheme") == "bearer":
                return AuthType.BEARER, "Authorization"
            if scheme.get("scheme") == "basic":
                return AuthType.BASIC, "Authorization"
        if stype == "oauth2":
            # Treat OAuth2 access tokens as bearer at request time.
            return AuthType.BEARER, "Authorization"
    return AuthType.NONE, ""


def _parse_operation(
    method: str,
    path: str,
    op: dict[str, Any],
    shared_params: list[dict[str, Any]],
    components: dict[str, Any],
) -> Endpoint:
    params: list[EndpointParam] = []

    for raw in list(shared_params) + (op.get("parameters") or []):
        if not isinstance(raw, dict):
            continue
        loc = raw.get("in", "query")
        if loc not in {"path", "query", "header"}:
            # Swagger 2 body params handled below
            if loc == "body":
                params.extend(_flatten_body_schema(raw.get("schema") or {}, components))
            continue
        schema = raw.get("schema") or raw  # OAS3 nests type in schema; Swagger 2 inlines it
        params.append(
            EndpointParam(
                name=raw.get("name", ""),
                location=ParamLocation(loc),
                required=bool(raw.get("required", loc == "path")),
                type=schema.get("type", "string") or "string",
                description=(raw.get("description") or "")[:500],
                enum=schema.get("enum"),
                default=schema.get("default"),
            )
        )

    # OpenAPI 3 requestBody
    body = op.get("requestBody") or {}
    content = body.get("content", {}) if isinstance(body, dict) else {}
    json_media = content.get("application/json") or next(iter(content.values()), {}) if content else {}
    if isinstance(json_media, dict) and json_media.get("schema"):
        params.extend(_flatten_body_schema(json_media["schema"], components))

    return Endpoint(
        method=method,  # type: ignore[arg-type]
        path=path,
        operation_id=op.get("operationId"),
        summary=(op.get("summary") or "")[:300],
        description=(op.get("description") or "")[:1000],
        params=params,
        tags=[str(t) for t in (op.get("tags") or [])],
    )


def _resolve_ref(schema: dict[str, Any], components: dict[str, Any]) -> dict[str, Any]:
    ref = schema.get("$ref", "")
    if ref:
        name = ref.split("/")[-1]
        return components.get(name, {}) or {}
    return schema


def _flatten_body_schema(
    schema: dict[str, Any],
    components: dict[str, Any],
    depth: int = 0,
) -> list[EndpointParam]:
    """Flatten a JSON body schema's top-level properties into body params.

    We deliberately stay shallow (top-level only): MCP tools work best with a
    flat, predictable parameter surface. Nested objects pass through as type
    'object' and the agent caller supplies them as dicts.
    """
    if depth > 1:
        return []
    schema = _resolve_ref(schema, components)
    props = schema.get("properties", {}) or {}
    required = set(schema.get("required", []) or [])
    out: list[EndpointParam] = []
    for name, prop in props.items():
        if not isinstance(prop, dict):
            continue
        prop = _resolve_ref(prop, components)
        out.append(
            EndpointParam(
                name=name,
                location=ParamLocation.BODY,
                required=name in required,
                type=prop.get("type", "object") or "object",
                description=(prop.get("description") or "")[:500],
                enum=prop.get("enum"),
                default=prop.get("default"),
            )
        )
    return out
