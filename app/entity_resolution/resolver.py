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
from app.entity_resolution.stage1_lexical import (
    is_handle,
    lexical_confidence,
    normalize_name,
    surname_conflict,
    token_compatible,
)
from app.entity_resolution.stage2_semantic import (
    Embedder,
    EmbeddingUnavailableError,
    semantic_similarity,
)
from app.entity_resolution.stage3_graph import concept_overlap_score
from app.shared.constants import (
    ENTITY_AUTO_MERGE_THRESHOLD,
    ENTITY_RESOLUTION_GRAPH_BOOST_MAX,
    ENTITY_RESOLUTION_LEXICAL_WEIGHT,
    ENTITY_RESOLUTION_MAX_SCORED_CANDIDATES,
    ENTITY_RESOLUTION_SEMANTIC_WEIGHT,
    ENTITY_REVIEW_QUEUE_LOWER_BOUND,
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


def band_for(confidence: float) -> ResolutionDecision:
    """Threshold bands, from constants only (single source of truth)."""

    if confidence >= ENTITY_AUTO_MERGE_THRESHOLD:
        return ResolutionDecision.AUTO_MERGE
    if confidence >= ENTITY_REVIEW_QUEUE_LOWER_BOUND:
        return ResolutionDecision.REVIEW
    return ResolutionDecision.NEW_ENTITY


def merge_allowed(name: str, candidate: str, graph: float) -> bool:
    """Whether a high-confidence pair may be merged WITHOUT a human.

    Confidence answers "how similar are these"; this answers "is that
    similarity safe to act on". They are different questions, and the
    adversarial set is what forced the distinction:

    - Exactly equal normalised names merge on names alone. Nothing else
      can distinguish two different people who share a name (the set
      contains that case, and it is reported as a known failure), but the
      overwhelming majority of identical names are the same person.
    - A surname disagreement is never overridden, by any confidence or any
      amount of shared graph neighbourhood. "Chen"/"Cheng" and
      "Davis"/"Davies" are different people; so are two colleagues called
      Sarah Johnson and Sarah Jenkins who share every source in the repo.
    - A handle ("ps2024", "wzhang") has no surname to conflict with, so
      only saturated graph evidence (7+ shared neighbours — Blueprint
      2.2's own example) may merge it to a named identity.
    - Two ordinary names need at least some shared graph neighbourhood.
      Name similarity alone is a review, never a merge.
    """

    if normalize_name(name) == normalize_name(candidate):
        return True
    if surname_conflict(name, candidate):
        return False
    if is_handle(name) or is_handle(candidate):
        return graph >= 1.0
    return graph > 0.0


def decide(
    name: str, candidate: str, confidence: float, graph: float
) -> ResolutionDecision:
    """Final decision: the confidence band, then the safety gate.

    A high-confidence pair that the safety gate refuses becomes REVIEW,
    not NEW_ENTITY: the evidence is strong enough that a human should see
    it, and silently discarding it would hide real candidate merges.
    """

    band = band_for(confidence)
    if band is ResolutionDecision.AUTO_MERGE and merge_allowed(name, candidate, graph):
        return ResolutionDecision.AUTO_MERGE
    return (
        band if band is not ResolutionDecision.AUTO_MERGE else ResolutionDecision.REVIEW
    )


def _deciding_stage(
    name: str,
    candidate: str,
    lexical: float,
    semantic: float | None,
    graph: float,
    compatible: bool,
    decision: ResolutionDecision,
) -> DecidingStage:
    """The earliest stage whose evidence was necessary for the decision.

    "Necessary" is tested by removing that evidence and re-deciding, so the
    label cannot disagree with the decision it describes — it is derived
    from `decide`, not from the confidence number alone. Only auto-merges
    get a named stage; a pair that lands in review or is rejected has no
    single stage to credit.
    """

    if decision is not ResolutionDecision.AUTO_MERGE:
        return DecidingStage.NONE

    def confidence_without(
        *, drop_graph: bool = False, drop_semantic: bool = False
    ) -> float:
        base = _name_confidence(lexical, None if drop_semantic else semantic)
        boost = 0.0 if drop_graph else (ENTITY_RESOLUTION_GRAPH_BOOST_MAX * graph)
        return min(1.0, base + (boost if compatible else 0.0))

    without_graph = confidence_without(drop_graph=True)
    if graph > 0.0 and (
        decide(name, candidate, without_graph, 0.0) is not ResolutionDecision.AUTO_MERGE
    ):
        return DecidingStage.STAGE3
    if semantic is not None and (
        confidence_without(drop_semantic=True) < ENTITY_AUTO_MERGE_THRESHOLD
    ):
        return DecidingStage.STAGE2
    return DecidingStage.STAGE1


def score_pair(
    name: str,
    candidate: str,
    *,
    semantic: float | None = None,
    graph: float = 0.0,
) -> CandidateScore:
    """Score one pair through all three stages (stage 2/3 values supplied).

    Stage 2 and 3 are parameters, not calls, because their real sources are
    a 90MB model and a database. Keeping the composition pure is what lets
    the adversarial test evaluate the identical formula the runtime uses,
    instead of a re-implementation that could drift.
    """

    compatible = token_compatible(name, candidate)
    lexical = lexical_confidence(name, candidate)
    confidence = _name_confidence(lexical, semantic)
    if compatible:
        confidence += ENTITY_RESOLUTION_GRAPH_BOOST_MAX * graph
    confidence = min(1.0, max(0.0, confidence))

    decision = decide(name, candidate, confidence, graph)
    return CandidateScore(
        canonical_name=candidate,
        lexical=lexical,
        semantic=semantic,
        graph=graph,
        confidence=confidence,
        token_compatible=compatible,
        decision=decision,
        deciding_stage=_deciding_stage(
            name, candidate, lexical, semantic, graph, compatible, decision
        ),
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


async def resolve_entity(
    name: str,
    *,
    event_concepts: Sequence[str] = (),
    embedder: Embedder | None = None,
    driver: AsyncDriver | None = None,
) -> ResolutionResult:
    """Resolve one incoming identity against the existing graph.

    Candidate generation is stage 1 at STAGE1_LEXICAL_THRESHOLD (0.70) — a
    candidate gate, not a decision. Only the best
    ENTITY_RESOLUTION_MAX_SCORED_CANDIDATES candidates pay for a model call
    and a graph lookup, which is what keeps the Blueprint's sub-500ms
    single-entity target achievable as the graph grows.
    """

    normalized = normalize_name(name)
    if not normalized:
        raise ValueError("cannot resolve an empty entity name")

    candidates = await repository.list_entity_candidates(driver=driver)

    scored: list[tuple[str, float]] = []
    for canonical_name, aliases in candidates:
        best = _matches_any(name, canonical_name, aliases)
        if best is None or best[1] < STAGE1_LEXICAL_THRESHOLD:
            continue
        scored.append((canonical_name, best[1]))
    scored.sort(key=lambda item: (-item[1], item[0]))

    sem_available = True
    results: list[CandidateScore] = []
    for canonical_name, _ in scored[:ENTITY_RESOLUTION_MAX_SCORED_CANDIDATES]:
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
        results.append(score_pair(name, canonical_name, semantic=semantic, graph=graph))

    if not results:
        logger.info("entity_resolution.no_candidate", name=normalized)
        return ResolutionResult(
            name=name,
            decision=ResolutionDecision.NEW_ENTITY,
            confidence=0.0,
            stage2_available=sem_available,
        )

    best_result = max(results, key=lambda r: (r.confidence, r.canonical_name))
    logger.info(
        "entity_resolution.resolved",
        name=normalized,
        decision=best_result.decision,
        confidence=round(best_result.confidence, 4),
        matched=best_result.canonical_name,
        deciding_stage=best_result.deciding_stage,
    )
    return ResolutionResult(
        name=name,
        decision=best_result.decision,
        confidence=best_result.confidence,
        matched_canonical_name=(
            None
            if best_result.decision is ResolutionDecision.NEW_ENTITY
            else best_result.canonical_name
        ),
        deciding_stage=best_result.deciding_stage,
        candidates=results,
        stage2_available=sem_available,
    )
