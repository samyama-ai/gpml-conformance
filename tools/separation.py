#!/usr/bin/env python3
"""Exhaustive witness enumeration for GPML (restrictor x selector) separation across three syntactic regimes.

Implements Propositions 1 and 2 (`METH-15`, resolving PVLDB #2222 Reviewer #2 W2/D1 & Reviewer #3 D4):

  Regime A (Proposition 1 -- Single-segment homogeneous unlabeled reachability, lo in {0, 1}):
    Patterns of the form `(x:N)-[:E]->{1,hi}(y:N)` (or `{0,hi}`). Over all 22,474 directed
    multigraphs up to 4 nodes and 5 edges (350,580 pattern probes), 114 of 120 unordered
    (restrictor, selector) pairs separate, collapsing 16 combinations into 12 observable classes.
    The 6 unseparated pairs are `{WALK, TRAIL, SIMPLE} x {ALL SHORTEST}` (3 pairs) and
    `{WALK, TRAIL, SIMPLE} x {ANY SHORTEST}` (3 pairs), because on an unconstrained single-label
    segment with `lo <= 1`, any minimal-length walk between two vertices contains no repeated
    edge or interior vertex.

  Regime B (Single-segment homogeneous reachability with lower bound lo >= 2 -- Reviewer #3):
    Patterns `(x:N)-[:E]->{lo,hi}(y:N)` with `2 <= lo <= hi`. A forced minimum length `lo >= 2`
    separates `WALK` from `TRAIL` and `SIMPLE` even under `ALL SHORTEST` / `ANY SHORTEST`
    (e.g., on `a -[:E]-> a` or `a -[:E]-> b` with a self-loop, where the shortest walk of
    length >= 2 repeats an edge while no trail or simple path of length >= 2 exists).

  Regime C (Multi-segment edge-labeled regular path patterns -- Reviewer #2):
    Concatenated edge-labeled patterns such as `(x:N)-[:A]->{1,2}(:N)-[:B]->{1,1}(y:N)` (including
    Reviewer #2's 2-node witness `(x)-[:A]->()-[:A]->()-[:B]->(y)` on `a -[:A]-> a, a -[:B]-> b`
    and a 3-node closed-trail figure-eight separating `TRAIL SHORTEST` from `SIMPLE SHORTEST`).
    In general GPML (Regime A union Regime B union Regime C), ALL 120 of 120 unordered pairs
    have minimal separating witnesses: all 16 (restrictor x selector) combinations are
    observably distinct.

Run:  python3 tools/separation.py
Writes results/separation.json.
"""
from __future__ import annotations

import argparse
import collections
import itertools
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "src"))

from graph import PropertyGraph  # noqa: E402
from gpml_ref import (  # noqa: E402
    EdgePattern,
    NodePattern,
    PathPattern,
    QuantifiedSegment,
    apply_selector,
    match,
    satisfies_restrictor,
)

RESTRICTORS = ("WALK", "TRAIL", "ACYCLIC", "SIMPLE")
SELECTORS = ("ALL", "ANY", "ALL SHORTEST", "ANY SHORTEST")
COMBOS = [(r, s) for r in RESTRICTORS for s in SELECTORS]


def _obs_signature(res):
    if res.deterministic:
        return (
            "d",
            tuple(sorted(collections.Counter((p.start, p.end) for p in res.exact).items())),
        )
    return (
        "n",
        tuple(sorted(res.per_partition_count.items())),
        tuple(sorted((p.nodes, p.edges) for p in res.admissible)),
    )


def signatures_all_16_single_seg(g: PropertyGraph, anchor: str, lo: int, hi: int) -> list:
    """Compute all 16 (restrictor, selector) signatures from one WALK enumeration (16x faster, bit-identical)."""
    pat = PathPattern(
        start=NodePattern(labels=("N",), where=lambda n, _a=anchor: n.id == _a),
        segments=(
            QuantifiedSegment(
                EdgePattern(labels=("E",), direction="right"),
                NodePattern(labels=("N",)),
                lo,
                hi,
            ),
        ),
        restrictor="WALK",
        selector="ALL",
    )
    all_walks = match(g, pat).exact or []
    by_r = {r: (all_walks if r == "WALK" else [p for p in all_walks if satisfies_restrictor(p, r)])
            for r in RESTRICTORS}
    return [_obs_signature(apply_selector(by_r[r], s)) for r, s in COMBOS]


