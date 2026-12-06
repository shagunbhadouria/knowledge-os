"""Motor (async PyMongo) connection singleton and collection accessors.

Rule R-48 layer 3: this module owns the *connection* and typed
collection handles, not query/business logic. Repository modules
(app/ingestion/, app/entity_resolution/, app/intelligence/) import
the collection getters below rather than opening their own client.

Collection names match Blueprint 2.3 exactly: raw_events, embeddings,
generated_documents. No other collections exist in v1.

No module-level side effects: the AsyncIOMotorClient is created lazily
on first call, same pattern as app/database/neo4j.py and
app/config.get_settings().

DEBT-008 — MongoDB Atlas Vector Search, PERMANENTLY WAIVED for local
dev (user decision, CHANGELOG Decision Log; see ensure_vector_search_
index below for the function-level summary): this project's local
docker-compose.yml runs plain `mongo:7`, which has no mongot sidecar
process. Vector/full-text search requires mongot running alongside
mongod - a bare mongod has no backend to route a vectorSearch
index-creation command to, on any MongoDB version. Confirmed via
docker-compose.yml (no second mongot container, no
searchIndexManagementHostAndPort setParameter) and via MongoDB's own
documentation.

Three attempts were made to fix this locally via mongodb-atlas-local
before the user decided to keep `mongo:7` permanently (full blow-by-
blow in CHANGELOG, "RESULT: mongodb-atlas-local retry" entries):
hostname configuration (ruled out - required by Mongo's docs, not the
cause), volume configuration (ruled out by ablation testing), and
depends_on/startup timing (ruled out - failure reproduced identically
once the full stack ran long enough to surface it). Root cause is most
likely a race condition inside the mongodb-atlas-local image's own
entrypoint on this host's Windows 11 / Docker Desktop / WSL2
combination - unexplained and not further pursued.

Practical effect: ensure_vector_search_index() below will always fail
against local `mongo:7` - this is accepted, not a bug. Real vector
search only runs against MongoDB Atlas (staging/prod), which this
function's call shape is Atlas-API-compatible with unchanged. CI
(.github/workflows/ci.yml) catches and logs the expected OperationFailure
rather than treating it as a broken build.
"""

from __future__ import annotations

from typing import Any

from motor.motor_asyncio import (
    AsyncIOMotorClient,
    AsyncIOMotorCollection,
    AsyncIOMotorDatabase,
)

from app.config import get_settings
from app.shared.constants import (
    EMBEDDING_DIMENSIONS,
    MONGO_SERVER_SELECTION_TIMEOUT_MS,
    MONGODB_ENTITY_MERGES_COLLECTION,
    MONGODB_ENTITY_REVIEW_QUEUE_COLLECTION,
)
from app.shared.logger import get_logger

logger = get_logger(__name__)

# Motor's classes are Generic (mirroring PyMongo's document-type
# parameter). OmniRAG stores plain dict documents throughout, never a
# typed document model, so every alias below is parameterised with
# dict[str, Any] rather than a specific document type -- mypy strict
# mode (pyproject.toml) rejects the bare generic name.
_MotorClient = AsyncIOMotorClient[dict[str, Any]]
_MotorDatabase = AsyncIOMotorDatabase[dict[str, Any]]
_MotorCollection = AsyncIOMotorCollection[dict[str, Any]]

_client: _MotorClient | None = None


def get_client() -> _MotorClient:
    """Return the process-wide Motor client singleton.

    Constructing AsyncIOMotorClient does not block or connect
    immediately — PyMongo/Motor connect lazily and maintain their own
    internal connection pool + monitoring, so this is cheap to call
    at startup even if MongoDB is not yet reachable.
    """

    global _client
    if _client is None:
        settings = get_settings()
        _client = AsyncIOMotorClient(
            settings.mongodb_uri,
            serverSelectionTimeoutMS=MONGO_SERVER_SELECTION_TIMEOUT_MS,
        )
        logger.info("mongodb.client_created")
    return _client


