"""Static architecture checks for the local-first modular monolith.

Run directly (`python scripts/check_architecture.py`, exit 1 on a violation) or through
`tests/test_architecture.py`, which is what CI runs. The rules come from
TASK-LRAI-ENG-001-05/06 in the charter: dependency directions are documented in
`docs/ARCHITECTURE.md`, and this file is the executable half of that document.

Two design choices are deliberate:

**Every rule here holds on the current tree.** A check that fails is not a guard, it is noise that
someone will switch off. So debt that cannot be removed in this change is *frozen* in a ceiling or
an exception with a reason, and the check then forbids growth. The `EDGE_CEILINGS` table prints a
note when a ceiling is no longer reached, so the frozen number shrinks as the debt is paid rather
than quietly going stale.

**A new violation says which rule it broke and why the direction matters.** The message is the
documentation; nobody should have to open this file to understand a failure.
"""
from __future__ import annotations

import ast
import collections
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "src" / "legalresearch"
MANIFESTS = [REPO / "pyproject.toml", REPO / "requirements.txt"]
PACKAGE = "legalresearch"

STDLIB = set(sys.stdlib_module_names)

# ---------------------------------------------------------------- rule 1: pure domain

#: `domain` is the only layer with no excuse for reaching outward: it holds the rules that the API,
#: the Streamlit screens, the orchestration engine and the tests all have to agree on. If it ever
#: imports SQLAlchemy or an HTTP client, those rules stop being checkable without a database.
DOMAIN_ALLOWED_INTERNAL = "domain"

# ---------------------------------------------------------------- rule 2: directions

#: `from_package -> to_package` pairs that must never appear. Each line is a direction that is
#: absent from the tree today and that would make the modular monolith harder to run, not easier.
FORBIDDEN_EDGES: dict[tuple[str, str], str] = {
    ("domain", "*"): "domain is pure: no database, no HTTP, no model call, no framework",
    ("config", "*"): "config reads the environment and nothing else; anything it imports could not be configured",
    ("cancellation", "*"): "cancellation is a leaf primitive shared by every layer",
    ("db", "api"): "storage cannot depend on a transport; the dependency runs the other way",
    ("db", "services"): "a repository may not call the business rule that uses it",
    ("db", "ui"): "storage cannot depend on a screen",
    ("db", "llm"): "persistence never calls a model",
    ("db", "orchestration"): "persistence never drives a run",
    ("cost", "api"): "the ledger must keep working when no server is loaded",
    ("cost", "services"): "spend accounting is below the services that spend",
    ("cost", "ui"): "spend accounting does not depend on a screen",
    ("providers", "api"): "a provider is called by the platform, it never calls the platform's routes",
    ("providers", "services"): "a provider may not reach up into the layer that configures it",
    ("providers", "ui"): "a provider never renders",
    ("providers", "orchestration"): "a provider never drives a run",
    ("providers", "llm"): "the scholarly providers and the model gateway are siblings, not stacked",
    ("services", "api"): "a route may call a service; a service that imports its route is how the two become unseparable",
    ("services", "ui"): "business rules cannot depend on a screen",
    ("orchestration", "api"): "a run must be executable from the CLI with no server present",
    ("orchestration", "ui"): "a run cannot depend on a screen",
    ("llm", "api"): "the model gateway is below the transport",
    ("llm", "ui"): "the model gateway cannot depend on a screen",
    ("api", "ui"): "the FastAPI app and the Streamlit app stay independent so either can be retired alone",
    ("ui", "api"): "the Streamlit screens read services directly; they do not make HTTP calls to themselves",
}

#: Debt we are paying down rather than banning outright: the direction may exist, but not more often
#: than the frozen count. `api` and `ui` importing storage directly is the "routes are not thin"
#: problem that TASK-LRAI-ENG-001-04 exists to fix; freezing the number stops it spreading while that
#: work is scheduled. Lower each ceiling as call sites move, and delete the entry at zero.
EDGE_CEILINGS: dict[tuple[str, str], int] = {
    ("api", "db"): 37,
    ("ui", "db"): 48,
    ("llm", "db"): 10,
    ("orchestration", "db"): 6,
}

