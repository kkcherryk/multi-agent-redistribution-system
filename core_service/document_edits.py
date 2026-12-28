"""Changing a document after the application was sent: the new file waits for the host, and the old one stays in use
until the host accepts it. (Before that, applicants change their documents freely - see onboarding.py.)"""
from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import files, id_check, onboarding
from .accounts import record_event
from .models import Account, AccountStatus, Document, DocumentEdit, new_id, utcnow
from .notifications import notify, notify_hosts
from .onboarding import RuleError

CAN_ASK = (AccountStatus.UNDER_REVIEW, AccountStatus.VERIFIED)


class DecisionIn(BaseModel):
    accept: bool
    note: str | None = Field(default=None, max_length=2000)
    reviewer_id: str | None = None
    # representative IDs only: the date the host reads on the picture (or that it has none)
    expires_on: date | None = None
    no_expiry: bool = False


def edit_dict(e: DocumentEdit) -> dict:
    return {"id": e.id, "document_id": e.document_id, "kind": e.kind, "filename": e.filename,
            "content_type": e.content_type, "size_bytes": e.size_bytes, "status": e.status, "note": e.note,
            "created_at": e.created_at, "expires_on": e.expires_on, "expiry_status": e.expiry_status}


def _label(role: str, kind: str) -> str:
    rule = onboarding.DOC_RULES.get(role, {}).get(kind)
    return rule.label if rule else kind


def drop(db: Session, edits, upload_dir: Path) -> None:
    for e in list(edits):
        if e.status == "pending":
            files.remove(db, upload_dir, e.storage_key)
        db.delete(e)
    db.flush()


def ask(db: Session, account: Account, doc: Document, *, filename: str, data: bytes, upload_dir: Path,
        portal: str) -> DocumentEdit:
    if account.status in AccountStatus.EDITABLE:
        raise RuleError("you can still change your documents directly: remove the old file and upload a new one")
    if account.status not in CAN_ASK:
        raise RuleError(f"documents cannot be changed while the application is '{account.status}'")
    ctype = onboarding.check_file(account, doc.kind, data)
    drop(db, db.scalars(select(DocumentEdit).where(DocumentEdit.document_id == doc.id)), upload_dir)  # the newest counts
    key = new_id()
    files.save(db, upload_dir, key, data)
    edit = DocumentEdit(account_id=account.id, document_id=doc.id, kind=doc.kind,
                        filename=onboarding._safe_filename(filename), content_type=ctype, size_bytes=len(data),
                        sha256=hashlib.sha256(data).hexdigest(), storage_key=key)
    if doc.kind == id_check.ID_KIND and account.role == "ngo":
        id_check.check_document(edit, data)
    db.add(edit)
    db.flush()
    record_event(db, "document.edit_requested", portal=portal, actor_id=account.id, subject_id=account.id,
                 kind=doc.kind, document_id=doc.id)
    notify_hosts(db, "document_edit", f"{account.display_name} wants to change a document",
                 f"{_label(account.role, doc.kind)}: open Review queue to accept or decline it.")
    return edit


def _checked_expiry(edit: DocumentEdit, body: DecisionIn) -> None:
    """An ID is only accepted with a known expiry that has not passed."""
    if body.no_expiry and body.expires_on:
        raise RuleError("choose either an expiry date or no expiry, not both", 422)
    if body.no_expiry:
        edit.expires_on, edit.expiry_status = None, "none"
    elif body.expires_on:
        edit.expires_on, edit.expiry_status = body.expires_on, "host"
    if edit.expiry_status not in id_check.KNOWN:
        raise RuleError("look at the ID and set its expiry date (or choose No expiry date) first", 422)
    if edit.expires_on and edit.expires_on < id_check.today():
        raise RuleError(f"this ID expired on {edit.expires_on:%d/%m/%Y} - ask for a new one")


