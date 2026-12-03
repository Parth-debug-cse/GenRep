"""
FastAPI app - the web interface for the GenRep report generator.

Routes browser requests to Celery, which drives the real GenRep
multi-agent engine. Also serves the frontend and generated PDFs.
"""

import time
import uuid
from pathlib import Path
from typing import Literal

from celery.result import AsyncResult
from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from auth import authenticate, login, register, revoke
from config import config
from document_library import (
    MAX_UPLOAD_BYTES,
    add_document,
    delete_document,
    list_documents,
)
from openmanus_wrapper import wrapper
from tasks import generate_report

app = FastAPI(
    title="GenRep: College Teaching and Research",
    description="Generate source-grounded reports and teaching materials.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class GenerateRequest(BaseModel):
    prompt: str
    output_format: Literal["pdf", "pptx"] = "pdf"
    use_library: bool = True
    audience: Literal[
        "Introductory undergraduate students",
        "Advanced undergraduate students",
        "Graduate students",
        "Mixed college audience",
    ] = "Introductory undergraduate students"
    duration_minutes: int = Field(default=50, ge=10, le=180)


# job_id -> (task_id, created_at, owner_id)
job_store: dict[str, tuple[str, float, str]] = {}

FRONTEND_PATH = Path(__file__).resolve().parent.parent / "frontend"


def _prune_jobs():
    now = time.time()
    stale = [k for k, (_, t, _) in job_store.items() if now - t > config.JOB_TTL]
    for k in stale:
        job_store.pop(k, None)


def _current_user(authorization: str | None = Header(default=None)) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Sign in to access this resource.")
    user = authenticate(authorization[7:].strip())
    if user is None:
        raise HTTPException(status_code=401, detail="Your session is invalid or expired.")
    return user


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=1, max_length=1024)


# ---------------------------------------------------------------- routes
@app.get("/")
async def root():
    """Serve the main page."""
    index_path = FRONTEND_PATH / "index.html"
    if index_path.exists():
        return FileResponse(index_path)
    return HTMLResponse(
        "<h1>Report Generator</h1><p>Frontend not built. Run "
        "`uvicorn main:app --reload` from the backend folder.</p>"
    )


@app.get("/health")
async def health():
    """Health check."""
    return {
        "status": "ok",
        "engine": wrapper.get_status(),
        "config": {
            "temp_dir": str(config.TEMP_DIR),
            "redis_url": config.REDIS_URL,
        },
    }


