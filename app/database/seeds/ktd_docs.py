from __future__ import annotations

from app.database.seeds.data import _T1, _T3


async def seed_ktd_documents() -> None:
    from app.database.mongodb import get_generated_documents_collection

    col = get_generated_documents_collection()
    if await col.count_documents({"trigger": "seed"}) >= 2:
        return
    await col.insert_one(
        {
            "doc_type": "knowledge_transfer",
            "subject_entity_id": "Priya Sharma",
            "content": "KTD",
            "trust_tier": "ai_draft",
            "verification_requests": [],
            "approvals_required": 2,
            "approvals_received": 1,
            "approvals": [{"user_id": "u1", "approved_at": _T1.isoformat()}],
            "trigger": "seed",
            "generated_at": _T3,
            "verified_at": None,
        }
    )
    await col.insert_one(
        {
            "doc_type": "knowledge_transfer",
            "subject_entity_id": "Arjun Mehta",
            "content": "KTD",
            "trust_tier": "ai_draft",
            "verification_requests": [],
            "approvals_required": 2,
            "approvals_received": 0,
            "trigger": "seed",
            "generated_at": _T3,
            "verified_at": None,
        }
    )
