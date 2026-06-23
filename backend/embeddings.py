from __future__ import annotations

import hashlib
import math
import re
from typing import Any

from .llm import LLMProvider


LOCAL_EMBEDDING_MODEL = "local-hash-v1"
LOCAL_EMBEDDING_DIMENSION = 128


def content_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", errors="ignore")).hexdigest()


def _feature_terms(text: str) -> list[str]:
    text = text or ""
    terms: list[str] = []
    for token in re.findall(r"[A-Za-z][A-Za-z0-9+#./-]{1,}", text):
        terms.append(token.lower())
    for seq in re.findall(r"[\u4e00-\u9fff]+", text):
        if len(seq) <= 8:
            terms.append(seq)
        for size in (2, 3, 4):
            if len(seq) >= size:
                terms.extend(seq[i : i + size] for i in range(0, len(seq) - size + 1))
    return terms[:512]


def _local_embedding(text: str, dimension: int = LOCAL_EMBEDDING_DIMENSION) -> list[float]:
    vector = [0.0] * dimension
    for term in _feature_terms(text):
        digest = hashlib.blake2b(term.encode("utf-8"), digest_size=8).digest()
        number = int.from_bytes(digest, "big")
        index = number % dimension
        sign = 1.0 if ((number >> 8) & 1) else -1.0
        weight = 1.0 + min(2.0, len(term) / 8)
        vector[index] += sign * weight
    return normalize(vector)


def normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    if not norm:
        return vector
    return [round(value / norm, 8) for value in vector]


def cosine(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if not left_norm or not right_norm:
        return 0.0
    return sum(a * b for a, b in zip(left, right)) / (left_norm * right_norm)


def preferred_embedding_model() -> str:
    provider = LLMProvider()
    if provider.enabled and provider.embedding_model:
        return provider.embedding_model
    return LOCAL_EMBEDDING_MODEL


def embed_texts(texts: list[str], *, force_local: bool = False, timeout: float | None = 20) -> tuple[list[list[float]], dict[str, Any]]:
    if not force_local:
        provider = LLMProvider()
        result = provider.embed_texts(texts, timeout=timeout)
        if result.vectors:
            dimension = len(result.vectors[0]) if result.vectors else 0
            return (
                [normalize(vector) for vector in result.vectors],
                {
                    "model": result.model,
                    "provider": result.provider,
                    "dimension": dimension,
                    "used_remote": True,
                },
            )
    vectors = [_local_embedding(text) for text in texts]
    return (
        vectors,
        {
            "model": LOCAL_EMBEDDING_MODEL,
            "provider": "local",
            "dimension": LOCAL_EMBEDDING_DIMENSION,
            "used_remote": False,
        },
    )
