"""Regression tests for gpml-conformance v2.1 extensions (#8 and #9)."""
from __future__ import annotations

import json
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_separation_three_regimes_12_vs_16():
    sep = json.load(open(os.path.join(HERE, "results", "separation.json")))
    # Proposition 1: single-segment homogeneous reachability (lo=1) -> 12/16 classes (114/120 pairs)
    assert sep["observable_classes"] == 12
    assert sep["separated"] == 114
    # Proposition 2: both lo>=2 and edge-labeled RPQ concatenations separate all 16/16 classes
    assert sep["regime_b_lo_ge_2"]["observable_classes"] == 16
    assert sep["regime_b_lo_ge_2"]["pairs_separated"] == 120
    assert sep["regime_c_edge_labeled_rpq"]["observable_classes_with_regime_a"] == 16
    assert len(sep["regime_c_edge_labeled_rpq"]["newly_separated_from_regime_a"]) == 6
    assert sep["general_gpml"]["observable_classes"] == 16
    assert sep["general_gpml"]["pairs_separated"] == 120


def test_root_causes_partition_and_meth16_baselines():
    rc = json.load(open(os.path.join(HERE, "results", "root_causes.json")))
    assert rc["denominators"]["n_total_constructs"] == 84
    assert rc["denominators"]["n_answer_constructs"] == 78
    assert rc["denominators"]["n_core_answer_without_g5"] == 75
    assert rc["denominators"]["n_g4_wellformed_reject_constructs"] == 3
    assert rc["denominators"]["n_g4_wellformed_accept_controls"] == 3
    # Complete partition of all 148 external headline divergences across RC1..RC5
    assert rc["root_causes_meth17"]["headline_external_11_total"] == 148
    assert sum(rc["root_causes_meth17"]["headline_external_11_by_cause"].values()) == 148
    # Three METH-16 degenerate baselines documented and quantified
    assert len(rc["metrics_meth16"]["degenerate_baselines"]) == 3


def test_vector_pdf_figures_exist():
    for stem in ("fig1_map", "fig2_attribution", "fig3_metamorphic", "fig4_silence", "fig5_scale_and_rpq"):
        pdf = os.path.join(HERE, "figures", f"{stem}.pdf")
        png = os.path.join(HERE, "figures", f"{stem}.png")
        assert os.path.isfile(pdf) and os.path.getsize(pdf) > 5_000, f"missing/empty {pdf}"
        assert os.path.isfile(png) and os.path.getsize(png) > 10_000, f"missing/empty {png}"
