"""Claims on the surface must be claims the registry can back (TRUST-01).

The provider list is the platform's own statement of what it can reach. A name in that list
that has no adapter is an advertisement, not a capability; an indexing claim in the docs is a
promise no code can verify. Both are checked here rather than left to review.
"""
from __future__ import annotations

import copy
import json
import re
import sys
from datetime import date
from pathlib import Path

from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.config import Settings
from legalresearch.db import models  # noqa: F401 - registers every table on Base.metadata
from legalresearch.db.base import Base
from legalresearch.domain.enums import ProviderId
from legalresearch.orchestration import workflow as wf
from legalresearch.providers.registry import provider_status

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_release_gates as release_gates  # noqa: E402


def test_every_advertised_provider_has_an_adapter():
    settings = Settings()
    installed = {row["provider_id"] for row in provider_status(settings)}
    advertised = set(settings.paid_providers_enabled())
    assert advertised <= installed, (
        f"the platform advertises providers with no adapter: {sorted(advertised - installed)}")
    assert installed <= {p.value for p in ProviderId}, (
        "provider_status returned an id outside the declared ProviderId vocabulary")


def test_degraded_legal_sources_say_manual_capture_before_a_search():
    """The provider screen must not call MCA/MeitY/MAS 'available' (SRC-02)."""
    settings = Settings(offline_mode=False)
    rows = {row["provider_id"]: row for row in provider_status(settings)}
    for provider in ("mca", "meity", "mas", "sso_legislation"):
        note = str(rows[provider]["note"]).lower()
        assert "blocked" in note or "manual" in note, (provider, rows[provider]["note"])
    assert "consensus" not in rows, "an adapter-less provider must not appear in the list"


def test_provider_screen_lists_exactly_the_registry():
    """The UI is fed by ``/providers``, so that response must be the registry, not a copy."""
    from legalresearch.api.routes.system import providers

    settings = Settings()
    payload = providers(settings=settings)
    rows = provider_status(settings)
    assert [r["id"] for r in payload["providers"]] == [r["id"] for r in rows]
    assert set(payload["enabled"]) == {r["id"] for r in rows if r["enabled"]}


def test_readme_counts_are_pinned_to_the_code():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    steps = wf.workflow_overview()
    stages = {str(step["stage"]) for step in steps}
    assert f"{len(steps)} steps over {len(stages)} stages" in text
    assert f"{len(provider_status(Settings()))} adapters" in text
    assert f"{len(wf.gates_in_workflow())} approval steps" in text

    spec = create_app().openapi()
    operations = 0
    paths: set[str] = set()
    live: set[tuple[str, str]] = set()
    for route, methods in spec["paths"].items():
        if not route.startswith(f"{API_PREFIX}/"):
            continue
        verbs = [m for m in methods if m in {"get", "post", "put", "delete", "patch"}]
        if verbs:
            paths.add(route)
            operations += len(verbs)
            live |= {(m.upper(), route) for m in verbs}
    assert f"{operations} operations over {len(paths)} paths" in text

    # The charter inventory is generated (docs/charter/build_api_operations.py). Compared here as a
    # set, not as a length, because a hand-maintained copy once totalled 304 rows for the wrong
    # reason: it held the out-of-prefix `GET /` and was missing the newest route.
    inventory = json.loads((ROOT / "docs" / "charter" / "api-operations.json")
                           .read_text(encoding="utf-8"))
    filed = {(row["method"], row["path"]) for row in inventory}
    assert filed == live, (
        "docs/charter/api-operations.json no longer matches the live schema; "
        f"missing {sorted(live - filed)[:3]}, extra {sorted(filed - live)[:3]} - "
        "run python docs/charter/build_api_operations.py")

    tabs_source = (ROOT / "frontend" / "src" / "tabs" / "index.ts").read_text(encoding="utf-8")
    slugs = re.findall(r'slug:\s*"([^"]+)"', tabs_source)
    assert slugs and len(slugs) == len(set(slugs))
    assert f"{len(slugs)} project tabs" in text

    assert f"{len(Base.metadata.tables)} declared tables" in text


def test_readme_links_only_to_documents_that_exist():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    for target in re.findall(r"\]\(([^)]+\.md)\)", text):
        if target.startswith(("http://", "https://")):
            continue
        assert (ROOT / target).is_file(), f"README links a missing document: {target}"


def test_courtlistener_stays_off_without_a_token():
    settings = Settings()
    row = next(r for r in provider_status(settings) if r["provider_id"] == "courtlistener")
    assert not row["enabled"], "CourtListener must be disabled until a token is configured"


def test_docs_make_no_indexing_claim_without_a_human_record():
    forbidden = ("ugc approved", "ugc-care certified", "indexed by scopus")
    for path in (ROOT / "README.md", ROOT / "docs" / "USER_GUIDE.md"):
        text = path.read_text(encoding="utf-8").lower()
        for phrase in forbidden:
            assert phrase not in text, f"{path.name} makes an unverified indexing claim: {phrase!r}"


# ============================================================ release acceptance gates (REL-001)

def _gate_record() -> dict:
    return json.loads((ROOT / "config" / "release_gates.json").read_text(encoding="utf-8"))


def _signed_record(decision: str = "PASS") -> dict:
    record = _gate_record()
    for gate in record["gates"]:
        gate["decision"] = decision
        gate["reviewer"] = "Test Reviewer"
        gate["decided_at"] = "2026-12-20"
    return record


