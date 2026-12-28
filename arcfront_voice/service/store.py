"""Persistence: practices, calls (encrypted transcripts), staff queue, and an append-only audit log.

Stores no raw phone numbers and no plaintext transcripts. Audit rows carry ids and actions only,
never PHI.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import DateTime, Integer, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from arcfront_voice.runtime.models import Conversation
from arcfront_voice.service.security import FieldCipher, pseudonymise_phone


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class PracticeRow(Base):
    __tablename__ = "practices"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    phone_number: Mapped[Optional[str]] = mapped_column(String(32), unique=True, nullable=True)
    language: Mapped[str] = mapped_column(String(8))


class CallRow(Base):
    __tablename__ = "calls"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    practice_id: Mapped[str] = mapped_column(String(64), index=True)
    direction: Mapped[str] = mapped_column(String(16))           # inbound | simulated
    caller_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    state: Mapped[str] = mapped_column(String(24))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    transcript_enc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    scorecard_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # no PHI


class QueueRow(Base):
    __tablename__ = "staff_queue"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    call_id: Mapped[str] = mapped_column(String(36), index=True)
    practice_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(24))                # booking_request | escalation
    slots_enc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class AuditRow(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(48))
    target: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class Store:
    def __init__(self, database_url: str, cipher: FieldCipher, phone_secret: Optional[str]) -> None:
        connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
        self.engine = create_engine(database_url, connect_args=connect_args)
        self._sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.cipher = cipher
        self.phone_secret = phone_secret

    def create_all(self) -> None:
        Base.metadata.create_all(self.engine)

    def session(self) -> Session:
        return self._sessions()

    # ---- audit ----
    def audit(self, s: Session, actor: str, action: str, target: Optional[str] = None) -> None:
        s.add(AuditRow(ts=_now(), actor=actor, action=action, target=target))

    # ---- practices ----
    def upsert_practice(self, pid: str, name: str, phone: Optional[str], language: str) -> None:
        with self.session() as s:
            row = s.get(PracticeRow, pid)
            if row is None:
                s.add(PracticeRow(id=pid, name=name, phone_number=phone, language=language))
            else:
                row.name, row.phone_number, row.language = name, phone, language
            s.commit()

    def practice_by_phone(self, to_number: str) -> Optional[PracticeRow]:
        with self.session() as s:
            row = s.execute(select(PracticeRow).where(PracticeRow.phone_number == to_number)).scalar_one_or_none()
            if row is not None:
                s.expunge(row)
            return row

    def practices(self) -> list[PracticeRow]:
        with self.session() as s:
            rows = list(s.execute(select(PracticeRow)).scalars())
            s.expunge_all()
            return rows

    # ---- calls ----
    def create_call(self, practice_id: str, direction: str, caller_phone: Optional[str] = None) -> str:
        cid = str(uuid.uuid4())
        caller_hash = pseudonymise_phone(caller_phone, self.phone_secret) if caller_phone else None
        with self.session() as s:
            s.add(CallRow(id=cid, practice_id=practice_id, direction=direction, caller_hash=caller_hash,
                          state="in_progress", started_at=_now()))
            s.commit()
        return cid

    def finish_call(self, call_id: str, conv: Conversation, scorecard: Optional[dict[str, Any]]) -> None:
        transcript = [
            {"speaker": t.speaker.value, "text": t.text, "events": t.events} for t in conv.turns
        ]
        # Slot values are PHI. Keep them only inside the encrypted blob.
        payload = {"transcript": transcript, "slots": conv.slots}
        with self.session() as s:
            row = s.get(CallRow, call_id)
            row.state = conv.state.value
            row.ended_at = _now()
            row.transcript_enc = self.cipher.encrypt_json(payload)
            row.scorecard_json = json.dumps(scorecard) if scorecard else None
            s.commit()

    def call_practice_id(self, call_id: str) -> Optional[str]:
        with self.session() as s:
            row = s.get(CallRow, call_id)
            return row.practice_id if row else None

    def list_calls(self, practice_id: Optional[str] = None, limit: int = 100) -> list[dict]:
        with self.session() as s:
            q = select(CallRow).order_by(CallRow.started_at.desc()).limit(limit)
            if practice_id:
                q = q.where(CallRow.practice_id == practice_id)
            rows = s.execute(q).scalars().all()
            return [{"id": r.id, "practice_id": r.practice_id, "direction": r.direction,
                     "state": r.state, "started_at": r.started_at.isoformat(),
                     "ended_at": r.ended_at.isoformat() if r.ended_at else None} for r in rows]

    def get_call(self, call_id: str, actor: str) -> Optional[dict]:
        with self.session() as s:
            r = s.get(CallRow, call_id)
            if r is None:
                return None
            self.audit(s, actor, "read_transcript", call_id)
            s.commit()
            data = {"id": r.id, "practice_id": r.practice_id, "state": r.state,
                    "started_at": r.started_at.isoformat(),
                    "scorecard": json.loads(r.scorecard_json) if r.scorecard_json else None}
            if r.transcript_enc:
                data.update(self.cipher.decrypt_json(r.transcript_enc))
            return data

    # ---- staff queue ----
    def enqueue(self, call_id: str, practice_id: str, kind: str, slots: dict) -> int:
        with self.session() as s:
            row = QueueRow(call_id=call_id, practice_id=practice_id, kind=kind,
                           slots_enc=self.cipher.encrypt_json(slots), status="open", created_at=_now())
            s.add(row)
            s.flush()
            self.audit(s, "system", f"queue_{kind}", call_id)
            s.commit()
            return row.id

    def open_queue(self, actor: str, practice_id: Optional[str] = None) -> list[dict]:
        with self.session() as s:
            q = select(QueueRow).where(QueueRow.status == "open").order_by(QueueRow.created_at)
            if practice_id:
                q = q.where(QueueRow.practice_id == practice_id)
            rows = s.execute(q).scalars().all()
            self.audit(s, actor, "read_queue", practice_id)
            s.commit()
            return [{"id": r.id, "call_id": r.call_id, "practice_id": r.practice_id, "kind": r.kind,
                     "created_at": r.created_at.isoformat(),
                     "slots": self.cipher.decrypt_json(r.slots_enc) if r.slots_enc else {}} for r in rows]

    def resolve(self, queue_id: int, actor: str) -> bool:
        with self.session() as s:
            r = s.get(QueueRow, queue_id)
            if r is None or r.status != "open":
                return False
            r.status, r.resolved_by = "resolved", actor
            self.audit(s, actor, "resolve_queue", str(queue_id))
            s.commit()
            return True

    def audit_log(self, limit: int = 200) -> list[dict]:
        with self.session() as s:
            rows = s.execute(select(AuditRow).order_by(AuditRow.id.desc()).limit(limit)).scalars().all()
            return [{"ts": r.ts.isoformat(), "actor": r.actor, "action": r.action, "target": r.target}
                    for r in rows]
