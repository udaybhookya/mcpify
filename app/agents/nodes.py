"""LangGraph nodes.

Design choices worth noting:
- Deterministic-first: OpenAPI specs never touch the LLM for parsing.
- Structured output everywhere: the LLM returns Pydantic models via
  `with_structured_output`, not free text — no regex post-processing.
- Bounded retries: validation failures loop back at most
  `max_generation_retries` times, then surface the error honestly.
"""

from __future__ import annotations

import re

from langchain.chat_models import init_chat_model
from pydantic import BaseModel, Field

from app.agents import prompts
from app.agents.state import PipelineState
from app.codegen.generator import render_server, sanitize_identifier, validate_server_code
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.spec_parser import (
    SpecError,
    fetch_spec,
    load_document,
    looks_like_openapi,
    parse_openapi,
)
from app.models.schemas import MCPTool, ParsedAPI

logger = get_logger(__name__)


def _llm():
    s = get_settings()
    api_key_kwargs: dict = {}
    if s.llm_provider == "google_genai" and s.google_api_key:
        api_key_kwargs["google_api_key"] = s.google_api_key
    elif s.llm_provider == "anthropic" and s.anthropic_api_key:
        api_key_kwargs["anthropic_api_key"] = s.anthropic_api_key
    elif s.llm_provider in ("openai", "azure_openai") and s.openai_api_key:
        api_key_kwargs["openai_api_key"] = s.openai_api_key
    return init_chat_model(
        s.llm_model,
        model_provider=s.llm_provider,
        temperature=s.llm_temperature,
        max_tokens=s.llm_max_tokens,
        **api_key_kwargs,
    )


# ---------------------------------------------------------------------------
# Node: ingest
# ---------------------------------------------------------------------------

def ingest(state: PipelineState) -> PipelineState:
    req = state["request"]
    warnings = state.get("warnings", [])
    if req.spec_url:
        logger.info("Fetching spec from %s", req.spec_url)
        try:
            raw = fetch_spec(req.spec_url)
        except SpecError as exc:
            return {"raw_text": "", "parse_error": str(exc), "warnings": warnings}
    else:
        raw = req.spec_text or ""
    if not raw.strip():
        return {"raw_text": "", "parse_error": "No spec URL or text provided.", "warnings": warnings}
    return {"raw_text": raw, "warnings": warnings}


# ---------------------------------------------------------------------------
# Node: parse (deterministic path)
# ---------------------------------------------------------------------------

def parse(state: PipelineState) -> PipelineState:
    if state.get("parse_error"):
        return {}
    doc = load_document(state["raw_text"])
    if doc and looks_like_openapi(doc):
        try:
            api = parse_openapi(doc)
            return {"api": api}
        except SpecError as exc:
            logger.warning("OpenAPI parse failed, falling back to LLM: %s", exc)
    # Not OpenAPI — leave api unset; router sends us to llm_extract.
    return {"api": None}


def route_after_parse(state: PipelineState) -> str:
    if state.get("parse_error"):
        return "fail"
    return "curate" if state.get("api") else "llm_extract"


# ---------------------------------------------------------------------------
# Node: llm_extract (agentic fallback for unstructured docs)
# ---------------------------------------------------------------------------

def llm_extract(state: PipelineState) -> PipelineState:
    logger.info("Extracting API structure from unstructured docs via LLM")
    llm = _llm().with_structured_output(ParsedAPI)
    docs = state["raw_text"][:60_000]  # keep the context bounded
    api: ParsedAPI = llm.invoke(
        [
            ("system", prompts.EXTRACT_SYSTEM),
            ("user", prompts.EXTRACT_USER.format(docs=docs)),
        ]
    )
    api.source = "llm_extracted"
    warnings = state.get("warnings", [])
    if not api.endpoints:
        return {
            "api": None,
            "parse_error": "Could not find any HTTP endpoints in the provided text.",
            "warnings": warnings,
        }
    warnings.append(
        "Endpoints were extracted from unstructured docs by an LLM — review paths and params before production use."
    )
    return {"api": api, "warnings": warnings}


def route_after_extract(state: PipelineState) -> str:
    return "fail" if state.get("parse_error") else "curate"


# ---------------------------------------------------------------------------
# Node: curate (agentic tool design)
# ---------------------------------------------------------------------------

