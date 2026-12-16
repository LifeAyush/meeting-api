from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.crud.meeting import get_meeting
from app.crud.transcript import get_transcripts_by_meeting
from app.db.session import get_db
from app.schemas.transcript import TranscriptRead

router = APIRouter()


@router.get("/{meeting_id}", response_model=list[TranscriptRead])
def transcripts_api(meeting_id: str, db: Session = Depends(get_db)) -> list[TranscriptRead]:
    """List all transcripts for a given meeting."""
    if not get_meeting(db, meeting_id):
        raise HTTPException(status_code=404, detail="Meeting not found")
    return get_transcripts_by_meeting(db, meeting_id)
