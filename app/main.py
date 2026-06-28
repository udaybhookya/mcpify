"""API2MCP web application.

Endpoints:
    GET  /                      → the UI
    POST /api/generate          → run the pipeline, return result + run_id
    GET  /api/runs/{id}/zip     → download the generated bundle
    GET  /healthz               → liveness probe for cloud platforms
"""

from __future__ import annotations

import io
import uuid
import zipfile
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.agents.graph import pipeline
from app.codegen.generator import build_bundle
from app.core.config import get_settings
from app.core.logging import get_logger, setup_logging
from app.models.schemas import GenerationRequest, GenerationResult

setup_logging()
logger = get_logger(__name__)
settings = get_settings()

app = FastAPI(title="API2MCP", version="1.0.0")

_STATIC = Path(__file__).parent / "static"
_OUTPUT = Path(settings.output_dir)
_OUTPUT.mkdir(exist_ok=True)


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.post("/api/generate", response_model=GenerationResult)
def generate(req: GenerationRequest) -> GenerationResult:
    if not req.spec_url and not (req.spec_text or "").strip():
        raise HTTPException(422, "Provide a spec URL or paste a spec / API docs.")

    state = pipeline.invoke({"request": req, "warnings": [], "attempts": 0})

    if state.get("parse_error"):
        raise HTTPException(400, state["parse_error"])

    api = state["api"]
    bundle = build_bundle(api, state["server_name"], state["server_code"], req.transport)

    run_id = uuid.uuid4().hex[:12]
    run_dir = _OUTPUT / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    for fname, content in bundle.items():
        (run_dir / fname).write_text(content, encoding="utf-8")
    logger.info("Run %s written to %s", run_id, run_dir)

    return GenerationResult(
        run_id=run_id,
        server_name=state["server_name"],
        api=api,
        tools=state["tools"],
        server_code=state["server_code"],
        files=bundle,
        validation_passed=state.get("validation_passed", False),
        validation_log=state.get("validation_log", ""),
        attempts=state.get("attempts", 1),
        warnings=state.get("warnings", []),
    )


@app.get("/api/runs/{run_id}/zip")
def download_zip(run_id: str) -> StreamingResponse:
    run_dir = _OUTPUT / run_id
    if not run_dir.is_dir() or ".." in run_id or "/" in run_id:
        raise HTTPException(404, "Run not found.")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in run_dir.iterdir():
            zf.write(f, arcname=f.name)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{run_id}-mcp-server.zip"'},
    )


@app.get("/")
def index() -> FileResponse:
    return FileResponse(_STATIC / "index.html")


app.mount("/static", StaticFiles(directory=_STATIC), name="static")
