"""Profile-scoped episodic memory with deterministic local embeddings."""

import hashlib
import json
import math
import re
from datetime import datetime, timezone

from hiretrail.config import GEMINI_API_KEY
from hiretrail.memory.database import atomic_transaction, initialize_db, connect_db


_EMBEDDING_DIMENSIONS = 128
_SOURCE_TYPES = {"feedback", "decision", "job_outcome"}


def _normalized_vector(values):
    magnitude = math.sqrt(sum(value * value for value in values))
    if not magnitude:
        return [0.0] * len(values)
    return [value / magnitude for value in values]


def _local_embedding(text):
    """Hash token and character-ngram features into a normalized vector."""
    vector = [0.0] * _EMBEDDING_DIMENSIONS
    tokens = re.findall(r"[a-z0-9]+", text.casefold())

    def add_feature(feature, weight):
        digest = hashlib.blake2b(
            feature.encode("utf-8"), digest_size=8
        ).digest()
        index = int.from_bytes(digest, "big") % _EMBEDDING_DIMENSIONS
        sign = -1.0 if digest[0] & 1 else 1.0
        vector[index] += sign * weight

    for token in tokens:
        add_feature("token:" + token, 2.5)
        padded = "^" + token + "$"
        for size in (2, 3, 4):
            for index in range(max(1, len(padded) - size + 1)):
                ngram = padded[index:index + size]
                if len(ngram) == size:
                    add_feature(f"ngram:{size}:{ngram}", 0.35)

    for left, right in zip(tokens, tokens[1:]):
        add_feature(f"pair:{left}:{right}", 1.0)

    return _normalized_vector(vector)


def compute_embedding(text: str, use_live_api: bool = False) -> list[float]:
    """Compute a deterministic 128-d local vector, optionally using Gemini."""
    if not isinstance(text, str):
        raise ValueError("Embedding text must be a string.")

    if use_live_api and GEMINI_API_KEY:
        try:
            from google import genai

            client = genai.Client(api_key=GEMINI_API_KEY)
            response = client.models.embed_content(
                model="text-embedding-004",
                contents=text,
            )
            values = response.embeddings[0].values
            vector = [float(value) for value in values]
            if not vector or not all(math.isfinite(value) for value in vector):
                raise ValueError("Embedding API returned an invalid vector.")
            return _normalized_vector(vector)
        except Exception:
            return _local_embedding(text)

    return _local_embedding(text)


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Return cosine similarity, or zero for incompatible or zero vectors."""
    if not isinstance(vec_a, list) or not isinstance(vec_b, list):
        raise ValueError("Cosine similarity inputs must be lists.")
    if len(vec_a) != len(vec_b):
        return 0.0
    if not vec_a:
        return 0.0
    if any(
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        for value in vec_a + vec_b
    ):
        raise ValueError("Cosine similarity vectors must contain finite numbers.")

    dot = sum(left * right for left, right in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(value * value for value in vec_a))
    norm_b = math.sqrt(sum(value * value for value in vec_b))
    if not norm_a or not norm_b:
        return 0.0
    return max(-1.0, min(1.0, dot / (norm_a * norm_b)))


def store_episodic_memory(
    profile_id,
    source_type,
    source_id,
    memory_text,
    job_id=None,
    metadata=None,
    use_live_api=False,
):
    """Store an episode once for its profile, source type, and source ID."""
    for value, label in (
        (profile_id, "Profile ID"),
        (source_id, "Source ID"),
        (memory_text, "Memory text"),
    ):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{label} cannot be empty.")
    profile_id = profile_id.strip()
    source_id = source_id.strip()
    memory_text = memory_text.strip()
    if source_type not in _SOURCE_TYPES:
        raise ValueError("Unsupported episodic memory source type.")
    if job_id is not None and (
        not isinstance(job_id, str) or not job_id.strip()
    ):
        raise ValueError("Job ID must be non-empty text or None.")
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise ValueError("Episodic memory metadata must be a dictionary.")

    initialize_db()
    embedding = compute_embedding(memory_text, use_live_api=use_live_api)
    with atomic_transaction() as connection:
        connection.execute("""
            INSERT OR IGNORE INTO episodic_embeddings (
                profile_id, source_type, source_id, job_id, memory_text,
                metadata_json, embedding_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            profile_id,
            source_type,
            source_id,
            job_id.strip() if job_id else None,
            memory_text,
            json.dumps(metadata, ensure_ascii=False),
            json.dumps(embedding),
            datetime.now(timezone.utc).isoformat(),
        ))
        row = connection.execute("""
            SELECT id FROM episodic_embeddings
            WHERE profile_id = ? AND source_type = ? AND source_id = ?
        """, (profile_id, source_type, source_id)).fetchone()

    if row is None:
        raise RuntimeError("The episodic memory could not be persisted.")
    return row[0]


def recall_similar_episodes(
    profile_id,
    query_text,
    top_k=3,
    min_score=0.25,
    use_live_api=False,
):
    """Return the closest profile-owned episodes above the score threshold."""
    if not isinstance(profile_id, str) or not profile_id.strip():
        raise ValueError("Profile ID cannot be empty.")
    if not isinstance(query_text, str) or not query_text.strip():
        raise ValueError("Query text cannot be empty.")
    if not isinstance(top_k, int) or isinstance(top_k, bool) or top_k < 1:
        raise ValueError("top_k must be a positive integer.")
    if (
        isinstance(min_score, bool)
        or not isinstance(min_score, (int, float))
        or not math.isfinite(min_score)
        or not -1.0 <= min_score <= 1.0
    ):
        raise ValueError("min_score must be between -1 and 1.")

    initialize_db()
    query_embedding = compute_embedding(
        query_text, use_live_api=use_live_api
    )
    with connect_db() as connection:
        rows = connection.execute("""
            SELECT id, source_type, source_id, job_id, memory_text,
                   metadata_json, embedding_json, created_at
            FROM episodic_embeddings
            WHERE profile_id = ?
            ORDER BY id DESC
        """, (profile_id.strip(),)).fetchall()

    episodes = []
    for row in rows:
        similarity = cosine_similarity(
            query_embedding,
            json.loads(row[6]),
        )
        if similarity < min_score:
            continue
        episodes.append({
            "id": row[0],
            "source_type": row[1],
            "source_id": row[2],
            "job_id": row[3],
            "memory_text": row[4],
            "metadata": json.loads(row[5]),
            "created_at": row[7],
            "similarity_score": similarity,
        })

    episodes.sort(
        key=lambda item: (-item["similarity_score"], -item["id"])
    )
    return episodes[:top_k]
