import json
import re
import sqlite3
import time
from contextlib import closing, contextmanager

from flask import Blueprint, abort, current_app, g, request, session
from werkzeug.security import check_password_hash, generate_password_hash
from recommend import browse_items

bp = Blueprint("accounts", __name__, url_prefix="/api")
ROLES = {"child", "parent", "admin", "moderator"}


@contextmanager
def database(path=None):
    with closing(sqlite3.connect(path or current_app.config["DATABASE"], timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        with db:
            yield db


def init_accounts(path):
    with database(path) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS account (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'child',
                name TEXT NOT NULL DEFAULT '',
                age INTEGER,
                suspended INTEGER NOT NULL DEFAULT 0,
                version INTEGER NOT NULL DEFAULT 0,
                pin TEXT,
                pin_failures INTEGER NOT NULL DEFAULT 0,
                pin_retry_at INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS parent_link (
                parent_id INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
                child_id INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
                PRIMARY KEY (parent_id, child_id)
            );
            CREATE TABLE IF NOT EXISTS favourite (
                child_id INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
                item_id TEXT NOT NULL REFERENCES catalogue(id) ON DELETE CASCADE,
                PRIMARY KEY (child_id, item_id)
            );
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY,
                account_id INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
                message TEXT NOT NULL,
                outcome TEXT NOT NULL,
                item_ids TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS feedback (
                account_id INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
                item_id TEXT NOT NULL REFERENCES catalogue(id) ON DELETE CASCADE,
                rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
                PRIMARY KEY (account_id, item_id)
            );
        """)
        db.execute("BEGIN IMMEDIATE")
        if "age" not in {column["name"] for column in db.execute("PRAGMA table_info(history)")}:
            db.execute("ALTER TABLE history ADD COLUMN age INTEGER")


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400, "Send a JSON object.")
    return data


def password_hash(password):
    if not isinstance(password, str) or not 10 <= len(password) <= 128:
        abort(400, "Use a password with 10–128 characters.")
    return generate_password_hash(password)


def username_from(data):
    username = data.get("username")
    if not isinstance(username, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{3,32}", username):
        abort(400, "Use 3–32 letters, numbers, dots, dashes or underscores for the username.")
    return username.lower()


def profile_from(data, *, require_age=False):
    name, age = data.get("name", ""), data.get("age")
    if not isinstance(name, str) or len(name.strip()) > 60:
        abort(400, "Use a display name of up to 60 characters.")
    if (age is not None or require_age) and (type(age) is not int or not 6 <= age <= 12):
        abort(400, "Use an age from 6 to 12.")
    return name.strip(), age


def public_account(row):
    return {key: row[key] for key in ("id", "username", "role", "name", "age", "suspended")}


@bp.before_app_request
def identify():
    g.user = None
    if "account" in session:
        with database() as db:
            row = db.execute("SELECT * FROM account WHERE id=?", (session["account"],)).fetchone()
        if row and not row["suspended"] and row["version"] == session.get("version"):
            g.user = row
        else:
            session.clear()


def require_user(*roles):
    if g.user is None:
        abort(401, "Sign in first.")
    if roles and g.user["role"] not in roles:
        abort(403, "Your role cannot perform this action.")
    return g.user


def require_parent_mode():
    actor = require_user("parent")
    if session.get("parent_until", 0) < time.time():
        abort(403, "Unlock Parent Mode with your PIN.")
    return actor


def linked_child(db, parent_id, child_id):
    child = db.execute("""
        SELECT a.* FROM account a JOIN parent_link l ON l.child_id=a.id
        WHERE l.parent_id=? AND a.id=? AND a.role='child' AND a.suspended=0
    """, (parent_id, child_id)).fetchone()
    if not child:
        abort(404, "Linked child not found.")
    return child


def child_context(db, child_id):
    if child_id is None:
        return require_user("child")
    parent = require_parent_mode()
    return linked_child(db, parent["id"], child_id)


@bp.post("/register")
def register():
    data = body()
    username = username_from(data)
    parent_for_child = data.get("parent_for_child", False)
    if type(parent_for_child) is not bool:
        abort(400, "Choose whether you are creating the account for a child.")
    if parent_for_child and data.get("parent_adult") is not True:
        abort(400, "Confirm that you are a parent or guardian aged 18 or older.")
    name, age = profile_from(data, require_age=parent_for_child)
    hashed = password_hash(data.get("password"))
    try:
        with database() as db:
            row = db.execute("""
                INSERT INTO account(username,password,name,age) VALUES (?,?,?,?)
                RETURNING id,username,role,name,age,suspended
            """, (username, hashed, name, age)).fetchone()
    except sqlite3.IntegrityError:
        abort(409, "That username is already in use.")
    return {"user": public_account(row)}, 201


@bp.post("/login")
def login():
    data = body()
    username = username_from(data)
    password = data.get("password")
    with database() as db:
        row = db.execute("SELECT * FROM account WHERE username=?", (username,)).fetchone()
    if not row or row["suspended"] or not isinstance(password, str) or len(password) > 128:
        abort(401, "Sign-in failed.")
    if not check_password_hash(row["password"], password):
        abort(401, "Sign-in failed.")
    session.clear()
    session.update(account=row["id"], version=row["version"])
    return {"user": public_account(row)}


@bp.post("/logout")
def logout():
    session.clear()
    return {"ok": True}


@bp.route("/profile", methods=["GET", "PATCH", "DELETE"])
def profile():
    if request.method == "GET":
        response = {"user": public_account(g.user) if g.user else None}
        if g.user and g.user["role"] == "parent":
            response["parent_mode"] = {
                "configured": g.user["pin"] is not None,
                "remaining": max(0, session.get("parent_until", 0) - time.time()),
            }
        return response
    actor = require_user("child", "parent")
    if request.method == "DELETE":
        with database() as db:
            db.execute("DELETE FROM account WHERE id=?", (actor["id"],))
        session.clear()
        return {"ok": True}
    name, age = profile_from(body())
    with database() as db:
        row = db.execute("""
            UPDATE account SET name=?,age=? WHERE id=? RETURNING id,username,role,name,age,suspended
        """, (name, age if actor["role"] == "child" else None, actor["id"])).fetchone()
    session.pop("preferences", None)
    return {"user": public_account(row)}


@bp.post("/parent/pin")
def parent_pin():
    actor = require_user("parent")
    data = body()
    pin = data.get("pin")
    if not isinstance(pin, str) or not re.fullmatch(r"[0-9]{6}", pin):
        abort(400, "Enter a six-digit PIN.")
    if actor["pin"] is None:
        password = data.get("password")
        if not isinstance(password, str) or len(password) > 128 or not check_password_hash(actor["password"], password):
            abort(401, "Enter your account password to set your PIN.")
        hashed = generate_password_hash(pin)
        with database() as db:
            result = db.execute("UPDATE account SET pin=? WHERE id=? AND pin IS NULL", (hashed, actor["id"]))
            if not result.rowcount:
                abort(409, "A PIN is already set. Unlock with that PIN.")
    else:
        now = int(time.time())
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            state = db.execute("SELECT pin,pin_failures,pin_retry_at FROM account WHERE id=?", (actor["id"],)).fetchone()
            if not state or not state["pin"]:
                abort(403, "Parent PIN is unavailable.")
            if state["pin_retry_at"] > now:
                abort(429, "Too many attempts. Wait one minute.")
            correct = check_password_hash(state["pin"], pin)
            failures = 0 if correct else (state["pin_failures"] % 5) + 1
            db.execute(
                "UPDATE account SET pin_failures=?,pin_retry_at=? WHERE id=?",
                (failures, now + 60 if failures == 5 else 0, actor["id"]),
            )
        if not correct:
            abort(403, "Incorrect PIN.")
    session["parent_until"] = int(time.time()) + 900
    return {"ok": True}


@bp.post("/parent/lock")
def lock_parent():
    require_user("parent")
    session.pop("parent_until", None)
    return {"ok": True}


@bp.route("/parent/children", methods=["GET", "POST"])
def children():
    actor = require_parent_mode()
    if request.method == "GET":
        with database() as db:
            rows = db.execute("""
                SELECT a.* FROM account a JOIN parent_link l ON l.child_id=a.id
                WHERE l.parent_id=? AND a.role='child' AND a.suspended=0 ORDER BY a.username
            """, (actor["id"],)).fetchall()
        return {"children": [public_account(row) for row in rows]}
    data = body()
    username, hashed = username_from(data), password_hash(data.get("password"))
    name, age = profile_from(data, require_age=True)
    try:
        with database() as db:
            row = db.execute("""
                INSERT INTO account(username,password,name,age) VALUES (?,?,?,?) RETURNING *
            """, (username, hashed, name, age)).fetchone()
            db.execute("INSERT INTO parent_link VALUES (?,?)", (actor["id"], row["id"]))
    except sqlite3.IntegrityError:
        abort(409, "That username is already in use.")
    return {"user": public_account(row)}, 201


@bp.route("/parent/children/<int:child_id>", methods=["PATCH", "DELETE"])
def child_profile(child_id):
    actor = require_parent_mode()
    with database() as db:
        child = linked_child(db, actor["id"], child_id)
        if request.method == "DELETE":
            # Remove the relationship when another parent still manages the profile.
            db.execute("DELETE FROM parent_link WHERE parent_id=? AND child_id=?", (actor["id"], child_id))
            if not db.execute("SELECT 1 FROM parent_link WHERE child_id=?", (child_id,)).fetchone():
                db.execute("DELETE FROM account WHERE id=?", (child_id,))
            return {"ok": True}
        name, age = profile_from(body(), require_age=True)
        db.execute("UPDATE account SET name=?,age=? WHERE id=?", (name, age, child_id))
    return {"user": public_account(child) | {"name": name, "age": age}}


@bp.get("/history")
@bp.get("/parent/children/<int:child_id>/history")
def history(child_id=None):
    with database() as db:
        child = child_context(db, child_id)
        rows = db.execute("""
            SELECT message,outcome,item_ids,created_at,age FROM history
            WHERE account_id=? ORDER BY id DESC LIMIT 50
        """, (child["id"],)).fetchall()
    history_entries = []
    by_age = {}
    for row in rows:
        age = child["age"] or row["age"]
        if age not in by_age:
            items = browse_items(current_app.config["DATABASE"], age) if age is not None else []
            by_age[age] = {item["id"]: item["title"] for item in items}
        available = by_age[age]
        items = [{"id": key, "title": available[key]} for key in json.loads(row["item_ids"]) if key in available]
        history_entries.append(dict(row) | {"items": items, "age": age})
    return {"history": history_entries}


@bp.get("/favourites")
@bp.get("/parent/children/<int:child_id>/favourites")
def favourites(child_id=None):
    with database() as db:
        child = child_context(db, child_id)
        rows = db.execute("""
            SELECT c.id,c.title,c.kind FROM favourite f JOIN catalogue c ON c.id=f.item_id
            WHERE f.child_id=? AND c.reviewed=1 AND typeof(c.min_age)='integer'
            AND typeof(c.max_age)='integer' AND c.min_age>=0 AND c.max_age<=120
            AND c.min_age<=? AND c.max_age>=? ORDER BY c.title
        """, (child["id"], child["age"], child["age"])).fetchall()
    return {"favourites": [dict(row) for row in rows]}


@bp.route("/favourites/<item_id>", methods=["PUT", "DELETE"])
@bp.route("/parent/children/<int:child_id>/favourites/<item_id>", methods=["PUT", "DELETE"])
def update_favourite(item_id, child_id=None):
    with database() as db:
        child = child_context(db, child_id)
        if request.method == "PUT":
            eligible = db.execute("""
                SELECT 1 FROM catalogue WHERE id=? AND reviewed=1
                AND typeof(min_age)='integer' AND typeof(max_age)='integer'
                AND min_age>=0 AND max_age<=120 AND min_age<=? AND max_age>=?
            """, (item_id, child["age"], child["age"])).fetchone()
            if not eligible:
                abort(404, "Set the child's profile age and choose an eligible item.")
            db.execute("INSERT INTO favourite VALUES (?,?) ON CONFLICT DO NOTHING", (child["id"], item_id))
        else:
            db.execute("DELETE FROM favourite WHERE child_id=? AND item_id=?", (child["id"], item_id))
    return {"ok": True}


@bp.put("/feedback/<item_id>")
def feedback(item_id):
    actor = require_user("child", "parent")
    rating = body().get("rating")
    if type(rating) is not int or not 1 <= rating <= 5:
        abort(400, "Enter a rating from 1 to 5.")
    with database() as db:
        if not db.execute("""
            SELECT 1 FROM catalogue WHERE id=? AND reviewed=1
            AND typeof(min_age)='integer' AND typeof(max_age)='integer'
            AND min_age>=0 AND max_age<=120 AND min_age<=max_age
        """, (item_id,)).fetchone():
            abort(404, "Item not found.")
        db.execute("""
            INSERT INTO feedback VALUES (?,?,?)
            ON CONFLICT(account_id,item_id) DO UPDATE SET rating=excluded.rating
        """, (actor["id"], item_id, rating))
    return {"ok": True}


@bp.get("/admin/accounts")
def admin_accounts():
    require_user("admin")
    query = request.args.get("q", "").lower()[:60]
    with database() as db:
        rows = db.execute("""
            SELECT * FROM account WHERE instr(username,?) > 0 OR instr(lower(name),?) > 0
            ORDER BY username LIMIT 100
        """, (query, query)).fetchall()
    return {"accounts": [public_account(row) for row in rows]}


@bp.route("/admin/accounts/<int:account_id>", methods=["PATCH", "DELETE"])
def admin_modify(account_id):
    actor = require_user("admin")
    if actor["id"] == account_id:
        abort(400, "Use a different admin account to modify this account.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM account WHERE id=?", (account_id,)).fetchone()
        if not row:
            abort(404, "Account not found.")
        if request.method == "DELETE":
            db.execute("DELETE FROM account WHERE id=?", (account_id,))
            return {"ok": True}
        data = body()
        role, suspended = data.get("role", row["role"]), data.get("suspended", bool(row["suspended"]))
        if not isinstance(role, str) or role not in ROLES or type(suspended) is not bool:
            abort(400, "Invalid role or suspension status.")
        hashed = password_hash(data["password"]) if "password" in data else row["password"]
        if role != row["role"]:
            db.execute("DELETE FROM parent_link WHERE parent_id=? OR child_id=?", (account_id, account_id))
        db.execute("""
            UPDATE account SET role=?, suspended=?, password=?, version=version+1,
                 pin=CASE WHEN role<>? OR password<>? THEN NULL ELSE pin END WHERE id=?
        """, (role, suspended, hashed, role, hashed, account_id))
    return {"ok": True}


@bp.route("/admin/links/<int:parent_id>/<int:child_id>", methods=["PUT", "DELETE"])
def admin_link(parent_id, child_id):
    require_user("admin")
    with database() as db:
        if request.method == "DELETE":
            db.execute("DELETE FROM parent_link WHERE parent_id=? AND child_id=?", (parent_id, child_id))
        else:
            db.execute("BEGIN IMMEDIATE")
            parent = db.execute("SELECT 1 FROM account WHERE id=? AND role='parent' AND suspended=0", (parent_id,)).fetchone()
            child = db.execute("SELECT 1 FROM account WHERE id=? AND role='child' AND suspended=0", (child_id,)).fetchone()
            if not parent or not child:
                abort(404, "Choose an active parent and child account.")
            db.execute("INSERT INTO parent_link VALUES (?,?) ON CONFLICT DO NOTHING", (parent_id, child_id))
    return {"ok": True}
