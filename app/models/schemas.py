"""Domain models for API2MCP.

Everything flowing through the pipeline — parsed endpoints, curated tools,
generation results — is typed here. The LangGraph state, the code generator
and the REST API all share these models so there is exactly one source of truth.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class AuthType(str, Enum):
    NONE = "none"
    API_KEY_HEADER = "api_key_header"
    API_KEY_QUERY = "api_key_query"
    BEARER = "bearer"
    BASIC = "basic"


class ParamLocation(str, Enum):
    PATH = "path"
    QUERY = "query"
    HEADER = "header"
    BODY = "body"


class EndpointParam(BaseModel):
    """A single parameter of an API endpoint."""

    name: str
    location: ParamLocation
    required: bool = False
    type: str = "string"  # JSON-schema-ish primitive: string|integer|number|boolean|array|object
    description: str = ""
    enum: Optional[list[Any]] = None
    default: Optional[Any] = None


class Endpoint(BaseModel):
    """A normalized API endpoint, independent of where it was parsed from."""

    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
    path: str
    operation_id: Optional[str] = None
    summary: str = ""
    description: str = ""
    params: list[EndpointParam] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class ParsedAPI(BaseModel):
    """Result of parsing a spec or docs: the raw material for tool curation."""

    title: str = "Untitled API"
    version: str = ""
    base_url: str = ""
    description: str = ""
    auth_type: AuthType = AuthType.NONE
    auth_detail: str = ""  # e.g. header name for api keys
    endpoints: list[Endpoint] = Field(default_factory=list)
    source: Literal["openapi", "llm_extracted"] = "openapi"


class MCPTool(BaseModel):
    """A curated MCP tool definition mapped onto one endpoint."""

    tool_name: str = Field(description="snake_case name an agent will call")
    description: str = Field(description="Agent-facing description: what it does, when to use it")
    endpoint: Endpoint
    include: bool = True
    curation_note: str = ""  # why the agent kept/renamed/dropped it


class GenerationRequest(BaseModel):
    """What the UI sends to kick off a run."""

    spec_url: Optional[str] = None
    spec_text: Optional[str] = None  # raw OpenAPI JSON/YAML or free-text docs
    base_url_override: Optional[str] = None
    server_name: Optional[str] = None
    transport: Literal["stdio", "http"] = "stdio"
    max_tools: int = Field(default=40, ge=1, le=200)


class GenerationResult(BaseModel):
    """Final pipeline output handed back to the UI."""

    run_id: str
    server_name: str
    api: ParsedAPI
    tools: list[MCPTool]
    server_code: str
    files: dict[str, str]  # filename -> content of the generated bundle
    validation_passed: bool
    validation_log: str = ""
    attempts: int = 1
    warnings: list[str] = Field(default_factory=list)