EDGE_CEILINGS_NOTE = "ceiling is above the actual count - lower it to that number"

# ---------------------------------------------------------------- rule 3: one network door

#: Transport libraries. `urllib.parse` is URL arithmetic, not I/O, and is not listed.
TRANSPORT_MODULES = {"requests", "httpx", "aiohttp", "urllib3", "urllib.request", "socket"}

#: Every package that may open a socket on its own.
TRANSPORT_ALLOWED_PACKAGES = {"providers"}

#: File-level exceptions, each with the reason it is not a bypass. Anything else that reaches the
#: network outside `providers/` skips the SSRF guard, the rate limit and the cost ledger at once.
TRANSPORT_EXCEPTIONS: dict[str, str] = {
    "llm/gateway.py": "probes the local model runtime only, and returns early when offline mode is on",
    "ops/diagnostics.py": "loopback health probe of the local model runtime; no research text leaves the machine",
    "research_tools/registry.py": "Zotero local API check, refuses any host that is not loopback",
    "services/queue.py": "socket.gethostname() only, for building a worker identity string",
}

# ---------------------------------------------------------------- rule 4: no new infrastructure

#: The charter keeps this a single-process, single-database, local-first monolith until an evidenced
#: need is approved (TASK-LRAI-ENG-001-05). A broker, an object store or an RPC framework appearing
#: in the dependency list is that decision being made by accident.
INFRA_MODULES: dict[str, str] = {
    "celery": "task queue",
    "dramatiq": "task queue",
    "huey": "task queue",
    "arq": "task queue",
    "kombu": "message transport",
    "pika": "AMQP client",
    "kafka": "stream broker",
    "confluent_kafka": "stream broker",
    "nats": "message broker",
    "redis": "external cache/broker",
    "pymemcache": "external cache",
    "minio": "object store",
    "boto3": "cloud object storage",
    "aioboto3": "cloud object storage",
    "grpc": "RPC",
    "thrift": "RPC",
    "consul": "service discovery",
    "kubernetes": "container orchestration",
    "docker": "container orchestration",
}

# ---------------------------------------------------------------- graph building


