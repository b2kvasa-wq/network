"""Adaptive Dual-Path Hybrid RAG Engine (Modules M1-M8) for System 1 (Brain)."""

from __future__ import annotations

import json
import math
import re
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.config import X733_METADATA

try:  # Optional accelerated libraries; pure-Python math fallback runs if absent
    import numpy as np  # type: ignore
    from rank_bm25 import BM25Okapi  # type: ignore
    from sklearn.feature_extraction.text import TfidfVectorizer  # type: ignore
    from sklearn.metrics.pairwise import cosine_similarity  # type: ignore

    _HAS_SKLEARN = True
except ImportError:
    _HAS_SKLEARN = False

_TOKEN_RE = re.compile(r"[a-z0-9_.\-]+")
_ALARM_RE = re.compile(
    r"\b(LINK-DOWN-001|PKT-DROP-002|LAT-HIGH-003|CONG-Q-004|DNS-TIMEOUT-005|"
    r"DHCP-EXHAUST-006|BGP-ROUTE-FLAP-007|IF-ADMIN-DOWN-009|CFG-MTU-MISMATCH-010)\b",
    re.IGNORECASE,
)

_SYNONYM_MAP: dict[str, list[str]] = {
    "mtu": ["1472", "900", "blackhole", "fragment", "df"],
    "ping": ["icmp", "packet", "loss", "timeout", "rtt"],
    "slow": ["latency", "delay", "bufferbloat", "450ms", "jitter"],
    "dns": ["port 53", "hostname", "resolution", "servfail"],
    "dhcp": ["lease", "pool", "67", "68", "exhausted"],
    "route": ["ip_forward", "bgp", "forwarding", "unreachable", "hop"],
    "port": ["8080", "telecom0", "down", "connection refused", "interface"],
    "congestion": ["256kbit", "rate", "jitter", "saturation", "queue"],
}


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _terms_with_bigrams(text: str) -> list[str]:
    tokens = _tokenize(text)
    bigrams = [f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1)]
    return tokens + bigrams


class _PureBM25:
    """Lightweight BM25Okapi implementation with zero external dependencies."""

    def __init__(self, corpus: list[list[str]], k1: float = 1.5, b: float = 0.75) -> None:
        self._corpus = corpus
        self._k1 = k1
        self._b = b
        self._n = len(corpus)
        self._avgdl = sum(len(d) for d in corpus) / max(1, self._n)
        self._doc_freqs: list[Counter[str]] = [Counter(d) for d in corpus]
        df: Counter[str] = Counter()
        for counts in self._doc_freqs:
            for term in counts:
                df[term] += 1
        self._idf = {
            term: math.log((self._n - freq + 0.5) / (freq + 0.5) + 1.0)
            for term, freq in df.items()
        }

    def get_scores(self, query_tokens: list[str]) -> list[float]:
        scores: list[float] = []
        for idx, doc_counts in enumerate(self._doc_freqs):
            dl = len(self._corpus[idx])
            norm = 1.0 - self._b + self._b * (dl / max(1.0, self._avgdl))
            total = 0.0
            for q in query_tokens:
                tf = doc_counts.get(q, 0)
                if tf == 0:
                    continue
                idf = self._idf.get(q, 0.0)
                total += idf * ((tf * (self._k1 + 1.0)) / (tf + self._k1 * norm))
            scores.append(total)
        return scores


class _PureTfidfCosine:
    """Sublinear TF-IDF unigram+bigram cosine similarity with zero dependencies."""

    def __init__(self, docs: list[str]) -> None:
        n_docs = len(docs)
        doc_terms = [_terms_with_bigrams(d) for d in docs]
        df: Counter[str] = Counter()
        for terms in doc_terms:
            for t in set(terms):
                df[t] += 1
        self._idf = {t: math.log((1 + n_docs) / (1 + f)) + 1.0 for t, f in df.items()}
        self._doc_vecs = [self._vectorize(terms) for terms in doc_terms]

    def _vectorize(self, terms: list[str]) -> dict[str, float]:
        counts = Counter(terms)
        vec: dict[str, float] = {}
        norm_sq = 0.0
        for term, cnt in counts.items():
            if term not in self._idf:
                continue
            w = (1.0 + math.log(cnt)) * self._idf[term]
            vec[term] = w
            norm_sq += w * w
        norm = math.sqrt(norm_sq) or 1.0
        return {k: v / norm for k, v in vec.items()}

    def similarities(self, query: str) -> list[float]:
        q_vec = self._vectorize(_terms_with_bigrams(query))
        if not q_vec:
            return [0.0] * len(self._doc_vecs)
        return [
            sum(q_w * d_vec.get(term, 0.0) for term, q_w in q_vec.items())
            for d_vec in self._doc_vecs
        ]


