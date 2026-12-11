"""Evaluate the deployed ANN using manually labelled queries for real titles."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from recommend import ROOT, Ranker, eligible_items, initialise_catalogue
from train import metrics


# These are explicit demo relevance judgements, not child or parent feedback.
CASES = [
    ("Rocket launch and how rockets work", 10, "video", ["space", "engineering"],
     ["real-nasa-launching-into-space"]),
    ("Learn about nebulae or eclipses", 10, "video", ["space"],
     ["real-nasa-nebula", "real-nasa-eclipse-snap"]),
    ("A story about going to the Moon", 8, "book", ["space"],
     ["real-midnight-on-the-moon"]),
    ("Ocean adventure with dolphins", 8, "book", ["ocean", "adventure"],
     ["real-dolphins-at-daybreak"]),
    ("Animal adventures with dinosaurs or rainforest animals", 7, "book", ["animals", "adventure"],
     ["real-dinosaurs-before-dark", "real-afternoon-on-the-amazon"]),
    ("A story with a robot and wild animals", 10, "book", ["engineering", "animals"],
     ["real-wild-robot"]),
    ("Learn about worms and their habitat", 7, "video", ["animals"],
     ["combined-f1bc6526f6696075"]),
    ("Learn about Earth’s water and oceans", 9, "video", ["ocean", "nature"],
     ["real-nasa-water"]),
]


def evaluate():
    cases = [
        {"id": prompt, "preferences": {"age": age, "kind": kind, "topics": topics}, "relevant": relevant}
        for prompt, age, kind, topics, relevant in CASES
    ]
    model = Ranker.load(ROOT / "model.json")
    with TemporaryDirectory() as directory:
        path = Path(directory) / "catalogue.sqlite3"
        initialise_catalogue(path)
        for case in cases:
            prefs = case["preferences"]
            real_ids = {item["id"] for item in eligible_items(path, prefs["age"], prefs["kind"]) if item["url"]}
            if not set(case["relevant"]) <= real_ids:
                raise ValueError(f"Expected real, age-eligible titles for {case['id']}")

        def topic_overlap(prefs, candidates):
            requested = set(prefs["topics"])
            return [len(requested.intersection(item["topics"])) for item in candidates]

        return {
            "dataset": "Manual prototype relevance labels for real ChatterBox titles",
            "scope": "Eight structured queries on a fresh demo catalogue. Labels are author-assigned and may omit other relevant items. This measures ranking, excluding language understanding.",
            "query_count": len(cases),
            "cases": cases,
            "topic_overlap_baseline": metrics(cases, path, topic_overlap),
            "ann": metrics(cases, path, model.score),
        }


if __name__ == "__main__":
    report = json.dumps(evaluate(), indent=2, ensure_ascii=False) + "\n"
    (ROOT / "real_catalogue_evaluation.json").write_text(report, encoding="utf-8")
    print(report)
