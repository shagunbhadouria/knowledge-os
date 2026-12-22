"""All named constants used across OmniRAG. No magic numbers elsewhere (R-34)."""

# --- Embeddings (Blueprint 2.3 / 8.2, Rule R-101) ---
# Rule R-101: changing this model is a migration (re-embed the entire
# corpus), not a config change. Every module that produces or indexes
# embeddings (app.database.mongodb, app.database.mongo_repository, and
# Phase 6's sentence-transformers embedder) imports these two values
# from here rather than repeating the literals - a second, silently
# drifted copy of "384" or the model name in another file is exactly
# what this constant existing is meant to prevent.
EMBEDDING_MODEL_NAME = "all-MiniLM-L6-v2"
EMBEDDING_DIMENSIONS = 384
# Runtime/format version of the locked weights (DEP-2, R-101). Stored on
# every embeddings document so a corpus can be audited and migrated when
# the inference runtime or package version changes.
EMBEDDING_MODEL_VERSION = "all-MiniLM-L6-v2@fastembed-0.10.0"

# --- Entity resolution thresholds (Blueprint 2.3 / 8.1) ---
# Single source of truth for these four numbers (Phase 6 decision, logged
# in CHANGELOG). The Blueprint contradicts itself: 7.1's env table says
# ENTITY_MERGE_THRESHOLD=0.85 and Phase 6's prose says "0.88" in one
# place. 0.85 wins here because it is the value the env table, the seeded
# config and the Decision Log all already agree on, and because the
# Settings.entity_merge_threshold field that duplicated it was never read
# by any code (verified by grep before removing it). One number, one home.
STAGE1_LEXICAL_THRESHOLD = 0.70
STAGE2_SEMANTIC_THRESHOLD = 0.75
ENTITY_AUTO_MERGE_THRESHOLD = 0.85
ENTITY_REVIEW_QUEUE_LOWER_BOUND = 0.60

# --- Entity resolution stage composition (Phase 6, Blueprint silent) ---
# How the three stages combine into one confidence. The Blueprint names the
# stages and the 0.85/0.60 bands but never says how they add up; these
# weights are the decision, logged in CHANGELOG with the reasoning.
# Name evidence (stages 1+2) is the identity signal. Graph evidence
# (stage 3) can only RAISE a plausible match, never manufacture one, so it
# is a bounded boost applied only to token-compatible pairs - shared
# colleagues are exactly who a surname mismatch must not merge.
ENTITY_RESOLUTION_LEXICAL_WEIGHT = 0.60
ENTITY_RESOLUTION_SEMANTIC_WEIGHT = 0.40
ENTITY_RESOLUTION_GRAPH_BOOST_MAX = 0.25
# Alias evidence (shared given-name part, email domain+name part, or shared
# concepts) adds a bounded boost and can satisfy the handle safety gate.
ENTITY_RESOLUTION_ALIAS_BOOST_MAX = 0.10
ENTITY_ALIAS_EVIDENCE_MERGE_THRESHOLD = 1.0
# Only this many stage-1 candidates pay for a model call + a graph read per
# resolution. Bounds the cost of one resolution as the entity table grows.
ENTITY_RESOLUTION_MAX_SCORED_CANDIDATES = 5

# --- Stage 1 token guard (Phase 6, Blueprint silent) ---
# Every token of the shorter name needs a partner at or above this JW to
# count as corroboration; below it the pair is capped in the review band.
# 0.90 is a deliberately strict bar: it accepts typos and abbreviations
# (jon/john 0.96, kate/katie 0.94) and rejects different surnames
# (johnson/jenkins ~0.83).
STAGE1_TOKEN_MATCH_THRESHOLD = 0.90
STAGE1_TOKEN_MISMATCH_PENALTY = 0.50

# --- Stage 3 graph neighborhood (Phase 6, Blueprint silent) ---
# Blueprint 2.2's own worked example is "ps2024 and Priya Sharma share 7
# common graph neighbors" - 7 is treated as saturation (score 1.0).
STAGE3_SHARED_NEIGHBOR_SATURATION = 7

