#!/usr/bin/env python3
"""External-Turf Public Graph Benchmark Runner for GPML v3.0 (#11).

Benchmarks live graph engines (`Samyama-Graph Semiring+Automaton`, `Samyama Legacy DFS`
ablation, `DuckPGQ`, `Kuzu`, `LadybugDB`, `Neo4j 2026.04`, `Neo4j 5.26`, `Memgraph`,
`FalkorDB`, `Grafeo`) across three public external benchmarks:
  1. WDBench Real Wikidata RPQs (`Queries/paths.txt` over `data/wdbench_wikidata_real.json`)
  2. LDBC SNB SF1 (`2,500`-person Core across all engines + full `10,620`-person /
     `227,910`-edge SF1 scale)
  3. LDBC FinBench Multi-Scale Cyclic Transfer + Guarantee Fraud Topologies
     (`S`: 200V, `M`: 1,000V, `L`: 2,500V, `XL`: 10,000V / 55,000E)

Records median & p95 latency (ms, 1 warmup + 5 measured runs), peak memory (MB),
exact returned multiplicities, and bag-vs-set multiplicity loss (%) against the
mechanically verified ISO GPML reference oracle. Writes `results/external_benchmarks.json`.
"""
from __future__ import annotations

import collections
import importlib
import json
import os
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import time
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from engines_adapters import BoltAdapter, EngineError, FalkorAdapter, GrafeoAdapter  # noqa: E402
from external_workloads import (  # noqa: E402
    load_ldbc_snb_sf1,
    load_wdbench_wikidata,
    make_finbench_fraud_graph,
    render_workload_query,
)
from gpml_ref import EdgePattern, NodePattern, PathPattern, QuantifiedSegment, UNBOUNDED  # noqa: E402
from graph import PropertyGraph  # noqa: E402
from semiring_exec import semiring_walk_counts_only, stratified_automaton_match  # noqa: E402

QUERY_TIMEOUT_S = 15.0


def host_meta() -> dict[str, Any]:
    l1, l5, l15 = os.getloadavg()
    return {
        "cpus": os.cpu_count() or 1,
        "load_1m": round(l1, 2),
        "load_5m": round(l5, 2),
        "load_15m": round(l15, 2),
        "self_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2),
    }


def docker_mem_mb(container: str | None) -> float | None:
    if not container:
        return None
    try:
        out = subprocess.check_output(
            ["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", container],
            text=True,
            timeout=4,
        ).strip()
        used = out.split("/")[0].strip()
        for suf, mult in (("GiB", 1024.0), ("MiB", 1.0), ("KiB", 1.0 / 1024.0)):
            if used.endswith(suf):
                return round(float(used[: -len(suf)]) * mult, 2)
    except Exception:
        pass
    return None


def proc_rss_mb(pid: int | None) -> float | None:
    if not pid:
        return None
    try:
        status = Path(f"/proc/{pid}/status").read_text()
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                kb = int(line.split()[1])
                return round(kb / 1024.0, 2)
    except Exception:
        pass
    return None


class MultiLabelDuckPGQ:
    name = "duckpgq"
    kind = "pgq"

    def __init__(self):
        import duckdb
        self.con = duckdb.connect()
        self.con.execute("INSTALL duckpgq FROM community; LOAD duckpgq;")
        self.version = duckdb.__version__

    def load(self, g: PropertyGraph):
        self.con.execute("DROP PROPERTY GRAPH IF EXISTS g;")
        elabels = sorted({sorted(e.labels)[0] for e in g.edges.values()})
        for lbl in elabels:
            self.con.execute(f"DROP TABLE IF EXISTS {lbl};")
        self.con.execute("DROP TABLE IF EXISTS Entity;")
        self.con.execute("CREATE TABLE Entity(eid VARCHAR PRIMARY KEY);")
        self.con.executemany("INSERT INTO Entity VALUES (?)", [(nid,) for nid in g.nodes])
        edge_clauses = []
        for lbl in elabels:
            self.con.execute(f"CREATE TABLE {lbl}(src VARCHAR, dst VARCHAR);")
            rows = [(e.src, e.dst) for e in g.edges.values() if lbl in e.labels]
            if rows:
                self.con.executemany(f"INSERT INTO {lbl} VALUES (?, ?)", rows)
            edge_clauses.append(
                f"{lbl} SOURCE KEY (src) REFERENCES Entity (eid) DESTINATION KEY (dst) REFERENCES Entity (eid)"
            )
        self.con.execute(
            f"CREATE PROPERTY GRAPH g VERTEX TABLES (Entity) EDGE TABLES ({', '.join(edge_clauses)});"
        )

    def count_query(self, q: str) -> int:
        try:
            row = self.con.execute(q).fetchone()
            return int(row[0]) if row else 0
        except Exception as ex:
            raise EngineError(str(ex)[:200]) from ex


