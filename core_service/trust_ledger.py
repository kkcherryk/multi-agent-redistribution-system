"""Trust accounting runs in the transaction which changes the pickup."""
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from shared.geo import haversine_km

from .agents.routing import ROAD_FACTOR, STOP_MINUTES, travel_minutes
from .models import (Account, Assignment, FoodListing, HelpTicket, Inspection, LocationPing, TrustBalance,
                     TrustChange, TrustOutcome, TrustReview)
from .trust_rules import PENALTIES, late_code, level, step

EVENTS = {"listing.created", "listing.accepted", "pickup.released", "pickup.reassigned", "pickup.expired",
          "pickup.rejected", "pickup.collected", "food.delivered", "food.disposed", "food.distributed"}


def summary(db, account_id):
    balance = db.get(TrustBalance, account_id)
    score, streak = (balance.score, balance.streak) if balance else (50, 0)
    following, _, _ = step(score, streak, "ngo", "success")
    return dict(score=score, streak=streak, level=level(score), next_reward=round(following - score, 2),
                method="Verified transactions, adaptive rewards, streak bonuses and confirmed faults")


def _lock(db, account_id):
    # Serialize assignments for the same account, including creation of its first balance.
    db.scalar(select(Account.id).where(Account.id == account_id).with_for_update())
    balance = db.get(TrustBalance, account_id, populate_existing=True)
    if balance is None:
        balance = TrustBalance(account_id=account_id)
        db.add(balance)
        db.flush()
    return balance


def _apply(db, row, decision, reviewer=None, explanation=""):
    old = row.decision
    row.decision, row.reviewer, row.explanation = decision, reviewer, explanation
    row.revision += 1
    if old == decision or {old, decision} <= {"neutral", "pending"}:
        return
    balance = _lock(db, row.account_id)
    previous = balance.score
    # Corrections can change later tiers and streaks. Replay effective decisions in
    # transaction order, retaining the original audit entries and posting the net change.
    score, streak = balance.opening, 0
    for item in db.scalars(select(TrustOutcome).where(TrustOutcome.account_id == row.account_id)
                           .order_by(TrustOutcome.occurred_at, TrustOutcome.id)):
        before = score
        score, streak, item.bonus = step(score, streak, item.role, item.decision)
        item.points = round(score - before, 2)
    balance.score, balance.streak = score, streak
    reason = {"success": "Successful donation" if row.role == "restaurant" else "Completed distribution",
              "neutral": "Excused or reversed", "pending": "Under review"}.get(decision, decision.replace("_", " "))
    if row.bonus:
        reason += f" (streak milestone, bonus up to {row.bonus})"
    if old not in ("neutral", "pending"):
        reason = f"Correction of {old.replace('_', ' ')}: {reason} (including subsequent rewards)"
    elif round(score - previous, 2) != row.points:
        reason += " (including recalculated later rewards)"
    db.add(TrustChange(account_id=row.account_id, role=row.role, listing_id=row.listing_id,
                       assignment_id=row.assignment_id, previous=previous, delta=round(score - previous, 2),
                       score=score, streak=streak, reason=reason, reviewer=reviewer,
                       responsible=row.role if decision in PENALTIES[row.role] else "none"))
    db.flush()


def _duplicate(db, food):
    # Treat a second offer of the same batch as ambiguous, not as proven fraud.
    earlier = select(FoodListing.id).where(
        FoodListing.restaurant_id == food.restaurant_id, FoodListing.id != food.id,
        func.lower(func.trim(FoodListing.food_type)) == food.food_type.strip().lower(),
        FoodListing.quantity == food.quantity, FoodListing.unit == food.unit,
        FoodListing.prepared_at.between(food.prepared_at - timedelta(minutes=1),
                                        food.prepared_at + timedelta(minutes=1)))
    return db.scalar(select(TrustOutcome.id).where(TrustOutcome.listing_id.in_(earlier),
                     TrustOutcome.role == "restaurant", TrustOutcome.eligible.is_(True)).limit(1)) is not None