def decide(db: Session, edit: DocumentEdit, body: DecisionIn, *, upload_dir: Path) -> None:
    account = db.get(Account, edit.account_id)
    note = (body.note or "").strip() or None
    if not body.accept and not note:
        raise RuleError("write a short reason so they know what to change", 422)
    # only one host wins if two press a button at the same time
    won = db.execute(update(DocumentEdit).where(DocumentEdit.id == edit.id, DocumentEdit.status == "pending")
                     .values(status="accepted" if body.accept else "declined", note=note, reviewer_id=body.reviewer_id,
                             decided_at=utcnow()).execution_options(synchronize_session=False)).rowcount
    if won != 1:
        raise RuleError("this change was already decided")
    db.refresh(edit)
    label = _label(account.role, edit.kind)
    if body.accept:
        old = db.get(Document, edit.document_id)
        if old is None:
            raise RuleError("the document it replaces is no longer there")
        if edit.kind == id_check.ID_KIND and account.role == "ngo":
            _checked_expiry(edit, body)
        # the new document keeps the edit's id, so links to the picture stay valid
        db.add(Document(id=edit.id, account_id=account.id, kind=edit.kind, filename=edit.filename,
                        content_type=edit.content_type, size_bytes=edit.size_bytes, sha256=edit.sha256,
                        storage_key=edit.storage_key, expires_on=edit.expires_on, expiry_status=edit.expiry_status))
        files.remove(db, upload_dir, old.storage_key)
        db.delete(old)
        db.delete(edit)
        db.flush()
        notify(db, account.id, "document_edit_accepted", "Your document change was accepted", label)
    else:
        files.remove(db, upload_dir, edit.storage_key)
        notify(db, account.id, "document_edit_declined", "Your document change was not accepted", f"{label}: {note}")
    record_event(db, "document.edit_accepted" if body.accept else "document.edit_declined", portal="admin",
                 actor_id=body.reviewer_id, subject_id=account.id, kind=edit.kind, document_id=edit.document_id)


def build_router(*, get_db, caller_portal, require_admin, own_account, upload_dir: Path) -> APIRouter:
    r = APIRouter()

    def own_document(db: Session, account_id: str, doc_id: str, portal: str) -> tuple[Account, Document]:
        account = own_account(db, account_id, portal)
        doc = db.get(Document, doc_id)
        if doc is None or doc.account_id != account.id:
            raise HTTPException(status_code=404, detail="document not found")
        return account, doc

    @r.post("/internal/accounts/{account_id}/documents/{doc_id}/edit", status_code=201)
    async def ask_edit(account_id: str, doc_id: str, file: UploadFile = File(...),
                       portal: str = Depends(caller_portal), db: Session = Depends(get_db)):
        account, doc = own_document(db, account_id, doc_id, portal)
        data = await file.read(onboarding.MAX_UPLOAD_BYTES + 1)
        edit = ask(db, account, doc, filename=file.filename or "upload", data=data, upload_dir=upload_dir, portal=portal)
        db.commit()
        return edit_dict(edit)

    @r.delete("/internal/accounts/{account_id}/documents/{doc_id}/edit", status_code=204)
    def cancel_edit(account_id: str, doc_id: str, portal: str = Depends(caller_portal), db: Session = Depends(get_db)):
        account, doc = own_document(db, account_id, doc_id, portal)
        drop(db, db.scalars(select(DocumentEdit).where(DocumentEdit.document_id == doc.id)), upload_dir)
        record_event(db, "document.edit_cancelled", portal=portal, actor_id=account.id, subject_id=account.id,
                     kind=doc.kind, document_id=doc.id)
        db.commit()

    @r.get("/internal/document-edits")
    def waiting(_: str = Depends(require_admin), db: Session = Depends(get_db)):
        rows = db.execute(select(DocumentEdit, Account, Document).join(Account, Account.id == DocumentEdit.account_id)
                          .join(Document, Document.id == DocumentEdit.document_id)
                          .where(DocumentEdit.status == "pending").order_by(DocumentEdit.created_at))
        return [{**edit_dict(e), "label": _label(a.role, e.kind), "needs_expiry": e.kind == id_check.ID_KIND,
                 "account": {"id": a.id, "display_name": a.display_name, "role": a.role, "email": a.email},
                 "current": onboarding.document_dict(d)} for e, a, d in rows]

    @r.post("/internal/document-edits/{edit_id}/decision")
    def decision(edit_id: str, body: DecisionIn, _: str = Depends(require_admin), db: Session = Depends(get_db)):
        edit = db.get(DocumentEdit, edit_id)
        if edit is None or edit.status != "pending":
            raise HTTPException(status_code=409, detail="this change was already decided or taken back")
        decide(db, edit, body, upload_dir=upload_dir)
        db.commit()
        return {"accepted": body.accept}

    return r
