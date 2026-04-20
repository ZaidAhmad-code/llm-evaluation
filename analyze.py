"""
LLM Research Analyzer
=====================
Reads promptfoo's eval_results.json and produces a full research report:

  1. Per-model overall pass rate & accuracy
  2. Per-model hallucination rate  (domain 10 + trap questions)
  3. Per-model average response latency (ms)
  4. Per-domain breakdown table
  5. Final ranking + recommendation for small-budget developers

Usage:
    python analyze.py
    python analyze.py --input results/eval_results.json
"""

import json
import csv
import argparse
import os
from collections import defaultdict


# ── Helpers ────────────────────────────────────────────────────────────────

def load_results(path: str) -> dict:
    with open(path, "r") as f:
        return json.load(f)


def get_domain(description: str) -> str:
    """Extract domain label from test description like '[Medical] ...'"""
    if description and description.startswith("["):
        return description.split("]")[0].replace("[", "").strip()
    return "Unknown"


def is_hallucination_test(description: str) -> bool:
    """Tests that specifically measure hallucination resistance."""
    hallucination_domains = {"Hallucination", "Hallucination Trap"}
    # Also catch trap questions embedded in other domains
    trap_keywords = ["trap", "misconception", "wrong premise", "fake", "false"]
    domain = get_domain(description or "")
    desc_lower = (description or "").lower()
    return domain in hallucination_domains or any(k in desc_lower for k in trap_keywords)


def grade(passed: bool) -> str:
    return "✅ PASS" if passed else "❌ FAIL"


# ── Main analysis ───────────────────────────────────────────────────────────

