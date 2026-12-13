"""Deterministic SQL-grounded AI Assistant service for LifeIQ."""

from datetime import date
from decimal import Decimal

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.models.tables import AppUsageLog, InventoryWarranty, SubscriptionEmi, Transaction


def answer_lifeiq_question(db: Session, question: str) -> tuple[str, list[str]]:
    """Query live PostgreSQL tables to answer user questions with exact numbers."""
    q = question.lower().strip()

    total_debit = Decimal(
        db.scalar(
            select(func.coalesce(func.sum(Transaction.amount), 0)).where(
                Transaction.txn_type == "DEBIT",
                Transaction.order_status.is_distinct_from("CANCELLED"),
            )
        )
        or 0
    )
    total_credit = Decimal(
        db.scalar(select(func.coalesce(func.sum(Transaction.amount), 0)).where(Transaction.txn_type == "CREDIT")) or 0
    )
    txn_count = int(db.scalar(select(func.count(Transaction.id))) or 0)

    if any(word in q for word in ("food", "swiggy", "zomato", "spike", "eat", "delivery")):
        food_total = Decimal(
            db.scalar(
                select(func.coalesce(func.sum(Transaction.amount), 0)).where(
                    Transaction.txn_type == "DEBIT",
                    Transaction.category == "Food Delivery",
                    Transaction.order_status.is_distinct_from("CANCELLED"),
                )
            )
            or 0
        )
        food_orders = db.scalars(
            select(Transaction)
            .where(Transaction.category == "Food Delivery", Transaction.txn_type == "DEBIT")
            .order_by(desc(Transaction.txn_time))
            .limit(5)
        ).all()
        if not food_orders:
            return "No food delivery orders recorded yet. Sync your phone or load sample data to analyze food spending.", []
        share = round((food_total / total_debit) * 100, 1) if total_debit > 0 else 0
        highlights = [f"{o.merchant_clean}: ₹{o.amount:,.0f} on {o.txn_time.strftime('%d %b')}" for o in food_orders[:3]]
        return (
            f"You spent ₹{food_total:,.0f} on Food Delivery across {len(food_orders)} recent orders "
            f"({share}% of your ₹{total_debit:,.0f} total spend).",
            highlights,
        )

    if any(word in q for word in ("screen", "app", "youtube", "instagram", "whatsapp", "time", "usage")):
        total_sec = int(db.scalar(select(func.coalesce(func.sum(AppUsageLog.duration_seconds), 0))) or 0)
        top_apps = db.execute(
            select(AppUsageLog.app_label, func.sum(AppUsageLog.duration_seconds).label("sec"))
            .group_by(AppUsageLog.app_label)
            .order_by(desc("sec"))
            .limit(4)
        ).all()
        if not top_apps:
            return "No screen-time logs synced yet. Enable UsageStats on the Android app and tap Sync Now.", []
        hrs, mins = total_sec // 3600, (total_sec % 3600) // 60
        highlights = [f"{label}: {int(sec) // 3600}h {(int(sec) % 3600) // 60}m" for label, sec in top_apps]
        return (
            f"Total tracked screen time is {hrs}h {mins}m. Your highest usage app is {top_apps[0][0]}.",
            highlights,
        )

    if any(word in q for word in ("emi", "bill", "subscription", "due", "recurring")):
        subs = db.scalars(
            select(SubscriptionEmi)
            .where(SubscriptionEmi.status == "ACTIVE")
            .order_by(SubscriptionEmi.next_due_date.asc())
        ).all()
        if not subs:
            return "No active subscriptions or EMIs tracked yet.", []
        monthly_total = sum(Decimal(s.amount) for s in subs)
        highlights = [
            f"{s.title}: ₹{s.amount:,.0f} ({s.billing_cycle})"
            + (f" — due {s.next_due_date.strftime('%d %b')}" if s.next_due_date else "")
            for s in subs[:4]
        ]
        return (
            f"You have {len(subs)} active subscriptions & EMIs totaling ₹{monthly_total:,.0f} per cycle.",
            highlights,
        )

    if any(word in q for word in ("warranty", "inventory", "expire", "laptop", "device")):
        items = db.scalars(select(InventoryWarranty).order_by(InventoryWarranty.warranty_expiry.asc())).all()
        if not items:
            return "Your Inventory & Warranty vault is currently empty.", []
        today = date.today()
        highlights = [
            f"{i.item_name}: "
            + (
                f"expires in {(i.warranty_expiry - today).days} days ({i.warranty_expiry})"
                if i.warranty_expiry
                else "no expiry date set"
            )
            for i in items[:4]
        ]
        return f"You are tracking {len(items)} household items and warranties.", highlights

    top_cat = db.execute(
        select(Transaction.category, func.sum(Transaction.amount).label("total"))
        .where(Transaction.txn_type == "DEBIT", Transaction.order_status.is_distinct_from("CANCELLED"))
        .group_by(Transaction.category)
        .order_by(desc("total"))
        .limit(3)
    ).all()
    highlights = [f"{cat}: ₹{Decimal(val):,.0f}" for cat, val in top_cat]
    return (
        f"Across {txn_count} consolidated records, your total spend is ₹{total_debit:,.0f} and total credits are ₹{total_credit:,.0f}.",
        highlights,
    )
