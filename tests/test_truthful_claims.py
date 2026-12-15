"""Claims on the surface must be claims the registry can back (TRUST-01).

The provider list is the platform's own statement of what it can reach. A name in that list
that has no adapter is an advertisement, not a capability; an indexing claim in the docs is a
promise no code can verify. Both are checked here rather than left to review.
"""
from __future__ import annotations

from pathlib import Path

from legalresearch.config import Settings
from legalresearch.domain.enums import ProviderId
from legalresearch.orchestration import workflow as wf
from legalresearch.providers.registry import provider_status

ROOT = Path(__file__).resolve().parents[1]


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
