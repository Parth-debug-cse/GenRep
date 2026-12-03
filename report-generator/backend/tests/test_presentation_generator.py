import tempfile
import unittest
from pathlib import Path

from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.enum.text import MSO_AUTO_SIZE
from pptx import Presentation
from PIL import Image

from presentation_generator import generate_presentation


class PresentationGeneratorTests(unittest.TestCase):
    def test_creates_education_deck_with_objectives_sources_and_teacher_notes(self):
        markdown = (
            "# My Research\n\n"
            "Subtitle: A lesson about evidence\n"
            "Audience: Undergraduate students\n"
            "Duration: 50 minutes\n\n"
            "## Learning objectives\n"
            "- Compare two approaches.\n"
            "- Explain the key idea.\n\n"
            "## Core concept [10 min]\n"
            "- The source explains the first concept [notes_notes.pdf, page 2].\n"
            "- The second concept is also included.\n"
            "- Visual: Draw a simple concept map.\n"
            "- Instructor notes: Ask students to defend their comparison.\n\n"
            "## References\n"
            "- Notes on evidence, College, 2025.\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            output = generate_presentation(markdown, Path(directory) / "research.pptx")
            deck = Presentation(output)

        self.assertEqual(len(deck.slides), 4)
        self.assertAlmostEqual(deck.slide_width / deck.slide_height, 16 / 9, places=2)
        slide_text = [
            "\n".join(shape.text for shape in slide.shapes if shape.has_text_frame)
            for slide in deck.slides
        ]
        self.assertIn("My Research", slide_text[0])
        self.assertIn("A lesson about evidence", slide_text[0])
        self.assertIn("Learning objectives", slide_text[1])
        self.assertIn("Core concept", slide_text[2])
        self.assertIn("notes_notes.pdf, page 2", slide_text[2])
        self.assertIn("Draw a simple concept map.", slide_text[2])
        self.assertIn("Notes on evidence", slide_text[3])
        self.assertIn(
            "Ask students to defend their comparison.",
            deck.slides[2].notes_slide.notes_text_frame.text,
        )
        for slide in deck.slides:
            for shape in slide.shapes:
                self.assertGreaterEqual(shape.left, 0)
                self.assertGreaterEqual(shape.top, 0)
                self.assertLessEqual(shape.left + shape.width, deck.slide_width)
                self.assertLessEqual(shape.top + shape.height, deck.slide_height)
                if shape.has_text_frame and shape.text.strip():
                    self.assertEqual(
                        shape.text_frame.auto_size,
                        MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE,
                    )

    def test_long_points_are_split_and_platform_branding_is_rejected(self):
        markdown = (
            "# Engineering lesson\n\n"
            "## Design principle [10 min]\n"
            "- " + "engineering principles require careful validation " * 12 + "\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            output = generate_presentation(markdown, Path(directory) / "lesson.pptx")
            deck = Presentation(output)
            content_points = [
                shape.text
                for shape in deck.slides[1].shapes
                if shape.has_text_frame and "engineering principles" in shape.text
            ]
            self.assertGreater(len(content_points), 1)

            with self.assertRaisesRegex(ValueError, "internal platform branding"):
                generate_presentation(
                    "# OpenManus\n\n## Topic\n- A teaching point.\n",
                    Path(directory) / "branded.pptx",
                )

    def test_embeds_agent_generated_visual_artifacts(self):
        markdown = "# Data lesson\n\n## Interpreting a chart\n- Explain the trend [source.pdf, page 1].\n"
        with tempfile.TemporaryDirectory() as directory:
            image_path = Path(directory) / "trend.png"
            Image.new("RGB", (640, 360), color=(0, 139, 145)).save(image_path)
            output = generate_presentation(
                markdown,
                Path(directory) / "data.pptx",
                images=[str(image_path)],
            )
            deck = Presentation(output)

        self.assertEqual(len(deck.slides), 3)
        self.assertTrue(
            any(
                shape.shape_type == MSO_SHAPE_TYPE.PICTURE
                for shape in deck.slides[-1].shapes
            )
        )
        self.assertIn("Trend", "\n".join(
            shape.text for shape in deck.slides[-1].shapes if shape.has_text_frame
        ))


if __name__ == "__main__":
    unittest.main()
