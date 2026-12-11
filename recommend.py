import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np

from catalogue_art import catalogue_display

ROOT = Path(__file__).resolve().parent
TOPICS = {
    "space": {"space", "planet", "planets", "astronomy", "moon", "rocket", "rockets"},
    "animals": {"animal", "animals", "wildlife", "pets", "birds", "dinosaurs", "foxes"},
    "ocean": {"ocean", "oceans", "sea", "marine", "coral", "underwater"},
    "nature": {"nature", "forest", "forests", "trees", "garden", "plants"},
    "engineering": {"engineering", "robot", "robots", "build", "bridges", "machines"},
    "mystery": {"mystery", "mysteries", "detective", "puzzles", "clues"},
    "adventure": {"adventure", "adventures", "explore", "exploration", "quest"},
}
AGE_PATTERN = re.compile(
    r"\b(?:i(?:'m| am)|age(?:d)?|turning)\s+(\d{1,3})\b"
    r"|\b(\d{1,3})[- ]years?[- ]old\b",
    re.I,
)
FEATURES = (
    "topic_match", "first_topic_match", "topic_coverage", "age_fit",
    "specificity", "book", "video",
    *(f"match_{topic}" for topic in TOPICS),
)


def extract_preferences(message, previous):
    """Apply supported preference updates while retaining the rest of the session."""
    message = message.lower().replace("’", "'")
    words = set(re.findall(r"[a-z]+", message))
    result = dict(previous)
    number = re.fullmatch(r"\s*(\d{1,3})[.!]?\s*", message)
    age = AGE_PATTERN.search(message) or number
    if age:
        result["age"] = int(next(group for group in age.groups() if group))
    formats = words & {"book", "books", "video", "videos"}
    books = bool(formats & {"book", "books"})
    videos = bool(formats & {"video", "videos"})
    if {"either", "both", "anything"} & words or books and videos:
        result["kind"] = "either"
    elif books or videos:
        result["kind"] = "book" if books else "video"
    topics = [name for name, aliases in TOPICS.items() if words & aliases]
    if topics or "anything" in words:
        result["topics"] = topics
    return result


def initialise_catalogue(path, *, include_imports=True):
    items = json.loads((ROOT / "catalogue.json").read_text(encoding="utf-8"))
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='catalogue'").fetchone()
        db.execute("""
            CREATE TABLE IF NOT EXISTS catalogue (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('book', 'video')),
                description TEXT NOT NULL,
                topics TEXT NOT NULL,
                reviewed INTEGER NOT NULL CHECK (reviewed IN (0, 1)),
                min_age INTEGER,
                max_age INTEGER,
                url TEXT NOT NULL DEFAULT '',
                reviewed_by TEXT,
                reviewed_at TEXT
            )
        """)
        columns = {row[1] for row in db.execute("PRAGMA table_info(catalogue)")}
        if "metadata" not in columns:
            db.execute("ALTER TABLE catalogue ADD COLUMN metadata TEXT NOT NULL DEFAULT '{}'")
        if not exists:
            seed_demo_catalogue(db, items)
        if include_imports:
            import_catalogue_batch(db, "kids-chatbot-combined-2026-12", "combined_catalogue.json")
            if import_catalogue_batch(db, "real-examples-v2", "real_catalogue.json", reviewed=True):
                db.execute("""
                    UPDATE catalogue
                    SET reviewed=0, reviewed_by=NULL, reviewed_at=NULL
                    WHERE id IN ('real-bad-hair-day', 'real-caracal-minton', 'real-snow-runners',
                                 'real-temple-of-the-tigers', 'real-under-frozen-pond')
                      AND url LIKE 'https://pbskids.org/%'
                """)
                db.execute("""
                    UPDATE catalogue
                    SET reviewed=1, min_age=9, max_age=12,
                        reviewed_by='Source-based demo review', reviewed_at=CURRENT_TIMESTAMP,
                        metadata=json_patch(metadata, ?)
                    WHERE id='combined-ec8e47d9de246878' AND url='https://www.gutenberg.org/ebooks/11'
                      AND reviewed=0 AND reviewed_at IS NULL AND min_age=8 AND max_age=12
                """, (json.dumps({
                    "age_basis": "Common Sense Media recommends the original story for ages 9+.",
                    "age_source": "https://www.commonsensemedia.org/book-reviews/alices-adventures-in-wonderland",
                    "age_source_label": "Common Sense Media review",
                }),))
            review_worms_video(db)


def review_worms_video(db):
    receipt = db.execute("""
        INSERT INTO catalogue_import(name) VALUES ('worms-video-review-v1')
        ON CONFLICT(name) DO NOTHING
    """)
    if not receipt.rowcount:
        return
    db.execute("""
        UPDATE catalogue
        SET reviewed=1, reviewed_by='Source-based demo review', reviewed_at=CURRENT_TIMESTAMP,
            metadata=json_patch(metadata, ?)
        WHERE id='combined-f1bc6526f6696075' AND url='https://www.youtube.com/watch?v=l-zc_1vjLnI'
          AND reviewed=0 AND reviewed_at IS NULL AND min_age=6 AND max_age=10
    """, (json.dumps({
        "duration_label": "4 min 34 sec",
        "genre": "educational",
        "age_basis": "The clip was reviewed for the catalogue using its transcript and elementary teaching resources.",
        "age_source": "https://www.fishwildlife.org/projectwild/growing-wild/resources/wiggling-worms",
        "age_source_label": "Wiggling Worms teaching resource",
    }),))


def seed_demo_catalogue(db, items):
    db.executemany("""
        INSERT INTO catalogue(id,title,kind,description,topics,reviewed,min_age,max_age) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO NOTHING
    """, [
        (id_, title, kind, desc, json.dumps(topics), reviewed, low, high)
        for id_, title, kind, desc, topics, reviewed, low, high in items
    ])


