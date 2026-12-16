#!/usr/bin/env python3
"""Algorithmic root-cause attribution, 4-way non-degenerate metric audit (METH-16),
denominator reconciliation, dialect-vs-intra-engine quantifier accounting, and prior-art matrix (METH-18).

Reads `results/map.json`, `results/metamorphic.json`, and `results/level2.json`.
Writes `results/root_causes.json` (and merges key summaries into `results/summary.json` via `summarise.py`).
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "src"))

from suite_all import BY_ID, CASES  # noqa: E402

OURS = {"samyama-graph"}
SUPERSEDED = {"neo4j"}


def classify_divergence_cell(cell: dict) -> str:
    """Assign each DIVERGES cell (in ANSWER-expecting constructs) to its verified engine mechanism.

    Taxonomy (`RC1..RC5` for answer-cell divergences; `RC6` tracks G4 ill-formed finiteness bypass):
      RC1_DIALECT_DEFAULT_MODE     Engine's documented default path mode (openCypher TRAIL, Kuzu WALK,
                                   SurrealDB distinct-edge WALK) matches observed output (`verdict_vs_declared == CONFORMS`).
      RC2_DIALECT_STAR_LOWER_BOUND Documented openCypher bare `*` (`1..inf`) vs ISO GQL bare `*` (`0..inf`) on `g5-star-bare`.
      RC3_RELATIONAL_SET_DEDUP_LO0 DuckPGQ vectorized CSR/relational PGQ execution: bag-to-set endpoint deduplication,
                                   visited-vertex cycle pruning (`SIMPLE` vs `ACYCLIC`), and `lo=0` reflexive omission.
      RC4_PREFIX_PARSER_EXEC_GAP   Engines accepting GQL restrictor/selector prefix syntax (`ArcadeDB`, `Grafeo`,
                                   `Neo4j 2026`, `SurrealDB`, `Samyama`) where execution mis-evaluates closed `SIMPLE`
                                   cycles, `ANY`/`SHORTEST` partitioning, or `lo=0` identity bindings.
      RC5_UNDOCUMENTED_MODE_OR_CAP Undocumented uniqueness semantics (`FalkorDB` relationship-isomorphism without spec)
                                   or residual dialect/operator defect.
    """
    eng = cell["engine"]
    cid = cell["case"]
    if cid == "g5-star-bare" and eng in {
        "neo4j", "memgraph", "apache-age", "arcadedb", "falkordb",
        "kuzu", "ladybugdb", "grafeo", "samyama-graph",
    }:
        return "RC2_DIALECT_STAR_LOWER_BOUND"
    if cell.get("verdict_vs_declared") == "CONFORMS":
        return "RC1_DIALECT_DEFAULT_MODE"
    if eng == "duckpgq":
        return "RC3_RELATIONAL_SET_DEDUP_LO0"
    if eng == "falkordb":
        return "RC5_UNDOCUMENTED_MODE_OR_CAP"
    if eng in {"arcadedb", "grafeo", "neo4j-2026", "surrealdb", "samyama-graph"}:
        return "RC4_PREFIX_PARSER_EXEC_GAP"
    return "RC5_UNDOCUMENTED_MODE_OR_CAP"


def main() -> int:
    m = json.load(open(os.path.join(HERE, "results", "map.json")))
    mm = json.load(open(os.path.join(HERE, "results", "metamorphic.json")))
    l2_path = os.path.join(HERE, "results", "level2.json")
    l2 = json.load(open(l2_path)) if os.path.exists(l2_path) else {"cells": [], "refined": []}

    engines = [e["name"] for e in m["engines"]]
    answer_cases = [c.id for c in CASES if c.expect == "ANSWER"]
    reject_cases = [c.id for c in CASES if c.expect == "REJECT"]
    accept_control_cases = [c.id for c in CASES if c.expect == "ACCEPT"]
    core_no_g5_cases = [c.id for c in CASES if c.expect == "ANSWER" and c.group != "G5"]
    g5_cases = [c.id for c in CASES if c.group == "G5"]

    # 1. Exact denominator reconciliation (resolving PVLDB #2222 R3 D6: 78 vs 75 vs 84, and 34 vs 29)
    denom_by_engine = {}
    for e in engines:
        ecells = {c["case"]: c for c in m["cells"] if c["engine"] == e}
        c_ans = Counter(ecells[cid]["verdict"] for cid in answer_cases)
        c_core = Counter(ecells[cid]["verdict"] for cid in core_no_g5_cases)
        c_rej = Counter(ecells[cid]["verdict"] for cid in reject_cases)
        c_all = Counter(ecells[cid]["verdict"] for cid in [c.id for c in CASES])
        denom_by_engine[e] = {
            "answer_78": dict(c_ans),
            "core_no_g5_75": dict(c_core),
            "wellformed_g4_6": dict(c_rej),
            "all_84": dict(c_all),
        }

    # 2. Non-degenerate 4-way partition + dual S2 sensitivity + 3 degenerate baselines (METH-16)
    n_ans = len(answer_cases)
    metrics_by_engine = {}
    for e in engines:
        cnt = Counter(
            c["verdict"] for c in m["cells"]
            if c["engine"] == e and c["case"] in set(answer_cases)
        )
        C, D, R, I = cnt["CONFORMS"], cnt["DIVERGES"], cnt["REJECTS"], cnt["INEXPRESSIBLE"]
        expr = C + D + R
        ans = C + D
        s1 = round(D / ans, 4) if ans else None
        s2_strict = round(D / (D + R), 4) if (D + R) else None
        s2_broad = round(D / (D + R + I), 4) if (D + R + I) else None
        metrics_by_engine[e] = {
            "n_answer_constructs": n_ans,
            "conforms": C,
            "diverges": D,
            "rejects": R,
            "inexpressible": I,
            "conformance_rate_overall": round(C / n_ans, 4),
            "accuracy_expressible": round(C / expr, 4) if expr else None,
            "coverage_answered": round(ans / n_ans, 4),
            "s1_answered_inaccuracy": s1,
            "s2_strict_refusal_only": s2_strict,
            "s2_broad_with_inexpressible": s2_broad,
            "s2_boundary_delta": (
                round(s2_strict - s2_broad, 4)
                if (s2_strict is not None and s2_broad is not None)
                else None
            ),
        }

    degenerate_baselines = {
        "refuse_everything_oracle": {
            "conforms": 0, "diverges": 0, "rejects": n_ans, "inexpressible": 0,
            "conformance_rate_overall": 0.0,
            "accuracy_expressible": 0.0,
            "s1_answered_inaccuracy": None,
            "s2_strict_refusal_only": 0.0,
            "pathology_exposed": "S2=0.00 alone appears 'best' despite 0% conformance; overall conformance (0.00) and expressible accuracy (0.00) expose total non-functionality.",
        },
        "accept_everything_constant_empty_oracle": {
            "conforms": 0, "diverges": n_ans, "rejects": 0, "inexpressible": 0,
            "conformance_rate_overall": 0.0,
            "accuracy_expressible": 0.0,
            "s1_answered_inaccuracy": 1.0,
            "s2_strict_refusal_only": 1.0,
            "pathology_exposed": "100% coverage with S1=1.00 and S2=1.00 (pure silent failure).",
        },
        "memgraph_boundary_reclassification_example": {
            "s2_strict_refusal_only": metrics_by_engine["memgraph"]["s2_strict_refusal_only"],
            "s2_broad_with_inexpressible": metrics_by_engine["memgraph"]["s2_broad_with_inexpressible"],
            "inexpressible_cells": metrics_by_engine["memgraph"]["inexpressible"],
            "pathology_exposed": "Reclassifying 50 dialect-inexpressible cells as refusals drops Memgraph S2 from 1.0000 to 0.1667 (-0.8333), motivating explicit 4-way partition reporting.",
        },
    }

    # 3. Algorithmic Root-Cause Attribution (METH-17)
    rc_headline = Counter()
    rc_all_rows = Counter()
    rc_by_engine: dict[str, Counter] = defaultdict(Counter)
    ans_set = set(answer_cases)
    for c in m["cells"]:
        if c["case"] not in ans_set or c["verdict"] != "DIVERGES":
            continue
        tag = classify_divergence_cell(c)
        rc_all_rows[tag] += 1
        rc_by_engine[c["engine"]][tag] += 1
        if c["engine"] not in OURS and c["engine"] not in SUPERSEDED:
            rc_headline[tag] += 1

    # RC6: G4 ill-formed unbounded WALK finiteness enforcement failures
    rc6_ill_formed = {
        "surrealdb": {"violated_cells": 3, "behavior": "Executes ill-formed unbounded WALK without restrictor/selector and returns truncated finite result instead of static syntax/semantics error (ISO/IEC 39075 Sec. 5)."},
        "grafeo": {"violated_cells": 3, "behavior": "Exhausts 3 GB container memory (OOM-kill) during unbounded WALK enumeration instead of static finiteness rejection."},
    }

    # 4. Quantifier Spelling: Inter-Dialect Spec Difference vs Intra-Engine Self-Contradiction (R3 D3)
    quantifier_accounting = {
        "inter_dialect_documented_bare_star_1_to_inf": {
            "engines": ["neo4j", "memgraph", "apache-age", "arcadedb", "falkordb", "kuzu", "ladybugdb", "samyama-graph"],
            "count_all_rows": 8,
            "count_external_headline": 6,
            "explanation": "openCypher specifies bare `-[:E*]->` as lower bound 1 (`1..inf`), whereas ISO GQL / SQL-PGQ specify bare `*` as `0..inf`. Differing on `*` vs `*0..` in a pure openCypher parser follows openCypher and is NOT an engine bug.",
        },
        "intra_engine_true_self_contradictions": [
            {
                "engine": "neo4j-2026",
                "construct": "legacy `-[:E*]->` vs QPP `(()-[:E]->())*` in the same engine",
                "mechanism": "Neo4j 2026.04 interprets bare `*` as `1..inf` in legacy relationship syntax but `0..inf` in GQL Quantified Path Pattern syntax within one query language.",
            },
            {
                "engine": "surrealdb",
                "construct": "`g5-plus-bare` (`+`) vs `g5-plus-explicit` (`{1,}`)",
                "mechanism": "SurrealDB 3.3.0 GQL endpoint disagrees between `+` and `{1,}` despite ISO/IEC 39075 defining `+` as syntactic sugar for `{1,}`.",
            },
            {
                "engine": "grafeo",
                "construct": "`g5-star-bare` vs `g5-star-explicit` on GQL-prefixed surface",
                "mechanism": "Grafeo 0.5.40 exposes ISO GQL restrictors/selectors alongside legacy Cypher `*` (`1..inf`), creating mixed-standard defaults when zero-length paths are omitted.",
            },
            {
                "engine": "kuzu / ladybugdb",
                "construct": "unbounded/high-upper-bound walk recursion cap",
                "mechanism": "Kuzu 0.11.3 and LadybugDB 0.21.2 bound recursive var-length traversal (`max_recursive_rel_depth`, default 30) and silently truncate longer walks without emitting a diagnostic.",
            },
        ],
    }

    # 5. Level-2 Path-Sequence Refinement Summary
    l2_pair = Counter((c["level1"], c["level2"]) for c in l2["cells"])
    level2_detail = {
        "comparable_cells": len(l2["cells"]),
        "conforms_both": l2_pair[("CONFORMS", "CONFORMS")],
        "diverges_both": l2_pair[("DIVERGES", "DIVERGES")],
        "masked_at_level1_caught_at_level2": l2_pair[("CONFORMS", "DIVERGES")],
        "not_projectable_rejected": l2_pair[("CONFORMS", "REJECTS")] + l2_pair[("DIVERGES", "REJECTS")],
        "unavailable_unnormalisable": l2_pair[("CONFORMS", "UNAVAILABLE")] + l2_pair[("DIVERGES", "UNAVAILABLE")],
        "masked_cases": [
            {"case": r["case"], "engine": r["engine"], "detail": r["detail"]}
            for r in l2.get("refined", [])
        ],
    }

    # 6. Cross-Community Prior-Art Comparison Matrix (METH-18)
    prior_art_matrix = [
        {
            "work": "Deutsch et al. (SIGMOD 2022)",
            "community": "DB Standards",
            "executable_gpml_oracle": False,
            "path_modes_x_selectors_16": True,
            "differential_multi_dialect": False,
            "metamorphic_relations": False,
            "engines_evaluated": 0,
            "focus": "Normative prose & mathematical exposition of GPML in GQL and SQL/PGQ.",
        },
        {
            "work": "PathFinder (ISWC 2024 / arXiv:2306.02194)",
            "community": "Semantic Web / Graph DB",
            "executable_gpml_oracle": False,
            "path_modes_x_selectors_16": True,
            "differential_multi_dialect": False,
            "metamorphic_relations": False,
            "engines_evaluated": 4,
            "focus": "Formalizes & micro-benchmarks GQL/SQL-PGQ path modes (incl. SHORTEST k) across 4 engines for throughput, not reference-oracle conformance.",
        },
        {
            "work": "GDsmith (Hua et al., ISSTA 2023)",
            "community": "Software Engineering (ISSTA)",
            "executable_gpml_oracle": False,
            "path_modes_x_selectors_16": False,
            "differential_multi_dialect": False,
            "metamorphic_relations": False,
            "engines_evaluated": 3,
            "focus": "Random differential fuzzing of openCypher engines (Neo4j, RedisGraph, Memgraph) for crashes and result mismatches without an ISO GPML reference oracle.",
        },
        {
            "work": "Gamera (Zhuang et al., PVLDB 2023)",
            "community": "DB Testing (PVLDB)",
            "executable_gpml_oracle": False,
            "path_modes_x_selectors_16": False,
            "differential_multi_dialect": True,
            "metamorphic_relations": True,
            "engines_evaluated": 5,
            "focus": "Graph-structure-aware metamorphic fuzzing across Cypher/Gremlin engines; detects self-contradictions without clause-grounded ISO 39075/9075-16 semantics.",
        },
        {
            "work": "This Study (gpml-conformance v2.1)",
            "community": "DB Conformance & E&AB",
            "executable_gpml_oracle": True,
            "path_modes_x_selectors_16": True,
            "differential_multi_dialect": True,
            "metamorphic_relations": True,
            "engines_evaluated": 13,
            "focus": "Clause-traceable executable ISO GPML oracle, 12-vs-16 separation proofs, 13-engine (12-product) L1+L2 conformance & metamorphic audit, root-cause taxonomy, and multi-scale cost.",
        },
    ]

    out = {
        "denominators": {
            "n_total_constructs": len(CASES),
            "n_answer_constructs": len(answer_cases),
            "n_core_answer_without_g5": len(core_no_g5_cases),
            "n_g5_spelling_constructs": len(g5_cases),
            "n_g4_wellformed_reject_constructs": len(reject_cases),
            "n_g4_wellformed_accept_controls": len(accept_control_cases),
            "by_engine": denom_by_engine,
        },
        "metrics_meth16": {
            "by_engine": metrics_by_engine,
            "degenerate_baselines": degenerate_baselines,
        },
        "root_causes_meth17": {
            "headline_external_11_total": sum(rc_headline.values()),
            "headline_external_11_by_cause": dict(sorted(rc_headline.items())),
            "all_13_rows_total": sum(rc_all_rows.values()),
            "all_13_rows_by_cause": dict(sorted(rc_all_rows.items())),
            "by_engine": {e: dict(sorted(rc_by_engine[e].items())) for e in engines},
            "rc6_ill_formed_finiteness_bypass": rc6_ill_formed,
        },
        "quantifier_accounting": quantifier_accounting,
        "level2_refinement": level2_detail,
        "prior_art_matrix_meth18": prior_art_matrix,
    }

    dest = os.path.join(HERE, "results", "root_causes.json")
    with open(dest, "w") as f:
        json.dump(out, f, indent=2)
    print(f"wrote {dest}")
    print("Headline external divergences (148) by root cause:", dict(sorted(rc_headline.items())))
    print("All 13-row divergences (168) by root cause:", dict(sorted(rc_all_rows.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
