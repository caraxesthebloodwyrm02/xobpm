"""Parts-of-speech engine: grammatical decomposition for prompt simplification.

Decomposes natural-language prompts into tagged tokens, mapping:

* **verbs** → actions (boost, cut, tweak, add, remove)
* **nouns** → pedal names (reverb, filter, delay, spatial)
* **adjectives** → modulation direction (warm=+1, bright=+1, cut=-1, gentle=-1)
* **adverbs** → intensity (slightly, aggressively, fully)

The engine specifically targets irreversible changes: destructive verbs like
"delete", "destroy", "reset" are flagged so the governance layer can escalate
them to HITL approval.

All stdlib — no NLTK, no spaCy. Uses suffix heuristics and a curated lexicon.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

# --------------------------------------------------------------------------
# POS tags
# --------------------------------------------------------------------------


class POS(StrEnum):
    """Part-of-speech tags."""

    VERB = "VERB"
    NOUN = "NOUN"
    ADJ = "ADJ"
    ADV = "ADV"
    PREP = "PREP"
    DET = "DET"
    CONJ = "CONJ"
    NUM = "NUM"
    PUNCT = "PUNCT"
    UNKNOWN = "UNKNOWN"


# --------------------------------------------------------------------------
# Token
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Token:
    """One tagged token from a decomposed prompt."""

    text: str
    pos: POS
    lemma: str  # base form: "boosting" → "boost"
    pedal_hint: str = ""  # if NOUN maps to a pedal, name it
    direction: int = 0  # +1 = increase, -1 = decrease, 0 = neutral
    irreversible: bool = False  # True if this token flags a destructive action


# --------------------------------------------------------------------------
# Lexicons (curated domain terms)
# --------------------------------------------------------------------------

# Verbs: action words mapped to their modulation direction.
_VERBS: Final[dict[str, int]] = {
    "boost": 1, "increase": 1, "raise": 1, "add": 1, "enhance": 1,
    "amplify": 1, "widen": 1, "open": 1, "brighten": 1, "warm": 1,
    "expand": 1, "grow": 1, "push": 1, "lift": 1, "bump": 1,
    "cut": -1, "reduce": -1, "lower": -1, "decrease": -1, "remove": -1,
    "narrow": -1, "close": -1, "dim": -1, "dampen": -1, "suppress": -1,
    "attenuate": -1, "pull": -1, "drop": -1, "trim": -1, "dial": 0,
    "tweak": 0, "adjust": 0, "set": 0, "configure": 0, "modulate": 0,
    "sweep": 0, "scan": 0, "probe": 0, "apply": 0, "use": 0,
    "enable": 1, "disable": -1, "toggle": 0, "mix": 0, "blend": 0,
    # Destructive / irreversible verbs (must be here so tag_pos recognises them).
    "delete": -1, "destroy": -1, "reset": -1, "wipe": -1, "clear": -1,
    "erase": -1, "purge": -1, "overwrite": -1, "truncate": -1, "format": -1,
    "nuke": -1, "uninstall": -1, "discard": -1,
}

# Destructive / irreversible verbs.
_IRREVERSIBLE_VERBS: Final[frozenset[str]] = frozenset({
    "delete", "destroy", "reset", "wipe", "clear", "erase",
    "purge", "overwrite", "truncate", "format", "nuke",
    "uninstall", "remove", "drop", "discard",
})

# Nouns: domain objects mapped to canonical pedal names.
_NOUNS: Final[dict[str, str]] = {
    "reverb": "reverb_shimmer", "reverberation": "reverb_shimmer",
    "shimmer": "reverb_shimmer", "echo": "ping_pong_delay",
    "delay": "ping_pong_delay", "ping": "ping_pong_delay",
    "filter": "series_filter", "lowpass": "series_filter",
    "highpass": "series_filter", "hpf": "series_filter",
    "lpf": "series_filter", "bandpass": "series_filter",
    "spatial": "spatial", "space": "spatial", "soundstage": "spatial",
    "width": "spatial", "stereo": "spatial", "panning": "spatial",
    "crossover": "crossover", "sub": "crossover", "bass": "crossover",
    "low": "crossover", "mid": "crossover", "high": "crossover",
    "washout": "thermal_washout", "thermal": "thermal_washout",
    "dawn": "thermal_washout", "sunrise": "thermal_washout",
    "eq": "eq", "equalizer": "eq", "master": "eq",
    "threshold": "eq", "gain": "eq", "volume": "eq",
    "placement": "placement", "timing": "placement", "tempo": "placement",
    "bpm": "placement", "grid": "placement",
    "end": "", "start": "", "level": "", "amount": "",
    "signal": "", "sound": "", "audio": "", "output": "", "input": "",
}

# Adjectives: modifiers mapped to direction.
_ADJECTIVES: Final[dict[str, int]] = {
    "warm": 1, "bright": 1, "wide": 1, "open": 1, "lush": 1,
    "rich": 1, "full": 1, "thick": 1, "deep": 1, "heavy": 1,
    "loud": 1, "hot": 1, "strong": 1, "big": 1, "large": 1,
    "dark": -1, "thin": -1, "narrow": -1, "closed": -1, "dry": -1,
    "cold": -1, "quiet": -1, "soft": -1, "subtle": -1, "gentle": -1,
    "light": -1, "small": -1, "tight": -1, "weak": -1, "low": -1,
    "clean": 0, "natural": 0, "balanced": 0, "neutral": 0,
}

# Adverbs: intensity modifiers.
_ADVERBS: Final[dict[str, float]] = {
    "slightly": 0.25, "a bit": 0.25, "gently": 0.3, "subtly": 0.3,
    "moderately": 0.5, "somewhat": 0.5,
    "significantly": 0.75, "substantially": 0.75, "considerably": 0.75,
    "aggressively": 1.0, "heavily": 1.0, "fully": 1.0, "completely": 1.0,
    "extremely": 1.0, "massively": 1.0, "drastically": 1.0,
    "very": 0.8, "really": 0.8, "quite": 0.6,
    "more": 0.6, "less": 0.4, "much": 0.8,
}

# Closed-class words.
_PREPS: Final[frozenset[str]] = frozenset({
    "with", "to", "from", "into", "on", "at", "by", "for", "in", "of",
    "up", "down", "through", "across", "over", "under", "around",
})
_DETS: Final[frozenset[str]] = frozenset({"the", "a", "an", "some", "this", "that", "my"})
_CONJS: Final[frozenset[str]] = frozenset({"and", "or", "but", "then", "also", "plus"})

# Suffix rules for unknown words.
_VERB_SUFFIXES: Final[tuple[str, ...]] = ("ing", "ize", "ise", "ate", "ify", "en")
_ADJ_SUFFIXES: Final[tuple[str, ...]] = ("ful", "ous", "ive", "ish", "able", "ible", "al", "ic")
_ADV_SUFFIXES: Final[tuple[str, ...]] = ("ly",)

# Numeric pattern.
_NUM_RE: Final[re.Pattern[str]] = re.compile(r"^-?\d+\.?\d*$")


# --------------------------------------------------------------------------
# Lemmatization (rule-based, no model)
# --------------------------------------------------------------------------


def lemmatize(word: str) -> str:
    """Strip common English suffixes to approximate the base form.

    This is a heuristic, not a full morphological analyser.
    """
    w = word.lower().strip()
    # Gerund / present participle: "boosting" → "boost"
    if w.endswith("ting") and len(w) > 5:
        base = w[:-4]
        if base + "t" in _VERBS or base + "te" in _VERBS:
            return base + "t" if base + "t" in _VERBS else base + "te"
        return base
    if w.endswith("ing") and len(w) > 4:
        base = w[:-3]
        if base in _VERBS:
            return base
        # "adding" → "add" (doubled consonant)
        if len(base) > 1 and base[-1] == base[-2]:
            return base[:-1]
        # "reducing" → "reduce" (silent e)
        if base + "e" in _VERBS:
            return base + "e"
        return base
    # Past tense: "boosted" → "boost"
    if w.endswith("ed") and len(w) > 3:
        base = w[:-2]
        if base in _VERBS:
            return base
        if w.endswith("ied") and len(w) > 4:
            return w[:-3] + "y"
        if base + "e" in _VERBS:
            return base + "e"
        return base
    # Plurals: "filters" → "filter"
    if w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        base = w[:-1]
        if base in _NOUNS:
            return base
        if w.endswith("ies") and len(w) > 4:
            return w[:-3] + "y"
        if w.endswith("es") and len(w) > 3:
            return w[:-2]
        return base
    return w


# --------------------------------------------------------------------------
# POS tagging
# --------------------------------------------------------------------------


def tag_pos(word: str) -> tuple[POS, str, int, bool]:
    """Classify a single word.

    Returns ``(pos, pedal_hint, direction, irreversible)``.
    """
    w = word.lower().strip()
    lemma = lemmatize(w)

    # Punctuation.
    if not w.isalnum() and not _NUM_RE.match(w):
        return POS.PUNCT, "", 0, False

    # Numeric.
    if _NUM_RE.match(w):
        return POS.NUM, "", 0, False

    # Closed classes.
    if w in _DETS or lemma in _DETS:
        return POS.DET, "", 0, False
    if w in _PREPS or lemma in _PREPS:
        return POS.PREP, "", 0, False
    if w in _CONJS or lemma in _CONJS:
        return POS.CONJ, "", 0, False

    # Adverbs (check before adjectives — "gently" ends in "ly" and is an adverb).
    if w in _ADVERBS or lemma in _ADVERBS:
        return POS.ADV, "", 0, False

    # Verbs.
    if w in _VERBS or lemma in _VERBS:
        direction = _VERBS.get(w, _VERBS.get(lemma, 0))
        is_irrev = w in _IRREVERSIBLE_VERBS or lemma in _IRREVERSIBLE_VERBS
        return POS.VERB, "", direction, is_irrev

    # Nouns.
    if w in _NOUNS or lemma in _NOUNS:
        hint = _NOUNS.get(w, _NOUNS.get(lemma, ""))
        return POS.NOUN, hint, 0, False

    # Adjectives.
    if w in _ADJECTIVES or lemma in _ADJECTIVES:
        direction = _ADJECTIVES.get(w, _ADJECTIVES.get(lemma, 0))
        return POS.ADJ, "", direction, False

    # Suffix heuristics.
    if any(w.endswith(s) for s in _ADV_SUFFIXES) and len(w) > 3:
        return POS.ADV, "", 0, False
    if any(w.endswith(s) for s in _VERB_SUFFIXES) and len(w) > 3:
        is_irrev = w in _IRREVERSIBLE_VERBS or lemma in _IRREVERSIBLE_VERBS
        return POS.VERB, "", 0, is_irrev
    if any(w.endswith(s) for s in _ADJ_SUFFIXES) and len(w) > 3:
        return POS.ADJ, "", 0, False

    return POS.UNKNOWN, "", 0, False


# --------------------------------------------------------------------------
# Tokenization
# --------------------------------------------------------------------------

_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[a-zA-Z_]+|\d+\.?\d*|[^\s\w]")


def tokenize(text: str) -> list[Token]:
    """Split and tag each word in the input text."""
    tokens: list[Token] = []
    for match in _WORD_RE.finditer(text):
        word = match.group(0)
        pos, hint, direction, irrev = tag_pos(word)
        tokens.append(
            Token(
                text=word,
                pos=pos,
                lemma=lemmatize(word),
                pedal_hint=hint,
                direction=direction,
                irreversible=irrev,
            )
        )
    return tokens


# --------------------------------------------------------------------------
# Intent extraction
# --------------------------------------------------------------------------


def extract_intent(tokens: list[Token]) -> dict[str, Any]:
    """Extract structured intent from tagged tokens.

    Returns::

        {
            "verbs": [{"text": ..., "direction": ..., "irreversible": ...}],
            "nouns": [{"text": ..., "pedal_hint": ...}],
            "adjectives": [{"text": ..., "direction": ...}],
            "adverbs": [{"text": ..., "intensity": ...}],
            "overall_direction": int,  # +1, -1, or 0
            "has_irreversible": bool,
            "irreversible_tokens": [str],
        }
    """
    verbs: list[dict[str, Any]] = []
    nouns: list[dict[str, Any]] = []
    adjectives: list[dict[str, Any]] = []
    adverbs: list[dict[str, Any]] = []
    irreversible_tokens: list[str] = []

    for tok in tokens:
        match tok.pos:
            case POS.VERB:
                verbs.append({
                    "text": tok.text,
                    "lemma": tok.lemma,
                    "direction": tok.direction,
                    "irreversible": tok.irreversible,
                })
                if tok.irreversible:
                    irreversible_tokens.append(tok.text)
            case POS.NOUN:
                nouns.append({"text": tok.text, "pedal_hint": tok.pedal_hint})
            case POS.ADJ:
                adjectives.append({"text": tok.text, "direction": tok.direction})
            case POS.ADV:
                intensity = _ADVERBS.get(tok.text.lower(), 0.5)
                adverbs.append({"text": tok.text, "intensity": intensity})

    # Overall direction: sum verb + adjective directions.
    total_dir = sum(v["direction"] for v in verbs) + sum(a["direction"] for a in adjectives)
    overall = 1 if total_dir > 0 else -1 if total_dir < 0 else 0

    return {
        "verbs": verbs,
        "nouns": nouns,
        "adjectives": adjectives,
        "adverbs": adverbs,
        "overall_direction": overall,
        "has_irreversible": bool(irreversible_tokens),
        "irreversible_tokens": irreversible_tokens,
    }


# --------------------------------------------------------------------------
# Irreversible-change flagging
# --------------------------------------------------------------------------


def flag_irreversible(text: str) -> dict[str, Any]:
    """Analyse text for irreversible/destructive operations.

    Returns a report with the flagged tokens and a recommendation.
    """
    tokens = tokenize(text)
    intent = extract_intent(tokens)

    if not intent["has_irreversible"]:
        return {
            "flagged": False,
            "message": "No irreversible operations detected.",
            "tokens": [],
            "recommendation": "ALLOW",
        }

    return {
        "flagged": True,
        "message": (
            f"Irreversible operation(s) detected: "
            f"{', '.join(intent['irreversible_tokens'])}. "
            f"Requires HITL approval."
        ),
        "tokens": intent["irreversible_tokens"],
        "recommendation": "HITL_REQUIRED",
    }


# --------------------------------------------------------------------------
# Prompt simplification
# --------------------------------------------------------------------------


def simplify_prompt(text: str) -> str:
    """Rewrite a complex natural-language prompt to canonical chain-DSL form.

    Example::

        >>> simplify_prompt("aggressively boost the reverb shimmer and gently cut the low end")
        'reverb_shimmer/crossover'

    The chain DSL form names only the target pedals in the order they appear.
    Modulation details (direction, intensity) are extracted separately by
    ``extract_intent``.
    """
    tokens = tokenize(text)
    # Collect unique pedal hints in order.
    seen: set[str] = set()
    pedals: list[str] = []
    for tok in tokens:
        if tok.pedal_hint and tok.pedal_hint not in seen:
            seen.add(tok.pedal_hint)
            pedals.append(tok.pedal_hint)
    return "/".join(pedals) if pedals else text.strip()
