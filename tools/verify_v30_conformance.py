#!/usr/bin/env python3
"""Verify 84-cell ISO GPML conformance + 16-mode RPQ separation on Samyama v3.0 (#11)."""
from __future__ import annotations

import collections
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import capabilities  # noqa: E402
from engines_adapters import EngineError, SamyamaAdapter  # noqa: E402
import fixtures  # noqa: E402
import render  # noqa: E402
from run_external_benchmarks import SamyamaHttpBench  # noqa: E402
from run_map import DIALECT_UNASKABLE, _reads_as, check, pick_cypher_rendering, reference_pairs  # noqa: E402
from scale_adapters import build_rpq_query, eval_rpq_verdict, make_rpq_fig8_ab, make_rpq_loop_ab  # noqa: E402
import suite_all  # noqa: E402


def main() -> int:
    binary = os.environ.get("SAMYAMA_BIN", "/tmp/sg-flag01/target/release/samyama")
    sam = SamyamaAdapter(
        binary=binary,
        port=28097,
        resp_port=26397,
        name="samyama-graph-gql",
        build="flag01",
        dialect_request="gql",
    )
    verdicts: collections.Counter[str] = collections.Counter()
    failures: list[dict] = []
    try:
        caps = capabilities.probe(sam)
        reading = _reads_as(sam, caps)
        for case in suite_all.CASES:
            g = fixtures.FIXTURES[case.fixture]()
            primary = fixtures.PRIMARY_LABEL[case.fixture]
            edge_lbl = fixtures.EDGE_LABEL[case.fixture]
            q, _surf = pick_cypher_rendering(case, caps)
            if q is not None and caps.prefix_order() == "mode-first":
                q = render.swap_prefix_order(q)
            if q is not None and DIALECT_UNASKABLE.get(case.id) == reading:
                verdicts["INEXPRESSIBLE"] += 1
                continue
            if q is None:
                verdicts["INEXPRESSIBLE"] += 1
                continue
            sam.load(g, primary, edge_lbl)
            res, _ = reference_pairs(case)
            try:
                ans = sam.run(q)
                if case.expect == "REJECT":
                    verdicts["DIVERGES"] += 1
                    failures.append({"case": case.id, "reason": "ill-formed accepted", "query": q})
                elif res is None:
                    verdicts["CONFORMS"] += 1
                else:
                    ok, why = check(res, case, ans.pairs)
                    if ok:
                        verdicts["CONFORMS"] += 1
                    else:
                        verdicts["DIVERGES"] += 1
                        failures.append({"case": case.id, "reason": why, "query": q})
            except EngineError as ex:
                if case.expect == "REJECT":
                    verdicts["CONFORMS"] += 1
                else:
                    verdicts["REJECTS"] += 1
                    failures.append({"case": case.id, "reason": f"REJECTED: {ex}", "query": q})
    finally:
        sam._stop()

    sb = SamyamaHttpBench("samyama-v30", binary, 28098, 26398)
    rpq_scores: dict[str, dict] = {}
    try:
        for gname, gfn in [("rpq_loop_ab", make_rpq_loop_ab), ("rpq_fig8_ab", make_rpq_fig8_ab)]:
            gg = gfn()
            sb.restart()
            sb._post("CREATE INDEX ON :Account(eid)")
            for n in gg.nodes.values():
                sb._post(f'CREATE (:Account {{eid: "{n.id}"}})')
            for e in gg.edges.values():
                lbl = sorted(e.labels)[0]
                sb._post(
                    f'MATCH (a:Account {{eid: "{e.src}"}}), (b:Account {{eid: "{e.dst}"}}) '
                    f"CREATE (a)-[:{lbl}]->(b)"
                )
            c_ok = 0
            c_fail = []
            for r in ("WALK", "TRAIL", "ACYCLIC", "SIMPLE"):
                for s in ("ALL", "ANY", "ALL SHORTEST", "ANY SHORTEST"):
                    q = build_rpq_query("cypher_gql_legacy", r, s).replace("'", '"')
                    body = sb._post(q)
                    obs = collections.Counter(
                        (str(row[0]), str(row[1])) for row in (body.get("records") or [])
                    )
                    v = eval_rpq_verdict(gg, r, s, obs)
                    if v == "CONFORMS":
                        c_ok += 1
                    else:
                        c_fail.append({"restrictor": r, "selector": s, "verdict": v})
            rpq_scores[gname] = {"conforms": c_ok, "total": 16, "failures": c_fail}
    finally:
        sb.stop()

    out = {
        "total_cases": len(suite_all.CASES),
        "samyama_84_cell_verdicts": dict(verdicts),
        "samyama_84_cell_failures": failures,
        "rpq_16_mode_separation": rpq_scores,
    }
    (ROOT / "results" / "samyama_v30_conformance.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
