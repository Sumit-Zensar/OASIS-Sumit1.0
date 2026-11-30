from __future__ import annotations

import os
import json
import math
import struct
import threading
from dataclasses import dataclass
from typing import Any
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

MODEL_ID = "qwen3-embedding:0.6b"
HUGGINGFACE_MODEL_ID = "Qwen/Qwen3-Embedding-0.6B"
EMBEDDING_DIMENSION = 1024
OLLAMA_BASE_URL = "http://127.0.0.1:11434"
QUERY_INSTRUCTION = (
    "Given a One RPG QA story or acceptance criterion, retrieve framework files "
    "that implement or verify the described user behavior."
)
QUERY_PROMPT = f"Instruct: {QUERY_INSTRUCTION}\nQuery: "
DOCUMENT_BATCH_SIZE = 8


class EmbeddingUnavailableError(RuntimeError):
    pass


@dataclass(frozen=True)
class EmbeddingMetadata:
    model_id: str
    revision: str | None
    dimensions: int
    provider: str = "ollama"


_model: Any | None = None
_model_metadata: EmbeddingMetadata | None = None
_model_provider: str | None = None
_model_lock = threading.Lock()
_inference_lock = threading.Lock()


def _provider() -> str:
    provider = os.environ.get("OASIS_EMBEDDING_PROVIDER", "ollama").strip().casefold()
    if provider not in {"ollama", "huggingface"}:
        raise EmbeddingUnavailableError(
            "OASIS_EMBEDDING_PROVIDER must be 'ollama' or 'huggingface'."
        )
    return provider


def _ollama_url() -> str:
    configured = os.environ.get("OASIS_EMBEDDING_OLLAMA_URL", OLLAMA_BASE_URL).rstrip("/")
    parsed = urlparse(configured)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise EmbeddingUnavailableError(
            "The embedding endpoint must use HTTP on this machine; remote endpoints are blocked."
        )
    return configured


def _ollama_request(path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    url = f"{_ollama_url()}{path}"
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Content-Type": "application/json"} if payload is not None else {},
        method="POST" if payload is not None else "GET",
    )
    try:
        with urlopen(request, timeout=120 if payload is not None else 10) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (OSError, URLError, TimeoutError, json.JSONDecodeError) as error:
        raise EmbeddingUnavailableError(
            f"Local Ollama embedding request failed: {error}"
        ) from error
    if not isinstance(result, dict):
        raise EmbeddingUnavailableError("Local Ollama returned an invalid embedding response.")
    return result


def _load_model() -> tuple[Any | None, EmbeddingMetadata]:
    global _model, _model_metadata, _model_provider
    provider = _provider()
    if _model_provider == provider and _model_metadata is not None:
        return _model, _model_metadata

    with _model_lock:
        if _model_provider == provider and _model_metadata is not None:
            return _model, _model_metadata
        if provider == "ollama":
            model_list = _ollama_request("/api/tags").get("models", [])
            installed = next(
                (
                    model for model in model_list
                    if model.get("name") == MODEL_ID or model.get("model") == MODEL_ID
                ),
                None,
            )
            if installed is None:
                raise EmbeddingUnavailableError(
                    f"Local embedding model {MODEL_ID} is not installed. Run "
                    f"'ollama pull {MODEL_ID}' and retry."
                )
            _model = None
            _model_metadata = EmbeddingMetadata(
                model_id=MODEL_ID,
                revision=installed.get("digest"),
                dimensions=EMBEDDING_DIMENSION,
                provider=provider,
            )
        else:
            os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
            try:
                from sentence_transformers import SentenceTransformer

                model = SentenceTransformer(
                    HUGGINGFACE_MODEL_ID,
                    device="cpu",
                    trust_remote_code=False,
                )
            except Exception as error:
                raise EmbeddingUnavailableError(
                    f"Could not load local Hugging Face model {HUGGINGFACE_MODEL_ID}: {error}"
                ) from error

            transformer = model[0]
            auto_model = getattr(transformer, "auto_model", None)
            config = getattr(auto_model, "config", None)
            revision = getattr(config, "_commit_hash", None)
            dimensions = int(model.get_sentence_embedding_dimension() or 0)
            if dimensions != EMBEDDING_DIMENSION:
                raise EmbeddingUnavailableError(
                    f"Embedding model {HUGGINGFACE_MODEL_ID} returned {dimensions} dimensions; "
                    f"expected {EMBEDDING_DIMENSION}."
                )
            _model = model
            _model_metadata = EmbeddingMetadata(
                model_id=HUGGINGFACE_MODEL_ID,
                revision=revision,
                dimensions=dimensions,
                provider=provider,
            )
        _model_provider = provider
        return _model, _model_metadata


def embedding_metadata() -> EmbeddingMetadata:
    return _load_model()[1]


def _serialize_vectors(vectors: list[list[float]]) -> list[bytes]:
    serialized = []
    for vector in vectors:
        if len(vector) != EMBEDDING_DIMENSION or not all(
            math.isfinite(value) for value in vector
        ):
            raise EmbeddingUnavailableError(
                "Embedding provider returned an invalid vector shape or non-finite value."
            )
        serialized.append(struct.pack(f"{EMBEDDING_DIMENSION}f", *vector))
    return serialized


def _embed_with_ollama(
    texts: list[str],
    *,
    query: bool,
) -> list[bytes]:
    inputs = [
        f"{QUERY_PROMPT}{text}" if query else text
        for text in texts
    ]
    with _inference_lock:
        result = _ollama_request(
            "/api/embed",
            {"model": MODEL_ID, "input": inputs, "truncate": True},
        )
    vectors = result.get("embeddings")
    if not isinstance(vectors, list) or len(vectors) != len(inputs):
        raise EmbeddingUnavailableError(
            "Local Ollama returned an unexpected batch embedding response."
        )
    return _serialize_vectors(vectors)


def embed_documents(texts: list[str]) -> tuple[list[bytes], EmbeddingMetadata]:
    model, metadata = _load_model()
    if not texts:
        return [], metadata
    try:
        if metadata.provider == "ollama":
            return _embed_with_ollama(texts, query=False), metadata
        with _inference_lock:
            vectors = model.encode(
                texts,
                batch_size=DOCUMENT_BATCH_SIZE,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        return _serialize_vectors(vectors.tolist()), metadata
    except EmbeddingUnavailableError:
        raise
    except Exception as error:
        raise EmbeddingUnavailableError(
            f"Could not embed local framework evidence with {MODEL_ID}: {error}"
        ) from error


def embed_query(text: str) -> tuple[bytes, EmbeddingMetadata]:
    model, metadata = _load_model()
    try:
        if metadata.provider == "ollama":
            return _embed_with_ollama([text], query=True)[0], metadata
        with _inference_lock:
            vector = model.encode(
                [text],
                prompt=QUERY_PROMPT,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        return _serialize_vectors(vector.tolist())[0], metadata
    except EmbeddingUnavailableError:
        raise
    except Exception as error:
        raise EmbeddingUnavailableError(
            f"Could not embed the local retrieval query with {MODEL_ID}: {error}"
        ) from error
