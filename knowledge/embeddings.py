"""Local embeddings and reranking with fastembed (optional extra `embeddings`): multilingual ONNX models in
data/models/fastembed. The installer downloads the reranker; the embeddings model comes on first use (Hugging
Face's client resumes a cut download). Called from a worker thread only: never on the event loop."""

import threading
from pathlib import Path

from core.paths import DATA_DIR

LOCAL_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"  # 0.22 GB, 384 dimensions
RERANK_MODEL = "BAAI/bge-reranker-v2-m3-int8"  # 0.57 GB, multilingual
RERANK_REPO, RERANK_REVISION = "onnx-community/bge-reranker-v2-m3-ONNX", "6f5ff65298512715a1e669753bc754d2bc8f367b"
# Under data/models: where fastembed itself used to put it, so that it is not downloaded again.
RERANK_FOLDER = Path("fastembed", f"models--{RERANK_REPO.replace('/', '--')}", "snapshots", RERANK_REVISION)
RERANK_FILE = "onnx/model_int8.onnx"
BATCH = 32
_encoders: dict = {}
_lock = threading.Lock()


def model_key(role) -> str:
    """The name vectors are stored under, "" without embeddings. A local model's never equals a
    server's, so vectors of two models are never compared."""
    if role.local:
        return f"local:{role.model or LOCAL_MODEL}"
    return role.model if role.url and role.model else ""


def rerank_ready() -> bool:
    return (DATA_DIR / "models" / RERANK_FOLDER / RERANK_FILE).is_file()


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
                models = DATA_DIR / "models"
                folder = str(models / RERANK_FOLDER) if kind == "rerank" else None  # given: nothing is downloaded
                encoder = _encoders[name] = make(name, cache_dir=str(models / "fastembed"), specific_model_path=folder)
        finally:
            _lock.release()
    return encoder


def embed_local(model: str, texts: list[str]) -> list[list[float]]:
    return [v.tolist() for v in _model(model, "embed").embed(texts, batch_size=BATCH)]


def rerank_local(query: str, texts: list[str]) -> list[float]:
    """A cross-encoder score per text (higher: more relevant): it reads the query and the passage together."""
    return [float(s) for s in _model(RERANK_MODEL, "rerank").rerank(query, texts, batch_size=BATCH)]
