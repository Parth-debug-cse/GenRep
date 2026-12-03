import os
import tempfile
import unittest
from pathlib import Path

_engine_dir = tempfile.TemporaryDirectory(prefix="genrep-test-engine-")
_engine = Path(_engine_dir.name)
(_engine / "app" / "agent").mkdir(parents=True)
(_engine / "app" / "agent" / "manus.py").touch()
(_engine / "config").mkdir()
(_engine / "config" / "config.toml").write_text(
    '[llm]\nmodel = "test-model"\napi_key = "test-key"\n',
    encoding="utf-8",
)
os.environ["GENREP_ENGINE_PATH"] = str(_engine)

from openmanus_wrapper import wrapper  # noqa: E402


class OpenManusTeachingQualityTests(unittest.TestCase):
    def test_engine_status_does_not_expose_internal_paths(self):
        status = wrapper.get_status()

        self.assertEqual(status["status"], "ready")
        self.assertNotIn("path", status)
        self.assertNotIn("workspace", status)

    def test_presentation_spec_uses_teaching_context_and_agent_tools(self):
        spec = wrapper._create_spec(
            "Teach foundational climate models",
            output_format="pptx",
            audience="Graduate students",
            duration_minutes=75,
        )

        self.assertIn("Graduate students", spec)
        self.assertIn("75 minutes", spec)
        self.assertIn("Python or data tools", spec)
        self.assertIn("browser tools", spec)
        self.assertIn("worked example", spec)
        self.assertIn("active-learning", spec)

    def test_report_cleaning_preserves_bracketed_document_citations(self):
        cleaned = wrapper._clean_report(
            "# Lesson\n\nThis idea comes from [professor_notes.pdf, page 7]."
        )

        self.assertIn("[professor_notes.pdf, page 7]", cleaned)

    def test_academic_report_quality_checks_can_pass(self):
        body = (
            "Research evidence and data analysis provide a useful example. "
            "According to the study, the results should be checked against "
            "the original source and official documentation. "
        ) * 45
        report = f"""# Academic Report
## Executive Summary
{body}
## Introduction
{body}
## Analysis
{body}
## Conclusion
{body}
## References
- [Source one](https://example.edu/one)
- [Source two](https://example.edu/two)
- [Source three](https://example.edu/three)
"""

        passed, reason = wrapper._verify_report(report)

        self.assertTrue(passed, reason)

    def test_presentation_verifier_checks_teaching_design_and_evidence(self):
        weak, feedback = wrapper._verify_report(
            "# Title\n\n## Topic\n- A short statement.",
            output_format="pptx",
        )
        self.assertFalse(weak)
        self.assertIn("learning objectives", feedback)
        self.assertIn("8-12 teaching slide sections", feedback)

        sections = [
            ("Learning objectives", "Students will explain and apply the key concepts."),
            ("Opening question", "Why does this topic matter in current research?"),
            ("Worked example", "Step by step, the example demonstrates the central method."),
            ("Concept sequence", "First define terms, then relate ideas to prior knowledge."),
            ("Common misconception", "Contrast the misconception with evidence and explain why it persists."),
            ("Guided activity", "Students discuss a case and justify their reasoning."),
            ("Check for understanding", "Ask students to predict and explain the result."),
            ("Key takeaways", "Synthesize the concepts and end with an exit ticket."),
            ("References", "Use reliable sources and distinguish evidence from interpretation."),
        ]
        allocations = [3, 5, 8, 6, 6, 10, 6, 6]
        long_text = "# Teaching deck\n\n" + "\n\n".join(
            f"## {heading}"
            + (
                f" [{allocations[index]} min]"
                if "reference" not in heading.lower()
                else ""
            )
            + "\n"
            f"- {body} The explanation connects evidence to the learning objectives "
            f"and gives students a meaningful opportunity to reason independently. "
            f"The instructor pauses for discussion, invites learners to compare "
            f"interpretations, and revisits the opening question using evidence. "
            f"[source-{index}.pdf, page 2].\n"
            + ("- Visual: Show a clearly labeled concept map.\n" if index == 3 else "")
            for index, (heading, body) in enumerate(sections)
        )
        passed, reason = wrapper._verify_report(long_text, output_format="pptx")
        self.assertTrue(passed, reason)

        branded, feedback = wrapper._verify_report(
            long_text.replace("# Teaching deck", "# Teaching deck OpenManus"),
            output_format="pptx",
        )
        self.assertFalse(branded)
        self.assertIn("platform or agent branding", feedback)

        mistimed, feedback = wrapper._verify_report(
            long_text.replace("[3 min]", "[2 min]", 1),
            output_format="pptx",
        )
        self.assertFalse(mistimed)
        self.assertIn("allocations total 50 minutes", feedback)

    def test_presentation_prompt_scales_pacing_and_supports_engineering_fields(self):
        brief = wrapper._create_spec(
            "Teach a 10-minute introduction to finite element analysis",
            output_format="pptx",
            audience="Introductory undergraduate students",
            duration_minutes=10,
        )

        self.assertIn("5-7", brief)
        self.assertIn("dimensional", brief)
        self.assertIn("all teaching-slide allocations", brief)

if __name__ == "__main__":
    unittest.main()
