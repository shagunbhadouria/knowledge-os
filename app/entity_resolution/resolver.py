"""Entity resolution coordinator: stages 1-3 combined into one decision.

Blueprint Phase 6 lists the three stages and the two thresholds
(ENTITY_AUTO_MERGE_THRESHOLD = 0.85, review band from 0.60) but never says
how the stages combine. This module is that decision, and it is logged in
the CHANGELOG:

    lexical_conf  = jaro_winkler x (token_compatible ? 1.0 : 0.5)
    semantic_conf = (cosine + 1) / 2                      [stage 2]
    base          = 0.60 * lexical_conf + 0.40 * semantic_conf
    graph         = shared_neighbors / 7, capped at 1.0   [stage 3]
    confidence    = min(1.0, base + 0.25 * graph)         only if compatible

Why the graph boost is conditional. Stage 3's evidence is "these two
identities touch the same sources and concepts", which is also the
signature of two different colleagues on the same team. Letting it raise a
token-incompatible pair (shared first name, different surname) would make
the resolver merge exactly the pairs the adversarial set exists to catch,
so it is applied only where the names are already plausible. Stage 3 still
does real work: it is what lifts a plausible-but-imperfect pair ("Priya
Sharma" / "Priya S.") from the review band into an auto-merge.

The resolver DECIDES; it does not write. Auto-merges are applied by
app.entity_resolution.merge_undo.record_merge (which is reversible), and
review-band pairs are enqueued by app.entity_resolution.review_queue. That
separation is what makes "every merge is reversible" checkable rather than
a convention.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from neo4j import AsyncDriver

from app.entity_resolution import repository
from app.entity_resolution.alias_evidence import surface_alias_evidence
from app.entity_resolution.stage1_lexical import (
    lexical_confidence,
    normalize_name,
)
from app.entity_resolution.stage2_semantic import (
    Embedder,
    EmbeddingUnavailableError,
    semantic_similarity,
)
from app.entity_resolution.stage3_graph import concept_overlap_score
from app.shared.constants import (
    ENTITY_RESOLUTION_LEXICAL_WEIGHT,
    ENTITY_RESOLUTION_MAX_SCORED_CANDIDATES,
    ENTITY_RESOLUTION_SEMANTIC_WEIGHT,
    STAGE1_LEXICAL_THRESHOLD,
)
from app.shared.logger import get_logger

logger = get_logger(__name__)


class ResolutionDecision(StrEnum):
    """What the resolver concluded for one incoming name."""

    AUTO_MERGE = "auto_merge"
    REVIEW = "review"
    NEW_ENTITY = "new_entity"


class DecidingStage(StrEnum):
    """Which stage's evidence pushed a pair into the auto-merge band.

    Reported per pair by the adversarial test (the caller asked for "per
    stage" results) and stored on the review-queue document, so a reviewer
    can see whether a merge rests on names alone or on the graph.
    """

    STAGE1 = "stage1"
    STAGE2 = "stage2"
    STAGE3 = "stage3"
    ALIAS = "alias"
    NONE = "none"


@dataclass(frozen=True)
class CandidateScore:
    """Every stage's contribution to one (incoming, candidate) comparison."""

    canonical_name: str
    lexical: float
    semantic: float | None
    graph: float
    confidence: float
    token_compatible: bool
    decision: ResolutionDecision
    deciding_stage: DecidingStage


@dataclass(frozen=True)
class ResolutionResult:
    """The resolver's answer for one incoming identity."""

    name: str
    decision: ResolutionDecision
    confidence: float
    matched_canonical_name: str | None = None
    deciding_stage: DecidingStage = DecidingStage.NONE
    candidates: list[CandidateScore] = field(default_factory=list)
    stage2_available: bool = True


def _name_confidence(lexical: float, semantic: float | None) -> float:
    """Blend stages 1 and 2.

    When stage 2 cannot run, its weight is redistributed to stage 1 rather
    than counted as zero: a missing model must not make every resolution
    fall into the review band forever, and scoring it as "0.0 similarity"
    would be a fabricated measurement. The resolver logs the degraded mode.
    """

    if semantic is None:
        return lexical
    return (
        ENTITY_RESOLUTION_LEXICAL_WEIGHT * lexical
        + ENTITY_RESOLUTION_SEMANTIC_WEIGHT * semantic
    )


def _matches_any(
    name: str, candidate: str, aliases: Iterable[str]
) -> tuple[str, float] | None:
    """Best lexical score against the canonical name or any known alias.

    Aliases matter: "Priya S." is a real Slack display name for a person
    whose canonical Entity is "Priya Sharma", and comparing only against
    the canonical name would score it as a new identity every time.
    """

    best: tuple[str, float] | None = None
    for surface in (candidate, *aliases):
        score = lexical_confidence(name, surface)
        if best is None or score > best[1]:
            best = (surface, score)
    return best


async def _lexical_candidates(
    name: str, driver: AsyncDriver | None
) -> list[tuple[str, float, float]]:
    """Stage 1 candidate gate plus pure alias evidence, sorted best first."""

    candidates = await repository.list_entity_candidates(driver=driver)
    scored: list[tuple[str, float, float]] = []
    for canonical_name, aliases in candidates:
        best = _matches_any(name, canonical_name, aliases)
        lexical = best[1] if best is not None else 0.0
        alias = surface_alias_evidence(name, canonical_name, aliases)
        if lexical < STAGE1_LEXICAL_THRESHOLD and alias == 0.0:
            continue
        scored.append((canonical_name, lexical, alias))
    scored.sort(key=lambda item: (-max(item[1], item[2]), item[0]))
    return scored


async def _score_candidates(
    name: str,
    scored: list[tuple[str, float, float]],
    event_concepts: Sequence[str],
    embedder: Embedder | None,
    driver: AsyncDriver | None,
) -> tuple[list[CandidateScore], bool]:
    """Run stages 2 and 3 plus the alias step for the top candidates."""

    sem_available = True
    results: list[CandidateScore] = []
    top = scored[:ENTITY_RESOLUTION_MAX_SCORED_CANDIDATES]
    for canonical_name, _lexical, surface_alias in top:
        semantic: float | None = None
        if sem_available:
            try:
                semantic = semantic_similarity(name, canonical_name, embedder=embedder)
            except EmbeddingUnavailableError as exc:
                sem_available = False
                logger.warning("entity_resolution.stage2_unavailable", error=str(exc))
        entity_concepts = await repository.get_entity_concept_names(
            canonical_name, driver=driver
        )
        graph = concept_overlap_score(event_concepts, entity_concepts)
        alias = max(surface_alias, graph)
        results.append(
            score_pair(
                name, canonical_name, semantic=semantic, graph=graph, alias=alias
            )
        )
    return results, sem_available


def _result_from_best(
    name: str, results: list[CandidateScore], sem_available: bool
) -> ResolutionResult:
    best = max(results, key=lambda r: (r.confidence, r.canonical_name))
    logger.info(
        "entity_resolution.resolved",
        name=normalize_name(name),
        decision=best.decision,
        confidence=round(best.confidence, 4),
        matched=best.canonical_name,
        deciding_stage=best.deciding_stage,
    )
    matched = (
        None if best.decision is ResolutionDecision.NEW_ENTITY else best.canonical_name
    )
    return ResolutionResult(
        name=name,
        decision=best.decision,
        confidence=best.confidence,
        matched_canonical_name=matched,
        deciding_stage=best.deciding_stage,
        candidates=results,
        stage2_available=sem_available,
    )


async def resolve_entity(
    name: str,
    *,
    event_concepts: Sequence[str] = (),
    embedder: Embedder | None = None,
    driver: AsyncDriver | None = None,
) -> ResolutionResult:
    """Resolve one incoming identity against the existing graph."""

    normalized = normalize_name(name)
    if not normalized:
        raise ValueError("cannot resolve an empty entity name")

    scored = await _lexical_candidates(name, driver)
    results, sem_available = await _score_candidates(
        name, scored, event_concepts, embedder, driver
    )
    if not results:
        logger.info("entity_resolution.no_candidate", name=normalized)
        return ResolutionResult(
            name=name,
            decision=ResolutionDecision.NEW_ENTITY,
            confidence=0.0,
            stage2_available=sem_available,
        )
    return _result_from_best(name, results, sem_available)


from app.entity_resolution.scoring import (  # noqa: E402
    band_for as band_for,
)
from app.entity_resolution.scoring import (  # noqa: E402
    decide as decide,
)
from app.entity_resolution.scoring import (  # noqa: E402
    merge_allowed as merge_allowed,
)
from app.entity_resolution.scoring import (  # noqa: E402
    score_pair as score_pair,
)