def signatures_all_16_labeled_seq(
    g: PropertyGraph,
    anchor: str,
    seg_specs: tuple[tuple[str, int, int], ...],
) -> list:
    segs = tuple(
        QuantifiedSegment(
            EdgePattern(labels=(elab,), direction="right"),
            NodePattern(labels=("N",)),
            lo,
            hi,
        )
        for elab, lo, hi in seg_specs
    )
    pat = PathPattern(
        start=NodePattern(labels=("N",), where=lambda n, _a=anchor: n.id == _a),
        segments=segs,
        restrictor="WALK",
        selector="ALL",
    )
    all_walks = match(g, pat).exact or []
    by_r = {r: (all_walks if r == "WALK" else [p for p in all_walks if satisfies_restrictor(p, r)])
            for r in RESTRICTORS}
    return [_obs_signature(apply_selector(by_r[r], s)) for r, s in COMBOS]


def graphs_unlabeled(max_nodes: int, max_edges: int):
    for n in range(2, max_nodes + 1):
        nodes = [chr(ord("a") + i) for i in range(n)]
        slots = [(u, v) for u in nodes for v in nodes]
        for m in range(1, max_edges + 1):
            for pick in itertools.combinations_with_replacement(slots, m):
                g = PropertyGraph()
                for x in nodes:
                    g.add_node(x, labels=("N",), name=x)
                for i, (u, v) in enumerate(pick):
                    g.add_edge(f"e{i}", u, v, labels=("E",))
                yield g, nodes


def graphs_two_label(max_nodes: int = 3, max_edges: int = 4):
    for n in range(2, max_nodes + 1):
        nodes = [chr(ord("a") + i) for i in range(n)]
        slots = [(u, v, lbl) for u in nodes for v in nodes for lbl in ("A", "B")]
        for m in range(2, max_edges + 1):
            for pick in itertools.combinations_with_replacement(slots, m):
                labs_present = {lbl for _, _, lbl in pick}
                if labs_present != {"A", "B"}:
                    continue
                g = PropertyGraph()
                for x in nodes:
                    g.add_node(x, labels=("N",), name=x)
                for i, (u, v, lbl) in enumerate(pick):
                    g.add_edge(f"e{i}", u, v, labels=(lbl,))
                yield g, nodes


