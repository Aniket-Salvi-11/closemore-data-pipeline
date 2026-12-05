# archive/

Old and one-off files, kept for reference. Nothing here is used by the server, the tests or the tools.
The scripts were written to run from the project root, so they may need path changes to run from here.

| Folder | What | Why it is archived |
|---|---|---|
| `old_pipeline/` | The first ingestion pipeline: S3 upload -> AWS Lambda (`Dockerfile`, `lambda_handler.py`, `pipeline_core.py`, `requirements.txt`), `process_s3_bucket.py` (+ `_deploy` copy), the early chunkers `chunk_pdf.py` / `chunk_pdf_v9.py`, `embed_chunks.py`, `store_vectors.py`, query scripts, and the "Act 1 / Act 2" demo scripts | Replaced by indexing inside the AI service (`copilot_docs.py`). The one chunker still in use is `pdf_chunker.py` in the project root (same functions as `chunk_pdf_v9.py`). |
| `experiments/` | AWS Bedrock model tests, a model-server test with a hard-coded address, the first evaluation harness and its questions, an old SQL question list | Bedrock was not chosen; the evaluation harness uses the old index and model. `rag_compare.py` replaced it. |
| `checks/` | One-off checks of the CRM database, the demo data and the AWS permissions | Ran once during setup; their findings are in `reports/`. |
| `reports/` | Outputs of those checks, an old diff, the previous `schema.json` | Reference only. `build_schema.py --apply` writes a new `schema_old.json` in the root when it replaces `schema.json`. |
| `pdfs/` | Test and sample PDFs (not in git: `*.pdf` is ignored) | Local only. The customer PDFs are the documents behind the RAG test questions. |
