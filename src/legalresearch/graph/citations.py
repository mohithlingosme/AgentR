"""Citation-network analysis over the collected library (NetworkX, CPU only).

Only edges that were actually retrieved are drawn. Unresolved references are counted
and reported rather than guessed at, because a missing edge is itself a finding.
"""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import networkx as nx
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.normalise import is_valid_doi, normalise_doi

MAX_METRIC_NODES = 1500


@dataclass
class NetworkSnapshot:
    nodes: int = 0
    edges: int = 0
    resolved_edges: int = 0
    unresolved_edges: int = 0
    unresolved_references: int = 0
    components: int = 0
    isolated: int = 0
    foundational: list = field(default_factory=list)
    most_cited_local: list = field(default_factory=list)
    bridges: list = field(default_factory=list)
    clusters: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "nodes": self.nodes, "edges": self.edges,
            "resolved_edges": self.resolved_edges,
            "unresolved_edges": self.unresolved_edges,
            "unresolved_references": self.unresolved_references,
            "components": self.components, "isolated": self.isolated,
            "foundational": self.foundational, "most_cited_local": self.most_cited_local,
            "bridges": self.bridges, "clusters": self.clusters, "notes": self.notes,
        }


def build_network(session: Session, project_id: int,
                  include_external: bool = True) -> nx.DiGraph:
    """Nodes are library sources; edges are recorded citation relations."""
    graph = nx.DiGraph()
    sources = session.scalars(
        select(models.ResearchSource).where(models.ResearchSource.project_id == project_id)
    ).all()
    by_id = {}
    for src in sources:
        node_id = f"S{src.id}"
        graph.add_node(
            node_id, code=src.code, title=src.title, year=src.year, venue=src.venue,
            doi=src.doi, kind=str(src.kind), citations=src.citation_count or 0,
            in_library=True, verification=str(src.verification_status),
        )
        by_id[src.id] = node_id

    edges = session.scalars(select(models.Citation).where(
        models.Citation.project_id == project_id)).all()
    for edge in edges:
        citing = session.get(models.AcademicPaper, edge.citing_paper_id)
        if citing is None:
            continue
        tail = by_id.get(citing.source_id)
        if tail is None:
            continue
        if edge.cited_source_id and edge.cited_source_id in by_id:
            head = by_id[edge.cited_source_id]
            graph.add_edge(tail, head, kind=str(edge.citation_type), resolved=True,
                           confidence=edge.matched_confidence)
        elif include_external:
            ext = f"X{normalise_doi(edge.cited_doi) or edge.cited_raw[:80] or edge.id}"
            graph.add_node(
                ext, code=ext, title=edge.cited_title or edge.cited_raw[:160],
                year=edge.cited_year, doi=normalise_doi(edge.cited_doi), kind="EXTERNAL",
                in_library=False, citations=0,
            )
            graph.add_edge(tail, ext, kind=str(edge.citation_type), resolved=False,
                           confidence=edge.matched_confidence)
    return graph


def analyse(session: Session, project_id: int, top_n: int = 10) -> NetworkSnapshot:
    graph = build_network(session, project_id)
    snap = NetworkSnapshot(nodes=graph.number_of_nodes(), edges=graph.number_of_edges())
    if graph.number_of_edges() == 0:
        snap.notes.append("no citation edges stored yet — run citation discovery first")
        library = [n for n, d in graph.nodes(data=True) if d.get("in_library")]
        snap.nodes = len(library)
        return snap

    snap.resolved_edges = sum(1 for _u, _v, d in graph.edges(data=True) if d.get("resolved"))
    snap.unresolved_edges = snap.edges - snap.resolved_edges
    snap.unresolved_references = sum(
        1 for _n, d in graph.nodes(data=True) if not d.get("in_library")
    )
    undirected = graph.to_undirected()
    snap.components = nx.number_connected_components(undirected)
    snap.isolated = sum(1 for _n, deg in graph.degree() if deg == 0)

    in_deg = dict(graph.in_degree())
    library_nodes = [n for n, d in graph.nodes(data=True) if d.get("in_library")]

    snap.most_cited_local = [
        _node_brief(graph, n, in_deg.get(n, 0))
        for n in sorted(library_nodes, key=lambda x: (-in_deg.get(x, 0),))[:top_n]
        if in_deg.get(n, 0) > 0
    ]

    metrics_graph = graph
    limited = False
    if graph.number_of_nodes() > MAX_METRIC_NODES:
        chosen = [n for n, d in graph.nodes(data=True)
                  if d.get("in_library")][:MAX_METRIC_NODES]
        metrics_graph = graph.subgraph(chosen).copy()
        limited = True
        snap.notes.append(
            f"centrality computed on {metrics_graph.number_of_nodes()} of "
            f"{graph.number_of_nodes()} nodes to stay within memory limits"
        )

    pagerank = {}
    betweenness = {}
    try:
        if metrics_graph.number_of_nodes():
            pagerank = nx.pagerank(metrics_graph, max_iter=100)
            if metrics_graph.number_of_nodes() <= 600:
                betweenness = nx.betweenness_centrality(metrics_graph)
    except Exception as exc:  # convergence failure on a thin graph
        snap.notes.append(f"centrality skipped: {type(exc).__name__}: {exc}")

    combined = sorted(
        library_nodes,
        key=lambda n: (pagerank.get(n, 0.0) + (0.25 * betweenness.get(n, 0.0)),
                       -((graph.nodes[n].get("year") or 2100))),
        reverse=True,
    )
    snap.foundational = [_node_brief(graph, n, in_deg.get(n, 0), pagerank.get(n, 0.0))
                         for n in combined[:top_n]]
    snap.bridges = [
        _node_brief(graph, n, in_deg.get(n, 0), pagerank.get(n, 0.0), betweenness.get(n, 0.0))
        for n in sorted(betweenness, key=betweenness.get, reverse=True)[:top_n]
        if betweenness.get(n, 0.0) > 0 and graph.nodes.get(n, {}).get("in_library")
    ] if betweenness else []

    try:
        if undirected.number_of_edges():
            communities = nx.community.greedy_modularity_communities(undirected)
            snap.clusters = [
                {
                    "size": len(comm),
                    "themes_hint": _cluster_hint(graph, comm),
                    "members": [graph.nodes[n].get("code", n) for n in list(comm)[:12]],
                }
                for comm in sorted(communities, key=len, reverse=True)[:8]
            ]
    except Exception as exc:  # pragma: no cover - networkx version drift
        snap.notes.append(f"community detection skipped: {exc}")

    if limited:
        snap.notes.append("network truncated for centrality only; edges stored are complete")
    if snap.unresolved_references:
        snap.notes.append(
            f"{snap.unresolved_references} cited work(s) are outside the library: they are real "
            "references in the collected papers, but their metadata was not retrieved and they "
            "must not be cited as if checked."
        )
    return snap


