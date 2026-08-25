"""Policy as data: the declarative half of governance.

``governance.py`` implements policy as *behaviour* — ``PatternClassifier``
decides verdicts, ``GovernanceLedger`` records them, ``RollbackToken`` carries
the undo. What it has never had is a *declarative* form: a machine-readable
statement of the rules that behaviour is supposed to enforce, checkable against
the repository it describes.

That gap is the narrowest point in the stack. A rule that exists only as code is
a rule no one can review without reading Python, and a document that exists only
as prose is a rule nothing can verify. This module is the join: one schema
covering rules, terms, requirements, privacy and security posture, plus a
validator that refuses a policy which cites a file, symbol, or document that is
not there.

Three properties, each chosen against a specific failure:

* **Every claim carries a citation.** A :class:`Claim` names a file and, where
  it is about behaviour, a symbol. :func:`validate_policy` resolves each one
  against the working tree. A policy that asserts something unverifiable is a
  broken policy, not a stylistic preference — this is the mechanism that stops
  documentation drifting away from the code the way ``CLAUDE.md`` repeatedly has.
* **Acknowledgement is never implicit.** :class:`Acknowledgement` starts
  unsigned, and nothing in this module signs one. An operator does, out of band.
  A flow that could auto-satisfy its own gate is not a gate.
* **Unverifiable is reported, never assumed.** Findings use the same
  ``unmeasured``-with-a-reason discipline as :mod:`xobpm.measure`, so a policy
  that cannot be fully checked says which part and why.

The vocabulary deliberately reuses :class:`~xobpm.governance.ClassificationVerdict`
and :class:`~xobpm.governance.ReversibilityLevel` rather than inventing parallel
terms. Two vocabularies for one concept is how a codebase ends up with two
things called ``spatial``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from .governance import ClassificationVerdict, ReversibilityLevel
from .measure import Record

#: Bumped when the wire shape changes in a way a consumer must notice. The
#: validator refuses a document whose version it does not recognise rather than
#: guessing at an unfamiliar shape.
SCHEMA_VERSION: Final[str] = "xobpm.policy.v1"

#: Where a policy document lives by default, relative to the package root.
DEFAULT_POLICY_PATH: Final[str] = "policy/policy.json"

# A symbol citation is `module:symbol` — the same spelling PythonBinding uses
# for its callables, so an operator reading either sees one convention.
_SYMBOL_RE: Final[re.Pattern[str]] = re.compile(r"^([A-Za-z_][\w.]*):([A-Za-z_]\w*)$")


class PolicyError(ValueError):
    """A policy document could not be loaded or is structurally invalid.

    Listed in ``cli._USER_ERRORS`` so it surfaces as a clean message rather than
    a traceback.
    """


class Lane(StrEnum):
    """Authorisation lanes. Mirrors the model recorded in ``docs/TASKS.md``.

    A lane is a fact about *authorisation*, not about difficulty. Lane B work
    can be harder than lane C work; what separates them is who may approve it.
    """

    READ_ONLY = "A"
    LOCAL_EDIT = "B"
    GIT_WRITE = "C"
    OUTSIDE_PACKAGE = "D"


class Posture(StrEnum):
    """What a requirement's current state is, as measured — not as intended."""

    ENFORCED = "enforced"          # a mechanism blocks the violation
    ASSERTED = "asserted"          # a test pins it, but nothing blocks at runtime
    DOCUMENTED = "documented"      # written down only
    ABSENT = "absent"              # named here precisely because it is missing


@dataclass(frozen=True, slots=True)
class Claim:
    """One verifiable statement, with the evidence that backs it.

    ``file`` is required. ``symbol`` is optional because some claims are about a
    file's existence rather than its contents (a LICENSE either is or is not
    there). ``pattern`` is a regex that must be found in the file, used where the
    claim is about specific text rather than a definition.
    """

    text: str
    file: str
    symbol: str = ""
    pattern: str = ""

    def to_dict(self) -> dict[str, str]:
        out = {"text": self.text, "file": self.file}
        if self.symbol:
            out["symbol"] = self.symbol
        if self.pattern:
            out["pattern"] = self.pattern
        return out

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Claim:
        missing = [k for k in ("text", "file") if not raw.get(k)]
        if missing:
            raise PolicyError(f"claim is missing required field(s): {', '.join(missing)}")
        symbol = str(raw.get("symbol", ""))
        if symbol and not _SYMBOL_RE.match(symbol):
            raise PolicyError(
                f"claim symbol {symbol!r} is not in `module:symbol` form "
                "(e.g. 'xobpm.run:run_frames')"
            )
        pattern = str(raw.get("pattern", ""))
        if pattern:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise PolicyError(f"claim pattern {pattern!r} is not a valid regex: {exc}") from exc
        return cls(
            text=str(raw["text"]),
            file=str(raw["file"]),
            symbol=symbol,
            pattern=pattern,
        )


