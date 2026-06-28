"""Code generation and validation.

The LLM never writes Python directly — it produces *structured decisions*
(MCPTool models) and this module renders them through a vetted Jinja2
template. That keeps generated servers syntactically boring and reliable.
"""

from __future__ import annotations

import datetime as dt
import keyword
import py_compile
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from app.core.logging import get_logger
from app.models.schemas import AuthType, MCPTool, ParamLocation, ParsedAPI

logger = get_logger(__name__)

_TEMPLATE_DIR = Path(__file__).parent / "templates"

_PY_TYPES = {
    "string": "str",
    "integer": "int",
    "number": "float",
    "boolean": "bool",
    "array": "list",
    "object": "dict",
}


def sanitize_identifier(name: str) -> str:
    """Make any string a safe Python identifier."""
    name = re.sub(r"[^0-9a-zA-Z_]", "_", name.strip())
    name = re.sub(r"_+", "_", name).strip("_").lower()
    if not name:
        name = "param"
    if name[0].isdigit():
        name = f"p_{name}"
    if keyword.iskeyword(name):
        name = f"{name}_"
    return name


@dataclass
class _RenderParam:
    name: str          # original API name
    py_name: str       # safe python identifier
    py_type: str
    required: bool
    description: str
    default_literal: str = "None"


@dataclass
class _RenderTool:
    fn_name: str
    method: str
    path: str
    docstring: str
    signature: str = ""
    path_params: list[_RenderParam] = field(default_factory=list)
    query_params: list[_RenderParam] = field(default_factory=list)
    body_params: list[_RenderParam] = field(default_factory=list)


def _build_render_tool(tool: MCPTool, used_names: set[str]) -> _RenderTool:
    fn_name = sanitize_identifier(tool.tool_name)
    base = fn_name
    i = 2
    while fn_name in used_names:
        fn_name = f"{base}_{i}"
        i += 1
    used_names.add(fn_name)

    rt = _RenderTool(
        fn_name=fn_name,
        method=tool.endpoint.method,
        path=tool.endpoint.path,
        docstring=_make_docstring(tool),
    )

    used_param_names: set[str] = set()
    sig_required: list[str] = []
    sig_optional: list[str] = []

    for p in tool.endpoint.params:
        if p.location == ParamLocation.HEADER:
            continue  # headers are auth territory; handled centrally
        py_name = sanitize_identifier(p.name)
        base_p = py_name
        j = 2
        while py_name in used_param_names:
            py_name = f"{base_p}_{j}"
            j += 1
        used_param_names.add(py_name)

        rp = _RenderParam(
            name=p.name,
            py_name=py_name,
            py_type=_PY_TYPES.get(p.type, "str"),
            required=p.required or p.location == ParamLocation.PATH,
            description=p.description,
        )
        if rp.required:
            sig_required.append(f"{rp.py_name}: {rp.py_type}")
        else:
            sig_optional.append(f"{rp.py_name}: Optional[{rp.py_type}] = None")

        bucket = {
            ParamLocation.PATH: rt.path_params,
            ParamLocation.QUERY: rt.query_params,
            ParamLocation.BODY: rt.body_params,
        }[p.location]
        bucket.append(rp)

    rt.signature = ", ".join(sig_required + sig_optional)
    return rt


def _make_docstring(tool: MCPTool) -> str:
    lines = [tool.description.strip() or tool.endpoint.summary or f"{tool.endpoint.method} {tool.endpoint.path}"]
    documented = [p for p in tool.endpoint.params if p.location != ParamLocation.HEADER and p.description]
    if documented:
        lines.append("")
        lines.append("Args:")
        for p in documented[:15]:
            req = "required" if p.required else "optional"
            lines.append(f"    {sanitize_identifier(p.name)}: ({req}) {p.description[:160]}")
    text = "\n    ".join(lines)
    return text.replace('"""', "'''")


def render_server(
    api: ParsedAPI,
    tools: list[MCPTool],
    server_name: str,
    default_transport: str = "stdio",
) -> str:
    env = Environment(
        loader=FileSystemLoader(_TEMPLATE_DIR),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
    )
    used: set[str] = set()
    render_tools = [_build_render_tool(t, used) for t in tools if t.include]

    template = env.get_template("mcp_server.py.j2")
    return template.render(
        server_name=server_name,
        api_title=api.title,
        api_version=api.version,
        base_url=api.base_url,
        auth_type=api.auth_type.value,
        auth_detail=api.auth_detail,
        generated_at=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        tools=render_tools,
        default_transport=default_transport,
    )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def validate_server_code(code: str) -> tuple[bool, str]:
    """Two-stage validation: byte-compile, then import in a subprocess.

    A subprocess import (with a guard env var) catches issues py_compile
    can't see — bad decorators, duplicate tool names, template glitches —
    without executing the server loop.
    """
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "server.py"
        path.write_text(code, encoding="utf-8")

        try:
            py_compile.compile(str(path), doraise=True)
        except py_compile.PyCompileError as exc:
            return False, f"Syntax error: {exc}"

        probe = (
            "import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('generated_server', r'{path}')\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "print('IMPORT_OK')\n"
        )
        try:
            result = subprocess.run(
                [sys.executable, "-c", probe],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            return False, "Import validation timed out."

        if "IMPORT_OK" in result.stdout:
            return True, "Compiled and imported cleanly."
        return False, f"Import failed:\n{result.stderr[-3000:]}"


# ---------------------------------------------------------------------------
# Bundle assembly
# ---------------------------------------------------------------------------

def build_bundle(api: ParsedAPI, server_name: str, server_code: str, transport: str) -> dict[str, str]:
    """All files a user needs to run the generated server anywhere."""
    needs_token = api.auth_type != AuthType.NONE
    env_lines = [f"API_BASE_URL={api.base_url or 'https://your-api.example.com'}"]
    if needs_token:
        env_lines.append("API_AUTH_TOKEN=put-your-token-here")
    env_lines.append("# MCP_TRANSPORT=http   # uncomment for HTTP hosting")

    readme = f"""# {server_name}

MCP server for **{api.title}**, generated by API2MCP.

## Run locally (stdio — Claude Desktop, IDEs)

```bash
pip install -r requirements.txt
cp .env.example .env   # fill in your API token if required
python server.py
```

Claude Desktop config (`claude_desktop_config.json`):

```json
{{
  "mcpServers": {{
    "{server_name}": {{
      "command": "python",
      "args": ["/absolute/path/to/server.py"],
      "env": {{ "API_AUTH_TOKEN": "..." }}
    }}
  }}
}}
```

## Run as HTTP (remote / cloud)

```bash
MCP_TRANSPORT=http python server.py   # serves on :8080
```

Or with Docker:

```bash
docker build -t {server_name} .
docker run -p 8080:8080 -e MCP_TRANSPORT=http -e API_AUTH_TOKEN=... {server_name}
```

Auth type detected: `{api.auth_type.value}`. The token is read from the
`API_AUTH_TOKEN` environment variable — never hardcode it.
"""

    dockerfile = """FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py .
ENV MCP_TRANSPORT=http PORT=8080
EXPOSE 8080
CMD ["python", "server.py"]
"""

    return {
        "server.py": server_code,
        "requirements.txt": "mcp>=1.2.0\nhttpx>=0.27\n",
        ".env.example": "\n".join(env_lines) + "\n",
        "README.md": readme,
        "Dockerfile": dockerfile,
    }
