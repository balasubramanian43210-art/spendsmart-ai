"""Rule-based financial analyzer and insights engine for SpendSmart AI.

Zero heavy ML dependencies — pure Python stdlib for fast startup and low RAM
usage on Render free tier.
"""

import calendar
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import date, timedelta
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
    "bills": "Compare broadband/mobile plans and audit standby power usage to lower monthly bills.",
    "utilities": "Check standby power usage and adjust AC/geyser schedules to lower bills.",
    "healthcare": "Keep routine checkups preventive and compare generic medicine prices at pharmacies.",
    "education": "Look for student discounts, bundles, or library copies before purchasing courses/books.",
}

# Built-in keyword -> (category, tx_type) mappings matching SpendSmart categories.
DEFAULT_KEYWORD_RULES: list[tuple[str, str, str]] = [
    # Income keywords
    ("salary", "Salary", "income"),
    ("payroll", "Salary", "income"),
    ("neft sal", "Salary", "income"),
    ("stipend", "Salary", "income"),
    ("allowance", "Allowance", "income"),
    ("pocket money", "Allowance", "income"),
    ("freelance", "Freelance", "income"),
    ("upwork", "Freelance", "income"),
    ("fiverr", "Freelance", "income"),
    ("consulting", "Freelance", "income"),
    ("scholarship", "Scholarship", "income"),
    ("dividend", "Investment", "income"),
    ("mutual fund redemption", "Investment", "income"),
    ("interest credit", "Investment", "income"),
    ("zerodha", "Investment", "income"),
    ("groww", "Investment", "income"),
    ("cashback", "Gift", "income"),
    ("refund", "Other", "income"),
    ("gift", "Gift", "income"),
    # Food & Dining
    ("swiggy", "Food", "expense"),
    ("zomato", "Food", "expense"),
    ("blinkit", "Food", "expense"),
    ("zepto", "Food", "expense"),
    ("instamart", "Food", "expense"),
    ("bigbasket", "Food", "expense"),
    ("dmart", "Food", "expense"),
    ("starbucks", "Food", "expense"),
    ("dominos", "Food", "expense"),
    ("mcdonald", "Food", "expense"),
    ("kfc", "Food", "expense"),
    ("cafe", "Food", "expense"),
    ("coffee", "Food", "expense"),
    ("restaurant", "Food", "expense"),
    ("bakery", "Food", "expense"),
    ("grocery", "Food", "expense"),
    ("groceries", "Food", "expense"),
    ("supermarket", "Food", "expense"),
    ("canteen", "Food", "expense"),
    ("dining", "Food", "expense"),
    # Travel & Commute
    ("uber", "Travel", "expense"),
    ("ola", "Travel", "expense"),
    ("rapido", "Travel", "expense"),
    ("metro", "Travel", "expense"),
    ("irctc", "Travel", "expense"),
    ("redbus", "Travel", "expense"),
    ("indigo", "Travel", "expense"),
    ("makemytrip", "Travel", "expense"),
    ("petrol", "Travel", "expense"),
    ("diesel", "Travel", "expense"),
    ("fuel", "Travel", "expense"),
    ("hpcl", "Travel", "expense"),
    ("bpcl", "Travel", "expense"),
    ("iocl", "Travel", "expense"),
    ("shell", "Travel", "expense"),
    ("fastag", "Travel", "expense"),
    ("parking", "Travel", "expense"),
    ("flight", "Travel", "expense"),
    ("cab", "Travel", "expense"),
    ("train", "Travel", "expense"),
    # Shopping
    ("amazon", "Shopping", "expense"),
    ("flipkart", "Shopping", "expense"),
    ("myntra", "Shopping", "expense"),
    ("ajio", "Shopping", "expense"),
    ("nykaa", "Shopping", "expense"),
    ("meesho", "Shopping", "expense"),
    ("decathlon", "Shopping", "expense"),
    ("croma", "Shopping", "expense"),
    ("reliance digital", "Shopping", "expense"),
    ("zudio", "Shopping", "expense"),
    ("westside", "Shopping", "expense"),
    ("ikea", "Shopping", "expense"),
    ("apple store", "Shopping", "expense"),
    ("shopping", "Shopping", "expense"),
    # Education
    ("coursera", "Education", "expense"),
    ("udemy", "Education", "expense"),
    ("tuition", "Education", "expense"),
    ("college", "Education", "expense"),
    ("university", "Education", "expense"),
    ("school fee", "Education", "expense"),
    ("exam fee", "Education", "expense"),
    ("stationery", "Education", "expense"),
    ("textbook", "Education", "expense"),
    ("books", "Education", "expense"),
    ("kindle", "Education", "expense"),
    # Entertainment & Subscriptions
    ("netflix", "Entertainment", "expense"),
    ("spotify", "Entertainment", "expense"),
    ("hotstar", "Entertainment", "expense"),
    ("prime video", "Entertainment", "expense"),
    ("youtube premium", "Entertainment", "expense"),
    ("bookmyshow", "Entertainment", "expense"),
    ("pvr", "Entertainment", "expense"),
    ("inox", "Entertainment", "expense"),
    ("steam", "Entertainment", "expense"),
    ("playstation", "Entertainment", "expense"),
    ("movie", "Entertainment", "expense"),
    ("cinema", "Entertainment", "expense"),
    ("concert", "Entertainment", "expense"),
    ("subscription", "Entertainment", "expense"),
    # Bills & Utilities
    ("rent", "Bills", "expense"),
    ("electricity", "Bills", "expense"),
    ("bescom", "Bills", "expense"),
    ("tangedco", "Bills", "expense"),
    ("mseb", "Bills", "expense"),
    ("airtel", "Bills", "expense"),
    ("jio", "Bills", "expense"),
    ("vodafone", "Bills", "expense"),
    ("vi postpaid", "Bills", "expense"),
    ("broadband", "Bills", "expense"),
    ("wifi", "Bills", "expense"),
    ("water bill", "Bills", "expense"),
    ("gas bill", "Bills", "expense"),
    ("lpg", "Bills", "expense"),
    ("indane", "Bills", "expense"),
    ("emi", "Bills", "expense"),
    ("insurance", "Bills", "expense"),
    ("lic", "Bills", "expense"),
    ("maintenance", "Bills", "expense"),
    ("recharge", "Bills", "expense"),
    ("utility", "Bills", "expense"),
    ("utilities", "Bills", "expense"),
    ("icloud", "Bills", "expense"),
    ("google one", "Bills", "expense"),
    # Healthcare
    ("apollo", "Healthcare", "expense"),
    ("medplus", "Healthcare", "expense"),
    ("pharmeasy", "Healthcare", "expense"),
    ("1mg", "Healthcare", "expense"),
    ("pharmacy", "Healthcare", "expense"),
    ("practo", "Healthcare", "expense"),
    ("hospital", "Healthcare", "expense"),
    ("clinic", "Healthcare", "expense"),
    ("doctor", "Healthcare", "expense"),
    ("dental", "Healthcare", "expense"),
    ("diagnostic", "Healthcare", "expense"),
    ("medical", "Healthcare", "expense"),
    ("health", "Healthcare", "expense"),
    ("gym", "Healthcare", "expense"),
]

