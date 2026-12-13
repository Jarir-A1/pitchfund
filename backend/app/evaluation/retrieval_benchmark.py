"""Retrieval benchmark: which chunk window and retrieval mode find the evidence a marker
would cite, with the embedding model PitchFund runs in production? (IR 3.7.2, SPEC 4.6)

Run:
    uv run python -m app.evaluation.retrieval_benchmark
(writes app/evaluation/results/retrieval_benchmark.md and .json; the evaluation lab shows the .json)
Add other embedding models for comparison with --models (the production model is always
included); the saved results describe the PRODUCTION model and settings.

Data (tests/fixtures/rag/): a 4-criterion rubric with level bands, two realistic student
proposals (~1,300-1,500 words; one with textbook headings, one with informal headings and
vocabulary that does NOT repeat the rubric's words) and labels.json, which lists for every
(proposal, criterion) the passages a marker would quote as evidence.

Method: exactly what the Judge does at scoring time, but in memory so it needs no
database. Each proposal is chunked with the PRODUCTION chunker (rag.chunking.chunk_proposal),
each criterion is queried with the Judge's own query ("<title>. <descriptor>",
services.judge), and the chunks are ranked by

    vector   cosine similarity of fastembed embeddings (numpy)
    lexical  Okapi BM25 (k1 = 1.5, b = 0.75), a stand-in for PostgreSQL ts_rank_cd
    hybrid   Reciprocal Rank Fusion of the two (k = settings.rrf_k), as in rag.retrieval

A chunk is RELEVANT to a labelled passage if it contains at least half of the passage's
characters. Metrics, averaged over the (proposal, criterion) queries:

    Recall@k  share of the labelled passages covered by the top-k chunks (k = 1, 3 and the
              production top_k, settings.retrieval_top_k)
    MRR       1 / rank of the first relevant chunk (0 if none in the ranking)

Query instruction study: BGE models were trained with "Represent this sentence for
searching relevant passages: " in front of short queries, which fastembed does not add.
The study ranks with and without it, for the long criterion queries and for SHORT queries
(the criterion title alone, standing in for a student's question to the Coach), at the
production window. rag.embeddings adds it only if it does not hurt.

Student questions study: the Coach's Ask mode searches the team's proposal with a short
question ("When do we break even?"), not a criterion descriptor. Three questions per
criterion (QUESTIONS) are ranked against the same labelled passages, at the production
window, in all three modes. services.coach uses the mode that wins here
(QUESTION_RETRIEVAL_MODE).

Limitations (stated in the report): 8 queries is a small sample, so the table supports a
choice of settings, not general claims; BM25 approximates but is not identical to
PostgreSQL's ranking.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import time
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from app.config import BACKEND_DIR, settings
from app.rag.chunking import Chunk, chunk_proposal
from app.rag.embeddings import BGE_QUERY_INSTRUCTION
from app.rag.rubric_parser import build_canonical, parse_rubric
from app.rag.text import normalize_text

FIXTURES = BACKEND_DIR / "tests" / "fixtures" / "rag"
# Saved results ship with the app (and the Docker image), so the evaluation lab can show them.
RESULTS_DIR = Path(__file__).resolve().parent / "results"
PRODUCTION_MODEL = settings.embedding_model
MODELS: tuple[str, ...] = (PRODUCTION_MODEL,)
WINDOWS = ((700, 120), (350, 60), (250, 50))
MODES = ("vector", "lexical", "hybrid")
CANDIDATES = 30          # each retriever proposes this many chunks before fusion (as in production)
MIN_PASSAGE_OVERLAP = 0.5
MAX_TEXT_SHARE = 0.6     # a configuration whose top-3 returns more of the proposal is not selective
TOP_K = settings.retrieval_top_k

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an and are as at be by for from has have in is it its of on or that the their this to was were will with "
    "we our us you your they them he she his her i not no but if so than then there these those which who what".split()
)


# =============================================================================
# Data
# =============================================================================
@dataclass(frozen=True)
class Query:
    proposal: str
    criterion: str
    text: str                              # the Judge's query: "<title>. <descriptor>"
    title: str                             # a short query: the criterion title alone
    passages: tuple[tuple[int, int], ...]  # spans in the proposal text


def load_fixtures(folder: Path = FIXTURES) -> tuple[dict[str, str], list[Query]]:
    """(proposal texts by name, queries). Fails loudly if a label is not verbatim."""
    labels = json.loads((folder / "labels.json").read_text(encoding="utf-8"))
    parsed = parse_rubric((folder / labels["rubric"]).read_text(encoding="utf-8"))
    canonical, blocks = build_canonical(parsed.criteria)
    # The production query (services.judge._load_criteria): title + the canonical descriptor.
    criterion_query = {
        b["code"]: (c.title, f"{c.title}. {canonical[b['descriptor_start']:b['descriptor_end']]}")
        for c, b in zip(parsed.criteria, blocks, strict=True)
    }

    proposals: dict[str, str] = {}
    queries: list[Query] = []
    for name, entry in labels["proposals"].items():
        text = normalize_text((folder / entry["file"]).read_text(encoding="utf-8"))
        proposals[name] = text
        for code, passages in entry["relevant"].items():
            spans = []
            for passage in passages:
                start = text.find(normalize_text(passage))
                if start < 0:
                    raise ValueError(f"label for {name}/{code} is not verbatim in the proposal: {passage[:60]!r}")
                spans.append((start, start + len(normalize_text(passage))))
            title, query = criterion_query[code]
            queries.append(Query(name, code, query, title, tuple(spans)))
    return proposals, queries


# =============================================================================
# Retrievers
# =============================================================================
def tokens(text: str) -> list[str]:
    return [t for t in _WORD.findall(text.lower()) if t not in _STOP]


class BM25:
    """Okapi BM25 over one proposal's chunks (k1 = 1.5, b = 0.75)."""

    def __init__(self, documents: list[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.docs = [Counter(tokens(d)) for d in documents]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.avg = (sum(self.lengths) / len(self.lengths)) if self.lengths else 0.0
        self.k1, self.b = k1, b
        n = len(self.docs)
        df: Counter[str] = Counter()
        for doc in self.docs:
            df.update(doc.keys())
        self.idf = {term: math.log((n - f + 0.5) / (f + 0.5) + 1) for term, f in df.items()}

    def scores(self, query: str) -> list[float]:
        terms = set(tokens(query))
        out = []
        for doc, length in zip(self.docs, self.lengths, strict=True):
            score = 0.0
            for term in terms:
                tf = doc.get(term, 0)
                if tf:
                    norm = tf + self.k1 * (1 - self.b + self.b * length / (self.avg or 1))
                    score += self.idf[term] * tf * (self.k1 + 1) / norm
            out.append(score)
        return out


def rank(scores: list[float]) -> list[int]:
    """Indices best first; ties keep document order (as the SQL does)."""
    return sorted(range(len(scores)), key=lambda i: (-scores[i], i))


def rrf(rankings: list[list[int]], k: int) -> list[int]:
    fused: dict[int, float] = {}
    for ranking in rankings:
        for position, index in enumerate(ranking[:CANDIDATES], start=1):
            fused[index] = fused.get(index, 0.0) + 1.0 / (k + position)
    return sorted(fused, key=lambda i: (-fused[i], i))


class Embedder:
    def __init__(self, name: str) -> None:
        from fastembed import TextEmbedding

        self.name = name
        self.model = TextEmbedding(name, cache_dir=settings.embedding_cache_dir)
        self.seconds = 0.0
        self.count = 0

    def _unit(self, vectors: list[Any]) -> np.ndarray:
        matrix = np.array(vectors, dtype=np.float32)
        return matrix / np.linalg.norm(matrix, axis=1, keepdims=True)

    def passages(self, texts: list[str]) -> np.ndarray:
        start = time.perf_counter()
        out = self._unit(list(self.model.passage_embed(texts)))
        self.seconds += time.perf_counter() - start
        self.count += len(texts)
        return out

    def query(self, text: str, instruction: str = "") -> np.ndarray:
        return self._unit(list(self.model.query_embed(instruction + text)))[0]


# =============================================================================
# Metrics
# =============================================================================
def relevant_chunks(chunks: list[Chunk], span: tuple[int, int]) -> set[int]:
    start, end = span
    need = MIN_PASSAGE_OVERLAP * (end - start)
    return {i for i, c in enumerate(chunks) if min(end, c.char_end) - max(start, c.char_start) >= need}


def score_query(ranking: list[int], chunks: list[Chunk], query: Query) -> dict[str, float]:
    per_passage = [relevant_chunks(chunks, span) for span in query.passages]
    any_relevant = set().union(*per_passage)

    def recall(k: int) -> float:
        top = set(ranking[:k])
        return sum(1 for rel in per_passage if rel & top) / len(per_passage)

    first = next((pos for pos, idx in enumerate(ranking, start=1) if idx in any_relevant), None)
    # How much of the proposal the top-3 chunks hand to the Judge. Large windows reach a
    # high recall simply by returning most of the document, which defeats retrieval.
    covered: set[int] = set()
    for idx in ranking[:3]:
        covered.update(range(chunks[idx].char_start, chunks[idx].char_end))
    share = len(covered) / max(1, max(c.char_end for c in chunks))
    return {
        "recall@1": recall(1), "recall@3": recall(3), "recall@k": recall(TOP_K),
        "mrr": 1.0 / first if first else 0.0, "text@3": share,
    }


@dataclass
class Row:
    model: str
    window: int
    overlap: int
    mode: str
    recall_at_1: float
    recall_at_3: float
    recall_at_k: float
    mrr: float
    text_share_at_3: float
    chunks_per_proposal: float
    queries: int


def _mean(scores: list[dict[str, float]], key: str) -> float:
    return round(sum(s[key] for s in scores) / len(scores), 3)


def _row(model: str, window: int, overlap: int, mode: str, scores: list[dict[str, float]], chunks: float) -> Row:
    return Row(
        model, window, overlap, mode, _mean(scores, "recall@1"), _mean(scores, "recall@3"), _mean(scores, "recall@k"),
        _mean(scores, "mrr"), _mean(scores, "text@3"), round(chunks, 1), len(scores),
    )


def _rankings(query_vector: np.ndarray, vectors: np.ndarray, bm25: BM25, query_text: str) -> dict[str, list[int]]:
    vector_rank = rank((vectors @ query_vector).tolist())
    lexical_rank = rank(bm25.scores(query_text))
    return {"vector": vector_rank, "lexical": lexical_rank, "hybrid": rrf([vector_rank, lexical_rank], settings.rrf_k)}


# =============================================================================
# The benchmark
# =============================================================================
def evaluate(models: tuple[str, ...] = MODELS, windows: tuple[tuple[int, int], ...] = WINDOWS) -> dict[str, Any]:
    models = (PRODUCTION_MODEL, *[m for m in models if m != PRODUCTION_MODEL])
    proposals, queries = load_fixtures()
    rows: list[Row] = []
    timings: dict[str, float] = {}
    lexical_done: set[tuple[int, int]] = set()
    instruction_study: dict[str, Any] | None = None
    question_study: dict[str, Any] | None = None
    for model_name in models:
        embedder = Embedder(model_name)
        for window, overlap in windows:
            chunked = {name: chunk_proposal(text, window, overlap) for name, text in proposals.items()}
            vectors = {name: embedder.passages([c.text for c in chunks]) for name, chunks in chunked.items()}
            bm25 = {name: BM25([c.text for c in chunks]) for name, chunks in chunked.items()}
            results: dict[str, list[dict[str, float]]] = {mode: [] for mode in MODES}
            for query in queries:
                chunks = chunked[query.proposal]
                rankings = _rankings(embedder.query(query.text), vectors[query.proposal], bm25[query.proposal], query.text)
                for mode, ranking in rankings.items():
                    results[mode].append(score_query(ranking, chunks, query))
            avg_chunks = sum(len(c) for c in chunked.values()) / len(chunked)
            for mode in MODES:
                if mode == "lexical":
                    if (window, overlap) in lexical_done:
                        continue  # BM25 does not depend on the embedding model
                    lexical_done.add((window, overlap))
                rows.append(_row("-" if mode == "lexical" else model_name, window, overlap, mode, results[mode], avg_chunks))
            if model_name == PRODUCTION_MODEL and (window, overlap) == _production_window():
                instruction_study = _instruction_study(embedder, queries, chunked, vectors, bm25)
                question_study = _question_study(embedder, queries, chunked, vectors, bm25)
        timings[model_name] = round(1000 * embedder.seconds / max(1, embedder.count), 2)

    production_rows = [r for r in rows if r.model in (PRODUCTION_MODEL, "-")]
    # Only configurations that stay SELECTIVE (top-3 hands over at most MAX_TEXT_SHARE of the
    # proposal) compete; otherwise "send the whole document" would always win.
    selective = [r for r in production_rows if r.text_share_at_3 <= MAX_TEXT_SHARE] or production_rows
    best = max(selective, key=lambda r: (r.mrr + r.recall_at_3, r.recall_at_1))
    window, overlap = _production_window()
    production = next(
        (r for r in rows if (r.model, r.window, r.overlap, r.mode) == (PRODUCTION_MODEL, window, overlap, settings.retrieval_mode)),
        None,
    )
    return {
        "rows": [asdict(r) for r in rows],
        "best": asdict(best),
        "production": {
            "model": PRODUCTION_MODEL,
            "window": window,
            "overlap": overlap,
            "mode": settings.retrieval_mode,
            "top_k": TOP_K,
            "rrf_k": settings.rrf_k,
            "row": asdict(production) if production else None,
        },
        "query_instruction": instruction_study,
        "student_questions": question_study,
        "embedding_ms_per_chunk": timings,
        "queries": len(queries),
        "top_k": TOP_K,
        "proposal_words": {name: len(text.split()) for name, text in proposals.items()},
        "rrf_k": settings.rrf_k,
    }


def _production_window() -> tuple[int, int]:
    return settings.proposal_chunk_tokens, settings.proposal_chunk_overlap


def _instruction_study(
    embedder: Embedder,
    queries: list[Query],
    chunked: dict[str, list[Chunk]],
    vectors: dict[str, np.ndarray],
    bm25: dict[str, BM25],
) -> dict[str, Any]:
    """Rank the production window with and without the BGE query instruction, for the long
    criterion queries and for short (title-only) queries."""
    rows: list[dict[str, Any]] = []
    for kind in ("criterion", "short"):
        for instruction in ("", BGE_QUERY_INSTRUCTION):
            results: dict[str, list[dict[str, float]]] = {mode: [] for mode in ("vector", "hybrid")}
            for query in queries:
                text = query.text if kind == "criterion" else query.title
                rankings = _rankings(embedder.query(text, instruction), vectors[query.proposal], bm25[query.proposal], text)
                for mode in results:
                    results[mode].append(score_query(rankings[mode], chunked[query.proposal], query))
            for mode, scores in results.items():
                rows.append(
                    {
                        "queries": kind,
                        "instruction": bool(instruction),
                        "mode": mode,
                        "recall_at_1": _mean(scores, "recall@1"),
                        "recall_at_3": _mean(scores, "recall@3"),
                        "recall_at_k": _mean(scores, "recall@k"),
                        "mrr": _mean(scores, "mrr"),
                    }
                )

    def quality(kind: str, instruction: bool) -> float:
        # MRR + Recall@3 + Recall@top_k (what the Judge is actually shown), vector and hybrid.
        picked = [r for r in rows if r["queries"] == kind and r["instruction"] == instruction]
        return round(sum(r["mrr"] + r["recall_at_3"] + r["recall_at_k"] for r in picked), 3)

    helps_short = quality("short", True) >= quality("short", False)
    return {
        "instruction": BGE_QUERY_INSTRUCTION,
        "window": list(_production_window()),
        "rows": rows,
        "short_queries_not_hurt": helps_short,
        "criterion_queries_not_hurt": quality("criterion", True) >= quality("criterion", False),
    }


# Questions a student might ask the Coach about one criterion (the Ask mode's queries).
QUESTIONS: dict[str, tuple[str, ...]] = {
    "C1": ("Is our market size estimate convincing?", "Who are our target customers and is that clear enough?",
           "How can we improve our market analysis?"),
    "C2": ("Are our revenue and cost numbers realistic?", "When do we break even?",
           "How can we make our financial projection stronger?"),
    "C3": ("Does our team have the right skills for this?", "Is our day-to-day operations plan clear?",
           "What is weak in our team and operations section?"),
    "C4": ("Have we covered the main risks?", "What happens if our supplier fails?",
           "How can we improve our risk section?"),
}


def _question_study(
    embedder: Embedder,
    queries: list[Query],
    chunked: dict[str, list[Chunk]],
    vectors: dict[str, np.ndarray],
    bm25: dict[str, BM25],
) -> dict[str, Any]:
    """Rank the production window for student-style questions, in every mode."""
    results: dict[str, list[dict[str, float]]] = {mode: [] for mode in MODES}
    for query in queries:
        for question in QUESTIONS.get(query.criterion, ()):
            rankings = _rankings(embedder.query(question), vectors[query.proposal], bm25[query.proposal], question)
            for mode, ranking in rankings.items():
                results[mode].append(score_query(ranking, chunked[query.proposal], query))
    rows = [
        {
            "mode": mode,
            "recall_at_1": _mean(scores, "recall@1"),
            "recall_at_3": _mean(scores, "recall@3"),
            "recall_at_k": _mean(scores, "recall@k"),
            "mrr": _mean(scores, "mrr"),
        }
        for mode, scores in results.items()
        if scores
    ]
    best = max(rows, key=lambda r: (r["mrr"] + r["recall_at_3"], r["recall_at_1"]))
    return {"window": list(_production_window()), "queries": len(results["vector"]), "rows": rows, "best_mode": best["mode"]}


# =============================================================================
# Report
# =============================================================================
def to_markdown(result: dict[str, Any]) -> str:
    k = result.get("top_k", TOP_K)
    production = result["production"]
    lines = [
        "# Retrieval benchmark",
        "",
        "Generated by `uv run python -m app.evaluation.retrieval_benchmark` (see the module docstring for the method).",
        "",
        f"* Production: **{production['model']}, {production['window']}/{production['overlap']} tokens, "
        f"{production['mode']}, top_k = {production['top_k']}** (the settings the Judge uses).",
        f"* Queries: {result['queries']} (2 proposals x 4 rubric criteria), each the Judge's own query "
        "(\"<title>. <descriptor>\"); proposal lengths "
        + ", ".join(f"{name}: {words} words" for name, words in result["proposal_words"].items()),
        f"* Relevance: a chunk covers a labelled passage if it holds at least {int(MIN_PASSAGE_OVERLAP * 100)}% of it.",
        "* Text in top-3: share of the proposal the three best chunks hand to the Judge (lower = more selective).",
        f"* Hybrid = Reciprocal Rank Fusion, k = {result['rrf_k']}; lexical = BM25 (same for every model).",
        "",
        f"| Model | Window / overlap (tokens) | Mode | Recall@1 | Recall@3 | Recall@{k} | MRR | Text in top-3 | Chunks per proposal |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in result["rows"]:
        lines.append(
            f"| {r['model']} | {r['window']} / {r['overlap']} | {r['mode']} | {r['recall_at_1']:.3f} | "
            f"{r['recall_at_3']:.3f} | {r['recall_at_k']:.3f} | {r['mrr']:.3f} | {r['text_share_at_3']:.0%} | "
            f"{r['chunks_per_proposal']} |"
        )
    best = result["best"]
    lines += [
        "",
        "Embedding cost (ms per chunk on this machine): "
        + ", ".join(f"{name}: {ms}" for name, ms in result["embedding_ms_per_chunk"].items()),
        "",
        f"Best by MRR + Recall@3 among selective settings of the production model (top-3 returns at most "
        f"{MAX_TEXT_SHARE:.0%} of the proposal): **{best['model']}, {best['window']}/{best['overlap']} tokens, "
        f"{best['mode']}** (Recall@1 {best['recall_at_1']:.3f}, Recall@3 {best['recall_at_3']:.3f}, "
        f"Recall@{k} {best['recall_at_k']:.3f}, MRR {best['mrr']:.3f}).",
    ]
    if production.get("row"):
        row = production["row"]
        lines.append(
            f"Production setting: Recall@1 {row['recall_at_1']:.3f}, Recall@3 {row['recall_at_3']:.3f}, "
            f"Recall@{k} {row['recall_at_k']:.3f}, MRR {row['mrr']:.3f}, text in top-3 {row['text_share_at_3']:.0%}."
        )
    study = result.get("query_instruction")
    if study:
        lines += [
            "",
            "## Query instruction (BGE)",
            "",
            f"Production window {study['window'][0]}/{study['window'][1]}; instruction: `{study['instruction']}`. "
            "Short queries are the criterion title alone (a stand-in for a student's question to the Coach).",
            "",
            f"| Queries | Instruction | Mode | Recall@1 | Recall@3 | Recall@{k} | MRR |",
            "|---|---|---|---|---|---|---|",
        ]
        for r in study["rows"]:
            lines.append(
                f"| {r['queries']} | {'yes' if r['instruction'] else 'no'} | {r['mode']} | {r['recall_at_1']:.3f} | "
                f"{r['recall_at_3']:.3f} | {r['recall_at_k']:.3f} | {r['mrr']:.3f} |"
            )
        lines += [
            "",
            f"Short queries: the instruction {'does not hurt' if study['short_queries_not_hurt'] else 'HURTS'}; "
            f"criterion queries: it {'does not hurt' if study['criterion_queries_not_hurt'] else 'HURTS'} "
            f"(sum of MRR + Recall@3 + Recall@{k} over vector and hybrid). PitchFund adds it to short queries "
            "only when it does not hurt them (rag.embeddings.USE_QUERY_INSTRUCTION).",
        ]
    questions = result.get("student_questions")
    if questions:
        lines += [
            "",
            "## Student questions (the Coach's Ask mode)",
            "",
            f"Production window {questions['window'][0]}/{questions['window'][1]}; {questions['queries']} questions "
            "(three per criterion and proposal, for example \"When do we break even?\"), ranked against the same "
            "labelled passages.",
            "",
            f"| Mode | Recall@1 | Recall@3 | Recall@{k} | MRR |",
            "|---|---|---|---|---|",
        ]
        for r in questions["rows"]:
            lines.append(
                f"| {r['mode']} | {r['recall_at_1']:.3f} | {r['recall_at_3']:.3f} | {r['recall_at_k']:.3f} | {r['mrr']:.3f} |"
            )
        lines += [
            "",
            f"Best for questions: **{questions['best_mode']}**. The Coach searches the team's proposal with this mode "
            "(services.coach.QUESTION_RETRIEVAL_MODE); the Judge keeps the production mode above for its long "
            "criterion queries.",
        ]
    lines += ["", "Caveat: eight queries are enough to choose settings for this system, not to claim general results.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="PitchFund retrieval benchmark")
    parser.add_argument("--out", default=str(RESULTS_DIR / "retrieval_benchmark.md"))
    parser.add_argument("--models", nargs="*", default=list(MODELS), help="extra embedding models to compare")
    args = parser.parse_args(argv)
    result = evaluate(tuple(args.models))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(to_markdown(result), encoding="utf-8")
    out.with_suffix(".json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(to_markdown(result))


if __name__ == "__main__":
    main()
