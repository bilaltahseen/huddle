"""Liveness. Deliberately does not touch the provider — this answers 'is the
process up', not 'is Google up'."""

from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
