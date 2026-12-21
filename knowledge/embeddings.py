"""Local embeddings and reranking with fastembed (optional extra `embeddings`): multilingual ONNX models,
downloaded to data/models/fastembed on first use (Hugging Face's client resumes a cut download). Called
from a worker thread only: never on the event loop."""

import threading

from core.paths import DATA_DIR

LOCAL_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"  # 0.22 GB, 384 dimensions
RERANK_MODEL = "BAAI/bge-reranker-v2-m3-int8"  # 0.57 GB, multilingual, Apache-2.0
BATCH = 32
_encoders: dict = {}
_lock = threading.Lock()


def model_key(role) -> str:
    """The name vectors are stored under, "" without embeddings. A local model's never equals a
    server's, so vectors of two models are never compared."""
    if role.local:
        return f"local:{role.model or LOCAL_MODEL}"
    return role.model if role.url and role.model else ""


def _model(name: str, kind: str):
    """Raises ImportError without fastembed, RuntimeError while another thread loads a model."""
    encoder = _encoders.get(name)
    if encoder is None:
        # Not blocking: a turn that arrives during the first download searches without it instead
        # of tying up a worker thread.
        if not _lock.acquire(blocking=False):
            raise RuntimeError("model loading")
        try:
            if (encoder := _encoders.get(name)) is None:
                if kind == "rerank":
                    from fastembed.rerank.cross_encoder import TextCrossEncoder as make
                else:
                    from fastembed import TextEmbedding as make
                encoder = _encoders[name] = make(name, cache_dir=str(DATA_DIR / "models" / "fastembed"))
        finally:
            _lock.release()
    return encoder


def embed_local(model: str, texts: list[str]) -> list[list[float]]:
    return [v.tolist() for v in _model(model, "embed").embed(texts, batch_size=BATCH)]


def rerank_local(query: str, texts: list[str]) -> list[float]:
    """A cross-encoder score per text (higher: more relevant): it reads the query and the passage together."""
    return [float(s) for s in _model(RERANK_MODEL, "rerank").rerank(query, texts, batch_size=BATCH)]
