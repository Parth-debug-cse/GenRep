"""
FastAPI app - the web interface for the GenRep report generator.

Routes browser requests to Celery, which drives the real GenRep
multi-agent engine. Also serves the frontend and generated PDFs.
"""

import time
import uuid
from pathlib import Path

from celery.result import AsyncResult
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import config
from openmanus_wrapper import wrapper
from tasks import generate_report

app = FastAPI(
    title="Report Generator (Powered by GenRep)",
    description="Multi-agent report generation using the GenRep engine",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class GenerateRequest(BaseModel):
    prompt: str


# job_id -> (task_id, created_at)
job_store: dict[str, tuple[str, float]] = {}

FRONTEND_PATH = Path(__file__).resolve().parent.parent / "frontend"


def _prune_jobs():
    now = time.time()
    stale = [k for k, (_, t) in job_store.items() if now - t > config.JOB_TTL]
    for k in stale:
        job_store.pop(k, None)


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
        "openmanus": wrapper.get_status(),
        "config": {
            "temp_dir": str(config.TEMP_DIR),
            "redis_url": config.REDIS_URL,
            "openmanus_path": str(config.OPENMANUS_PATH),
        },
    }


@app.post("/generate")
async def generate(request: GenerateRequest):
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
        status = {"status": "skipped (SKIP_OPENMANUS_CHECK=true)"}

    task = generate_report.delay(request.prompt, job_id)
    job_store[job_id] = (task.id, time.time())

    return {
        "job_id": job_id,
        "task_id": task.id,
        "message": "Report generation started using the GenRep multi-agent system",
        "status_url": f"/status/{job_id}",
        "openmanus_status": status,
    }


@app.get("/status/{job_id}")
async def get_status(job_id: str):
    """Get task status."""
    entry = job_store.get(job_id)
    if not entry:
        return JSONResponse(status_code=404, content={"error": "Job not found"})

    task_id, _ = entry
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
            "message": "Report complete! Download your PDF.",
            "download_url": result.get("download_url", ""),
            "result": result.get("result", ""),
        }

    # Running state - read progress from the task meta
    info = task_result.info or {}
    return {
        "status": task_result.state.lower(),
        "progress": info.get("progress", 0),
        "message": info.get("message", "Processing..."),
    }


@app.get("/download/{job_id}")
async def download(job_id: str):
    """Download the generated report PDF."""
    entry = job_store.get(job_id)
    if not entry:
        return JSONResponse(status_code=404, content={"error": "Job not found"})

    task_id, _ = entry
    task_result = AsyncResult(task_id)
    if task_result.state != "SUCCESS":
        return JSONResponse(
            status_code=404, content={"error": "Report not ready yet"}
        )

    pdf_path = config.TEMP_DIR / f"report_{job_id}.pdf"
    if pdf_path.exists():
        return FileResponse(
            pdf_path,
            media_type="application/pdf",
            filename=f"report_{job_id}.pdf",
        )

    return JSONResponse(status_code=404, content={"error": "PDF file not found"})


@app.get("/openmanus-status")
async def openmanus_status():
    """Get detailed GenRep status."""
    return wrapper.get_status()


# Serve any static assets (css/js) next to index.html
_static_dir = FRONTEND_PATH
if _static_dir.exists():
    app.mount("/assets", StaticFiles(directory=_static_dir), name="assets")