def get_database() -> _MotorDatabase:
    """Return the `omnirag` database handle (database name is taken
    from the URI's path component, per MONGODB_URI in .env.example)."""

    return get_client().get_default_database()


def get_raw_events_collection() -> _MotorCollection:
    """Collection: raw_events (Blueprint 2.3). Every ingested event in
    its original form, never deleted -- replay source if Neo4j needs
    rebuilding."""

    return get_database()["raw_events"]


def get_embeddings_collection() -> _MotorCollection:
    """Collection: embeddings (Blueprint 2.3). sentence-transformers
    vectors.

    CORRECTED (Phase 4, this session): this docstring previously
    claimed local vector search runs via a mongot sidecar on MongoDB
    Community Edition 8.2+. Confirmed false by reading
    docker-compose.yml directly: the mongodb service runs plain
    `mongo:7`, which has no Atlas Search/mongot/$vectorSearch
    capability at all. That claim describes an architecture from an
    earlier, abandoned mongodb-atlas-local attempt (see CHANGELOG's
    "mongodb-atlas-local abandoned" and "mongo:7 finalized" Decision
    Log entries) - it was never true of the code as it currently
    ships, and was left in place as stale, aspirational documentation.
    This is DEBT-008 (CHANGELOG, [High] priority): local dev on
    `mongo:7` has NO local vector-search leg for Phase 7's hybrid
    retrieval. ensure_vector_search_index below will fail or no-op
    against plain mongo:7 - it only does something real against actual
    MongoDB Atlas (cloud) in staging/prod. Do not rely on any
    docstring claim of local vector search working until DEBT-008 is
    explicitly resolved (Atlas cloud for local dev, a different local
    vector store with its own Decision Log entry, or an accepted
    local/prod parity gap)."""

    return get_database()["embeddings"]


def get_generated_documents_collection() -> _MotorCollection:
    """Collection: generated_documents (Blueprint 2.3). AI-generated
    Knowledge Transfer Documents, gap reports, drift summaries."""

    return get_database()["generated_documents"]


def get_entity_merges_collection() -> _MotorCollection:
    """Collection: entity_merges (Phase 6, gap-fill).

    Blueprint 2.3 lists three collections; this is a fourth, and like
    `users` it is an explicit gap-fill rather than a silent addition.
    Blueprint Phase 6 requires "every merge recorded as reversible event in
    MongoDB, undo function restores both nodes" but never names a
    collection, so the missing home is named here
    (MONGODB_ENTITY_MERGES_COLLECTION). One document per merge, written
    BEFORE the ALIAS_OF relationship so a crash between the two leaves an
    undoable record rather than an unrecorded merge.
    """

    return get_database()[MONGODB_ENTITY_MERGES_COLLECTION]


def get_entity_review_queue_collection() -> _MotorCollection:
    """Collection: entity_review_queue (Phase 6, gap-fill).

    Holds the 0.60-0.85 band the Blueprint defines but never stores
    (Decision Log, Phase 6a). A MongoDB collection rather than a Neo4j node
    because it is a human work queue - dismissible, paginated, queryable by
    status - not graph structure.
    """

    return get_database()[MONGODB_ENTITY_REVIEW_QUEUE_COLLECTION]


def get_users_collection() -> _MotorCollection:
    """Collection: users (Phase 4, app/auth/). Not enumerated in
    Blueprint 2.3's original three collections, but required by
    Blueprint 2.5's OAuth flow ("create or update user in MongoDB")
    which Blueprint 2.3 never gave a schema for - added this phase as
    an explicit gap-fill, logged in CHANGELOG/Decision Log rather than
    silently introduced. Fields: google_sub (unique), email, name,
    workspace_id, created_at, last_login_at."""

    return get_database()["users"]


