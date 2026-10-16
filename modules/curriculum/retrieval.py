"""Modular retrieval layer for Curriculum Intelligence.

Every "find approved curriculum evidence" path goes through this layer so
approval gating, tenant scoping and ranking live in ONE place and scheme
generation, lesson generation and search can never drift apart.

Strategies (chosen automatically and reported honestly):

* ``keyword`` — deterministic term-frequency ranking over approved content.
  Always available; this is the guaranteed fallback when no embedding
  provider is configured, when the query-embedding call fails, or when no
  candidate carries a vector.
* ``hybrid``  — reciprocal-rank fusion of keyword ranking with cosine
  similarity over stored embeddings. Used only when the provider is
  configured AND at least one candidate is indexed.

Invariants enforced here:

* Only HUMAN-APPROVED sections (``review_status="approved"``) from ready
  documents ever become candidates — unapproved extraction is never evidence.
* School-specific documents surface only for their own school; platform-wide
  (``school=NULL``) records are visible to every authorized caller.
* Resources are the platform-wide approved library (``Resource`` carries no
  school FK by design), gated on ``is_approved`` + ``status="ready"``.
* The mode actually used is returned with the results so the UI can state it
  truthfully — semantic retrieval is never claimed when it did not run.
"""

import re
from dataclasses import dataclass, field

from django.db.models import Q

from . import ai
from .models import CurriculumSection, ResourceChunk

MODE_KEYWORD = "keyword"
MODE_HYBRID = "hybrid"

MODE_LABELS = {
    MODE_KEYWORD: "Keyword ranking (deterministic fallback)",
    MODE_HYBRID: "Hybrid semantic + keyword",
}

# Candidate caps: bounded so a large tenant library cannot load unbounded
# rows into memory for ranking.
SECTION_CANDIDATES = 1000
RESOURCE_CANDIDATES = 800
SEARCH_CANDIDATES = 500

_RRF_K = 60
_RRF_WEIGHTS = (1.0, 1.0)


@dataclass
class RetrievalResult:
    """Ranked items plus the mode that actually produced the ranking."""

    items: list = field(default_factory=list)
    mode: str = MODE_KEYWORD
    query: str = ""

    def __len__(self):
        return len(self.items)

    def __iter__(self):
        return iter(self.items)


def describe_mode(mode):
    return MODE_LABELS.get(mode, MODE_LABELS[MODE_KEYWORD])


def _terms(text):
    """Keyword terms with the historical semantics (>2 characters)."""
    return [word for word in re.findall(r"\w+", (text or "").lower()) if len(word) > 2]


def keyword_rank(items, query, text_getter, order_getter=None):
    """Deterministic term-frequency ranking.

    Sorts by (-score, document order, original index) so ties stay stable
    without ever comparing model instances.
    """
    terms = _terms(query)
    order_getter = order_getter or (lambda item: 0)
    scored = []
    for index, item in enumerate(items):
        haystack = text_getter(item).lower()
        score = sum(haystack.count(term) for term in terms)
        scored.append((-score, order_getter(item), index, item))
    scored.sort(key=lambda row: (row[0], row[1], row[2]))
    return [item for _, _, _, item in scored]


def semantic_rank(items, query_vector, vector_getter):
    """Cosine ranking; candidates without a vector keep their order at the end."""
    embedded = []
    missing = []
    for index, item in enumerate(items):
        vector = vector_getter(item)
        if vector:
            embedded.append((-ai._cosine(query_vector, vector), index, item))
        else:
            missing.append((index, item))
    embedded.sort(key=lambda row: (row[0], row[1]))
    return [item for _, _, item in embedded] + [item for _, item in missing]


def _rrf(ranked_lists, weights=_RRF_WEIGHTS, k=_RRF_K):
    """Reciprocal-rank fusion — combines rankings without score normalisation."""
    scores = {}
    origin = {}
    for weight, ranked in zip(weights, ranked_lists):
        for rank, item in enumerate(ranked):
            key = id(item)
            scores[key] = scores.get(key, 0.0) + weight / (k + rank + 1)
            origin.setdefault(key, (rank, item))
    order = sorted(scores, key=lambda key: (-scores[key], origin[key][0]))
    return [origin[key][1] for key in order]


def rank_sections(items, keyword_query, limit, semantic_query=None,
                  order_getter=None, text_getter=None):
    """Rank in-memory approved sections; returns ``(list, mode)``.

    Keyword terms historically come from the subject only, while the
    semantic query also carries the grade — both are preserved so ranking
    behaves exactly as before when the provider is unavailable.
    """
    text_getter = text_getter or _section_text
    keyword_list = keyword_rank(
        items, keyword_query, text_getter, order_getter=order_getter
    )
    if semantic_query and ai.ai_enabled():
        try:
            query_vector = ai._query_embedding(semantic_query)
        except Exception:
            # A broken provider must never break search — fall back to the
            # deterministic keyword ranking and report that mode honestly.
            query_vector = None
        if query_vector is not None and any(
            getattr(item, "embedding", None) for item in items
        ):
            semantic_list = semantic_rank(
                items, query_vector, lambda item: getattr(item, "embedding", None)
            )
            fused = _rrf([keyword_list, semantic_list], _RRF_WEIGHTS)
            return fused[:limit], MODE_HYBRID
    return keyword_list[:limit], MODE_KEYWORD


