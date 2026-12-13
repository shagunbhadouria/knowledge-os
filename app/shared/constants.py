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

# --- Redis Streams ingestion pipeline (Blueprint 2.7 / Phase 5) ---
# Named here now (Phase 3) even though the consumer worker that reads
# from these is Phase 5 scope, so the stream/group can be created
# idempotently as part of database setup and Rule R-34 (no magic
# strings) holds from the first reference onward, not retrofitted
# later once ingestion code exists.
INGESTION_STREAM_NAME = "omnirag:events"
INGESTION_DEAD_LETTER_STREAM_NAME = "omnirag:dead"
INGESTION_CONSUMER_GROUP = "omnirag-workers"
# Blueprint Phase 5: "events that fail 3 times go to omnirag:dead".
INGESTION_MAX_DELIVERY_ATTEMPTS = 3
# A pending message idle this long is considered abandoned (crashed or
# failed consumer) and is reclaimed with XAUTOCLAIM. MUST exceed the
# worst-case time one consumer needs to work through a whole batch
# (INGESTION_BATCH_SIZE x OLLAMA_PRIVACY_TIMEOUT_SECONDS = 200s), or a
# second worker reclaims messages still queued in the first and the
# duplicate deliveries push healthy events toward the dead-letter
# stream. test_retry_idle_exceeds_worst_case_batch_time enforces this.
INGESTION_RETRY_IDLE_MS = 300_000
INGESTION_READ_BLOCK_MS = 2_000
INGESTION_BATCH_SIZE = 10
INGESTION_ERROR_BACKOFF_SECONDS = 2.0
INGESTION_ERROR_MESSAGE_MAX_CHARS = 500
INGESTION_SHUTDOWN_TIMEOUT_SECONDS = 10.0
# Events from one webhook delivery (a push can carry thousands of
# commits) are stored/published concurrently up to this many at a time.
INGESTION_FANOUT_CONCURRENCY = 20

# --- Backing-service timeouts (R-38) ---
# pymongo's default server-selection timeout is 30s; GitHub abandons a
# webhook after 10s, so a Mongo outage must fail fast with a 503.
MONGO_SERVER_SELECTION_TIMEOUT_MS = 5_000

# --- Privacy classification (Blueprint 8.1 / 5.1) ---
OLLAMA_PRIVACY_MODEL = "llama3"
OLLAMA_PRIVACY_TIMEOUT_SECONDS = 20.0
PRIVACY_CLASSIFIER_MAX_CHARS = 1000
# Non-AI fallback (Rule R-95). In production Ollama is never available
# (Blueprint 5.1), so this layer is the ONLY classifier there - it must
# be precise. Matching bare topic words ("password", "credit card")
# would silently drop normal engineering talk (hashing passwords, a
# payments service) from the graph, gutting the product. So: HR terms
# are unambiguous phrases, PII keywords are identifiers, and
# credentials are matched by SHAPE (assignment with a value, known
# token prefixes), not by topic. Known residual risk: a credential or
# PII fact written in free prose with no recognisable shape is only
# caught by the Ollama layer, i.e. not in production.
PRIVACY_HR_KEYWORDS = (
    "performance review",
    "performance improvement plan",
    "disciplinary action",
    "termination letter",
    "laid off",
    "layoffs",
    "harassment",
    "salary",
    "compensation package",
    "resignation letter",
    "severance",
)
PRIVACY_SENSITIVE_KEYWORDS = (
    "ssn",
    "social security number",
    "aadhaar",
    "passport number",
    "medical record",
    "medical diagnosis",
    "home address",
)
# Case-insensitive. 16-digit card-like, 12-digit Aadhaar-like, US
# SSN-like, PEM private key, credential assignment (password=..., api
# key: ...), and well-known token prefixes (GitHub, Slack, AWS, Groq,
# OpenAI-style).
PRIVACY_SENSITIVE_PATTERNS = (
    r"\b(?:\d[ -]?){15}\d\b",
    r"\b\d{4}\s\d{4}\s\d{4}\b",
    r"\b\d{3}-\d{2}-\d{4}\b",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"\b(?:password|passwd|pwd|secret|api[_ -]?key|access[_ -]?token|auth[_ -]?token)"
    r"\s*[:=]\s*\S{4,}",
    r"\bghp_[A-Za-z0-9]{20,}",
    r"\bxox[abpr]-[A-Za-z0-9-]{10,}",
    r"\bAKIA[0-9A-Z]{16}\b",
    r"\bgsk_[A-Za-z0-9]{20,}",
    r"\bsk-[A-Za-z0-9]{20,}",
)

# --- LLM client (Phase 6b, Blueprint 8.1) ---
# R-38: never inline a timeout. Classification runs on every ingested
# message, so the timeout is also the worst-case latency this stage can add
# to the consumer before the rule-based fallback fires.
LLM_REQUEST_TIMEOUT_SECONDS = 15.0
LLM_TEMPERATURE_DETERMINISTIC = 0.0
LLM_CLASSIFIER_MAX_TOKENS = 120
# Content length cap for classification input, matching the privacy
# classifier's cap: a 5000-line commit message must not become a 5000-token
# prompt on every ingest.
MESSAGE_CLASSIFIER_MAX_CHARS = 1000

