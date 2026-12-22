"""SpendSmart AI Flask web application.

Builds on SQLite (db.py), the pure-Python rule-based advisor (ai_advisor.py),
and a lightweight in-memory statement parser (statement_parser.py) to deliver
transaction CRUD, bank statement import, custom rules, recurring bills,
spending spike alerts, savings goals & runway, financial health score with a
What-If simulator, merchant insights, filtered CSV export, print reporting, and
safe demo seed/reset — optimized for low RAM on Render free tier.
"""

import calendar
import csv
import io
import os
import secrets
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from functools import wraps
from typing import Any, Callable, Optional

from flask import (
    Flask,
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from ai_advisor import (
    DEFAULT_KEYWORD_RULES,
    analyze_monthly_expenses,
    compute_financial_health_score,
    compute_safe_to_spend,
    detect_recurring_bills,
    detect_spending_spikes,
    extract_merchant_insights,
    get_demo_seed_payload,
    normalize_description_key,
)
from db import get_db_connection, init_db
from statement_parser import (
    MAX_PREVIEW_ROWS,
    MAX_UPLOAD_BYTES,
    generate_sample_csv,
    parse_csv_statement,
    parse_pdf_statement,
)

app = Flask(__name__)

# Set SECRET_KEY in the environment for persistent sessions across restarts.
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES

CURRENCY_SYMBOL = os.environ.get("CURRENCY_SYMBOL", "₹")

EXPENSE_CATEGORIES = [
    "Food",
    "Travel",
    "Shopping",
    "Education",
    "Entertainment",
    "Bills",
    "Healthcare",
    "Other",
]

INCOME_CATEGORIES = [
    "Salary",
    "Allowance",
    "Freelance",
    "Scholarship",
    "Investment",
    "Gift",
    "Other",
]

ALL_CATEGORIES = list(dict.fromkeys(EXPENSE_CATEGORIES + INCOME_CATEGORIES))


def init_app_tables() -> None:
    """Ensure all database tables and additive migrations exist."""
    init_db()


# Ensure database tables exist when the application starts.
init_app_tables()


@app.errorhandler(413)
def handle_file_too_large(_err: Any) -> Any:
    """Return a clean error when an uploaded statement exceeds 2 MB."""
    msg = "Uploaded file exceeds the 2 MB limit. Please upload a smaller statement."
    if _wants_json_response():
        return jsonify({"error": msg}), 413
    flash(msg, "danger")
    return redirect(url_for("import_statement"))


@app.template_filter("money")
def format_money(value: Any) -> str:
    """Format a number with thousands separators and two decimals."""
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return "0.00"


def _wants_json_response() -> bool:
    """Return True when the caller is an API/JSON client rather than a browser form."""
    if request.path.startswith("/api/") or request.is_json:
        return True
    best = request.accept_mimetypes.best_match(["application/json", "text/html"])
    return (
        best == "application/json"
        and request.accept_mimetypes[best] > request.accept_mimetypes["text/html"]
    )


def _get_request_data() -> dict[str, Any]:
    """Read request payload from JSON body or form data as a plain dict."""
    if request.is_json:
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}
    return request.form.to_dict()


def get_csrf_token() -> str:
    """Return the active session's CSRF token, creating one if needed."""
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_hex(16)
        session["csrf_token"] = token
    return token


def _validate_csrf_if_form() -> bool:
    """Validate CSRF token for browser form POSTs while leaving JSON API calls unaffected."""
    if request.is_json:
        return True
    submitted = request.form.get("csrf_token", "")
    expected = session.get("csrf_token", "")
    return bool(expected) and secrets.compare_digest(submitted, expected)


@app.context_processor
def inject_template_globals() -> dict[str, Any]:
    """Expose shared helpers and category lists to all Jinja templates."""
    return {
        "csrf_token": get_csrf_token,
        "currency": CURRENCY_SYMBOL,
        "expense_categories": EXPENSE_CATEGORIES,
        "income_categories": INCOME_CATEGORIES,
        "all_categories": ALL_CATEGORIES,
    }


def login_required(view: Callable[..., Any]) -> Callable[..., Any]:
    """Restrict a route to authenticated users (JSON 401 for API, redirect for HTML)."""

    @wraps(view)
    def wrapped_view(*args: Any, **kwargs: Any) -> Any:
        if "user_id" not in session:
            if _wants_json_response():
                return jsonify({"error": "Authentication required. Please log in."}), 401
            flash("Please log in to access your dashboard.", "warning")
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped_view


def _parse_month_param(raw_month: Optional[str]) -> str:
    """Validate a YYYY-MM string or fall back to the current month."""
    if raw_month and len(raw_month) == 7 and raw_month[4] == "-":
        year_part, month_part = raw_month.split("-", 1)
        if year_part.isdigit() and month_part.isdigit():
            month_num = int(month_part)
            if 1 <= month_num <= 12:
                return raw_month
    return date.today().strftime("%Y-%m")


def _parse_date_string(raw_date: str) -> Optional[str]:
    """Validate a YYYY-MM-DD date string."""
    try:
        parsed = date.fromisoformat(raw_date)
        return parsed.isoformat()
    except (TypeError, ValueError):
        return None


def _shift_month(ym: str, delta: int) -> str:
    """Shift a YYYY-MM string by ``delta`` months."""
    y, m = int(ym[:4]), int(ym[5:7])
    total = (y * 12 + (m - 1)) + delta
    ny, nm = divmod(total, 12)
    return f"{ny:04d}-{nm + 1:02d}"


