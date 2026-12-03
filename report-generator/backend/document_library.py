"""Local document library with SQLite full-text retrieval."""

import hashlib
import io
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Iterator

KNOWLEDGE_DIR = Path(
    os.getenv("GENREP_KNOWLEDGE_DIR", str(Path.home() / ".genrep" / "knowledge"))
).expanduser()
DATABASE_PATH = KNOWLEDGE_DIR / "library.sqlite3"
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_CONTEXT_CHARS = 12000
_SUPPORTED_SUFFIXES = {".txt", ".md", ".pdf", ".docx"}
_WORD_RE = re.compile(r"\w+", re.UNICODE)


def _connect() -> sqlite3.Connection:
    KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS chunks (
            id INTEGER PRIMARY KEY,
            document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            page_number INTEGER,
            content TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
            content,
            filename UNINDEXED,
            document_id UNINDEXED,
            page_number UNINDEXED
        )
        """
    )
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


@contextmanager
def _connection() -> Iterator[sqlite3.Connection]:
    connection = _connect()
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def _extract_text(filename: str, data: bytes) -> list[tuple[int | None, str]]:
    suffix = Path(filename).suffix.lower()
    if suffix in {".txt", ".md"}:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("Text documents must be UTF-8 encoded.") from exc
        return [(None, text)]

    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise RuntimeError("PDF support is unavailable; install pypdf.") from exc
        try:
            reader = PdfReader(io.BytesIO(data))
            return [
                (index + 1, page.extract_text() or "")
                for index, page in enumerate(reader.pages)
            ]
        except Exception as exc:
            raise ValueError(f"Could not read PDF document: {exc}") from exc

    if suffix == ".docx":
        try:
            from docx import Document
        except ImportError as exc:
            raise RuntimeError("DOCX support is unavailable; install python-docx.") from exc
        try:
            document = Document(io.BytesIO(data))
        except Exception as exc:
            raise ValueError(f"Could not read DOCX document: {exc}") from exc
        paragraphs = [paragraph.text for paragraph in document.paragraphs]
        for table in document.tables:
            paragraphs.extend(
                " | ".join(cell.text for cell in row.cells) for row in table.rows
            )
        return [(None, "\n".join(paragraphs))]

    raise ValueError("Supported document types are TXT, Markdown, PDF, and DOCX.")


def _split_chunks(text: str, max_words: int = 180, overlap_words: int = 30) -> Iterable[str]:
    words = text.split()
    start = 0
    while start < len(words):
        end = min(start + max_words, len(words))
        chunk = " ".join(words[start:end]).strip()
        if chunk:
            yield chunk
        if end == len(words):
            break
        start = end - overlap_words


def add_document(filename: str, data: bytes) -> dict:
    """Extract and index one supported document."""
    clean_name = Path(filename.replace("\\", "/")).name
    suffix = Path(clean_name).suffix.lower()
    if not clean_name or suffix not in _SUPPORTED_SUFFIXES:
        raise ValueError("Supported document types are TXT, Markdown, PDF, and DOCX.")
    if not data:
        raise ValueError("The uploaded document is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("Documents must be 15 MB or smaller.")

    pages = _extract_text(clean_name, data)
    chunks = [
        (page_number, chunk)
        for page_number, text in pages
        for chunk in _split_chunks(text)
    ]
    if not chunks:
        raise ValueError("No readable text was found in the document.")

    document_id = str(uuid.uuid4())
    digest = hashlib.sha256(data).hexdigest()
    with _connection() as connection:
        connection.execute(
            "INSERT INTO documents (id, filename, size_bytes, sha256) VALUES (?, ?, ?, ?)",
            (document_id, clean_name, len(data), digest),
        )
        for page_number, content in chunks:
            cursor = connection.execute(
                "INSERT INTO chunks (document_id, page_number, content) VALUES (?, ?, ?)",
                (document_id, page_number, content),
            )
            connection.execute(
                """
                INSERT INTO chunks_fts (rowid, content, filename, document_id, page_number)
                VALUES (?, ?, ?, ?, ?)
                """,
                (cursor.lastrowid, content, clean_name, document_id, page_number or ""),
            )

    return {
        "id": document_id,
        "filename": clean_name,
        "size_bytes": len(data),
        "chunks": len(chunks),
    }


def list_documents() -> list[dict]:
    with _connection() as connection:
        rows = connection.execute(
            """
            SELECT d.id, d.filename, d.size_bytes, d.created_at, COUNT(c.id) AS chunks
            FROM documents d LEFT JOIN chunks c ON c.document_id = d.id
            GROUP BY d.id ORDER BY d.created_at DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def delete_document(document_id: str) -> bool:
    with _connection() as connection:
        row = connection.execute(
            "SELECT id FROM documents WHERE id = ?", (document_id,)
        ).fetchone()
        if row is None:
            return False
        chunk_ids = connection.execute(
            "SELECT id FROM chunks WHERE document_id = ?", (document_id,)
        ).fetchall()
        connection.executemany(
            "DELETE FROM chunks_fts WHERE rowid = ?",
            [(chunk["id"],) for chunk in chunk_ids],
        )
        connection.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
        connection.execute("DELETE FROM documents WHERE id = ?", (document_id,))
    return True


def retrieve(query: str, limit: int = 8) -> list[dict]:
    """Return the most relevant chunks using SQLite FTS5 lexical ranking."""
    terms = list(dict.fromkeys(_WORD_RE.findall(query)))[:24]
    if not terms:
        return []
    match_query = " OR ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in terms)
    with _connection() as connection:
        rows = connection.execute(
            """
            SELECT content, filename, document_id, page_number,
                   bm25(chunks_fts) AS rank
            FROM chunks_fts
            WHERE chunks_fts MATCH ?
            ORDER BY rank
            LIMIT ?
            """,
            (match_query, limit),
        ).fetchall()

    results = []
    context_length = 0
    for row in rows:
        source = row["filename"]
        if row["page_number"]:
            source += f", page {row['page_number']}"
        content = row["content"]
        remaining = MAX_CONTEXT_CHARS - context_length
        if remaining <= 0:
            break
        content = content[:remaining]
        context_length += len(content)
        results.append(
            {
                "content": content,
                "filename": row["filename"],
                "document_id": row["document_id"],
                "page_number": row["page_number"] or None,
                "source": source,
            }
        )
    return results


def format_grounded_prompt(prompt: str, sources: list[dict]) -> str:
    """Add retrieved passages and explicit citation instructions to an agent request."""
    if not sources:
        return prompt
    passages = "\n\n".join(
        f"[{source['source']}]\n{source['content']}" for source in sources
    )
    return f"""USER REQUEST:
{prompt}

RETRIEVED DOCUMENT CONTEXT (the user's concepts library):
{passages}

Use the retrieved passages as primary sources for claims about the user's own
concepts. Do not invent details that are absent from the sources. Cite claims
using the exact bracketed filename and page labels shown above. You may add
external research for broader context, but clearly distinguish it from the
user's source material. If the sources do not answer a question, say so."""
