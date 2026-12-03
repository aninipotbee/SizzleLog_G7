import os
import re
import io
import csv
import math
import uuid
import html
import base64
import functools
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components
from dotenv import load_dotenv
from supabase import create_client


# =========================================================
# SIZZLELOG - BBQ BUSINESS MANAGEMENT SYSTEM
# Uses the existing Supabase tables. No tables are created or changed.
# =========================================================

load_dotenv(override=True)

st.set_page_config(
    page_title="SizzleLog",
    page_icon=next(
        (p for p in ("assets/logo.png", "assets/logo.ico") if Path(p).exists()),
        "🔥",
    ),
    layout="wide",
    initial_sidebar_state="expanded",
)

# Set to False to hide the "link a login to a profile" form on the Users page.
# Logins are created in the Supabase dashboard; this form only links an existing
# login to a SizzleLog profile (role + active status). Without it a new login
# cannot sign in.
SHOW_PROFILE_LINK = True

# The stand closes late. Anything recorded before 4:00 AM still belongs to the
# evening that started the day before.
BUSINESS_DAY_START_HOUR = 4
OPENING_HOUR = 18


@st.cache_resource(show_spinner=False)
def _build_css(file_path, mtime):
    with open(file_path, "r", encoding="utf-8") as file:
        return f"<style>{file.read()}</style>"


def load_css(file_path):
    st.markdown(_build_css(file_path, os.path.getmtime(file_path)), unsafe_allow_html=True)


load_css("assets/style.css")

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

if not SUPABASE_URL or not SUPABASE_KEY:
    st.error("Supabase credentials are missing. Check SUPABASE_URL and SUPABASE_KEY in your .env file.")
    st.stop()

try:
    base_supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
except Exception as exc:
    st.error(f"Could not initialize Supabase: {exc}")
    st.stop()


# ------------------------- SMALL HELPERS -------------------------

def money(value):
    try:
        amount = float(value or 0)
    except (ValueError, TypeError):
        amount = 0.0
    sign = "-" if amount < -0.005 else ""
    return f"{sign}₱{abs(amount):,.2f}"


def as_float(value):
    try:
        return float(value or 0)
    except (ValueError, TypeError):
        return 0.0


def pieces(n):
    n = int(n)
    return f"{n:,} piece" + ("" if n == 1 else "s")


def friendly_error(exc):
    """Turn a database/network error into a message the family can act on."""
    text = str(exc)
    low = text.lower()
    if "jwt" in low and "expired" in low:
        return "Your session expired. Log out and sign in again."
    if any(w in low for w in ("connecterror", "getaddrinfo", "timed out", "timeout", "network", "connection")):
        return "Can't reach the database. Check the internet connection and try again."
    if "row-level security" in low or "42501" in low:
        return "The database refused this change (security policy). Ask the owner to check the Supabase policies."
    return text


def parse_timestamp(value):
    """ISO timestamp text -> local naive datetime (or None)."""
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(text[:19])
        except ValueError:
            return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def fmt_time(value):
    stamp = value if isinstance(value, datetime) else parse_timestamp(value)
    return stamp.strftime("%I:%M %p").lstrip("0") if stamp else ""


def business_today():
    return (datetime.now() - timedelta(hours=BUSINESS_DAY_START_HOUR)).date()


def business_day_of(value):
    stamp = parse_timestamp(value)
    return (stamp - timedelta(hours=BUSINESS_DAY_START_HOUR)).date() if stamp else None


def _bound_iso(day):
    """Start of a business day as a timezone-aware ISO string (for database filters)."""
    return datetime.combine(day, dtime(BUSINESS_DAY_START_HOUR)).astimezone().isoformat()


def short_date(day):
    return f"{day:%b} {day.day}, {day.year}"

# ------------------------- DATABASE ACCESS -------------------------

CACHE_TTL = 5
PAGE_SIZE = 1000   # Supabase returns at most 1000 rows per request
IN_CHUNK = 150

TABLE_ORDER = {
    "sales": "sale_id", "sale_items": "sale_item_id", "preparations": "preparation_id",
    "leftovers": "leftover_id", "expenses": "expense_id", "products": "product_id",
    "item_categories": "category_id", "expense_categories": "expense_category_id",
    "app_user": "user_id",
}


class _TrackedQuery:
    """Passes everything to the Supabase builder, but clears the read cache after a write."""

    _WRITES = ("insert", "update", "delete", "upsert")

    def __init__(self, inner, writes=False):
        self._inner = inner
        self._writes = writes

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        if not callable(attr):
            return attr

        if name == "execute":
            def run(*args, **kwargs):
                result = attr(*args, **kwargs)
                if self._writes:
                    _cached_fetch.clear()
                return result
            return run

        def call(*args, **kwargs):
            out = attr(*args, **kwargs)
            if hasattr(out, "execute"):
                return _TrackedQuery(out, self._writes or name in self._WRITES)
            return out
        return call


class _TrackedClient:
    def __init__(self, client):
        self._client = client

    def table(self, name):
        return _TrackedQuery(self._client.table(name))

    def rpc(self, *args, **kwargs):
        return _TrackedQuery(self._client.rpc(*args, **kwargs), writes=True)

    def __getattr__(self, name):
        return getattr(self._client, name)


def get_db():
    client = st.session_state.get("supabase", base_supabase)
    if isinstance(client, _TrackedClient):
        return client
    return _TrackedClient(client)


def _fetch(table, columns, eq, in_col, in_vals, gte, lt):
    """Read every matching row (all pages), optionally filtered on the server."""
    chunks = [None]
    if in_col:
        values = list(in_vals)
        if not values:
            return []
        chunks = [values[i:i + IN_CHUNK] for i in range(0, len(values), IN_CHUNK)]
    order_col = TABLE_ORDER.get(table)
    rows = []
    for chunk in chunks:
        start = 0
        while True:
            q = get_db().table(table).select(columns)
            for key, value in eq:
                q = q.eq(key, value)
            if in_col:
                q = q.in_(in_col, chunk)
            for key, value in gte:
                q = q.gte(key, value)
            for key, value in lt:
                q = q.lt(key, value)
            if order_col:
                q = q.order(order_col)
            data = q.range(start, start + PAGE_SIZE - 1).execute().data or []
            rows.extend(data)
            if len(data) < PAGE_SIZE:
                break
            start += PAGE_SIZE
    return rows


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def _cached_fetch(table, columns, eq, in_col, in_vals, gte, lt, uid):
    return _fetch(table, columns, eq, in_col, in_vals, gte, lt)


def query_rows(table, columns="*", *, fresh=False, in_=None, gte=None, lt=None, **filters):
    """Read rows (all pages). Results are kept a few seconds; fresh=True always asks the database.

    in_=(column, values) keeps rows whose column is in values; gte/lt={column: value}.
    """
    eq = tuple(sorted(filters.items()))
    in_col, in_vals = (in_[0], tuple(sorted(set(in_[1])))) if in_ else (None, ())
    gte_t = tuple(sorted((gte or {}).items()))
    lt_t = tuple(sorted((lt or {}).items()))
    if fresh:
        return _fetch(table, columns, eq, in_col, in_vals, gte_t, lt_t)
    uid = str((st.session_state.get("user") or {}).get("user_id", ""))
    return _cached_fetch(table, columns, eq, in_col, in_vals, gte_t, lt_t, uid)


def ensure_fresh_session(client):
    """Refresh the login token shortly before it expires so a long evening never logs out."""
    try:
        session = client.auth.get_session()
        expires = getattr(session, "expires_at", None)
        if session and expires and expires - datetime.now().timestamp() < 300:
            client.auth.refresh_session()
    except Exception:
        pass
# ------------------------- BUSINESS DATA -------------------------

def get_categories():
    rows = query_rows("item_categories", "category_id, category_name")
    return [
        {"category_id": int(r["category_id"]), "category_name": (r["category_name"] or "").strip()}
        for r in rows
    ]


def get_products():
    return query_rows(
        "products",
        "product_id, category_id, item_description, selling_price, "
        "busy_day_leftovers_qty, non_busy_day_leftovers_qty, sales_status",
    )


def get_product_map():
    return {(int(p["category_id"]), int(p["product_id"])): p for p in get_products()}


def get_preparations(day, fresh=False):
    return query_rows(
        "preparations",
        "preparation_id, category_id, product_id, prepared_date, quantity_prepared, notes",
        fresh=fresh,
        prepared_date=day.isoformat(),
    )


def get_sold_quantities(preparation_ids, fresh=False):
    ids = [int(i) for i in preparation_ids]
    if not ids:
        return {}
    rows = query_rows("sale_items", "preparation_id, quantity_sold", fresh=fresh,
                      in_=("preparation_id", ids))
    totals = {}
    for row in rows:
        pid = int(row["preparation_id"])
        totals[pid] = totals.get(pid, 0) + int(row["quantity_sold"])
    return totals


def get_leftover_map(preparation_ids, fresh=False):
    ids = [int(i) for i in preparation_ids]
    if not ids:
        return {}
    rows = query_rows(
        "leftovers", "leftover_id, preparation_id, quantity_remaining, recorded_at, notes",
        fresh=fresh, in_=("preparation_id", ids),
    )
    return {int(r["preparation_id"]): r for r in rows}


def get_user_names():
    try:
        rows = query_rows("app_user", "user_id, full_name, username")
    except Exception:
        return {}
    return {
        str(r["user_id"]): (r.get("full_name") or r.get("username") or "Unknown")
        for r in rows
    }


def get_sales(start=None, end=None, cashier_id=None):
    """Sales header rows for business days start..end (inclusive). None = no limit."""
    gte = {"sale_datetime": _bound_iso(start)} if start else None
    lt = {"sale_datetime": _bound_iso(end + timedelta(days=1))} if end else None
    filters = {"recorded_by": cashier_id} if cashier_id else {}
    return query_rows(
        "sales", "sale_id, sale_datetime, payment_method, notes, recorded_by",
        gte=gte, lt=lt, **filters,
    )


def get_sale_items(sale_ids):
    ids = [int(i) for i in sale_ids]
    if not ids:
        return []
    return query_rows(
        "sale_items", "sale_id, preparation_id, quantity_sold, unit_price",
        in_=("sale_id", ids),
    )


def get_expenses(start=None, end=None):
    gte = {"expense_date": start.isoformat()} if start else None
    lt = {"expense_date": (end + timedelta(days=1)).isoformat()} if end else None
    return query_rows(
        "expenses",
        "expense_id, expense_category_id, expense_date, amount, description, recorded_by, created_at",
        gte=gte, lt=lt,
    )


def get_sale_lines(start=None, end=None, cashier_id=None):
    """One dict per product line of every sale in the range (newest first)."""
    sales = get_sales(start, end, cashier_id)
    if not sales:
        return []
    sale_lookup = {int(s["sale_id"]): s for s in sales}
    items = get_sale_items(sale_lookup.keys())
    prep_ids = {int(i["preparation_id"]) for i in items}
    preps = query_rows(
        "preparations", "preparation_id, category_id, product_id, prepared_date",
        in_=("preparation_id", prep_ids),
    ) if prep_ids else []
    prep_lookup = {int(p["preparation_id"]): p for p in preps}
    product_map = get_product_map()
    category_names = {c["category_id"]: c["category_name"] for c in get_categories()}
    cashiers = get_user_names()

    lines = []
    for item in items:
        sale = sale_lookup.get(int(item["sale_id"]))
        if sale is None:
            continue
        prep = prep_lookup.get(int(item["preparation_id"]))
        key = (int(prep["category_id"]), int(prep["product_id"])) if prep else None
        product = product_map.get(key, {}) if key else {}
        quantity = int(item["quantity_sold"])
        price = as_float(item["unit_price"])
        stamp = parse_timestamp(sale.get("sale_datetime"))
        lines.append({
            "sale_id": int(sale["sale_id"]),
            "sale_datetime": str(sale.get("sale_datetime") or ""),
            "time": stamp,
            "day": business_day_of(sale.get("sale_datetime")),
            "payment": sale.get("payment_method") or "Cash",
            "notes": sale.get("notes") or "",
            "cashier": cashiers.get(str(sale.get("recorded_by")), "Unknown"),
            "preparation_id": int(item["preparation_id"]),
            "category": category_names.get(key[0], "Unknown") if key else "Unknown",
            "product": product.get("item_description", "Product no longer available"),
            "quantity": quantity,
            "unit_price": price,
            "subtotal": quantity * price,
        })
    lines.sort(key=lambda l: (l["sale_datetime"], l["sale_id"]), reverse=True)
    return lines