_NOISE_PREFIX_RE = re.compile(
    r"^(?:upi|imps|neft|rtgs|pos|atm|ecs|nach|ach|card|debit|credit|txn|pay|bill)\s*[-/:]*\s*",
    re.IGNORECASE,
)
_REF_TOKEN_RE = re.compile(r"\b[0-9a-f]{8,}\b|\b\d{4,}\b", re.IGNORECASE)
_BANK_SUFFIX_RE = re.compile(
    r"\b(?:india|pvt|ltd|private|limited|upi|paytm|gpay|phonepe|okicici|okhdfcbank|oksbi|okaxis|ybl|ibl|axl)\b",
    re.IGNORECASE,
)
_NON_ALNUM_RE = re.compile(r"[^a-zA-Z0-9&\s]+")
_MULTISPACE_RE = re.compile(r"\s+")


def _row_get(row: Mapping[str, Any], key: str, default: Any = None) -> Any:
    """Safely read a key from either dict or sqlite3.Row."""
    try:
        keys = row.keys()
    except AttributeError:
        return default
    if key in keys:
        return row[key]
    return default


def normalize_merchant_name(description: str) -> str:
    """Extract a clean, human-readable merchant/payee label from bank narration."""
    raw = str(description or "").strip()
    if not raw:
        return "Unspecified"

    text = raw
    # Handle slash-delimited Indian UPI narrations such as "UPI/SWIGGY/12345/order".
    if "/" in text:
        parts = [p.strip() for p in text.split("/") if p.strip()]
        filtered = [
            p
            for p in parts
            if p.upper()
            not in {
                "UPI",
                "IMPS",
                "NEFT",
                "RTGS",
                "CR",
                "DR",
                "P2M",
                "P2A",
                "POS",
                "ECOM",
                "BIL",
                "MB",
                "IB",
            }
            and not re.fullmatch(r"\d+", p)
            and "@" not in p
        ]
        if filtered:
            text = filtered[0]

    # Strip repeated banking prefixes and trailing ref numbers.
    for _ in range(2):
        text = _NOISE_PREFIX_RE.sub("", text).strip()

    text = text.split("@")[0]
    text = _NON_ALNUM_RE.sub(" ", text)
    text = _REF_TOKEN_RE.sub(" ", text)
    text = _BANK_SUFFIX_RE.sub(" ", text)
    text = _MULTISPACE_RE.sub(" ", text).strip(" -_/")

    if not text:
        fallback = _MULTISPACE_RE.sub(" ", _NON_ALNUM_RE.sub(" ", raw)).strip()
        text = fallback[:28] if fallback else "Unspecified"

    # Limit display length and apply neat title casing if all-caps/all-lower.
    if text.isupper() or text.islower():
        text = text.title()
    return text[:40].strip()


