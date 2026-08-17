"""Shared fixtures.

The two catalog fixtures are real output captured from the live binaries, so the
harvest tests exercise the actual wire shape without needing anything built.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from xobpm.binding import ArgvBinding, EnvBinding, PhraseBinding
from xobpm.knob import Knob
from xobpm.pedal import Pedal, Rack

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def control_payload() -> dict:
    """Real `galvastron control-json` output."""
    return json.loads((FIXTURES / "galvastron-control.json").read_text(encoding="utf-8"))


@pytest.fixture
def registry_entries() -> list[dict]:
    """Real mangrove PHASE_REGISTRY dump."""
    return json.loads((FIXTURES / "mangrove-registry.json").read_text(encoding="utf-8"))


@pytest.fixture
def rack() -> Rack:
    """A small hand-built rack covering every binding kind."""
    r = Rack()
    r.add(
        Pedal(
            name="eq",
            knobs=(
                Knob(name="master", kind="int", lo=0, hi=127, default=127),
                Knob(name="threshold", kind="int", lo=0, hi=127, default=64),
            ),
            binding=EnvBinding(keys={"master": "EQ_MASTER", "threshold": "EQ_THRESHOLD"}),
            mutates=False,
        )
    )
    r.add(
        Pedal(
            name="scale",
            knobs=(Knob(name="factor", kind="float"),),
            binding=PhraseBinding(template="scale:{factor}", dialect="mangrove.phase"),
            mutates=False,
        )
    )
    r.add(
        Pedal(
            name="probe",
            knobs=(Knob(name="name", kind="str", default="registry"),),
            binding=ArgvBinding(argv=("bin/tron-health", "--probe", "{name}"), mutates=False),
            mutates=False,
        )
    )
    r.add(
        Pedal(
            name="germinate",
            knobs=(),
            binding=ArgvBinding(argv=("bin/tron-root", "germinate"), mutates=True),
            mutates=True,
        )
    )
    return r


def pytest_pyfunc_call(pyfuncitem: pytest.Function) -> bool | None:
    """Executes asyncio coroutine test functions via stdlib asyncio.run."""
    import asyncio
    import inspect

    test_fn = pyfuncitem.obj
    if inspect.iscoroutinefunction(test_fn):
        kwargs = {
            arg: pyfuncitem.funcargs[arg]
            for arg in pyfuncitem._fixtureinfo.argnames
            if arg in pyfuncitem.funcargs
        }
        asyncio.run(test_fn(**kwargs))
        return True
    return None