PERIOD_OPTIONS = ["Today", "This Week", "This Month", "All Time"]


def period_range(label, today=None):
    """(start_date, end_date) for a period label; (None, None) means all time."""
    today = today or business_today()
    if label == "Today":
        return today, today
    if label == "This Week":
        return today - timedelta(days=today.weekday()), today
    if label == "This Month":
        return today.replace(day=1), today
    return None, None


def get_financials(start=None, end=None):
    """Sales, expenses and net earnings for a range. Net = total sales - total expenses."""
    sales = get_sales(start, end)
    items = get_sale_items([s["sale_id"] for s in sales])
    expenses = get_expenses(start, end)
    sales_total = sum(int(i["quantity_sold"]) * as_float(i["unit_price"]) for i in items)
    expenses_total = sum(as_float(e["amount"]) for e in expenses)
    return {
        "sales_total": sales_total,
        "expenses_total": expenses_total,
        "net": sales_total - expenses_total,
        "transactions": len(sales),
        "units_sold": sum(int(i["quantity_sold"]) for i in items),
        "expense_count": len(expenses),
        }

# ------------------------- STOCK -------------------------

def stock_level(prepared, remaining):
    """Sold out at 0; Low at 3 pieces or 20% of what was prepared, whichever is more."""
    if remaining <= 0:
        return "Sold out"
    if remaining <= max(3, math.ceil(prepared * 0.2)):
        return "Low"
    return "In stock"


def get_stock(day, fresh=False):
    """One row per prepared product for a business day: prepared, sold, remaining, closing."""
    preps = get_preparations(day, fresh)
    ids = [int(p["preparation_id"]) for p in preps]
    sold = get_sold_quantities(ids, fresh)
    left = get_leftover_map(ids, fresh)
    product_map = get_product_map()
    category_names = {c["category_id"]: c["category_name"] for c in get_categories()}

    rows = []
    for p in preps:
        pid = int(p["preparation_id"])
        key = (int(p["category_id"]), int(p["product_id"]))
        product = product_map.get(key, {})
        prepared = int(p["quantity_prepared"])
        sold_qty = sold.get(pid, 0)
        remaining = prepared - sold_qty
        closing = left.get(pid)
        rows.append({
            "preparation_id": pid,
            "key": key,
            "category": category_names.get(key[0], "Uncategorized"),
            "name": product.get("item_description", f"Product {key[1]}"),
            "price": as_float(product.get("selling_price")),
            "prepared": prepared,
            "sold": sold_qty,
            "remaining": remaining,
            "closed": closing is not None,
            "leftover_id": closing["leftover_id"] if closing else None,
            "counted": int(closing["quantity_remaining"]) if closing else None,
            "closing_note": (closing or {}).get("notes"),
            "level": stock_level(prepared, remaining),
        })
    rows.sort(key=lambda r: (r["category"].lower(), r["name"].lower()))
    return rows


def get_history(day, lookback_days=21, per_product=7):
    """Recent preparations per product before `day`: {(cat, prod): [newest first]}."""
    rows = query_rows(
        "preparations",
        "preparation_id, category_id, product_id, prepared_date, quantity_prepared",
        gte={"prepared_date": (day - timedelta(days=lookback_days)).isoformat()},
        lt={"prepared_date": day.isoformat()},
    )
    ids = [int(r["preparation_id"]) for r in rows]
    sold = get_sold_quantities(ids)
    history = {}
    for r in sorted(rows, key=lambda r: str(r["prepared_date"]), reverse=True):
        key = (int(r["category_id"]), int(r["product_id"]))
        entries = history.setdefault(key, [])
        if len(entries) < per_product:
            entries.append({
                "date": str(r["prepared_date"])[:10],
                "prepared": int(r["quantity_prepared"]),
                "sold": sold.get(int(r["preparation_id"]), 0),
            })
    return history


DAY_TYPES = {"Normal day": 1.0, "Slow day (rain)": 0.7, "Busy day": 1.2}


def suggest_quantity(entries, factor=1.0):
    """Average demand over recent days (+10% buffer), scaled for the kind of day.

    A day the product sold out counts as 15% more demand, because sales were cut off.
    """
    if not entries:
        return None
    demand = [e["sold"] * (1.15 if e["sold"] >= e["prepared"] > 0 else 1.0) for e in entries]
    avg = sum(demand) / len(demand)
    if avg <= 0:
        return None
    return max(1, math.ceil(avg * 1.1 * factor))

# ------------------------- CSV -------------------------

def to_csv(rows):
    """List of dicts -> CSV text that opens cleanly in Excel."""
    if not rows:
        return ""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)
    return "\ufeff" + buffer.getvalue()

# ------------------------- UI HELPERS -------------------------

def _alert(fn, message, icon):
    try:
        fn(message, icon=icon)
    except TypeError:
        fn(message)


def ok(message):
    _alert(st.success, message, ":material/check_circle:")


def warn(message):
    _alert(st.warning, message, ":material/warning:")


def fail(message):
    _alert(st.error, message, ":material/error:")


def note(message):
    _alert(st.info, message, ":material/info:")


def flash(message):
    """Show a success message on the next page load (survives st.rerun())."""
    st.session_state["flash"] = message


def flash_error(message):
    st.session_state["flash_error"] = message


def page_header(heading, subtitle=None):
    st.title(heading)
    if subtitle:
        st.caption(subtitle)
    message = st.session_state.pop("flash", None)
    if message:
        ok(message)
    problem = st.session_state.pop("flash_error", None)
    if problem:
        fail(problem)


def require_owner(user):
    if user.get("role") != "owner":
        warn("This page is for the owner only.")
        return False
    return True


def go_to_page(page_name):
    st.session_state["selected_page"] = page_name


def columns_centered(spec):
    try:
        return st.columns(spec, vertical_alignment="center")
    except TypeError:
        return st.columns(spec)


def delete_row(table, match, what):
    """Delete rows matching {column: value}. Returns (ok, error_message).

    Row-level security can block a delete WITHOUT raising an error (it returns no
    rows), so an empty result is reported instead of a false "deleted".
    """
    q = get_db().table(table).delete()
    for column, value in match.items():
        q = q.eq(column, value)
    try:
        result = q.execute()
    except Exception as exc:
        return False, f"Could not delete {what}: {friendly_error(exc)}"
    if not (result.data or []):
        return False, (
            "Nothing was deleted. The record may already be gone, or the delete policy "
            f"(row-level security) on the '{table}' table in Supabase does not allow it."
        )
    return True, ""


def delete_panel(key, heading, options, caption, button_label="Delete"):
    """Collapsed section: pick a record, tick the box, press the button.

    options = {label shown: value}. Returns the chosen value only on the run where
    the button is pressed with the box ticked, otherwise None.
    """
    with st.expander(heading, expanded=False):
        st.caption(caption)
        labels = list(options.keys())
        if len(labels) == 1:
            label = labels[0]
            st.markdown(f"**{label}**")
        else:
            label = st.selectbox("Choose a record", labels, key=f"{key}_pick")
        sure = st.checkbox("Yes, I am sure. This cannot be undone.", key=f"{key}_sure")
        clicked = st.button(button_label, key=f"{key}_btn", disabled=not sure)
    if clicked and sure:
        st.session_state.pop(f"{key}_sure", None)
        return options[label]
    return None


def load_profile(auth_user_id):
    result = (
        get_db().table("app_user").select("*")
        .eq("user_id", str(auth_user_id)).limit(1).execute()
    )
    profiles = result.data or []
    if not profiles:
        return None
    profile = profiles[0]
    return profile if profile.get("is_active") else None


@functools.lru_cache(maxsize=None)
def file_to_data_uri(path_str, mime_type):
    file_path = Path(path_str)
    if not file_path.exists():
        return None
    return f"data:{mime_type};base64,{base64.b64encode(file_path.read_bytes()).decode('utf-8')}"


def _find_logo_uri():
    for name, mime in (("assets/logo.png", "image/png"), ("assets/logo.ico", "image/x-icon")):
        uri = file_to_data_uri(name, mime)
        if uri:
            return uri
    return None


LOGO_URI = _find_logo_uri()


def logo_img(css_class="brand-logo", height=34):
    if not LOGO_URI:
        return ""
    return f'<img src="{LOGO_URI}" alt="" class="{css_class}" style="height:{height}px" />'


ROLE_LABELS = {"owner": "Owner", "cashier": "Helper", "helper": "Helper"}

# ------------------------- LOGIN -------------------------

if "user" not in st.session_state:
    left, center, right = st.columns([1, 1.2, 1])
    with center:
        with st.form("login_form"):
            st.markdown(
                f'<div class="login-head">{logo_img("login-logo-img", 64)}'
                '<h1 class="login-title">SizzleLog</h1>'
                '<p class="login-sub">Sign in to continue</p></div>',
                unsafe_allow_html=True,
            )
            email = st.text_input("Email", placeholder="name@example.com")
            password = st.text_input("Password", type="password", placeholder="Your password")
            submitted = st.form_submit_button("Sign in", type="primary", use_container_width=True)
            st.markdown(
                '<p class="login-foot">Forgot your password or need an account? Ask the owner.</p>',
                unsafe_allow_html=True,
            )

        if submitted:
            if not email.strip() or not password:
                warn("Enter your email and password.")
            else:
                try:
                    auth_response = base_supabase.auth.sign_in_with_password(
                        {"email": email.strip(), "password": password}
                    )
                    auth_user = auth_response.user
                    if not auth_user:
                        fail("Sign in failed. Check your email and password.")
                    else:
                        st.session_state["supabase"] = base_supabase
                        profile = load_profile(auth_user.id)
                        if not profile:
                            base_supabase.auth.sign_out()
                            st.session_state.pop("supabase", None)
                            fail("This login has no active SizzleLog profile. Ask the owner to set it up.")
                        else:
                            st.session_state["user"] = profile
                            st.rerun()
                except Exception as exc:
                    message = friendly_error(exc)
                    if "invalid login" in message.lower():
                        message = "Sign in failed. Check your email and password."
                    fail(message)

    st.stop()

# ------------------------- AUTHENTICATED APP -------------------------

user = st.session_state["user"]
db = get_db()
st.session_state["supabase"] = db
ensure_fresh_session(db)

if not user.get("is_active", False):
    fail("This account is inactive. Contact the owner.")
    st.session_state.clear()
    st.rerun()

role = user.get("role", "")
is_owner = role == "owner"
display_name = user.get("full_name") or user.get("username") or "SizzleLog user"
role_label = ROLE_LABELS.get(role, role.capitalize())

if is_owner:
    NAV_GROUPS = [
        ("Home", ["Overview"]),
        ("Daily routine", ["Preparation", "Sales", "Leftovers", "Expenses"]),
        ("Reports", ["Reports"]),
        ("Manage", ["Products", "User Management"]),
    ]
else:
    NAV_GROUPS = [("Helper", ["Sales", "My Transactions"])]

pages = [p for _, group_pages in NAV_GROUPS for p in group_pages]
if st.session_state.get("selected_page") not in pages:
    st.session_state["selected_page"] = pages[0]

