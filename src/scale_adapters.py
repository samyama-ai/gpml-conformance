"""Fixtures and batch-loading adapters for G6 labeled-RPQ and multi-scale FinBench benchmarks."""
from __future__ import annotations

import collections
import json
import os
import random
from typing import Any

from graph import PropertyGraph
from engines_adapters import EngineError
from gpml_ref import EdgePattern, NodePattern, PathPattern, QuantifiedSegment, match


# ---------------------------------------------------------------------------
# Witness graphs for G6 Labeled-RPQ Separation
# ---------------------------------------------------------------------------

def make_rpq_loop_ab() -> PropertyGraph:
    """Reviewer #2 counterexample: n1 -[:A]-> n1, n1 -[:B]-> n2.
    For `(x)-[:A]->()-[:A]->()-[:B]->(y)` from n1:
      WALK (and WALK SHORTEST) -> {(n1, n2): 1} via e1, e1, e2 (repeats edge e1).
      TRAIL, ACYCLIC, SIMPLE (all selectors) -> empty!
    """
    g = PropertyGraph()
    g.add_node("n1", labels=("Account",), name="n1")
    g.add_node("n2", labels=("Account",), name="n2")
    g.add_edge("e1", "n1", "n1", labels=("A",))
    g.add_edge("e2", "n1", "n2", labels=("B",))
    return g


def make_rpq_fig8_ab() -> PropertyGraph:
    """3-node labeled figure-eight: n1 -[:A]-> n2 -[:A]-> n1 -[:B]-> n3 (with 2 parallel :B edges).
    For `(x)-[:A]->()-[:A]->()-[:B]->(y)` from n1:
      WALK & TRAIL ALL SHORTEST -> {(n1, n3): 2} (edges e1, e2, e3a/b are all distinct, so TRAIL!).
      WALK & TRAIL ANY SHORTEST -> {(n1, n3): 1}.
      SIMPLE & ACYCLIC (all selectors) -> empty (interior node n1 repeats, and start n1 != end n3)!
    """
    g = PropertyGraph()
    for x in ("n1", "n2", "n3"):
        g.add_node(x, labels=("Account",), name=x)
    g.add_edge("e1", "n1", "n2", labels=("A",))
    g.add_edge("e2", "n2", "n1", labels=("A",))
    g.add_edge("e3", "n1", "n3", labels=("B",))
    g.add_edge("e4", "n1", "n3", labels=("B",))
    return g


