import json
from datetime import datetime

from sqlalchemy.orm import Session

from app.models.summary import Summary
from app.schemas.summary import ActionItem, SummaryCreate


def get_summary_by_meeting_id(db: Session, meeting_id: str) -> Summary | None:
    """Retrieve a summary by meeting ID."""
    return db.query(Summary).filter(Summary.meeting_id == meeting_id).first()


def save_summary(db: Session, summary: SummaryCreate, created_at: datetime) -> Summary:
    """Create the meeting's summary, or replace the one it already has."""
    db_summary = get_summary_by_meeting_id(db, summary.meeting_id)
    if db_summary is None:
        db_summary = Summary(meeting_id=summary.meeting_id)
        db.add(db_summary)
    db_summary.summary_text = summary.summary_text
    db_summary.action_items_json = json.dumps([item.model_dump() for item in summary.action_items])
    db_summary.created_at = created_at
    db.commit()
    db.refresh(db_summary)
    return db_summary


def parse_action_items(summary: Summary) -> list[ActionItem]:
    raw = summary.action_items_json or "[]"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    items: list[ActionItem] = []
    for entry in data:
        if isinstance(entry, dict) and entry.get("task"):
            items.append(ActionItem(**entry))
    return items