PAGE_TITLES = {
    "Overview": "Home",
    "Preparation": "Prepare Stock",
    "Sales": "Sales" if is_owner else "Sales Counter",
    "Leftovers": "Close Stock",
    "Expenses": "Expenses",
    "Reports": "Reports",
    "Products": "Products",
    "User Management": "Users",
    "My Transactions": "My Transactions",
}

NAV_ICONS = {
    "Overview": ":material/home:",
    "Sales": ":material/point_of_sale:",
    "Preparation": ":material/local_fire_department:",
    "Leftovers": ":material/inventory_2:",
    "Expenses": ":material/payments:",
    "Reports": ":material/bar_chart:",
    "Products": ":material/sell:",
    "User Management": ":material/group:",
    "My Transactions": ":material/receipt_long:",
}


def sidebar_button(label, icon=None, **kwargs):
    try:
        return st.button(label, icon=icon, **kwargs)
    except TypeError:
        return st.button(label, **kwargs)


with st.sidebar:
    st.markdown(
        f'<div class="side-brand">{logo_img("side-logo", 36)}<span>SizzleLog</span></div>',
        unsafe_allow_html=True,
    )
    initial = html.escape(str(display_name).strip()[:1].upper() or "S")
    st.markdown(
        f'<div class="side-user"><div class="side-avatar">{initial}</div><div>'
        f'<div class="side-user-name">{html.escape(str(display_name))}</div>'
        f'<div class="side-user-role">{html.escape(role_label)}</div></div></div>',
        unsafe_allow_html=True,
    )

    for group_label, group_pages in NAV_GROUPS:
        st.markdown(f'<div class="side-nav-label">{group_label}</div>', unsafe_allow_html=True)
        for page_name in group_pages:
            sidebar_button(
                PAGE_TITLES[page_name],
                icon=NAV_ICONS.get(page_name),
                key=f"nav_{page_name}",
                use_container_width=True,
                type="primary" if st.session_state.get("selected_page") == page_name else "secondary",
                on_click=go_to_page,
                args=(page_name,),
            )

    selected_page = st.session_state["selected_page"]
    st.markdown('<div class="side-nav-label">Account</div>', unsafe_allow_html=True)
    if sidebar_button("Log out", icon=":material/logout:", key="nav_logout", use_container_width=True):
        try:
            db.auth.sign_out()
        except Exception:
            pass
        st.session_state.clear()
        st.rerun()

# ------------------------- LIVE BLOCKS (OVERVIEW) -------------------------

def live_fragment(run_every):
    """Auto-refreshing block (Streamlit 1.37+). Falls back to a normal block on older versions."""
    def wrap(func):
        fragment = getattr(st, "fragment", None)
        if fragment is None:
            return func
        try:
            return fragment(run_every=run_every)(func)
        except TypeError:
            return func
    return wrap


def stock_alerts(stock):
    """Sold-out and low-stock messages for the open products."""
    open_rows = [r for r in stock if not r["closed"]]
    sold_out = [r["name"] for r in open_rows if r["level"] == "Sold out"]
    low = [f'{r["name"]} ({r["remaining"]} left)' for r in open_rows if r["level"] == "Low"]
    if sold_out:
        warn("Sold out: " + ", ".join(sold_out) + ".")
    if low:
        note("Running low: " + ", ".join(low) + ".")


@live_fragment(5)
def stock_watch():
    """What is left on the table right now. Re-reads the database every 5 seconds."""
    try:
        stock = get_stock(business_today())
    except Exception as exc:
        fail(f"Could not load stock: {friendly_error(exc)}")
        return
    st.subheader("Stock right now")
    if not stock:
        st.caption("Nothing prepared today yet.")
        return
    stock_alerts(stock)
    st.dataframe(
        [
            {
                "Product": r["name"],
                "Prepared": r["prepared"],
                "Sold": r["sold"],
                "Left": max(r["remaining"], 0),
                "Status": "Closed" if r["closed"] else r["level"],
            }
            for r in stock
        ],
        use_container_width=True,
        hide_index=True,
    )
    st.caption(f"Updated {datetime.now().strftime('%I:%M:%S %p').lstrip('0')}. Refreshes every 5 seconds.")


@live_fragment(5)
def business_summary():
    """Total Sales, Total Expenses and Net Earnings. Re-reads the database every 5 seconds."""
    period = st.radio(
        "Period", PERIOD_OPTIONS, horizontal=True, key="overview_period",
        label_visibility="collapsed",
    )
    start, end = period_range(period)
    try:
        totals = get_financials(start, end)
    except Exception as exc:
        fail(f"Could not load the business summary: {friendly_error(exc)}")
        return

    net = totals["net"]
    m1, m2, m3 = st.columns(3)
    m1.metric("Total sales", money(totals["sales_total"]))
    m2.metric("Total expenses", money(totals["expenses_total"]))
    m3.metric("Net earnings (profit)" if net >= 0 else "Net earnings (loss)", money(net))

    n1, n2, n3 = st.columns(3)
    n1.metric("Transactions", f"{totals['transactions']:,}")
    n2.metric("Pieces sold", f"{totals['units_sold']:,}")
    n3.metric("Expense entries", f"{totals['expense_count']:,}")
    st.caption("Net earnings = total sales − total expenses. Only as complete as the expenses you log.")


# ------------------------- PAGE HELPERS -------------------------

def render_sales_breakdown():
    """Owner view: which products sold, how many, at what price, and when."""
    import pandas as pd

    f1, f2 = st.columns([2, 1])
    with f1:
        chosen_date = st.date_input("Business date", value=business_today(), key="sales_breakdown_date")
    with f2:
        st.write("")
        show_all = st.checkbox("Show all dates", key="sales_breakdown_all")

    try:
        lines = get_sale_lines(None, None) if show_all else get_sale_lines(chosen_date, chosen_date)
    except Exception as exc:
        fail(f"Could not load sales details: {friendly_error(exc)}")
        return

    scope_text = "all dates" if show_all else short_date(chosen_date)
    if not lines:
        note(f"No sales were recorded for {scope_text}.")
        return

    total_sales = sum(l["subtotal"] for l in lines)
    total_units = sum(l["quantity"] for l in lines)
    transactions = len({l["sale_id"] for l in lines})

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Total sales", money(total_sales))
    m2.metric("Transactions", f"{transactions:,}")
    m3.metric("Pieces sold", f"{total_units:,}")
    m4.metric("Average sale", money(total_sales / transactions))

    st.subheader("Pieces sold per product")
    per_product = {}
    for l in lines:
        entry = per_product.setdefault(
            (l["category"], l["product"]), {"units": 0, "revenue": 0.0, "sales": set()})
        entry["units"] += l["quantity"]
        entry["revenue"] += l["subtotal"]
        entry["sales"].add(l["sale_id"])

    product_rows = sorted(
        (
            {
                "Category": category,
                "Product": product,
                "Pieces sold": data["units"],
                "Average price": data["revenue"] / data["units"] if data["units"] else 0.0,
                "Sales": data["revenue"],
                "Receipts": len(data["sales"]),
            }
            for (category, product), data in per_product.items()
        ),
        key=lambda r: (-r["Pieces sold"], r["Product"]),
    )
    st.dataframe(
        product_rows, use_container_width=True, hide_index=True,
        column_config={
            "Average price": st.column_config.NumberColumn(format="₱%.2f"),
            "Sales": st.column_config.NumberColumn(format="₱%.2f"),
        },
    )
    chart_frame = pd.DataFrame(
        {"Pieces sold": [r["Pieces sold"] for r in product_rows]},
        index=[r["Product"] for r in product_rows],
    )
    try:
        st.bar_chart(chart_frame, color="#A8141C")
    except TypeError:
        st.bar_chart(chart_frame)

    st.subheader("Every item sold")
    st.caption("Each product line from each receipt, newest first.")
    time_format = "%I:%M %p" if not show_all else "%b %d, %I:%M %p"
    st.dataframe(
        [
            {
                "Time": l["time"].strftime(time_format).lstrip("0") if l["time"] else l["sale_datetime"][:16],
                "Receipt": l["sale_id"],
                "Product": l["product"],
                "Qty": l["quantity"],
                "Unit price": l["unit_price"],
                "Subtotal": l["subtotal"],
                "Helper": l["cashier"],
            }
            for l in lines
        ],
        use_container_width=True, hide_index=True,
        column_config={
            "Unit price": st.column_config.NumberColumn(format="₱%.2f"),
            "Subtotal": st.column_config.NumberColumn(format="₱%.2f"),
        },
    )

    # ---- void a wrong sale (owner only) ----
    receipts = {}
    for l in lines:
        r = receipts.setdefault(l["sale_id"], {"time": l["time"], "total": 0.0, "cashier": l["cashier"]})
        r["total"] += l["subtotal"]
    void_options = {
        f'Receipt #{sid} · {fmt_time(r["time"])} · {money(r["total"])} · {r["cashier"]}': sid
        for sid, r in sorted(receipts.items(), reverse=True)[:60]
    }
    picked = delete_panel(
        "void_sale", "Cancel a sale made by mistake", void_options,
        "Removes the whole receipt and puts its pieces back in stock. Shows the 60 newest receipts in this view.",
        button_label="Cancel this sale",
    )
    if picked:
        try:
            get_db().table("sale_items").delete().eq("sale_id", picked).execute()
        except Exception as exc:
            fail(f"Could not cancel the sale: {friendly_error(exc)}")
        else:
            done, message = delete_row("sales", {"sale_id": picked}, "the sale")
            if done:
                flash(f"Receipt #{picked} was cancelled and its pieces are back in stock.")
                st.rerun()
            else:
                fail(message)

# ---- Sales Counter: cart actions (callbacks run before the page redraws, so one tap = one refresh) ----

def add_to_cart(prep_id, name, category, price, stock):
    cart = st.session_state.setdefault("cart", {})
    current = int(cart.get(prep_id, {}).get("quantity", 0))
    if current < stock:
        cart[prep_id] = {
            "preparation_id": prep_id, "name": name, "category": category,
            "unit_price": price, "quantity": current + 1,
        }
    st.session_state.pop("just_sold", None)


def change_cart_qty(prep_id, delta, stock):
    cart = st.session_state.setdefault("cart", {})
    item = cart.get(prep_id)
    if not item:
        return
    new_qty = min(int(item["quantity"]) + delta, stock)
    if new_qty <= 0:
        cart.pop(prep_id, None)
    else:
        item["quantity"] = new_qty


def remove_from_cart(prep_id):
    st.session_state.setdefault("cart", {}).pop(prep_id, None)


def clear_cart():
    st.session_state["cart"] = {}


def set_category(category):
    st.session_state["pos_category_filter"] = category


def set_cash(cash_key, amount):
    st.session_state[cash_key] = float(amount)


def receipt_html(receipt):
    rows = "".join(
        f'<tr><td>{html.escape(i["name"])}</td><td class="n">{i["quantity"]}</td>'
        f'<td class="n">{money(i["unit_price"])}</td><td class="n">{money(i["subtotal"])}</td></tr>'
        for i in receipt["items"]
    )
    return f"""
    <div style="font-family:Arial,Helvetica,sans-serif;max-width:340px;margin:0 auto;color:#1A1A1A">
      <style>
        td,th{{padding:4px 2px;font-size:14px;text-align:left}} .n{{text-align:right}}
        table{{width:100%;border-collapse:collapse}} hr{{border:0;border-top:1px dashed #1A1A1A}}
        button{{width:100%;min-height:48px;margin-top:10px;font-size:16px;font-weight:600;
               background:#A8141C;color:#fff;border:0;border-radius:6px;cursor:pointer}}
        @media print{{button{{display:none}}}}
      </style>
      <h3 style="margin:0;text-align:center">SizzleLog</h3>
      <p style="margin:2px 0 8px;text-align:center;font-size:13px">Sales receipt #{receipt["sale_id"]}<br>
        {html.escape(receipt["date"])}<br>Helper: {html.escape(str(receipt["cashier"]))}</p>
      <hr>
      <table><tr><th>Item</th><th class="n">Qty</th><th class="n">Price</th><th class="n">Total</th></tr>{rows}</table>
      <hr>
      <table>
        <tr><td><b>Total</b></td><td class="n"><b>{money(receipt["total"])}</b></td></tr>
        <tr><td>Cash received</td><td class="n">{money(receipt["cash"])}</td></tr>
        <tr><td>Change</td><td class="n">{money(receipt["change"])}</td></tr>
      </table>
      <p style="text-align:center;font-size:13px">Thank you for your purchase!</p>
      <button onclick="window.print()">Print receipt</button>
    </div>
    """