def process_event(db: Session, event):
    kind, data = event.type, event.payload
    if kind not in EVENTS or (kind == "food.distributed" and data["remaining"]):
        return
    db.flush()
    food = db.get(FoodListing, event.subject_id)
    if kind == "listing.created":
        # A listing may be reported as fraudulent before anybody accepts.
        if not db.scalar(select(TrustOutcome.id).where(TrustOutcome.listing_id == food.id).limit(1)):
            db.add(TrustOutcome(account_id=food.restaurant_id, role="restaurant", listing_id=food.id,
                                stage=kind, occurred_at=event.created_at))
        return
    if kind in ("pickup.released", "pickup.reassigned"):
        aid, ngo = data["assignment_id"], data.get("ngo_id", event.actor_id)
        accepted, distance = datetime.fromisoformat(data["accepted_at"]), data["distance_km"]
    else:
        assignment = db.scalar(select(Assignment).where(Assignment.listing_id == food.id))
        if not assignment:
            return
        aid, ngo = assignment.id, assignment.agent_id
        accepted, distance = assignment.accepted_at, assignment.distance_km
    rows = {r.role: r for r in db.scalars(select(TrustOutcome).where(
        TrustOutcome.assignment_id == aid).order_by(TrustOutcome.account_id).with_for_update())}
    if not rows:
        # A stored legacy pickup was already credited by the opening Beta estimate.
        if kind == "food.distributed" or data.get("from_storage"):
            return
        target = accepted + timedelta(minutes=travel_minutes(distance * ROAD_FACTOR) + STOP_MINUTES)
        for role, account in (("restaurant", food.restaurant_id), ("ngo", ngo)):
            row = None
            if role == "restaurant":
                row = db.scalar(select(TrustOutcome).where(TrustOutcome.listing_id == food.id,
                                TrustOutcome.assignment_id.is_(None)).with_for_update())
            if row is None:
                row = TrustOutcome(account_id=account, role=role, listing_id=food.id)
                db.add(row)
            else:
                row.revision += 1
                row.stage = "accepted"
            row.assignment_id, row.accepted_at = aid, accepted
            row.deadline = min(target, food.expires_at)
            rows[role] = row
        db.flush()
    rest, agent = rows["restaurant"], rows["ngo"]
    if kind == "listing.accepted" or agent.stage == kind:
        return
    if agent.stage not in ("accepted", "pickup.collected"):
        return  # A terminal assignment cannot be credited again.
    if agent.stage == "pickup.collected" and not kind.startswith("food."):
        return
    tickets = list(db.scalars(select(HelpTicket).where(HelpTicket.listing_id == food.id,
                                                       HelpTicket.created_at >= accepted)))
    evidence = data.get("reason") or data.get("action") or ""
    if kind == "pickup.expired":
        evidence = f"Uncollected at expiry {food.expires_at.isoformat()}"
    check = db.scalar(select(Inspection).where(Inspection.listing_id == food.id))
    if check:
        evidence += f" | {check.observed_condition}, {check.actual_quantity:g}/{check.listed_quantity:g} {food.unit}. {check.notes or ''}"
    if tickets:
        evidence += " | Help: " + "; ".join(t.issue for t in tickets)

    # Existing on-duty location records can refute a no-show. Missing GPS is not a late arrival.
    arrival = None
    if kind in ("pickup.collected", "pickup.expired", "pickup.released"):
        pings = db.scalars(select(LocationPing).where(LocationPing.listing_id == food.id,
                           LocationPing.agent_id == ngo, LocationPing.created_at >= accepted)
                           .order_by(LocationPing.created_at))
        arrival = next((p.created_at for p in pings if haversine_km(
            p.latitude, p.longitude, food.latitude, food.longitude) <= 0.1), None)
        if arrival:
            evidence += f" | Near pickup at {arrival.isoformat()}"

    def record(row, decision, eligible=False):
        row.stage, row.eligible, row.evidence = kind, eligible, evidence
        if row.reviewer and row.decision in ("fraud", "pending", "misleading_listing", "wrong_diet"):
            row.revision += 1
            return
        row.occurred_at = event.created_at
        _apply(db, row, decision)

    if kind == "pickup.collected":
        _lock(db, rest.account_id)
        duplicate = agent.duplicate = rest.duplicate = _duplicate(db, food)
        if rest.decision in ("fraud", "pending", "misleading_listing", "wrong_diet"):
            agent.duplicate = True
            evidence += " | Listing previously flagged"
        if duplicate:
            evidence += " | Possible duplicate batch"
        if check.notes:
            evidence += " | Inspect collection notes"
        agent.late_minutes = max(0, ((arrival or check.created_at) - agent.deadline).total_seconds() / 60)
        rest.late_minutes = agent.late_minutes
        # A modelled ETA is evidence for review, never proof of who delayed collection.
        hold = duplicate or tickets or late_code(agent.late_minutes) or check.notes
        record(rest, "pending" if hold or check.outcome != "full" else "success", True)
        agent.evidence = evidence
        agent.stage = kind
        agent.revision += 1
    elif kind in ("food.delivered", "food.distributed"):
        hold = tickets or late_code(agent.late_minutes) or agent.duplicate
        if agent.duplicate:
            evidence += " | Possible duplicate batch"
        evidence += f" | Recipient: {data.get('recipient', '')}"
        record(agent, "pending" if hold else "success", True)
    elif kind == "food.disposed":
        record(agent, "pending")
        if rest.stage == "accepted":  # legacy collection already included in the baseline
            rest.stage = kind
        rest.evidence = evidence
        rest.revision += 1
    elif kind == "pickup.rejected":
        record(rest, "pending")
        record(agent, "neutral")
    elif kind == "pickup.expired":
        record(agent, "pending" if tickets or arrival else "no_show")
        record(rest, "pending" if tickets or arrival else "neutral")
    elif kind in ("pickup.released", "pickup.reassigned"):
        record(agent, "pending" if tickets or evidence else "pickup_cancelled")
        record(rest, "pending" if tickets or evidence else "neutral")


