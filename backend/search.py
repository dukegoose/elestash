"""Hybrid search: FTS5 (BM25) + local ONNX embeddings (cosine) fused with Reciprocal Rank Fusion.
Keyword hits are the filter; meaning-only hits appear just when no keyword matches and the similarity is high."""
import re
import threading
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np

# Measured on bge-small: unrelated notes score 0.42-0.66 against any query, true meaning matches 0.70+.
# shortcut: fixed cutoffs tuned for bge-small; revisit if the model changes.
SEMANTIC_MIN_SIM = 0.45  # AI assistant retrieval keeps the broader set of related notes
STRICT_SEMANTIC_MIN_SIM = 0.65
SEMANTIC_TOP_MARGIN = 0.03  # a meaning-only hit must also be this close to the best match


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
        return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-12)

    def embed_query(self, q: str) -> np.ndarray:
        v = np.array(list(self._model().query_embed([q])), dtype=np.float32)
        return (v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-12))[0]


def fts_match(q: str) -> str:
    toks = re.findall(r"\w+", q)[:16]
    return " OR ".join(f'"{t}"*' for t in toks)


def rrf(rankings: list[list[int]], k: int = 60) -> list[int]:
    score: dict[int, float] = {}
    for r in rankings:
        for pos, i in enumerate(r):
            score[i] = score.get(i, 0) + 1 / (k + pos + 1)
    return sorted(score, key=lambda i: -score[i])


def hybrid_search(repo, embedder, uid: int, q: str, filters: dict, limit=50, offset=0, semantic=True, strict=False) -> list[int]:
    lex = repo.fts_ids(uid, fts_match(q), filters) if fts_match(q) else []
    sem: list[int] = []
    q = q[:500]
    try:
        ids, mat = repo.embedding_matrix(uid, filters) if semantic else ([], None)
        if ids:
            qv = embedder.embed_query(q)
            if mat.shape[1] != len(qv):
                ids, mat = repo.embedding_matrix(uid, filters, len(qv))
        if ids:
            sims = mat @ qv
            order = np.argsort(-sims)[:50]
            cut = max(STRICT_SEMANTIC_MIN_SIM, sims[order[0]] - SEMANTIC_TOP_MARGIN) if strict else SEMANTIC_MIN_SIM
            sem = [ids[i] for i in order if sims[i] >= cut]
    except Exception:  # embedding model unavailable (offline first run): degrade to keyword-only
        sem = []
    if strict and lex:  # a keyword match is a filter: meaning only re-ranks those notes, it never adds unrelated ones
        sem = [i for i in sem if i in set(lex)]
    return rrf([lex, sem])[offset:offset + limit]


# ---------- natural date phrases ----------
PHRASES = ["last 30 days", "last 7 days", "this month", "this week", "yesterday", "today"]


def date_range(phrase: str, now: datetime | None = None, tz: str = "UTC") -> tuple[str, str] | None:
    """Return (start_iso, end_iso) in UTC for a supported phrase, else None."""
    try:
        z = ZoneInfo(tz) if tz else timezone.utc
    except (ZoneInfoNotFoundError, ValueError):
        z = timezone.utc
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


def parse_date_bounds(start: str | None, end: str | None, tz: str = "UTC") -> tuple[str | None, str | None]:
    """YYYY-MM-DD local days -> UTC [start, end) ISO bounds; the whole end day is included."""
    def day(v):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            raise ValueError(f"invalid date '{v}', expected YYYY-MM-DD")
        return date.fromisoformat(v)
    a, b = (day(v) if v else None for v in (start, end))
    if a and b and b < a:
        raise ValueError("end date cannot be before start date")
    try:
        z = ZoneInfo(tz or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        z = timezone.utc
    f = lambda d: datetime(d.year, d.month, d.day, tzinfo=z).astimezone(timezone.utc).isoformat(timespec="seconds")
    return (f(a) if a else None), (f(b + timedelta(days=1)) if b else None)


def extract_date_phrase(query: str) -> tuple[str, str | None]:
    """Strip a trailing/embedded date phrase from a query: 'invoices last 7 days' -> ('invoices', 'last 7 days')."""
    for ph in PHRASES:
        m = re.search(rf"\b{ph}\b", query, re.I)
        if m:
            return (query[:m.start()] + query[m.end():]).strip(), ph
    return query, None