def save_prepared_quantity(widget_key, date_iso, category_id, product_id, prep_id, sold, saved, name):
    """on_change handler for Prepare Stock rows: saves one product's quantity immediately."""
    new_qty = int(st.session_state.get(widget_key) or 0)
    if new_qty == saved:
        return
    try:
        if new_qty < sold:
            raise ValueError(
                f"{pieces(sold)} of {name} were already sold, so the quantity can't go below {sold}.")
        if prep_id is None:
            if new_qty > 0:
                get_db().table("preparations").insert({
                    "category_id": category_id,
                    "product_id": product_id,
                    "prepared_date": date_iso,
                    "quantity_prepared": new_qty,
                    "recorded_by": st.session_state["user"]["user_id"],
                }).execute()
        elif new_qty == 0:
            done, message = delete_row("preparations", {"preparation_id": prep_id}, "the preparation record")
            if not done:
                raise ValueError(message)
        else:
            get_db().table("preparations").update(
                {"quantity_prepared": new_qty}).eq("preparation_id", prep_id).execute()
        flash(f"{name}: " + ("cleared." if new_qty == 0 else f"{new_qty} prepared."))
    except Exception as exc:
        st.session_state[widget_key] = saved
        flash_error(f"Could not save {name}: {friendly_error(exc)}")


def bulk_prepare(day, rows, message):
    """Insert several preparation records at once (products with no record yet)."""
    try:
        get_db().table("preparations").insert([
            {
                "category_id": r["category_id"], "product_id": r["product_id"],
                "prepared_date": day.isoformat(), "quantity_prepared": int(r["qty"]),
                "recorded_by": st.session_state["user"]["user_id"],
            }
            for r in rows
        ]).execute()
        flash(message)
    except Exception as exc:
        flash_error(f"Could not save the quantities: {friendly_error(exc)}")

# ------------------------- OVERVIEW -------------------------

if selected_page == "Overview":
    today = business_today()
    yesterday = today - timedelta(days=1)
    now_hour = datetime.now().hour

    page_header("Home", f"{datetime.now():%A, %B} {datetime.now().day}, {datetime.now().year}")

    try:
        stock = get_stock(today)
        expenses_today = get_expenses(today, today)
    except Exception as exc:
        fail(f"Could not load today's records: {friendly_error(exc)}")
        st.stop()

    all_closed = bool(stock) and all(r["closed"] for r in stock)
    closed_count = sum(1 for r in stock if r["closed"])

    if not stock:
        warn("Today's stock is not prepared yet. The Sales Counter cannot sell anything until it is.")
        next_page, next_label = "Preparation", "Prepare today's stock"
    elif all_closed:
        ok("Stock is closed for today.")
        if not expenses_today:
            next_page, next_label = "Expenses", "Log today's expenses"
        else:
            next_page, next_label = "Leftovers", "Review today's closing summary"
    elif now_hour < OPENING_HOUR or now_hour < BUSINESS_DAY_START_HOUR:
        note("Stock is prepared. Sales open at 6:00 PM.")
        next_page, next_label = "Sales", "Review today's sales"
    else:
        note("Open for sales. Close the stock when you stop selling.")
        next_page, next_label = "Leftovers", "Close stock"

    st.button(next_label, key="overview_next_step", type="primary",
              on_click=go_to_page, args=(next_page,))

    stock_watch()

    st.subheader("Business summary")
    business_summary()

    st.subheader("Today's routine")
    c1, c2, c3 = st.columns(3)
    with c1:
        with st.container(border=True):
            st.markdown("**1. Prepare stock**")
            st.metric("Products prepared", f"{len(stock)}")
            st.caption(f"{sum(r['prepared'] for r in stock):,} pieces in total" if stock else "Not started")
            st.button("Open Prepare Stock", key="overview_preparation", use_container_width=True,
                      on_click=go_to_page, args=("Preparation",))
    with c2:
        with st.container(border=True):
            st.markdown("**2. Sell**")
            st.metric("Pieces sold", f"{sum(r['sold'] for r in stock):,}")
            st.caption(f"{sum(max(r['remaining'], 0) for r in stock):,} pieces still to sell")
            st.button("Open Sales", key="overview_sales", use_container_width=True,
                      on_click=go_to_page, args=("Sales",))
    with c3:
        with st.container(border=True):
            st.markdown("**3. Close stock**")
            st.metric("Products closed", f"{closed_count} of {len(stock)}")
            st.caption("All closed" if all_closed else ("Waiting for stock" if not stock else "Still open"))
            st.button("Open Close Stock", key="overview_closing", use_container_width=True,
                      on_click=go_to_page, args=("Leftovers",))

    st.button("Log an expense", key="overview_expenses", on_click=go_to_page, args=("Expenses",))

    # ---- best sellers this week ----
    week_start = today - timedelta(days=today.weekday())
    try:
        week_lines = get_sale_lines(week_start, today)
        previous = get_financials(yesterday, yesterday)
    except Exception as exc:
        fail(f"Could not load weekly figures: {friendly_error(exc)}")
        st.stop()

    st.subheader("Best sellers this week")
    if not week_lines:
        st.caption("No sales yet this week.")
    else:
        by_product = {}
        for l in week_lines:
            row = by_product.setdefault(l["product"], {"Product": l["product"], "Pieces sold": 0, "Sales": 0.0})
            row["Pieces sold"] += l["quantity"]
            row["Sales"] += l["subtotal"]
        top = sorted(by_product.values(), key=lambda r: -r["Pieces sold"])[:5]
        st.dataframe(
            top, use_container_width=True, hide_index=True,
            column_config={"Sales": st.column_config.NumberColumn(format="₱%.2f")},
        )

    with st.expander(f"Previous business day ({short_date(yesterday)})"):
        y1, y2, y3, y4 = st.columns(4)
        y1.metric("Sales", money(previous["sales_total"]))
        y2.metric("Expenses", money(previous["expenses_total"]))
        y3.metric("Net earnings", money(previous["net"]))
        y4.metric("Pieces sold", f"{previous['units_sold']:,}")
        if not previous["transactions"] and not previous["expense_count"]:
            st.caption("No sales or expenses were recorded.")

# ------------------------- SALES -------------------------

elif selected_page == "Sales":
    owner_view = (
        st.session_state.get("owner_sales_view", "Sales Breakdown") if is_owner else "Sales Counter"
    )
    if owner_view == "Sales Breakdown":
        page_header("Sales", "See which products sold, how many, at what price and when.")
    else:
        page_header("Sales Counter", "Tap a product to add it to the order. Payment is cash only.")

    if is_owner:
        st.radio("View", ["Sales Breakdown", "Sales Counter"], horizontal=True,
                 key="owner_sales_view", label_visibility="collapsed")
        if owner_view == "Sales Breakdown":
            render_sales_breakdown()
            st.stop()

    today = business_today()
    try:
        stock = get_stock(today)
    except Exception as exc:
        fail(f"Could not load today's stock: {friendly_error(exc)}")
        st.stop()

    open_rows = [r for r in stock if not r["closed"]]
    day_closed = bool(stock) and not open_rows
    cart = st.session_state.setdefault("cart", {})
    stock_by_id = {r["preparation_id"]: r for r in open_rows}

    # Drop cart lines whose product was closed or removed in the meantime.
    for pid in [p for p in cart if p not in stock_by_id]:
        cart.pop(pid, None)

    in_order = sum(int(i["quantity"]) for i in cart.values())
    st.markdown(
        f'<p class="pos-status"><strong>{sum(1 for r in open_rows if r["remaining"] > 0)}</strong> products and '
        f'<strong>{sum(max(r["remaining"], 0) for r in open_rows):,}</strong> pieces in stock. '
        f'<strong>{in_order}</strong> in the current order.</p>',
        unsafe_allow_html=True,
    )
    if open_rows and not day_closed:
        stock_alerts(stock)

    products_col, order_col = st.columns([3, 2], gap="large")

    with products_col:
        if day_closed:
            ok("Sales are closed for today. The leftovers were saved.")
        elif not stock:
            note("Nothing is prepared for today yet. The owner must prepare today's stock first.")
            if is_owner:
                st.button("Go to Prepare Stock", key="sales_to_prep", type="primary",
                          on_click=go_to_page, args=("Preparation",))
        else:
            categories_open = sorted({r["category"] for r in open_rows})
            category_options = ["All products"] + categories_open
            if st.session_state.get("pos_category_filter") not in category_options:
                st.session_state["pos_category_filter"] = "All products"
            selected_category = st.session_state["pos_category_filter"]

            for start in range(0, len(category_options), 4):
                chunk = category_options[start:start + 4]
                cols = st.columns(len(chunk))
                for offset, (col, category) in enumerate(zip(cols, chunk)):
                    col.button(
                        category, key=f"category_btn_{start + offset}", use_container_width=True,
                        type="primary" if selected_category == category else "secondary",
                        on_click=set_category, args=(category,),
                    )

            displayed = [
                r for r in open_rows
                if selected_category == "All products" or r["category"] == selected_category
            ]
            tile_cols = st.columns(3)
            for index, item in enumerate(displayed):
                pid = item["preparation_id"]
                in_cart = int(cart.get(pid, {}).get("quantity", 0))
                available = max(item["remaining"], 0)
                left_for_cart = available - in_cart

                if available <= 0:
                    tile_state, stock_text = " sold-out", "Sold out"
                elif left_for_cart <= 0:
                    tile_state, stock_text = " in-cart", "All of it is in the order"
                elif item["level"] == "Low":
                    tile_state, stock_text = " low" + (" in-cart" if in_cart else ""), f"Only {available} left"
                else:
                    tile_state, stock_text = (" in-cart" if in_cart else ""), f"{available} left"

                badge = f'<div class="sales-product-cart">In order: {in_cart}</div>' if in_cart else ""
                with tile_cols[index % 3]:
                    with st.container(key=f"tile_{pid}"):
                        st.markdown(
                            f'<div class="sales-product-card{tile_state}">'
                            f'<div class="sales-product-name">{html.escape(item["name"])}</div>'
                            f'<div class="sales-product-price">{money(item["price"])}</div>'
                            f'<div class="sales-product-stock">{stock_text}</div>{badge}</div>',
                            unsafe_allow_html=True,
                        )
                        st.button(
                            f'Add {item["name"]}', key=f"add_product_{pid}", use_container_width=True,
                            disabled=left_for_cart <= 0,
                            on_click=add_to_cart,
                            args=(pid, item["name"], item["category"], item["price"], available),
        )
