"""Custom callables as pedals — the ``fx()`` executable surface.

:class:`~xobpm.binding.PythonBinding` and :func:`xobpm.run._run_python` have
always been able to describe and perform a call. What was missing was a way to
*build* such a pedal, so nothing in the package constructed one and the path was
unreachable. This module is that constructor, and nothing more.

It deliberately adds no new binding kind. A registered callable is an ordinary
:class:`~xobpm.pedal.Pedal` over the existing ``python`` binding, with ordinary
:class:`~xobpm.knob.Knob` parameters, resolved by the ordinary board machinery.

Two properties are load-bearing:

**A target must round-trip.** :func:`dotted_target` refuses any callable that
cannot be recovered by importing its module and reading its name back — lambdas,
closures, methods, functools wrappers. A plan that names a callable it cannot
resolve is a plan that lies, and the whole point of rendering a call descriptor
instead of performing the call is that the plan stays inspectable.

**Registration fails closed.** ``mutates`` has no default here. Omit it and the
pedal inherits :attr:`PythonBinding.default_mutates`, which is ``True``, so the
frame defers. Declaring a callable read-only is a deliberate act by whoever knows
what it does — xobpm never infers it from a signature or a name.
"""

from __future__ import annotations

import importlib
import sys
from typing import Any

from .binding import BindingError, PythonBinding
from .knob import Knob
from .pedal import Pedal, Rack

FX_SOURCE = "fx"


class FxError(ValueError):
    """A callable could not be resolved, or a pedal could not be built from it."""


def dotted_target(func: Any) -> str:
    """Return ``"module:name"`` for ``func``, or raise if it cannot round-trip.

    The check is not cosmetic. :func:`xobpm.run._run_python` resolves a call by
    importing the module and reading the attribute back, so a target that does
    not survive that trip would render a descriptor which fails only at
    execution time — long after the plan was reviewed.

    Raises:
        FxError: the callable is not a module-level function, its module is not
            importable, or the name does not resolve back to the same object.
    """
    if not callable(func):
        raise FxError(f"{func!r} is not callable")

    module_name = getattr(func, "__module__", "")
    qualname = getattr(func, "__qualname__", "")
    if not module_name or not qualname:
        raise FxError(f"{func!r} carries no __module__/__qualname__ to address it by")

    if "." in qualname:
        # Covers methods (Class.method), nested functions and lambdas, whose
        # qualname carries "<locals>". None of these are importable by name.
        raise FxError(
            f"{qualname!r} is not module-level, so it cannot be addressed as "
            f"'module:callable'. Bind a module-level function instead."
        )

    module = sys.modules.get(module_name)
    if module is None:
        try:
            module = importlib.import_module(module_name)
        except ImportError as exc:
            raise FxError(f"cannot import {module_name!r} to address {qualname!r}: {exc}") from exc

    resolved = getattr(module, qualname, None)
    if resolved is not func:
        raise FxError(
            f"{module_name}:{qualname} does not resolve back to the same object "
            f"(got {resolved!r}); the target would not survive a plan round-trip"
        )

    return f"{module_name}:{qualname}"


def fx_pedal(
    name: str,
    target: Any,
    *,
    knobs: tuple[Knob, ...] | list[Knob] = (),
    doc: str = "",
    mutates: bool | None = None,
) -> Pedal:
    """Build a pedal that calls ``target``.

    Args:
        name: Pedal name, addressed by the chain DSL.
        target: Either a ``"module:callable"`` string or a module-level callable,
            which is verified with :func:`dotted_target`.
        knobs: The callable's parameters, as knobs. Knob *order* is load-bearing —
            it defines positional mapping, exactly as it does for every other
            pedal. Knob names must match the callable's keyword parameters,
            because :func:`xobpm.run._run_python` calls ``func(**kwargs)``.
        doc: One-line description for ``describe``.
        mutates: Whether calling this changes state. Omitted means "not provably
            no", which resolves to ``True`` and defers the frame.

    Raises:
        FxError: the target cannot be addressed.
    """
    resolved = target if isinstance(target, str) else dotted_target(target)
    try:
        binding = PythonBinding(target=resolved, mutates=mutates)
    except BindingError as exc:
        raise FxError(str(exc)) from exc

    return Pedal(
        name=name,
        knobs=tuple(knobs),
        binding=binding,
        doc=doc,
        mutates=mutates,
        source=FX_SOURCE,
    )


def executable_report(rack: Rack) -> list[dict[str, Any]]:
    """Which pedals in ``rack`` would actually run, and why the rest would not.

    This is the executable list made explicit. It answers the question the
    mutation gate otherwise only answers at run time, and it answers it without
    running anything.

    Note that a pedal being executable is necessary but not sufficient: frames
    defer as a unit, so one mutating pedal anywhere in a chain defers every
    action in that frame. See :func:`xobpm.run.classify`.
    """
    report: list[dict[str, Any]] = []
    for pedal in sorted(rack.pedals.values(), key=lambda p: p.name):
        if pedal.binding is None:
            executable, reason = False, "unbound"
        elif pedal.binding.kind == "json":
            executable, reason = False, "json bindings are emitted, never applied"
        elif pedal.effective_mutates:
            reason = (
                "declared mutating"
                if pedal.mutates is True
                else "mutates by default — no explicit read-only verdict"
            )
            executable = False
        else:
            executable, reason = True, ""

        entry: dict[str, Any] = {
            "pedal": pedal.name,
            "kind": pedal.binding.kind if pedal.binding else "unbound",
            "source": pedal.source,
            "executable": executable,
            "knobs": list(pedal.knob_names),
        }
        if reason:
            entry["reason"] = reason
        report.append(entry)
    return report