def make_finbench_scale(n_nodes: int, n_edges: int, seed: int = 20261216) -> tuple[PropertyGraph, str]:
    """Deterministic FinBench-shaped cyclic financial transfer multigraph.

    Combines 5% high-degree hub accounts (payment clearing corridors with bidirectional
    2-cycles, 3-cycles, parallel transfers, and self-audit loops) with power-law retail edges.
    """
    rng = random.Random(seed + n_nodes)
    g = PropertyGraph()
    nodes = [f"a{i}" for i in range(n_nodes)]
    for aid in nodes:
        g.add_node(aid, labels=("Account",), name=aid)

    n_hubs = max(4, n_nodes // 20)
    hubs = nodes[:n_hubs]
    eid = 0
    # Guarantee rich local cyclic structure around anchor a0 so WALK/TRAIL/SIMPLE/SHORTEST separate
    g.add_edge(f"t{eid}", "a0", "a0", labels=("Transfer",)); eid += 1
    for h in hubs[1:min(6, len(hubs))]:
        g.add_edge(f"t{eid}", "a0", h, labels=("Transfer",)); eid += 1
        g.add_edge(f"t{eid}", "a0", h, labels=("Transfer",)); eid += 1  # parallel transfer
        g.add_edge(f"t{eid}", h, "a0", labels=("Transfer",)); eid += 1  # 2-cycle

    while eid < n_edges:
        if rng.random() < 0.45:
            u = rng.choice(hubs)
            v = rng.choice(nodes)
        else:
            u = rng.choice(nodes)
            v = rng.choice(hubs if rng.random() < 0.5 else nodes)
        g.add_edge(f"t{eid}", u, v, labels=("Transfer",))
        eid += 1
    return g, "a0"


# ---------------------------------------------------------------------------
# Multi-label & Batch-Fast Adapters for RPQ + Multi-Scale Benchmarks
# ---------------------------------------------------------------------------

class DuckPGQMultiAdapter:
    name = "duckpgq"
    dialect = "pgq"

    def __init__(self):
        import duckdb
        self._duckdb = duckdb
        self.con = duckdb.connect()
        self.con.execute("INSTALL duckpgq FROM community; LOAD duckpgq;")
        self.version = duckdb.__version__

    def load_rpq(self, g: PropertyGraph):
        self.con.execute("DROP PROPERTY GRAPH IF EXISTS g;")
        self.con.execute("DROP TABLE IF EXISTS B; DROP TABLE IF EXISTS A; DROP TABLE IF EXISTS Account;")
        self.con.execute("CREATE TABLE Account(eid VARCHAR PRIMARY KEY, name VARCHAR);")
        self.con.executemany(
            "INSERT INTO Account VALUES (?, ?)",
            [(n.id, dict(n.props).get("name", n.id)) for n in g.nodes.values()],
        )
        for lbl in ("A", "B"):
            self.con.execute(f"CREATE TABLE {lbl}(eid VARCHAR, src VARCHAR, dst VARCHAR);")
            rows = [(e.id, e.src, e.dst) for e in g.edges.values() if lbl in e.labels]
            if rows:
                self.con.executemany(f"INSERT INTO {lbl} VALUES (?, ?, ?)", rows)
        self.con.execute("""
            CREATE PROPERTY GRAPH g
            VERTEX TABLES (Account)
            EDGE TABLES (
                A SOURCE KEY (src) REFERENCES Account (eid) DESTINATION KEY (dst) REFERENCES Account (eid),
                B SOURCE KEY (src) REFERENCES Account (eid) DESTINATION KEY (dst) REFERENCES Account (eid)
            );
        """)

    def load_scale(self, g: PropertyGraph):
        self.con.execute("DROP PROPERTY GRAPH IF EXISTS g;")
        self.con.execute("DROP TABLE IF EXISTS Transfer; DROP TABLE IF EXISTS Account;")
        self.con.execute("CREATE TABLE Account(eid VARCHAR PRIMARY KEY, name VARCHAR);")
        self.con.executemany(
            "INSERT INTO Account VALUES (?, ?)",
            [(n.id, dict(n.props).get("name", n.id)) for n in g.nodes.values()],
        )
        self.con.execute("CREATE TABLE Transfer(eid VARCHAR, src VARCHAR, dst VARCHAR);")
        self.con.executemany(
            "INSERT INTO Transfer VALUES (?, ?, ?)",
            [(e.id, e.src, e.dst) for e in g.edges.values()],
        )
        self.con.execute("""
            CREATE PROPERTY GRAPH g
            VERTEX TABLES (Account)
            EDGE TABLES (
                Transfer SOURCE KEY (src) REFERENCES Account (eid) DESTINATION KEY (dst) REFERENCES Account (eid)
            );
        """)

    def query_pairs(self, q: str) -> collections.Counter:
        try:
            rows = self.con.execute(q).fetchall()
        except Exception as ex:
            raise EngineError(str(ex)) from ex
        return collections.Counter((str(r[0]), str(r[1])) for r in rows)


class SamyamaDockerAdapter:
    name = "samyama-graph"
    dialect = "cypher"

    def __init__(self, base="http://127.0.0.1:18099"):
        import requests
        self._requests = requests
        self.base = base.rstrip("/")
        r = requests.post(f"{self.base}/api/query", json={"query": "RETURN 1"}, timeout=10).json()
        self.version = f"samyama {r.get('engine_version', '1.18.0')}"

    def _q(self, q: str, dialect: str | None = "gql"):
        payload: dict[str, Any] = {"query": q}
        if dialect:
            payload["dialect"] = dialect
        r = self._requests.post(f"{self.base}/api/query", json=payload, timeout=60)
        if r.status_code >= 400:
            raise EngineError(f"HTTP {r.status_code}: {r.text[:240]}")
        body = r.json()
        if isinstance(body, dict) and body.get("error"):
            raise EngineError(str(body["error"])[:240])
        return body

    def load_graph(self, g: PropertyGraph):
        try:
            self._q("MATCH (n) DETACH DELETE n")
        except Exception:
            pass
        try:
            self._q("CREATE INDEX ON :Account(eid)")
        except Exception:
            pass
        # Batch UNWIND for fast multi-scale loading
        nodes_list = [{"eid": n.id, "name": dict(n.props).get("name", n.id)} for n in g.nodes.values()]
        for i in range(0, len(nodes_list), 500):
            chunk = json.dumps(nodes_list[i:i + 500])
            self._q(f"UNWIND {chunk} AS row CREATE (:Account {{eid: row.eid, name: row.name}})")
        by_lbl: dict[str, list[dict[str, str]]] = collections.defaultdict(list)
        for e in g.edges.values():
            by_lbl[sorted(e.labels)[0]].append({"eid": e.id, "s": e.src, "d": e.dst})
        for lbl, erows in by_lbl.items():
            for i in range(0, len(erows), 500):
                chunk = json.dumps(erows[i:i + 500])
                self._q(
                    f"UNWIND {chunk} AS row "
                    f"MATCH (a:Account {{eid: row.s}}), (b:Account {{eid: row.d}}) "
                    f"CREATE (a)-[:{lbl} {{eid: row.eid}}]->(b)"
                )

    def query_pairs(self, q: str) -> collections.Counter:
        body = self._q(q.replace("'", '"'), dialect="gql")
        return collections.Counter((str(r[0]), str(r[1])) for r in (body.get("records") or []))


def batch_load_bolt(driver, g: PropertyGraph):
    with driver.session() as s:
        s.run("MATCH (n) DETACH DELETE n").consume()
        nodes = [{"eid": n.id, "name": dict(n.props).get("name", n.id)} for n in g.nodes.values()]
        s.run("UNWIND $rows AS r CREATE (:Account {eid: r.eid, name: r.name})", rows=nodes).consume()
        try:
            s.run("CREATE INDEX acc_eid IF NOT EXISTS FOR (a:Account) ON (a.eid)").consume()
        except Exception:
            try:
                s.run("CREATE INDEX ON :Account(eid)").consume()
            except Exception:
                pass
        by_lbl: dict[str, list[dict[str, str]]] = collections.defaultdict(list)
        for e in g.edges.values():
            by_lbl[sorted(e.labels)[0]].append({"eid": e.id, "s": e.src, "d": e.dst})
        for lbl, erows in by_lbl.items():
            s.run(
                f"UNWIND $rows AS r MATCH (a:Account {{eid: r.s}}), (b:Account {{eid: r.d}}) "
                f"CREATE (a)-[:{lbl} {{eid: r.eid}}]->(b)",
                rows=erows,
            ).consume()


def batch_load_kuzu(workdir: str, g: PropertyGraph):
    import kuzu, shutil, uuid
    p = os.path.join(workdir, f"kz-{uuid.uuid4().hex}")
    shutil.rmtree(p, ignore_errors=True)
    db = kuzu.Database(p)
    con = kuzu.Connection(db)
    con.execute("CREATE NODE TABLE Account(eid STRING, name STRING, PRIMARY KEY(eid))")
    elabels = sorted({sorted(e.labels)[0] for e in g.edges.values()})
    for lbl in elabels:
        con.execute(f"CREATE REL TABLE {lbl}(FROM Account TO Account, eid STRING)")
    ncsv = os.path.join(workdir, "acc.csv")
    with open(ncsv, "w") as f:
        for n in g.nodes.values():
            f.write(f"{n.id},{dict(n.props).get('name', n.id)}\n")
    con.execute(f'COPY Account FROM "{ncsv}"')
    for lbl in elabels:
        ecsv = os.path.join(workdir, f"e_{lbl}.csv")
        with open(ecsv, "w") as f:
            for e in g.edges.values():
                if lbl in e.labels:
                    f.write(f"{e.src},{e.dst},{e.id}\n")
        con.execute(f'COPY {lbl} FROM "{ecsv}"')
    return db, con




def rpq_oracle_answers(g: PropertyGraph) -> dict[str, Any]:
    pat_base = dict(
        start=NodePattern(labels=("Account",), where=lambda n: n.id == "n1"),
        segments=(
            QuantifiedSegment(EdgePattern(labels=("A",), direction="right"), NodePattern(labels=("Account",)), 2, 2),
            QuantifiedSegment(EdgePattern(labels=("B",), direction="right"), NodePattern(labels=("Account",)), 1, 1),
        ),
    )
    out = {}
    for r in ("WALK", "TRAIL", "ACYCLIC", "SIMPLE"):
        for s in ("ALL", "ANY", "ALL SHORTEST", "ANY SHORTEST"):
            res = match(g, PathPattern(restrictor=r, selector=s, **pat_base))
            if res.deterministic:
                cnt = dict(sorted(collections.Counter((p.start, p.end) for p in res.exact).items()))
                out[f"{r}|{s}"] = {"deterministic": True, "pairs": {f"{k[0]}->{k[1]}": v for k, v in cnt.items()}}
            else:
                out[f"{r}|{s}"] = {
                    "deterministic": False,
                    "per_partition_count": {f"{k[0]}->{k[1]}": v for k, v in sorted(res.per_partition_count.items())},
                }
    return out


def eval_rpq_verdict(g: PropertyGraph, restrictor: str, selector: str, observed: collections.Counter) -> str:
    res = match(
        g,
        PathPattern(
            start=NodePattern(labels=("Account",), where=lambda n: n.id == "n1"),
            segments=(
                QuantifiedSegment(EdgePattern(labels=("A",), direction="right"), NodePattern(labels=("Account",)), 2, 2),
                QuantifiedSegment(EdgePattern(labels=("B",), direction="right"), NodePattern(labels=("Account",)), 1, 1),
            ),
            restrictor=restrictor,
            selector=selector,
        ),
    )
    if res.deterministic:
        want = collections.Counter((p.start, p.end) for p in res.exact)
        return "CONFORMS" if observed == want else f"DIVERGES(got={dict(observed)},want={dict(want)})"
    adm = {(p.start, p.end) for p in res.admissible}
    if all(k in adm for k in observed) and observed == collections.Counter(res.per_partition_count):
        return "CONFORMS"
    return f"DIVERGES(got={dict(observed)},want_part={dict(res.per_partition_count)})"


def build_rpq_query(dialect_kind: str, restrictor: str, selector: str) -> str | None:
    r_kw = "" if restrictor == "WALK" else restrictor
    s_kw = "" if selector == "ALL" else selector
    prefix = (" ".join(p for p in (s_kw, r_kw) if p) + " ").lstrip()
    if prefix:
        prefix = prefix if prefix.endswith(" ") else prefix + " "

    if dialect_kind == "pgq":
        return (
            f"FROM GRAPH_TABLE(g MATCH {prefix}"
            f"(x:Account)-[e1:A]->{{2,2}}(m:Account)-[e2:B]->{{1,1}}(y:Account) "
            f"WHERE x.eid='n1' COLUMNS (x.eid AS s, y.eid AS t)) SELECT s, t"
        )
    if dialect_kind == "gql":
        return (
            f"MATCH {prefix}(x:Account)-[:A]->{{2,2}}(m:Account)-[:B]->{{1,1}}(y:Account) "
            f"WHERE x.eid='n1' RETURN x.eid AS s, y.eid AS t"
        )
    if dialect_kind == "cypher_qpp":
        # Neo4j 2026 QPP + GQL prefix surface
        r_exp = "REPEATABLE ELEMENTS" if restrictor == "WALK" else r_kw
        p_qpp = (" ".join(p for p in (s_kw, r_exp) if p)).strip()
        p_qpp = (p_qpp + " ") if p_qpp else ""
        return (
            f"MATCH {p_qpp}(x:Account) (()-[:A]->()){{2,2}} (m:Account) (()-[:B]->()){{1,1}} (y:Account) "
            f"WHERE x.eid='n1' RETURN x.eid AS s, y.eid AS t"
        )
    if dialect_kind == "cypher_gql_legacy":
        r_exp = "WALK" if restrictor == "WALK" else r_kw
        p_leg = (" ".join(p for p in (s_kw, r_exp) if p)).strip()
        p_leg = (p_leg + " ") if p_leg else ""
        return (
            f"MATCH {p_leg}(x:Account)-[:A*2..2]->(m:Account)-[:B*1..1]->(y:Account) "
            f"WHERE x.eid='n1' RETURN x.eid AS s, y.eid AS t"
        )
    if dialect_kind == "cypher_common":
        if restrictor not in ("WALK", "TRAIL"):
            return None
        if selector == "ALL":
            return (
                "MATCH (x:Account)-[:A*2..2]->(m:Account)-[:B]->(y:Account) "
                "WHERE x.eid='n1' RETURN x.eid AS s, y.eid AS t"
            )
        if selector == "ALL SHORTEST":
            return (
                "MATCH p=(x:Account)-[:A*2..2]->(m:Account)-[:B]->(y:Account) WHERE x.eid='n1' "
                "WITH x, y, min(length(p)) AS ml "
                "MATCH q=(x)-[:A*2..2]->()-[:B]->(y) WHERE length(q)=ml "
                "RETURN x.eid AS s, y.eid AS t"
            )
        return None
    return None