def _section_text(section):
    area = section.document.learning_area if section.document else None
    return f"{section.title} {section.content} {area or ''}"


def _chunk_text(chunk):
    return f"{chunk.title} {chunk.content}"


def search_sections(query="", *, school=None, scoped=True, grade=None,
                    section_types=None, version=None, document=None, limit=40):
    """DB-filtered, approved-only section search ranked by the retrieval layer.

    ``scoped=True`` restricts results to ``school`` + platform-wide records;
    Control Tower passes ``scoped=False`` for the platform-wide view. With
    ``scoped=True`` and ``school=None`` only platform-wide records surface,
    so a school-less account can never see another tenant's documents.
    """
    qs = CurriculumSection.objects.filter(
        review_status="approved", document__status="ready"
    )
    if scoped:
        qs = qs.filter(
            Q(document__school=school) | Q(document__school__isnull=True)
        )
    if grade is not None:
        qs = qs.filter(document__grade=grade)
    if section_types:
        qs = qs.filter(section_type__in=section_types)
    if version is not None:
        qs = qs.filter(document__curriculum_version=version)
    if document is not None:
        qs = qs.filter(document=document)
    if query:
        qs = qs.filter(Q(title__icontains=query) | Q(content__icontains=query))
    items = list(
        qs.select_related(
            "document", "document__grade", "document__learning_area"
        )[:SEARCH_CANDIDATES]
    )
    ranked, mode = rank_sections(
        items, query, limit,
        semantic_query=query or None,
        order_getter=lambda section: section.order,
    )
    return RetrievalResult(items=ranked, mode=mode, query=query)


def search_resources(query="", *, grade=None, limit=40):
    """Approved-resource chunk search (platform-wide approved library)."""
    qs = ResourceChunk.objects.filter(
        resource__status="ready", resource__is_approved=True
    )
    if grade is not None:
        qs = qs.filter(resource__grade=grade)
    if query:
        qs = qs.filter(Q(title__icontains=query) | Q(content__icontains=query))
    items = list(
        qs.select_related("resource", "resource__grade")[:SEARCH_CANDIDATES]
    )
    ranked, mode = rank_sections(
        items, query, limit,
        semantic_query=query or None,
        order_getter=lambda chunk: chunk.order,
        text_getter=_chunk_text,
    )
    return RetrievalResult(items=ranked, mode=mode, query=query)


def index_status():
    """Honest indexing monitoring for dashboards (no fabrication)."""
    sections = CurriculumSection.objects.filter(review_status="approved")
    chunks = ResourceChunk.objects.filter(
        resource__status="ready", resource__is_approved=True
    )
    sections_total = sections.count()
    chunks_total = chunks.count()
    sections_embedded = (
        sections.exclude(embedding=[]).count() if sections_total else 0
    )
    chunks_embedded = chunks.exclude(embedding=[]).count() if chunks_total else 0
    provider = ai.ai_enabled()
    semantic_ready = provider and (sections_embedded > 0)
    return {
        "provider_enabled": provider,
        "semantic_ready": semantic_ready,
        "mode": MODE_HYBRID if semantic_ready else MODE_KEYWORD,
        "mode_label": describe_mode(
            MODE_HYBRID if semantic_ready else MODE_KEYWORD
        ),
        "sections_approved": sections_total,
        "sections_embedded": sections_embedded,
        "chunks_approved": chunks_total,
        "chunks_embedded": chunks_embedded,
    }


def reindex(batch_size=64, limit=2000):
    """Embed approved-but-unindexed content. Idempotent; no-op without a provider.

    Returns the number of newly indexed items. Stops on the first provider
    failure (``embed_*`` returns 0) so a broken key cannot spin forever, and
    never raises — indexing problems must not break the request path.
    """
    if not ai.ai_enabled():
        return 0
    done = 0
    while done < limit:
        batch = list(
            CurriculumSection.objects.filter(
                review_status="approved", embedding=[]
            ).order_by("pk")[:batch_size]
        )
        if not batch:
            break
        indexed = ai.embed_sections(batch)
        if not indexed:
            break
        done += indexed
    while done < limit:
        batch = list(
            ResourceChunk.objects.filter(embedding=[]).order_by("pk")[:batch_size]
        )
        if not batch:
            break
        indexed = ai.embed_chunks(batch)
        if not indexed:
            break
        done += indexed
    return done