def _module_names(node: ast.AST, rel: str) -> list[str]:
    """Absolute module names, with relative imports resolved against their own file."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if not isinstance(node, ast.ImportFrom):
        return []
    if not node.level:
        return [node.module] if node.module else []
    dirs = rel.split("/")[:-1]
    up = node.level - 1
    if up:
        dirs = dirs[: len(dirs) - up]
    return [".".join([PACKAGE, *dirs, node.module or ""]).rstrip(".")]


def _package_of(rel_path: str) -> str:
    parts = rel_path.split("/")
    return parts[0] if len(parts) > 1 else "_root_"


def build_edges(files: FileImports) -> tuple[collections.Counter, dict[tuple[str, str], list[str]]]:
    """Package-to-package import counts, with a few file:line examples kept for the failure text."""
    counts: collections.Counter = collections.Counter()
    where: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
    for rel, here, imports in files:
        for module, line in imports:
            if not module.startswith(PACKAGE):
                continue
            rest = module[len(PACKAGE):].lstrip(".")
            target = rest.split(".")[0] if rest else here
            if target and target != here:
                counts[(here, target)] += 1
                if len(where[(here, target)]) < 3:
                    where[(here, target)].append(f"{rel}:{line}")
    return counts, where


def _imports_of(path: Path, rel: str) -> list[tuple[str, int]]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError) as exc:  # pragma: no cover - an unparseable file fails the suite anyway
        raise RuntimeError(f"{path} cannot be parsed: {exc}") from exc
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        for name in _module_names(node, rel):
            found.append((name, getattr(node, "lineno", 0)))
    return found


#: (file inside the package, owning package, [(imported module, line)]) for every module on disk.
#: The checks take this list as an argument rather than walking the tree themselves so the tests can
#: hand them a violation that does not exist in the source.
FileImports = list[tuple[str, str, list[tuple[str, int]]]]


def collect_imports() -> FileImports:
    out: FileImports = []
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        out.append((rel, _package_of(rel), _imports_of(path, rel)))
    return out


# ---------------------------------------------------------------- checks


def check_domain_purity(files: FileImports) -> list[str]:
    problems: list[str] = []
    for rel, pkg, imports in files:
        if pkg != "domain":
            continue
        for module, line in imports:
            top = module.split(".")[0]
            if top == PACKAGE:
                if module.split(".")[1:2] and module.split(".")[1] != DOMAIN_ALLOWED_INTERNAL:
                    problems.append(
                        f"domain purity: {rel}:{line} imports {module} - domain may only import from "
                        "domain, so its rules stay testable without a database or a server"
                    )
            elif top not in STDLIB:
                problems.append(
                    f"domain purity: {rel}:{line} imports third-party {module} - keep the rules free "
                    "of database, network and LLM dependencies (TASK-LRAI-ENG-001-04)"
                )
    return problems


def check_forbidden_edges(counts: collections.Counter,
                          where: dict[tuple[str, str], list[str]]) -> list[str]:
    problems: list[str] = []
    for (src, dst), n in sorted(counts.items()):
        reason = FORBIDDEN_EDGES.get((src, dst)) or FORBIDDEN_EDGES.get((src, "*"))
        if reason:
            first = ", ".join(where[(src, dst)][:2])
            problems.append(f"forbidden direction: {src} -> {dst} ({n} import(s), e.g. {first}) - {reason}")
    return problems


def check_edge_ceilings(counts: collections.Counter) -> list[str]:
    problems: list[str] = []
    for pair, ceiling in sorted(EDGE_CEILINGS.items()):
        actual = counts.get(pair, 0)
        if actual > ceiling:
            problems.append(
                f"debt grew: {pair[0]} -> {pair[1]} has {actual} imports, ceiling {ceiling} - "
                "move the rule into a service instead of teaching the route another table"
            )
        elif 0 < actual < ceiling:
            print(f"  note: {pair[0]} -> {pair[1]} is at {actual}/{ceiling}; {EDGE_CEILINGS_NOTE}")
    return problems


def check_transport(files: FileImports) -> list[str]:
    problems: list[str] = []
    for rel, pkg, imports in files:
        if pkg in TRANSPORT_ALLOWED_PACKAGES or rel in TRANSPORT_EXCEPTIONS:
            continue
        for module, line in imports:
            if module.split(".")[0] not in TRANSPORT_MODULES and module not in TRANSPORT_MODULES:
                continue
            problems.append(
                f"network outside the provider layer: {rel}:{line} imports {module} - calls go "
                "through providers/, which is where the SSRF guard, the rate limit and the cost "
                "ledger live; add an exception to TRANSPORT_EXCEPTIONS only with a reason"
            )
    return problems


def check_infra(files: FileImports, manifests: list[Path] | None = None) -> list[str]:
    problems: list[str] = []
    for rel, _pkg, imports in files:
        for module, line in imports:
            top = module.split(".")[0]
            if top in INFRA_MODULES:
                problems.append(
                    f"new infrastructure: {rel}:{line} imports {module} ({INFRA_MODULES[top]}) - "
                    "this stays a single-process, single-database monolith until a measured need is "
                    "approved (TASK-LRAI-ENG-001-05)"
                )
    for manifest in manifests if manifests is not None else MANIFESTS:
        if not manifest.exists():
            continue
        body = manifest.read_text(encoding="utf-8", errors="replace").lower()
        for name, kind in INFRA_MODULES.items():
            if _declared(body, name):
                problems.append(
                    f"new infrastructure declared: {manifest.name} lists {name} ({kind}) - adding a "
                    "broker, cache or object store needs an evidenced need and owner approval"
                )
    return problems


def _declared(manifest_text: str, name: str) -> bool:
    """A requirement spelled as its own line, not as a substring of another package name."""
    return re.search(rf"(?m)^\s*{re.escape(name)}\s*(==|>=|<=|~=|!=|>|<|\[|$)", manifest_text) is not None


def check_mutual_pairs(counts: collections.Counter) -> list[str]:
    present = {tuple(sorted(pair)) for pair in counts if counts[(pair[1], pair[0])] > 0}
    problems: list[str] = []
    for pair in sorted(present):
        if pair not in MUTUAL_PAIRS:
            problems.append(
                f"new mutual dependency: {pair[0]} <-> {pair[1]} - two packages that import each "
                "other cannot be understood, tested or split apart independently"
            )
    return problems


#: Recorded as of the first run of this check. `services` sits on six of these nine pairs; that is
#: the shape to unwind first when the modules are bounded (TASK-LRAI-ENG-001-03).
MUTUAL_PAIRS = frozenset({
    ("evidence", "services"),
    ("journals", "services"),
    ("legal", "services"),
    ("opportunities", "research_control"),
    ("ops", "scheduler"),
    ("ops", "services"),
    ("orchestration", "planning"),
    ("orchestration", "services"),
    ("planning", "services"),
})


def all_violations() -> list[str]:
    files = collect_imports()
    counts, where = build_edges(files)
    problems: list[str] = []
    problems += check_domain_purity(files)
    problems += check_forbidden_edges(counts, where)
    problems += check_edge_ceilings(counts)
    problems += check_transport(files)
    problems += check_infra(files)
    problems += check_mutual_pairs(counts)
    return problems


def report() -> None:
    """Print the measured shape of the tree: this is what `docs/ARCHITECTURE.md` describes."""
    files = collect_imports()
    counts, _where = build_edges(files)
    sizes = collections.Counter(pkg for _rel, pkg, _imports in files)
    print(f"{len(files)} modules under {SRC.relative_to(REPO).as_posix()}\n")
    print(f"{'package':18s} {'files':>5}  {'imports from':44s} imported by")
    for pkg, n in sorted(sizes.items()):
        outs = sorted(((d, counts[(p, d)]) for (p, d) in counts if p == pkg), key=lambda x: -x[1])
        ins = sorted(((src, counts[(src, p)]) for (src, p) in counts if p == pkg), key=lambda x: -x[1])
        out_text = ", ".join(f"{d}({c})" for d, c in outs[:6]) or "-"
        in_text = ", ".join(f"{src}({c})" for src, c in ins[:6]) or "-"
        print(f"{pkg:18s} {n:5d}  {out_text:44s} {in_text}")
    print("\nmutual pairs (frozen debt):", ", ".join(f"{a} <-> {b}" for a, b in sorted(MUTUAL_PAIRS)))
    print("\nratcheted debt edges:")
    for pair, ceiling in sorted(EDGE_CEILINGS.items()):
        print(f"  {pair[0]} -> {pair[1]}: {counts.get(pair, 0)} of at most {ceiling}")
    print("\ntransport exceptions:")
    for rel, reason in sorted(TRANSPORT_EXCEPTIONS.items()):
        print(f"  {rel}: {reason}")


def main() -> int:
    if "--report" in sys.argv:
        report()
        return 0
    print(f"architecture checks over {len(list(SRC.rglob('*.py')))} modules in {SRC}")
    problems = all_violations()
    if problems:
        print(f"\n{len(problems)} violation(s):")
        for line in problems:
            print(f"  - {line}")
        return 1
    print("no violations")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
