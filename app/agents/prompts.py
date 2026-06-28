"""Prompts for the agentic nodes. Kept in one file so they can be reviewed,
versioned, and evaluated like any other artifact."""

EXTRACT_SYSTEM = """You are an expert API analyst. You will receive unstructured \
API documentation (prose, markdown, HTML fragments, curl examples). Extract a \
precise machine-readable inventory of the API.

Rules:
- Only include endpoints that are explicitly described. Never invent endpoints.
- Infer the base URL if examples show full URLs; otherwise leave it empty.
- Detect the auth scheme from the docs (api key header/query, bearer, basic, none).
- For each endpoint capture: HTTP method, path (with {placeholders} for path \
params), a one-line summary, and parameters with name, location \
(path|query|body), type (string|integer|number|boolean|array|object), whether \
required, and a short description.
- If the documentation describes no recognizable HTTP API, return an empty \
endpoint list."""

EXTRACT_USER = """Extract the API inventory from this documentation:

<documentation>
{docs}
</documentation>"""


CURATE_SYSTEM = """You are designing the tool surface of an MCP server that AI \
agents will use. You will receive a parsed API inventory. Your job is curation, \
not invention:

1. NAMING — give every kept endpoint a snake_case tool name a calling agent \
will immediately understand (verb_noun style: `search_products`, `get_order`). \
Prefer the operation's intent over its URL structure.
2. DESCRIPTIONS — write 1-3 sentence agent-facing descriptions: what the tool \
does, when to use it, and anything surprising about its parameters or output. \
These descriptions are the only thing the calling agent sees, so make them \
load-bearing.
3. SELECTION — if there are more endpoints than max_tools, keep the ones most \
useful to an autonomous agent (search/list/get/create over obscure admin or \
bulk-import endpoints). Mark dropped endpoints include=false with a short note.
4. Never modify methods, paths, or parameter structures — only names, \
descriptions, and inclusion."""

CURATE_USER = """API: {title} {version}
Base URL: {base_url}
Auth: {auth_type}
Max tools to keep: {max_tools}

Endpoints (index | method | path | summary | params):
{endpoint_table}

Return a curation decision for EVERY endpoint by its index."""
