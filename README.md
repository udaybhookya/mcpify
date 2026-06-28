# API → MCP

Turn **any API** into a ready-to-run **MCP server** — agentically.

Paste an OpenAPI/Swagger spec URL, raw JSON/YAML, or even plain-text API docs.
A LangGraph agent parses it, curates an agent-friendly tool surface, renders a
validated FastMCP server, and hands you a complete bundle (server, Dockerfile,
README, env template) you can run locally with Claude Desktop or deploy to
AWS/Azure.

## How it works

```
            ┌─────────┐
            │ ingest  │  fetch URL / accept pasted text
            └────┬────┘
            ┌────▼────┐      not OpenAPI       ┌─────────────┐
            │  parse  ├───────────────────────►│ llm_extract │  LLM reads prose docs
            └────┬────┘  deterministic         └──────┬──────┘  → structured endpoints
                 │ OpenAPI 2/3                        │
            ┌────▼────┐◄──────────────────────────────┘
            │ curate  │  LLM designs the tool surface: names,
            └────┬────┘  agent-facing descriptions, selection
            ┌────▼─────┐
            │ generate │  Jinja2 template renders the server ◄──┐
            └────┬─────┘  (the LLM never writes raw code)       │
            ┌────▼─────┐                                        │
            │ validate │  compile + subprocess import ── fail ──┤ repair
            └────┬─────┘                              (bounded retries)
                 ▼ pass
          downloadable bundle
```

## Design decisions (the "good practices" bit)

| Decision | Why |
|---|---|
| **Deterministic-first** | OpenAPI specs are parsed by code, not the LLM. The agent only handles what's genuinely ambiguous: unstructured docs, naming, curation. Cheaper, faster, reproducible. |
| **LLM decides, templates write** | The model returns structured Pydantic decisions (`with_structured_output`); a vetted Jinja2 template renders all Python. No hallucinated syntax in generated servers. |
| **Bounded retries** | Validation failures loop back at most `MAX_GENERATION_RETRIES` times, then fail honestly. No infinite retry loops. |
| **Real validation** | Generated code is byte-compiled *and* imported in a subprocess before you ever see it. |
| **Secrets are runtime-only** | Generated servers read `API_AUTH_TOKEN` from the environment. The generator never sees or stores your API credentials. |
| **Provider-agnostic LLM** | `LLM_PROVIDER` = anthropic / openai / azure_openai via `init_chat_model`. Swap with two env vars. |
| **Typed everywhere** | One set of Pydantic models shared by the parser, the agent state, the codegen, and the REST API. |

## Quickstart (local)

```bash
git clone <repo> && cd api2mcp
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # add your ANTHROPIC_API_KEY (or OpenAI / Azure)

uvicorn app.main:app --reload
# → open http://localhost:8000
```

Try it with the public Petstore spec:
`https://petstore3.swagger.io/api/v3/openapi.json`

Or with Docker:

```bash
docker compose up --build
```

## Using a generated server

Every run produces a self-contained bundle:

```
server.py          # the MCP server (FastMCP, stdio + HTTP transports)
requirements.txt
.env.example       # API_BASE_URL, API_AUTH_TOKEN slots
README.md          # run instructions incl. Claude Desktop config
Dockerfile         # HTTP transport on :8080 for cloud hosting
```

Local (Claude Desktop / any stdio MCP client): `python server.py`
Remote: `MCP_TRANSPORT=http python server.py` → clients connect to `/mcp`.

## Cloud hosting

- **AWS** — App Runner (fastest) or ECS Fargate (production): [`deploy/aws/README.md`](deploy/aws/README.md)
- **Azure** — Container Apps with scale-to-zero, one-shot script included: [`deploy/azure/README.md`](deploy/azure/README.md)

Both guides cover hosting this generator app *and* the generated MCP servers
themselves, with LLM/API keys kept in Secrets Manager / Container Apps secrets.

## Project layout

```
app/
├── main.py                 # FastAPI: /api/generate, bundle zip download, UI
├── core/
│   ├── config.py           # pydantic-settings, all env-driven
│   ├── logging.py
│   └── spec_parser.py      # deterministic OpenAPI 2/3 → normalized models
├── agents/
│   ├── state.py            # typed LangGraph state
│   ├── prompts.py          # versioned prompts, reviewable in one place
│   ├── nodes.py            # ingest/parse/llm_extract/curate/generate/validate/repair
│   └── graph.py            # graph wiring + conditional edges
├── codegen/
│   ├── templates/mcp_server.py.j2
│   └── generator.py        # render, sanitize, validate, bundle
├── models/schemas.py       # single source of truth for all types
└── static/index.html       # zero-build UI with live pipeline rail
tests/                      # LLM-free tests of the deterministic core
deploy/aws, deploy/azure
```

## Tests

```bash
python -m pytest tests/ -v   # 10 tests, no API key required
```

## Roadmap ideas

- Per-tool enable/disable toggles in the UI before download
- GraphQL and gRPC ingestion
- A "test drive" panel that calls a generated tool against the live API
- LLM-as-evaluator scoring of tool descriptions (rubric: clarity, when-to-use, param coverage)
- OAuth2 flows (client credentials) in generated servers
