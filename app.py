import json
import os
import re
import secrets
from getpass import getpass
from pathlib import Path
from urllib.parse import urlsplit

import click
from flask import Flask, abort, g, redirect, render_template, request, session, url_for
from itsdangerous import BadData, URLSafeTimedSerializer
from werkzeug.exceptions import HTTPException

from accounts import bp, body, child_context, database, init_accounts, password_hash, require_user, username_from
from providers import LookupFailure, books, videos
from recommend import ROOT, Ranker, browse_items, extract_preferences, initialise_catalogue, recommend


def selected_age(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str) or value not in {str(age) for age in range(6, 13)}:
        abort(400, "Choose an age from 6 to 12.")
    return int(value)


def create_app(settings=None):
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=os.getenv("FYP_SECRET_KEY") or secrets.token_hex(32),
        DATABASE=Path(app.instance_path) / "fyp.sqlite3",
        MAX_CONTENT_LENGTH=8192,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_SECURE=os.getenv("FYP_HTTPS") == "1",
        TRUSTED_HOSTS=["127.0.0.1", "localhost", "::1"],
    )
    app.config.update(settings or {})
    path = Path(app.config["DATABASE"])
    path.parent.mkdir(parents=True, exist_ok=True)
    initialise_catalogue(path)
    init_accounts(path)
    model = Ranker.load(ROOT / "model.json")
    app.register_blueprint(bp)

    @app.errorhandler(HTTPException)
    def error_response(error):
        return {"error": error.description}, error.code

    @app.before_request
    def validate_browser_write():
        if request.path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("Origin")
            if origin and origin != request.host_url.rstrip("/"):
                abort(403, "This action must come from the chatbot site.")
            if not request.is_json:
                abort(415, "Send an application/json request.")

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def home():
        return render_template("index.html")

    @app.get("/sign-in")
    @app.get("/register")
    def auth_page():
        if g.user:
            return redirect(url_for("home", _anchor="account"))
        return render_template("auth.html", registering=request.path == "/register")

    @app.get("/details/<item_id>")
    def details(item_id):
        age = selected_age(request.args.get("age"))
        items = browse_items(path, age, item_id=item_id)
        if not items:
            abort(404, "Eligible item not found.")
        return render_template(
            "details.html", item=items[0], age=age,
            browse_kind=request.args.get("kind", "either"),
            browse_query=(request.args.get("q") or "")[:100] or None,
            browse_genre=request.args.get("genre") or None,
        )

    def follow_up(message, age, item_ids, focus):
        text = " ".join(re.findall(r"[\w]+", message.casefold()))
        intent = re.search(r"\b(about|long|duration|summary|describe|tell me more|who|author|channel|suitable|age|where|source|link)\b", text)
        if not intent or not item_ids or not age:
            return None
        selector = re.search(r"\b(first|second|third|last|number [123])\b", text)
        candidates = {item["id"]: item for item in browse_items(path, age)}
        current = [candidates.get(item_id) for item_id in item_ids]
        if selector:
            positions = {"first": 0, "second": 1, "third": 2, "last": len(current) - 1,
                         "number 1": 0, "number 2": 1, "number 3": 2}
            index = positions[selector[0]]
            item = current[index] if index < len(current) else None
            if not item:
                return {"status": "clarify", "reply": "That recommendation is unavailable. Try another title."}
        else:
            named = [item for item in current if item and
                     " ".join(re.findall(r"[\w]+", item["title"].casefold())) in text]
            reference = re.search(r"\b(it|that|this|the one|the book|the video|more)\b", text)
            if not named and not reference:
                return None
            if not named and focus is None and len(current) != 1:
                return {"status": "clarify", "reply": "Which recommendation? Use its title or say first, second or third."}
            item = named[0] if named else candidates.get(focus) if focus else current[0]
            if not item:
                return {"status": "clarify", "reply": "That recommendation is unavailable. Try a new search."}
        reply = f"{item['title']}: {item['description']} Recommended for ages {item['min_age']}–{item['max_age']}."
        metadata = item["metadata"]
        if intent[0] in {"long", "duration"}:
            if item["kind"] == "book":
                value = metadata.get("pages")
                reply += f" It has {value} pages." if value else " I don’t have a page count for this edition."
            else:
                value = item["display"]["duration"]
                reply += f" It runs for {value}." if value else " I don’t have a duration for this video."
        elif intent[0] in {"author", "who", "channel"}:
            value = metadata.get("author") or metadata.get("channel") or metadata.get("creator")
            reply += f" Creator: {value}." if value else " I don’t have the creator’s name."
        return {"status": "details", "reply": reply, "items": [item], "age": age}

    @app.post("/api/chat")
    @app.post("/api/parent/children/<int:child_id>/chat")
    def chat(child_id=None):
        message = body().get("message")
        if not isinstance(message, str) or not 1 <= len(message.strip()) <= 400:
            abort(400, "Enter a message of 1–400 characters.")
        message = message.strip()
        with database() as db:
            child = child_context(db, child_id) if child_id is not None else (
                g.user if g.user and g.user["role"] == "child" else None
            )
        owner = child["id"] if child else None
        key = str(owner) if owner is not None else "guest"
        contexts = dict(session.get("chat_contexts", []))
        context = contexts.pop(key, {})
        previous = dict(context.get("preferences", {}))
        fixed_age = child["age"] if child else None
        if fixed_age is not None:
            previous["age"] = fixed_age
        updates = extract_preferences(message, {})
        if fixed_age is not None:
            updates.pop("age", None)
        prefs = previous | updates
        recent = context.get("items", [])
        if prefs.get("age") != previous.get("age"):
            recent = []
        result = follow_up(message, previous.get("age"), recent, context.get("focus"))
        if result is None:
            age = prefs.get("age", 0)
            if not 6 <= age <= 12:
                result = {"status": "clarify", "reply": "How old is the reader or viewer? Enter an age from 6 to 12."}
            elif "topics" not in prefs or not updates:
                result = {"status": "clarify", "reply": "What do you like? Try space, animals, ocean, nature, engineering, mystery or adventure. Say “anything” to explore."}
            else:
                items = recommend(path, model, prefs)
                result = {
                    "status": "results" if items else "no_match",
                    "reply": "Here are some ideas for you." if items else "I couldn't find a reviewed match for that age. Try another topic or format.",
                    "items": items,
                    "age": age,
                }
                recent = [item["id"] for item in items]
            context = {"preferences": prefs, "items": recent if 6 <= age <= 12 else []}
        if result["status"] == "details":
            context["focus"] = result["items"][0]["id"]
        contexts[key] = context
        session["chat_contexts"] = list(contexts.items())[-5:]
        if child:
            with database() as db:
                if child_id is not None:
                    child_context(db, child_id)
                db.execute("""
                    INSERT INTO history(account_id,message,outcome,item_ids,age) VALUES (?,?,?,?,?)
                """, (owner, message, result["status"], json.dumps([item["id"] for item in result.get("items", [])]),
                      result.get("age")))
        return result

    @app.post("/api/chat/reset")
    @app.post("/api/parent/children/<int:child_id>/chat/reset")
    def reset(child_id=None):
        if child_id is not None:
            with database() as db:
                child_context(db, child_id)
        elif g.user and g.user["role"] == "child":
            child_id = g.user["id"]
        contexts = dict(session.get("chat_contexts", []))
        contexts.pop(str(child_id) if child_id is not None else "guest", None)
        session["chat_contexts"] = list(contexts.items())
        return {"ok": True}

    @app.get("/api/catalogue")
    @app.get("/api/catalogue/<item_id>")
    def catalogue(item_id=None):
        age = selected_age(request.args.get("age"))
        kind = request.args.get("kind", "either")
        if kind not in {"book", "video", "either"}:
            abort(400, "Choose book, video or either.")
        matches = browse_items(path, age, kind, item_id=item_id)
        if item_id is not None:
            item = next((item for item in matches if item["id"] == item_id), None)
            if not item:
                abort(404, "Eligible item not found.")
            return {"item": item}
        query = request.args.get("q", "").strip().casefold()[:100]
        return {"items": [
            item for item in sorted(matches, key=lambda item: not item["url"])
            if query in " ".join([item["title"], item["description"], *item["topics"]]).casefold()
        ]}

    lookup_tokens = URLSafeTimedSerializer(app.secret_key, salt="catalogue-lookup")

    @app.get("/api/moderator/catalogue/lookup")
    def lookup_catalogue():
        actor = require_user("moderator", "admin")
        kind = request.args.get("kind")
        query = request.args.get("q", "").strip()
        if kind not in {"book", "video"} or not 1 <= len(query) <= 300:
            abort(400, "Choose a type and enter a title, ISBN, or YouTube link.")
        try:
            items = books(query) if kind == "book" else videos(query, os.getenv("YOUTUBE_API_KEY"))
        except LookupFailure as error:
            abort(502, str(error))
        except ValueError as error:
            abort(400, str(error))
        return {"items": [
            item | {"lookup_token": lookup_tokens.dumps({"account": actor["id"], "item": item})}
            for item in items
        ]}

    def catalogue_values(data):
        title, kind, description = (data.get(key) for key in ("title", "kind", "description"))
        topics = data.get("topics")
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 150:
            abort(400, "Use a title of 1–150 characters.")
        if kind not in ("book", "video") or not isinstance(description, str) or not 1 <= len(description.strip()) <= 600:
            abort(400, "Choose a type and provide a description of 1–600 characters.")
        if not isinstance(topics, list) or not 1 <= len(topics) <= 20 or any(
            not isinstance(topic, str) or not re.fullmatch(r"[a-z0-9][a-z0-9 &'-]{0,39}", topic) for topic in topics
        ):
            abort(400, "Enter one to twenty topic labels using lowercase letters or numbers.")
        low, high, reviewed = data.get("min_age"), data.get("max_age"), data.get("reviewed", False)
        optional_range = not reviewed and low is None and high is None
        valid_range = type(low) is int and type(high) is int and 0 <= low <= high <= 120
        if type(reviewed) is not bool or not (optional_range or valid_range):
            abort(400, "Reviewed items need an ordered minimum and maximum age.")
        url = data.get("url", "")
        if not isinstance(url, str) or len(url) > 500 or re.search(r"[\s\\]", url):
            abort(400, "Use a valid HTTPS source link.")
        if url:
            try:
                parsed = urlsplit(url)
            except ValueError:
                abort(400, "Use a valid HTTPS source link.")
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
                abort(400, "Use a valid HTTPS source link.")
        if reviewed and not url:
            abort(400, "Enter the source link for the reviewed item.")
        return title.strip(), kind, description.strip(), json.dumps(list(dict.fromkeys(topics))), low, high, reviewed, url

    @app.route("/api/moderator/catalogue", methods=["GET", "POST"])
    def moderator_catalogue():
        require_user("moderator", "admin")
        if request.method == "GET":
            with database() as db:
                rows = db.execute("SELECT * FROM catalogue ORDER BY title").fetchall()
            return {"items": [dict(row) | {"topics": json.loads(row["topics"])} for row in rows]}
        data = body()
        title, kind, description, topics, low, high, reviewed, url = catalogue_values(data)
        metadata = {}
        token = data.get("lookup_token")
        if token:
            try:
                if not isinstance(token, str):
                    raise BadData()
                lookup = lookup_tokens.loads(token, max_age=900)
            except BadData:
                abort(400, "Look up the item again before saving it.")
            original = lookup["item"]
            if lookup["account"] != g.user["id"] or original["url"] != url or original["kind"] != kind:
                abort(400, "The source link or format changed. Look up the item again.")
            if reviewed:
                abort(400, "Save API imports as pending, then review their age suitability.")
            metadata = original["metadata"]
        item_id = secrets.token_hex(8)
        with database() as db:
            if token:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM catalogue WHERE url=?", (url,)).fetchone():
                    abort(409, "This source is already in the catalogue.")
            db.execute("""
                INSERT INTO catalogue(id,title,kind,description,topics,reviewed,min_age,max_age,url,reviewed_by,reviewed_at,metadata)
                VALUES (?,?,?,?,?,?,?,?,?,?,CASE WHEN ? THEN CURRENT_TIMESTAMP END,?)
            """, (item_id, title, kind, description, topics,
                  reviewed, low, high, url, g.user["username"] if reviewed else None, reviewed, json.dumps(metadata)))
        return {"id": item_id}, 201

    @app.route("/api/moderator/catalogue/<item_id>", methods=["PATCH", "DELETE"])
    def moderate_item(item_id):
        require_user("moderator", "admin")
        with database() as db:
            if request.method == "DELETE":
                result = db.execute("DELETE FROM catalogue WHERE id=?", (item_id,))
            else:
                db.execute("BEGIN IMMEDIATE")
                changes = body()
                editable = {"title", "kind", "description", "topics", "url", "min_age", "max_age", "reviewed", "metadata"}
                if not changes or changes.keys() - editable:
                    abort(400, "Choose catalogue fields to update.")
                row = db.execute("SELECT * FROM catalogue WHERE id=?", (item_id,)).fetchone()
                if not row:
                    abort(404, "Item not found.")
                data = dict(row) | {"topics": json.loads(row["topics"]), "reviewed": bool(row["reviewed"])} | changes
                source_changed = (data["url"], data["kind"]) != (row["url"], row["kind"])
                requested_review = changes.get("reviewed", False)
                if type(requested_review) is not bool:
                    abort(400, "Specify whether the item has been reviewed.")
                title, kind, description, topics, low, high, reviewed, url = catalogue_values(
                    data | {"reviewed": requested_review and not source_changed}
                )
                original_metadata = json.loads(row["metadata"])
                metadata = {"use_source_artwork": True} if source_changed else dict(original_metadata)
                fields = {"author", "publisher", "pages", "isbn"} if kind == "book" else {"channel", "duration_label"}
                fields.add("published_year")
                edits = changes.get("metadata", {})
                if not isinstance(edits, dict) or edits.keys() - fields:
                    abort(400, "Choose valid metadata fields for this format.")
                for key, value in edits.items():
                    if not isinstance(value, str) or len(value.strip()) > 150:
                        abort(400, "Use metadata values of up to 150 characters.")
                    value = value.strip()
                    if value and key in {"published_year", "pages"}:
                        if not re.fullmatch(r"[0-9]{1,5}", value) or int(value) == 0:
                            abort(400, "Use a positive number for the publication year or page count.")
                        value = int(value)
                    if value:
                        metadata[key] = value
                    else:
                        metadata.pop(key, None)
                if url and url != row["url"] and db.execute("SELECT 1 FROM catalogue WHERE url=?", (url,)).fetchone():
                    abort(409, "This source is already in the catalogue.")
                content = (title, kind, description, topics, low, high, url)
                original = (row["title"], row["kind"], row["description"], json.dumps(json.loads(row["topics"])),
                            row["min_age"], row["max_age"], row["url"])
                if "reviewed" not in changes and content == original and metadata == original_metadata:
                    return {"ok": True}
                result = db.execute("""
                    UPDATE catalogue SET title=?,kind=?,description=?,topics=?,min_age=?,max_age=?,url=?,
                        reviewed=?,reviewed_by=?,reviewed_at=CASE WHEN ? THEN CURRENT_TIMESTAMP END,metadata=?
                    WHERE id=?
                """, (*content, reviewed, g.user["username"] if reviewed else None, reviewed,
                      json.dumps(metadata), item_id))
            if not result.rowcount:
                abort(404, "Item not found.")
        return {"ok": True}

    @app.cli.command("create-admin")
    @click.argument("username")
    def create_admin(username):
        username = username_from({"username": username})
        password = getpass("Admin password (10–128 characters): ")
        if password != getpass("Confirm password: "):
            raise click.ClickException("Passwords differ.")
        hashed = password_hash(password)
        with database() as db:
            if db.execute("SELECT 1 FROM account WHERE username=?", (username,)).fetchone():
                raise click.ClickException("That username already exists.")
            db.execute("INSERT INTO account(username,password,role) VALUES (?,?,'admin')", (username, hashed))
        click.echo(f"Created administrator {username}.")

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000)
