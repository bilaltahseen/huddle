"""Job progress. The client polls this; it is the only honest source of
'how far along is my transcript'."""

from fastapi import APIRouter

from api.app import db
from api.app.errors import NotFoundError
from api.app.models import Job

router = APIRouter(tags=["jobs"])


@router.get("/jobs/{job_id}", response_model=Job)
async def get_job(job_id: str) -> Job:
    async with db.connect() as conn:
        row = await db.get_job(conn, job_id)
    if row is None:
        raise NotFoundError(f"No job with id {job_id}.")
    return Job.model_validate(dict(row))