async def close_client() -> None:
    """Close the client's connection pool. Call once on app shutdown."""

    global _client
    if _client is not None:
        _client.close()
        _client = None
        logger.info("mongodb.client_closed")


async def ensure_entity_resolution_indexes() -> None:
    """Indexes for the two Phase 6 collections. Idempotent.

    `pair_key` is unique: a duplicate enqueue of the same candidate pair
    must update the existing pending review, not create a second one a
    reviewer has to answer twice. `merge_id` is unique for the same reason
    in the opposite direction - an undo must address exactly one merge.
    """

    await get_entity_merges_collection().create_index("merge_id", unique=True)
    await get_entity_merges_collection().create_index([("merged_at", -1)])
    await get_entity_review_queue_collection().create_index("pair_key", unique=True)
    await get_entity_review_queue_collection().create_index(
        [("status", 1), ("created_at", 1)]
    )


async def ensure_raw_events_indexes() -> None:
    """Unique index on raw_events.external_id (Blueprint 2.3 / Phase 5:
    "Duplicate GitHub event (same external_id) does not create duplicate
    MongoDB document"). find-then-insert alone races under concurrent
    redeliveries; this index makes exactly-once ingestion a database
    guarantee. Idempotent. Call once on app startup."""

    await get_raw_events_collection().create_index("external_id", unique=True)


async def verify_connectivity() -> bool:
    """Return True if MongoDB actually answers a ping right now.

    Same contract as app.database.neo4j.verify_connectivity: never
    raises, always returns a bool, used by GET /api/v1/health.
    """

    try:
        await get_client().admin.command("ping")
        return True
    except Exception:
        logger.warning("mongodb.connectivity_check_failed", exc_info=True)
        return False


async def ensure_vector_search_index() -> None:
    """Create the Vector Search index on embeddings.embedding
    (Blueprint 2.3/8.2, 384 dims, cosine). DEBT-008: PERMANENTLY
    WAIVED for local `mongo:7` (no mongot sidecar) - WILL fail here by
    design, only works against real Atlas. Full history: module
    docstring above + CHANGELOG Decision Log. Idempotent; also
    creates the embeddings collection first since create_search_index
    requires it to exist server-side.
    """

    from pymongo.errors import CollectionInvalid, OperationFailure
    from pymongo.operations import SearchIndexModel

    try:
        await get_database().create_collection("embeddings")
        logger.info("mongodb.embeddings_collection_created")
    except CollectionInvalid:
        logger.info("mongodb.embeddings_collection_already_exists")

    collection = get_embeddings_collection()
    model = SearchIndexModel(
        definition={
            "fields": [
                {
                    "type": "vector",
                    "numDimensions": EMBEDDING_DIMENSIONS,
                    "path": "embedding",
                    "similarity": "cosine",
                }
            ]
        },
        name="embeddings_vector_index",
        type="vectorSearch",
    )
    try:
        await collection.create_search_index(model=model)
        logger.info("mongodb.vector_search_index_created", name=model.document["name"])
    except OperationFailure as exc:
        if (
            "already exists" not in str(exc).lower()
            and "duplicate" not in str(exc).lower()
        ):
            raise
        logger.info(
            "mongodb.vector_search_index_already_exists",
            name=model.document["name"],
        )


async def list_search_indexes() -> list[dict[str, Any]]:
    """Return every MongoDB Search/Vector Search index currently
    defined on the embeddings collection, via list_search_indexes() -
    used by tests and manual verification (Blueprint Phase 3 exit
    criterion: "verified via Atlas dashboard", or against real Atlas
    or a correctly-configured mongot sidecar, this function. Against
    this project's actual local mongo:7 (no mongot, DEBT-008), this
    will return an empty list or fail the same way
    ensure_vector_search_index above does - not silently substitute
    for a working local vector-search backend)."""

    collection = get_embeddings_collection()
    cursor = collection.list_search_indexes()
    return [doc async for doc in cursor]
