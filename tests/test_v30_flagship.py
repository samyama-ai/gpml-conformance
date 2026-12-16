"""Unit & randomized equivalence tests for Flagship v3.0 Semiring, Dichotomy & GQLBarber."""
from __future__ import annotations

import random
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from dichotomy_witnesses import verify_dichotomy  # noqa: E402
from gpml_ref import (  # noqa: E402
    EdgePattern,
    NodePattern,
    PathPattern,
    QuantifiedSegment,
    RESTRICTORS,
    SELECTORS,
    UNBOUNDED,
    match,
)
from gql_barber import ged_astar, ged_bruteforce, run_gql_barber_benchmark  # noqa: E402
from graph import PropertyGraph  # noqa: E402
from semiring_exec import (  # noqa: E402
    semiring_walk_counts_only,
    semiring_walk_match,
    stratified_automaton_match,
)


def test_semiring_and_stratified_automaton_randomized_equivalence():
    rng = random.Random(20261216)
    checked = 0
    for _trial in range(160):
        n_nodes = rng.randint(2, 4)
        has_unb = rng.random() < 0.25
        n_segs = 1 if has_unb else rng.choice([1, 2])
        n_edges = rng.randint(2, 4 if has_unb else 6)
        g = PropertyGraph()
        for i in range(n_nodes):
            g.add_node(f"v{i}", ["N"] + (["Tag"] if rng.random() < 0.5 else []))
        for j in range(n_edges):
            g.add_edge(
                f"e{j}",
                f"v{rng.randrange(n_nodes)}",
                f"v{rng.randrange(n_nodes)}",
                [rng.choice(["A", "B"])],
                undirected=(rng.random() < 0.15),
            )
        segs = []
        for _ in range(n_segs):
            lo = rng.choice([0, 1, 2])
            hi = UNBOUNDED if (has_unb and rng.random() < 0.5) else rng.choice([lo, lo + 1, lo + 2])
            segs.append(
                QuantifiedSegment(
                    EdgePattern(labels=rng.choice([(), ("A",), ("B",)]), direction=rng.choice(["right", "left", "any"])),
                    NodePattern(labels=rng.choice([(), ("Tag",)])),
                    lo,
                    hi,
                )
            )
        start_pat = NodePattern(where=(lambda n: n.id == "v0") if rng.random() < 0.6 else None)
        for r in RESTRICTORS:
            for s in SELECTORS:
                if any(seg.hi == UNBOUNDED for seg in segs) and r == "WALK" and "SHORTEST" not in s:
                    continue
                pat = PathPattern(start=start_pat, segments=tuple(segs), restrictor=r, selector=s)
                ref = match(g, pat)
                got_aut = stratified_automaton_match(g, pat)
                assert ref.per_partition_count == got_aut.per_partition_count
                if ref.deterministic:
                    ok_det, msg = ref.accepts(got_aut.exact)
                    assert ok_det, msg
                else:
                    assert ref.admissible == got_aut.admissible
                if r == "WALK":
                    assert ref.per_partition_count == semiring_walk_counts_only(g, pat)
                    got_sr = semiring_walk_match(g, pat)
                    if ref.deterministic:
                        ok_sr, msg = ref.accepts(got_sr.exact)
                        assert ok_sr, msg
                    else:
                        assert ref.admissible == got_sr.admissible
                checked += 1
    assert checked >= 2000


def test_dichotomy_3sat_gadgets_and_lemma1():
    res = verify_dichotomy(n_formulas=20)
    assert res["sat_instances"] >= 5 and res["unsat_instances"] >= 2
    assert res["walk_ptime_semiring_verified"] is True
    assert res["lemma1_exceeds_v_minus_1_witness"]["observed_shortest_walk_len"] == 6


def test_gql_barber_astar_admissibility_and_contrast_pairs():
    res = run_gql_barber_benchmark(prefer_nonempty=False)
    assert res["exact_admissibility_agreement"] == 1.0
    assert res["state_space_reduction_x"] >= 2.5
    assert res["ged1_contrast_pairs_synthesized"] == 120
