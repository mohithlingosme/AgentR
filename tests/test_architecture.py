"""The modular monolith keeps its shape, or the build says so.

TASK-LRAI-ENG-001-06 asks for architecture tests or static checks for forbidden dependency patterns.
The rules live in `scripts/check_architecture.py`; `docs/ARCHITECTURE.md` explains why each direction
is allowed or refused. This file runs the checks on every `pytest`.

Half of the value is in the second group of tests. A guard that has never fired is indistinguishable
from a guard that cannot fire, so each check is also handed a violation that does not exist in the
source, to prove the failure text appears.
"""
from __future__ import annotations

import collections
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_architecture as arch  # noqa: E402

FILES = arch.collect_imports()
COUNTS, WHERE = arch.build_edges(FILES)


def test_the_tree_satisfies_every_architecture_rule():
    assert arch.all_violations() == []


def test_domain_imports_nothing_outside_itself():
    """The strongest fact about the current tree, so worth pinning directly rather than by proxy."""
    assert [pair for pair in COUNTS if pair[0] == "domain"] == []


def test_nothing_outside_ui_imports_ui():
    assert [pair for pair in COUNTS if pair[1] == "ui" and pair[0] != "ui"] == []


def test_services_do_not_import_the_api():
    assert COUNTS[("services", "api")] == 0
    assert COUNTS[("orchestration", "api")] == 0


def test_a_service_importing_its_route_is_reported():
    """The regression this check exists for: `services` used to import `api.routes.approvals`."""
    counts = collections.Counter({("services", "api"): 1})
    where = {("services", "api"): ["services/whatever.py:12"]}
    problems = arch.check_forbidden_edges(counts, where)
    assert len(problems) == 1
    assert problems[0].startswith("forbidden direction: services -> api")
    assert "services/whatever.py:12" in problems[0]


def test_an_impure_domain_module_is_reported():
    files = [("domain/rules.py", "domain", [("legalresearch.db.models", 4), ("sqlalchemy", 5)])]
    problems = arch.check_domain_purity(files)
    assert len(problems) == 2
    assert any("domain purity" in p and "legalresearch.db.models" in p for p in problems)
    assert any("third-party sqlalchemy" in p for p in problems)


def test_a_stdlib_only_domain_module_is_not_reported():
    files = [("domain/rules.py", "domain", [("datetime", 3), ("legalresearch.domain.enums", 4)])]
    assert arch.check_domain_purity(files) == []


def test_transport_outside_the_provider_layer_is_reported():
    files = [("legal/cases.py", "legal", [("requests", 7)])]
    problems = arch.check_transport(files)
    assert len(problems) == 1
    assert "network outside the provider layer" in problems[0]
    # The same import inside the sanctioned door, and in a recorded loopback exception, stays quiet.
    assert arch.check_transport([("providers/http.py", "providers", [("requests", 7)])]) == []
    assert arch.check_transport([("ops/diagnostics.py", "ops", [("urllib.request", 7)])]) == []


def test_parsing_a_url_is_not_treated_as_network_access():
    files = [("services/environment_config.py", "services", [("urllib.parse", 27)])]
    assert arch.check_transport(files) == []


def test_a_declared_broker_is_reported(tmp_path):
    manifest = tmp_path / "requirements.txt"
    manifest.write_text("fastapi==0.115\nredis>=5\nredislite>=1\n", encoding="utf-8")
    files = [("services/queue.py", "services", [("kombu", 3)])]
    problems = arch.check_infra(files, [manifest])
    assert any("imports kombu" in p for p in problems)
    assert any("requirements.txt lists redis" in p for p in problems)
    # A package whose name merely starts with a banned one must not be reported.
    assert not any("redislite" in p for p in problems)
    assert arch.check_infra(FILES, arch.MANIFESTS) == []


def test_a_new_mutual_dependency_is_reported():
    counts = collections.Counter({("cost", "services"): 1, ("services", "cost"): 1})
    assert any("cost <-> services" in p for p in arch.check_mutual_pairs(counts))
    assert arch.check_mutual_pairs(COUNTS) == []


def test_a_growing_debt_edge_is_reported():
    counts = collections.Counter({("api", "db"): arch.EDGE_CEILINGS[("api", "db")] + 1})
    problems = arch.check_edge_ceilings(counts)
    assert any("debt grew: api -> db" in p for p in problems)


def test_every_exception_carries_a_reason():
    """An unexplained exception is how a permanent exception starts."""
    assert all(reason.strip() for reason in arch.TRANSPORT_EXCEPTIONS.values())
    assert all(reason.strip() for reason in arch.FORBIDDEN_EDGES.values())