def _sanitize_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula injection when exporting CSV."""
    text = str(value if value is not None else "")
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def _get_user_budget(conn: sqlite3.Connection, user_id: int) -> float:
    """Fetch a user's monthly budget, defaulting to 0.0 when unset."""
    row = conn.execute(
        "SELECT monthly_budget FROM budgets WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    return round(float(row["monthly_budget"]), 2) if row else 0.0


def _get_existing_dedup_keys(
    conn: sqlite3.Connection, user_id: int
) -> set[tuple[str, float, str]]:
    """Build (date, rounded_amount, normalized_description) set for a user."""
    rows = conn.execute(
        "SELECT date, amount, description FROM transactions WHERE user_id = ?",
        (user_id,),
    ).fetchall()
    return {
        (row["date"], round(float(row["amount"]), 2), normalize_description_key(row["description"]))
        for row in rows
    }


def _get_user_rules(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    """Fetch custom keyword categorization rules for a user."""
    return conn.execute(
        """
        SELECT id, keyword, category, tx_type, source, created_at
        FROM category_rules
        WHERE user_id = ?
        ORDER BY LOWER(keyword) ASC
        """,
        (user_id,),
    ).fetchall()


def _enrich_goals(
    goal_rows: list[sqlite3.Row], today: Optional[date] = None
) -> tuple[list[dict[str, Any]], Optional[float], float]:
    """Compute progress percentages, remaining amounts, and required monthly pace."""
    ref = today or date.today()
    enriched: list[dict[str, Any]] = []
    pct_values: list[float] = []
    total_monthly_need = 0.0

    for row in goal_rows:
        target = round(float(row["target_amount"]), 2)
        current = round(float(row["current_amount"]), 2)
        remaining = round(max(0.0, target - current), 2)
        pct = round(min(100.0, (current / target) * 100), 1) if target > 0 else 0.0
        pct_values.append(pct)

        target_date_str = row["target_date"] or ""
        days_left: Optional[int] = None
        monthly_needed: Optional[float] = None
        daily_needed: Optional[float] = None
        overdue = False

        if target_date_str:
            try:
                td = date.fromisoformat(target_date_str)
                days_left = (td - ref).days
                if remaining > 0:
                    if days_left <= 0:
                        overdue = True
                        monthly_needed = remaining
                        daily_needed = remaining
                    else:
                        daily_needed = round(remaining / days_left, 2)
                        months_left = max(1.0, days_left / 30.44)
                        monthly_needed = round(remaining / months_left, 2)
                        total_monthly_need += monthly_needed
            except ValueError:
                target_date_str = ""

        enriched.append(
            {
                "id": row["id"],
                "name": row["name"],
                "target_amount": target,
                "current_amount": current,
                "remaining_amount": remaining,
                "progress_pct": pct,
                "target_date": target_date_str,
                "days_left": days_left,
                "monthly_needed": monthly_needed,
                "daily_needed": daily_needed,
                "overdue": overdue,
                "completed": current >= target,
                "source": row["source"],
            }
        )

    avg_progress = round(sum(pct_values) / len(pct_values), 1) if pct_values else None
    return enriched, avg_progress, round(total_monthly_need, 2)


def _build_budget_alert(
    monthly_expense: float, monthly_budget: float
) -> Optional[dict[str, str]]:
    """Create a warning (80%+) or danger (>100%) budget alert dictionary."""
    if monthly_budget <= 0:
        return None

    used_pct = (monthly_expense / monthly_budget) * 100
    if monthly_expense > monthly_budget:
        over_by = monthly_expense - monthly_budget
        return {
            "level": "danger",
            "title": "Budget Exceeded!",
            "message": (
                f"You have spent {CURRENCY_SYMBOL}{monthly_expense:,.2f} "
                f"({used_pct:.1f}% of your {CURRENCY_SYMBOL}{monthly_budget:,.2f} budget) — "
                f"{CURRENCY_SYMBOL}{over_by:,.2f} over your limit."
            ),
        }
    if used_pct >= 80:
        remaining = monthly_budget - monthly_expense
        return {
            "level": "warning",
            "title": "Approaching Budget Limit",
            "message": (
                f"You have used {used_pct:.1f}% of your monthly budget. "
                f"{CURRENCY_SYMBOL}{remaining:,.2f} remains for the month."
            ),
        }
    return None


def _validate_transaction_payload(
    data: dict[str, Any],
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """Validate and normalize fields for creating or editing a transaction."""
    tx_type = str(data.get("type", "")).strip().lower()
    category = str(data.get("category", "")).strip()
    description = str(data.get("description", "")).strip()
    raw_amount = data.get("amount", "")
    raw_date = str(data.get("date", "")).strip()

    if tx_type not in ("income", "expense"):
        return None, "Transaction type must be 'income' or 'expense'."

    if not category or category not in ALL_CATEGORIES:
        return None, "Please select a valid category."

    if len(description) > 200:
        return None, "Description must be 200 characters or fewer."

    try:
        amount = round(float(raw_amount), 2)
    except (TypeError, ValueError):
        return None, "Amount must be a valid number."

    if amount <= 0:
        return None, "Amount must be greater than zero."

    valid_date = _parse_date_string(raw_date)
    if valid_date is None:
        return None, "Please enter a valid date (YYYY-MM-DD)."

    return (
        {
            "type": tx_type,
            "category": category,
            "amount": amount,
            "description": description,
            "date": valid_date,
        },
        None,
    )


def _redirect_to_dashboard_preserving_filters(
    fallback_month: Optional[str] = None,
) -> Any:
    """Redirect back to /dashboard while preserving active month/filter query params."""
    params: dict[str, str] = {}
    month_val = request.form.get("return_month") or fallback_month
    category_val = request.form.get("return_category", "").strip()
    type_val = request.form.get("return_type", "").strip().lower()

    if month_val:
        params["month"] = _parse_month_param(month_val)
    if category_val in ALL_CATEGORIES:
        params["category"] = category_val
    if type_val in ("income", "expense"):
        params["type"] = type_val

    return redirect(url_for("dashboard", **params))


def _load_dashboard_context(
    conn: sqlite3.Connection,
    user_id: int,
    selected_month: str,
    selected_category: str = "",
    selected_type: str = "",
) -> dict[str, Any]:
    """Compute all dashboard metrics, alerts, insights, and filtered rows."""
    today = date.today()
    today_iso = today.isoformat()
    week_start = (today - timedelta(days=6)).isoformat()

    monthly_budget = _get_user_budget(conn, user_id)

    month_transactions = conn.execute(
        """
        SELECT id, type, category, amount, description, date, source
        FROM transactions
        WHERE user_id = ? AND date LIKE ?
        ORDER BY date DESC, id DESC
        """,
        (user_id, f"{selected_month}%"),
    ).fetchall()

    # Pull up to 6 months of history ending at selected_month for recurring/spike analytics.
    hist_start_ym = _shift_month(selected_month, -5)
    hist_end_year, hist_end_month = int(selected_month[:4]), int(selected_month[5:7])
    hist_end_day = calendar.monthrange(hist_end_year, hist_end_month)[1]
    hist_start = f"{hist_start_ym}-01"
    hist_end = f"{selected_month}-{hist_end_day:02d}"

    history_transactions = conn.execute(
        """
        SELECT id, type, category, amount, description, date
        FROM transactions
        WHERE user_id = ? AND date BETWEEN ? AND ?
        ORDER BY date DESC, id DESC
        """,
        (user_id, hist_start, hist_end),
    ).fetchall()

    weekly_row = conn.execute(
        """
        SELECT COALESCE(SUM(amount), 0) AS total
        FROM transactions
        WHERE user_id = ? AND type = 'expense' AND date BETWEEN ? AND ?
        """,
        (user_id, week_start, today_iso),
    ).fetchone()
    weekly_expense = round(float(weekly_row["total"]), 2) if weekly_row else 0.0

    filter_sql = """
        SELECT id, type, category, amount, description, date, source
        FROM transactions
        WHERE user_id = ? AND date LIKE ?
    """
    filter_params: list[Any] = [user_id, f"{selected_month}%"]

    if selected_category:
        filter_sql += " AND category = ?"
        filter_params.append(selected_category)
    if selected_type:
        filter_sql += " AND type = ?"
        filter_params.append(selected_type)

    filter_sql += " ORDER BY date DESC, id DESC"
    filtered_transactions = conn.execute(filter_sql, filter_params).fetchall()

    goal_rows = conn.execute(
        """
        SELECT id, name, target_amount, current_amount, target_date, source
        FROM savings_goals
        WHERE user_id = ?
        ORDER BY CASE WHEN current_amount >= target_amount THEN 1 ELSE 0 END, id DESC
        """,
        (user_id,),
    ).fetchall()
    goals, avg_goals_pct, total_goal_monthly_need = _enrich_goals(goal_rows, today=today)

    demo_count_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM transactions WHERE user_id = ? AND source = 'demo'",
        (user_id,),
    ).fetchone()
    demo_tx_count = int(demo_count_row["cnt"]) if demo_count_row else 0

    analysis = analyze_monthly_expenses(
        month_transactions,
        monthly_budget=monthly_budget if monthly_budget > 0 else None,
        currency_symbol=CURRENCY_SYMBOL,
    )
    recurring = detect_recurring_bills(history_transactions)
    spikes = detect_spending_spikes(month_transactions, history_transactions)
    spike_ids = {s["id"] for s in spikes if s["id"] is not None}
    merchants = extract_merchant_insights(month_transactions, limit=8)

    monthly_income = analysis["total_income"]
    monthly_expense = analysis["total_expenses"]
    balance = analysis["net_savings"]
    budget_used_pct = (
        round((monthly_expense / monthly_budget) * 100, 1)
        if monthly_budget > 0
        else 0.0
    )
    budget_remaining = (
        round(monthly_budget - monthly_expense, 2) if monthly_budget > 0 else 0.0
    )
    budget_alert = _build_budget_alert(monthly_expense, monthly_budget)

    health_score = compute_financial_health_score(
        monthly_income=monthly_income,
        monthly_expense=monthly_expense,
        monthly_budget=monthly_budget,
        savings_rate=analysis["savings_rate"],
        category_totals=analysis["category_totals"],
        goals_progress_pct=avg_goals_pct,
        spike_count=len(spikes),
        recurring_total=recurring["estimated_monthly_total"],
    )

    safe_to_spend = compute_safe_to_spend(
        selected_month=selected_month,
        monthly_income=monthly_income,
        monthly_expense=monthly_expense,
        monthly_budget=monthly_budget,
        total_goal_monthly_need=total_goal_monthly_need,
        today=today,
    )

    return {
        "today_iso": today_iso,
        "monthly_income": monthly_income,
        "monthly_expense": monthly_expense,
        "weekly_expense": weekly_expense,
        "balance": balance,
        "monthly_budget": monthly_budget,
        "budget_used_pct": budget_used_pct,
        "budget_remaining": budget_remaining,
        "budget_alert": budget_alert,
        "transactions": filtered_transactions,
        "analysis": analysis,
        "recurring": recurring,
        "spikes": spikes,
        "spike_ids": spike_ids,
        "merchants": merchants,
        "goals": goals,
        "avg_goals_pct": avg_goals_pct,
        "total_goal_monthly_need": total_goal_monthly_need,
        "health_score": health_score,
        "safe_to_spend": safe_to_spend,
        "demo_tx_count": demo_tx_count,
    }


@app.route("/healthz", methods=["GET"])
def healthz() -> Any:
    """Lightweight health check endpoint for Render."""
    return jsonify({"status": "ok"})


@app.route("/", methods=["GET"])
def index() -> Any:
    """Send authenticated users to the dashboard and others to login."""
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/register", methods=["GET", "POST"])
def register() -> Any:
    """Register a new user account (supports HTML form and JSON API)."""
    if request.method == "GET":
        if "user_id" in session:
            return redirect(url_for("dashboard"))
        return render_template("register.html")

    if not _validate_csrf_if_form():
        flash("Session expired. Please try submitting the form again.", "danger")
        return redirect(url_for("register"))

    data = _get_request_data()
    name = str(data.get("name", "")).strip()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    confirm_password = data.get("confirm_password")

    error: Optional[str] = None
    if not name or not email or not password:
        error = "Name, email, and password are required."
    elif "@" not in email:
        error = "Please provide a valid email address."
    elif len(password) < 8:
        error = "Password must be at least 8 characters long."
    elif confirm_password is not None and password != str(confirm_password):
        error = "Passwords do not match."

    if error:
        if _wants_json_response():
            return jsonify({"error": error}), 400
        flash(error, "danger")
        return render_template("register.html", form_name=name, form_email=email), 400

    password_hash = generate_password_hash(password)

    try:
        with closing(get_db_connection()) as conn:
            cursor = conn.execute(
                """
                INSERT INTO users (name, email, password_hash)
                VALUES (?, ?, ?)
                """,
                (name, email, password_hash),
            )
            conn.commit()
            user_id = cursor.lastrowid
    except sqlite3.IntegrityError:
        msg = "An account with this email already exists."
        if _wants_json_response():
            return jsonify({"error": msg}), 409
        flash(msg, "danger")
        return render_template("register.html", form_name=name, form_email=email), 409

    if _wants_json_response():
        return (
            jsonify(
                {
                    "message": "Registration successful.",
                    "user": {"id": user_id, "name": name, "email": email},
                }
            ),
            201,
        )

    flash("Account created successfully! Please log in.", "success")
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login() -> Any:
    """Authenticate a user and start a session (supports HTML form and JSON API)."""
    if request.method == "GET":
        if "user_id" in session:
            return redirect(url_for("dashboard"))
        return render_template("login.html")

    if not _validate_csrf_if_form():
        flash("Session expired. Please try logging in again.", "danger")
        return redirect(url_for("login"))

    data = _get_request_data()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))

    if not email or not password:
        msg = "Email and password are required."
        if _wants_json_response():
            return jsonify({"error": msg}), 400
        flash(msg, "danger")
        return render_template("login.html", form_email=email), 400

    with closing(get_db_connection()) as conn:
        user = conn.execute(
            "SELECT id, name, email, password_hash FROM users WHERE email = ?",
            (email,),
        ).fetchone()

    if user is None or not check_password_hash(user["password_hash"], password):
        msg = "Invalid email or password."
        if _wants_json_response():
            return jsonify({"error": msg}), 401
        flash(msg, "danger")
        return render_template("login.html", form_email=email), 401

    session.clear()
    session["user_id"] = user["id"]
    session["user_name"] = user["name"]
    session["csrf_token"] = secrets.token_hex(16)

    if _wants_json_response():
        return jsonify(
            {
                "message": "Login successful.",
                "user": {
                    "id": user["id"],
                    "name": user["name"],
                    "email": user["email"],
                },
            }
        )

    return redirect(url_for("dashboard"))