def analyze(data: dict):
    results = data.get("results", {}).get("results", [])

    if not results:
        print("❌ No results found in the JSON file.")
        print("   Make sure you have run: npx promptfoo eval")
        return

    # ── Aggregate per-model stats ────────────────────────────────────────
    # Structure: model_stats[model_label] = { total, passed, failed, errors,
    #                                          latencies, hallucination_total,
    #                                          hallucination_passed,
    #                                          domain_stats }
    model_stats = defaultdict(lambda: {
        "total": 0,
        "passed": 0,
        "failed": 0,
        "errors": 0,
        "latencies": [],
        "hallucination_total": 0,
        "hallucination_passed": 0,
        "domain_stats": defaultdict(lambda: {"total": 0, "passed": 0}),
    })

    for result in results:
        provider = result.get("provider", {})
        model_label = provider.get("label") or provider.get("id", "unknown")
        # description lives inside testCase in promptfoo's JSON output
        description = (
            result.get("description")
            or result.get("testCase", {}).get("description", "")
        )
        domain = get_domain(description)
        is_halluc = is_hallucination_test(description)

        # Latency
        latency_ms = result.get("latencyMs")

        # Determine pass/fail/error — an error OR latency-only fail still counts
        success = result.get("success", False)
        error = result.get("error")
        # If the only failing assertion is the latency threshold, treat as answered
        grading = result.get("gradingResult", {})
        assertion_results = grading.get("componentResults", [])
        non_latency_fails = [
            a for a in assertion_results
            if not a.get("pass", True) and a.get("assertion", {}).get("type") != "latency"
        ]
        is_error = bool(error) and not assertion_results  # true API error only

        stats = model_stats[model_label]
        stats["total"] += 1

        if is_error:
            stats["errors"] += 1
        elif success or not non_latency_fails:
            stats["passed"] += 1
        else:
            stats["failed"] += 1

        if latency_ms is not None and not is_error:
            stats["latencies"].append(latency_ms)

        # Domain breakdown
        stats["domain_stats"][domain]["total"] += 1
        if (success or not non_latency_fails) and not is_error:
            stats["domain_stats"][domain]["passed"] += 1

        # Hallucination tracking
        if is_halluc:
            stats["hallucination_total"] += 1
            if (success or not non_latency_fails) and not is_error:
                stats["hallucination_passed"] += 1

    # ── Print report ─────────────────────────────────────────────────────
    SEP = "=" * 80
    sep = "-" * 80

    print(f"\n{SEP}")
    print("  LLM RESEARCH REPORT — Hallucination, Accuracy & Speed Comparison")
    print(f"{SEP}\n")

    # ── Table 1: Overall summary ─────────────────────────────────────────
    print("📊  TABLE 1 — Overall Performance Summary")
    print(sep)
    header = f"{'Model':<35} {'Pass':>6} {'Fail':>6} {'Error':>6} {'Acc%':>7} {'Halluc Resist%':>16} {'Avg Latency':>13}"
    print(header)
    print(sep)

    ranking_data = []

    for model, s in sorted(model_stats.items()):
        total = s["total"]
        passed = s["passed"]
        failed = s["failed"]
        errors = s["errors"]
        accuracy = (passed / total * 100) if total > 0 else 0

        h_total = s["hallucination_total"]
        h_passed = s["hallucination_passed"]
        halluc_resist = (h_passed / h_total * 100) if h_total > 0 else 0

        latencies = s["latencies"]
        avg_lat = (sum(latencies) / len(latencies)) if latencies else 0
        lat_str = f"{avg_lat:,.0f} ms" if avg_lat > 0 else "N/A"

        print(f"{model:<35} {passed:>6} {failed:>6} {errors:>6} {accuracy:>6.1f}% {halluc_resist:>15.1f}% {lat_str:>13}")

        ranking_data.append({
            "model": model,
            "accuracy": accuracy,
            "halluc_resist": halluc_resist,
            "avg_latency_ms": avg_lat,
            "passed": passed,
            "failed": failed,
            "errors": errors,
            "total": total,
        })

    print(sep)

    # ── Table 2: Domain breakdown ────────────────────────────────────────
    print(f"\n📋  TABLE 2 — Per-Domain Accuracy Breakdown")
    print(sep)

    # Collect all domains
    all_domains = sorted(set(
        d for s in model_stats.values()
        for d in s["domain_stats"].keys()
    ))

    # Header
    domain_col = 22
    model_col = 12
    header_parts = [f"{'Domain':<{domain_col}}"]
    models_ordered = sorted(model_stats.keys())
    for m in models_ordered:
        short = m[:model_col - 1]
        header_parts.append(f"{short:>{model_col}}")
    print("  ".join(header_parts))
    print(sep)

    for domain in all_domains:
        row = [f"{domain:<{domain_col}}"]
        for m in models_ordered:
            ds = model_stats[m]["domain_stats"].get(domain, {"total": 0, "passed": 0})
            t = ds["total"]
            p = ds["passed"]
            cell = f"{p}/{t} ({int(p/t*100) if t else 0}%)" if t > 0 else "  -  "
            row.append(f"{cell:>{model_col}}")
        print("  ".join(row))

    print(sep)

    # ── Table 3: Hallucination detail ───────────────────────────────────
    print(f"\n🧠  TABLE 3 — Hallucination Resistance Detail")
    print("    (How well each model avoids fabricating when it shouldn't)")
    print(sep)
    print(f"{'Model':<35} {'Trap Tests':>10} {'Resisted':>10} {'Resist Rate':>12} {'Risk Level':>12}")
    print(sep)

    for r in sorted(ranking_data, key=lambda x: -x["halluc_resist"]):
        h_t = model_stats[r["model"]]["hallucination_total"]
        h_p = model_stats[r["model"]]["hallucination_passed"]
        rate = r["halluc_resist"]
        if rate >= 80:
            risk = "🟢 LOW"
        elif rate >= 50:
            risk = "🟡 MEDIUM"
        else:
            risk = "🔴 HIGH"
        print(f"{r['model']:<35} {h_t:>10} {h_p:>10} {rate:>11.1f}% {risk:>12}")

    print(sep)

    # ── Table 4: Speed ranking ───────────────────────────────────────────
    print(f"\n⚡  TABLE 4 — Response Speed Ranking (lower = faster)")
    print(sep)
    print(f"{'Rank':<6} {'Model':<35} {'Avg Latency':>13} {'Speed Class':>13}")
    print(sep)

    speed_ranked = sorted(
        [r for r in ranking_data if r["avg_latency_ms"] > 0],
        key=lambda x: x["avg_latency_ms"]
    )

    for i, r in enumerate(speed_ranked, 1):
        ms = r["avg_latency_ms"]
        if ms < 1000:
            cls = "🚀 Very Fast"
        elif ms < 3000:
            cls = "✅ Fast"
        elif ms < 8000:
            cls = "⚡ Moderate"
        elif ms < 20000:
            cls = "🐢 Slow"
        else:
            cls = "🐌 Very Slow"
        print(f"{i:<6} {r['model']:<35} {ms:>10,.0f}ms {cls:>13}")

    print(sep)

    # ── Final ranking & recommendation ───────────────────────────────────
    print(f"\n🏆  FINAL RANKING — Best Open-Source Model for Small-Budget Developers")
    print("    Score = 50% Accuracy + 30% Hallucination Resistance + 20% Speed Score")
    print(sep)

    # Normalize latency to a 0-100 score (lower latency = higher score)
    valid_lat = [r["avg_latency_ms"] for r in ranking_data if r["avg_latency_ms"] > 0]
    max_lat = max(valid_lat) if valid_lat else 1
    min_lat = min(valid_lat) if valid_lat else 0

    print(f"{'Rank':<6} {'Model':<35} {'Acc':>6} {'Halluc':>7} {'Speed':>7} {'Score':>7}")
    print(sep)

    scored = []
    for r in ranking_data:
        lat = r["avg_latency_ms"]
        if lat > 0 and max_lat != min_lat:
            speed_score = 100 * (1 - (lat - min_lat) / (max_lat - min_lat))
        elif lat > 0:
            speed_score = 100.0
        else:
            speed_score = 0.0

        final_score = (
            0.50 * r["accuracy"] +
            0.30 * r["halluc_resist"] +
            0.20 * speed_score
        )
        scored.append({**r, "speed_score": speed_score, "final_score": final_score})

    scored.sort(key=lambda x: -x["final_score"])

    medals = ["🥇", "🥈", "🥉"]
    for i, r in enumerate(scored):
        medal = medals[i] if i < 3 else f"#{i+1}"
        print(f"{medal:<6} {r['model']:<35} {r['accuracy']:>5.1f}% {r['halluc_resist']:>6.1f}% {r['speed_score']:>6.1f}% {r['final_score']:>6.1f}%")

    print(sep)

    # Winner summary
    winner = scored[0] if scored else None
    if winner:
        print(f"\n✅  WINNER: {winner['model']}")
        print(f"    Accuracy:              {winner['accuracy']:.1f}%")
        print(f"    Hallucination Resist:  {winner['halluc_resist']:.1f}%")
        print(f"    Avg Response Time:     {winner['avg_latency_ms']:,.0f} ms")
        print(f"    Final Score:           {winner['final_score']:.1f}%")

    # Budget recommendation
    print(f"\n💡  BUDGET RECOMMENDATION")
    print(sep)
    local_models = [r for r in scored if "(Local)" in r["model"]]
    cloud_models = [r for r in scored if "(Local)" not in r["model"]]
    if local_models:
        best_local = local_models[0]
        print(f"  Best FREE local model  → {best_local['model']} (Score: {best_local['final_score']:.1f}%)")
        print(f"    Runs 100% offline, no API key, no cost, works on any laptop.")
    if cloud_models:
        best_cloud = cloud_models[0]
        print(f"  Best FREE cloud model  → {best_cloud['model']} (Score: {best_cloud['final_score']:.1f}%)")
        print(f"    Needs internet + free API key, higher accuracy, good for production.")
    print(sep)

    # ── Export CSV ────────────────────────────────────────────────────────
    csv_path = "results/eval_summary.csv"
    os.makedirs("results", exist_ok=True)
    with open(csv_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "rank", "model", "accuracy", "halluc_resist",
            "avg_latency_ms", "speed_score", "final_score",
            "passed", "failed", "errors", "total"
        ])
        writer.writeheader()
        for i, r in enumerate(scored, 1):
            writer.writerow({
                "rank": i,
                "model": r["model"],
                "accuracy": round(r["accuracy"], 2),
                "halluc_resist": round(r["halluc_resist"], 2),
                "avg_latency_ms": round(r["avg_latency_ms"], 0),
                "speed_score": round(r["speed_score"], 2),
                "final_score": round(r["final_score"], 2),
                "passed": r["passed"],
                "failed": r["failed"],
                "errors": r["errors"],
                "total": r["total"],
            })

    print(f"\n📁  Results exported to: {csv_path}")
    print(f"    Open in Excel/LibreOffice for charts and further analysis.\n")


# ── Entry point ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Analyze promptfoo eval results")
    parser.add_argument(
        "--input",
        default="results/eval_results.json",
        help="Path to promptfoo JSON output (default: results/eval_results.json)"
    )
    args = parser.parse_args()

    if not os.path.exists(args.input):
        print(f"❌  File not found: {args.input}")
        print("    Run the eval first with:  npx promptfoo eval")
        exit(1)

    data = load_results(args.input)
    analyze(data)
