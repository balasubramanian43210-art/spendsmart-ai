"""Rule-based monthly expense analyzer for SpendSmart AI.

Provides a clean, offline-ready starting point that can later be extended
with an LLM-powered recommendation engine.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any, Optional

# Targeted saving suggestions keyed by lowercase category keywords.
CATEGORY_TIPS: dict[str, str] = {
    "food": "Try meal planning or cooking a few extra dinners at home to trim food costs.",
    "dining": "Limiting restaurant and takeout orders by even 1-2 times a week adds up fast.",
    "entertainment": "Review active streaming and leisure subscriptions for unused services.",
    "subscriptions": "Audit recurring subscriptions and cancel any you have not used this month.",
    "shopping": "Use a 24-hour cooling-off rule before making non-essential purchases.",
    "transport": "Bundle errands, carpool, or use transit passes to lower commuting costs.",
    "travel": "Book transit and stays in advance to avoid last-minute price spikes.",
    "utilities": "Check standby power usage and adjust thermostat schedules to lower bills.",
}


def _match_category_tip(category: str) -> Optional[str]:
    """Return a category-specific saving tip if a known keyword matches."""
    normalized = category.lower()
    for keyword, tip in CATEGORY_TIPS.items():
        if keyword in normalized:
            return tip
    return None


def analyze_monthly_expenses(
    transactions: Iterable[Mapping[str, Any]],
    monthly_budget: Optional[float] = None,
) -> dict[str, Any]:
    """Analyze a month's transactions and return totals plus actionable saving tips.

    Args:
        transactions: Iterable of dict-like rows (e.g., dicts or sqlite3.Row)
            containing at least ``category`` and ``amount``. ``type`` defaults
            to ``"expense"`` if omitted and may be ``"income"`` or ``"expense"``.
        monthly_budget: Optional monthly expense target for budget alerts.

    Returns:
        A summary dictionary with income, expenses, net savings, savings rate,
        sorted category totals, top expense category, and saving tips.
    """
    total_income = 0.0
    total_expenses = 0.0
    expenses_by_category: dict[str, float] = defaultdict(float)

    for tx in transactions:
        tx_type = str(tx["type"]).lower() if "type" in tx.keys() else "expense"
        amount = float(tx["amount"])
        category = str(tx["category"]).strip() or "Uncategorized"

        if tx_type == "income":
            total_income += amount
        else:
            total_expenses += amount
            expenses_by_category[category] += amount

    total_income = round(total_income, 2)
    total_expenses = round(total_expenses, 2)
    net_savings = round(total_income - total_expenses, 2)
    savings_rate = (
        round((net_savings / total_income) * 100, 1) if total_income > 0 else None
    )

    sorted_categories = dict(
        sorted(
            ((cat, round(amt, 2)) for cat, amt in expenses_by_category.items()),
            key=lambda item: item[1],
            reverse=True,
        )
    )
    top_category = next(iter(sorted_categories), None)

    tips: list[str] = []

    if total_expenses == 0:
        tips.append(
            "No expenses recorded for this month yet. Add transactions to get personalized saving tips."
        )
    else:
        # Cash flow and budget checks.
        if total_income > 0 and total_expenses > total_income:
            overspend = round(total_expenses - total_income, 2)
            tips.append(
                f"Your expenses exceed your income by {overspend:.2f} this month. Focus on pausing non-essential spending."
            )
        elif savings_rate is not None and savings_rate < 20:
            tips.append(
                f"Your current savings rate is {savings_rate:.1f}%. Aiming for 20% or higher builds a stronger cushion."
            )
        elif savings_rate is not None and savings_rate >= 20:
            tips.append(
                f"Great work—you are saving {savings_rate:.1f}% of your income this month."
            )

        if monthly_budget is not None and monthly_budget > 0:
            if total_expenses > monthly_budget:
                over_budget = round(total_expenses - monthly_budget, 2)
                tips.append(
                    f"You are over your monthly budget by {over_budget:.2f}. Review your top categories below."
                )
            elif total_expenses >= monthly_budget * 0.85:
                tips.append(
                    "You have used at least 85% of your monthly budget. Slow down discretionary spending for the rest of the month."
                )

        # Concentration check on the top spending category.
        if top_category is not None:
            top_amount = sorted_categories[top_category]
            top_share = (top_amount / total_expenses) * 100
            if top_share >= 35:
                tips.append(
                    f"'{top_category}' accounts for {top_share:.1f}% of your spending ({top_amount:.2f}). Small cuts here will have the biggest impact."
                )

            category_tip = _match_category_tip(top_category)
            if category_tip:
                tips.append(category_tip)

        # Add a tip for the second-largest category if we still have few tips.
        if len(sorted_categories) > 1 and len(tips) < 4:
            second_category = list(sorted_categories.keys())[1]
            second_tip = _match_category_tip(second_category)
            if second_tip and second_tip not in tips:
                tips.append(second_tip)

        if not tips:
            tips.append(
                "Your spending looks balanced so far. Keep logging transactions to track trends over time."
            )

    return {
        "total_income": total_income,
        "total_expenses": total_expenses,
        "net_savings": net_savings,
        "savings_rate": savings_rate,
        "top_category": top_category,
        "category_totals": sorted_categories,
        "tips": tips,
    }
