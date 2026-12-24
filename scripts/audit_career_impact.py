"""Read-only career-rating audit, sensitivity grid and reproducible exports.

Run with --snapshot PATH to replay frozen facts, or --refresh-snapshot to read
DATABASE_URL in a repeatable-read, read-only transaction. This never applies
ratings or modifies player data. Historical controls are opt-in, audit-only.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import csv
from dataclasses import asdict
from datetime import date, datetime, timezone
import hashlib
import gzip
import json
from pathlib import Path
import sys
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.services.impact_audit_data import load_audit_snapshot, load_external_benchmark_rows, resolve_benchmarks
from backend.services.impact_evaluation import SCOPES, combine_scope, compare_scores, describe, quantile, summarize
from backend.services.impact_experiments import BASELINE_CONFIG, experiment_scenarios, score_experiment
from backend.services.player_impact import CAREER_OUTPUT_SCALES


def output_scales(rows):
    output = {}
    for fmt in ("Test", "ODI", "T20I", "T20"):
        output[fmt] = {}
        for skill, field in (("batting", "runs"), ("bowling", "wickets")):
            eligible = [r for r in rows if r["format"] == fmt and r.get("audit_full_career")
                        and r.get(field) is not None and r[field] > 0]
            values = [float(r[field]) for r in eligible]
            scale = CAREER_OUTPUT_SCALES[fmt][skill]
            output[fmt][skill] = {"positive_output_careers": len(values), "current_scale": scale,
                "output_percentiles": {str(int(p * 100)): quantile(values, p) for p in (.1, .25, .5, .75, .9, .99)},
                "at_or_above_one_scale": sum(v >= scale for v in values),
                "at_or_above_two_scales": sum(v >= 2 * scale for v in values),
                "at_or_above_three_scales": sum(v >= 3 * scale for v in values),
                "current_scale_percentile": 100 * sum(v <= scale for v in values) / len(values) if values else None,
                "last_match_cohorts": {cohort: {"n": len(group := [float(r[field]) for r in eligible if r["audit_last_match_cohort"] == cohort]),
                                                    "median_output": quantile(group, .5)}
                                       for cohort in sorted({r["audit_last_match_cohort"] for r in eligible})}}
    return output


def masking_test(rows, config):
    """Mask observed BF to expose optimistic incomplete-metric sensitivity."""
    complete = [r for r in rows if r.get("audit_full_career") and r.get("balls_faced") is not None
                and r["balls_faced"] > 0 and r.get("batting_innings", 0) >= 3]
    masked = deepcopy(complete)
    for row in masked:
        row["balls_faced"] = None
    before, after = score_experiment(complete, config), score_experiment(masked, config)
    deltas = [b["impact_score"] - a["impact_score"] for a, b in zip(before, after)
              if a["impact_score"] is not None and b["impact_score"] is not None]
    return {"config": config.name, "masked_field": "balls_faced", "complete_format_rows": len(complete),
            "paired_rated": len(deltas), "increased": sum(d > .005 for d in deltas),
            "decreased": sum(d < -.005 for d in deltas), "largest_increase": max(deltas, default=None),
            "largest_decrease": min(deltas, default=None),
            "conclusion": "Sensitivity only: dropping an observed metric is not guaranteed conservative. Do not promote this policy by default."}


def make_charts(baseline, candidate, path):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    matplotlib.rcParams["svg.hashsalt"] = "crease-impact-audit-v1"
    old = [r for r in combine_scope(baseline, "International") if r["verified"] and r["impact_score"] is not None]
    new = [r for r in combine_scope(candidate, "International") if r["verified"] and r["impact_score"] is not None]
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.3), constrained_layout=True)
    axes[0].hist([[r["impact_score"] for r in old], [r["impact_score"] for r in new]],
                 bins=range(0, 105, 5), label=["Career v3", "Selected candidate"], color=["#63728b", "#299477"])
    axes[0].set(xlabel="International Career Impact", ylabel="Verified careers", title="Observed catalog distribution")
    axes[0].legend(frameon=False)
    old_map = {r["person_id"]: r for r in old}
    for role, color in (("batting", "#527fa6"), ("bowling", "#ce9b41"), ("allrounder", "#299477"), ("unknown", "#999999")):
        pairs = [(old_map[r["person_id"]]["impact_score"], r["impact_score"]) for r in new
                 if r["person_id"] in old_map and r["role"] == role]
        axes[1].scatter([a for a, _ in pairs], [b for _, b in pairs], s=8, alpha=.45, c=color, label=role)
    axes[1].plot([0, 100], [0, 100], color="#777777", linewidth=.8)
    axes[1].set(xlabel="Career v3", ylabel="Selected candidate", title="Same-player sensitivity", xlim=(0, 100), ylim=(0, 100))
    axes[1].legend(frameon=False, fontsize=8)
    fig.suptitle("Descriptive audit — catalog role labels are unvalidated; no desired score distribution")
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, format="svg", metadata={"Date": None}); plt.close(fig)
    path.write_text("\n".join(line.rstrip() for line in path.read_text(encoding="utf-8").splitlines()) + "\n", encoding="utf-8")


def render_markdown(report, json_path, chart_path):
    baseline = report["baseline"]["International"]["verified"]
    selected = report["selected_candidate"]
    current = report["scenarios"][selected]["distributions"]["International"]["verified"]
    def table(headers, rows):
        return "\n".join(["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |",
                          *("| " + " | ".join(str(x) if x is not None else "—" for x in row) + " |" for row in rows)])
    lines = [f"# Career Impact audit — {report['metadata']['as_of']}", "",
        "This is a frozen-data comparison, not an optimizer targeting famous players or a desired count above 90.", "",
        f"Source revision: `{report['metadata'].get('source_revision')}`. Input fingerprint: `{report['input_fingerprint']}`.", "",
        f"The population contains **{report['metadata']['deduplicated_people']:,} people / {report['metadata']['deduplicated_format_rows']:,} format records** after provider-ID deduplication. "
        f"Collapsed {report['metadata']['aliases_collapsed']} duplicate owners and {report['metadata']['duplicate_format_rows_removed']} overlapping format records; held {report['metadata']['held_identity_components']} identity components.", "",
        "## Baseline and selected structural candidate", "",
        f"Selected scenario: `{selected}`. Numerical parameters remain explicit design choices, not statistically established optima.", "",
        table(["Verified international careers", "v3", "Candidate"],
              [(key, baseline[key], current[key]) for key in ("total", "rated", "unrated", "mean", "median", "standard_deviation_population", "at_least_80", "at_least_90", "at_least_95", "rounded_100")]), "",
        "Standard deviation uses the population denominator; percentiles use linear interpolation (R-7). Unknown ratings stay outside score moments and inside total/unrated counts.", "",
        table(["Percentile", "v3", "Candidate"], [(p, baseline["percentiles"][p], current["percentiles"][p]) for p in ("10", "25", "50", "75", "90", "99")]), "",
        "## Format comparison", "",
        table(["Format", "Rated v3", "Mean v3", "Mean candidate", "90+ v3", "90+ candidate", "95+ candidate"],
              [(scope, (b := report["baseline"][scope]["verified"])["rated"], b["mean"],
                (n := report["scenarios"][selected]["distributions"][scope]["verified"])["mean"], b["at_least_90"], n["at_least_90"], n["at_least_95"])
               for scope in SCOPES[1:]]), "",
        "## Catalog-role cohorts", "",
        "These labels are metadata diagnostics, not validated genuine-allrounder ground truth. The scoring formula does not read role labels. Wicketkeeping/fielding value is not recorded.", "",
        table(["Catalog role", "Rated v3", "Mean v3", "Mean candidate", "Mean change"],
              [(role, (b := report["baseline"]["International"]["by_role"][role])["rated"], b["mean"],
                report["scenarios"][selected]["distributions"]["International"]["by_role"][role]["mean"],
                report["scenarios"][selected]["changes"]["International"]["by_role_mean_delta"].get(role))
               for role in ("batting", "bowling", "allrounder", "unknown")]), "",
        "## Whole-population sensitivity grid", "",
        "One-factor changes are evaluated separately from combined structural candidates. Output-scale trials include each format and discipline separately. No ratio or scale is selected by fitting named-player scores.", "",
        table(["Scenario", "Mean", "80+", "90+", "95+", "Mean change", "Lost ratings"],
              [(name, (d := data["distributions"]["International"]["verified"])["mean"], d["at_least_80"], d["at_least_90"], d["at_least_95"],
                data["changes"]["International"]["mean_delta"], data["changes"]["International"]["lost_ratings"])
               for name, data in report["scenarios"].items()]), "",
        "## Requested historical controls", "",
        "All 21 unique requested people are retained; Wasim Akram is counted once under bowling. Three absent historical players are audit-only controls and never enter population denominators. A dagger marks incomplete core evidence: that numeric score is not a complete-career comparison.", "",
        table(["Player", "Group", "v3", "Candidate", "Coverage"],
              [(b["name"] + (" †" if b.get("coverage") == "verified_core_incomplete" else ""), b["group"], b["scores"].get("baseline_current_v3", {}).get("International"), b["scores"].get(selected, {}).get("International"),
                b.get("coverage", b["status"])) for b in report["benchmarks"]]), "",
        "## Coverage, era and interpretation limits", "",
        "The post-2000 catalog is a selected population, not all cricketers in history. Full-career summaries recover years/opponents for catalog members but do not remove membership bias. Fixed references do not adjust for opposition strength; associate and Full Member performances must not be read as context-adjusted greatness.", "",
        "True debut-year eras are unavailable in the stored source metadata. The JSON includes explicitly labelled last-source-appearance cohorts with unknown-date counts; these are neither debut eras nor retirement claims.", "",
        "The historical control crosscheck found incomplete/disagreeing old balls data. Unverified Test BF remains unknown; no career strike rate is manufactured. Missing-metric reweighting remains a sensitivity scenario because hiding an observed weak metric can raise a rating.", "",
        table(["Missing-BF scenario", "Paired format records", "Increased", "Decreased", "Largest increase"],
              [(x["config"], x["paired_rated"], x["increased"], x["decreased"], x["largest_increase"]) for x in report["missingness_stress_tests"]]), "",
        f"Full machine-readable distributions, source-coverage counts, role/primary cross-tabs, contribution percentiles and model configurations: [{json_path.name}.gz]({json_path.name}.gz).", "",
        f"![Population distribution and same-player comparison]({chart_path.name})" if chart_path else "", "",
        "See [structural review](../impact-method-review.md) for the v3 switch counterexamples and bounded Model C proof. Era/opposition adjustment, source completeness and keeping/fielding remain future work rather than invented model inputs."]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--refresh-snapshot", action="store_true")
    parser.add_argument("--historical-controls", action="store_true")
    parser.add_argument("--full-grid", action="store_true")
    parser.add_argument("--selected", default="adaptive_012_broad_quality_gate")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/reports/impact-calibration-2026-12-24.json")
    parser.add_argument("--csv", type=Path, default=ROOT / "data/analytics/impact-calibration-2026-12-24.csv")
    parser.add_argument("--charts", action="store_true")
    args = parser.parse_args()
    if args.refresh_snapshot or not args.snapshot.exists():
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
        from backend.utils.database import SessionLocal
        with SessionLocal() as db:
            if db.get_bind().dialect.name == "postgresql":
                db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            snapshot = load_audit_snapshot(db)
            db.rollback()
    else:
        snapshot = json.loads(gzip.decompress(args.snapshot.read_bytes()).decode("utf-8") if args.snapshot.suffix == ".gz"
                              else args.snapshot.read_text(encoding="utf-8"))
    if args.historical_controls and not snapshot.get("external_benchmark_rows"):
        extra = load_external_benchmark_rows(snapshot["benchmarks"], cache_dir=args.snapshot.parent / "crease-impact-historical-controls")
        snapshot["external_benchmark_rows"] = extra["rows"]
        snapshot["external_benchmark_held"] = extra["held"]
        snapshot["benchmarks"] = resolve_benchmarks(snapshot["rows"], extra["rows"])
    args.snapshot.parent.mkdir(parents=True, exist_ok=True)
    snapshot_bytes = json.dumps(snapshot, default=str).encode("utf-8")
    if args.snapshot.suffix == ".gz":
        args.snapshot.write_bytes(gzip.compress(snapshot_bytes, mtime=0))
    else:
        args.snapshot.write_bytes(snapshot_bytes)
    if not snapshot["metadata"]["snapshot_revision_stable"]:
        raise RuntimeError("Source revision changed during snapshot; repeat the read-only capture")
    scenarios = experiment_scenarios(include_per_format_scales=args.full_grid)
    if args.selected not in {c.name for c in scenarios}:
        parser.error("Selected scenario is not in the declared sensitivity grid")
    population = snapshot["rows"]
    controls = snapshot.get("external_benchmark_rows", [])
    all_rows = population + controls
    baseline = score_experiment(population, BASELINE_CONFIG)
    report = {"metadata": snapshot["metadata"], "input_fingerprint": hashlib.sha256(json.dumps(all_rows, sort_keys=True, default=str).encode()).hexdigest(),
              "selected_candidate": args.selected, "baseline": summarize(baseline),
              "contribution_scales": output_scales(population), "identity_conflicts": snapshot["conflicts"],
              "benchmarks": deepcopy(snapshot["benchmarks"]), "scenarios": {}, "missingness_stress_tests": []}
    for b in report["benchmarks"]:
        b["scores"] = {}
    args.csv.parent.mkdir(parents=True, exist_ok=True)
    selected_rows = None
    fields = ("scenario", "person_id", "name", "scope", "role", "verified", "coverage", "impact_score", "score_unrounded", "provisional", "primary_discipline", "support_bonus", "primary_quality", "primary_contribution", "last_source_match_date", "last_match_cohort", "external_benchmark")
    with args.csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore"); writer.writeheader()
        for config in scenarios:
            scored = score_experiment(all_rows, config)
            pop = [r for r in scored if not r.get("audit_external_benchmark")]
            report["scenarios"][config.name] = {"config": asdict(config), "distributions": summarize(pop), "changes": compare_scores(baseline, pop)}
            for scope in SCOPES:
                people = combine_scope(scored, scope)
                by_id = {r["person_id"]: r for r in people}
                for row in people:
                    writer.writerow({"scenario": config.name, **row})
                for b in report["benchmarks"]:
                    if b["audit_person_id"] in by_id:
                        r = by_id[b["audit_person_id"]]
                        b["scores"].setdefault(config.name, {})[scope] = r["impact_score"]
                        b["coverage"] = r["coverage"] if scope == "International" else b.get("coverage")
            if config.missing_metric_policy != "strict":
                report["missingness_stress_tests"].append(masking_test(population, config))
            if config.name == args.selected:
                selected_rows = pop
            print(f"Evaluated {config.name}", flush=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    args.output.with_suffix(".json.gz").write_bytes(gzip.compress(args.output.read_bytes(), mtime=0))
    args.output.with_name("impact-input-2026-12-24.json.gz").write_bytes(gzip.compress(snapshot_bytes, mtime=0))
    chart = args.output.with_suffix(".svg") if args.charts else None
    if chart:
        make_charts(baseline, selected_rows, chart)
    args.output.with_suffix(".md").write_text(render_markdown(report, args.output, chart), encoding="utf-8")
    print(json.dumps({"report": str(args.output), "csv": str(args.csv), "scenarios": len(scenarios),
                      "input_people": report["metadata"]["deduplicated_people"], "selected": args.selected}))


if __name__ == "__main__":
    main()