# --- Entity review queue (Phase 6, Blueprint silent) ---
# 0.60 <= confidence < 0.85 is neither an auto-merge nor a rejection. The
# Blueprint never says where that band is stored; decision: a MongoDB
# collection (MONGODB_ENTITY_REVIEW_QUEUE_COLLECTION), because it is a
# human work queue (dismissible, paginated, auditable) rather than graph
# structure, and Neo4j has no natural node for "a merge a human hasn't
# answered yet".
ENTITY_REVIEW_QUEUE_STATUS_PENDING = "pending"
ENTITY_REVIEW_QUEUE_STATUS_MERGED = "merged"
ENTITY_REVIEW_QUEUE_STATUS_REJECTED = "rejected"

# --- Merge event log (Phase 6 deliverable: reversibility) ---
# One document per merge, in MongoDB, so undo does not depend on the
# ALIAS_OF relationship's own (rewritten) properties.
MONGODB_ENTITY_MERGES_COLLECTION = "entity_merges"
MONGODB_ENTITY_REVIEW_QUEUE_COLLECTION = "entity_review_queue"

# --- Embedding model warmup ---
# Blueprint Phase 6: "model warmup so first call is not slow"; exit
# criterion: first embedding call under 200ms. The warmup encodes this
# fixed sentence so the tokenizer, the ONNX/torch graph and the thread pool
# are all initialised before the first real resolution runs.
EMBEDDING_WARMUP_TEXT = "omnirag entity resolution warmup"

# --- Retrieval (Blueprint 8.2) ---
RRF_K = 60
RETRIEVAL_TOP_K_PER_SOURCE = 10
GRAPH_EXPANSION_TOP_N_RESULTS = 5
# Minimum relevance score floor (Step 2, v3-2). Items scoring below this
# are dropped so irrelevant chunks (e.g. the paging PDF for "verified
# documents") do not reach the LLM. Chosen from eval-baseline analysis:
# answerable queries top vector similarity >= 0.6268, irrelevant queries
# top similarity = 0.3056 and top bm25 = 0.4364; 0.5 separates both.
# Applied to vector similarity (Atlas and in-process paths) and to BM25
# hits, which must also share a non-stopword query term (app/retrieval/
# bm25.py): Lucene's OR query otherwise matches filler words only.
RETRIEVAL_MIN_SCORE = 0.5

# --- Vector score scale ---
# Atlas `$vectorSearch` cosine scores are shifted to [0, 1]:
#   atlas_score = (1 + cosine) / 2
# The in-process cosine path returns raw cosine in [-1, 1]. Both paths are
# compared on the raw cosine scale, so an Atlas score is converted back
# before RETRIEVAL_MIN_SCORE is applied:
#   cosine = ATLAS_SCORE_TO_COSINE_SCALE * atlas_score
#            + ATLAS_SCORE_TO_COSINE_OFFSET
ATLAS_SCORE_TO_COSINE_SCALE = 2.0
ATLAS_SCORE_TO_COSINE_OFFSET = -1.0

# --- Confidence scoring (Blueprint 8.5) ---
CONFIDENCE_SOURCE_BASE = 0.4
CONFIDENCE_SOURCE_PER_SOURCE = 0.2
CONFIDENCE_SOURCE_MAX = 1.0
CONFIDENCE_CONTRADICTION_PENALTY_PER = 0.15
CONFIDENCE_CONTRADICTION_PENALTY_MAX = 0.4
CONFIDENCE_VERIFIED_MULTIPLIER = 1.15
CONFIDENCE_UNVERIFIED_MULTIPLIER = 1.0
CONFIDENCE_LOW_THRESHOLD = 0.50
CONFIDENCE_VERY_LOW_THRESHOLD = 0.30
# Blueprint 8.5 recency buckets: age of the most recent supporting source.
CONFIDENCE_RECENCY_FRESH_DAYS = 30
CONFIDENCE_RECENCY_RECENT_DAYS = 90
CONFIDENCE_RECENCY_YEAR_DAYS = 365
CONFIDENCE_RECENCY_FRESH = 1.0
CONFIDENCE_RECENCY_RECENT = 0.85
CONFIDENCE_RECENCY_OLDER = 0.70
CONFIDENCE_RECENCY_STALE = 0.50