# ---- helper: end of sales ----
        if not is_owner and stock and not day_closed:
            st.divider()
            with st.container(key="end_sales"):
                st.subheader("End of sales")
                st.caption("Press this when you stop selling. The pieces not sold are saved as leftovers.")
                if cart:
                    warn("Finish or clear the current order first.")
                elif not st.session_state.get("confirm_end_sales"):
                    if st.button("End sales for today", key="end_sales_start", use_container_width=True):
                        st.session_state["confirm_end_sales"] = True
                        st.rerun()
                else:
                    warn("This stops all sales for today. Only the owner can undo it. Are you sure?")
                    no_col, yes_col = st.columns(2)
                    if no_col.button("Cancel", key="end_sales_cancel", use_container_width=True):
                        st.session_state.pop("confirm_end_sales", None)
                        st.rerun()
                    if yes_col.button("Yes, end sales", key="end_sales_confirm", type="primary",
                                      use_container_width=True):
                        try:
                            fresh = get_stock(today, fresh=True)
                            rows = [
                                {
                                    "preparation_id": r["preparation_id"],
                                    "quantity_remaining": max(r["remaining"], 0),
                                    "recorded_by": user["user_id"],
                                    "notes": "Closed by helper at end of sales",
                                }
                                for r in fresh if not r["closed"]
                            ]
                            if rows:
                                db.table("leftovers").insert(rows).execute()
                            st.session_state.pop("confirm_end_sales", None)
                            flash("Sales ended for today. The leftovers were saved.")
                            st.rerun()
                        except Exception as exc:
                            fail(f"Could not end sales: {friendly_error(exc)}")

    with order_col:
        with st.container(key="order_panel"):
            receipt = st.session_state.get("last_receipt")

            if st.session_state.get("just_sold") and receipt:
                st.markdown(
                    f'<div class="sale-done"><div class="sale-done-title">Sale #{receipt["sale_id"]} saved</div>'
                    f'<div class="sale-done-change">Change {money(receipt["change"])}</div>'
                    f'<div class="sale-done-sub">Total {money(receipt["total"])} · '
                    f'cash {money(receipt["cash"])}</div></div>',
                    unsafe_allow_html=True,
                )

            st.subheader("Current order")

            if not cart:
                st.caption("The order is empty. Tap a product to start.")
            else:
                for pid, item in list(cart.items()):
                    qty = int(item["quantity"])
                    available = max(stock_by_id[pid]["remaining"], 0)
                    with st.container(border=True):
                        st.markdown(
                            f'<p class="cart-label">{html.escape(item["name"])}'
                            f'<span class="cart-line">{money(qty * float(item["unit_price"]))}</span></p>'
                            f'<p class="cart-sub">{money(item["unit_price"])} each</p>',
                            unsafe_allow_html=True,
                        )
                        b1, b2, b3, b4, b5 = columns_centered([1, 1, 1, 1, 1.3])
                        b1.button("−", key=f"dec_{pid}", use_container_width=True,
                                  on_click=change_cart_qty, args=(pid, -1, available))
                        b2.markdown(f'<div class="qty-num">{qty}</div>', unsafe_allow_html=True)
                        b3.button("+", key=f"inc_{pid}", use_container_width=True,
                                  disabled=qty >= available,
                                  on_click=change_cart_qty, args=(pid, 1, available))
                        b4.button("+5", key=f"inc5_{pid}", use_container_width=True,
                                  disabled=qty >= available,
                                  on_click=change_cart_qty, args=(pid, 5, available))
                        b5.button("Remove", key=f"remove_cart_{pid}", use_container_width=True,
                                  on_click=remove_from_cart, args=(pid,))

                cart_total = sum(int(i["quantity"]) * float(i["unit_price"]) for i in cart.values())
                st.markdown(
                    f'<p class="order-total-label">Total for {pieces(sum(int(i["quantity"]) for i in cart.values()))}</p>'
                    f'<p class="order-total">{money(cart_total)}</p>',
                    unsafe_allow_html=True,
                )

                cash_key = f"cashin_{cart_total:.2f}"
                if cash_key not in st.session_state:
                    st.session_state[cash_key] = float(cart_total)

                st.markdown('<p class="field-label">Cash received</p>', unsafe_allow_html=True)
                bills = [b for b in (20, 50, 100, 200, 500, 1000) if b >= cart_total][:4]
                quick = st.columns(1 + len(bills))
                quick[0].button("Exact", key="cash_exact", use_container_width=True,
                                on_click=set_cash, args=(cash_key, cart_total))
                for col, amount in zip(quick[1:], bills):
                    col.button(f"₱{amount}", key=f"cash_{amount}", use_container_width=True,
                               on_click=set_cash, args=(cash_key, amount))

                cash_received = st.number_input(
                    "Cash received (₱)", min_value=0.0, step=1.0, format="%.2f", key=cash_key,
                    label_visibility="collapsed",
                )
                change_amount = cash_received - cart_total
                p1, p2 = st.columns(2)
                p1.metric("Amount due", money(cart_total))
                p2.metric("Change", money(max(change_amount, 0)) if change_amount >= 0 else "Not enough")

                charge = st.button(
                    f"Charge {money(cart_total)}", key="charge_btn", type="primary",
                    use_container_width=True, disabled=cash_received < cart_total,
                )
                st.button("Clear order", key="clear_order", use_container_width=True, on_click=clear_cart)

                if charge:
                    try:
                        ids = list(cart.keys())
                        sold_now = get_sold_quantities(ids, fresh=True)
                        closed_now = get_leftover_map(ids, fresh=True)
                        prepared_now = {
                            int(p["preparation_id"]): int(p["quantity_prepared"])
                            for p in query_rows("preparations", "preparation_id, quantity_prepared",
                                                fresh=True, in_=("preparation_id", ids))
                        }
                        for pid, item in cart.items():
                            if pid in closed_now:
                                raise ValueError(f'{item["name"]} was already closed for the day.')
                            if pid not in prepared_now:
                                raise ValueError(f'The preparation record for {item["name"]} was not found.')
                            remaining = prepared_now[pid] - sold_now.get(pid, 0)
                            if int(item["quantity"]) > remaining:
                                raise ValueError(
                                    f'Not enough {item["name"]}. Only {remaining} left. Lower the quantity.')

                        receipt_items = [
                            {
                                "name": i["name"], "quantity": int(i["quantity"]),
                                "unit_price": float(i["unit_price"]),
                                "subtotal": int(i["quantity"]) * float(i["unit_price"]),
                            }
                            for i in cart.values()
                        ]
                        change = float(cash_received) - cart_total

                        sale_rows = db.table("sales").insert({
                            "recorded_by": user["user_id"],
                            "payment_method": "Cash",
                            "notes": f"Cash received: {money(cash_received)}; Change: {money(change)}",
                        }).execute().data or []
                        if not sale_rows:
                            raise RuntimeError("The sale was not saved. Try again.")
                        sale_id = int(sale_rows[0]["sale_id"])

                        try:
                            db.table("sale_items").insert([
                                {
                                    "sale_id": sale_id, "preparation_id": int(pid),
                                    "quantity_sold": int(i["quantity"]),
                                    "unit_price": float(i["unit_price"]),
                                }
                                for pid, i in cart.items()
                            ]).execute()
                        except Exception:
                            # Don't leave an empty receipt behind.
                            try:
                                db.table("sales").delete().eq("sale_id", sale_id).execute()
                            except Exception:
                                pass
                            raise

                        st.session_state["last_receipt"] = {
                            "sale_id": sale_id,
                            "cashier": display_name,
                            "date": f"{datetime.now():%B} {datetime.now().day}, {datetime.now().year} · {fmt_time(datetime.now())}",
                            "items": receipt_items,
                            "total": cart_total,
                            "cash": float(cash_received),
                            "change": change,
                        }
                        st.session_state["just_sold"] = True
                        st.session_state["cart"] = {}
                        st.rerun()
                    except Exception as exc:
                        fail(f"Sale not saved: {friendly_error(exc)}")

            if receipt:
                with st.expander(f"Last receipt (#{receipt['sale_id']})"):
                    components.html(receipt_html(receipt), height=430, scrolling=True)

# ------------------------- PREPARE STOCK -------------------------

elif selected_page == "Preparation":
    page_header("Prepare Stock", "Step 1 of 3. Set how many pieces of each product are ready for the evening. Changes save as you go.")
    if not require_owner(user):
        st.stop()

    try:
        target_date = st.date_input("Business date", value=business_today(), key="preparation_date")
        products = get_products()
        categories = get_categories()
        stock = get_stock(target_date)
        history = get_history(target_date)
    except Exception as exc:
        fail(f"Could not load stock information: {friendly_error(exc)}")
        st.stop()

    category_names = {c["category_id"]: c["category_name"] for c in categories}
    stock_by_key = {r["key"]: r for r in stock}

    if not products:
        warn("No products yet. Add products first.")
        st.button("Go to Products", key="prep_to_products", on_click=go_to_page, args=("Products",))
        st.stop()

    t1, t2, t3 = st.columns(3)
    t1.metric("Products prepared", f"{len(stock)} of {len(products)}")
    t2.metric("Pieces prepared", f"{sum(r['prepared'] for r in stock):,}")
    t3.metric("Pieces sold so far", f"{sum(r['sold'] for r in stock):,}")

    # ---- shortcuts ----
    st.subheader("Fill in quickly")
    day_type = st.radio("What kind of day is it?", list(DAY_TYPES.keys()), horizontal=True, key="prep_day_type")
    factor = DAY_TYPES[day_type]

    missing = [p for p in products
               if (int(p["category_id"]), int(p["product_id"])) not in stock_by_key]
    copy_rows, suggest_rows = [], []
    for p in missing:
        key = (int(p["category_id"]), int(p["product_id"]))
        entries = history.get(key, [])
        if entries and entries[0]["prepared"] > 0:
            copy_rows.append({"category_id": key[0], "product_id": key[1], "qty": entries[0]["prepared"]})
        suggestion = suggest_quantity(entries, factor)
        if suggestion:
            suggest_rows.append({"category_id": key[0], "product_id": key[1], "qty": suggestion})

    s1, s2 = st.columns(2)
    s1.button(
        f"Copy the last quantities ({len(copy_rows)})", key="prep_copy", use_container_width=True,
        disabled=not copy_rows, on_click=bulk_prepare,
        args=(target_date, copy_rows, f"Copied the last quantities for {len(copy_rows)} products."),
    )
    s2.button(
        f"Use suggested quantities ({len(suggest_rows)})", key="prep_suggest", use_container_width=True,
        type="primary", disabled=not suggest_rows, on_click=bulk_prepare,
        args=(target_date, suggest_rows, f"Saved suggested quantities for {len(suggest_rows)} products."),
    )
    st.caption(
        "Both only fill products that have no quantity yet. Suggested = average pieces sold over the last 7 days "
        "each product was prepared, plus 10%, adjusted for the kind of day. You can change any number below."
    )

    st.subheader("Quantity per product")
    date_iso = target_date.isoformat()
    ordered_products = sorted(
        products,
        key=lambda p: (category_names.get(int(p["category_id"]), "~").lower(),
                       str(p["item_description"]).lower()),
    )
    spec = [3, 2.4, 1.2, 1, 1.4, 1.8]
    head = columns_centered(spec)
    for col, label in zip(head, ["Product", "Last time", "Suggested", "Sold", "Status", "Quantity prepared"]):
        col.markdown(f'<div class="prep-head">{label}</div>', unsafe_allow_html=True)

    current_category = None
    for product in ordered_products:
        category_id, product_id = int(product["category_id"]), int(product["product_id"])
        key = (category_id, product_id)
        category_label = category_names.get(category_id, "Unknown")
        if category_label != current_category:
            current_category = category_label
            st.markdown(f'<div class="prep-cat">{html.escape(category_label)}</div>', unsafe_allow_html=True)

        record = stock_by_key.get(key)
        prep_id = record["preparation_id"] if record else None
        saved_qty = record["prepared"] if record else 0
        sold_qty = record["sold"] if record else 0
        is_closed = bool(record and record["closed"])
        name = str(product["item_description"])
        entries = history.get(key, [])
        last_text = (
            f'{entries[0]["prepared"]} prepared, {entries[0]["sold"]} sold'
            if entries else "No history"
        )
        suggestion = suggest_quantity(entries, factor)

        status = ("Closed" if is_closed else "Prepared") if record else "Not prepared"
        status_class = "closed" if is_closed else ("ready" if record else "none")

        c_name, c_last, c_sug, c_sold, c_status, c_input = columns_centered(spec)
        c_name.markdown(
            f'<div class="prep-name">{html.escape(name)}</div>'
            f'<div class="prep-meta">{money(product["selling_price"])} each</div>',
            unsafe_allow_html=True)
        c_last.markdown(f'<div class="prep-meta">{last_text}</div>', unsafe_allow_html=True)
        c_sug.markdown(f"**{suggestion}**" if suggestion else "–")
        c_sold.markdown(f"**{sold_qty}**")
        c_status.markdown(f'<span class="prep-tag {status_class}">{status}</span>', unsafe_allow_html=True)

        widget_key = f"prepqty_{date_iso}_{category_id}_{product_id}_{saved_qty}"
        c_input.number_input(
            f"Quantity prepared: {name}", min_value=min(sold_qty, saved_qty), value=saved_qty,
            step=1, format="%d", key=widget_key, disabled=is_closed, label_visibility="collapsed",
            on_change=save_prepared_quantity,
            args=(widget_key, date_iso, category_id, product_id, prep_id, sold_qty, saved_qty, name),
        )

    st.caption("Set a quantity to 0 to remove a product from the day (only before anything is sold). "
               "Closed products are locked. Reopen them on Close Stock to change them.")
    st.divider()
    st.button("Next: Sales", key="prep_next", type="primary", on_click=go_to_page, args=("Sales",))

