import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import document_library


class DocumentLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.knowledge_dir = Path(self.temp_dir.name)
        self.patches = [
            patch.object(document_library, "KNOWLEDGE_DIR", self.knowledge_dir),
            patch.object(
                document_library,
                "DATABASE_PATH",
                self.knowledge_dir / "library.sqlite3",
            ),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.temp_dir.cleanup()

    def test_text_upload_is_searchable_and_carries_source_metadata(self):
        document = document_library.add_document(
            "my-concepts.txt",
            b"Orchid protocol describes a private knowledge workflow for GenRep.",
        )

        results = document_library.retrieve("How does the Orchid protocol work?")

        self.assertEqual(document["filename"], "my-concepts.txt")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["source"], "my-concepts.txt")
        self.assertIn("private knowledge workflow", results[0]["content"])
        grounded = document_library.format_grounded_prompt("Explain the protocol.", results)
        self.assertIn("[my-concepts.txt]", grounded)
        self.assertIn("Cite claims", grounded)

    def test_delete_removes_document_and_searchable_chunks(self):
        document = document_library.add_document(
            "notes.md", b"Zircon framework stores the original project concepts."
        )

        self.assertTrue(document_library.delete_document(document["id"]))
        self.assertFalse(document_library.delete_document(document["id"]))
        self.assertEqual(document_library.list_documents(), [])
        self.assertEqual(document_library.retrieve("Zircon framework"), [])

    def test_rejects_unsupported_and_oversized_uploads(self):
        with self.assertRaisesRegex(ValueError, "Supported document types"):
            document_library.add_document("slides.pptx", b"not supported")

        with self.assertRaisesRegex(ValueError, "15 MB or smaller"):
            document_library.add_document(
                "large.txt", b"x" * (document_library.MAX_UPLOAD_BYTES + 1)
            )

    def test_empty_or_unmatched_queries_return_no_passages(self):
        document_library.add_document("concepts.txt", b"Personal design principles.")

        self.assertEqual(document_library.retrieve("!!!"), [])
        self.assertEqual(document_library.retrieve("unrelated astronomy"), [])

    def test_extracts_docx_and_pdf_text_with_pdf_page_metadata(self):
        from docx import Document
        from reportlab.pdfgen import canvas

        word_stream = io.BytesIO()
        word_document = Document()
        word_document.add_paragraph("Saffron architecture governs local concept retrieval.")
        word_document.save(word_stream)
        document_library.add_document("architecture.docx", word_stream.getvalue())

        pdf_stream = io.BytesIO()
        pdf = canvas.Canvas(pdf_stream)
        pdf.drawString(72, 720, "Violet framework stores personal research notes.")
        pdf.save()
        document_library.add_document("research.pdf", pdf_stream.getvalue())

        docx_results = document_library.retrieve("Saffron architecture")
        pdf_results = document_library.retrieve("Violet framework")
        self.assertEqual(docx_results[0]["filename"], "architecture.docx")
        self.assertEqual(pdf_results[0]["source"], "research.pdf, page 1")


if __name__ == "__main__":
    unittest.main()