class MultiLabelKuzu:
    kind = "cypher_common"

    def __init__(self, workdir: str, mod_name: str = "kuzu", label_name: str = "kuzu"):
        self._mod = importlib.import_module(mod_name)
        self.name = label_name
        self.version = getattr(self._mod, "__version__", "unknown")
        self.workdir = workdir
        self.db = None
        self.con = None

    def load(self, g: PropertyGraph):
        import shutil, uuid
        p = os.path.join(self.workdir, f"{self.name}-{uuid.uuid4().hex}")
        shutil.rmtree(p, ignore_errors=True)
        self.db = self._mod.Database(p)
        self.con = self._mod.Connection(self.db)
        try:
            self.con.set_query_timeout(int(QUERY_TIMEOUT_S * 1000))
        except Exception:
            pass
        self.con.execute("CREATE NODE TABLE Entity(eid STRING, PRIMARY KEY(eid))")
        ncsv = os.path.join(self.workdir, f"{self.name}_n.csv")
        with open(ncsv, "w", encoding="utf-8") as f:
            for nid in g.nodes:
                f.write(f"{nid}\n")
        self.con.execute(f'COPY Entity FROM "{ncsv}"')
        elabels = sorted({sorted(e.labels)[0] for e in g.edges.values()})
        for lbl in elabels:
            self.con.execute(f"CREATE REL TABLE {lbl}(FROM Entity TO Entity)")
            ecsv = os.path.join(self.workdir, f"{self.name}_{lbl}.csv")
            with open(ecsv, "w", encoding="utf-8") as f:
                for e in g.edges.values():
                    if lbl in e.labels:
                        f.write(f"{e.src},{e.dst}\n")
            self.con.execute(f'COPY {lbl} FROM "{ecsv}"')

    def count_query(self, q: str) -> int:
        try:
            r = self.con.execute(q)
            row = r.get_next() if r.has_next() else [0]
            return int(row[0])
        except Exception as ex:
            raise EngineError(str(ex)[:200]) from ex


