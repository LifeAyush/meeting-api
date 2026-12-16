from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.crud.meeting import get_meeting
from app.crud.summary import get_summary_by_meeting_id
from app.db.session import get_db
from app.schemas.summary import SummaryOut
from app.services.summarizer import SummaryError, summarize_meeting, summary_to_out

router = APIRouter()


@router.post("/{meeting_id}", response_model=SummaryOut)
def summary_api(meeting_id: UUID, db: Session = Depends(get_db)) -> SummaryOut:
    """Summarize a meeting and return the summary plus action items."""
    if not get_meeting(db, str(meeting_id)):
        raise HTTPException(status_code=404, detail="Meeting not found")
    try:
        return summarize_meeting(db, str(meeting_id))
    except SummaryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/{meeting_id}", response_model=SummaryOut)
def get_summary_api(meeting_id: UUID, db: Session = Depends(get_db)) -> SummaryOut:
    """Return an existing summary for a meeting (creates none)."""
    existing = get_summary_by_meeting_id(db, str(meeting_id))
    if not existing:
        raise HTTPException(status_code=404, detail="Summary not found")
    return summary_to_out(existing)