@dataclass(frozen=True)
class KnowledgeChunk:
    """M3: 3-way structured chunk (header, symptom, remediation, or ticket)."""

    chunk_id: str
    source_id: str
    source_type: str  # "manual" or "ticket"
    chunk_kind: str   # "alarm_header" | "symptom" | "remediation" | "ticket"
    alarm_code: str
    vendor: str
    osi_layer: str
    title: str
    text: str


class HybridRAGEngine:
    """Offline-ready Adaptive RAG engine combining BM25, Dense TF-IDF Vectors, and RRF."""

    def __init__(self, kb_dir: Path, abstention_threshold: float = 0.55) -> None:
        self._kb_dir = kb_dir
        self._abstention_threshold = abstention_threshold
        self._manuals: dict[str, dict[str, Any]] = {}
        self._tickets_by_alarm: dict[str, list[dict[str, Any]]] = {}
        self._chunks: list[KnowledgeChunk] = []
        self._load_knowledge_base()
        self._build_indices()

    def _load_knowledge_base(self) -> None:
        manuals_path = self._kb_dir / "vendor_manuals.json"
        tickets_path = self._kb_dir / "past_tickets.json"

        manuals = json.loads(manuals_path.read_text(encoding="utf-8"))
        tickets = json.loads(tickets_path.read_text(encoding="utf-8"))

        for entry in manuals:
            code = entry["alarm_code"]
            self._manuals[code] = entry
            for kind, field in (
                ("alarm_header", "alarm_header"),
                ("symptom", "symptom"),
                ("remediation", "remediation"),
            ):
                self._chunks.append(
                    KnowledgeChunk(
                        chunk_id=f"{entry['doc_id']}#{kind}",
                        source_id=entry["doc_id"],
                        source_type="manual",
                        chunk_kind=kind,
                        alarm_code=code,
                        vendor=entry["vendor"],
                        osi_layer=entry["osi_layer"],
                        title=entry["title"],
                        text=f"{code} {entry['title']} {entry['vendor']} {entry[field]}",
                    )
                )

        for ticket in tickets:
            code = ticket["alarm_code"]
            self._tickets_by_alarm.setdefault(code, []).append(ticket)
            self._chunks.append(
                KnowledgeChunk(
                    chunk_id=f"{ticket['ticket_id']}#ticket",
                    source_id=ticket["ticket_id"],
                    source_type="ticket",
                    chunk_kind="ticket",
                    alarm_code=code,
                    vendor=ticket["vendor"],
                    osi_layer=X733_METADATA.get(code, {}).get("osi_layer", "Unknown"),
                    title=f"Past Ticket {ticket['ticket_id']} ({ticket['node']})",
                    text=(
                        f"{ticket['ticket_id']} {code} {ticket['node']} "
                        f"{ticket['symptom']} {ticket['root_cause']} {ticket['fix_steps']}"
                    ),
                )
            )

    def _build_indices(self) -> None:
        tokenized = [_tokenize(c.text) for c in self._chunks]
        texts = [c.text for c in self._chunks]
        if _HAS_SKLEARN:
            self._bm25 = BM25Okapi(tokenized)
            self._vectorizer = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
            self._tfidf_matrix = self._vectorizer.fit_transform(texts)
        else:
            self._bm25 = _PureBM25(tokenized)
            self._pure_vec = _PureTfidfCosine(texts)

    def _score_query(self, query: str) -> tuple[list[float], list[float]]:
        tokens = _tokenize(query)
        if _HAS_SKLEARN:
            bm25_scores = self._bm25.get_scores(tokens).tolist() if tokens else [0.0] * len(self._chunks)
            q_vec = self._vectorizer.transform([query])
            vec_scores = cosine_similarity(q_vec, self._tfidf_matrix).ravel().tolist()
            return bm25_scores, vec_scores
        bm25_scores = self._bm25.get_scores(tokens) if tokens else [0.0] * len(self._chunks)
        vec_scores = self._pure_vec.similarities(query)
        return bm25_scores, vec_scores

    def _rewrite_queries(self, query: str, cli_context: str = "") -> list[str]:
        """M4 + M2: Expand query with technical synonyms and live CLI diagnostic output."""
        combined = f"{query} {cli_context}".strip()
        queries = [combined]
        lower = combined.lower()
        expansions: list[str] = []
        for key, words in _SYNONYM_MAP.items():
            if key in lower:
                expansions.extend(words)
        if expansions:
            queries.append(f"{combined} {' '.join(expansions)}")
        return queries

    def _hybrid_search_rrf(
        self, queries: list[str], top_k: int = 5, rrf_k: int = 60
    ) -> list[tuple[KnowledgeChunk, float]]:
        """M5: Hybrid BM25 + Vector search fused via Reciprocal Rank Fusion (K=60)."""
        rrf_scores: dict[int, float] = {}
        max_sim_by_idx: dict[int, float] = {}
        base_bm25: list[float] = [0.0] * len(self._chunks)

        for q_idx, q in enumerate(queries):
            bm25_scores, vec_scores = self._score_query(q)
            if q_idx == 0:
                base_bm25 = bm25_scores

            bm25_order = sorted(range(len(bm25_scores)), key=lambda i: bm25_scores[i], reverse=True)
            vec_order = sorted(range(len(vec_scores)), key=lambda i: vec_scores[i], reverse=True)

            for rank, idx in enumerate(bm25_order[:10], start=1):
                if bm25_scores[idx] > 0:
                    rrf_scores[idx] = rrf_scores.get(idx, 0.0) + 1.0 / (rrf_k + rank)

            for rank, idx in enumerate(vec_order[:10], start=1):
                if vec_scores[idx] > 0.05:
                    rrf_scores[idx] = rrf_scores.get(idx, 0.0) + 1.0 / (rrf_k + rank)
                max_sim_by_idx[idx] = max(max_sim_by_idx.get(idx, 0.0), float(vec_scores[idx]))

        ranked = sorted(rrf_scores.items(), key=lambda item: item[1], reverse=True)[:top_k]
        if not ranked:
            return []

        results: list[tuple[KnowledgeChunk, float]] = []
        for idx, rrf_val in ranked:
            vec_sim = max_sim_by_idx.get(idx, 0.0)
            bm25_hit = 1.0 if base_bm25[idx] > 0 else 0.0
            conf = min(0.97, 0.35 * bm25_hit + 0.60 * min(1.0, vec_sim * 1.9) + min(0.20, rrf_val * 4.0))
            results.append((self._chunks[idx], round(conf, 3)))
        return results

    def diagnose(
        self,
        alarm_code: str | None = None,
        symptom_query: str = "",
        cli_context: str = "",
        source_node: str = "CoreRouter-B (192.168.1.20)",
    ) -> dict[str, Any]:
        """M1 + M6 + M8: Adaptive diagnosis returning structured JSON with verified citations."""
        start_ns = time.perf_counter_ns()

        resolved_code = alarm_code.upper() if alarm_code and alarm_code.upper() in self._manuals else None
        if not resolved_code and not cli_context.strip():
            match = _ALARM_RE.search(symptom_query)
            if match:
                resolved_code = match.group(1).upper()

        if resolved_code and not cli_context.strip():
            manual = self._manuals[resolved_code]
            tickets = self._tickets_by_alarm.get(resolved_code, [])
            citations = [
                {
                    "source_id": manual["doc_id"],
                    "source_type": "manual",
                    "vendor": manual["vendor"],
                    "title": manual["title"],
                    "excerpt": manual["alarm_header"],
                }
            ]
            for t in tickets[:2]:
                citations.append(
                    {
                        "source_id": t["ticket_id"],
                        "source_type": "ticket",
                        "vendor": t["vendor"],
                        "title": f"Resolved Ticket {t['ticket_id']} ({t['node']})",
                        "excerpt": f"{t['root_cause']} Fix: {t['fix_steps']}",
                    }
                )
            elapsed_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000, 2)
            return {
                "alarm_code": resolved_code,
                "title": manual["title"],
                "osi_layer": manual["osi_layer"],
                "source_node": source_node,
                "root_cause": tickets[0]["root_cause"] if tickets else manual["alarm_header"],
                "symptom_summary": manual["symptom"],
                "fix_steps": _split_steps(manual["remediation"]),
                "cli_commands": manual["cli_commands"],
                "auto_heal_available": True,
                "confidence": 0.96,
                "abstained": False,
                "path_used": "FAST_PATH_CATALOG",
                "latency_ms": elapsed_ms,
                "citations": citations,
            }

        base_query = f"{resolved_code or ''} {symptom_query}".strip()
        queries = self._rewrite_queries(base_query, cli_context)
        hits = self._hybrid_search_rrf(queries, top_k=5)
        elapsed_ms = round((time.perf_counter_ns() - start_ns) / 1_000_000, 2)

        if not hits or hits[0][1] < self._abstention_threshold:
            top_conf = hits[0][1] if hits else 0.0
            return {
                "alarm_code": resolved_code or "UNKNOWN-ANOMALY",
                "title": "Insufficient Confidence — Manual Triage Required",
                "osi_layer": "Unknown",
                "source_node": source_node,
                "root_cause": (
                    f"RAG confidence ({top_conf:.2f}) is below the {self._abstention_threshold:.2f} safety threshold. "
                    "Abstaining to avoid suggesting an unverified fix."
                ),
                "symptom_summary": symptom_query or "Unclassified symptom",
                "fix_steps": [
                    "Run diagnostic CLI commands ('show faults', 'show interface', 'show route', 'show tc') to enrich context.",
                    "Inspect System 2 (Error Controller) logs/fault_audit.log before manual intervention.",
                ],
                "cli_commands": ["show faults", "show interface", "show route", "show tc"],
                "auto_heal_available": False,
                "confidence": round(top_conf, 3),
                "abstained": True,
                "path_used": "HYBRID_RRF_ABSTAINED",
                "latency_ms": elapsed_ms,
                "citations": [],
            }

        top_chunk, top_conf = hits[0]
        matched_code = top_chunk.alarm_code
        manual = self._manuals[matched_code]
        tickets = self._tickets_by_alarm.get(matched_code, [])

        seen_ids: set[str] = set()
        citations: list[dict[str, str]] = []
        for chunk, score in hits:
            if chunk.source_id in seen_ids:
                continue
            seen_ids.add(chunk.source_id)
            citations.append(
                {
                    "source_id": chunk.source_id,
                    "source_type": chunk.source_type,
                    "vendor": chunk.vendor,
                    "title": f"{chunk.title} (score {score:.2f})",
                    "excerpt": chunk.text[:220],
                }
            )

        return {
            "alarm_code": matched_code,
            "title": manual["title"],
            "osi_layer": manual["osi_layer"],
            "source_node": source_node,
            "root_cause": tickets[0]["root_cause"] if tickets else manual["alarm_header"],
            "symptom_summary": manual["symptom"],
            "fix_steps": _split_steps(manual["remediation"]),
            "cli_commands": manual["cli_commands"],
            "auto_heal_available": True,
            "confidence": round(min(0.95, max(top_conf, 0.72 if resolved_code else top_conf)), 3),
            "abstained": False,
            "path_used": "HYBRID_RRF_CLI_ENRICHED" if cli_context.strip() else "HYBRID_RRF",
            "latency_ms": elapsed_ms,
            "citations": citations,
        }


def _split_steps(remediation_text: str) -> list[str]:
    parts = re.split(r"\s*\d+\.\s+", remediation_text.strip())
    return [p.strip().rstrip(".") + "." for p in parts if p.strip()]
