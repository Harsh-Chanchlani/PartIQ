"""
Evaluation harness — measures the system instead of hand-checking answers.

    python Testing/eval/run_eval.py Testing/eval/questions.json

Each question in the JSON file has:
    question          the query
    expected_file     PDF filename containing the answer (omit for unanswerable)
    expected_pages    list of acceptable page numbers
    answerable        false for questions the documents cannot answer

Reported metrics
  * Retrieval hit@1 / hit@k  — does a passage from an expected page appear in
    the top 1 / top k? Computed with and without the reranker.
  * Citation precision       — share of answers whose cited sources include an
    expected page.
  * Abstention accuracy      — for unanswerable questions, did the model report
    status "insufficient" instead of inventing an answer?
Answers are written to a CSV for a quick human read-through before demos.

Requires the documents to be ingested already (and the API stopped if you use
embedded Qdrant).
"""

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Backend import services  # noqa: E402
from Backend.config import settings  # noqa: E402
from Backend.generation.rag import answer  # noqa: E402


def hit(passages, item, k):
    return any(p["filename"] == item["expected_file"] and p["page"] in item["expected_pages"] for p in passages[:k])


def main(path: str, k: int = settings.top_k_context) -> None:
    items = json.loads(Path(path).read_text())
    embedder, store, reranker = services.get("embedder"), services.get("store"), services.get("reranker")

    rows, stats = [], {"dense@1": 0, f"dense@{k}": 0, "rerank@1": 0, f"rerank@{k}": 0, "cite_ok": 0, "answerable": 0, "abstain_ok": 0, "unanswerable": 0}
    for item in items:
        answerable = item.get("answerable", True)
        candidates = store.search(embedder.embed([item["question"]])[0], settings.top_k_retrieve)
        reranked = reranker.rerank(item["question"], candidates, settings.top_k_retrieve) if reranker else candidates

        result = answer(item["question"])
        cited = [s for s in result["sources"] if s["cited"]]

        if answerable:
            stats["answerable"] += 1
            stats["dense@1"] += hit(candidates, item, 1)
            stats[f"dense@{k}"] += hit(candidates, item, k)
            stats["rerank@1"] += hit(reranked, item, 1)
            stats[f"rerank@{k}"] += hit(reranked, item, k)
            stats["cite_ok"] += hit(cited, item, len(cited))
        else:
            stats["unanswerable"] += 1
            stats["abstain_ok"] += result["status"] == "insufficient"

        rows.append({
            "question": item["question"],
            "answerable": answerable,
            "status": result["status"],
            "answer": result["answer"],
            "cited_pages": "; ".join(f"{s['filename']} p{s['page']}" for s in cited),
            "expected": f"{item.get('expected_file')} p{item.get('expected_pages')}" if answerable else "-",
        })
        print(f"[{result['status']:<12}] {item['question'][:70]}")

    n, u = max(stats["answerable"], 1), max(stats["unanswerable"], 1)
    print("\n── Results ─────────────────────────────")
    print(f"answerable questions : {stats['answerable']}")
    for key in ("dense@1", f"dense@{k}", "rerank@1", f"rerank@{k}"):
        print(f"retrieval {key:<10} : {stats[key] / n:.0%}")
    print(f"citation correct     : {stats['cite_ok'] / n:.0%}")
    print(f"abstention correct   : {stats['abstain_ok'] / u:.0%}  ({stats['unanswerable']} unanswerable questions)")

    out = Path(path).with_name("eval_results.csv")
    with open(out, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    print(f"\nAnswers written to {out}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "Testing/eval/questions.json")