class _Curation(BaseModel):
    index: int = Field(description="Index of the endpoint being curated")
    tool_name: str
    description: str
    include: bool = True
    note: str = ""


class _CurationList(BaseModel):
    decisions: list[_Curation]


def curate(state: PipelineState) -> PipelineState:
    req = state["request"]
    api = state["api"]
    assert api is not None

    if req.base_url_override:
        api.base_url = req.base_url_override.rstrip("/")

    rows = []
    for i, ep in enumerate(api.endpoints):
        pnames = ", ".join(f"{p.name}({p.location.value})" for p in ep.params[:10])
        rows.append(f"{i} | {ep.method} | {ep.path} | {ep.summary[:80]} | {pnames}")

    llm = _llm().with_structured_output(_CurationList)
    result: _CurationList = llm.invoke(
        [
            ("system", prompts.CURATE_SYSTEM),
            (
                "user",
                prompts.CURATE_USER.format(
                    title=api.title,
                    version=api.version,
                    base_url=api.base_url or "(unknown)",
                    auth_type=api.auth_type.value,
                    max_tools=req.max_tools,
                    endpoint_table="\n".join(rows),
                ),
            ),
        ]
    )

    by_index = {d.index: d for d in result.decisions}
    tools: list[MCPTool] = []
    kept = 0
    for i, ep in enumerate(api.endpoints):
        d = by_index.get(i)
        if d is None:
            # LLM skipped one — fail safe by including it with a derived name.
            d = _Curation(index=i, tool_name=_fallback_name(ep.method, ep.path), description=ep.summary or ep.path)
        include = d.include and kept < req.max_tools
        if include:
            kept += 1
        tools.append(
            MCPTool(
                tool_name=sanitize_identifier(d.tool_name),
                description=d.description.strip() or ep.summary or f"{ep.method} {ep.path}",
                endpoint=ep,
                include=include,
                curation_note=d.note,
            )
        )
    logger.info("Curated %d tools (%d included)", len(tools), kept)
    return {"tools": tools}


def _fallback_name(method: str, path: str) -> str:
    verb = {"GET": "get", "POST": "create", "PUT": "update", "PATCH": "update", "DELETE": "delete"}.get(method, "call")
    noun = re.sub(r"\{[^}]*\}", "", path).strip("/").replace("/", "_") or "root"
    return f"{verb}_{noun}"


# ---------------------------------------------------------------------------
# Node: generate
# ---------------------------------------------------------------------------

def generate(state: PipelineState) -> PipelineState:
    req = state["request"]
    api = state["api"]
    assert api is not None
    server_name = sanitize_identifier(
        req.server_name or f"{api.title}_mcp"
    ) or "generated_mcp"
    code = render_server(api, state["tools"], server_name, default_transport=req.transport)
    return {
        "server_name": server_name,
        "server_code": code,
        "attempts": state.get("attempts", 0) + 1,
    }


# ---------------------------------------------------------------------------
# Node: validate (+ bounded retry routing)
# ---------------------------------------------------------------------------

def validate(state: PipelineState) -> PipelineState:
    ok, log = validate_server_code(state["server_code"])
    logger.info("Validation attempt %d: %s", state.get("attempts", 1), "passed" if ok else "failed")
    return {"validation_passed": ok, "validation_log": log}


def route_after_validate(state: PipelineState) -> str:
    if state.get("validation_passed"):
        return "done"
    if state.get("attempts", 1) <= get_settings().max_generation_retries:
        # On retry we drop the lowest-value optional params, which removes the
        # most common class of template-edge-case failures.
        return "repair"
    return "done"  # surface the failure honestly instead of looping forever


def repair(state: PipelineState) -> PipelineState:
    """Simplify the tool surface before regenerating.

    Deterministic repair: strip optional non-query params from tools. This is
    intentionally not an LLM call — the failure log rarely needs creativity,
    it needs a smaller surface area.
    """
    tools = state["tools"]
    for t in tools:
        t.endpoint.params = [p for p in t.endpoint.params if p.required or p.location.value == "path"]
    warnings = state.get("warnings", [])
    warnings.append("Validation failed once; regenerated with a simplified parameter surface.")
    return {"tools": tools, "warnings": warnings}
