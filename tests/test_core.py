"""Tests for the deterministic core: spec parsing and code generation.

These run without any LLM key — the agentic nodes are thin wrappers over
these layers, so this is where correctness lives.
"""

import json

import pytest

from app.codegen.generator import (
    build_bundle,
    render_server,
    sanitize_identifier,
    validate_server_code,
)
from app.core.spec_parser import load_document, looks_like_openapi, parse_openapi
from app.models.schemas import AuthType, MCPTool, ParamLocation

PETSTORE_MINI = {
    "openapi": "3.0.0",
    "info": {"title": "Mini Petstore", "version": "1.0.0"},
    "servers": [{"url": "https://petstore.example.com/v1"}],
    "components": {
        "securitySchemes": {"key": {"type": "apiKey", "in": "header", "name": "X-API-Key"}},
        "schemas": {
            "Pet": {
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string", "description": "Pet name"},
                    "tag": {"type": "string"},
                },
            }
        },
    },
    "paths": {
        "/pets": {
            "get": {
                "operationId": "listPets",
                "summary": "List all pets",
                "parameters": [
                    {"name": "limit", "in": "query", "schema": {"type": "integer"}, "description": "Max items"}
                ],
            },
            "post": {
                "operationId": "createPet",
                "summary": "Create a pet",
                "requestBody": {
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Pet"}}}
                },
            },
        },
        "/pets/{petId}": {
            "get": {
                "operationId": "getPet",
                "summary": "Get one pet",
                "parameters": [{"name": "petId", "in": "path", "required": True, "schema": {"type": "string"}}],
            }
        },
    },
}


def test_load_document_json_and_yaml():
    assert load_document(json.dumps(PETSTORE_MINI))["info"]["title"] == "Mini Petstore"
    assert load_document("openapi: 3.0.0\ninfo:\n  title: Y\n  version: '1'")["openapi"] == "3.0.0"
    assert load_document("just some prose about an API") is None


def test_parse_openapi_endpoints_and_auth():
    api = parse_openapi(PETSTORE_MINI)
    assert api.title == "Mini Petstore"
    assert api.base_url == "https://petstore.example.com/v1"
    assert api.auth_type == AuthType.API_KEY_HEADER
    assert api.auth_detail == "X-API-Key"
    assert len(api.endpoints) == 3

    get_pet = next(e for e in api.endpoints if e.path == "/pets/{petId}")
    assert get_pet.params[0].location == ParamLocation.PATH
    assert get_pet.params[0].required is True

    create = next(e for e in api.endpoints if e.operation_id == "createPet")
    body_names = {p.name for p in create.params if p.location == ParamLocation.BODY}
    assert body_names == {"name", "tag"}
    assert next(p for p in create.params if p.name == "name").required is True


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("listPets", "listpets"),
        ("get /pets/{id}", "get_pets_id"),
        ("class", "class_"),
        ("3rd-party", "p_3rd_party"),
        ("", "param"),
    ],
)
def test_sanitize_identifier(raw, expected):
    assert sanitize_identifier(raw) == expected


def _tools_from(api):
    return [
        MCPTool(
            tool_name=e.operation_id or f"{e.method}_{e.path}",
            description=e.summary or e.path,
            endpoint=e,
        )
        for e in api.endpoints
    ]


def test_render_and_validate_server():
    api = parse_openapi(PETSTORE_MINI)
    code = render_server(api, _tools_from(api), "mini_petstore_mcp")

    assert "def listpets(" in code
    assert "def createpet(" in code
    assert 'os.getenv("API_AUTH_TOKEN"' in code
    assert "X-API-Key" in code

    ok, log = validate_server_code(code)
    assert ok, f"Generated server failed validation:\n{log}\n---\n{code}"


def test_bundle_contains_everything_needed():
    api = parse_openapi(PETSTORE_MINI)
    code = render_server(api, _tools_from(api), "mini_petstore_mcp")
    bundle = build_bundle(api, "mini_petstore_mcp", code, "stdio")
    assert set(bundle) == {"server.py", "requirements.txt", ".env.example", "README.md", "Dockerfile"}
    assert "API_AUTH_TOKEN" in bundle[".env.example"]  # auth detected → token slot present


def test_swagger2_base_url():
    doc = {
        "swagger": "2.0",
        "info": {"title": "Old", "version": "1"},
        "host": "api.old.com",
        "basePath": "/v2",
        "schemes": ["https"],
        "paths": {"/things": {"get": {"summary": "List things"}}},
    }
    assert looks_like_openapi(doc)
    api = parse_openapi(doc)
    assert api.base_url == "https://api.old.com/v2"
    assert api.endpoints[0].method == "GET"