def test_release_gate_register_defines_five_gates_with_existing_evidence():
    record = _gate_record()
    assert [gate["id"] for gate in record["gates"]] == list(release_gates.REQUIRED_GATES)
    assert all(gate["mandatory"] is True and gate["owner_role"] for gate in record["gates"])
    assert release_gates.validate_record(record, as_of=date(2026, 12, 20)) == []
    report = release_gates.evaluate_record(record, as_of=date(2026, 12, 20))
    assert report["verdict"] != "ACCEPTED"
    assert "score" not in report
    if any(gate["decision"] == "PENDING" for gate in record["gates"]):
        assert report["verdict"] == "BLOCKED"
        assert set(report["blocking_gates"]) == {
            gate["id"] for gate in record["gates"] if gate["decision"] == "PENDING"
        }


def test_release_gate_checker_blocks_any_failed_or_unreviewed_mandatory_gate():
    base = _signed_record()
    assert release_gates.evaluate_record(base, as_of=date(2026, 12, 20))["verdict"] == "ACCEPTED"

    failed = copy.deepcopy(base)
    failed["gates"][2]["decision"] = "FAIL"
    report = release_gates.evaluate_record(failed, as_of=date(2026, 12, 20))
    assert report["verdict"] == "BLOCKED", "a failed gate must not be averaged away by four passes"
    assert report["blocking_gates"] == ["GATE-QA"]
    assert "score" not in report

    pending = copy.deepcopy(base)
    pending["gates"][0].update(decision="PENDING", reviewer=None, decided_at=None)
    report = release_gates.evaluate_record(pending, as_of=date(2026, 12, 20))
    assert report["verdict"] == "BLOCKED"
    assert report["blocking_gates"] == ["GATE-PRODUCT"]

    unnamed = copy.deepcopy(base)
    unnamed["gates"][3]["reviewer"] = ""
    assert any("named reviewer" in problem for problem in release_gates.validate_record(unnamed, as_of=date(2026, 12, 20)))
    assert release_gates.evaluate_record(unnamed, as_of=date(2026, 12, 20))["verdict"] == "INVALID"

    named_pending = copy.deepcopy(base)
    named_pending["gates"][0].update(decision="PENDING", reviewer="Someone", decided_at=None)
    assert any("PENDING gate must not name a reviewer" in problem for problem in release_gates.validate_record(named_pending, as_of=date(2026, 12, 20)))

    missing = copy.deepcopy(base)
    missing["gates"][0]["evidence"][0]["path"] = "docs/release/does-not-exist.md"
    assert any("does not exist" in problem for problem in release_gates.validate_record(missing, as_of=date(2026, 12, 20)))
    assert release_gates.evaluate_record(missing, as_of=date(2026, 12, 20))["verdict"] == "INVALID"

    traversal = copy.deepcopy(base)
    traversal["gates"][0]["evidence"][0]["path"] = "../outside.txt"
    assert any("inside the repository" in problem for problem in release_gates.validate_record(traversal, as_of=date(2026, 12, 20)))


def test_release_gate_waivers_are_explicit_scoped_time_bounded_and_never_cover_critical():
    base = _signed_record()

    def waivered(**overrides) -> dict:
        record = copy.deepcopy(base)
        record["gates"][0].update(decision="WAIVED", reviewer="Release Manager", decided_at="2026-12-20")
        waiver = {
            "id": "W-001",
            "gate_id": "GATE-PRODUCT",
            "scope": "Only the unsigned installer warning for build 1.3.0",
            "rationale": "Installer signing certificate pending procurement",
            "approved_by": "Release Manager",
            "approved_at": "2026-12-20",
            "expires_on": "2027-01-31",
            "severity": "LOW",
            "affects_critical_safety_or_data_integrity": False,
        }
        waiver.update(overrides)
        record["waivers"] = [waiver]
        return record

    accepted = release_gates.evaluate_record(waivered(), as_of=date(2026, 12, 20))
    assert accepted["verdict"] == "ACCEPTED_WITH_WAIVERS"
    assert accepted["gates"][0]["effective"] == "WAIVED"
    assert accepted["gates"][0]["waiver_ids"] == ["W-001"]
    assert accepted["waivers"] == [
        {
            "id": "W-001",
            "gate_id": "GATE-PRODUCT",
            "scope": "Only the unsigned installer warning for build 1.3.0",
            "approved_by": "Release Manager",
            "expires_on": "2027-01-31",
            "severity": "LOW",
        }
    ]

    expired = waivered(expires_on="2026-12-19")
    problems = release_gates.validate_record(expired, as_of=date(2026, 12, 20))
    assert any("expired" in problem for problem in problems)
    assert release_gates.evaluate_record(expired, as_of=date(2026, 12, 20))["verdict"] == "INVALID"

    critical_scope = waivered(affects_critical_safety_or_data_integrity=True)
    problems = release_gates.validate_record(critical_scope, as_of=date(2026, 12, 20))
    assert any("cannot be waived" in problem for problem in problems)
    assert release_gates.evaluate_record(critical_scope, as_of=date(2026, 12, 20))["verdict"] == "INVALID"

    critical_severity = waivered(severity="CRITICAL")
    problems = release_gates.validate_record(critical_severity, as_of=date(2026, 12, 20))
    assert any("CRITICAL cannot be waived" in problem for problem in problems)
    assert release_gates.evaluate_record(critical_severity, as_of=date(2026, 12, 20))["verdict"] == "INVALID"

    unscoped = waivered(scope="")
    assert any("scope must be a non-empty string" in problem for problem in release_gates.validate_record(unscoped, as_of=date(2026, 12, 20)))

    no_waiver = waivered()
    no_waiver["waivers"] = []
    assert any("requires a matching waiver" in problem for problem in release_gates.validate_record(no_waiver, as_of=date(2026, 12, 20)))

    unlinked = waivered()
    unlinked["gates"][0].update(decision="PASS")
    assert any("not WAIVED" in problem for problem in release_gates.validate_record(unlinked, as_of=date(2026, 12, 20)))
