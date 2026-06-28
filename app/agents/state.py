"""Typed LangGraph state for the API→MCP pipeline."""

from __future__ import annotations

from typing import Optional, TypedDict

from app.models.schemas import GenerationRequest, MCPTool, ParsedAPI


class PipelineState(TypedDict, total=False):
    request: GenerationRequest

    # ingest
    raw_text: str

    # parse
    api: Optional[ParsedAPI]
    parse_error: str

    # enrich
    tools: list[MCPTool]

    # generate / validate
    server_name: str
    server_code: str
    validation_passed: bool
    validation_log: str
    attempts: int

    warnings: list[str]
