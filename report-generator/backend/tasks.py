"""
Celery tasks that invoke the REAL GenRep multi-agent system
and turn its output into a downloadable PDF report.
"""

from celery import Task

from celery_app import celery
from config import config
from document_library import format_grounded_prompt, retrieve
from openmanus_wrapper import wrapper
from pdf_generator import generate_report_pdf
from presentation_generator import generate_presentation


class ReportTask(Task):
    """Custom task with progress tracking."""

    def on_failure(self, exc, task_id, args, kwargs, einfo):  # noqa: ARG002
        print(f"[tasks] Task {task_id} FAILED: {exc}")

    def on_success(self, retval, task_id, args, kwargs):  # noqa: ARG002
        print(f"[tasks] Task {task_id} completed OK")


@celery.task(base=ReportTask, bind=True)
def generate_report(
    self,
    prompt,
    job_id,
    output_format="pdf",
    use_library=True,
    audience="Introductory undergraduate students",
    duration_minutes=50,
    owner_id=None,
):  # noqa: ANN001
    """
    Generate a report using the REAL GenRep multi-agent system.

    Pipeline:
      1. Verify GenRep is ready
      2. Retrieve relevant passages from the concepts library when requested
      3. Plan, research, and write with the GenRep agents
      4. Verify and aggregate the generated text
      5. Render a PDF report or PowerPoint presentation
      6. Expose the download URL
    """
    task_id = self.request.id

    def _progress(pct: int, message: str):
        self.update_state(
            state="RUNNING",
            meta={"progress": pct, "message": message},
        )

    # 1. Initialize
    _progress(0, "Initializing GenRep multi-agent system...")

    # 2. Check GenRep status
    status = wrapper.get_status()
    if status["status"] != "ready":
        msg = f"GenRep error: {status['message']}"
        _progress(0, msg)
        self.update_state(
            state="FAILED",
            meta={"progress": 0, "message": msg, "error": status["message"]},
        )
        raise RuntimeError(status["message"])

    # 3. Planning
    planning_message = (
        "Planning Agent: sequencing learning objectives and class activities..."
        if output_format == "pptx"
        else "Planning Agent: breaking your report into sections..."
    )
    _progress(5, planning_message)

    try:
        # 4. Retrieve user-library context before invoking the agent pipeline.
        sources = retrieve(prompt, owner_id) if use_library else []
        agent_prompt = format_grounded_prompt(prompt, sources)
        if sources:
            _progress(8, f"Retrieved {len(sources)} passages from your concepts library...")
        elif use_library:
            _progress(8, "No matching concepts found; continuing with the research prompt...")

        # 5. Execute - this triggers the real GenRep multi-agent pipeline.
        result = wrapper.run_report(
            agent_prompt,
            progress_cb=_progress,
            output_format=output_format,
            audience=audience,
            duration_minutes=duration_minutes,
        )

        # 6. Verify / aggregate
        review_message = (
            "Teaching Design Check: reviewing learning flow and evidence..."
            if output_format == "pptx"
            else "Verification Agent: quality-checking the report..."
        )
        _progress(85, review_message)

        report_text = result["text"] or result["summary"]
        suffix = "pptx" if output_format == "pptx" else "pdf"
        output_path = config.TEMP_DIR / f"report_{job_id}.{suffix}"
        if output_format == "pptx":
            _progress(90, "Creating PowerPoint presentation...")
            generate_presentation(
                report_text,
                output_path,
                images=result.get("files", []),
            )
        else:
            _progress(90, "Creating PDF with ReportLab...")
            generate_report_pdf(
                report_text,
                output_path,
                title=config.PDF_TITLE,
                images=result.get("files", []),
            )

        if not output_path.exists() or output_path.stat().st_size == 0:
            raise RuntimeError("Artifact generation produced an empty file")

        download_url = f"/download/{job_id}"
        artifact_label = "PowerPoint presentation" if output_format == "pptx" else "PDF report"

        # 7. Complete
        _progress(100, f"{artifact_label} complete! Download your file.")
        self.update_state(
            state="SUCCESS",
            meta={
                "progress": 100,
                "message": f"{artifact_label} complete! Download your file.",
                "result": report_text[:20000],
                "download_url": download_url,
                "output_format": output_format,
                "files": len(result.get("files", [])),
                "duration": result.get("duration"),
            },
        )
        return {
            "status": "complete",
            "result": report_text[:20000],
            "download_url": download_url,
            "output_format": output_format,
            "duration": result.get("duration"),
        }

    except Exception as e:  # noqa: BLE001
        msg = f"GenRep error: {e}"
        self.update_state(
            state="FAILED",
            meta={"progress": 0, "message": msg, "error": str(e)},
        )
        raise