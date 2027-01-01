"""Hybrid search: FTS5 (BM25) + local ONNX embeddings (cosine) fused with Reciprocal Rank Fusion.
Keyword hits are the filter; meaning-only hits appear just when no keyword matches and the similarity is high."""
import re
import threading
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np

from .db import HASHTAG_RE, extract_hashtags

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


# ---------- boolean / phrase queries ----------
# Grammar: OR < AND (or just a space) < NOT / -x < ( ... ). Nodes: ("word", [tokens]) ("phrase", text) ("tag", name)
# ("and"|"or", [nodes]) ("not", node). Returns None when the query uses no quote/operator (plain search, unchanged).
_TOKEN_RE = re.compile(r'"([^"]*)"|([()])|([^\s()"]+)')
MAX_TERMS, MAX_DEPTH = 32, 8


def _lex(q: str) -> list[tuple[str, str]]:
    q = q[:400]
    out, n = [], 0
    for m in _TOKEN_RE.finditer(q):
        if m.group(1) is not None:
            t = " ".join(m.group(1).split()).lower()
            if t:
                out.append(("phrase", t))
        elif m.group(2):
            out.append((m.group(2), m.group(2)))
        else:
            w = m.group(3)
            if w in ("AND", "OR", "NOT"):
                out.append((w, w))
                continue
            if w == "-" and q[m.end():m.end() + 1] == '"':  # -"exact phrase"
                out.append(("NOT", "-"))
                continue
            neg = w.startswith("-") and len(w) > 1
            if neg:
                out.append(("NOT", "-"))
                w = w[1:]
            if w.startswith("#") and (tg := extract_hashtags(w)) and HASHTAG_RE.fullmatch(w):
                out.append(("tag", tg[0]))
            elif toks := re.findall(r"\w+", w):
                out.append(("word", toks))
            elif neg:
                out.pop()  # "-" followed by punctuation only: nothing to negate
        n += 1
        if n >= MAX_TERMS:
            break
    return out


def parse_boolean(q: str):
    """Parse a quoted/operator query into an expression tree, or None for a plain query (or one with nothing usable)."""
    toks = _lex(q)
    if not any(k in ("phrase", "AND", "OR", "NOT") for k, _ in toks):
        return None
    pos = 0

    def peek():
        return toks[pos][0] if pos < len(toks) else None

    def atom(depth):
        nonlocal pos
        while peek() == ")":  # stray close paren
            pos += 1
        k = peek()
        if k == "NOT":
            pos += 1
            x = atom(depth)
            return ("not", x) if x else None
        if k == "(":
            pos += 1
            x = expr(depth + 1) if depth < MAX_DEPTH else None
            if peek() == ")":
                pos += 1
            return x
        if k in ("word", "phrase", "tag"):
            pos += 1
            return (k, toks[pos - 1][1])
        return None

    def conj(depth):
        nonlocal pos
        parts = []
        while True:
            if peek() == "AND":
                pos += 1
                continue
            if peek() in (None, "OR", ")"):
                break
            before = pos
            x = atom(depth)
            if x:
                parts.append(x)
            elif pos == before:
                pos += 1  # never stall on a token that yields nothing
        return parts[0] if len(parts) == 1 else ("and", parts) if parts else None

    def expr(depth):
        nonlocal pos
        parts = []
        while True:
            x = conj(depth)
            if x:
                parts.append(x)
            if peek() == "OR":
                pos += 1
            else:
                break
        return parts[0] if len(parts) == 1 else ("or", parts) if parts else None

    tree = None
    while pos < len(toks):
        x = expr(0)
        tree = x if tree is None else ("and", [tree, x]) if x else tree
        pos += 1 if pos < len(toks) else 0  # skip an unmatched ")"
    return tree


def positive_text(node) -> str:
    """Words and phrases not under a NOT, for ranking only."""
    k = node[0]
    if k == "word":
        return " ".join(node[1])
    if k == "phrase":
        return node[1]
    if k in ("and", "or"):
        return " ".join(positive_text(c) for c in node[1])
    return ""


def boolean_search(repo, embedder, uid: int, tree, filters: dict, limit=50, offset=0) -> list[int]:
    """Every result satisfies the expression (SQL filter); keyword rank and meaning only order those stashes."""
    allowed = repo.bool_ids(uid, tree, filters)
    if not allowed:
        return []
    pos_q, keep = positive_text(tree).strip(), set(allowed)
    lex = [i for i in (repo.fts_ids(uid, fts_match(pos_q), filters, 1000) if fts_match(pos_q) else []) if i in keep]
    lex += [i for i in allowed if i not in set(lex)]
    sem = _semantic(repo, embedder, uid, pos_q, filters, True, keep) if pos_q else []
    return rrf([lex, sem])[offset:offset + limit]


def rrf(rankings: list[list[int]], k: int = 60) -> list[int]:
    score: dict[int, float] = {}
    for r in rankings:
        for pos, i in enumerate(r):
            score[i] = score.get(i, 0) + 1 / (k + pos + 1)
    return sorted(score, key=lambda i: -score[i])


def _semantic(repo, embedder, uid, q, filters, strict, allowed=None) -> list[int]:
    try:
        ids, mat = repo.embedding_matrix(uid, filters)
        if not ids:
            return []
        qv = embedder.embed_query(q[:500])
        if mat.shape[1] != len(qv):
            ids, mat = repo.embedding_matrix(uid, filters, len(qv))
        if not ids:
            return []
        sims = mat @ qv
        order = [i for i in np.argsort(-sims) if allowed is None or ids[i] in allowed][:50]
        if not order:
            return []
        cut = max(STRICT_SEMANTIC_MIN_SIM, sims[order[0]] - SEMANTIC_TOP_MARGIN) if strict else SEMANTIC_MIN_SIM
        return [ids[i] for i in order if sims[i] >= cut]
    except Exception:  # embedding model unavailable (offline first run): degrade to keyword-only
        return []


def hybrid_search(repo, embedder, uid: int, q: str, filters: dict, limit=50, offset=0, semantic=True, strict=False) -> list[int]:
    lex = repo.fts_ids(uid, fts_match(q), filters) if fts_match(q) else []
    sem = _semantic(repo, embedder, uid, q, filters, strict) if semantic else []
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
    masked = re.sub(r'"[^"]*"', lambda m: "_" * len(m.group()), query)  # a date phrase inside quotes is literal text
    for ph in PHRASES:
        m = re.search(rf"\b{ph}\b", masked, re.I)
        if m:
            return (query[:m.start()] + query[m.end():]).strip(), ph
    return query, None