def options(row):
    choices = ["neutral", "pending"]
    if row.eligible:
        choices.append("success")
    if row.stage in ("listing.created", "accepted"):
        return choices + ["fraud", "misleading_listing", "wrong_diet"] if row.role == "restaurant" else []
    if row.role == "restaurant":
        choices.extend(code for code in PENALTIES["restaurant"]
                       if row.stage in ("pickup.expired", "pickup.reassigned", "pickup.released")
                       or code not in ("restaurant_cancelled", "unavailable", "closed"))
    elif row.stage == "pickup.expired":
        choices.append("no_show")
    elif row.stage in ("pickup.released", "pickup.reassigned"):
        choices.append("pickup_cancelled")
    elif row.stage == "pickup.rejected":
        choices.append("false_complaint")
    elif row.stage != "pickup.collected":
        choices.extend(["mishandling", "false_complaint"])
        if row.stage == "food.disposed":
            choices.append("negligent_expiry")
        else:
            choices.append("false_delivery")
        late = late_code(row.late_minutes)
        if late:
            choices.append(late)
    else:
        return []
    return choices


def review(db, outcome_id, revision, decision, explanation, reviewer):
    actor = db.get(Account, reviewer)
    if actor is None or actor.role != "host":
        raise HTTPException(403, "A host must confirm this decision.")
    if len(explanation.strip()) < 3:
        raise HTTPException(422, "Describe the evidence or reason for correction.")
    # Match the pickup event lock order for decisions involving both participants.
    assignment_id = db.scalar(select(TrustOutcome.assignment_id).where(TrustOutcome.id == outcome_id))
    if assignment_id:
        db.execute(select(TrustOutcome.id).where(TrustOutcome.assignment_id == assignment_id)
                   .order_by(TrustOutcome.account_id).with_for_update()).all()
    # Compare-and-set also serializes competing reviews on SQLite.
    result = db.execute(update(TrustOutcome).where(TrustOutcome.id == outcome_id,
                        TrustOutcome.revision == revision).values(reviewer=reviewer))
    if result.rowcount != 1:
        raise HTTPException(409, "The decision changed. Refresh and review it again.")
    row = db.get(TrustOutcome, outcome_id)
    if decision not in options(row):
        raise HTTPException(422, "That outcome is not available for this transaction.")
    if decision == row.decision:
        raise HTTPException(409, "This decision is already recorded.")
    # A confirmed restaurant-side obstacle refutes an automatic no-show or
    # cancellation. Avoid silently overriding a separate, explicit host decision.
    row.excused_decision = None
    if row.role == "restaurant" and assignment_id:
        other = db.scalar(select(TrustOutcome).where(TrustOutcome.assignment_id == assignment_id,
                          TrustOutcome.role == "ngo"))
        if other and other.stage in ("pickup.expired", "pickup.released", "pickup.reassigned"):
            obstacle = decision in {"unavailable", "closed", "restaurant_cancelled", "preparation_delay"}
            if obstacle and not other.reviewer and other.decision in ("no_show", "pickup_cancelled", "pending"):
                other.excused_decision = other.decision
                _apply(db, other, "neutral", reviewer, "Restaurant-side obstacle confirmed")
            elif not obstacle and other.excused_decision:
                prior = other.excused_decision
                if decision != "pending":
                    other.excused_decision = None
                _apply(db, other, "pending" if decision == "pending" else prior)
    _apply(db, row, decision, reviewer, explanation.strip())
    db.add(TrustReview(outcome_id=row.id, reviewer=reviewer, decision=decision,
                       explanation=explanation.strip()))
    db.commit()
    return summary(db, row.account_id)


def history(db, account_id, host=False):
    changes = [dict(previous=c.previous, delta=c.delta, score=c.score, reason=c.reason,
                    listing_id=c.listing_id, assignment_id=c.assignment_id, streak=c.streak,
                    responsible=c.responsible, created_at=c.created_at, source="host" if c.reviewer else "automatic")
               for c in db.scalars(select(TrustChange).where(TrustChange.account_id == account_id)
                                   .order_by(TrustChange.id.desc()))]
    pending = db.scalar(select(func.count()).select_from(TrustOutcome).where(
        TrustOutcome.account_id == account_id, TrustOutcome.decision == "pending"))
    result = {"history": changes, "pending": pending}
    if host:
        cases = []
        for row, food in db.execute(select(TrustOutcome, FoodListing).join(
                FoodListing, FoodListing.id == TrustOutcome.listing_id).where(
                TrustOutcome.account_id == account_id).order_by(TrustOutcome.occurred_at.desc())):
            choices = options(row)
            if choices:
                cases.append(dict(id=row.id, revision=row.revision, listing_id=row.listing_id,
                                  assignment_id=row.assignment_id, food=food.food_type, stage=row.stage,
                                  decision=row.decision, evidence=row.evidence, explanation=row.explanation,
                                  accepted_at=row.accepted_at, target=row.deadline, occurred_at=row.occurred_at,
                                  late_minutes=round(row.late_minutes, 2),
                                  choices={key: PENALTIES[row.role].get(key, 0) for key in choices}))
        result["cases"] = sorted(cases, key=lambda c: c["decision"] != "pending")
    return result