@app.route("/logout", methods=["POST"])
def logout() -> Any:
    """Clear the current user's session."""
    if not _validate_csrf_if_form():
        flash("Invalid logout request. Please try again.", "warning")
        return redirect(url_for("dashboard"))

    session.clear()
    if _wants_json_response():
        return jsonify({"message": "Logged out successfully."})
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))


@app.route("/dashboard", methods=["GET"])
@login_required
def dashboard() -> Any:
    """Render the interactive SpendSmart AI dashboard."""
    user_id = session["user_id"]
    selected_month = _parse_month_param(request.args.get("month"))
    selected_category = request.args.get("category", "").strip()
    selected_type = request.args.get("type", "").strip().lower()

    if selected_category not in ALL_CATEGORIES:
        selected_category = ""
    if selected_type not in ("income", "expense"):
        selected_type = ""

    with closing(get_db_connection()) as conn:
        user = conn.execute(
            "SELECT id, name, email FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if user is None:
            session.clear()
            if _wants_json_response():
                return jsonify({"error": "User session is no longer valid."}), 401
            flash("Your session is no longer valid. Please log in again.", "warning")
            return redirect(url_for("login"))

        ctx = _load_dashboard_context(
            conn,
            user_id=user_id,
            selected_month=selected_month,
            selected_category=selected_category,
            selected_type=selected_type,
        )

    if _wants_json_response():
        return jsonify(
            {
                "month": selected_month,
                "currency": CURRENCY_SYMBOL,
                "user": {"id": user["id"], "name": user["name"], "email": user["email"]},
                "summary": {
                    "monthly_income": ctx["monthly_income"],
                    "monthly_expense": ctx["monthly_expense"],
                    "weekly_expense": ctx["weekly_expense"],
                    "balance": ctx["balance"],
                    "monthly_budget": ctx["monthly_budget"],
                    "budget_used_pct": ctx["budget_used_pct"],
                    "budget_remaining": ctx["budget_remaining"],
                },
                "budget_alert": ctx["budget_alert"],
                "analysis": ctx["analysis"],
                "recurring": ctx["recurring"],
                "spikes": ctx["spikes"],
                "merchants": ctx["merchants"],
                "goals": ctx["goals"],
                "health_score": ctx["health_score"],
                "safe_to_spend": ctx["safe_to_spend"],
                "transaction_count": len(ctx["transactions"]),
            }
        )

    month_label = date.fromisoformat(f"{selected_month}-01").strftime("%B %Y")

    return render_template(
        "dashboard.html",
        user=user,
        selected_month=selected_month,
        month_label=month_label,
        selected_category=selected_category,
        selected_type=selected_type,
        **ctx,
    )


# ---------------------------------------------------------------------------
# Transaction CRUD
# ---------------------------------------------------------------------------


@app.route("/transactions/add", methods=["POST"])
@login_required
def add_transaction() -> Any:
    """Create a new income or expense transaction for the logged-in user."""
    if not _validate_csrf_if_form():
        flash("Invalid request token. Please refresh and try again.", "danger")
        return _redirect_to_dashboard_preserving_filters()

    data = _get_request_data()
    cleaned, error = _validate_transaction_payload(data)
    if error or cleaned is None:
        if _wants_json_response():
            return jsonify({"error": error}), 400
        flash(error or "Invalid transaction data.", "danger")
        return _redirect_to_dashboard_preserving_filters()

    with closing(get_db_connection()) as conn:
        cursor = conn.execute(
            """
            INSERT INTO transactions (user_id, type, category, amount, description, date, source)
            VALUES (?, ?, ?, ?, ?, ?, 'manual')
            """,
            (
                session["user_id"],
                cleaned["type"],
                cleaned["category"],
                cleaned["amount"],
                cleaned["description"],
                cleaned["date"],
            ),
        )
        conn.commit()
        tx_id = cursor.lastrowid

    if _wants_json_response():
        return jsonify({"message": "Transaction added.", "id": tx_id, **cleaned}), 201

    flash(
        f"Added {cleaned['type']} of {CURRENCY_SYMBOL}{cleaned['amount']:,.2f} ({cleaned['category']}).",
        "success",
    )
    return _redirect_to_dashboard_preserving_filters(fallback_month=cleaned["date"][:7])


@app.route("/transactions/<int:tx_id>/edit", methods=["POST"])
@login_required
def edit_transaction(tx_id: int) -> Any:
    """Update an existing transaction owned by the logged-in user."""
    if not _validate_csrf_if_form():
        flash("Invalid request token. Please refresh and try again.", "danger")
        return _redirect_to_dashboard_preserving_filters()

    data = _get_request_data()
    cleaned, error = _validate_transaction_payload(data)
    if error or cleaned is None:
        if _wants_json_response():
            return jsonify({"error": error}), 400
        flash(error or "Invalid transaction data.", "danger")
        return _redirect_to_dashboard_preserving_filters()

    with closing(get_db_connection()) as conn:
        cursor = conn.execute(
            """
            UPDATE transactions
            SET type = ?, category = ?, amount = ?, description = ?, date = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                cleaned["type"],
                cleaned["category"],
                cleaned["amount"],
                cleaned["description"],
                cleaned["date"],
                tx_id,
                session["user_id"],
            ),
        )
        conn.commit()
        updated = cursor.rowcount

    if updated == 0:
        msg = "Transaction not found."
        if _wants_json_response():
            return jsonify({"error": msg}), 404
        flash(msg, "danger")
        return _redirect_to_dashboard_preserving_filters()

    if _wants_json_response():
        return jsonify({"message": "Transaction updated.", "id": tx_id, **cleaned})

    flash("Transaction updated successfully.", "success")
    return _redirect_to_dashboard_preserving_filters(fallback_month=cleaned["date"][:7])


@app.route("/transactions/<int:tx_id>/delete", methods=["POST"])
@login_required
def delete_transaction(tx_id: int) -> Any:
    """Delete a transaction owned by the logged-in user."""
    if not _validate_csrf_if_form():
        flash("Invalid request token. Please refresh and try again.", "danger")
        return _redirect_to_dashboard_preserving_filters()

    with closing(get_db_connection()) as conn:
        cursor = conn.execute(
            "DELETE FROM transactions WHERE id = ? AND user_id = ?",
            (tx_id, session["user_id"]),
        )
        conn.commit()
        deleted = cursor.rowcount

    if deleted == 0:
        msg = "Transaction not found."
        if _wants_json_response():
            return jsonify({"error": msg}), 404
        flash(msg, "danger")
        return _redirect_to_dashboard_preserving_filters()

    if _wants_json_response():
        return jsonify({"message": "Transaction deleted.", "id": tx_id})

    flash("Transaction deleted.", "info")
    return _redirect_to_dashboard_preserving_filters()


@app.route("/budget/update", methods=["POST"])
@login_required
def update_budget() -> Any:
    """Create or update the logged-in user's monthly spending budget."""
    if not _validate_csrf_if_form():
        flash("Invalid request token. Please refresh and try again.", "danger")
        return _redirect_to_dashboard_preserving_filters()

    data = _get_request_data()
    raw_budget = data.get("monthly_budget", "")

    try:
        budget_value = round(float(raw_budget), 2)
    except (TypeError, ValueError):
        msg = "Please enter a valid budget amount."
        if _wants_json_response():
            return jsonify({"error": msg}), 400
        flash(msg, "danger")
        return _redirect_to_dashboard_preserving_filters()

    if budget_value < 0:
        msg = "Monthly budget cannot be negative."
        if _wants_json_response():
            return jsonify({"error": msg}), 400
        flash(msg, "danger")
        return _redirect_to_dashboard_preserving_filters()

    with closing(get_db_connection()) as conn:
        conn.execute(
            """
            INSERT INTO budgets (user_id, monthly_budget, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(user_id) DO UPDATE SET
                monthly_budget = excluded.monthly_budget,
                updated_at = CURRENT_TIMESTAMP
            """,
            (session["user_id"], budget_value),
        )
        conn.commit()

    if _wants_json_response():
        return jsonify(
            {
                "message": "Monthly budget updated.",
                "monthly_budget": budget_value,
            }
        )

    if budget_value == 0:
        flash("Monthly budget cleared.", "info")
    else:
        flash(
            f"Monthly budget updated to {CURRENCY_SYMBOL}{budget_value:,.2f}.",
            "success",
        )
    return _redirect_to_dashboard_preserving_filters()


# ---------------------------------------------------------------------------
# Feature 1: Bank Statement Import (/import)
# ---------------------------------------------------------------------------


@app.route("/import", methods=["GET"])
@login_required
def import_statement() -> Any:
    """Render the bank statement import page."""
    with closing(get_db_connection()) as conn:
        rule_count_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM category_rules WHERE user_id = ?",
            (session["user_id"],),
        ).fetchone()
    custom_rule_count = int(rule_count_row["cnt"]) if rule_count_row else 0
    return render_template(
        "import.html",
        preview_rows=None,
        stats=None,
        custom_rule_count=custom_rule_count,
    )


@app.route("/import/sample.csv", methods=["GET"])
@login_required
def download_sample_csv() -> Any:
    """Download a realistic 1-month sample bank statement CSV in ₹."""
    csv_body = "\ufeff" + generate_sample_csv(date.today())
    filename = f"spendsmart_sample_{date.today().strftime('%Y_%m')}.csv"
    return Response(
        csv_body,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.route("/import/preview", methods=["POST"])
@login_required
def import_preview() -> Any:
    """Parse an uploaded CSV or lightweight PDF in memory and show preview table."""
    if not _validate_csrf_if_form():
        flash("Invalid request token. Please refresh and try again.", "danger")
        return redirect(url_for("import_statement"))

    uploaded = request.files.get("statement_file")
    if not uploaded or not uploaded.filename:
        flash("Please select a CSV or PDF bank statement file to upload.", "warning")
        return redirect(url_for("import_statement"))

    filename = uploaded.filename.lower()
    raw_bytes = uploaded.read()

    with closing(get_db_connection()) as conn:
        existing_keys = _get_existing_dedup_keys(conn, session["user_id"])
        custom_rules = _get_user_rules(conn, session["user_id"])

    if filename.endswith(".pdf"):
        preview_rows, stats, error = parse_pdf_statement(
            raw_bytes, existing_keys=existing_keys, custom_rules=custom_rules
        )
    elif filename.endswith(".csv") or filename.endswith(".txt"):
        preview_rows, stats, error = parse_csv_statement(
            raw_bytes, existing_keys=existing_keys, custom_rules=custom_rules
        )
    else:
        preview_rows, stats, error = (
            [],
            {},
            "Unsupported file type. Please upload a .csv (recommended) or text-based .pdf statement.",
        )

    if error:
        flash(error, "danger")
        return render_template(
            "import.html",
            preview_rows=None,
            stats=None,
            custom_rule_count=len(custom_rules),
        ), 400

    stats["filename"] = uploaded.filename
    return render_template(
        "import.html",
        preview_rows=preview_rows,
        stats=stats,
        custom_rule_count=len(custom_rules),
    )


@app.route("/import/confirm", methods=["POST"])
@login_required
def import_confirm() -> Any:
    """Atomically re-check duplicates and bulk insert confirmed preview rows."""
    if not _validate_csrf_if_form():
        flash("Invalid request token. Please refresh and try again.", "danger")
        return redirect(url_for("import_statement"))

    try:
        row_count = int(request.form.get("row_count", 0))
    except (TypeError, ValueError):
        flash("Invalid import payload.", "danger")
        return redirect(url_for("import_statement"))

    row_count = max(0, min(row_count, MAX_PREVIEW_ROWS))
    to_insert: list[tuple[Any, ...]] = []
    skipped_dup = 0
    skipped_invalid = 0
    last_month = date.today().strftime("%Y-%m")

    with closing(get_db_connection()) as conn:
        existing_keys = _get_existing_dedup_keys(conn, session["user_id"])
        seen_batch: set[tuple[str, float, str]] = set()

        for idx in range(row_count):
            if request.form.get(f"include_{idx}") != "1":
                continue

            payload = {
                "date": request.form.get(f"date_{idx}", ""),
                "description": request.form.get(f"description_{idx}", ""),
                "amount": request.form.get(f"amount_{idx}", ""),
                "type": request.form.get(f"type_{idx}", "expense"),
                "category": request.form.get(f"category_{idx}", "Other"),
            }
            cleaned, err = _validate_transaction_payload(payload)
            if err or cleaned is None:
                skipped_invalid += 1
                continue

            dedup_key = (
                cleaned["date"],
                round(float(cleaned["amount"]), 2),
                normalize_description_key(cleaned["description"]),
            )
            if dedup_key in existing_keys or dedup_key in seen_batch:
                skipped_dup += 1
                continue

            seen_batch.add(dedup_key)
            last_month = cleaned["date"][:7]
            to_insert.append(
                (
                    session["user_id"],
                    cleaned["type"],
                    cleaned["category"],
                    cleaned["amount"],
                    cleaned["description"],
                    cleaned["date"],
                    "import",
                )
            )

        if to_insert:
            conn.executemany(
                """
                INSERT INTO transactions (user_id, type, category, amount, description, date, source)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                to_insert,
            )
            conn.commit()

    if to_insert:
        parts = [f"Imported {len(to_insert)} transaction(s)."]
        if skipped_dup:
            parts.append(f"Skipped {skipped_dup} duplicate(s).")
        if skipped_invalid:
            parts.append(f"Skipped {skipped_invalid} invalid row(s).")
        flash(" ".join(parts), "success")
        return redirect(url_for("dashboard", month=last_month))

    flash(
        f"No new transactions imported (duplicates skipped: {skipped_dup}, invalid: {skipped_invalid}).",
        "warning",
    )
    return redirect(url_for("import_statement"))


# ---------------------------------------------------------------------------
# Feature 2: Custom Category Rules CRUD (/rules)
# ---------------------------------------------------------------------------


def _validate_rule_payload(
    data: dict[str, Any],
) -> tuple[Optional[dict[str, str]], Optional[str]]:
    keyword = str(data.get("keyword", "")).strip().lower()
    category = str(data.get("category", "")).strip()
    tx_type = str(data.get("tx_type", "expense")).strip().lower()

    if not keyword or len(keyword) < 2:
        return None, "Keyword must be at least 2 characters long."
    if len(keyword) > 60:
        return None, "Keyword must be 60 characters or fewer."
    if category not in ALL_CATEGORIES:
        return None, "Please select a valid category."
    if tx_type not in ("expense", "income"):
        return None, "Rule type must be 'expense' or 'income'."

    return {"keyword": keyword, "category": category, "tx_type": tx_type}, None


@app.route("/rules", methods=["GET"])
@login_required
def list_rules() -> Any:
    """Display custom keyword -> category rules alongside built-in defaults."""
    with closing(get_db_connection()) as conn:
        rules = _get_user_rules(conn, session["user_id"])

    if _wants_json_response():
        return jsonify(
            {
                "rules": [
                    {
                        "id": r["id"],
                        "keyword": r["keyword"],
                        "category": r["category"],
                        "tx_type": r["tx_type"],
                        "source": r["source"],
                    }
                    for r in rules
                ]
            }
        )

    return render_template(
        "rules.html",
        rules=rules,
        default_rules=DEFAULT_KEYWORD_RULES,
    )


@app.route("/rules/add", methods=["POST"])
@login_required
def add_rule() -> Any:
    """Create a custom keyword -> category rule."""
    if not _validate_csrf_if_form():
        flash("Invalid request token. Please refresh and try again.", "danger")
        return redirect(url_for("list_rules"))

    cleaned, err = _validate_rule_payload(_get_request_data())
    if err or cleaned is None:
        if _wants_json_response():
            return jsonify({"error": err}), 400
        flash(err or "Invalid rule.", "danger")
        return redirect(url_for("list_rules"))

    try:
        with closing(get_db_connection()) as conn:
            cursor = conn.execute(
                """
                INSERT INTO category_rules (user_id, keyword, category, tx_type, source)
                VALUES (?, ?, ?, ?, 'manual')
                """,
                (
                    session["user_id"],
                    cleaned["keyword"],
                    cleaned["category"],
                    cleaned["tx_type"],
                ),
            )
            conn.commit()
            rule_id = cursor.lastrowid
    except sqlite3.IntegrityError:
        msg = f"A rule for keyword '{cleaned['keyword']}' already exists."
        if _wants_json_response():
            return jsonify({"error": msg}), 409
        flash(msg, "warning")
        return redirect(url_for("list_rules"))

    if _wants_json_response():
        return jsonify({"message": "Rule added.", "id": rule_id, **cleaned}), 201

    flash(
        f"Added rule: '{cleaned['keyword']}' → {cleaned['category']} ({cleaned['tx_type']}).",
        "success",
    )
    return redirect(url_for("list_rules"))


@app.route("/rules/<int:rule_id>/edit", methods=["POST"])
@login_required
def edit_rule(rule_id: int) -> Any:
    """Update a custom keyword rule owned by the logged-in user."""
    if not _validate_csrf_if_form():
        flash("Invalid request token. Please refresh and try again.", "danger")
        return redirect(url_for("list_rules"))

    cleaned, err = _validate_rule_payload(_get_request_data())
    if err or cleaned is None:
        if _wants_json_response():
            return jsonify({"error": err}), 400
        flash(err or "Invalid rule.", "danger")
        return redirect(url_for("list_rules"))

    try:
        with closing(get_db_connection()) as conn:
            cursor = conn.execute(
                """
                UPDATE category_rules
                SET keyword = ?, category = ?, tx_type = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    cleaned["keyword"],
                    cleaned["category"],
                    cleaned["tx_type"],
                    rule_id,
                    session["user_id"],
                ),
            )
            conn.commit()
            updated = cursor.rowcount
    except sqlite3.IntegrityError:
        msg = f"Another rule already uses keyword '{cleaned['keyword']}'."
        if _wants_json_response():
            return jsonify({"error": msg}), 409
        flash(msg, "warning")
        return redirect(url_for("list_rules"))

    if updated == 0:
        msg = "Rule not found."
        if _wants_json_response():
            return jsonify({"error": msg}), 404
        flash(msg, "danger")
        return redirect(url_for("list_rules"))

    if _wants_json_response():
        return jsonify({"message": "Rule updated.", "id": rule_id, **cleaned})

    flash("Category rule updated.", "success")
    return redirect(url_for("list_rules"))


@app.route("/rules/<int:rule_id>/delete", methods=["POST"])
@login_required
def delete_rule(rule_id: int) -> Any:
    """Delete a custom keyword rule owned by the logged-in user."""
    if not _validate_csrf_if_form():
        flash("Invalid request token. Please refresh and try again.", "danger")
        return redirect(url_for("list_rules"))

    with closing(get_db_connection()) as conn:
        cursor = conn.execute(
            "DELETE FROM category_rules WHERE id = ? AND user_id = ?",
            (rule_id, session["user_id"]),
        )
        conn.commit()
        deleted = cursor.rowcount

    if deleted == 0:
        msg = "Rule not found."
        if _wants_json_response():
            return jsonify({"error": msg}), 404
        flash(msg, "danger")
        return redirect(url_for("list_rules"))

    if _wants_json_response():
        return jsonify({"message": "Rule deleted.", "id": rule_id})

    flash("Category rule deleted.", "info")
    return redirect(url_for("list_rules"))


# ---------------------------------------------------------------------------
# Feature 5: Savings Goals & Runway CRUD (/goals)
# ---------------------------------------------------------------------------


def _validate_goal_payload(
    data: dict[str, Any],
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    name = str(data.get("name", "")).strip()
    raw_target = data.get("target_amount", "")
    raw_current = data.get("current_amount", 0)
    raw_date = str(data.get("target_date", "")).strip()

    if not name or len(name) < 2:
        return None, "Goal name must be at least 2 characters."
    if len(name) > 80:
        return None, "Goal name must be 80 characters or fewer."

    try:
        target_amount = round(float(raw_target), 2)
    except (TypeError, ValueError):
        return None, "Target amount must be a valid number."
    if target_amount <= 0:
        return None, "Target amount must be greater than zero."

    try:
        current_amount = round(float(raw_current if raw_current != "" else 0), 2)
    except (TypeError, ValueError):
        return None, "Current saved amount must be a valid number."
    if current_amount < 0:
        return None, "Current saved amount cannot be negative."

    target_date: Optional[str] = None
    if raw_date:
        target_date = _parse_date_string(raw_date)
        if target_date is None:
            return None, "Target date must be in YYYY-MM-DD format."

    return (
        {
            "name": name,
            "target_amount": target_amount,
            "current_amount": current_amount,
            "target_date": target_date,
        },
        None,
    )


@app.route("/goals", methods=["GET"])
@login_required
def list_goals() -> Any:
    """Display savings goals CRUD and daily safe-to-spend runway meter."""
    user_id = session["user_id"]
    today = date.today()
    current_month = today.strftime("%Y-%m")

    with closing(get_db_connection()) as conn:
        goal_rows = conn.execute(
            """
            SELECT id, name, target_amount, current_amount, target_date, source
            FROM savings_goals
            WHERE user_id = ?
            ORDER BY CASE WHEN current_amount >= target_amount THEN 1 ELSE 0 END, id DESC
            """,
            (user_id,),
        ).fetchall()
        goals, avg_progress, total_monthly_need = _enrich_goals(goal_rows, today=today)

        monthly_budget = _get_user_budget(conn, user_id)
        month_tx = conn.execute(
            """
            SELECT type, category, amount
            FROM transactions
            WHERE user_id = ? AND date LIKE ?
            """,
            (user_id, f"{current_month}%"),
        ).fetchall()

    analysis = analyze_monthly_expenses(
        month_tx,
        monthly_budget=monthly_budget if monthly_budget > 0 else None,
        currency_symbol=CURRENCY_SYMBOL,
    )
    safe_to_spend = compute_safe_to_spend(
        selected_month=current_month,
        monthly_income=analysis["total_income"],
        monthly_expense=analysis["total_expenses"],
        monthly_budget=monthly_budget,
        total_goal_monthly_need=total_monthly_need,
        today=today,
    )

    total_saved = round(sum(g["current_amount"] for g in goals), 2)
    total_target = round(sum(g["target_amount"] for g in goals), 2)

    if _wants_json_response():
        return jsonify(
            {
                "goals": goals,
                "avg_progress_pct": avg_progress,
                "total_saved": total_saved,
                "total_target": total_target,
                "total_monthly_need": total_monthly_need,
                "safe_to_spend": safe_to_spend,
            }
        )

    return render_template(
        "goals.html",
        goals=goals,
        avg_progress=avg_progress,
        total_saved=total_saved,
        total_target=total_target,
        total_monthly_need=total_monthly_need,
        safe_to_spend=safe_to_spend,
        monthly_budget=monthly_budget,
        today_iso=today.isoformat(),
    )


@app.route("/goals/add", methods=["POST"])
@login_required
def add_goal() -> Any:
    """Create a new savings goal."""
    if not _validate_csrf_if_form():
        flash("Invalid request token. Please refresh and try again.", "danger")
        return redirect(url_for("list_goals"))

    cleaned, err = _validate_goal_payload(_get_request_data())
    if err or cleaned is None:
        if _wants_json_response():
            return jsonify({"error": err}), 400
        flash(err or "Invalid savings goal.", "danger")
        return redirect(url_for("list_goals"))

    with closing(get_db_connection()) as conn:
        cursor = conn.execute(
            """
            INSERT INTO savings_goals (user_id, name, target_amount, current_amount, target_date, source)
            VALUES (?, ?, ?, ?, ?, 'manual')
            """,
            (
                session["user_id"],
                cleaned["name"],
                cleaned["target_amount"],
                cleaned["current_amount"],
                cleaned["target_date"],
            ),
        )
        conn.commit()
        goal_id = cursor.lastrowid

    if _wants_json_response():
        return jsonify({"message": "Goal created.", "id": goal_id, **cleaned}), 201

    flash(f"Created savings goal '{cleaned['name']}'.", "success")
    return redirect(url_for("list_goals"))


@app.route("/goals/<int:goal_id>/edit", methods=["POST"])
@login_required
def edit_goal(goal_id: int) -> Any:
    """Update an existing savings goal."""
    if not _validate_csrf_if_form():
        flash("Invalid request token. Please refresh and try again.", "danger")
        return redirect(url_for("list_goals"))

    cleaned, err = _validate_goal_payload(_get_request_data())
    if err or cleaned is None:
        if _wants_json_response():
            return jsonify({"error": err}), 400
        flash(err or "Invalid savings goal.", "danger")
        return redirect(url_for("list_goals"))

    with closing(get_db_connection()) as conn:
        cursor = conn.execute(
            """
            UPDATE savings_goals
            SET name = ?, target_amount = ?, current_amount = ?, target_date = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND user_id = ?
            """,
            (
                cleaned["name"],
                cleaned["target_amount"],
                cleaned["current_amount"],
                cleaned["target_date"],
                goal_id,
                session["user_id"],
            ),
        )
        conn.commit()
        updated = cursor.rowcount

    if updated == 0:
        msg = "Goal not found."
        if _wants_json_response():
            return jsonify({"error": msg}), 404
        flash(msg, "danger")
        return redirect(url_for("list_goals"))

    if _wants_json_response():
        return jsonify({"message": "Goal updated.", "id": goal_id, **cleaned})

    flash("Savings goal updated.", "success")
    return redirect(url_for("list_goals"))


@app.route("/goals/<int:goal_id>/contribute", methods=["POST"])
@login_required
def contribute_goal(goal_id: int) -> Any:
    """Add a quick contribution amount to a savings goal."""
    if not _validate_csrf_if_form():
        flash("Invalid request token. Please refresh and try again.", "danger")
        return redirect(url_for("list_goals"))

    data = _get_request_data()
    try:
        delta = round(float(data.get("amount", "")), 2)
    except (TypeError, ValueError):
        msg = "Please enter a valid contribution amount."
        if _wants_json_response():
            return jsonify({"error": msg}), 400
        flash(msg, "danger")
        return redirect(url_for("list_goals"))

    if delta <= 0:
        msg = "Contribution must be greater than zero."
        if _wants_json_response():
            return jsonify({"error": msg}), 400
        flash(msg, "danger")
        return redirect(url_for("list_goals"))

    with closing(get_db_connection()) as conn:
        cursor = conn.execute(
            """
            UPDATE savings_goals
            SET current_amount = ROUND(current_amount + ?, 2), updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND user_id = ?
            """,
            (delta, goal_id, session["user_id"]),
        )
        conn.commit()
        updated = cursor.rowcount

    if updated == 0:
        msg = "Goal not found."
        if _wants_json_response():
            return jsonify({"error": msg}), 404
        flash(msg, "danger")
        return redirect(url_for("list_goals"))

    if _wants_json_response():
        return jsonify({"message": "Contribution added.", "id": goal_id, "added": delta})

    flash(f"Added {CURRENCY_SYMBOL}{delta:,.2f} toward your goal!", "success")
    return redirect(url_for("list_goals"))


@app.route("/goals/<int:goal_id>/delete", methods=["POST"])
@login_required
def delete_goal(goal_id: int) -> Any:
    """Delete a savings goal owned by the logged-in user."""
    if not _validate_csrf_if_form():
        flash("Invalid request token. Please refresh and try again.", "danger")
        return redirect(url_for("list_goals"))

    with closing(get_db_connection()) as conn:
        cursor = conn.execute(
            "DELETE FROM savings_goals WHERE id = ? AND user_id = ?",
            (goal_id, session["user_id"]),
        )
        conn.commit()
        deleted = cursor.rowcount

    if deleted == 0:
        msg = "Goal not found."
        if _wants_json_response():
            return jsonify({"error": msg}), 404
        flash(msg, "danger")
        return redirect(url_for("list_goals"))

    if _wants_json_response():
        return jsonify({"message": "Goal deleted.", "id": goal_id})

    flash("Savings goal deleted.", "info")
    return redirect(url_for("list_goals"))


# ---------------------------------------------------------------------------
# Feature 8: Filtered CSV Export + Safe Demo Seed / Reset
# ---------------------------------------------------------------------------


@app.route("/export/csv", methods=["GET"])
@login_required
def export_csv() -> Any:
    """Download filtered transactions as a UTF-8 CSV file."""
    user_id = session["user_id"]
    selected_month = _parse_month_param(request.args.get("month"))
    selected_category = request.args.get("category", "").strip()
    selected_type = request.args.get("type", "").strip().lower()
    scope = request.args.get("scope", "month").strip().lower()

    if selected_category not in ALL_CATEGORIES:
        selected_category = ""
    if selected_type not in ("income", "expense"):
        selected_type = ""

    sql = """
        SELECT date, type, category, amount, description, source
        FROM transactions
        WHERE user_id = ?
    """
    params: list[Any] = [user_id]

    if scope != "all":
        sql += " AND date LIKE ?"
        params.append(f"{selected_month}%")
    if selected_category:
        sql += " AND category = ?"
        params.append(selected_category)
    if selected_type:
        sql += " AND type = ?"
        params.append(selected_type)

    sql += " ORDER BY date DESC, id DESC"

    with closing(get_db_connection()) as conn:
        rows = conn.execute(sql, params).fetchall()

    buf = io.StringIO()
    buf.write("\ufeff")  # UTF-8 BOM so Excel renders ₹ cleanly
    writer = csv.writer(buf)
    writer.writerow(
        ["Date", "Type", "Category", f"Amount ({CURRENCY_SYMBOL})", "Description", "Source"]
    )
    for r in rows:
        writer.writerow(
            [
                _sanitize_csv_cell(r["date"]),
                _sanitize_csv_cell(r["type"]),
                _sanitize_csv_cell(r["category"]),
                f"{float(r['amount']):.2f}",
                _sanitize_csv_cell(r["description"]),
                _sanitize_csv_cell(r["source"]),
            ]
        )

    parts = ["spendsmart", "all" if scope == "all" else selected_month]
    if selected_category:
        parts.append(selected_category.lower())
    if selected_type:
        parts.append(selected_type)
    filename = "_".join(parts) + ".csv"

    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.route("/demo/seed", methods=["POST"])
@login_required
def seed_demo_data() -> Any:
    """Safely load 3 months of realistic ₹ demo data tagged with source='demo'."""
    if not _validate_csrf_if_form():
        flash("Invalid request token. Please refresh and try again.", "danger")
        return redirect(url_for("dashboard"))

    user_id = session["user_id"]
    tx_items, budget, goals, rules = get_demo_seed_payload(date.today())

    inserted_tx = 0
    inserted_goals = 0
    inserted_rules = 0

    with closing(get_db_connection()) as conn:
        existing_keys = _get_existing_dedup_keys(conn, user_id)

        tx_rows = []
        for item in tx_items:
            key = (
                item["date"],
                round(float(item["amount"]), 2),
                normalize_description_key(item["description"]),
            )
            if key in existing_keys:
                continue
            existing_keys.add(key)
            tx_rows.append(
                (
                    user_id,
                    item["type"],
                    item["category"],
                    item["amount"],
                    item["description"],
                    item["date"],
                    "demo",
                )
            )
        if tx_rows:
            conn.executemany(
                """
                INSERT INTO transactions (user_id, type, category, amount, description, date, source)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                tx_rows,
            )
            inserted_tx = len(tx_rows)

        # Only set budget if user has not set one yet.
        if _get_user_budget(conn, user_id) == 0:
            conn.execute(
                """
                INSERT INTO budgets (user_id, monthly_budget, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO NOTHING
                """,
                (user_id, budget),
            )

        existing_goal_names = {
            r["name"].strip().lower()
            for r in conn.execute(
                "SELECT name FROM savings_goals WHERE user_id = ?", (user_id,)
            ).fetchall()
        }
        for g in goals:
            if g["name"].strip().lower() in existing_goal_names:
                continue
            conn.execute(
                """
                INSERT INTO savings_goals (user_id, name, target_amount, current_amount, target_date, source)
                VALUES (?, ?, ?, ?, ?, 'demo')
                """,
                (
                    user_id,
                    g["name"],
                    g["target_amount"],
                    g["current_amount"],
                    g["target_date"],
                ),
            )
            inserted_goals += 1

        for r in rules:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO category_rules (user_id, keyword, category, tx_type, source)
                VALUES (?, ?, ?, ?, 'demo')
                """,
                (user_id, r["keyword"], r["category"], r["tx_type"]),
            )
            inserted_rules += cur.rowcount

        conn.commit()

    flash(
        f"Demo data ready: added {inserted_tx} transactions, {inserted_goals} goals, and {inserted_rules} rules.",
        "success",
    )
    return redirect(url_for("dashboard", month=date.today().strftime("%Y-%m")))


@app.route("/demo/reset", methods=["POST"])
@login_required
def reset_demo_data() -> Any:
    """Safely remove demo rows only, or reset entire user data if explicitly confirmed."""
    if not _validate_csrf_if_form():
        flash("Invalid request token. Please refresh and try again.", "danger")
        return redirect(url_for("dashboard"))

    user_id = session["user_id"]
    reset_all = request.form.get("reset_all") == "1"

    with closing(get_db_connection()) as conn:
        if reset_all:
            tx_del = conn.execute(
                "DELETE FROM transactions WHERE user_id = ?", (user_id,)
            ).rowcount
            goals_del = conn.execute(
                "DELETE FROM savings_goals WHERE user_id = ?", (user_id,)
            ).rowcount
            rules_del = conn.execute(
                "DELETE FROM category_rules WHERE user_id = ?", (user_id,)
            ).rowcount
            conn.execute("DELETE FROM budgets WHERE user_id = ?", (user_id,))
            conn.commit()
            flash(
                f"Account data cleared: removed {tx_del} transactions, {goals_del} goals, {rules_del} rules, and budget.",
                "info",
            )
        else:
            tx_del = conn.execute(
                "DELETE FROM transactions WHERE user_id = ? AND source = 'demo'",
                (user_id,),
            ).rowcount
            goals_del = conn.execute(
                "DELETE FROM savings_goals WHERE user_id = ? AND source = 'demo'",
                (user_id,),
            ).rowcount
            rules_del = conn.execute(
                "DELETE FROM category_rules WHERE user_id = ? AND source = 'demo'",
                (user_id,),
            ).rowcount
            conn.commit()
            flash(
                f"Demo data cleared: removed {tx_del} demo transactions, {goals_del} demo goals, and {rules_del} demo rules.",
                "info",
            )

    return redirect(url_for("dashboard"))


# ---------------------------------------------------------------------------
# Charts & What-If API
# ---------------------------------------------------------------------------


@app.route("/api/charts", methods=["GET"])
@login_required
def api_charts() -> Any:
    """Return JSON datasets for category breakdown, 30-day trend, and What-If preview."""
    user_id = session["user_id"]
    selected_month = _parse_month_param(request.args.get("month"))
    today = date.today()
    start_day = today - timedelta(days=29)

    with closing(get_db_connection()) as conn:
        category_rows = conn.execute(
            """
            SELECT category, ROUND(SUM(amount), 2) AS total
            FROM transactions
            WHERE user_id = ? AND type = 'expense' AND date LIKE ?
            GROUP BY category
            ORDER BY total DESC
            """,
            (user_id, f"{selected_month}%"),
        ).fetchall()

        trend_rows = conn.execute(
            """
            SELECT date, type, ROUND(SUM(amount), 2) AS total
            FROM transactions
            WHERE user_id = ? AND date BETWEEN ? AND ?
            GROUP BY date, type
            ORDER BY date ASC
            """,
            (user_id, start_day.isoformat(), today.isoformat()),
        ).fetchall()

        income_row = conn.execute(
            """
            SELECT COALESCE(SUM(amount), 0) AS total
            FROM transactions
            WHERE user_id = ? AND type = 'income' AND date LIKE ?
            """,
            (user_id, f"{selected_month}%"),
        ).fetchone()
        monthly_budget = _get_user_budget(conn, user_id)

        goal_rows = conn.execute(
            "SELECT id, name, target_amount, current_amount, target_date, source FROM savings_goals WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        _, avg_goals_pct, _ = _enrich_goals(goal_rows, today=today)

        month_tx = conn.execute(
            """
            SELECT id, type, category, amount, description, date
            FROM transactions
            WHERE user_id = ? AND date LIKE ?
            """,
            (user_id, f"{selected_month}%"),
        ).fetchall()

    category_labels = [row["category"] for row in category_rows]
    category_values = [round(float(row["total"]), 2) for row in category_rows]
    category_total = round(sum(category_values), 2)
    monthly_income = round(float(income_row["total"]), 2) if income_row else 0.0
    category_map = dict(zip(category_labels, category_values))
    spikes = detect_spending_spikes(month_tx)
    merchants = extract_merchant_insights(month_tx, limit=8)
    health_score = compute_financial_health_score(
        monthly_income=monthly_income,
        monthly_expense=category_total,
        monthly_budget=monthly_budget,
        savings_rate=(
            round(((monthly_income - category_total) / monthly_income) * 100, 1)
            if monthly_income > 0
            else None
        ),
        category_totals=category_map,
        goals_progress_pct=avg_goals_pct,
        spike_count=len(spikes),
        recurring_total=0.0,
    )

    daily_expenses: dict[str, float] = {}
    daily_income: dict[str, float] = {}
    for row in trend_rows:
        if row["type"] == "expense":
            daily_expenses[row["date"]] = float(row["total"])
        else:
            daily_income[row["date"]] = float(row["total"])

    trend_dates: list[str] = []
    trend_labels: list[str] = []
    trend_expense_series: list[float] = []
    trend_income_series: list[float] = []

    for offset in range(30):
        day = start_day + timedelta(days=offset)
        day_iso = day.isoformat()
        trend_dates.append(day_iso)
        trend_labels.append(day.strftime("%b %d").replace(" 0", " "))
        trend_expense_series.append(round(daily_expenses.get(day_iso, 0.0), 2))
        trend_income_series.append(round(daily_income.get(day_iso, 0.0), 2))

    return jsonify(
        {
            "month": selected_month,
            "currency": CURRENCY_SYMBOL,
            "category_breakdown": {
                "labels": category_labels,
                "values": category_values,
                "total": category_total,
            },
            "daily_trend": {
                "dates": trend_dates,
                "labels": trend_labels,
                "expenses": trend_expense_series,
                "income": trend_income_series,
            },
            "what_if": {
                "income": monthly_income,
                "expense": category_total,
                "budget": monthly_budget,
                "categories": [
                    {"name": label, "amount": val}
                    for label, val in zip(category_labels, category_values)
                ],
                "base_health_score": health_score["score"],
            },
            "health_score": health_score,
            "merchants": merchants,
        }
    )


if __name__ == "__main__":
    debug_mode = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(debug=debug_mode)