# --- Five-type message classifier (Blueprint 8.1) ---
# Rule-based fallback vocabulary. Phrase lists, not single words: "decided"
# alone appears in "we never decided", and single-word matching is exactly
# what made the privacy classifier's first draft drop normal engineering
# talk (Phase 5 decision). Lowercase; matching is case-insensitive.
CLASSIFIER_DECISION_PHRASES = (
    "we decided",
    "decided to",
    "we're going with",
    "we are going with",
    "going with",
    "agreed on",
    "we agreed",
    "we chose",
    "we'll use",
    "we will use",
    "let's go with",
    "final call",
    "we settled on",
    "approved the plan",
    "decision:",
)
CLASSIFIER_QUESTION_PHRASES = (
    "does anyone know",
    "any idea",
    "how do we",
    "why did we",
    "what happened to",
    "can someone",
    "should we",
)
CLASSIFIER_SOLUTION_PHRASES = (
    "fixed by",
    "the fix is",
    "fixed in",
    "resolved by",
    "root cause was",
    "solution:",
    "the workaround is",
    "this fixes",
    "turns out the problem was",
)
# A message is NOISE when, after stripping URLs and whitespace, it has less
# than this many characters or at most this many words and no marker above.
# Blueprint 8.1: "Short, no substance -> NOISE".
CLASSIFIER_NOISE_MIN_CHARS = 12
CLASSIFIER_NOISE_MAX_WORDS = 2
# Deterministic confidences for the rule layer. Deliberately well below 1.0:
# rules are a fallback, not a measurement, and a downstream consumer should
# be able to tell a rule hit from an LLM judgement by the number alone.
CLASSIFIER_RULE_CONFIDENCE = {
    "DECISION": 0.82,
    "QUESTION": 0.80,
    "SOLUTION": 0.78,
    "NOISE": 0.70,
    "CONTEXT": 0.40,
}

# --- Graph writer weights (Phase 6b, Blueprint: "weighted by message type
# (DECISION scores highest)") ---
# DELIBERATELY INVERTED from a naive reading of the Blueprint. A DECISION is
# the strongest evidence that the *decider* knows the concept, but it is also
# the rarest event, so it is weighted highest per occurrence (Blueprint
# says so explicitly). "scores highest" refers to the weight, not the count.
EXPERTISE_WEIGHT_DECISION = 1.0
EXPERTISE_WEIGHT_SOLUTION = 0.8
EXPERTISE_WEIGHT_CONTEXT = 0.4
EXPERTISE_WEIGHT_QUESTION = 0.2
EXPERTISE_WEIGHT_NOISE = 0.0
EXPERTISE_SCORE_MAX = 100.0

# --- Graph writer content limits (Blueprint 2.3: source.content_preview is
# "first 200 chars") ---
CONTENT_PREVIEW_CHARS = 200
DECISION_STATEMENT_MAX_CHARS = 500

# --- Reversal detection (Phase 6b, Blueprint silent on the mechanism) ---
# A new DECISION only supersedes an existing active decision when it says so
# in words. Silence is not a reversal: two decisions about the same concept
# are a contradiction (Phase 6c), not a supersession.
REVERSAL_PHRASES = (
    "revert",
    "reverted",
    "reversing",
    "roll back",
    "rolling back",
    "rolled back",
    "go back to",
    "going back to",
    "no longer use",
    "no longer using",
    "stop using",
    "stopped using",
    "move away from",
    "moving away from",
    "moved away from",
    "replace",
    "replacing",
    "supersede",
    "supersedes",
)

# --- Redis pub/sub SSE broadcast (Blueprint 2.7 / Phase 8) ---
# Blueprint 2.7 names this channel descriptively ("SSE broadcast
# channel", "agent_status pub/sub events") but never assigns it a
# fixed string the way the ingestion stream/group above are named -
# this constant is that missing fixed name, chosen now (Phase 3) for
# the same reason INGESTION_STREAM_NAME was: Rule R-34 holds from the
# first reference onward. The actual publisher (app/agents/
# coordinator.py, emitting agent_status events) and subscriber
# (app/websocket/, bridging to the SSE response stream) are both
# Phase 8 scope - nothing publishes or subscribes yet. What Phase 3
# delivers is the channel being named and connectivity to Redis pub/
# sub being verified (app.database.redis.verify_pubsub_ready), not a
# working pub/sub feature with no publisher to test it against.
AGENT_STATUS_CHANNEL = "omnirag:agent_status"

# --- Knowledge gap detection (Phase 9) ---
# Threshold for Question nodes' ask_count to surface as knowledge gaps.
# Blueprint Phase 9 says ask_count > 3, and the /gaps query compares
# with a strict >, so the threshold is 3.
GAP_ASK_COUNT_THRESHOLD = 3

# --- Gap risk levels (Phase 9) ---
# Ranking contribution_score + gap_risk (low/medium/high) for experts per concept.
GAP_RISK_LOW = "low"
GAP_RISK_MEDIUM = "medium"
GAP_RISK_HIGH = "high"

# --- Knowledge Transfer Document (Phase 9) ---
# Inactivity threshold after which an Entity is considered stale and a
# KTD is triggered. Checked asynchronously in the app lifespan.
KTD_INACTIVITY_DAYS = 30
# How often the lifespan background task (ktd_monitor_loop) rescans for
# stale entities. Hourly: the trigger is measured in days, so a faster
# scan finds nothing new and only costs a Neo4j round trip (R-38: the
# interval is never inlined at the call site).
KTD_CHECK_INTERVAL_SECONDS = 3600

# --- Query answers (Blueprint 8.5) ---
# Zero-evidence text from Blueprint 8.5, returned instead of an empty
# answer when retrieval finds nothing or the hallucination guard strips
# every claim.
ZERO_EVIDENCE_MESSAGE = (
    "OmniRAG could not find relevant information for this question in the "
    "current knowledge graph"
)

# Maximum characters of a retrieved node's text used as a citation excerpt.
CITATION_EXCERPT_MAX_CHARS = 200

# --- API ---
API_VERSION = "v1"
