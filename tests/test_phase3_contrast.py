"""Phase 3 flipped — resolver/guardrails/automation/spatial 92%→95%+ (3 of 2-1-5-3-7)."""

from __future__ import annotations

import pytest

from xobpm.automation import AutomationController, build_automation_rack
from xobpm.guardrails import (
    ApiGuardrailConfig,
    validate_command_safety,
    validate_host,
    validate_metric_records,
)
from xobpm.resolver import IntentResolver
from xobpm.spatial import build_grid, scan_parallel, validate_grid
from xobpm.synthesis import Candidate, Feature


def test_automation_controller_branches():
    from xobpm.callables import FxError
    from xobpm.pedal import PedalError

    ctrl = AutomationController()
    # 297-299 FxError on bad target + duplicate
    with pytest.raises(FxError):
        ctrl.register("bad", "not_a_module", knobs=())  # missing colon
    ctrl.register("myfn", "xobpm.automation:build_automation_rack", knobs=())
    with pytest.raises(PedalError):
        ctrl.register("myfn", "xobpm.automation:build_automation_rack", knobs=())
    # 312-319 plan_call non-python + executable
    with pytest.raises(FxError):
        ctrl.plan_call("spatial", x=1)
    assert ctrl.executable()
    # thermal washout + sub_beat with edge steps covers 325-330+
    assert len(ctrl.generate_thermal_washout_board(steps=2)) == 2
    assert len(ctrl.generate_sub_beat_transition(total_bars=1, steps_per_bar=4)) == 4
    # to_dict 234
    from xobpm.automation import AutomationFrame

    assert "reverb_wet" in AutomationFrame(0, 1, 1, 0.5, 1, 0.1, 0.1, 20, 20000, 0.5).to_dict()


def test_guardrails_missing_branches():
    # 39 to_dict
    from xobpm.guardrails import GuardrailViolationError

    assert GuardrailViolationError("m", guardrail="x").to_dict()["guardrail"] == "x"
    # 84-87 bracket host
    from xobpm.guardrails import GuardrailViolationError

    validate_host("[::1]:8080")
    validate_host("[::1]")
    with pytest.raises(GuardrailViolationError):
        validate_host("evil.com")
    # 204 non-list records
    with pytest.raises(GuardrailViolationError):
        validate_metric_records("notalist")  # type: ignore[arg-type]
    # validate_command_safety branches
    validate_command_safety("echo hi")
    with pytest.raises(GuardrailViolationError):
        validate_command_safety("export FOO=.local/env")
    with pytest.raises(GuardrailViolationError):
        validate_command_safety("VAR=val cmd")
    with pytest.raises(GuardrailViolationError):
        validate_command_safety("echo > out")
    with pytest.raises(GuardrailViolationError):
        validate_command_safety("ls *")
    # config variants
    c = ApiGuardrailConfig(allow_local_exports=True, allow_variable_prefixing=True, allow_shell_redirection=True, allow_shell_wildcards=True)
    validate_command_safety("VAR=val cmd", c)


def test_resolver_unit_and_descriptor_gating():
    from xobpm.resolver import ResolverError

    rack = build_automation_rack()
    r = IntentResolver(rack=rack)
    # 446 unit stripping Hz
    plan = r.resolve("cutoff 120Hz")
    assert plan.chain_dsl
    # 275 empty prompt error
    with pytest.raises(ResolverError):
        r.resolve("   ")
    # descriptor gating with explicit pedals (373-379)
    plan2 = r.resolve("@reverb warm")
    assert "reverb_shimmer" in plan2.target_pedals
    # clamp vs refuse (538-544) — wet_dry over 1.0 should refuse via ResolverError
    with pytest.raises(ResolverError):
        r.resolve("wet_dry=2.0")


def test_spatial_missing_branches():
    # 61 empty, 83 single, 201 validate, 294 truncation, 320 timeout
    assert build_grid([]).rows == 0
    # single candidate grid
    c = Candidate(pedal_name="p", board_name="b", features=(Feature(name="s", value=1.0, source="x"),), raw_score=1.0, rank=0)
    g = build_grid([c], cols=2)
    assert g.rows == 1
    assert len(validate_grid(g, min_confidence=0.0)) == 1
    # truncation 294
    many = [Candidate(pedal_name=f"p{i}", board_name="b", features=(Feature(name="s", value=float(i), source="x"),), raw_score=float(i), rank=i) for i in range(2100)]
    gc = scan_parallel(many, timeout_ms=1)
    assert gc.total_candidates == 2000
    # timeout path 320-326
    gc2 = scan_parallel([c, c], timeout_ms=0.01)
    assert gc2.total_candidates == 2