def normalize_description_key(description: str) -> str:
    """Normalize a description for duplicate checks and recurring grouping."""
    cleaned = _NON_ALNUM_RE.sub(" ", str(description or "").lower())
    return _MULTISPACE_RE.sub(" ", cleaned).strip()


def _match_category_tip(category: str) -> Optional[str]:
    """Return a category-specific saving tip if a known keyword matches."""
    normalized = category.lower()
    for keyword, tip in CATEGORY_TIPS.items():
        if keyword in normalized:
            return tip
    return None


def categorize_description(
    description: str,
    tx_type: str = "expense",
    custom_rules: Optional[Iterable[Mapping[str, Any]]] = None,
) -> tuple[str, Optional[str]]:
    """Auto-categorize a narration using custom rules first, then built-in keywords.

    Returns:
        ``(category, matched_rule_label)`` where ``matched_rule_label`` is None
        when falling back to ``"Other"``.
    """
    haystack = str(description or "").lower().strip()
    norm_type = "income" if str(tx_type).lower() == "income" else "expense"

    if not haystack:
        return "Other", None

    # 1) User custom rules (longest keyword wins for best specificity).
    if custom_rules:
        sorted_custom = sorted(
            custom_rules,
            key=lambda r: len(str(_row_get(r, "keyword", "")).strip()),
            reverse=True,
        )
        for rule in sorted_custom:
            keyword = str(_row_get(rule, "keyword", "")).strip().lower()
            rule_type = str(_row_get(rule, "tx_type", "expense")).strip().lower()
            category = str(_row_get(rule, "category", "Other")).strip() or "Other"
            if not keyword:
                continue
            if keyword in haystack and rule_type == norm_type:
                return category, f"Rule: {keyword}"

        # Allow a custom keyword to match even if bank statement didn't specify type reliably.
        for rule in sorted_custom:
            keyword = str(_row_get(rule, "keyword", "")).strip().lower()
            category = str(_row_get(rule, "category", "Other")).strip() or "Other"
            if keyword and keyword in haystack:
                return category, f"Rule: {keyword}"

    # 2) Built-in keyword rules matching the transaction type (longest match wins).
    type_rules = [r for r in DEFAULT_KEYWORD_RULES if r[2] == norm_type]
    for keyword, category, _ in sorted(type_rules, key=lambda r: len(r[0]), reverse=True):
        if keyword in haystack:
            return category, f"Built-in: {keyword}"

    return "Other", None