# --- Caching ---
QUERY_CACHE_TTL_SECONDS = 300
CACHE_VERSION = 1

# --- Redis Streams trimming (Phase 10) ---
# Trim stream entries older than this many seconds (XTRIM MINID by age).
INGESTION_STREAM_TRIM_MAX_AGE_SECONDS = 86400

# --- Rate limits (requests per minute unless noted) — Blueprint 2.4 ---
RATE_LIMIT_AUTH_GOOGLE = "20/minute"
RATE_LIMIT_AUTH_REFRESH = "30/minute"
RATE_LIMIT_WORKSPACE_STATUS = "60/minute"
RATE_LIMIT_INGEST_WEBHOOK = "500/minute"
RATE_LIMIT_INGEST_FILES = "20/minute"
RATE_LIMIT_INGEST_STATUS = "100/minute"
RATE_LIMIT_ENTITY_REVIEW = "60/minute"
RATE_LIMIT_ENTITY_REVIEW_ACTION = "20/minute"
RATE_LIMIT_QUERY = "30/minute"
RATE_LIMIT_GRAPH_READ = "60/minute"
RATE_LIMIT_GRAPH_NODE = "100/minute"
RATE_LIMIT_GRAPH_DRIFT = "30/minute"
RATE_LIMIT_EXPERTS = "60/minute"
RATE_LIMIT_GAPS = "60/minute"
RATE_LIMIT_DOCUMENTS = "60/minute"
RATE_LIMIT_DOCUMENTS_APPROVE = "20/minute"
RATE_LIMIT_HEALTH = "200/minute"

# --- JWT ---
# Deliberately NOT duplicated here (Rule R-33/R-38): expiry values are
# configurable per Settings.jwt_access_token_expiry_minutes /
# jwt_refresh_token_expiry_days in app/config.py, sourced from
# JWT_ACCESS_TOKEN_EXPIRY_MINUTES / JWT_REFRESH_TOKEN_EXPIRY_DAYS env
# vars. A prior session put these values here too as plain constants -
# two sources of truth for the same number - removed this session
# (Phase 4) since Blueprint 2.5's 15min/7day are defaults, not fixed.
JWT_ISSUER = "omnirag"

# --- File uploads ---
MAX_UPLOAD_FILE_SIZE_MB = 10
SUPPORTED_UPLOAD_FORMATS = {"pdf", "docx"}
BYTES_PER_MB = 1024 * 1024

# --- Document chunking (Blueprint 8.2) ---
# 400-token chunks, 50-token overlap, sentence-aware. No tokenizer is
# loaded until Phase 6 (sentence-transformers), so tokens are estimated
# from word count; ~1.3 tokens per English word is the usual rule of
# thumb. Revisit if Phase 6 measures real token counts differently.
CHUNK_SIZE_TOKENS = 400
CHUNK_OVERLAP_TOKENS = 50
APPROX_TOKENS_PER_WORD = 1.3

# --- Community verification (Blueprint 2.3) ---
KTD_APPROVALS_REQUIRED = 2
KTD_TOP_CONTRIBUTORS_NOTIFIED = 3

# --- Web-search fallback (Step 7, Blueprint 2.4 / 2.5 A10) ---
WEB_SEARCH_PROVIDER_HOST = "scraperapi.novada.com"
WEB_SEARCH_PROVIDER_URL = f"https://{WEB_SEARCH_PROVIDER_HOST}/search"
WEB_SEARCH_ENGINE = "google"
# Outbound HTTPS allowlist (Blueprint 2.5 A10). The web fallback may
# contact only its provider host. No page is fetched.
OUTBOUND_HTTPS_ALLOWLIST = frozenset(
    {
        "integrate.api.nvidia.com",
        "slack.com",
        "github.com",
        "accounts.google.com",
        WEB_SEARCH_PROVIDER_HOST,
    }
)

from app.shared.constants_runtime import *  # noqa: F403, E402