def count_classes(n_combos: int, pairs: list[tuple[int, int]], witness: dict) -> int:
    parent = list(range(n_combos))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, j in pairs:
        if (i, j) not in witness:
            parent[find(i)] = find(j)
    return len({find(i) for i in range(n_combos)})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-nodes", type=int, default=4)
    ap.add_argument("--max-edges", type=int, default=5)
    ap.add_argument("--max-bound", type=int, default=5)
    ap.add_argument("--out", default=os.path.join(HERE, "results", "separation.json"))
    args = ap.parse_args()

    pairs = list(itertools.combinations(range(len(COMBOS)), 2))

    # ---- Regime A: single-segment unlabeled lo = 1 (Proposition 1)
    wit_a: dict[tuple[int, int], dict] = {}
    n_graphs_a = n_probes_a = 0
    for g, nodes in graphs_unlabeled(args.max_nodes, args.max_edges):
        n_graphs_a += 1
        for anchor in nodes:
            for hi in range(2, args.max_bound + 1):
                sig = signatures_all_16_single_seg(g, anchor, 1, hi)
                n_probes_a += 1
                for i, j in pairs:
                    if (i, j) not in wit_a and sig[i] != sig[j]:
                        wit_a[(i, j)] = {
                            "regime": "single_segment_lo1",
                            "edges": [[e.src, e.dst, "E"] for e in g.edges.values()],
                            "nodes": len(g.nodes),
                            "anchor": anchor,
                            "quantifier": [1, hi],
                        }
        if len(wit_a) == len(pairs):
            break

    unobs_a_idx = [(i, j) for i, j in pairs if (i, j) not in wit_a]
    unobs_a = [[list(COMBOS[i]), list(COMBOS[j])] for i, j in unobs_a_idx]
    classes_a = count_classes(len(COMBOS), pairs, wit_a)

    # ---- Regime B: single-segment unlabeled with lo >= 2 (Reviewer #3 boundary extension)
    wit_b = dict(wit_a)
    newly_sep_b: dict[str, dict] = {}
    n_probes_b = 0
    for g, nodes in graphs_unlabeled(4, 5):
        rem = [(i, j) for i, j in pairs if (i, j) not in wit_b]
        if not rem:
            break
        for anchor in nodes:
            for lo in (2, 3, 4):
                for hi in range(lo, 5):
                    sig = signatures_all_16_single_seg(g, anchor, lo, hi)
                    n_probes_b += 1
                    for i, j in list(rem):
                        if (i, j) not in wit_b and sig[i] != sig[j]:
                            w = {
                                "regime": "single_segment_lo_ge_2",
                                "edges": [[e.src, e.dst, "E"] for e in g.edges.values()],
                                "nodes": len(g.nodes),
                                "anchor": anchor,
                                "quantifier": [lo, hi],
                            }
                            wit_b[(i, j)] = w
                            newly_sep_b[f"{COMBOS[i]}|{COMBOS[j]}"] = w
    classes_b = count_classes(len(COMBOS), pairs, wit_b)

    # ---- Regime C: multi-segment edge-labeled regular path patterns (Reviewer #2 boundary extension)
    wit_all = dict(wit_b)
    newly_sep_c: dict[str, dict] = {}
    labeled_templates: list[tuple[tuple[str, int, int], ...]] = [
        (("A", 2, 2), ("B", 1, 1)),            # Reviewer #2: (x)-[:A]->{2,2}()-[:B]->(y)
        (("A", 1, 1), ("B", 1, 1), ("A", 1, 1)),
        (("A", 1, 2), ("B", 1, 2)),
    ]
    n_graphs_c = n_probes_c = 0
    for g, nodes in graphs_two_label(3, 4):
        n_graphs_c += 1
        rem_a = [(i, j) for i, j in unobs_a_idx if f"{COMBOS[i]}|{COMBOS[j]}" not in newly_sep_c]
        rem_all = [(i, j) for i, j in pairs if (i, j) not in wit_all]
        if not rem_a and not rem_all:
            break
        for anchor in nodes:
            for tmpl in labeled_templates:
                sig = signatures_all_16_labeled_seq(g, anchor, tmpl)
                n_probes_c += 1
                for i, j in unobs_a_idx:
                    key = f"{COMBOS[i]}|{COMBOS[j]}"
                    if key not in newly_sep_c and sig[i] != sig[j]:
                        w = {
                            "regime": "edge_labeled_concatenation",
                            "edges": [[e.src, e.dst, sorted(e.labels)[0]] for e in g.edges.values()],
                            "nodes": len(g.nodes),
                            "anchor": anchor,
                            "segments": [[lbl, lo, hi] for lbl, lo, hi in tmpl],
                        }
                        newly_sep_c[key] = w
                        if (i, j) not in wit_all:
                            wit_all[(i, j)] = w

    classes_c_over_a = count_classes(
        len(COMBOS),
        pairs,
        {**wit_a, **{pair: newly_sep_c[f"{COMBOS[pair[0]]}|{COMBOS[pair[1]]}"]
                     for pair in unobs_a_idx
                     if f"{COMBOS[pair[0]]}|{COMBOS[pair[1]]}" in newly_sep_c}},
    )
    classes_general = count_classes(len(COMBOS), pairs, wit_all)

    out = {
        "sweep": {
            "max_nodes": args.max_nodes,
            "max_edges": args.max_edges,
            "max_bound": args.max_bound,
            "graphs_enumerated": n_graphs_a,
            "pattern_probes": n_probes_a,
        },
        "combinations": len(COMBOS),
        "pairs": len(pairs),
        "separated": len(wit_a),
        "unobservable": unobs_a,
        "observable_classes": classes_a,
        "witnesses": {f"{COMBOS[i]}|{COMBOS[j]}": w for (i, j), w in sorted(wit_a.items())},
        "regime_b_lo_ge_2": {
            "pattern_probes": n_probes_b,
            "pairs_separated": len(wit_b),
            "observable_classes": classes_b,
            "newly_separated_from_regime_a": newly_sep_b,
        },
        "regime_c_edge_labeled_rpq": {
            "graphs_enumerated": n_graphs_c,
            "pattern_probes": n_probes_c,
            "newly_separated_from_regime_a": newly_sep_c,
            "observable_classes_with_regime_a": classes_c_over_a,
        },
        "general_gpml": {
            "pairs_separated": len(wit_all),
            "pairs_total": len(pairs),
            "observable_classes": classes_general,
            "unseparated": [[list(COMBOS[i]), list(COMBOS[j])] for i, j in pairs if (i, j) not in wit_all],
        },
    }

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(out, f, indent=2, sort_keys=True)
    print(f"Regime A (single-seg unlabeled lo=1): {len(wit_a)}/{len(pairs)} pairs -> {classes_a}/16 classes")
    print(f"Regime B (+ single-seg lo>=2)       : {len(wit_b)}/{len(pairs)} pairs -> {classes_b}/16 classes")
    print(f"Regime C (+ edge-labeled RPQ seq)   : {classes_c_over_a}/16 classes ({len(newly_sep_c)}/6 Regime-A ties broken)")
    print(f"General GPML (A u B u C)            : {len(wit_all)}/{len(pairs)} pairs -> {classes_general}/16 classes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
