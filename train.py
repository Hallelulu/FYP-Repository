import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from recommend import ROOT, Ranker, eligible_items, features, initialise_catalogue


def load_cases(path):
    return json.loads(path.read_text(encoding="utf-8"))


def candidate_pool(db, case):
    prefs = case["preferences"]
    candidates = eligible_items(db, prefs["age"], prefs.get("kind", "either"))
    requested = set(prefs.get("topics", []))
    if requested:
        candidates = [item for item in candidates if requested.intersection(item["topics"])]
    unknown = set(case["relevant"]) - {item["id"] for item in candidates}
    if unknown or not case["relevant"]:
        raise ValueError(f'Invalid judgements in {case["id"]}: {unknown}')
    return candidates


def metrics(cases, db, score_fn, k=3):
    totals = {"precision_at_3": 0, "recall_at_3": 0, "ndcg_at_3": 0}
    for case in cases:
        relevant = set(case["relevant"])
        candidates = candidate_pool(db, case)
        scores = score_fn(case["preferences"], candidates)
        ranked = sorted(zip(candidates, scores), key=lambda pair: (-pair[1], pair[0]["id"]))
        hits = [int(item["id"] in relevant) for item, _ in ranked[:k]]
        ideal = sum(1 / math.log2(i + 2) for i in range(min(k, len(relevant))))
        totals["precision_at_3"] += sum(hits) / k
        totals["recall_at_3"] += sum(hits) / len(relevant)
        totals["ndcg_at_3"] += sum(hit / math.log2(i + 2) for i, hit in enumerate(hits)) / ideal
    return {name: round(value / len(cases), 4) for name, value in totals.items()}


def train(output=ROOT / "model.json"):
    cases = load_cases(ROOT / "judgements.json")
    training = cases["train"]
    testing = cases["test"]
    train_queries = {json.dumps(case["preferences"], sort_keys=True) for case in training}
    test_queries = {json.dumps(case["preferences"], sort_keys=True) for case in testing}
    if train_queries & test_queries:
        raise ValueError("Train and test queries must be disjoint.")
    with TemporaryDirectory() as work:
        db = Path(work) / "catalogue.sqlite3"
        initialise_catalogue(db, include_imports=False)
        inputs, labels = [], []
        for case in training:
            for item in candidate_pool(db, case):
                inputs.append(features(case["preferences"], item))
                labels.append(int(item["id"] in case["relevant"]))
        if len(set(labels)) != 2:
            raise ValueError("Training requires both positive and negative examples.")
        model = Ranker()
        model.fit(np.array(inputs), np.array(labels))
        model.save(output)
        def baseline(prefs, candidates):
            requested = set(prefs.get("topics", []))
            return [len(requested.intersection(item["topics"])) for item in candidates]

        return {
            "dataset": "author-assigned labels on fictional catalogue items",
            "training_queries": len(training), "training_pairs": len(labels),
            "held_out_queries": len(testing),
            "topic_overlap_baseline": metrics(testing, db, baseline),
            "ann": metrics(testing, db, model.score),
        }


if __name__ == "__main__":
    report = json.dumps(train(), indent=2)
    (ROOT / "evaluation.json").write_text(report + "\n", encoding="utf-8")
    print(report)
