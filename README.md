# GenRep

GenRep is a Python multi-agent research and execution system. This repository
also includes a browser-based
report generator in `report-generator/`: it can retrieve material from a local
concepts library, ask the agents to create a grounded report or presentation,
and export the result as PDF or PowerPoint.

## Requirements

- Python 3.11 or later
- An LLM provider, model, and API key supported by the configuration in
  `config/`
- A network connection for research and browser tools
- Redis is optional; when it is unavailable, the report service configures
  Celery to use its filesystem transport

## Local setup

Run these commands from the repository root:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r report-generator/backend/requirements.txt
python -m playwright install chromium
cp config/config.example.toml config/config.toml
```

On Windows PowerShell, activate the environment and copy the config with:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt -r report-generator/backend/requirements.txt
python -m playwright install chromium
Copy-Item config/config.example.toml config/config.toml
```

Edit `config/config.toml` and set a valid provider, model, base URL, and API
key in its `[llm]` section. The config file is git-ignored because it contains
secrets. Start the API and worker together:

```bash
python run.py
```

Open <http://localhost:8000>. The readiness indicator and
<http://localhost:8000/engine-status> report configuration or engine errors.
Stop the server and worker with Ctrl+C.

## Generate a report

Enter a detailed research or report request in the web interface (at least 10
characters), choose **PDF report** or **PowerPoint presentation**, and select
**Generate**. The service runs the agent pipeline and exports the result in the
selected format. The PDF formatter supports headings, tables, code blocks,
lists, and collected images. PowerPoint output is an editable `.pptx` deck with
a designed 16:9 theme (selected by default), learning objectives, teaching
sequence, activities, formative checks, citations, and instructor-only speaker
notes. The prompt examples focus on higher-education teaching. You can set
learner level and class duration for slide generation. Useful chart or figure
files created during research can also be included. Jobs run asynchronously,
so the interface shows progress while the Celery task runs. Deck length and
slide timings scale to the requested class duration. Engineering lessons are
prompted to use field-specific examples, show assumptions and units, check
calculations, and address relevant safety and design constraints.

The HTTP API used by the interface is also available directly after signing in.
First obtain a token (or create an account with `POST /auth/register`):

```bash
curl -X POST http://localhost:8000/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"professor","password":"your-account-password"}'
```

For a PowerPoint deck, set `"output_format":"pptx"` in the JSON body; for a PDF,
omit it or set it to `"pdf"`. To use the concepts library, set
`"use_library":true` (the default). The response contains a `job_id`. Poll
`http://localhost:8000/status/<job_id>` until its status is `complete`, then
download the selected artifact from `http://localhost:8000/download/<job_id>`.
Add `Authorization: Bearer <access_token>` to the generate, status, and
download requests.
For a classroom deck, you can also set `"audience":"Graduate students"` and
`"duration_minutes":75`; supported audiences and the 10-180 minute duration
range are validated by the API.

## Documents, RAG, and presentations

### Build your concepts library

The web page's **Your concepts library** section accepts TXT, Markdown, PDF,
and DOCX files up to 15 MB each. Add or remove documents there. GenRep extracts
text, splits it into overlapping passages, and stores the passages and source
metadata in a local SQLite database. PDF page numbers are retained when
available; image-only scanned PDFs need OCR, which is not included. By default,
the database is `~/.genrep/knowledge/library.sqlite3`; set
`GENREP_KNOWLEDGE_DIR` to store it elsewhere. Documents are stored locally and
isolated by account within this GenRep instance. The included Docker Compose
configuration stores them in a persistent `knowledge_data` volume.

When **Use concepts library** is selected, GenRep embeds passages and the prompt
with the local `sentence-transformers/all-MiniLM-L6-v2` model and ranks passages
by vector similarity, using SQLite FTS5 as a lexical tie-breaker. FastEmbed
downloads the model on first use; embeddings and documents are stored locally.
This allows retrieval when prompts use related concepts rather than the exact
terms in the PDFs. Agents may also conduct external research, so review the
citations and verify generated claims before publication.

### Generate a presentation

Choose **PowerPoint presentation (.pptx)** before generating, then set the
learner level and class length. GenRep plans a lesson, researches authoritative
sources, and uses available browser, Python/data, and configured MCP tools when
they improve the content. The teaching storyboard is checked for objectives,
progression, activities, examples, citations, and references before it is
rendered as an editable PowerPoint.
The deck includes instructor notes for answer guidance, plus any suitable
figures the agent created. It is designed to be useful and teachable, but
instructors should review the sources, content, and timing for their course.

The API supports the same workflow:

```bash
curl -X POST http://localhost:8000/documents \
  -H 'Authorization: Bearer <access_token>' \
  -F "file=@my-concepts.pdf"

curl -X POST http://localhost:8000/generate \
  -H 'Authorization: Bearer <access_token>' \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"Create a presentation explaining my core concepts.","output_format":"pptx","use_library":true}'
```

Documents can be listed with `GET /documents` and removed with
`DELETE /documents/<document_id>`. Create an account in the web interface or
through `POST /auth/register`, then authenticate API requests with the returned
`Authorization: Bearer <access_token>` token. Each account has an isolated
document library, and report status/download endpoints enforce job ownership.
Accounts and sessions are stored in `~/.genrep/knowledge/accounts.sqlite3`.
Documents added before account support have no owner and are deliberately not
visible after this upgrade; sign in and upload those documents again.
This provides local account separation, not university SSO or institutional
deployment hardening; use HTTPS and add institutional identity, course-level
permissions, retention controls, and a privacy/security review before a shared
university deployment.

## Code map

- `app/`: agents, flows, tools, configuration, and research/teaching prompts
- `run.py`: starts the report-generator Celery worker and FastAPI server
- `report-generator/backend/main.py`: HTTP endpoints and static web app
- `report-generator/backend/auth.py`: local account and session authentication
- `report-generator/backend/tasks.py`: asynchronous generation pipeline
- `report-generator/backend/pdf_generator.py`: renders report output as PDF
- `report-generator/backend/document_library.py`: extracts, indexes, and
  retrieves local source passages
- `report-generator/backend/presentation_generator.py`: builds `.pptx` output
- `report-generator/frontend/index.html`: report prompt, status, and download UI

## Tests

After installing the requirements above, run the focused document, prompt, and
PowerPoint tests with:

```bash
PYTHONPATH=report-generator/backend python -m unittest discover \
  -s report-generator/backend/tests -v
```

## License

MIT
