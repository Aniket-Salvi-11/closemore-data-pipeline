"""resources.py -- loaded once at start-up (split from server.py, unchanged): the embedding model, the SQL schema the
model may see (only the tables the RBAC SQL guard allows), and the S3 Vectors client.
server.py hands the model and the client to copilot_docs (docs.configure, an RBAC line that stays in server.py)."""
import json

import boto3
from sentence_transformers import SentenceTransformer

import copilot_rbac as rbac
import schema_format
from config import log, EMBED_MODEL, SCHEMA_PATH, AWS_REGION

log.info("Loading embedding model for RAG retrieval...")
embed_model = SentenceTransformer(EMBED_MODEL)

def _allowed_schema(schema, allowed):
    """Only the tables the RBAC SQL guard allows (rbac.ALLOWED_TABLES). The model is never shown a table it cannot use."""
    if not allowed:
        return schema
    allowed = {str(t).lower() for t in allowed}
    return {t: info for t, info in schema.items() if t.lower() in allowed}


with open(SCHEMA_PATH, encoding="utf-8") as f:
    schema_dict = _allowed_schema(json.load(f), getattr(rbac, "ALLOWED_TABLES", None))
log.info(f"SQL schema: {len(schema_dict)} tables the RBAC guard allows: {', '.join(sorted(schema_dict))}")
schema_str = schema_format.format_schema(schema_dict)       # compact text for the SQL prompt

s3vectors = boto3.client("s3vectors", region_name=AWS_REGION)