# ------------------------- CLOSE STOCK -------------------------

elif selected_page == "Leftovers":
    page_header("Close Stock", "Step 3 of 3. Count what is left, close the day and see if the stand earned or lost.")
    if not require_owner(user):
        st.stop()

    import pandas as pd

    try:
        target_date = st.date_input("Business date", value=business_today(), key="closing_date")
        stock = get_stock(target_date)
        lines = get_sale_lines(target_date, target_date) if stock else []
        fin = get_financials(target_date, target_date)
    except Exception as exc:
        fail(f"Could not load closing information: {friendly_error(exc)}")
        st.stop()

    if not stock:
        note("Nothing was prepared on this date. Prepare the stock first.")
        st.button("Go to Prepare Stock", key="closing_to_prep", type="primary",
                  on_click=go_to_page, args=("Preparation",))
        st.stop()

    last_sale = {}
    for l in lines:
        if l["time"] and (l["preparation_id"] not in last_sale or l["time"] > last_sale[l["preparation_id"]]):
            last_sale[l["preparation_id"]] = l["time"]

    def left_now(r):
        return r["counted"] if r["closed"] else max(r["remaining"], 0)

    left_total = sum(left_now(r) for r in stock)
    left_value = sum(left_now(r) * r["price"] for r in stock)
    prepared_total = sum(r["prepared"] for r in stock)
    sold_total = sum(r["sold"] for r in stock)
    pending = [r for r in stock if not r["closed"]]

    # ---- daily closing summary ----
    st.subheader("Closing summary")
    net = fin["net"]
    k1, k2, k3 = st.columns(3)
    k1.metric("Sales", money(fin["sales_total"]))
    k2.metric("Expenses logged", money(fin["expenses_total"]))
    k3.metric("Earned" if net >= 0 else "Lost", money(abs(net)))
    k4, k5, k6, k7 = st.columns(4)
    k4.metric("Prepared", f"{prepared_total:,}")
    k5.metric("Sold", f"{sold_total:,}")
    k6.metric("Left", f"{left_total:,}")
    k7.metric("Value of pieces left", money(left_value))
    if fin["expense_count"] == 0:
        note("No expenses are logged for this date, so the earnings above are only sales.")
    best = max(stock, key=lambda r: r["sold"])
    if best["sold"] > 0:
        sold_out = [r for r in stock if r["remaining"] <= 0]
        extra = ""
        if sold_out:
            parts = [
                f'{r["name"]}' + (f' at {fmt_time(last_sale[r["preparation_id"]])}' if r["preparation_id"] in last_sale else "")
                for r in sold_out
            ]
            extra = " Sold out: " + ", ".join(parts) + ". Prepare more of these next time."
        st.caption(f'Best seller: {best["name"]} ({best["sold"]} sold).{extra}')

    st.dataframe(
        [
            {
                "Category": r["category"],
                "Product": r["name"],
                "Prepared": r["prepared"],
                "Sold": r["sold"],
                "Left (prepared − sold)": r["remaining"],
                "Counted at closing": r["counted"],
                "Difference": (r["counted"] - r["remaining"]) if r["closed"] else None,
                "Status": "Closed" if r["closed"] else r["level"],
                "Sold out at": fmt_time(last_sale[r["preparation_id"]])
                if r["remaining"] <= 0 and r["preparation_id"] in last_sale else "",
            }
            for r in stock
        ],
        use_container_width=True, hide_index=True,
    )
    st.caption("Difference = counted − (prepared − sold). A negative number means pieces are missing.")

    # ---- closing ----
    st.subheader("Close the stock")
    if not pending:
        ok("Stock is closed for every product on this date.")
    else:
        note(f"{len(pending)} product(s) are still open. Closing stops the Sales Counter from selling them.")

        def close_all_expected():
            try:
                get_db().table("leftovers").insert([
                    {
                        "preparation_id": r["preparation_id"],
                        "quantity_remaining": max(r["remaining"], 0),
                        "recorded_by": user["user_id"],
                        "notes": "Closed using Prepared - Sold",
                    }
                    for r in pending
                ]).execute()
                flash(f"Closed {len(pending)} product(s).")
            except Exception as exc:
                flash_error(f"Could not close the stock: {friendly_error(exc)}")

        st.button("Close all products as prepared − sold", key="close_all_stock", type="primary",
                  on_click=close_all_expected)

        st.markdown("**Or count first.** Change the *Counted left* number where the pieces you counted are different.")
        editor_frame = pd.DataFrame([
            {
                "Product": r["name"], "Prepared": r["prepared"], "Sold": r["sold"],
                "Expected left": max(r["remaining"], 0), "Counted left": max(r["remaining"], 0), "Note": "",
            }
            for r in pending
        ])
        edited = st.data_editor(
            editor_frame, hide_index=True, use_container_width=True,
            key=f"close_editor_{target_date.isoformat()}",
            disabled=["Product", "Prepared", "Sold", "Expected left"],
            column_config={
                "Counted left": st.column_config.NumberColumn("Counted left", min_value=0, step=1, required=True),
                "Note": st.column_config.TextColumn("Note (optional)"),
            },
        )
        if st.button("Save counted closing", key="close_counted"):
            problems, payload = [], []
            for r, row in zip(pending, edited.to_dict("records")):
                counted = row.get("Counted left")
                if counted is None or counted != counted:
                    problems.append(f'{r["name"]}: enter the counted number.')
                    continue
                counted = int(counted)
                if counted < 0 or counted > r["prepared"]:
                    problems.append(f'{r["name"]}: the count must be between 0 and {r["prepared"]}.')
                    continue
                text = str(row.get("Note") or "").strip()
                payload.append({
                    "preparation_id": r["preparation_id"],
                    "quantity_remaining": counted,
                    "recorded_by": user["user_id"],
                    "notes": text or ("Closed using Prepared - Sold" if counted == max(r["remaining"], 0)
                                      else "Counted at closing"),
                })
            if problems:
                fail(" ".join(problems))
            else:
                try:
                    db.table("leftovers").insert(payload).execute()
                    flash(f"Saved the closing count for {len(payload)} product(s).")
                    st.rerun()
                except Exception as exc:
                    fail(f"Could not save the closing: {friendly_error(exc)}")

    closed_rows = [r for r in stock if r["closed"]]
    if closed_rows:
        with st.expander("Reopen a closed product"):
            st.caption("Removes the closing count so the product can sell again or be counted again.")
            labels = {f'{r["name"]} (counted {r["counted"]})': r for r in closed_rows}
            choice = st.selectbox("Product", list(labels.keys()), key="reopen_pick")
            r1, r2 = st.columns(2)
            if r1.button("Reopen this product", key="reopen_one"):
                done, message = delete_row("leftovers", {"leftover_id": labels[choice]["leftover_id"]}, "the closing record")
                if done:
                    flash(f'{labels[choice]["name"]} was reopened.')
                    st.rerun()
                else:
                    fail(message)
            if r2.button("Reopen all products", key="reopen_all"):
                failure = None
                for r in closed_rows:
                    done, message = delete_row("leftovers", {"leftover_id": r["leftover_id"]}, "the closing record")
                    if not done:
                        failure = message
                        break
                if failure:
                    fail(failure)
                else:
                    flash("All products were reopened.")
                    st.rerun()

    st.divider()
    st.button("Next: Expenses", key="closing_next", type="primary", on_click=go_to_page, args=("Expenses",))

# ------------------------- EXPENSES -------------------------

elif selected_page == "Expenses":
    page_header("Expenses", "Log what was bought and review every expense. Totals update automatically.")
    if not require_owner(user):
        st.stop()

    try:
        expense_categories = query_rows(
            "expense_categories",
            "expense_category_id, category_name, items_included, estimated_daily_cost",
        )
        expenses = get_expenses(None, None)
    except Exception as exc:
        fail(f"Could not load expenses: {friendly_error(exc)}")
        st.stop()

    category_names = {int(c["expense_category_id"]): c["category_name"] for c in expense_categories}

    def expense_day(e):
        return str(e.get("expense_date") or "")[:10]

    today_date = business_today()
    month_start = today_date.replace(day=1)
    total_today = sum(as_float(e["amount"]) for e in expenses if expense_day(e) == today_date.isoformat())
    total_month = sum(as_float(e["amount"]) for e in expenses if expense_day(e) >= month_start.isoformat())
    total_all = sum(as_float(e["amount"]) for e in expenses)
    guide_daily = sum(as_float(c.get("estimated_daily_cost")) for c in expense_categories)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Today", money(total_today))
    m2.metric("This month", money(total_month))
    m3.metric("All time", money(total_all))
    m4.metric("Entries", f"{len(expenses):,}")
    if guide_daily:
        st.caption(f"Typical daily spending from the category guide: {money(guide_daily)}.")

    st.subheader("Log an expense")
    if not expense_categories:
        warn("No expense categories were found. Add them to expense_categories in Supabase first.")
    else:
        expense_options = {c["category_name"]: int(c["expense_category_id"]) for c in expense_categories}
        with st.form("add_expense_form", clear_on_submit=True):
            item_name = st.text_input("What was bought?", placeholder="Example: Pork belly, 5 kg")
            f1, f2, f3 = st.columns([2, 1.2, 1.2])
            category_choice = f1.selectbox("Category", list(expense_options.keys()))
            amount = f2.number_input("Cost (₱)", min_value=0.0, value=0.0, step=1.0, format="%.2f")
            expense_date = f3.date_input("Date", value=business_today())
            notes = st.text_input("Notes (optional)", placeholder="Supplier, receipt number or other details")
            save_expense = st.form_submit_button("Save expense", type="primary", use_container_width=True)

        if save_expense:
            if not item_name.strip():
                warn("Enter what was bought.")
            elif amount <= 0:
                warn("Enter a cost greater than ₱0.")
            else:
                description_text = item_name.strip() + (f" - {notes.strip()}" if notes.strip() else "")
                try:
                    db.table("expenses").insert({
                        "expense_category_id": expense_options[category_choice],
                        "expense_date": expense_date.isoformat(),
                        "amount": amount,
                        "description": description_text,
                        "recorded_by": user["user_id"],
                    }).execute()
                    flash(f"Saved {money(amount)} for {item_name.strip()}.")
                    st.rerun()
                except Exception as exc:
                    fail(f"Could not save the expense: {friendly_error(exc)}")

        with st.expander("What each category covers"):
            st.dataframe(
                [
                    {
                        "Category": c["category_name"],
                        "Items included": c.get("items_included") or "",
                        "Typical daily cost": as_float(c.get("estimated_daily_cost")),
                    }
                    for c in expense_categories
                ],
                use_container_width=True, hide_index=True,
                column_config={"Typical daily cost": st.column_config.NumberColumn(format="₱%.2f")},
            )
            st.caption("Estimates are only a guide. Always log the amount actually spent.")

    st.subheader("Expense log")
    l1, l2 = st.columns(2)
    with l1:
        log_view = st.selectbox("Show", ["Today", "This Week", "This Month", "All Time", "Pick a date"],
                                key="expense_log_view")
        if log_view == "Pick a date":
            picked_day = st.date_input("Date", value=business_today(), key="expense_log_date")
            log_start = log_end = picked_day
        else:
            log_start, log_end = period_range(log_view)
    with l2:
        chosen_categories = st.multiselect(
            "Category", list(category_names.values()), key="expense_log_categories",
            placeholder="All categories",
        )

    visible = [
        e for e in expenses
        if (log_start is None or log_start.isoformat() <= expense_day(e) <= log_end.isoformat())
        and (not chosen_categories
             or category_names.get(int(e["expense_category_id"]), "Unknown") in chosen_categories)
    ]
    visible.sort(key=lambda e: (e.get("expense_date") or "", e.get("created_at") or ""), reverse=True)
    view_total = sum(as_float(e["amount"]) for e in visible)

    v1, v2 = st.columns(2)
    v1.metric("Total for this view", money(view_total))
    v2.metric("Entries", f"{len(visible):,}")

    if not visible:
        note("No expenses match this view.")
    else:
        st.dataframe(
            [
                {
                    "Date": expense_day(e),
                    "Time": fmt_time(e.get("created_at")),
                    "Item": e.get("description") or "",
                    "Category": category_names.get(int(e["expense_category_id"]), "Unknown"),
                    "Amount": as_float(e["amount"]),
                }
                for e in visible
            ],
            use_container_width=True, hide_index=True,
            column_config={"Amount": st.column_config.NumberColumn(format="₱%.2f")},
        )

        by_category = {}
        for e in visible:
            label = category_names.get(int(e["expense_category_id"]), "Unknown")
            row = by_category.setdefault(label, {"entries": 0, "total": 0.0})
            row["entries"] += 1
            row["total"] += as_float(e["amount"])
        st.markdown("**Spending by category**")
        st.dataframe(
            [
                {
                    "Category": label, "Entries": row["entries"], "Total": row["total"],
                    "Share": (row["total"] / view_total * 100) if view_total else 0.0,
                }
                for label, row in sorted(by_category.items(), key=lambda kv: -kv[1]["total"])
            ],
            use_container_width=True, hide_index=True,
            column_config={
                "Total": st.column_config.NumberColumn(format="₱%.2f"),
                "Share": st.column_config.NumberColumn(format="%.1f%%"),
            },
        )

        picked = delete_panel(
            "del_expense", "Delete an expense",
            {
                f'{expense_day(e)} · {e.get("description") or "no description"} · '
                f'{money(e["amount"])} (#{e["expense_id"]})': e
                for e in visible[:100]
            },
            "Use this for an expense entered by mistake. Lists up to 100 entries from the view above.",
        )
        if picked:
            done, message = delete_row("expenses", {"expense_id": picked["expense_id"]}, "the expense")
            if done:
                flash("Expense deleted.")
                st.rerun()
            else:
                fail(message)

