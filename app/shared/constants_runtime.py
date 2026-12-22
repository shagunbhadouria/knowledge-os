"""Runtime constants: ingestion, privacy, LLM, classifier and later phases."""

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
# XREADGROUP BLOCK returns immediately when a message arrives; only idle
# polling shrinks. 30s cuts idle Redis commands to about 2/minute.
INGESTION_READ_BLOCK_MS = 30_000
# XAUTOCLAIM runs at most once per this interval, not on every poll.
INGESTION_RECLAIM_INTERVAL_S = 60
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
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
    r"\b(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]\d{3}[-.\s]\d{4}\b",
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
# Contribution scores use one 0-100 scale. Each event adds its message-type
# weight (1.0 decision, 0.8 solution, 0.4 context, 0.2 question, 0 noise)
# and the total stops at this maximum.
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
# Inactivity threshold comes from Settings.ktd_inactivity_days.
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
    "current knowledge graph. This question has been logged as a knowledge gap."
)

# Maximum characters of a retrieved node's text used as a citation excerpt.
CITATION_EXCERPT_MAX_CHARS = 200

# Fixed notice prepended by code to every web-search fallback answer (Step 7).
WEB_FALLBACK_NOTICE = (
    "I couldn't find this in your ingested documents, so I searched the web."
)
# A question naming a person (two capitalised words) is blocked before any
# external web search, even when the classifier says internal_knowledge.
WEB_FALLBACK_SENSITIVE_PATTERNS = (r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b",)

# --- Slack user mapping (optional, A2) ---
SLACK_USERS_INFO_URL = "https://slack.com/api/users.info"
SLACK_USERS_TIMEOUT_SECONDS = 5.0

# --- API ---
API_VERSION = "v1"
