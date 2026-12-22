"""SpendSmart AI Flask web application.

Builds on the starter SQLite helpers (db.py), rule-based advisor
(ai_advisor.py), and Werkzeug session auth to provide full transaction CRUD,
budget tracking and alerts, filtering, weekly/monthly summaries, and a JSON
charts API for the responsive dashboard.
"""

import os
import secrets
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from functools import wraps
from typing import Any, Callable, Optional

from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from ai_advisor import analyze_monthly_expenses
from db import get_db_connection, init_db

app = Flask(__name__)

# Set SECRET_KEY in the environment for persistent sessions across restarts.
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

CURRENCY_SYMBOL = os.environ.get("CURRENCY_SYMBOL", "$")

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
    """Ensure base tables from db.py and the user budgets table exist."""
    init_db()
    with closing(get_db_connection()) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS budgets (
                user_id INTEGER PRIMARY KEY,
                monthly_budget REAL NOT NULL DEFAULT 0 CHECK (monthly_budget >= 0),
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            )
            """
        )
        conn.commit()


# Ensure database tables exist when the application starts.
init_app_tables()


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


def _get_user_budget(conn: sqlite3.Connection, user_id: int) -> float:
    """Fetch a user's monthly budget, defaulting to 0.0 when unset."""
    row = conn.execute(
        "SELECT monthly_budget FROM budgets WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    return round(float(row["monthly_budget"]), 2) if row else 0.0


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
    today = date.today()
    selected_month = _parse_month_param(request.args.get("month"))
    selected_category = request.args.get("category", "").strip()
    selected_type = request.args.get("type", "").strip().lower()

    if selected_category not in ALL_CATEGORIES:
        selected_category = ""
    if selected_type not in ("income", "expense"):
        selected_type = ""

    week_start = (today - timedelta(days=6)).isoformat()
    today_iso = today.isoformat()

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

        monthly_budget = _get_user_budget(conn, user_id)

        # All transactions for the selected month drive KPIs and AI tips.
        month_transactions = conn.execute(
            """
            SELECT id, type, category, amount, description, date
            FROM transactions
            WHERE user_id = ? AND date LIKE ?
            ORDER BY date DESC, id DESC
            """,
            (user_id, f"{selected_month}%"),
        ).fetchall()

        # Weekly expenses cover the rolling last 7 days including today.
        weekly_row = conn.execute(
            """
            SELECT COALESCE(SUM(amount), 0) AS total
            FROM transactions
            WHERE user_id = ? AND type = 'expense' AND date BETWEEN ? AND ?
            """,
            (user_id, week_start, today_iso),
        ).fetchone()
        weekly_expense = round(float(weekly_row["total"]), 2) if weekly_row else 0.0

        # Filtered history table query.
        filter_sql = """
            SELECT id, type, category, amount, description, date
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

    analysis = analyze_monthly_expenses(
        month_transactions,
        monthly_budget=monthly_budget if monthly_budget > 0 else None,
    )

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

    if _wants_json_response():
        return jsonify(
            {
                "month": selected_month,
                "user": {"id": user["id"], "name": user["name"], "email": user["email"]},
                "summary": {
                    "monthly_income": monthly_income,
                    "monthly_expense": monthly_expense,
                    "weekly_expense": weekly_expense,
                    "balance": balance,
                    "monthly_budget": monthly_budget,
                    "budget_used_pct": budget_used_pct,
                    "budget_remaining": budget_remaining,
                },
                "budget_alert": budget_alert,
                "analysis": analysis,
                "transaction_count": len(filtered_transactions),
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
        today_iso=today_iso,
        monthly_income=monthly_income,
        monthly_expense=monthly_expense,
        weekly_expense=weekly_expense,
        balance=balance,
        monthly_budget=monthly_budget,
        budget_used_pct=budget_used_pct,
        budget_remaining=budget_remaining,
        budget_alert=budget_alert,
        transactions=filtered_transactions,
        analysis=analysis,
    )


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
            INSERT INTO transactions (user_id, type, category, amount, description, date)
            VALUES (?, ?, ?, ?, ?, ?)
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


@app.route("/api/charts", methods=["GET"])
@login_required
def api_charts() -> Any:
    """Return JSON datasets for category breakdown and 30-day spending trend."""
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

    category_labels = [row["category"] for row in category_rows]
    category_values = [round(float(row["total"]), 2) for row in category_rows]
    category_total = round(sum(category_values), 2)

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
        }
    )


if __name__ == "__main__":
    debug_mode = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(debug=debug_mode)