def analyze_monthly_expenses(
    transactions: Iterable[Mapping[str, Any]],
    monthly_budget: Optional[float] = None,
    currency_symbol: str = "₹",
) -> dict[str, Any]:
    """Analyze a month's transactions and return totals plus actionable saving tips."""
    total_income = 0.0
    total_expenses = 0.0
    expenses_by_category: dict[str, float] = defaultdict(float)

    for tx in transactions:
        tx_type = str(_row_get(tx, "type", "expense")).lower()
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
            "No expenses recorded for this month yet. Add or import transactions to get personalized saving tips."
        )
    else:
        if total_income > 0 and total_expenses > total_income:
            overspend = round(total_expenses - total_income, 2)
            tips.append(
                f"Your expenses exceed your income by {currency_symbol}{overspend:,.2f} this month. Focus on pausing non-essential spending."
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
                    f"You are over your monthly budget by {currency_symbol}{over_budget:,.2f}. Review your top categories below."
                )
            elif total_expenses >= monthly_budget * 0.85:
                tips.append(
                    "You have used at least 85% of your monthly budget. Slow down discretionary spending for the rest of the month."
                )

        if top_category is not None:
            top_amount = sorted_categories[top_category]
            top_share = (top_amount / total_expenses) * 100
            if top_share >= 35:
                tips.append(
                    f"'{top_category}' accounts for {top_share:.1f}% of your spending ({currency_symbol}{top_amount:,.2f}). Small cuts here will have the biggest impact."
                )

            category_tip = _match_category_tip(top_category)
            if category_tip:
                tips.append(category_tip)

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


