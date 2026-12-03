"""Bridge the GenRep service to its configured agent engine."""

import asyncio
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

from config import config

try:
    import tomllib
except ImportError:
    try:
        import tomli as tomllib
    except ImportError:
        tomllib = None



REPORT_EXTENSIONS = {
    ".md",
    ".markdown",
    ".txt",
    ".html",
    ".htm",
    ".csv",
    ".json",
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
}


class OpenManusWrapper:
    """
    Adapter for the configured GenRep multi-agent engine.
    """

    def __init__(self):
        self.openmanus_path = config.OPENMANUS_PATH
        self.workspace_path = self.openmanus_path / "workspace"
        self._verify_openmanus()

    # ------------------------------------------------------------------
    # Verification
    # ------------------------------------------------------------------
    def _verify_openmanus(self) -> None:
        """Verify the agent engine is installed and configured."""
        if not self.openmanus_path.exists():
            raise Exception("The configured agent engine directory was not found.")

        # Check for the real agent module
        manus_py = self.openmanus_path / "app" / "agent" / "manus.py"
        if not manus_py.exists():
            raise Exception("The configured agent engine is missing its agent module.")

        # Check for config
        config_toml = self.openmanus_path / "config" / "config.toml"
        if not config_toml.exists():
            raise Exception(
                "config.toml not found. Please copy config.example.toml "
                "and add your API key."
            )

        # Check if API key is set
        try:
            if tomllib is not None:
                with open(config_toml, "rb") as f:
                    cfg = tomllib.load(f)
                llm = cfg.get("llm", {})
                api_key = llm.get("api_key", "")
                if not api_key or api_key in ("sk-...", "your_api_key_here"):
                    raise Exception(
                        "Provider API key is not configured in the engine settings file."
                    )
            else:
                raise Exception("TOML parser (tomllib/tomli) not available")
        except Exception as e:
            if isinstance(e, Exception) and "API key not set" in str(e):
                raise
            raise Exception(f"Config error: {e}")

        self.config_toml = config_toml
        print("[GenRepWrapper] Agent engine configuration verified")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def run_report(
        self,
        prompt: str,
        progress_cb: Optional[Callable[[int, str], None]] = None,
        output_format: str = "pdf",
        audience: str = "Undergraduate college students",
        duration_minutes: int = 50,
    ) -> Dict:
        """
        Run the agent engine with a deliverable-specific verification loop.

        Args:
            prompt: The user's report or presentation request.
            progress_cb: Optional callback(progress_pct, message).
            output_format: Requested artifact format ("pdf" or "pptx").
            audience: Intended learner audience for presentations.
            duration_minutes: Target class duration for presentations.

        Returns:
            Dict with keys: text, summary, files, workspace_dir, duration.
        """
        print(f"[GenRepWrapper] Running multi-agent system: {prompt[:60]}...")
        start = time.time()

        def _emit(pct: int, msg: str):
            print(f"[GenRepWrapper] {pct}% - {msg}")
            if progress_cb:
                progress_cb(pct, msg)

        max_attempts = 3
        current_prompt = prompt
        last_report = None
        attempt = 0

        while attempt < max_attempts:
            attempt += 1
            deliverable = "presentation" if output_format == "pptx" else "report"
            print(f"[GenRepWrapper] {deliverable.title()} generation attempt {attempt}/{max_attempts}")
            _emit(10 + (attempt - 1) * 30, f"Attempt {attempt}/{max_attempts}: Generating {deliverable}...")

            before = self._snapshot_workspace()
            _emit(20 + (attempt - 1) * 30, "Execution Agents: researching and writing...")

            result = self._run_via_import(
                current_prompt,
                _emit,
                output_format=output_format,
                audience=audience,
                duration_minutes=duration_minutes,
            )

            after = self._snapshot_workspace()
            new_files = self._diff_workspace(before, after)

            duration = time.time() - start
            text = self._collect_text(result, new_files)
            last_report = text

            # Verify the report
            review_label = (
                "Teaching design and source review"
                if output_format == "pptx"
                else "Report quality review"
            )
            _emit(80 + (attempt - 1) * 10, f"Verifying {review_label.lower()}...")
            passed, feedback = self._verify_report(
                text,
                prompt,
                output_format=output_format,
                duration_minutes=duration_minutes,
            )

            if passed:
                print(f"[GenRepWrapper] {deliverable.title()} passed verification")
                _emit(95, f"{deliverable.title()} passed all quality checks!")
                return {
                    "text": text,
                    "summary": result,
                    "files": new_files,
                    "workspace_dir": str(self.workspace_path),
                    "duration": round(duration, 1),
                    "verification": f"Passed (attempt {attempt})",
                }
            else:
                print(f"[GenRepWrapper] Verification failed: {feedback}")
                if attempt < max_attempts:
                    _emit(85, f"Revision needed: {feedback[:100]}...")
                    current_prompt = f"""
ORIGINAL {deliverable.upper()} REQUEST: {prompt}

PREVIOUS DRAFT:
{text}

FEEDBACK FOR REVISION:
{feedback}

Revise the requested {deliverable} to address ALL feedback points above.
Keep accurate, useful content from the previous draft and preserve the original
requested output format, audience, duration, and source citations. Return the
complete revised deliverable.
"""
                else:
                    print("[GenRepWrapper] Max attempts reached. Returning best available.")
                    _emit(95, f"Max attempts reached. Returning best available {deliverable}.")
                    return {
                        "text": text,
                        "summary": result,
                        "files": new_files,
                        "workspace_dir": str(self.workspace_path),
                        "duration": round(duration, 1),
                        "verification": f"Max attempts reached (attempt {attempt}). Feedback: {feedback}",
                    }

        return {
            "text": last_report or "",
            "summary": "",
            "files": [],
            "workspace_dir": str(self.workspace_path),
            "duration": round(time.time() - start, 1),
            "verification": "Max attempts reached",
        }

    def get_status(self) -> Dict:
        """Get GenRep status."""
        try:
            self._verify_openmanus()
            return {
                "status": "ready",
                "message": "GenRep teaching and research engine is ready",
                "model": self._get_llm_model(),
            }
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    # ------------------------------------------------------------------
    # Workspace bookkeeping
    # ------------------------------------------------------------------
    def _snapshot_workspace(self) -> Dict[str, float]:
        snap = {}
        if self.workspace_path.exists():
            for p in self.workspace_path.rglob("*"):
                if p.is_file():
                    try:
                        snap[str(p)] = p.stat().st_mtime
                    except OSError:
                        pass
        return snap

    def _diff_workspace(
        self, before: Dict[str, float], after: Dict[str, float]
    ) -> List[str]:
        """Return newly created / modified report files."""
        changed = []
        for path, mtime in after.items():
            if path not in before or before[path] != mtime:
                suffix = Path(path).suffix.lower()
                if suffix in REPORT_EXTENSIONS:
                    changed.append(path)
        return changed

    def _collect_text(self, run_summary: str, new_files: List[str]) -> str:
        """Build the best-effort report body from agent output."""
        sections = [run_summary]

        # Try to find a markdown/text report among the artifacts first
        for path in sorted(new_files):
            suffix = Path(path).suffix.lower()
            if suffix in {".md", ".markdown", ".txt"}:
                try:
                    content = Path(path).read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                if content.strip() and len(content.strip()) > 200:
                    sections = [content]  # Prefer the largest written report
                    break

        return "\n\n".join(s for s in sections if s and s.strip())

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------
    def _run_via_import(
        self,
        prompt: str,
        emit: Callable,
        output_format: str = "pdf",
        audience: str = "Undergraduate college students",
        duration_minutes: int = 50,
    ) -> str:
        """Run GenRep by importing its modules and driving the agent."""
        sys.path.insert(0, str(self.openmanus_path))

        # Convert user prompt to structured specification
        spec = self._create_spec(
            prompt,
            output_format=output_format,
            audience=audience,
            duration_minutes=duration_minutes,
        )

        async def _run() -> str:
            from app.agent.manus import Manus

            agent = await Manus.create()
            try:
                emit(30, "Execution Agents running (research, code, files)...")
                result = await agent.run(spec)
                # Clean the output
                cleaned = self._clean_report(result or "")
                return cleaned
            finally:
                try:
                    await agent.cleanup()
                except Exception as exc:  # noqa: BLE001
                    print(f"[GenRepWrapper] cleanup warning: {exc}")

        try:
            return asyncio.run(_run())
        except ImportError as e:
            print(f"[GenRepWrapper] Import error: {e}")
            raise
        finally:
            if str(self.openmanus_path) in sys.path:
                sys.path.remove(str(self.openmanus_path))

    def _create_spec(
        self,
        prompt: str,
        output_format: str = "pdf",
        audience: str = "Undergraduate college students",
        duration_minutes: int = 50,
    ) -> str:
        """Create a deliverable-specific research and writing brief."""
        if output_format == "pptx":
            if duration_minutes <= 20:
                slide_range = "5-7"
            elif duration_minutes <= 40:
                slide_range = "6-9"
            elif duration_minutes <= 75:
                slide_range = "8-12"
            else:
                slide_range = "10-14"
            return f"""Create a rigorous, engaging college teaching presentation.

TEACHING BRIEF:
- Topic and instructor request: {prompt}
- Audience: {audience}
- Class duration: {duration_minutes} minutes
- Deliverable: A slide-ready Markdown storyboard that will be rendered as an editable PowerPoint deck
- Purpose: Help an instructor teach for understanding, not just present a topic summary

USE THE FULL AGENT WORKFLOW:
1. Plan a logical learning progression from prior knowledge to application.
2. Research with the browser tools. Prefer primary research, peer-reviewed work,
   official institutions, standards bodies, and university sources.
3. Use Python or data tools when calculations, analysis, or a genuine data
   visualization would materially improve learning. Never invent data.
4. Use relevant figures or charts you create as artifacts when they genuinely
   help explain the subject. Explain what each visual should teach.
5. Synthesize the evidence and independently review the finished storyboard
   for accuracy, citations, timing, accessibility, and objective alignment.

LEARNING DESIGN:
- Identify the relevant engineering discipline and prerequisites. Use examples,
  terminology, equations, units, and standards appropriate to that field and
  learner level; do not make a discipline-specific topic generic.
- For engineering calculations, state assumptions, show units, and check that
  the result is dimensionally and physically plausible. Address safety, ethics,
  and design constraints when relevant; do not invent procedures or standards.
- Write 3-5 measurable learning objectives using observable verbs.
- Assume the instructor has the stated class duration; allocate realistic time
  for explanation, activity, and questions.
- Start with a motivating question, problem, or concrete example.
- Define prerequisites and introduce terminology before using it.
- Teach one central idea at a time; use an accurate analogy only if its limits
  are also explained.
- Include at least one worked example and a step-by-step explanation.
- Anticipate a common misconception and explicitly correct it.
- Include an active-learning prompt and a separate check for understanding,
  with an `Instructor notes:` line that gives the answer key or facilitation
  guidance. Keep teaching notes out of the student-facing slide bullets.
- End with a synthesis and a short exit ticket or next-step question.
- Use inclusive, accessible language. Specify meaningful visual descriptions;
  never rely on color alone to communicate information.

EVIDENCE:
- Treat any supplied concepts-library passages as primary evidence about the
  instructor's own concepts. Preserve their exact filename/page citation labels.
- Cite factual claims on the slide where they appear and include complete
  references (title, author/organization, year when available, URL) at the end.
- Distinguish established evidence from examples, interpretation, or open
  questions. State when sources do not support a requested claim.
- Do not fabricate studies, statistics, quotations, source metadata, or URLs.
- Do not name or advertise underlying tools, models, platforms, or internal
  infrastructure in slide text, instructor notes, or citations.

OUTPUT EXACTLY AS A MARKDOWN STORYBOARD:
# [Concise presentation title]
Subtitle: [course context and central teaching question]
Audience: {audience}
Duration: {duration_minutes} minutes

## Learning objectives
- [3-5 measurable outcomes]

## Opening question [time]
- [Engaging prompt or phenomenon]
- [Instructor facilitation note]

## [Concept slide title] [time]
- [Concise teaching point with inline source citation]
- [Explanation/example]
- Visual: [Specific, accessible visual and what it explains]

Include enough concept slides to teach the topic at the requested level and
duration. Use additional ## sections for a worked example, misconception,
guided activity, and check for understanding. Add `Instructor notes:` lines
under sections when the instructor needs an answer key or facilitation advice.
Choose a realistic pacing plan: target {slide_range} teaching sections,
excluding the References section. End each teaching slide heading with its
allocated time, such as `[6 min]`; all teaching-slide allocations must add up
to the requested class duration. Do not assign teaching time to References.

## Key takeaways
- [Synthesis linked to the learning objectives]
- Exit ticket: [One concise transfer or reflection question]

## References
- [Complete, traceable source details and URL]

FORMAT RULES:
- Every slide is one `##` section; target {slide_range} sections excluding references.
- Aim for 2-4 concise bullets per slide; no essay paragraphs.
- Keep each bullet to one idea and normally under 25 words.
- Put citations on the relevant slide, not only in the references section.
- Include a `Visual:` bullet only when it describes a concrete, useful visual.
- Do not mention or advertise the underlying tools, models, platforms, or
  internal infrastructure anywhere in the student-facing deck or notes.
- Use Markdown headings and bullets only; do not emit tool logs or raw code.
- If supplied source material is the only evidence available, cite it and say
  so rather than inventing external research.
"""

        return f"""You are a professional technical writer. Write a formal report.

SPECIFICATION:
- Subject: {prompt}
- Deliverable: Evidence-based academic report for a college audience
- Length: Approximately 2 pages (~1000-1200 words)
- Audience: College students and instructors, unless the request specifies otherwise
- Tone: Clear, objective, educational, cautious about claims

SCOPE:
Focus on these questions:
1. What is this system?
2. How does it work technically?
3. What are the key components?
4. How is data processed?
5. What are the practical benefits and limitations?

CENTRAL MESSAGE:
Write one sentence that captures the balanced evaluation.

RESEARCH INSTRUCTIONS:
1. Find at least 3 authoritative sources from this hierarchy:
   - Manufacturer documentation (preferred)
   - Official platform documentation
   - Peer-reviewed research
   - Educational tutorials (last resort)
2. For each source, extract specific facts (not full text)
3. Cross-reference sources for consistency
4. Only use a source if it directly supports a claim
5. Use browser go_to_url to visit relevant websites
6. Use browser extract_content to get text from each page
7. Use Python or data tools when calculations, analysis, or a useful figure
   would improve the report; use file tools only to create a relevant artifact
8. Use available MCP tools when they provide relevant domain or institutional
   information

WRITING INSTRUCTIONS:
1. Each section must have a clear purpose
2. Transitions between sections must be smooth
3. Define ALL technical terms at first use
4. Use examples to clarify concepts
5. Avoid generic statements - be specific
6. Connect each paragraph to the central message
7. Use the active voice where possible
8. Compare alternatives, don't just list

CONCLUSION INSTRUCTIONS:
1. Synthesize key findings (not just summarize)
2. State practical implications
3. Acknowledge limitations honestly
4. Suggest future directions or improvements
5. Connect back to the central message

SECTION BUDGET:
- Executive Summary: 60-80 words
- Introduction: 120-150 words
- System Architecture: 250-300 words
- Working Principle: 200-250 words
- Implementation: 200-250 words
- Applications and Limitations: 250-300 words
- Conclusion: 100-130 words
- Total: ~1000-1200 words

OUTPUT STRUCTURE:
## Executive Summary
[2-3 sentences summarizing the entire report]

## Introduction
[Define topic, establish significance, state central message]

## System Architecture
[Hardware blocks, component comparison with table]

## Working Principle
[Step-by-step technical explanation]

## Implementation
[How it's built, key decisions]

## Applications and Limitations
[Uses, reliability, safety, validation]

## Conclusion
[Synthesis, implications, future directions]

## References
[At least 3 cited sources with URLs]

RULES:
1. Define ALL technical terms at first use
2. Compare alternatives, don't just list
3. Use examples to clarify
4. Every claim needs a source
5. Professional, academic tone
6. Do not include code, tool logs, or internal reasoning in the report
7. Minimum 3 references with URLs
8. Preserve and cite supplied concepts-library source labels exactly

Write the report now. Use your training knowledge and the browser tool to research.
"""

    def _clean_report(self, raw_text: str) -> str:
        """Remove errors, extract only the report, structure it."""
        import re

        if not raw_text:
            return raw_text

        # Step 1: Remove all "Observed output" lines
        cleaned = re.sub(r'Step \d+:.*?executed:.*?\n', '', raw_text)

        # Step 2: Remove all "Navigated to" lines
        cleaned = re.sub(r'Navigated to.*?\n', '', cleaned)

        # Step 3: Remove "No content was extracted" lines
        cleaned = re.sub(r'No content was extracted.*?\n', '', cleaned)

        # Step 4: Remove "Scrolled down" lines
        cleaned = re.sub(r'Scrolled down.*?\n', '', cleaned)
        cleaned = re.sub(r'Scrolled up.*?\n', '', cleaned)

        # Step 5: Remove "Error:" lines
        cleaned = re.sub(r'Error:.*?\n', '', cleaned)

        # Step 6: Remove "Input" lines
        cleaned = re.sub(r"Input '.*?\n", '', cleaned)

        # Step 7: Remove "Clicked element" lines
        cleaned = re.sub(r'Clicked element.*?\n', '', cleaned)

        # Step 8: Remove "The interaction has been completed" lines
        cleaned = re.sub(r'The interaction has been completed.*?\n', '', cleaned)

        # Step 9: Remove "This report was produced autonomously" lines
        cleaned = re.sub(r'This report was produced autonomously.*', '', cleaned)

        # Step 10: Remove "Facts and figures" lines
        cleaned = re.sub(r'Facts and figures should be independently verified.*', '', cleaned)

        # Step 11: Extract only the report content (from first heading to end)
        heading_match = re.search(r'^(#+ .*?)$', cleaned, re.MULTILINE)
        if heading_match:
            cleaned = cleaned[heading_match.start():]
        else:
            # If no heading found, try to find Executive Summary or Introduction
            alt_match = re.search(r'(Executive Summary|Introduction).*', cleaned, re.DOTALL)
            if alt_match:
                cleaned = alt_match.group(0)

        # Keep bracketed source labels (for example [notes.pdf, page 2]) intact.
        # Step 12: Remove any remaining raw log artifacts
        cleaned = re.sub(r'\b\d{1,2}:\d{2}:\d{2}\b', '', cleaned)

        # Step 13: Ensure proper spacing
        cleaned = re.sub(r'\n{3,}', '\n\n', cleaned)

        return cleaned.strip()

    def _verify_report(
        self,
        report_text: str,
        prompt: str = "",
        output_format: str = "pdf",
        duration_minutes: int = 50,
    ) -> tuple:
        """
        Verify report quality and return revision instructions if needed.
        Returns: (passed: bool, feedback: str)
        """
        import re

        checks = []
        passed = True

        if output_format == "pptx":
            headings = re.findall(r"^##\s+(.+)$", report_text, re.MULTILINE)
            content_headings = [
                heading
                for heading in headings
                if "reference" not in heading.lower()
            ]
            lower_text = report_text.lower()
            if duration_minutes <= 20:
                minimum_sections, maximum_sections = 5, 7
            elif duration_minutes <= 40:
                minimum_sections, maximum_sections = 6, 9
            elif duration_minutes <= 75:
                minimum_sections, maximum_sections = 8, 12
            else:
                minimum_sections, maximum_sections = 10, 14
            teaching_elements = {
                "measurable learning objectives": "learning objectives",
                "an opening question or motivating prompt": "opening question",
                "a worked example": "worked example",
                "an active-learning activity": "activity",
                "a check for understanding with answer guidance": "check for understanding",
                "a closing synthesis or exit ticket": "exit ticket",
                "a references section": "references",
            }
            if not report_text.lstrip().startswith("# "):
                checks.append("Start with a single H1 presentation title.")
            if not minimum_sections <= len(content_headings) <= maximum_sections:
                checks.append(
                    f"Provide {minimum_sections}-{maximum_sections} teaching slide sections for this class duration (references excluded); found {len(content_headings)}."
                )
            for requirement, marker in teaching_elements.items():
                if marker not in lower_text:
                    checks.append(f"Include {requirement}.")
            citations = re.findall(
                r"\[[^\]\n]{2,}\]|\(Source:\s*https?://[^)]+\)|https?://\S+",
                report_text,
            )
            if len(citations) < 3:
                checks.append(
                    "Cite at least three factual claims or source passages on relevant slides."
                )
            timed_headings = [
                re.search(r"\[(\d+)\s*(?:min|minutes)?\]\s*$", heading, re.I)
                for heading in content_headings
            ]
            if any(match is None for match in timed_headings):
                checks.append(
                    "Add an allocated time such as [6 min] to every teaching slide heading."
                )
            else:
                allocated_minutes = sum(int(match.group(1)) for match in timed_headings)
                if allocated_minutes != duration_minutes:
                    checks.append(
                        f"Make teaching-slide time allocations total {duration_minutes} minutes (currently {allocated_minutes})."
                    )
            minimum_words = max(250, duration_minutes * 7)
            if len(report_text.split()) < minimum_words:
                checks.append(
                    f"Add enough accurate teaching detail for the specified class duration (at least {minimum_words} words)."
                )
            if "visual:" not in lower_text:
                checks.append(
                    "Add concrete, accessible visual directions to appropriate concept slides."
                )
            if re.search(r"\b(?:open\s*manus|manus)\b", report_text, re.IGNORECASE):
                checks.append(
                    "Remove internal platform or agent branding from the deck and notes."
                )
            if checks:
                return False, "\n".join(checks)
            return True, "Presentation passes learning-design and evidence checks."

        # Check 1: Minimum length (500 words minimum)
        word_count = len(report_text.split())
        if word_count < 500:
            passed = False
            checks.append(f"Report is too short: {word_count} words. Minimum 500 words required. Expand each section with more detail.")

        # Check 2: Required sections
        required_sections = [
            ("Executive Summary", "Add an Executive Summary section at the beginning."),
            ("Introduction", "Add an Introduction section that defines the topic and states its significance."),
            ("Conclusion", "Add a Conclusion section that synthesizes key findings."),
            ("References", "Add a References section with at least 3 cited sources.")
        ]

        for section, feedback in required_sections:
            if section not in report_text:
                passed = False
                checks.append(feedback)

        # Check 3: Citations (at least 3)
        citations = re.findall(
            r"\[[^\]\n]{2,}\]|\(Source:\s*https?://[^)]+\)|\(https?://",
            report_text,
        )
        if len(citations) < 3:
            passed = False
            checks.append(f"Only {len(citations)} citations found. Add at least 3 citations with source URLs.")

        # Check 4: Technical depth (look for evidence of research)
        research_indicators = [
            "source", "according to", "research", "study", "documentation",
            "specification", "data", "analysis", "example"
        ]
        indicator_count = sum(1 for word in research_indicators if word in report_text.lower())
        if indicator_count < 4:
            passed = False
            checks.append("Report lacks technical depth. Add specific technical details, examples, and data.")

        # Check 5: "Observed output" / raw logs (should not be in report)
        if "Observed output" in report_text or ("Step" in report_text and "executed" in report_text):
            passed = False
            checks.append("Remove all 'Observed output' logs. The report should be clean text only.")

        # Check 6: Tone (should not be promotional)
        promotional_words = ["amazing", "incredible", "revolutionary", "life-changing", "unbelievable"]
        promo_count = sum(1 for word in promotional_words if word in report_text.lower())
        if promo_count > 2:
            passed = False
            checks.append("Tone is too promotional. Use objective, professional language.")

        # If failed, generate revision instructions
        if not passed:
            feedback = "\n".join(checks)
            return (False, feedback)
        else:
            return (True, "Report passes all quality checks.")

    def _revise_report(self, original_prompt: str, current_report: str, feedback: str, progress_cb: Optional[Callable] = None) -> str:
        """
        Generate revision instructions and run OpenManus again.
        """
        revision_prompt = f"""
The following report needs revision based on quality feedback.

ORIGINAL REQUEST: {original_prompt}

CURRENT REPORT:
{current_report}

QUALITY FEEDBACK:
{feedback}

INSTRUCTIONS:
1. Address ALL feedback points above
2. Keep the existing good content
3. Improve the quality as requested
4. Return the complete revised report

Generate the revised report now.
"""
        return self.run_report(revision_prompt, progress_cb=progress_cb)

    def _run_via_cli(self, prompt: str) -> str:
        """Fallback: run GenRep via its CLI in a subprocess."""
        import subprocess

        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".txt", delete=False, encoding="utf-8"
        ) as f:
            f.write(prompt)
            prompt_file = f.name

        try:
            cmd = [
                sys.executable,
                str(self.openmanus_path / "main.py"),
                "--prompt",
                prompt,
            ]
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                cwd=str(self.openmanus_path),
                timeout=config.AGENT_TIMEOUT,
            )
            if result.returncode == 0:
                return result.stdout
            raise Exception(f"GenRep CLI error: {result.stderr}")
        finally:
            if prompt_file and Path(prompt_file).exists():
                try:
                    Path(prompt_file).unlink()
                except OSError:
                    pass

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _get_llm_model(self) -> str:
        try:
            if tomllib is not None:
                with open(self.config_toml, "rb") as f:
                    cfg = tomllib.load(f)
                llm = cfg.get("llm", {})
                return f"{llm.get('api_type', '?')} / {llm.get('model', '?')}"
            return "unknown"
        except Exception:  # noqa: BLE001
            return "unknown"



class _LazyWrapper:
    """
    Lazy proxy for OpenManusWrapper.

    Defers construction (and _verify_openmanus) until the first attribute
    access so that importing this module never raises — even when
    config.toml is missing or the API key is not set.  Failures surface
    inside the Celery task where they are caught and reported properly.
    """

    _instance: "OpenManusWrapper | None" = None

    def _get(self) -> "OpenManusWrapper":
        if self._instance is None:
            self._instance = OpenManusWrapper()
        return self._instance

    def __getattr__(self, name: str):
        return getattr(self._get(), name)


# Module-level singleton — safe to import even without a valid config.toml
wrapper = _LazyWrapper()