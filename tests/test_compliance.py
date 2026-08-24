"""The compliance layer: schema, validator, documents, surface, variants.

The point of this suite is narrow and worth stating: it is the mechanism that
stops documentation from drifting away from the code it describes. Every claim
in ``policy/policy.json`` cites a file and often a symbol; these tests resolve
those citations against the working tree. A document that becomes false fails
here rather than sitting wrong for months.

That failure mode is not hypothetical in this package — ``CLAUDE.md`` has been
confidently wrong about countable things repeatedly ("five renderers" for six,
"278 tests" for 493, "493" for 715). Prose cannot check itself.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from xobpm.compliance import (
    SCHEMA_VERSION,
    Acknowledgement,
    Claim,
    Lane,
    Policy,
    PolicyError,
    Posture,
    load_and_validate,
    validate_policy,
)
from xobpm.governance import ClassificationVerdict, ReversibilityLevel
from xobpm.measure import EXIT_CLEAN, EXIT_UNMEASURED
from xobpm.verify_render import VARIANTS, RenderError, render, render_all

PKG_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def policy() -> Policy:
    return Policy.load(PKG_ROOT / "policy" / "policy.json")


# ---------------------------------------------------------------------------
# The real policy resolves
# ---------------------------------------------------------------------------


def test_the_shipped_policy_loads(policy: Policy) -> None:
    assert policy.schema_version == SCHEMA_VERSION
    assert policy.package == "xobpm"
    assert policy.license_id == "MIT"
    assert policy.requirements


def test_every_claim_in_the_shipped_policy_resolves(policy: Policy) -> None:
    """The anti-drift guard. If this fails, a document has gone stale.

    Fix the document or fix the code — but do not relax this test, because
    relaxing it is exactly how the drift it catches gets in.
    """
    record = validate_policy(policy, PKG_ROOT)
    assert record.values["claims_failed"] == 0, (
        "policy claims no longer resolve against the tree: "
        f"{json.dumps(record.items, indent=2)}"
    )


def test_every_governance_document_exists(policy: Policy) -> None:
    missing = [d.path for d in policy.documents if not (PKG_ROOT / d.path).is_file()]
    assert not missing, f"policy names documents that are not on disk: {missing}"


def test_licence_matches_the_package_metadata(policy: Policy) -> None:
    """The policy's licence claim and pyproject must not disagree."""
    pyproject = (PKG_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert f'text = "{policy.license_id}"' in pyproject


def test_absent_posture_is_reported_unmeasured_not_failed(policy: Policy) -> None:
    """A recorded gap is honest, not broken.

    R-HOOK-01 exists precisely because the hooks are *not* registered here.
    Reporting it as a failure would push toward deleting the requirement to get
    a green run, which would delete the only record of the gap.
    """
    record = validate_policy(policy, PKG_ROOT)
    absent = [r for r in policy.requirements if r.posture is Posture.ABSENT]
    assert absent, "expected at least one deliberately-recorded gap"
    for req in absent:
        assert any(req.id in u for u in record.unmeasured)
        assert not any(f["requirement"] == req.id for f in record.items)


# ---------------------------------------------------------------------------
# The schema refuses malformed input
# ---------------------------------------------------------------------------


def test_unknown_schema_version_is_refused() -> None:
    """Refuse, don't guess — the package invariant applied to its own policy."""
    with pytest.raises(PolicyError, match="unsupported schema_version"):
        Policy.from_dict({"schema_version": "xobpm.policy.v99", "package": "x",
                          "license_id": "MIT"})


def test_missing_required_field_is_named(policy: Policy) -> None:
    with pytest.raises(PolicyError, match="license_id"):
        Policy.from_dict({"schema_version": SCHEMA_VERSION, "package": "x"})


def test_duplicate_requirement_id_is_refused() -> None:
    req = {
        "id": "R-1", "statement": "s", "posture": "enforced", "lane": "A",
        "verdict_on_violation": "DENY_UNSAFE",
        "reversibility": "IRREVERSIBLE_DENIED", "claims": [],
    }
    with pytest.raises(PolicyError, match="duplicate requirement id"):
        Policy.from_dict({"schema_version": SCHEMA_VERSION, "package": "x",
                          "license_id": "MIT", "requirements": [req, dict(req)]})


def test_unknown_enum_value_is_refused() -> None:
    with pytest.raises(PolicyError, match="unknown enum value"):
        Policy.from_dict({
            "schema_version": SCHEMA_VERSION, "package": "x", "license_id": "MIT",
            "requirements": [{"id": "R-1", "statement": "s",
                              "posture": "vibes", "lane": "A"}],
        })


def test_malformed_symbol_citation_is_refused() -> None:
    with pytest.raises(PolicyError, match="module:symbol"):
        Claim.from_dict({"text": "t", "file": "f.py", "symbol": "not_a_citation"})


def test_invalid_regex_in_a_claim_is_refused() -> None:
    with pytest.raises(PolicyError, match="not a valid regex"):
        Claim.from_dict({"text": "t", "file": "f.py", "pattern": "([unclosed"})


def test_acknowledgement_cannot_require_an_unknown_requirement() -> None:
    with pytest.raises(PolicyError, match="unknown requirement id"):
        Policy.from_dict({
            "schema_version": SCHEMA_VERSION, "package": "x", "license_id": "MIT",
            "requirements": [],
            "acknowledgement": {"required_ids": ["R-NOPE"]},
        })


def test_a_missing_policy_file_reports_the_path(tmp_path: Path) -> None:
    with pytest.raises(PolicyError, match="no policy document at"):
        Policy.load(tmp_path / "absent.json")


def test_malformed_json_is_reported_not_raised_raw(tmp_path: Path) -> None:
    bad = tmp_path / "policy.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(PolicyError, match="not valid JSON"):
        Policy.load(bad)


# ---------------------------------------------------------------------------
# The validator actually detects drift
# ---------------------------------------------------------------------------


def _one_claim_policy(**claim: str) -> Policy:
    return Policy.from_dict({
        "schema_version": SCHEMA_VERSION, "package": "t", "license_id": "MIT",
        "requirements": [{
            "id": "R-1", "statement": "s", "posture": "enforced", "lane": "A",
            "verdict_on_violation": "DENY_UNSAFE",
            "reversibility": "IRREVERSIBLE_DENIED",
            "claims": [{"text": "c", **claim}],
        }],
    })


def test_a_claim_citing_a_missing_file_fails(tmp_path: Path) -> None:
    rec = validate_policy(_one_claim_policy(file="nope.py"), tmp_path)
    assert rec.values["claims_failed"] == 1
    assert "file not found" in rec.items[0]["reason"]


def test_a_claim_citing_an_undefined_symbol_fails(tmp_path: Path) -> None:
    (tmp_path / "mod.py").write_text("def other(): ...\n", encoding="utf-8")
    rec = validate_policy(
        _one_claim_policy(file="mod.py", symbol="mod:missing"), tmp_path
    )
    assert rec.values["claims_failed"] == 1
    assert "not defined" in rec.items[0]["reason"]


def test_a_claim_whose_pattern_is_absent_fails(tmp_path: Path) -> None:
    (tmp_path / "f.py").write_text("nothing here\n", encoding="utf-8")
    rec = validate_policy(
        _one_claim_policy(file="f.py", pattern="^expected$"), tmp_path
    )
    assert rec.values["claims_failed"] == 1
    assert "pattern not found" in rec.items[0]["reason"]


def test_a_fully_resolving_claim_passes(tmp_path: Path) -> None:
    (tmp_path / "mod.py").write_text("def target(): ...\n", encoding="utf-8")
    rec = validate_policy(
        _one_claim_policy(file="mod.py", symbol="mod:target", pattern="def target"),
        tmp_path,
    )
    assert rec.values["claims_failed"] == 0
    assert rec.exit_code == EXIT_CLEAN


def test_symbol_check_reads_rather_than_imports(tmp_path: Path) -> None:
    """Checking a document must not execute the code it cites.

    A module that raises at import time is still checkable, because the
    validator reads the source for a def/class statement. Importing to verify a
    citation would give a policy file the authority to run arbitrary code.
    """
    (tmp_path / "boom.py").write_text(
        "raise RuntimeError('module-level side effect')\n\ndef target(): ...\n",
        encoding="utf-8",
    )
    rec = validate_policy(
        _one_claim_policy(file="boom.py", symbol="boom:target"), tmp_path
    )
    assert rec.values["claims_failed"] == 0


# ---------------------------------------------------------------------------
# The acknowledgement gate cannot satisfy itself
# ---------------------------------------------------------------------------


def test_shipped_acknowledgement_is_unsigned(policy: Policy) -> None:
    assert not policy.acknowledgement.is_satisfied()
    assert policy.acknowledgement.outstanding


def test_an_unsigned_acknowledgement_is_never_satisfied() -> None:
    ack = Acknowledgement(required_ids=("R-1",), acknowledged_ids=("R-1",))
    assert not ack.is_satisfied(), "acknowledging without signing must not satisfy"


def test_signing_without_acknowledging_everything_is_not_satisfied() -> None:
    ack = Acknowledgement(
        required_ids=("R-1", "R-2"), signed_by="operator", acknowledged_ids=("R-1",)
    )
    assert not ack.is_satisfied()
    assert ack.outstanding == ("R-2",)


def test_a_fully_signed_acknowledgement_is_satisfied() -> None:
    ack = Acknowledgement(
        required_ids=("R-1",), signed_by="operator", acknowledged_ids=("R-1",)
    )
    assert ack.is_satisfied()


def test_no_module_function_signs_an_acknowledgement() -> None:
    """Nothing in the compliance module may produce a signature.

    Asserted structurally rather than by behaviour: a future helper that sets
    signed_by would defeat the gate, and this test is what notices.
    """
    src = (PKG_ROOT / "xobpm" / "compliance.py").read_text(encoding="utf-8")
    assert "signed_by=" not in src.replace("signed_by=str(raw.get", ""), (
        "compliance.py appears to construct a signature; the gate must be "
        "satisfiable only out of band"
    )


# ---------------------------------------------------------------------------
# Vocabulary is shared, not duplicated
# ---------------------------------------------------------------------------


def test_policy_reuses_the_governance_vocabulary(policy: Policy) -> None:
    """Two vocabularies for one concept is how a codebase gets two `spatial`s."""
    for req in policy.requirements:
        assert isinstance(req.verdict_on_violation, ClassificationVerdict)
        assert isinstance(req.reversibility, ReversibilityLevel)
        assert isinstance(req.lane, Lane)
        assert isinstance(req.posture, Posture)


# ---------------------------------------------------------------------------
# Variants — three renderings of one record
# ---------------------------------------------------------------------------


def test_all_three_variants_render(policy: Policy) -> None:
    record = validate_policy(policy, PKG_ROOT)
    reports = render_all(policy, record)
    assert [r.dimension for r in reports] == [1, 2, 3]
    for r in reports:
        assert r.body.strip(), f"{r.variant} rendered empty"
        assert r.best_for, "a variant must say what it is good for"


def test_variants_share_one_record_so_they_cannot_disagree(policy: Policy) -> None:
    """Three views of one measurement, not three measurements.

    If each variant ran its own check they could silently diverge, and the
    operator comparing them would have no way to tell which was stale.
    """
    record = validate_policy(policy, PKG_ROOT)
    reports = render_all(policy, record)
    for req in policy.requirements:
        assert req.id in reports[1].body
        assert req.id in reports[2].body


def test_length_variant_reports_the_counts(policy: Policy) -> None:
    record = validate_policy(policy, PKG_ROOT)
    body = render(policy, record, "length").body
    assert str(record.values["claims_checked"]) in body
    assert str(len(policy.requirements)) in body


def test_range_variant_keys_every_column(policy: Policy) -> None:
    """A matrix whose columns are unlabelled is decoration, not information."""
    record = validate_policy(policy, PKG_ROOT)
    body = render(policy, record, "range").body
    cited = {c.file for r in policy.requirements for c in r.claims}
    for f in cited:
        assert f in body, f"column {f} is not keyed in the legend"


def test_depth_variant_shows_the_hop_chain(policy: Policy) -> None:
    record = validate_policy(policy, PKG_ROOT)
    body = render(policy, record, "depth").body
    assert "hop 1" in body
    for req in policy.requirements:
        if req.posture is not Posture.ABSENT and req.claims:
            assert req.claims[0].file in body


def test_depth_variant_explains_a_recorded_gap(policy: Policy) -> None:
    record = validate_policy(policy, PKG_ROOT)
    body = render(policy, record, "depth").body
    absent = [r for r in policy.requirements if r.posture is Posture.ABSENT]
    for req in absent:
        assert req.id in body
        assert "gap" in body


def test_unknown_variant_is_refused(policy: Policy) -> None:
    record = validate_policy(policy, PKG_ROOT)
    with pytest.raises(RenderError, match="unknown variant"):
        render(policy, record, "sideways")


def test_variant_names_are_the_dimension_names() -> None:
    assert VARIANTS == ("length", "range", "depth")


# ---------------------------------------------------------------------------
# End to end
# ---------------------------------------------------------------------------


def test_load_and_validate_round_trip() -> None:
    policy, record = load_and_validate(PKG_ROOT)
    assert record.values["claims_failed"] == 0
    # Exit 3 because of the deliberately-recorded gap, not because of a failure.
    assert record.exit_code == EXIT_UNMEASURED
    assert record.unmeasured


def test_policy_survives_a_json_round_trip(policy: Policy) -> None:
    assert Policy.from_dict(json.loads(policy.to_json())).to_dict() == policy.to_dict()