def import_catalogue_batch(db, batch, filename, *, reviewed=False):
    db.execute("CREATE TABLE IF NOT EXISTS catalogue_import (name TEXT PRIMARY KEY)")
    if db.execute("SELECT 1 FROM catalogue_import WHERE name=?", (batch,)).fetchone():
        return False
    records = json.loads((ROOT / filename).read_text(encoding="utf-8"))
    db.executemany("""
        INSERT INTO catalogue(id,title,kind,description,topics,reviewed,min_age,max_age,url,metadata,reviewed_by,reviewed_at)
        SELECT ?,?,?,?,?,?,?,?,?,?,?,CASE WHEN ? THEN CURRENT_TIMESTAMP END WHERE NOT EXISTS (SELECT 1 FROM catalogue WHERE url=?)
        ON CONFLICT(id) DO NOTHING
    """, [
        (item["id"], item["title"], item["kind"], item["description"], json.dumps(item["topics"]),
         reviewed, item["min_age"], item["max_age"], item["url"], json.dumps(item["metadata"]),
         "Source-based demo review" if reviewed else None, reviewed, item["url"])
        for item in records
    ])
    db.execute("INSERT INTO catalogue_import VALUES (?)", (batch,))
    return True


def eligible_items(path, age, kind="either", *, item_id=None):
    if type(age) is not int or not 6 <= age <= 12:
        raise ValueError("Age must be between 6 and 12.")
    return browse_items(path, age, kind, item_id=item_id)


def browse_items(path, age=None, kind="either", *, item_id=None):
    youngest, oldest = (6, 12) if age is None else (age, age)
    if kind not in {"book", "video", "either"}:
        raise ValueError("Unsupported content type.")
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""
            SELECT id,title,kind,description,topics,min_age,max_age,url,metadata,
                   date(reviewed_at) AS review_date FROM catalogue
            WHERE reviewed = 1
              AND typeof(min_age) = 'integer' AND typeof(max_age) = 'integer'
              AND min_age >= 0 AND max_age <= 120 AND min_age <= max_age
              AND min_age <= ? AND max_age >= ?
              AND (? = 'either' OR kind = ?)
              AND (? IS NULL OR id = ?)
            ORDER BY id
        """, (oldest, youngest, kind, kind, item_id, item_id))
        items = []
        for row in rows:
            item = dict(row) | {"topics": json.loads(row["topics"]), "metadata": json.loads(row["metadata"])}
            item["display"] = catalogue_display(item)
            items.append(item)
        return items


def features(preferences, item):
    requested = set(preferences.get("topics", []))
    tags = item["topics"]
    matching = requested.intersection(tags)
    midpoint = (item["min_age"] + item["max_age"]) / 2
    return [
        float(bool(matching)), float(bool(tags and tags[0] in requested)),
        len(matching) / max(1, len(requested)),
        1 / (1 + abs(preferences["age"] - midpoint)),
        len(matching) / max(1, len(tags)),
        float(item["kind"] == "book"), float(item["kind"] == "video"),
        *(float(topic in matching) for topic in TOPICS),
    ]


class Ranker:
    """A trainable multilayer perceptron with one tanh hidden layer."""

    def __init__(self, seed=27):
        rng = np.random.default_rng(seed)
        self.w1 = rng.normal(0, 0.2, (len(FEATURES), 10))
        self.b1 = np.zeros(10)
        self.w2 = rng.normal(0, 0.2, 10)
        self.b2 = 0.0

    def forward(self, inputs):
        hidden = np.tanh(inputs @ self.w1 + self.b1)
        logits = hidden @ self.w2 + self.b2
        return hidden, 1 / (1 + np.exp(-np.clip(logits, -40, 40)))

    def fit(self, inputs, labels, epochs=650, rate=0.15):
        for _ in range(epochs):
            hidden, scores = self.forward(inputs)
            error = (scores - labels) / len(labels)
            hidden_error = error[:, None] * self.w2 * (1 - hidden ** 2)
            self.w1 -= rate * (inputs.T @ hidden_error)
            self.b1 -= rate * hidden_error.sum(axis=0)
            self.w2 -= rate * (hidden.T @ error)
            self.b2 -= rate * error.sum()

    def score(self, preferences, candidates):
        if not candidates:
            return []
        _, scores = self.forward(np.array([features(preferences, item) for item in candidates]))
        return scores.tolist()

    def save(self, path):
        path.write_text(json.dumps({
            "features": FEATURES, "w1": self.w1.tolist(), "b1": self.b1.tolist(),
            "w2": self.w2.tolist(), "b2": float(self.b2),
        }, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path):
        artifact = json.loads(path.read_text(encoding="utf-8"))
        if artifact["features"] != list(FEATURES):
            raise ValueError("The model's feature schema changed. Run train.py again.")
        model = cls()
        model.w1 = np.array(artifact["w1"])
        model.b1 = np.array(artifact["b1"])
        model.w2 = np.array(artifact["w2"])
        model.b2 = float(artifact["b2"])
        return model


def recommend(path, model, preferences, limit=3):
    candidates = eligible_items(path, preferences["age"], preferences.get("kind", "either"))
    # An explicit topic with zero catalogue matches should produce a no-match response.
    requested = set(preferences.get("topics", []))
    if requested:
        candidates = [item for item in candidates if requested.intersection(item["topics"])]
    scores = model.score(preferences, candidates)
    ranked = sorted(zip(candidates, scores), key=lambda pair: (-pair[1], pair[0]["id"]))
    return [
        item | {"score": round(score, 4),
                "matched_topics": sorted(requested.intersection(item["topics"]))}
        for item, score in ranked[:limit]
    ]