def _node_brief(graph: nx.DiGraph, node: str, in_degree: int,
                pagerank: float = 0.0, betweenness: float = 0.0) -> dict:
    data = graph.nodes.get(node, {})
    return {
        "code": data.get("code", node),
        "title": (data.get("title") or "")[:180],
        "year": data.get("year"),
        "venue": (data.get("venue") or "")[:120],
        "doi": data.get("doi") or "",
        "in_library": bool(data.get("in_library")),
        "local_cited_by": in_degree,
        "external_citations": data.get("citations", 0),
        "pagerank": round(pagerank, 6),
        "betweenness": round(betweenness, 6),
    }


def _cluster_hint(graph: nx.DiGraph, members) -> str:
    words: Counter[str] = Counter()
    for node in members:
        title = (graph.nodes[node].get("title") or "").lower()
        for word in title.split():
            if len(word) > 5:
                words[word] += 1
    return ", ".join(w for w, _c in words.most_common(4)) or "unlabelled cluster"


def suggest_retrieval_targets(session: Session, project_id: int, limit: int = 20) -> list[dict]:
    """Cited works outside the library, ranked by how often they are cited.

    These are the cheapest high-value next fetches: a work cited by several collected
    papers is foundational whether or not we hold it.
    """
    rows = session.scalars(
        select(models.Citation).where(models.Citation.project_id == project_id)
    ).all()
    tally: dict[str, dict] = {}
    for edge in rows:
        if edge.cited_source_id:
            continue
        key = normalise_doi(edge.cited_doi) or (edge.cited_title or edge.cited_raw)[:120]
        if not key:
            continue
        entry = tally.setdefault(key, {
            "doi": normalise_doi(edge.cited_doi), "title": edge.cited_title or edge.cited_raw[:160],
            "year": edge.cited_year, "cited_by": 0, "valid_doi": is_valid_doi(edge.cited_doi),
        })
        entry["cited_by"] += 1
    ranked = sorted(tally.values(), key=lambda x: (-x["cited_by"], x["year"] or 0), reverse=False)
    ranked.sort(key=lambda x: -x["cited_by"])
    return ranked[:limit]


def path_between(session: Session, project_id: int, code_a: str, code_b: str,
                 max_hops: int = 6) -> dict:
    """Shortest citation path between two library records, if one exists."""
    graph = build_network(session, project_id)
    node_a = _node_for_code(graph, code_a)
    node_b = _node_for_code(graph, code_b)
    if not node_a or not node_b:
        return {"found": False, "reason": "one or both records are not in the network"}
    for direction_graph in (graph, graph.reverse()):
        try:
            path = nx.shortest_path(direction_graph, node_a, node_b)
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            continue
        if len(path) - 1 <= max_hops:
            return {
                "found": True, "hops": len(path) - 1,
                "direction": "forward" if direction_graph is graph else "reverse",
                "chain": [graph.nodes[n].get("code", n) for n in path],
                "titles": [(graph.nodes[n].get("title") or "")[:90] for n in path],
            }
    return {"found": False, "reason": f"no directed path within {max_hops} hops"}


def _node_for_code(graph: nx.DiGraph, code: str) -> str | None:
    for node, data in graph.nodes(data=True):
        if data.get("code") == code:
            return node
    return None


def export_network(session: Session, project_id: int, out_dir: Path,
                   fmt: str = "json") -> dict:
    graph = build_network(session, project_id)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"citation_network_{project_id}.{fmt}"
    if fmt == "graphml":
        try:
            plain = nx.DiGraph()
            for node, data in graph.nodes(data=True):
                plain.add_node(node, **{k: (str(v) if v is not None else "") for k, v in data.items()})
            for u, v, data in graph.edges(data=True):
                plain.add_edge(u, v, **{k: str(v2) if v2 is not None else ""
                                         for k, v2 in data.items()})
            nx.write_graphml(plain, str(path))
        except Exception as exc:
            return {"written": False, "error": f"{type(exc).__name__}: {exc}", "path": str(path)}
    else:
        payload = {
            "nodes": [{"id": n, **d} for n, d in graph.nodes(data=True)],
            "edges": [{"source": u, "target": v, **d} for u, v, d in graph.edges(data=True)],
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "written": True, "path": str(path), "format": fmt,
        "nodes": graph.number_of_nodes(), "edges": graph.number_of_edges(),
    }