@dataclass(frozen=True, slots=True)
class Requirement:
    """One rule the package holds itself to."""

    id: str
    statement: str
    posture: Posture
    lane: Lane
    verdict_on_violation: ClassificationVerdict
    reversibility: ReversibilityLevel
    claims: tuple[Claim, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "statement": self.statement,
            "posture": self.posture.value,
            "lane": self.lane.value,
            "verdict_on_violation": self.verdict_on_violation.value,
            "reversibility": self.reversibility.value,
            "claims": [c.to_dict() for c in self.claims],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Requirement:
        for key in ("id", "statement", "posture", "lane"):
            if not raw.get(key):
                raise PolicyError(f"requirement is missing required field {key!r}")
        rid = str(raw["id"])
        try:
            posture = Posture(raw["posture"])
            lane = Lane(raw["lane"])
            verdict = ClassificationVerdict(
                raw.get("verdict_on_violation", ClassificationVerdict.DENY_UNSAFE)
            )
            reversibility = ReversibilityLevel(
                raw.get("reversibility", ReversibilityLevel.IRREVERSIBLE_CONFIRM_ONLY)
            )
        except ValueError as exc:
            raise PolicyError(f"requirement {rid!r} has an unknown enum value: {exc}") from exc
        return cls(
            id=rid,
            statement=str(raw["statement"]),
            posture=posture,
            lane=lane,
            verdict_on_violation=verdict,
            reversibility=reversibility,
            claims=tuple(Claim.from_dict(c) for c in raw.get("claims", [])),
        )


@dataclass(frozen=True, slots=True)
class Document:
    """A governance document the policy expects to exist on disk."""

    id: str
    title: str
    path: str
    audience: str = "operator"
    contribution_ready: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "path": self.path,
            "audience": self.audience,
            "contribution_ready": self.contribution_ready,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Document:
        for key in ("id", "title", "path"):
            if not raw.get(key):
                raise PolicyError(f"document is missing required field {key!r}")
        return cls(
            id=str(raw["id"]),
            title=str(raw["title"]),
            path=str(raw["path"]),
            audience=str(raw.get("audience", "operator")),
            contribution_ready=bool(raw.get("contribution_ready", False)),
        )


@dataclass(frozen=True, slots=True)
class Acknowledgement:
    """An operator's acknowledgement of the requirements, or the absence of one.

    Nothing in this module produces a signed acknowledgement. ``signed_by`` is
    populated out of band by whoever actually read the terms. A gate that can
    satisfy itself is not a gate, so :meth:`is_satisfied` exists to be *asked*,
    never to be talked into a yes.
    """

    required_ids: tuple[str, ...]
    signed_by: str = ""
    signed_at: str = ""
    acknowledged_ids: tuple[str, ...] = ()

    @property
    def outstanding(self) -> tuple[str, ...]:
        return tuple(r for r in self.required_ids if r not in self.acknowledged_ids)

    def is_satisfied(self) -> bool:
        return bool(self.signed_by) and not self.outstanding

    def to_dict(self) -> dict[str, Any]:
        return {
            "required_ids": list(self.required_ids),
            "acknowledged_ids": list(self.acknowledged_ids),
            "signed_by": self.signed_by,
            "signed_at": self.signed_at,
            "satisfied": self.is_satisfied(),
            "outstanding": list(self.outstanding),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Acknowledgement:
        return cls(
            required_ids=tuple(str(x) for x in raw.get("required_ids", [])),
            signed_by=str(raw.get("signed_by", "")),
            signed_at=str(raw.get("signed_at", "")),
            acknowledged_ids=tuple(str(x) for x in raw.get("acknowledged_ids", [])),
        )


@dataclass(slots=True)
class Policy:
    """A whole policy document, loaded and structurally valid.

    Structural validity is not the same as truth: :meth:`Policy.load` guarantees
    the shape, and :func:`validate_policy` checks the claims against the tree.
    Keeping them separate means a malformed file and a drifted file produce
    different, actionable errors.
    """

    schema_version: str
    package: str
    license_id: str
    requirements: tuple[Requirement, ...] = ()
    documents: tuple[Document, ...] = ()
    acknowledgement: Acknowledgement = field(
        default_factory=lambda: Acknowledgement(required_ids=())
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "package": self.package,
            "license_id": self.license_id,
            "requirements": [r.to_dict() for r in self.requirements],
            "documents": [d.to_dict() for d in self.documents],
            "acknowledgement": self.acknowledgement.to_dict(),
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, sort_keys=False)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Policy:
        version = str(raw.get("schema_version", ""))
        if version != SCHEMA_VERSION:
            raise PolicyError(
                f"unsupported schema_version {version!r}; this build reads "
                f"{SCHEMA_VERSION!r}. Refusing to guess at an unfamiliar shape."
            )
        for key in ("package", "license_id"):
            if not raw.get(key):
                raise PolicyError(f"policy is missing required field {key!r}")

        requirements = tuple(Requirement.from_dict(r) for r in raw.get("requirements", []))
        seen: set[str] = set()
        for req in requirements:
            if req.id in seen:
                raise PolicyError(f"duplicate requirement id {req.id!r}")
            seen.add(req.id)

        documents = tuple(Document.from_dict(d) for d in raw.get("documents", []))
        doc_ids: set[str] = set()
        for doc in documents:
            if doc.id in doc_ids:
                raise PolicyError(f"duplicate document id {doc.id!r}")
            doc_ids.add(doc.id)

        ack = Acknowledgement.from_dict(raw.get("acknowledgement", {}))
        unknown = [r for r in ack.required_ids if r not in seen]
        if unknown:
            raise PolicyError(
                "acknowledgement requires unknown requirement id(s): "
                f"{', '.join(sorted(unknown))}"
            )
        return cls(
            schema_version=version,
            package=str(raw["package"]),
            license_id=str(raw["license_id"]),
            requirements=requirements,
            documents=documents,
            acknowledgement=ack,
        )

    @classmethod
    def load(cls, path: Path | str) -> Policy:
        p = Path(path)
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise PolicyError(f"no policy document at {p}") from exc
        except json.JSONDecodeError as exc:
            raise PolicyError(f"policy at {p} is not valid JSON: {exc}") from exc
        except OSError as exc:
            raise PolicyError(f"cannot read policy at {p}: {exc}") from exc
        if not isinstance(raw, dict):
            raise PolicyError(f"policy at {p} must be a JSON object, got {type(raw).__name__}")
        return cls.from_dict(raw)


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


def _symbol_defined(root: Path, symbol: str) -> tuple[bool, str]:
    """Whether ``module:symbol`` resolves to a definition on disk.

    Reads the file and looks for a ``def``/``class`` statement rather than
    importing it. Importing would execute module-level code as a side effect of
    *checking a document*, which is far too much authority for a validator.
    """
    match = _SYMBOL_RE.match(symbol)
    if not match:
        return False, f"{symbol!r} is not in `module:symbol` form"
    module, name = match.groups()
    rel = Path(*module.split(".")).with_suffix(".py")
    candidate = root / rel
    if not candidate.is_file():
        pkg_init = root / Path(*module.split(".")) / "__init__.py"
        if not pkg_init.is_file():
            return False, f"module {module!r} not found at {rel}"
        candidate = pkg_init
    try:
        text = candidate.read_text(encoding="utf-8")
    except OSError as exc:
        return False, f"cannot read {candidate}: {exc}"
    if re.search(rf"^\s*(?:async\s+def|def|class)\s+{re.escape(name)}\b", text, re.M):
        return True, ""
    return False, f"{name!r} is not defined in {module}"


def validate_policy(policy: Policy, root: Path | str) -> Record:
    """Check a policy's claims against the tree it describes.

    Returns a :class:`~xobpm.measure.Record`, so a policy check reports through
    the same channel as every other measurement in this package — including the
    ``unmeasured``-with-a-reason discipline. A claim that cannot be checked is
    never silently treated as passing.
    """
    base = Path(root)
    rec = Record(probe="compliance", dimension=1, subject=policy.package)

    checked = 0
    failed: list[dict[str, str]] = []

    for req in policy.requirements:
        if req.posture is Posture.ABSENT:
            # A requirement can be recorded precisely because it is not yet met.
            # Checking its claims would report a gap that the policy already
            # declares, so it is noted and skipped rather than counted as failure.
            rec.note_unmeasured(
                f"requirement {req.id}",
                "posture is 'absent'; recorded as a known gap, not verified",
            )
            continue
        for claim in req.claims:
            checked += 1
            target = base / claim.file
            if not target.is_file():
                failed.append({"requirement": req.id, "claim": claim.text,
                               "reason": f"file not found: {claim.file}"})
                continue
            if claim.symbol:
                ok, why = _symbol_defined(base, claim.symbol)
                if not ok:
                    failed.append({"requirement": req.id, "claim": claim.text,
                                   "reason": why})
                    continue
            if claim.pattern:
                try:
                    text = target.read_text(encoding="utf-8")
                except OSError as exc:
                    rec.note_unmeasured(
                        f"claim in {req.id}", f"cannot read {claim.file}: {exc}"
                    )
                    continue
                if not re.search(claim.pattern, text, re.M):
                    failed.append({"requirement": req.id, "claim": claim.text,
                                   "reason": f"pattern not found in {claim.file}: {claim.pattern}"})

    missing_docs = [d for d in policy.documents if not (base / d.path).is_file()]
    for doc in missing_docs:
        failed.append({"requirement": f"document:{doc.id}", "claim": doc.title,
                       "reason": f"document not found: {doc.path}"})

    rec.values["requirements"] = len(policy.requirements)
    rec.values["documents"] = len(policy.documents)
    rec.values["claims_checked"] = checked
    rec.values["claims_failed"] = len(failed)
    rec.values["acknowledged"] = policy.acknowledgement.is_satisfied()
    rec.items = failed
    return rec


def load_and_validate(root: Path | str, *, policy_path: str | None = None) -> tuple[Policy, Record]:
    """Load the policy at ``root`` and verify it in one step."""
    base = Path(root)
    policy = Policy.load(base / (policy_path or DEFAULT_POLICY_PATH))
    return policy, validate_policy(policy, base)
