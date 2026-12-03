import io
import hashlib
import re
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
            patch.object(
                document_library, "_embed_texts", side_effect=self._fake_embeddings
            ),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.temp_dir.cleanup()

    @staticmethod
    def _fake_embeddings(texts):
        vectors = []
        for text in texts:
            vector = [0.0] * 64
            for term in re.findall(r"\w+", text.lower()):
                digest = hashlib.sha256(term.encode()).digest()
                vector[digest[0] % len(vector)] += 1 if digest[1] % 2 else -1
            vectors.append(vector)
        return vectors

    def test_text_upload_is_searchable_and_carries_source_metadata(self):
        document = document_library.add_document(
            "my-concepts.txt",
            b"Orchid protocol describes a private knowledge workflow for GenRep.",
            "alice",
        )

        results = document_library.retrieve("How does the Orchid protocol work?", "alice")

        self.assertEqual(document["filename"], "my-concepts.txt")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["source"], "my-concepts.txt")
        self.assertIn("private knowledge workflow", results[0]["content"])
        grounded = document_library.format_grounded_prompt("Explain the protocol.", results)
        self.assertIn("[my-concepts.txt]", grounded)
        self.assertIn("Cite claims", grounded)

    def test_delete_removes_document_and_searchable_chunks(self):
        document = document_library.add_document(
            "notes.md", b"Zircon framework stores the original project concepts.", "alice"
        )

        self.assertTrue(document_library.delete_document(document["id"], "alice"))
        self.assertFalse(document_library.delete_document(document["id"], "alice"))
        self.assertEqual(document_library.list_documents("alice"), [])
        self.assertEqual(document_library.retrieve("Zircon framework", "alice"), [])

    def test_rejects_unsupported_and_oversized_uploads(self):
        with self.assertRaisesRegex(ValueError, "Supported document types"):
            document_library.add_document("slides.pptx", b"not supported", "alice")

        with self.assertRaisesRegex(ValueError, "15 MB or smaller"):
            document_library.add_document(
                "large.txt", b"x" * (document_library.MAX_UPLOAD_BYTES + 1), "alice"
            )

    def test_empty_or_unmatched_queries_return_no_passages(self):
        document_library.add_document("concepts.txt", b"Personal design principles.", "alice")

        self.assertEqual(document_library.retrieve("!!!", "alice"), [])
        self.assertEqual(document_library.retrieve("unrelated astronomy", "alice"), [])

    def test_extracts_docx_and_pdf_text_with_pdf_page_metadata(self):
        from docx import Document
        from reportlab.pdfgen import canvas

        word_stream = io.BytesIO()
        word_document = Document()
        word_document.add_paragraph("Saffron architecture governs local concept retrieval.")
        word_document.save(word_stream)
        document_library.add_document("architecture.docx", word_stream.getvalue(), "alice")

        pdf_stream = io.BytesIO()
        pdf = canvas.Canvas(pdf_stream)
        pdf.drawString(72, 720, "Violet framework stores personal research notes.")
        pdf.save()
        document_library.add_document("research.pdf", pdf_stream.getvalue(), "alice")

        docx_results = document_library.retrieve("Saffron architecture", "alice")
        pdf_results = document_library.retrieve("Violet framework", "alice")
        self.assertEqual(docx_results[0]["filename"], "architecture.docx")
        self.assertEqual(pdf_results[0]["source"], "research.pdf, page 1")

    def test_related_terms_can_retrieve_without_lexical_overlap(self):
        def semantic_embedding(text):
            if "felines" in text.lower() or "cats are affectionate" in text.lower():
                return [1.0, 0.0]
            return [0.0, 1.0]
        with patch.object(
            document_library,
            "_embed_texts",
            side_effect=lambda texts: [semantic_embedding(text) for text in texts],
        ):
            document_library.add_document(
                "pets.txt", b"Cats are affectionate domestic animals.", "alice"
            )
            results = document_library.retrieve("felines", "alice")

        self.assertEqual(len(results), 1)
        self.assertIn("Cats are affectionate", results[0]["content"])

    def test_documents_are_isolated_by_owner(self):
        alice_doc = document_library.add_document(
            "alice.txt", b"Private orchid notes belong to Alice.", "alice"
        )
        document_library.add_document(
            "bob.txt", b"Private orchid notes belong to Bob.", "bob"
        )

        self.assertEqual(
            [item["id"] for item in document_library.list_documents("alice")],
            [alice_doc["id"]],
        )
        self.assertEqual(
            [item["filename"] for item in document_library.retrieve("orchid notes", "alice")],
            ["alice.txt"],
        )
        self.assertFalse(document_library.delete_document(alice_doc["id"], "bob"))


if __name__ == "__main__":
    unittest.main()
