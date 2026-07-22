# RAG Academic Assistant

A document question-answering service that answers **only** from official campus documents,
with citations down to the page number.

Full walkthrough, architecture, and the reasoning behind every design decision:
see **HANDBOOK.pdf** in this folder.

---

## Quick start

Assumes Ollama, Qdrant, PostgreSQL and a Groq API key are already available.

```bat
:: 1. Virtual environment
python -m venv venv
venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt

:: 2. Pull the embedding model
ollama pull bge-m3

:: 3. Configuration
copy .env.example .env
:: then open .env and fill in GROQ_API_KEY and the PostgreSQL credentials

:: 4. Create the logging database (skip if you set REKAM_AKTIF=0)
:: psql -U root -c "CREATE DATABASE asisten_log;"

:: 5. Run
python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Then open:

| URL | Purpose |
|---|---|
| http://127.0.0.1:8000/ | Upload documents |
| http://127.0.0.1:8000/asisten | Chat (end users) |
| http://127.0.0.1:8000/chat | Chat with scores (debugging) |
| http://127.0.0.1:8000/docs | API reference |

Upload a PDF on the first page, then ask a question on `/asisten`.

---

## Demo script (about 30 minutes)

1. **Show the problem.** Ask a question before uploading anything. The assistant says it does
   not know instead of inventing an answer.
2. **Upload a document.** Watch the progress bar; point out the chunk count and the extraction
   quality report.
3. **Ask a question with a numbered list**, for example the requirements for a thesis defence.
   Show that every item is present and every fact carries a page citation.
4. **Ask something out of scope**, such as a cooking recipe. Show that it is refused in about
   1 second, without calling the LLM at all.
5. **Open `/chat`** to reveal the similarity score and the retrieved chunks behind the answer.
6. **Open `/api/statistik`** to show token usage, including hidden reasoning tokens.
7. **Import the n8n workflow** from `n8n/` and call the webhook with curl.

---

## Layout

```
app/
  main.py          FastAPI endpoints and orchestration
  ingestion.py     PDF extraction, cleaning, structure-aware chunking
  pencarian.py     hybrid dense + BM25 search, RRF fusion, relevance gate
  jawaban.py       prompts and Groq calls
  rekam.py         PostgreSQL logging with token accounting
  templates/       three HTML pages, no build step required
n8n/               two importable workflows
data/              put your PDFs here
```

Source identifiers and comments are Indonesian. Appendix B of the handbook has a glossary.

---

## Notes

- `.env` is gitignored. Never commit API keys.
- `--host 0.0.0.0` is required if n8n runs in Docker and needs to reach this service.
- Logging is optional. Set `REKAM_AKTIF=0` and the application runs normally without it.
