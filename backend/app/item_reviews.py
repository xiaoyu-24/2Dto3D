"""Human decisions apply to one publication, even when a rerun reuses its row."""

from hashlib import sha256
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import bindparam, text


class ItemReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["confirmed", "flagged"]
    note: str | None = Field(default=None, max_length=4000)


REVIEW_STATUSES = ("manual_required", "verified_fail", "unmatched")


def revision_token(version) -> str:
    parts = [str(version["task_id"]), version["version"], version["geometry_revision"],
             str(version["published_at"]), (version["geometry_sha"] or b"").hex(),
             (version["checklist_sha"] or b"").hex()]
    return sha256("\0".join(parts).encode()).hexdigest()


def load_item_reviews(conn, versions: dict[int, str]) -> dict[int, dict]:
    result = {vid: {} for vid in versions}
    if not versions:
        return result
    stmt = text("""SELECT r.*, u.login AS reviewed_by_login FROM version_item_review r
                   JOIN app_user u ON u.id=r.reviewed_by
                   WHERE r.version_id IN :ids""").bindparams(bindparam("ids", expanding=True))
    for row in conn.execute(stmt, {"ids": list(versions)}).mappings():
        vid = row["version_id"]
        if row["revision_token"].hex() != versions[vid]:
            continue
        result[vid][row["item_id"]] = {
            "decision": row["decision"], "note": row["note"],
            "reviewed_by": row["reviewed_by"], "reviewed_by_login": row["reviewed_by_login"],
            "reviewed_at": row["reviewed_at"].isoformat(timespec="microseconds") + "Z",
        }
    return result


def review_summary(iv: dict | None, reviews: dict) -> dict[str, int]:
    counts = (iv or {}).get("counts") or {}
    manual_total = int(counts.get("manual_required") or 0)
    pending = sum(int(counts.get(k) or 0) for k in REVIEW_STATUSES)
    confirmed = flagged = manual_confirmed = manual_flagged = 0
    for item in (iv or {}).get("items") or []:
        decision = reviews.get(item.get("id"), {}).get("decision")
        if not decision:
            continue
        if item.get("status") in REVIEW_STATUSES:
            pending -= 1
        if decision == "confirmed":
            confirmed += 1
            if item.get("status") == "manual_required":
                manual_confirmed += 1
        elif decision == "flagged":
            flagged += 1
            if item.get("status") == "manual_required":
                manual_flagged += 1
    return {
        "pending": max(0, pending), "confirmed": confirmed, "flagged": flagged,
        "manual_pending": max(0, manual_total - manual_confirmed - manual_flagged),
        "manual_confirmed": manual_confirmed, "manual_flagged": manual_flagged,
    }


def save_item_review(conn, version_id: int, token: str, iv: dict | None, item_id: str,
                     data: ItemReviewInput | None, user_id: int, expected_reviewed_at: str | None):
    matches = [item for item in (iv or {}).get("items") or [] if item.get("id") == item_id]
    if not matches:
        raise HTTPException(404, "当前修订没有这条检查项")
    if len(matches) != 1 or not item_id.strip() or len(item_id) > 512:
        raise HTTPException(422, "检查项编号无效或不唯一，无法逐项复核")
    if data and data.decision == "confirmed" and matches[0].get("status") not in REVIEW_STATUSES:
        raise HTTPException(422, "仅人工项、校验未通过和未匹配项可以确认")

    reviews = load_item_reviews(conn, {version_id: token})[version_id]
    current = reviews.get(item_id)
    if expected_reviewed_at is not None and (current or data):
        if expected_reviewed_at != (current or {}).get("reviewed_at", ""):
            raise HTTPException(409, "该项已由其他审核人更新，请核对最新决定")

    params = {"vid": version_id, "item": item_id, "token": bytes.fromhex(token)}
    if data:
        conn.execute(text("""INSERT INTO version_item_review
                (version_id, item_id, revision_token, decision, note, reviewed_by, reviewed_at)
                VALUES (:vid, :item, :token, :decision, :note, :uid, UTC_TIMESTAMP(6))
                ON DUPLICATE KEY UPDATE revision_token=:token, decision=:decision, note=:note,
                    reviewed_by=:uid, reviewed_at=UTC_TIMESTAMP(6)"""),
                     {**params, "decision": data.decision, "note": data.note, "uid": user_id})
        reviews = load_item_reviews(conn, {version_id: token})[version_id]
    elif current:
        conn.execute(text("""DELETE FROM version_item_review WHERE version_id=:vid
                             AND item_id=:item AND revision_token=:token"""), params)
        reviews.pop(item_id)
    return {"review": reviews.get(item_id), "item_review_summary": review_summary(iv, reviews)}
