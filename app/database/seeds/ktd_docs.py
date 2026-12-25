from __future__ import annotations

from typing import Any

from app.database.seeds.data import _T1, _T3


async def _seed_contents() -> tuple[str, str]:
    from app.intelligence.ktd_template import _generate_ktd_content

    priya = await _generate_ktd_content(
        "Priya Sharma",
        _T3,
        concepts=["PostgreSQL", "MongoDB", "Google OAuth"],
        decisions=["Move from PostgreSQL to MongoDB for the events service"],
    )
    arjun = await _generate_ktd_content(
        "Arjun Mehta",
        _T1,
        concepts=["JWT auth", "deployment pipeline"],
        decisions=[
            "Use JWT for auth instead of session cookies",
            "Require Google OAuth 2.0 for all authentication",
        ],
    )
    return priya, arjun


def _seed_row(
    entity: str, content: str, approvals: list[dict[str, str]]
) -> dict[str, Any]:
    return {
        "doc_type": "knowledge_transfer",
        "subject_entity_id": entity,
        "content": content,
        "trust_tier": "ai_draft",
        "approvals_required": 2,
        "approvals_received": len(approvals),
        "verification_requests": approvals,
        "trigger": "seed",
        "generated_at": _T3,
        "verified_at": None,
    }


async def seed_ktd_documents() -> None:
    from app.database.mongodb import get_generated_documents_collection

    col = get_generated_documents_collection()
    if await col.count_documents({"trigger": "seed"}) >= 2:
        return
    priya_content, arjun_content = await _seed_contents()
    priya_approval = {
        "user_id": "divya-rao-local",
        "approver_name": "Divya Rao",
        "approved_at": _T1.isoformat(),
    }
    await col.insert_one(_seed_row("Priya Sharma", priya_content, [priya_approval]))
    await col.insert_one(_seed_row("Arjun Mehta", arjun_content, []))