@app.post("/auth/register")
async def register_account(credentials: Credentials):
    """Create an account for an isolated local document library."""
    try:
        return register(credentials.username, credentials.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/auth/login")
async def login_account(credentials: Credentials):
    """Authenticate an account and issue a bearer token."""
    session = login(credentials.username, credentials.password)
    if session is None:
        raise HTTPException(status_code=401, detail="Incorrect username or password.")
    return session


@app.post("/auth/logout")
async def logout_account(
    authorization: str | None = Header(default=None),
    _user: dict = Depends(_current_user),
):
    revoke(authorization[7:].strip())
    return {"logged_out": True}


@app.post("/generate")
async def generate(request: GenerateRequest, user: dict = Depends(_current_user)):
    """Start report generation using the GenRep multi-agent system."""
    _prune_jobs()

    if not request.prompt or len(request.prompt.strip()) < 10:
        return JSONResponse(
            status_code=400,
            content={"error": "Prompt must be at least 10 characters"},
        )

    job_id = str(uuid.uuid4())

    if not config.SKIP_OPENMANUS_CHECK:
        status = wrapper.get_status()
        if status["status"] != "ready":
            return JSONResponse(
                status_code=503,
                content={"error": f"GenRep not ready: {status['message']}"},
            )
    else:
        status = {"status": "skipped (SKIP_ENGINE_CHECK=true)"}

    task = generate_report.delay(
        request.prompt,
        job_id,
        request.output_format,
        request.use_library,
        request.audience,
        request.duration_minutes,
        user["id"],
    )
    job_store[job_id] = (task.id, time.time(), user["id"])

    return {
        "job_id": job_id,
        "task_id": task.id,
        "message": (
            f"{request.output_format.upper()} generation started using "
            "the GenRep multi-agent system"
        ),
        "status_url": f"/status/{job_id}",
        "engine_status": status,
    }


@app.get("/status/{job_id}")
async def get_status(job_id: str, user: dict = Depends(_current_user)):
    """Get task status."""
    entry = job_store.get(job_id)
    if not entry:
        return JSONResponse(status_code=404, content={"error": "Job not found"})

    task_id, _, owner_id = entry
    if owner_id != user["id"]:
        return JSONResponse(status_code=404, content={"error": "Job not found"})
    task_result = AsyncResult(task_id)

    if task_result.state == "PENDING":
        return {
            "status": "pending",
            "progress": 0,
            "message": "Waiting for GenRep to start...",
        }
    if task_result.state == "FAILURE":
        info = task_result.info
        if isinstance(info, dict):
            err = str(info.get("error") or task_result.result or "Unknown error")
        else:
            err = str(info) or str(task_result.result) or "Unknown error"
        return {
            "status": "failed",
            "progress": 0,
            "message": f"Error: {err}",
            "error": err,
        }
    if task_result.state == "SUCCESS":
        result = task_result.result or {}
        return {
            "status": "complete",
            "progress": 100,
            "message": (
                "Presentation complete! Download your PowerPoint."
                if result.get("output_format") == "pptx"
                else "Report complete! Download your PDF."
            ),
            "download_url": result.get("download_url", ""),
            "result": result.get("result", ""),
            "output_format": result.get("output_format", "pdf"),
        }

    # Running state - read progress from the task meta
    info = task_result.info or {}
    return {
        "status": task_result.state.lower(),
        "progress": info.get("progress", 0),
        "message": info.get("message", "Processing..."),
    }


@app.get("/download/{job_id}")
async def download(job_id: str, user: dict = Depends(_current_user)):
    """Download the generated PDF report or PowerPoint presentation."""
    entry = job_store.get(job_id)
    if not entry:
        return JSONResponse(status_code=404, content={"error": "Job not found"})

    task_id, _, owner_id = entry
    if owner_id != user["id"]:
        return JSONResponse(status_code=404, content={"error": "Job not found"})
    task_result = AsyncResult(task_id)
    if task_result.state != "SUCCESS":
        return JSONResponse(
            status_code=404, content={"error": "Generated file not ready yet"}
        )

    result = task_result.result or {}
    output_format = result.get("output_format", "pdf")
    if output_format == "pptx":
        suffix = "pptx"
        media_type = (
            "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        )
        label = "presentation"
    else:
        suffix = "pdf"
        media_type = "application/pdf"
        label = "report"
    output_path = config.TEMP_DIR / f"report_{job_id}.{suffix}"
    if output_path.exists():
        return FileResponse(
            output_path,
            media_type=media_type,
            filename=f"genrep_{label}_{job_id}.{suffix}",
        )

    return JSONResponse(status_code=404, content={"error": "Generated file not found"})


@app.get("/documents")
async def get_documents(user: dict = Depends(_current_user)):
    """List documents in this local GenRep instance's concepts library."""
    return {"documents": list_documents(user["id"])}


@app.post("/documents")
async def upload_document(
    file: UploadFile = File(...), user: dict = Depends(_current_user)
):
    """Add a text, Markdown, PDF, or DOCX document to the concepts library."""
    filename = file.filename or ""
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413, detail="Documents must be 15 MB or smaller."
        )
    try:
        document = add_document(filename, data, user["id"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"document": document}


@app.delete("/documents/{document_id}")
async def remove_document(document_id: str, user: dict = Depends(_current_user)):
    """Remove a document and its indexed chunks."""
    if not delete_document(document_id, user["id"]):
        raise HTTPException(status_code=404, detail="Document not found.")
    return {"deleted": True}


@app.get("/engine-status")
async def engine_status():
    """Get detailed GenRep status."""
    return wrapper.get_status()


# Serve any static assets (css/js) next to index.html
_static_dir = FRONTEND_PATH
if _static_dir.exists():
    app.mount("/assets", StaticFiles(directory=_static_dir), name="assets")