# ------------------------- REPORTS -------------------------

elif selected_page == "Reports":
    page_header("Reports", "Sales, expenses, earnings and stock results for any period.")
    if not require_owner(user):
        st.stop()

    import pandas as pd

    today = business_today()
    choice = st.radio("Period", ["Today", "This Week", "This Month", "Last 7 days", "Custom range"],
                      horizontal=True, key="report_period")
    if choice == "Last 7 days":
        start, end = today - timedelta(days=6), today
    elif choice == "Custom range":
        picked_range = st.date_input("Dates", value=(today - timedelta(days=6), today), key="report_range")
        if isinstance(picked_range, (tuple, list)):
            if len(picked_range) < 2:
                note("Pick an end date to see the report.")
                st.stop()
            start, end = picked_range[0], picked_range[1]
        else:
            start = end = picked_range
    else:
        start, end = period_range(choice)

    try:
        lines = get_sale_lines(start, end)
        expenses = get_expenses(start, end)
        preps = query_rows(
            "preparations", "preparation_id, category_id, product_id, prepared_date, quantity_prepared",
            gte={"prepared_date": start.isoformat()}, lt={"prepared_date": (end + timedelta(days=1)).isoformat()},
        )
        sold_by_prep = get_sold_quantities([p["preparation_id"] for p in preps])
        product_map = get_product_map()
    except Exception as exc:
        fail(f"Could not load the report: {friendly_error(exc)}")
        st.stop()

    st.caption(f"{short_date(start)}" + ("" if start == end else f" to {short_date(end)}"))

    sales_total = sum(l["subtotal"] for l in lines)
    expenses_total = sum(as_float(e["amount"]) for e in expenses)
    net = sales_total - expenses_total
    receipts = len({l["sale_id"] for l in lines})
    units = sum(l["quantity"] for l in lines)

    k1, k2, k3 = st.columns(3)
    k1.metric("Total sales", money(sales_total))
    k2.metric("Total expenses", money(expenses_total))
    k3.metric("Net earnings (profit)" if net >= 0 else "Net earnings (loss)", money(net))
    k4, k5, k6 = st.columns(3)
    k4.metric("Transactions", f"{receipts:,}")
    k5.metric("Pieces sold", f"{units:,}")
    k6.metric("Average sale", money(sales_total / receipts) if receipts else money(0))

    # ---- by day ----
    daily = {}
    for l in lines:
        d = daily.setdefault(l["day"], {"sales": 0.0, "pieces": 0, "ids": set(), "exp": 0.0})
        d["sales"] += l["subtotal"]
        d["pieces"] += l["quantity"]
        d["ids"].add(l["sale_id"])
    for e in expenses:
        day = date.fromisoformat(str(e["expense_date"])[:10])
        daily.setdefault(day, {"sales": 0.0, "pieces": 0, "ids": set(), "exp": 0.0})["exp"] += as_float(e["amount"])

    st.subheader("By day")
    daily_rows = [
        {
            "Date": str(day), "Transactions": len(d["ids"]), "Pieces sold": d["pieces"],
            "Sales": round(d["sales"], 2), "Expenses": round(d["exp"], 2),
            "Net earnings": round(d["sales"] - d["exp"], 2),
        }
        for day, d in sorted(daily.items())
    ]
    if not daily_rows:
        note("No sales or expenses in this period.")
    else:
        st.dataframe(
            daily_rows, use_container_width=True, hide_index=True,
            column_config={
                "Sales": st.column_config.NumberColumn(format="₱%.2f"),
                "Expenses": st.column_config.NumberColumn(format="₱%.2f"),
                "Net earnings": st.column_config.NumberColumn(format="₱%.2f"),
            },
        )
        if len(daily_rows) > 1:
            frame = pd.DataFrame(
                {"Sales": [r["Sales"] for r in daily_rows], "Expenses": [r["Expenses"] for r in daily_rows]},
                index=[r["Date"] for r in daily_rows],
            )
            try:
                st.bar_chart(frame, color=["#A8141C", "#E8A0A4"])
            except TypeError:
                st.bar_chart(frame)

    # ---- prepared vs sold vs left ----
    st.subheader("Prepared, sold and left")
    per_product = {}
    for p in preps:
        key = (int(p["category_id"]), int(p["product_id"]))
        product = product_map.get(key, {})
        row = per_product.setdefault(key, {
            "Product": product.get("item_description", f"Product {key[1]}"),
            "price": as_float(product.get("selling_price")), "Prepared": 0, "Sold": 0,
        })
        row["Prepared"] += int(p["quantity_prepared"])
        row["Sold"] += sold_by_prep.get(int(p["preparation_id"]), 0)

    stock_rows = []
    for row in per_product.values():
        left = row["Prepared"] - row["Sold"]
        stock_rows.append({
            "Product": row["Product"], "Prepared": row["Prepared"], "Sold": row["Sold"], "Left": left,
            "Sold %": round(row["Sold"] / row["Prepared"] * 100, 1) if row["Prepared"] else 0.0,
            "Value left": round(left * row["price"], 2),
        })
    stock_rows.sort(key=lambda r: -r["Sold"])
    if not stock_rows:
        note("No stock was prepared in this period.")
    else:
        w1, w2 = st.columns(2)
        w1.metric("Pieces left unsold", f"{sum(r['Left'] for r in stock_rows):,}")
        w2.metric("Value of pieces left", money(sum(r["Value left"] for r in stock_rows)))
        st.dataframe(
            stock_rows, use_container_width=True, hide_index=True,
            column_config={
                "Sold %": st.column_config.NumberColumn(format="%.1f%%"),
                "Value left": st.column_config.NumberColumn(format="₱%.2f"),
            },
        )
        st.caption("Left = prepared − sold. Value left is priced at the selling price. "
                   "A product that is always sold out should be prepared in larger amounts.")

    # ---- best sellers ----
    st.subheader("Best sellers")
    best = {}
    for l in lines:
        row = best.setdefault(l["product"], {"Product": l["product"], "Pieces sold": 0, "Sales": 0.0})
        row["Pieces sold"] += l["quantity"]
        row["Sales"] += l["subtotal"]
    best_rows = sorted(best.values(), key=lambda r: -r["Pieces sold"])
    if not best_rows:
        note("No sales in this period.")
    else:
        st.dataframe(
            best_rows, use_container_width=True, hide_index=True,
            column_config={"Sales": st.column_config.NumberColumn(format="₱%.2f")},
        )
        frame = pd.DataFrame({"Pieces sold": [r["Pieces sold"] for r in best_rows[:10]]},
                             index=[r["Product"] for r in best_rows[:10]])
        try:
            st.bar_chart(frame, color="#A8141C")
        except TypeError:
            st.bar_chart(frame)

    d1, d2 = st.columns(2)
    if daily_rows:
        d1.download_button("Download daily report (CSV)", to_csv(daily_rows), file_name=f"sizzlelog_daily_{start}_{end}.csv",
                           mime="text/csv", use_container_width=True)
    if stock_rows:
        d2.download_button("Download stock report (CSV)", to_csv(stock_rows), file_name=f"sizzlelog_stock_{start}_{end}.csv",
                           mime="text/csv", use_container_width=True)

# ------------------------- PRODUCTS -------------------------

