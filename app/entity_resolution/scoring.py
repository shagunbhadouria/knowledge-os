"""Scoring and band decisions for entity resolution."""

from __future__ import annotations

from app.entity_resolution.resolver import (
    CandidateScore,
    DecidingStage,
    ResolutionDecision,
    _name_confidence,
)
from app.entity_resolution.stage1_lexical import (
    is_handle,
    lexical_confidence,
    normalize_name,
    surname_conflict,
    token_compatible,
)
from app.shared.constants import (
    ENTITY_ALIAS_EVIDENCE_MERGE_THRESHOLD,
    ENTITY_AUTO_MERGE_THRESHOLD,
    ENTITY_RESOLUTION_ALIAS_BOOST_MAX,
    ENTITY_RESOLUTION_GRAPH_BOOST_MAX,
    ENTITY_REVIEW_QUEUE_LOWER_BOUND,
)


def band_for(confidence: float) -> ResolutionDecision:
    """Threshold bands, from constants only (single source of truth)."""

    if confidence >= ENTITY_AUTO_MERGE_THRESHOLD:
        return ResolutionDecision.AUTO_MERGE
    if confidence >= ENTITY_REVIEW_QUEUE_LOWER_BOUND:
        return ResolutionDecision.REVIEW
    return ResolutionDecision.NEW_ENTITY


def merge_allowed(
    name: str, candidate: str, graph: float, *, alias: float = 0.0
) -> bool:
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
    if is_handle(name) and is_handle(candidate):
        return graph >= 1.0
    if is_handle(name) or is_handle(candidate):
        # Require both graph and name evidence. Graph alone is not enough:
        # two people sharing a first name could otherwise both merge into
        # the same handle, bridging distinct identities.
        return graph >= 1.0 and alias >= ENTITY_ALIAS_EVIDENCE_MERGE_THRESHOLD
    return graph > 0.0


def decide(
    name: str,
    candidate: str,
    confidence: float,
    graph: float,
    *,
    alias: float = 0.0,
) -> ResolutionDecision:
    """Final decision: the confidence band, then the safety gate.

    A high-confidence pair that the safety gate refuses becomes REVIEW,
    not NEW_ENTITY: the evidence is strong enough that a human should see
    it, and silently discarding it would hide real candidate merges.
    """

    band = band_for(confidence)
    if band is ResolutionDecision.AUTO_MERGE and merge_allowed(
        name, candidate, graph, alias=alias
    ):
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
    alias: float = 0.0,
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
        *,
        drop_graph: bool = False,
        drop_semantic: bool = False,
        drop_alias: bool = False,
    ) -> float:
        base = _name_confidence(lexical, None if drop_semantic else semantic)
        boost = 0.0 if drop_graph else (ENTITY_RESOLUTION_GRAPH_BOOST_MAX * graph)
        alias_boost = 0.0 if drop_alias else (ENTITY_RESOLUTION_ALIAS_BOOST_MAX * alias)
        return min(1.0, base + (boost if compatible else 0.0) + alias_boost)

    merged = ResolutionDecision.AUTO_MERGE
    if graph > 0.0:
        no_graph = confidence_without(drop_graph=True)
        if decide(name, candidate, no_graph, 0.0, alias=alias) is not merged:
            return DecidingStage.STAGE3
    if semantic is not None and confidence_without(drop_semantic=True) < (
        ENTITY_AUTO_MERGE_THRESHOLD
    ):
        return DecidingStage.STAGE2
    if alias > 0.0:
        no_alias = confidence_without(drop_alias=True)
        if decide(name, candidate, no_alias, graph, alias=0.0) is not merged:
            return DecidingStage.ALIAS
    return DecidingStage.STAGE1


def score_pair(
    name: str,
    candidate: str,
    *,
    semantic: float | None = None,
    graph: float = 0.0,
    alias: float = 0.0,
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
    confidence += ENTITY_RESOLUTION_ALIAS_BOOST_MAX * alias
    confidence = min(1.0, max(0.0, confidence))

    decision = decide(name, candidate, confidence, graph, alias=alias)
    return CandidateScore(
        canonical_name=candidate,
        lexical=lexical,
        semantic=semantic,
        graph=graph,
        confidence=confidence,
        token_compatible=compatible,
        decision=decision,
        deciding_stage=_deciding_stage(
            name, candidate, lexical, semantic, graph, compatible, decision, alias
        ),
    )
