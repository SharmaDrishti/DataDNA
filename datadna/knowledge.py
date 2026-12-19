"""Incident retrieval with local embeddings and PostgreSQL search."""
import hashlib
import os
import re
from functools import lru_cache

import numpy as np
from sqlalchemy import select, text

from datadna.contracts import SCENARIOS
from datadna.db import history

SIGNATURES = {
    "duplicate_transactions": ("Settlement retry posted the same payment twice; duplicate ledger entries inflated booked revenue.",
                               "Remove confirmed duplicate rows and rebuild the settlement export, finance report and BI aggregates."),
    "payment_reconciliation": ("Order and payment totals disagree after partial settlement.",
                               "Restore settled amount from the baseline and rerun order-to-payment reconciliation."),
    "geographic_shipping": ("Carrier location reported a remote fulfillment region and impossible shipping distance.",
                            "Restore shipment coordinates and recompute regional routing metrics."),
    "pipeline_delay": ("Upstream pipeline event arrived after its SLA, leaving warehouse revenue stale.",
                       "Replay delayed events from the original source and verify downstream refresh."),
    "schema_change": ("Payment payload renamed a critical field and the ETL validation rejected it.",
                      "Restore the supported schema and replay the rejected payloads against the contract."),
}


@lru_cache(maxsize=1)
def local_encoder(path):
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(path, local_files_only=True, device="cpu")


def embed(value):
    path = os.getenv("SENTENCE_MODEL_PATH")
    if path:
        encoded = local_encoder(path).encode(value, normalize_embeddings=True)
        if len(encoded) != 384:
            raise ValueError("Use a local 384-dimensional sentence-transformer model")
        return encoded.tolist()
    aliases = {"duplicate": "repeat", "duplicated": "repeat", "retry": "repeat", "twice": "repeat",
               "financial": "finance", "transactions": "payment", "transaction": "payment",
               "settlement": "payment", "ledger": "payment", "geographically": "shipping",
               "customer": "identity", "nullable": "missing", "null": "missing"}
    words = [aliases.get(word, word.rstrip("s")) for word in re.findall(r"[a-z0-9]+", value.lower())
             if word not in {"the", "a", "and", "of", "after", "from", "for", "it", "its"}]
    result = np.zeros(384)
    for feature in words + [" ".join(pair) for pair in zip(words, words[1:])]:
        b = hashlib.blake2b(feature.encode(), digest_size=8).digest()
        result[int.from_bytes(b, "big") % len(result)] += 1 if b[0] & 1 else -1
    return (result / max(1, np.linalg.norm(result))).tolist()


def vector_literal(values):
    return "[" + ",".join(f"{v:.8g}" for v in values) + "]"


def save(connection, identity, title, description, resolution):
    embedding = embed(title + " " + description)
    if connection.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    statement = insert(history).values(id=identity, title=title, description=description,
                                       resolution=resolution, embedding=embedding)
    result = connection.execute(statement.on_conflict_do_nothing(index_elements=["id"]))
    if result.rowcount and connection.dialect.name == "postgresql":
        connection.execute(text("UPDATE incident_history SET vector_data=CAST(:v AS vector) WHERE id=:id"),
                           {"v": vector_literal(embedding), "id": identity})


def seed(connection):
    for failure, (title, _) in SCENARIOS.items():
        description, resolution = SIGNATURES.get(failure.value, (
            f"A synthetic {title.lower()} incident was reproduced against the commerce baseline.",
            "Restore the source overlay from its clean baseline, rebuild downstream projections and reconcile totals.",
        ))
        save(connection, f"catalog-{failure.value}", title, description, resolution)


def search(connection, query, limit=5, mode="similarity", exclude=""):
    query = query.strip()
    if not query:
        return []
    vector = embed(query) if mode == "similarity" else []
    if mode == "similarity" and not any(vector):
        return []
    if connection.dialect.name == "postgresql":
        args = {"q": query, "v": vector_literal(vector), "lim": limit, "exclude": exclude}
        if mode == "text":
            sql = """SELECT id,title,description,resolution, greatest(
                ts_rank(search_doc,websearch_to_tsquery('english',:q)),similarity(title,:q)) AS score
                FROM incident_history WHERE id<>:exclude AND
                (search_doc @@ websearch_to_tsquery('english',:q) OR title % :q)
                ORDER BY score DESC,id LIMIT :lim"""
        else:
            sql = """SELECT id,title,description,resolution,1-(vector_data <=> CAST(:v AS vector)) AS score
                FROM incident_history WHERE vector_data IS NOT NULL AND id<>:exclude
                ORDER BY vector_data <=> CAST(:v AS vector) LIMIT :lim"""
        return [dict(row) for row in connection.execute(text(sql), args).mappings()]
    vector = np.asarray(vector)
    rows = []
    for row in connection.execute(select(history).where(history.c.id != exclude)).mappings():
        if mode == "text":
            haystack = (row["title"] + " " + row["description"]).lower()
            score = sum(word in haystack for word in query.lower().split()) / len(query.split())
            if not score:
                continue
        else:
            score = float(np.dot(vector, row["embedding"]))
        rows.append({k: v for k, v in row.items() if k != "embedding"} | {"score": score})
    return sorted(rows, key=lambda row: (-row["score"], row["id"]))[:limit]