class SamyamaHttpBench:
    kind = "cypher_gql_legacy"

    def __init__(self, name: str, binary: str, port: int, resp_port: int, env_extra: dict[str, str] | None = None):
        import requests
        self.name = name
        self.binary = binary
        self.port = port
        self.resp_port = resp_port
        self.base = f"http://127.0.0.1:{port}"
        self.env_extra = env_extra or {}
        self._req = requests
        self.proc: subprocess.Popen | None = None
        self.restart()
        r = self._req.post(f"{self.base}/api/query", json={"query": "RETURN 1"}, timeout=5).json()
        self.version = f"samyama {r.get('engine_version', '1.19.0')}"

    def restart(self):
        import socket
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except Exception:
                self.proc.kill()
            self.proc = None
        for _ in range(40):
            with socket.socket() as sk:
                sk.settimeout(0.2)
                if sk.connect_ex(("127.0.0.1", self.port)) != 0:
                    break
            time.sleep(0.1)
        env = os.environ.copy()
        env.update(self.env_extra)
        self.proc = subprocess.Popen(
            [self.binary, "--port", str(self.resp_port), "--http-port", str(self.port), "--ephemeral"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        for _ in range(80):
            try:
                r = self._req.post(f"{self.base}/api/query", json={"query": "RETURN 1"}, timeout=1)
                if r.status_code == 200:
                    return
            except Exception:
                time.sleep(0.15)
        raise RuntimeError(f"{self.name} failed to start on {self.port}")

    def stop(self):
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except Exception:
                self.proc.kill()
            self.proc = None

    def _post(self, q: str, timeout: float = 60.0) -> dict[str, Any]:
        r = self._req.post(f"{self.base}/api/query", json={"query": q, "dialect": "gql"}, timeout=timeout)
        if r.status_code >= 400:
            raise EngineError(f"HTTP {r.status_code}: {r.text[:180]}")
        body = r.json()
        if body.get("error"):
            raise EngineError(str(body["error"])[:180])
        return body

    def load(self, g: PropertyGraph):
        self.restart()
        self._post("CREATE INDEX ON :Entity(eid)")
        nlist = [{"eid": nid} for nid in g.nodes]
        for i in range(0, len(nlist), 2000):
            self._post(f"UNWIND {json.dumps(nlist[i:i+2000])} AS r CREATE (:Entity {{eid: r.eid}})", timeout=120.0)
        by_lbl: dict[str, list[dict[str, str]]] = collections.defaultdict(list)
        for e in g.edges.values():
            by_lbl[sorted(e.labels)[0]].append({"s": e.src, "d": e.dst})
        for lbl, erows in by_lbl.items():
            for i in range(0, len(erows), 2000):
                self._post(
                    f"UNWIND {json.dumps(erows[i:i+2000])} AS r "
                    f"MATCH (a:Entity {{eid: r.s}}), (b:Entity {{eid: r.d}}) CREATE (a)-[:{lbl}]->(b)",
                    timeout=120.0,
                )

    def count_query(self, q: str) -> int:
        try:
            body = self._post(q, timeout=QUERY_TIMEOUT_S)
        except self._req.Timeout as ex:
            self.restart()
            raise TimeoutError(f">{QUERY_TIMEOUT_S}s") from ex
        recs = body.get("records") or []
        return int(recs[0][0]) if recs else 0


class BoltBench:
    def __init__(self, name: str, kind: str, uri: str, auth: tuple[str, str] | None, container: str):
        self.adapter = BoltAdapter(name, uri, auth)
        self.name = name
        self.kind = kind
        self.version = self.adapter.version
        self.container = container

    def load(self, g: PropertyGraph):
        with self.adapter.driver.session() as s:
            s.run("MATCH (n) DETACH DELETE n").consume()
            try:
                s.run("CREATE INDEX ent_eid IF NOT EXISTS FOR (n:Entity) ON (n.eid)").consume()
            except Exception:
                try:
                    s.run("CREATE INDEX ON :Entity(eid)").consume()
                except Exception:
                    pass
            nlist = [{"eid": nid} for nid in g.nodes]
            for i in range(0, len(nlist), 2500):
                s.run("UNWIND $rows AS r CREATE (:Entity {eid: r.eid})", rows=nlist[i:i+2500]).consume()
            by_lbl: dict[str, list[dict[str, str]]] = collections.defaultdict(list)
            for e in g.edges.values():
                by_lbl[sorted(e.labels)[0]].append({"s": e.src, "d": e.dst})
            for lbl, erows in by_lbl.items():
                for i in range(0, len(erows), 2500):
                    s.run(
                        f"UNWIND $rows AS r MATCH (a:Entity {{eid: r.s}}), (b:Entity {{eid: r.d}}) "
                        f"CREATE (a)-[:{lbl}]->(b)",
                        rows=erows[i:i+2500],
                    ).consume()

    def count_query(self, q: str) -> int:
        from neo4j import Query
        try:
            with self.adapter.driver.session() as s:
                res = s.run(Query(q, timeout=QUERY_TIMEOUT_S))
                rec = res.single()
                return int(rec[0]) if rec else 0
        except Exception as ex:
            msg = str(ex)
            if "TimedOut" in msg or "timeout" in msg.lower() or "TransactionTimedOut" in msg:
                raise TimeoutError(msg[:160]) from ex
            raise EngineError(msg[:200]) from ex


class FalkorBench:
    name = "falkordb"
    kind = "cypher_common"

    def __init__(self, port: int = 16380, container: str = "cf-v30-falkor"):
        self.adapter = FalkorAdapter(host="127.0.0.1", port=port)
        self.version = self.adapter.version
        self.container = container

    def load(self, g: PropertyGraph):
        try:
            self.adapter.g.delete()
        except Exception:
            pass
        self.adapter.g = self.adapter.client.select_graph("gpml_ext")
        try:
            self.adapter.g.query("CREATE INDEX FOR (n:Entity) ON (n.eid)")
        except Exception:
            pass
        nlist = [{"eid": nid} for nid in g.nodes]
        for i in range(0, len(nlist), 2000):
            self.adapter.g.query(
                f"UNWIND {json.dumps(nlist[i:i+2000])} AS r CREATE (:Entity {{eid: r.eid}})"
            )
        by_lbl: dict[str, list[dict[str, str]]] = collections.defaultdict(list)
        for e in g.edges.values():
            by_lbl[sorted(e.labels)[0]].append({"s": e.src, "d": e.dst})
        for lbl, erows in by_lbl.items():
            for i in range(0, len(erows), 2000):
                self.adapter.g.query(
                    f"UNWIND {json.dumps(erows[i:i+2000])} AS r "
                    f"MATCH (a:Entity {{eid: r.s}}), (b:Entity {{eid: r.d}}) CREATE (a)-[:{lbl}]->(b)"
                )

    def count_query(self, q: str) -> int:
        try:
            res = self.adapter.g.query(q, timeout=int(QUERY_TIMEOUT_S * 1000))
            return int(res.result_set[0][0]) if res.result_set else 0
        except Exception as ex:
            msg = str(ex)
            if "timed out" in msg.lower() or "timeout" in msg.lower():
                raise TimeoutError(msg[:160]) from ex
            raise EngineError(msg[:200]) from ex


def oracle_count(
    g: PropertyGraph,
    anchor: str,
    segments: list[tuple[str, int, int | None]],
    restrictor: str,
    selector: str,
) -> int | None:
    segs = tuple(
        QuantifiedSegment(
            EdgePattern(labels=(el,), direction="right"),
            NodePattern(labels=("Entity",)),
            lo,
            UNBOUNDED if hi is None else hi,
        )
        for el, lo, hi in segments
    )
    pat = PathPattern(
        start=NodePattern(labels=("Entity",), where=lambda n, _a=anchor: n.id == _a),
        segments=segs,
        restrictor=restrictor,
        selector=selector,
    )
    if restrictor == "WALK":
        return sum(semiring_walk_counts_only(g, pat).values())
    if len(g.nodes) <= 2600 and sum((hi or 6) for _, _, hi in segments) <= 4:
        res = stratified_automaton_match(g, pat)
        return len(res.exact) if res.deterministic else sum(res.per_partition_count.values())
    return None


def measure_case(eng: Any, q: str | None, oracle_val: int | None, runs: int = 5) -> dict[str, Any]:
    if q is None:
        return {"status": "INEXPRESSIBLE"}
    try:
        cnt = eng.count_query(q)  # warm-up
        times_ms: list[float] = []
        for _ in range(runs):
            t0 = time.perf_counter()
            c_i = eng.count_query(q)
            times_ms.append((time.perf_counter() - t0) * 1000.0)
            cnt = c_i
        times_sorted = sorted(times_ms)
        med = round(statistics.median(times_sorted), 3)
        p95 = round(times_sorted[min(len(times_sorted) - 1, int(0.95 * len(times_sorted)))], 3)
        loss_pct = None
        if oracle_val is not None and oracle_val > 0:
            loss_pct = round(max(0.0, (oracle_val - cnt) * 100.0 / oracle_val), 2)
        mem = (
            proc_rss_mb(getattr(getattr(eng, "proc", None), "pid", None))
            or docker_mem_mb(getattr(eng, "container", None))
            or round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)
        )
        return {
            "status": "OK",
            "count": cnt,
            "oracle_count": oracle_val,
            "bag_loss_pct": loss_pct,
            "median_ms": med,
            "p95_ms": p95,
            "mem_mb": mem,
        }
    except TimeoutError as tex:
        return {"status": "TIMEOUT", "timeout_ms": QUERY_TIMEOUT_S * 1000.0, "detail": str(tex)}
    except EngineError as eex:
        return {"status": "REJECTS", "detail": str(eex)}
    except Exception as ex:
        return {"status": "ERROR", "detail": f"{type(ex).__name__}: {ex}"[:180]}