elif selected_page == "Products":
    page_header("Products", "Manage products and selling prices. Past sales keep the price they were sold at.")
    if not require_owner(user):
        st.stop()

    try:
        categories = get_categories()
        products = get_products()
    except Exception as exc:
        fail(f"Could not load products: {friendly_error(exc)}")
        st.stop()

    if not categories:
        fail("No product categories are visible. Check the item_categories SELECT policy in Supabase.")
        st.stop()

    category_lookup = {c["category_id"]: c["category_name"] for c in categories}
    category_name_to_id = {c["category_name"]: c["category_id"] for c in categories}

    c1, c2 = st.columns(2)
    c1.metric("Products", len(products))
    c2.metric("Categories", len(categories))

    with st.expander("Add a product"):
        with st.form("add_product_form", clear_on_submit=True):
            chosen_category = st.selectbox("Category", list(category_name_to_id.keys()))
            item_name = st.text_input("Product name", placeholder="Example: Pork BBQ (Pork Skewers)")
            price = st.number_input("Selling price (₱)", min_value=0.01, value=1.00, step=1.00, format="%.2f")
            st.markdown("**Reference leftovers** (optional, for your own planning)")
            busy_leftovers = st.number_input("Usual leftovers on a busy day", min_value=0, value=0, step=1)
            usual_leftovers = st.number_input("Usual leftovers on a slow day", min_value=0, value=0, step=1)
            status = st.text_input("Sales status", value="Regular",
                                   placeholder="Regular, Always Sold Out, Moderate Leftover / Saved")
            add_product = st.form_submit_button("Save product", type="primary", use_container_width=True)

        if add_product:
            if not item_name.strip():
                warn("Enter a product name.")
            elif any(str(p["item_description"]).strip().lower() == item_name.strip().lower()
                     and int(p["category_id"]) == category_name_to_id[chosen_category] for p in products):
                warn("That product already exists in this category.")
            else:
                try:
                    category_id = category_name_to_id[chosen_category]
                    next_id = max((int(p["product_id"]) for p in products if int(p["category_id"]) == category_id),
                                  default=0) + 1
                    db.table("products").insert({
                        "product_id": next_id, "category_id": category_id,
                        "item_description": item_name.strip(), "selling_price": price,
                        "busy_day_leftovers_qty": int(busy_leftovers),
                        "non_busy_day_leftovers_qty": int(usual_leftovers),
                        "sales_status": status.strip() or "Regular",
                    }).execute()
                    flash("Product added.")
                    st.rerun()
                except Exception as exc:
                    fail(f"Could not add the product: {friendly_error(exc)}")

    st.subheader("Product list")
    s1, s2 = st.columns(2)
    search = s1.text_input("Search", placeholder="Type a product name")
    chosen_filter = s2.selectbox("Category", ["All categories"] + list(category_lookup.values()))

    filtered = list(products)
    if search.strip():
        filtered = [p for p in filtered if search.strip().lower() in (p.get("item_description") or "").lower()]
    if chosen_filter != "All categories":
        wanted = category_name_to_id[chosen_filter]
        filtered = [p for p in filtered if int(p["category_id"]) == wanted]

    if not filtered:
        note("No products match your search.")
    else:
        st.dataframe(
            [
                {
                    "Category": category_lookup.get(int(p["category_id"]), "Unknown"),
                    "Product": p["item_description"],
                    "Price": as_float(p["selling_price"]),
                    "Status": p.get("sales_status") or "",
                    "Busy-day leftovers": int(p.get("busy_day_leftovers_qty") or 0),
                    "Slow-day leftovers": int(p.get("non_busy_day_leftovers_qty") or 0),
                }
                for p in sorted(filtered, key=lambda p: (category_lookup.get(int(p["category_id"]), ""), p["item_description"]))
            ],
            use_container_width=True, hide_index=True,
            column_config={"Price": st.column_config.NumberColumn(format="₱%.2f")},
        )
    st.caption(f"Showing {len(filtered)} of {len(products)} products.")

    st.subheader("Edit a product")
    if not products:
        note("No products to edit.")
    else:
        product_options = {
            f'{p["item_description"]} · {category_lookup.get(int(p["category_id"]), "Unknown")}':
                (int(p["category_id"]), int(p["product_id"]), p)
            for p in sorted(products, key=lambda p: str(p["item_description"]).lower())
        }
        chosen_label = st.selectbox("Product", list(product_options.keys()))
        cat_id, prod_id, chosen = product_options[chosen_label]

        with st.form("edit_product_form"):
            edit_name = st.text_input("Product name", value=chosen["item_description"])
            edit_price = st.number_input("Selling price (₱)", min_value=0.01,
                                         value=max(as_float(chosen["selling_price"]), 0.01),
                                         step=1.00, format="%.2f")
            edit_busy = st.number_input("Usual leftovers on a busy day", min_value=0, step=1,
                                        value=int(chosen.get("busy_day_leftovers_qty") or 0))
            edit_slow = st.number_input("Usual leftovers on a slow day", min_value=0, step=1,
                                        value=int(chosen.get("non_busy_day_leftovers_qty") or 0))
            edit_status = st.text_input("Sales status", value=chosen.get("sales_status") or "")
            save_edit = st.form_submit_button("Save changes", type="primary", use_container_width=True)

        if save_edit:
            if not edit_name.strip():
                warn("The product name cannot be empty.")
            else:
                try:
                    db.table("products").update({
                        "item_description": edit_name.strip(), "selling_price": edit_price,
                        "busy_day_leftovers_qty": int(edit_busy),
                        "non_busy_day_leftovers_qty": int(edit_slow),
                        "sales_status": edit_status.strip(),
                    }).eq("category_id", cat_id).eq("product_id", prod_id).execute()
                    flash("Product updated.")
                    st.rerun()
                except Exception as exc:
                    fail(f"Could not update the product: {friendly_error(exc)}")

        picked = delete_panel(
            "del_product", "Delete this product",
            {f'{chosen["item_description"]}': (cat_id, prod_id)},
            "Only products that were never prepared can be deleted. Otherwise your history would break.",
        )
        if picked:
            try:
                used = query_rows("preparations", "preparation_id", category_id=picked[0], product_id=picked[1])
            except Exception as exc:
                fail(f"Could not check this product: {friendly_error(exc)}")
            else:
                if used:
                    fail(f"This product has {len(used)} preparation record(s), so it can't be deleted. "
                         "Edit it instead.")
                else:
                    done, message = delete_row("products", {"category_id": picked[0], "product_id": picked[1]}, "the product")
                    if done:
                        flash("Product deleted.")
                        st.rerun()
                    else:
                        fail(message)

# ------------------------- USERS -------------------------

elif selected_page == "User Management":
    page_header("Users", "See who can sign in, set their role and turn accounts on or off.")
    if not require_owner(user):
        st.stop()

    try:
        profiles = query_rows("app_user", "user_id, username, role, full_name, is_active, created_at")
    except Exception as exc:
        fail(f"Could not load user profiles: {friendly_error(exc)}")
        st.stop()

    st.subheader("People")
    if profiles:
        st.dataframe(
            [
                {
                    "Username": p["username"],
                    "Name": p.get("full_name") or "",
                    "Role": ROLE_LABELS.get(p["role"], str(p["role"]).capitalize()),
                    "Status": "Active" if p["is_active"] else "Turned off",
                }
                for p in profiles
            ],
            use_container_width=True, hide_index=True,
        )
    else:
        note("No profiles yet.")

    if profiles:
        st.subheader("Turn an account on or off")
        options = {
            f'{p["full_name"] or p["username"]} ({ROLE_LABELS.get(p["role"], p["role"])})': p
            for p in profiles if str(p["user_id"]) != str(user["user_id"])
        }
        if options:
            label = st.selectbox("Account", list(options.keys()))
            selected_profile = options[label]
            new_active = st.toggle("Account is active", value=bool(selected_profile["is_active"]),
                                   key=f'active_{selected_profile["user_id"]}')
            if st.button("Save status", key="save_status"):
                try:
                    db.table("app_user").update({"is_active": new_active}) \
                        .eq("user_id", selected_profile["user_id"]).execute()
                    flash("Account status updated.")
                    st.rerun()
                except Exception as exc:
                    fail(f"Could not update the account: {friendly_error(exc)}")
        else:
            st.caption("There are no other accounts to manage.")

    if SHOW_PROFILE_LINK:
        with st.expander("Link a new login to a profile"):
            st.caption(
                "Logins are created in Supabase (Authentication → Users). After creating one, paste its "
                "user ID here so that person can sign in. This page never creates logins or passwords."
            )
            with st.form("add_profile_form", clear_on_submit=True):
                auth_uid = st.text_input("Supabase user ID", placeholder="Paste the ID from Supabase")
                new_username = st.text_input("Username")
                new_full_name = st.text_input("Full name")
                new_role = st.selectbox("Role", ["cashier", "owner"], format_func=lambda r: ROLE_LABELS[r])
                create_profile = st.form_submit_button("Link login to profile", type="primary")
            if create_profile:
                try:
                    uid_text = str(uuid.UUID(auth_uid.strip()))
                except ValueError:
                    uid_text = None
                if uid_text is None:
                    warn("That is not a valid user ID. Copy it from Supabase → Authentication → Users.")
                elif not new_username.strip():
                    warn("Enter a username.")
                elif any(str(p["user_id"]) == uid_text for p in profiles):
                    warn("This login is already linked to a profile.")
                else:
                    try:
                        db.table("app_user").insert({
                            "user_id": uid_text, "username": new_username.strip(),
                            "full_name": new_full_name.strip() or None,
                            "role": new_role, "is_active": True,
                        }).execute()
                        flash("Profile linked. That person can sign in now.")
                        st.rerun()
                    except Exception as exc:
                        fail(f"Could not link the profile: {friendly_error(exc)}")

    removable = {
        f'{p["full_name"] or p["username"]} ({ROLE_LABELS.get(p["role"], p["role"])})': p
        for p in profiles if str(p["user_id"]) != str(user["user_id"])
    }
    if removable:
        picked = delete_panel(
            "del_profile", "Remove a profile", removable,
            "Removes the SizzleLog profile only. Delete the login separately in Supabase. "
            "People who recorded sales, expenses or stock can't be removed. Turn their account off instead.",
        )
        if picked:
            uid = picked["user_id"]
            try:
                activity = (
                    query_rows("sales", "sale_id", recorded_by=uid)
                    + query_rows("expenses", "expense_id", recorded_by=uid)
                    + query_rows("preparations", "preparation_id", recorded_by=uid)
                    + query_rows("leftovers", "leftover_id", recorded_by=uid)
                )
            except Exception as exc:
                fail(f"Could not check this profile: {friendly_error(exc)}")
            else:
                if activity:
                    fail("This person has recorded business activity, so the profile can't be removed. Turn the account off instead.")
                else:
                    done, message = delete_row("app_user", {"user_id": uid}, "the profile")
                    if done:
                        flash("Profile removed.")
                        st.rerun()
                    else:
                        fail(message)

# ------------------------- MY TRANSACTIONS (HELPER) -------------------------

elif selected_page == "My Transactions":
    page_header("My Transactions", "The sales you recorded.")

    day = st.date_input("Business date", value=business_today(), key="my_tx_date")
    try:
        lines = get_sale_lines(day, day, cashier_id=user["user_id"])
    except Exception as exc:
        fail(f"Could not load your transactions: {friendly_error(exc)}")
        st.stop()

    if not lines:
        note("You haven't recorded any sales on this date.")
        st.stop()

    receipts = {}
    for l in lines:
        r = receipts.setdefault(l["sale_id"], {"time": l["time"], "pieces": 0, "total": 0.0, "notes": l.get("notes", ""), "lines": []})
        r["pieces"] += l["quantity"]
        r["total"] += l["subtotal"]
        r["lines"].append(l)

    m1, m2, m3 = st.columns(3)
    m1.metric("Transactions", f"{len(receipts):,}")
    m2.metric("Pieces sold", f"{sum(r['pieces'] for r in receipts.values()):,}")
    m3.metric("Total sales", money(sum(r["total"] for r in receipts.values())))

    def cash_and_change(text):
        found = re.search(r"Cash received:\s*(-?₱[\d,\.]+);\s*Change:\s*(-?₱[\d,\.]+)", text or "")
        return (found.group(1), found.group(2)) if found else ("", "")

    ordered = sorted(receipts.items(), reverse=True)
    st.subheader("Receipts")
    st.dataframe(
        [
            {
                "Receipt": sid, "Time": fmt_time(r["time"]), "Pieces": r["pieces"],
                "Total": money(r["total"]),
                "Cash received": cash_and_change(r["notes"])[0],
                "Change": cash_and_change(r["notes"])[1],
            }
            for sid, r in ordered
        ],
        use_container_width=True, hide_index=True,
    )

    st.subheader("Receipt details")
    labels = {f'#{sid} · {fmt_time(r["time"])} · {money(r["total"])}': sid for sid, r in ordered}
    chosen = receipts[labels[st.selectbox("Receipt", list(labels.keys()))]]
    st.dataframe(
        [
            {"Product": l["product"], "Qty": l["quantity"], "Price": money(l["unit_price"]), "Subtotal": money(l["subtotal"])}
            for l in chosen["lines"]
        ],
        use_container_width=True, hide_index=True,
    )
    st.markdown(f"**Total: {money(chosen['total'])}**")


else:
    note("This page is not available for this account.")