def detect_recurring_bills(
    transactions: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Identify repeated monthly debits and estimate total monthly recurring spend.

    Groups expense rows by normalized merchant key. A group qualifies as a
    recurring bill when it appears in at least 2 distinct calendar months with
    reasonably consistent amounts (within ±25% of its average or <= ₹150 drift).
    """
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for tx in transactions:
        tx_type = str(_row_get(tx, "type", "expense")).lower()
        if tx_type != "expense":
            continue
        raw_desc = str(_row_get(tx, "description", "")).strip()
        if not raw_desc:
            continue
        merchant = normalize_merchant_name(raw_desc)
        key = normalize_description_key(merchant)
        if not key or key == "unspecified":
            continue
        raw_date = str(_row_get(tx, "date", ""))[:10]
        if len(raw_date) != 10:
            continue
        groups[key].append(
            {
                "merchant": merchant,
                "category": str(_row_get(tx, "category", "Bills")),
                "amount": float(tx["amount"]),
                "date": raw_date,
                "month": raw_date[:7],
            }
        )

    items: list[dict[str, Any]] = []
    for key, entries in groups.items():
        distinct_months = sorted({e["month"] for e in entries})
        if len(distinct_months) < 2:
            continue

        # Take the most recent debit per month to avoid double-counting.
        per_month: dict[str, dict[str, Any]] = {}
        for entry in sorted(entries, key=lambda e: e["date"]):
            per_month[entry["month"]] = entry

        monthly_entries = list(per_month.values())
        amounts = [e["amount"] for e in monthly_entries]
        avg_amount = sum(amounts) / len(amounts)
        if avg_amount <= 0:
            continue

        # Allow small price changes (e.g. electricity/mobile bill swings).
        max_dev = max(abs(a - avg_amount) for a in amounts)
        if max_dev > max(avg_amount * 0.25, 150.0):
            continue

        latest = max(monthly_entries, key=lambda e: e["date"])
        try:
            last_dt = date.fromisoformat(latest["date"])
            # Advance roughly one month safely.
            next_year = last_dt.year + (1 if last_dt.month == 12 else 0)
            next_month = 1 if last_dt.month == 12 else last_dt.month + 1
            last_day = calendar.monthrange(next_year, next_month)[1]
            next_due = date(next_year, next_month, min(last_dt.day, last_day)).isoformat()
        except ValueError:
            next_due = ""

        # Prefer Bills/Entertainment/Healthcare if present; else latest category.
        category = latest["category"]
        items.append(
            {
                "merchant": latest["merchant"],
                "category": category,
                "avg_amount": round(avg_amount, 2),
                "last_amount": round(latest["amount"], 2),
                "occurrences": len(monthly_entries),
                "months": distinct_months,
                "last_date": latest["date"],
                "next_due_est": next_due,
            }
        )

    items.sort(key=lambda item: item["avg_amount"], reverse=True)
    estimated_total = round(sum(item["avg_amount"] for item in items), 2)

    return {
        "items": items,
        "count": len(items),
        "estimated_monthly_total": estimated_total,
    }


def detect_spending_spikes(
    month_transactions: Iterable[Mapping[str, Any]],
    history_transactions: Optional[Iterable[Mapping[str, Any]]] = None,
) -> list[dict[str, Any]]:
    """Flag outlier expense transactions compared against category averages.

    Uses multi-month history when available so even a single big purchase in
    the current month can be flagged against prior spending habits.
    """
    month_expenses = [
        tx
        for tx in month_transactions
        if str(_row_get(tx, "type", "expense")).lower() == "expense"
    ]
    if not month_expenses:
        return []

    baseline_source = list(history_transactions) if history_transactions is not None else month_expenses
    cat_amounts: dict[str, list[float]] = defaultdict(list)
    for tx in baseline_source:
        if str(_row_get(tx, "type", "expense")).lower() != "expense":
            continue
        cat = str(_row_get(tx, "category", "Other")).strip() or "Other"
        cat_amounts[cat].append(float(tx["amount"]))

    spikes: list[dict[str, Any]] = []
    for tx in month_expenses:
        amount = float(tx["amount"])
        cat = str(_row_get(tx, "category", "Other")).strip() or "Other"
        all_vals = cat_amounts.get(cat, [])
        if len(all_vals) < 3:
            continue

        # Leave-one-out average avoids the spike inflating its own baseline.
        others = list(all_vals)
        try:
            others.remove(amount)
        except ValueError:
            pass
        if len(others) < 2:
            continue

        avg = sum(others) / len(others)
        if avg <= 0:
            continue

        ratio = amount / avg
        excess = amount - avg
        if ratio >= 1.8 and excess >= 400:
            severity = "high" if ratio >= 2.8 else "medium"
            spikes.append(
                {
                    "id": _row_get(tx, "id"),
                    "date": str(_row_get(tx, "date", "")),
                    "category": cat,
                    "description": str(_row_get(tx, "description", "")).strip() or cat,
                    "amount": round(amount, 2),
                    "category_avg": round(avg, 2),
                    "ratio": round(ratio, 1),
                    "excess": round(excess, 2),
                    "severity": severity,
                }
            )

    spikes.sort(key=lambda s: (s["ratio"], s["excess"]), reverse=True)
    return spikes[:6]


def extract_merchant_insights(
    month_transactions: Iterable[Mapping[str, Any]],
    limit: int = 8,
) -> dict[str, Any]:
    """Aggregate top payees/merchants by total spend and transaction count."""
    agg: dict[str, dict[str, Any]] = {}
    total_spend = 0.0

    for tx in month_transactions:
        if str(_row_get(tx, "type", "expense")).lower() != "expense":
            continue
        amount = float(tx["amount"])
        total_spend += amount
        raw_desc = str(_row_get(tx, "description", "")).strip()
        merchant = normalize_merchant_name(raw_desc) if raw_desc else str(_row_get(tx, "category", "Other"))
        key = merchant.lower()
        cat = str(_row_get(tx, "category", "Other")).strip() or "Other"

        if key not in agg:
            agg[key] = {
                "merchant": merchant,
                "category": cat,
                "total": 0.0,
                "count": 0,
            }
        agg[key]["total"] += amount
        agg[key]["count"] += 1

    merchants: list[dict[str, Any]] = []
    for entry in agg.values():
        total = round(entry["total"], 2)
        count = entry["count"]
        share = round((total / total_spend) * 100, 1) if total_spend > 0 else 0.0
        merchants.append(
            {
                "merchant": entry["merchant"],
                "category": entry["category"],
                "total": total,
                "count": count,
                "avg_ticket": round(total / count, 2) if count > 0 else 0.0,
                "share_pct": share,
            }
        )

    by_spend = sorted(merchants, key=lambda m: m["total"], reverse=True)[:limit]
    by_count = sorted(merchants, key=lambda m: (m["count"], m["total"]), reverse=True)[:limit]

    return {
        "by_spend": by_spend,
        "by_count": by_count,
        "total_merchants": len(merchants),
        "total_spend": round(total_spend, 2),
    }


def compute_financial_health_score(
    monthly_income: float,
    monthly_expense: float,
    monthly_budget: float,
    savings_rate: Optional[float],
    category_totals: Mapping[str, float],
    goals_progress_pct: Optional[float],
    spike_count: int,
    recurring_total: float,
) -> dict[str, Any]:
    """Compute a transparent, deterministic 0-100 Financial Health Score."""
    # 1. Savings rate (0-30 pts)
    if monthly_income > 0 and savings_rate is not None:
        if savings_rate >= 30:
            savings_pts = 30
        elif savings_rate >= 20:
            savings_pts = 24 + ((savings_rate - 20) / 10) * 6
        elif savings_rate >= 10:
            savings_pts = 16 + ((savings_rate - 10) / 10) * 8
        elif savings_rate >= 0:
            savings_pts = 6 + (savings_rate / 10) * 10
        else:
            savings_pts = max(0, 6 + savings_rate * 0.2)
        savings_note = f"{savings_rate:.1f}% savings rate"
    elif monthly_expense == 0:
        savings_pts = 15
        savings_note = "Add income/expenses to score"
    else:
        savings_pts = 8
        savings_note = "No income logged this month"

    # 2. Budget adherence (0-25 pts)
    if monthly_budget > 0:
        used_pct = (monthly_expense / monthly_budget) * 100
        if used_pct <= 80:
            budget_pts = 25
        elif used_pct <= 100:
            budget_pts = 15 + ((100 - used_pct) / 20) * 10
        else:
            budget_pts = max(0, 15 - (used_pct - 100) * 0.45)
        budget_note = f"{used_pct:.0f}% of budget used"
    else:
        budget_pts = 12
        budget_note = "Set a monthly budget for full credit"

    # 3. Spending balance / diversification (0-15 pts)
    if monthly_expense > 0 and category_totals:
        top_share = (max(category_totals.values()) / monthly_expense) * 100
        if top_share <= 35:
            balance_pts = 15
        elif top_share <= 55:
            balance_pts = 10 + ((55 - top_share) / 20) * 5
        elif top_share <= 75:
            balance_pts = 5 + ((75 - top_share) / 20) * 5
        else:
            balance_pts = 3
        balance_note = f"Top category is {top_share:.0f}% of spend"
    else:
        balance_pts = 10
        balance_note = "No category concentration yet"

    # 4. Savings goals progress (0-15 pts)
    if goals_progress_pct is not None:
        goals_pts = min(15.0, 5.0 + (goals_progress_pct / 100.0) * 10.0)
        goals_note = f"{goals_progress_pct:.0f}% avg goal progress"
    else:
        goals_pts = 6
        goals_note = "Create a savings goal to boost"

    # 5. Stability — spikes & recurring burden (0-15 pts)
    spike_penalty = min(9, spike_count * 3)
    rec_penalty = 0
    if monthly_income > 0 and recurring_total > 0:
        rec_share = (recurring_total / monthly_income) * 100
        if rec_share > 60:
            rec_penalty = 6
        elif rec_share > 40:
            rec_penalty = 3
    stability_pts = max(0, 15 - spike_penalty - rec_penalty)
    stability_note = (
        "No spikes detected" if spike_count == 0 else f"{spike_count} spending spike(s) flagged"
    )

    total_score = int(
        round(
            max(
                0,
                min(
                    100,
                    savings_pts + budget_pts + balance_pts + goals_pts + stability_pts,
                ),
            )
        )
    )

    if total_score >= 80:
        grade, label, color = "A", "Excellent", "income"
    elif total_score >= 65:
        grade, label, color = "B", "Healthy", "primary"
    elif total_score >= 45:
        grade, label, color = "C", "Fair", "warning"
    else:
        grade, label, color = "D", "Needs Attention", "expense"

    breakdown = [
        {"label": "Savings Rate", "score": round(savings_pts), "max": 30, "note": savings_note},
        {"label": "Budget Control", "score": round(budget_pts), "max": 25, "note": budget_note},
        {"label": "Diversification", "score": round(balance_pts), "max": 15, "note": balance_note},
        {"label": "Goals Progress", "score": round(goals_pts), "max": 15, "note": goals_note},
        {"label": "Spend Stability", "score": round(stability_pts), "max": 15, "note": stability_note},
    ]

    return {
        "score": total_score,
        "grade": grade,
        "label": label,
        "color": color,
        "breakdown": breakdown,
    }


def compute_safe_to_spend(
    selected_month: str,
    monthly_income: float,
    monthly_expense: float,
    monthly_budget: float,
    total_goal_monthly_need: float = 0.0,
    today: Optional[date] = None,
) -> dict[str, Any]:
    """Calculate the daily safe-to-spend runway for the selected month."""
    ref_today = today or date.today()
    year, month = int(selected_month[:4]), int(selected_month[5:7])
    days_in_month = calendar.monthrange(year, month)[1]
    current_ym = ref_today.strftime("%Y-%m")

    if selected_month == current_ym:
        days_remaining = max(1, days_in_month - ref_today.day + 1)
        days_elapsed = max(1, ref_today.day)
        is_current_month = True
    elif selected_month < current_ym:
        days_remaining = 0
        days_elapsed = days_in_month
        is_current_month = False
    else:
        days_remaining = days_in_month
        days_elapsed = 0
        is_current_month = False

    if monthly_budget > 0:
        cap_label = "Budget Cap"
        available_pool = monthly_budget - monthly_expense
    elif monthly_income > 0:
        cap_label = "Income minus Goals"
        available_pool = monthly_income - monthly_expense - total_goal_monthly_need
    else:
        cap_label = "No Cap Set"
        available_pool = 0.0

    daily_safe = (
        round(max(0.0, available_pool) / days_remaining, 2)
        if days_remaining > 0
        else 0.0
    )
    avg_daily_spend = (
        round(monthly_expense / days_elapsed, 2) if days_elapsed > 0 else 0.0
    )
    projected_month_expense = (
        round(monthly_expense + avg_daily_spend * max(0, days_remaining - 1), 2)
        if is_current_month and days_elapsed > 0
        else round(monthly_expense, 2)
    )

    if monthly_budget > 0 and monthly_expense > monthly_budget:
        status = "danger"
    elif daily_safe > 0 and avg_daily_spend > daily_safe * 1.15 and is_current_month:
        status = "warning"
    elif monthly_budget > 0 or monthly_income > 0:
        status = "ok"
    else:
        status = "neutral"

    # Runway in days at current spending pace.
    if avg_daily_spend > 0 and available_pool > 0:
        runway_days = round(available_pool / avg_daily_spend, 1)
    elif available_pool <= 0 and (monthly_budget > 0 or monthly_income > 0):
        runway_days = 0.0
    else:
        runway_days = float(days_remaining)

    meter_pct = 0.0
    if monthly_budget > 0:
        meter_pct = round(min(100.0, max(0.0, (available_pool / monthly_budget) * 100)), 1)
    elif monthly_income > 0:
        meter_pct = round(min(100.0, max(0.0, (available_pool / monthly_income) * 100)), 1)

    return {
        "cap_label": cap_label,
        "available_pool": round(available_pool, 2),
        "daily_safe": daily_safe,
        "avg_daily_spend": avg_daily_spend,
        "projected_month_expense": projected_month_expense,
        "days_remaining": days_remaining,
        "days_in_month": days_in_month,
        "runway_days": runway_days,
        "meter_pct": meter_pct,
        "status": status,
        "is_current_month": is_current_month,
    }


def get_demo_seed_payload(
    today: Optional[date] = None,
) -> tuple[list[dict[str, Any]], float, list[dict[str, Any]], list[dict[str, Any]]]:
    """Build 3 months of realistic ₹ demo transactions, budget, goals, and rules."""
    ref = today or date.today()

    def _month_date(months_ago: int, day: int) -> str:
        y = ref.year
        m = ref.month - months_ago
        while m <= 0:
            m += 12
            y -= 1
        max_day = calendar.monthrange(y, m)[1]
        d = min(day, max_day)
        # Never seed future dates in the current month.
        if months_ago == 0 and d > ref.day:
            d = max(1, ref.day - 1)
        return date(y, m, d).isoformat()

    transactions: list[dict[str, Any]] = []

    for m_ago in (2, 1, 0):
        # Income
        transactions.append(
            {
                "type": "income",
                "category": "Salary",
                "amount": 68000.0,
                "description": "NEFT SAL - TechCorp Payroll",
                "date": _month_date(m_ago, 1),
            }
        )
        if m_ago in (2, 0):
            transactions.append(
                {
                    "type": "income",
                    "category": "Freelance",
                    "amount": 12000.0 if m_ago == 0 else 9500.0,
                    "description": "UPI/FREELANCE/UI Design Invoice",
                    "date": _month_date(m_ago, 10),
                }
            )

        # Recurring monthly bills & subscriptions
        transactions.extend(
            [
                {
                    "type": "expense",
                    "category": "Bills",
                    "amount": 16500.0,
                    "description": "UPI/HOUSE RENT/Monthly Lease",
                    "date": _month_date(m_ago, 2),
                },
                {
                    "type": "expense",
                    "category": "Bills",
                    "amount": 1820.0 + (m_ago * 65.0),
                    "description": "BESCOM Electricity Bill",
                    "date": _month_date(m_ago, 5),
                },
                {
                    "type": "expense",
                    "category": "Bills",
                    "amount": 999.0,
                    "description": "Airtel Xstream Fiber Broadband",
                    "date": _month_date(m_ago, 6),
                },
                {
                    "type": "expense",
                    "category": "Entertainment",
                    "amount": 649.0,
                    "description": "Netflix India Monthly",
                    "date": _month_date(m_ago, 7),
                },
                {
                    "type": "expense",
                    "category": "Entertainment",
                    "amount": 119.0,
                    "description": "Spotify India Premium",
                    "date": _month_date(m_ago, 9),
                },
                # Everyday spending (varied across months so recurring detector focuses on true bills)
                {
                    "type": "expense",
                    "category": "Food",
                    "amount": (485.0, 820.0, 340.0)[m_ago],
                    "description": "UPI/SWIGGY/Dinner Order",
                    "date": _month_date(m_ago, 4),
                },
                {
                    "type": "expense",
                    "category": "Food",
                    "amount": (640.0, 1180.0, 410.0)[m_ago],
                    "description": "UPI/ZOMATO/Weekend Biryani",
                    "date": _month_date(m_ago, 8),
                },
                {
                    "type": "expense",
                    "category": "Food",
                    "amount": (2150.0, 3290.0, 1480.0)[m_ago],
                    "description": "Blinkit Groceries",
                    "date": _month_date(m_ago, 11),
                },
                {
                    "type": "expense",
                    "category": "Travel",
                    "amount": (420.0, 760.0, 240.0)[m_ago],
                    "description": "Uber Auto Commute",
                    "date": _month_date(m_ago, 6),
                },
                {
                    "type": "expense",
                    "category": "Travel",
                    "amount": (1150.0, 1850.0, 780.0)[m_ago],
                    "description": "HPCL Petrol Refill",
                    "date": _month_date(m_ago, 12),
                },
                {
                    "type": "expense",
                    "category": "Shopping",
                    "amount": (1890.0, 920.0, 2940.0)[m_ago],
                    "description": "Amazon India Essentials",
                    "date": _month_date(m_ago, 13),
                },
                {
                    "type": "expense",
                    "category": "Healthcare",
                    "amount": (580.0, 1240.0, 290.0)[m_ago],
                    "description": "Apollo Pharmacy Medicines",
                    "date": _month_date(m_ago, 14),
                },
            ]
        )

    # Extra current-month activity including a clear spending spike & frequent merchants.
    transactions.extend(
        [
            {
                "type": "expense",
                "category": "Food",
                "amount": 360.0,
                "description": "UPI/SWIGGY/Office Lunch",
                "date": _month_date(0, max(1, min(15, ref.day))),
            },
            {
                "type": "expense",
                "category": "Food",
                "amount": 520.0,
                "description": "UPI/SWIGGY/Late Night Snacks",
                "date": _month_date(0, max(1, min(18, ref.day))),
            },
            {
                "type": "expense",
                "category": "Food",
                "amount": 345.0,
                "description": "Starbucks Coffee",
                "date": _month_date(0, max(1, min(16, ref.day))),
            },
            {
                "type": "expense",
                "category": "Shopping",
                "amount": 9850.0,
                "description": "Croma Electronics Headphones",
                "date": _month_date(0, max(1, min(17, ref.day))),
            },
            {
                "type": "expense",
                "category": "Education",
                "amount": 1499.0,
                "description": "Udemy Python System Design Course",
                "date": _month_date(0, max(1, min(12, ref.day))),
            },
            {
                "type": "expense",
                "category": "Entertainment",
                "amount": 780.0,
                "description": "BookMyShow IMAX Tickets",
                "date": _month_date(0, max(1, min(19, ref.day))),
            },
        ]
    )

    budget = 50000.0
    goals = [
        {
            "name": "Emergency Fund (6 Months)",
            "target_amount": 150000.0,
            "current_amount": 64500.0,
            "target_date": (ref + timedelta(days=210)).isoformat(),
        },
        {
            "name": "Goa Trip",
            "target_amount": 30000.0,
            "current_amount": 18500.0,
            "target_date": (ref + timedelta(days=75)).isoformat(),
        },
        {
            "name": "New Laptop Upgrade",
            "target_amount": 85000.0,
            "current_amount": 29000.0,
            "target_date": (ref + timedelta(days=180)).isoformat(),
        },
    ]
    rules = [
        {"keyword": "bescom", "category": "Bills", "tx_type": "expense"},
        {"keyword": "house rent", "category": "Bills", "tx_type": "expense"},
        {"keyword": "croma", "category": "Shopping", "tx_type": "expense"},
    ]

    return transactions, budget, goals, rules
