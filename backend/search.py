"""Hybrid search: FTS5 (BM25) + local ONNX embeddings (cosine) fused with Reciprocal Rank Fusion."""
import re
import threading
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np

SEMANTIC_MIN_SIM = 0.45  # shortcut: fixed cutoff tuned for bge-small; revisit if the model changes


class Embedder:
    """Lazy fastembed wrapper (ONNX, CPU). The model is only loaded on first use."""

    def __init__(self, model_name: str, cache_dir):
        self.model_name, self.cache_dir = model_name, str(cache_dir)
        self._m = None
        self._lock = threading.Lock()

    @property
    def ready(self) -> bool:
        return self._m is not None

    def _model(self):
        with self._lock:
            if self._m is None:
                from fastembed import TextEmbedding
                self._m = TextEmbedding(self.model_name, cache_dir=self.cache_dir)
            return self._m

    def embed(self, texts: list[str]) -> np.ndarray:
        v = np.array(list(self._model().passage_embed(texts)), dtype=np.float32)
        return v / np.linalg.norm(v, axis=1, keepdims=True)

    def embed_query(self, q: str) -> np.ndarray:
        v = np.array(list(self._model().query_embed([q])), dtype=np.float32)
        return (v / np.linalg.norm(v, axis=1, keepdims=True))[0]


def fts_match(q: str) -> str:
    toks = re.findall(r"\w+", q)
    return " OR ".join(f'"{t}"*' for t in toks)


def rrf(rankings: list[list[int]], k: int = 60) -> list[int]:
    score: dict[int, float] = {}
    for r in rankings:
        for pos, i in enumerate(r):
            score[i] = score.get(i, 0) + 1 / (k + pos + 1)
    return sorted(score, key=lambda i: -score[i])


def hybrid_search(repo, embedder, uid: int, q: str, filters: dict, limit=50, offset=0) -> list[int]:
    lex = repo.fts_ids(uid, fts_match(q), filters) if fts_match(q) else []
    sem: list[int] = []
    rows = repo.embedding_rows(uid, filters)
    if rows:
        try:
            qv = embedder.embed_query(q)
            ids = [r[0] for r in rows]
            sims = np.stack([r[1] for r in rows]) @ qv
            order = np.argsort(-sims)[:50]
            sem = [ids[i] for i in order if sims[i] >= SEMANTIC_MIN_SIM]
        except Exception:  # embedding model unavailable (offline first run): degrade to keyword-only
            sem = []
    return rrf([lex, sem])[offset:offset + limit]


# ---------- natural date phrases ----------
PHRASES = ["last 30 days", "last 7 days", "this month", "this week", "yesterday", "today"]


def date_range(phrase: str, now: datetime | None = None, tz: str = "UTC") -> tuple[str, str] | None:
    """Return (start_iso, end_iso) in UTC for a supported phrase, else None."""
    z = ZoneInfo(tz) if tz else timezone.utc
    now = (now or datetime.now(timezone.utc)).astimezone(z)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    p = phrase.strip().lower()
    if p == "today":
        a, b = day, day + timedelta(days=1)
    elif p == "yesterday":
        a, b = day - timedelta(days=1), day
    elif p == "this week":
        a = day - timedelta(days=day.weekday())
        b = a + timedelta(days=7)
    elif p == "last 7 days":
        a, b = now - timedelta(days=7), now + timedelta(seconds=1)
    elif p == "this month":
        a = day.replace(day=1)
        b = (a + timedelta(days=32)).replace(day=1)
    elif p == "last 30 days":
        a, b = now - timedelta(days=30), now + timedelta(seconds=1)
    else:
        return None
    f = lambda d: d.astimezone(timezone.utc).isoformat(timespec="seconds")
    return f(a), f(b)


def extract_date_phrase(query: str) -> tuple[str, str | None]:
    """Strip a trailing/embedded date phrase from a query: 'invoices last 7 days' -> ('invoices', 'last 7 days')."""
    for ph in PHRASES:
        m = re.search(rf"\b{ph}\b", query, re.I)
        if m:
            return (query[:m.start()] + query[m.end():]).strip(), ph
    return query, None
