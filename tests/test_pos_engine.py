"""Tests for xobpm.pos_engine — parts-of-speech tagging and irreversible flagging."""

from __future__ import annotations

from xobpm.pos_engine import (
    POS,
    extract_intent,
    flag_irreversible,
    lemmatize,
    simplify_prompt,
    tag_pos,
    tokenize,
)

# ---------------------------------------------------------------------------
# Lemmatization
# ---------------------------------------------------------------------------


def test_lemmatize_gerund():
    assert lemmatize("boosting") == "boost"


def test_lemmatize_past_tense():
    assert lemmatize("boosted") == "boost"


def test_lemmatize_plural():
    assert lemmatize("filters") == "filter"


def test_lemmatize_base_form():
    assert lemmatize("boost") == "boost"


def test_lemmatize_reducing():
    assert lemmatize("reducing") == "reduce"


# ---------------------------------------------------------------------------
# POS tagging
# ---------------------------------------------------------------------------


def test_tag_verb():
    pos, hint, direction, irrev = tag_pos("boost")
    assert pos == POS.VERB
    assert direction == 1
    assert irrev is False


def test_tag_verb_negative():
    pos, hint, direction, irrev = tag_pos("cut")
    assert pos == POS.VERB
    assert direction == -1


def test_tag_noun_with_hint():
    pos, hint, direction, irrev = tag_pos("reverb")
    assert pos == POS.NOUN
    assert hint == "reverb_shimmer"


def test_tag_adjective():
    pos, hint, direction, irrev = tag_pos("warm")
    # "warm" is in both _VERBS and _ADJECTIVES; verbs are checked first
    # It's a verb with direction 1
    assert direction == 1


def test_tag_preposition():
    pos, hint, direction, irrev = tag_pos("with")
    assert pos == POS.PREP


def test_tag_determiner():
    pos, hint, direction, irrev = tag_pos("the")
    assert pos == POS.DET


def test_tag_conjunction():
    pos, hint, direction, irrev = tag_pos("and")
    assert pos == POS.CONJ


def test_tag_number():
    pos, hint, direction, irrev = tag_pos("3.14")
    assert pos == POS.NUM


def test_tag_irreversible_verb():
    pos, hint, direction, irrev = tag_pos("delete")
    assert irrev is True


def test_tag_irreversible_destroy():
    pos, hint, direction, irrev = tag_pos("destroy")
    assert irrev is True


# ---------------------------------------------------------------------------
# Tokenization
# ---------------------------------------------------------------------------


def test_tokenize_simple():
    tokens = tokenize("boost the reverb")
    assert len(tokens) == 3
    assert tokens[0].pos == POS.VERB
    assert tokens[1].pos == POS.DET
    assert tokens[2].pos == POS.NOUN


def test_tokenize_complex():
    tokens = tokenize("aggressively boost the reverb shimmer and gently cut the low end")
    verbs = [t for t in tokens if t.pos == POS.VERB]
    assert len(verbs) >= 2  # boost and cut


# ---------------------------------------------------------------------------
# Intent extraction
# ---------------------------------------------------------------------------


def test_extract_intent_basic():
    tokens = tokenize("boost the reverb")
    intent = extract_intent(tokens)
    assert len(intent["verbs"]) >= 1
    assert len(intent["nouns"]) >= 1
    assert intent["overall_direction"] == 1  # boost is positive


def test_extract_intent_negative():
    tokens = tokenize("cut the filter")
    intent = extract_intent(tokens)
    assert intent["overall_direction"] == -1


def test_extract_intent_irreversible():
    tokens = tokenize("delete the reverb settings")
    intent = extract_intent(tokens)
    assert intent["has_irreversible"] is True
    assert "delete" in intent["irreversible_tokens"]


# ---------------------------------------------------------------------------
# flag_irreversible
# ---------------------------------------------------------------------------


def test_flag_irreversible_safe():
    result = flag_irreversible("boost the reverb shimmer")
    assert result["flagged"] is False
    assert result["recommendation"] == "ALLOW"


def test_flag_irreversible_destructive():
    result = flag_irreversible("delete all configurations and reset the board")
    assert result["flagged"] is True
    assert result["recommendation"] == "HITL_REQUIRED"
    assert len(result["tokens"]) >= 1


def test_flag_irreversible_wipe():
    result = flag_irreversible("wipe the entire soundstage")
    assert result["flagged"] is True
    assert "wipe" in result["tokens"]


# ---------------------------------------------------------------------------
# simplify_prompt
# ---------------------------------------------------------------------------


def test_simplify_prompt_basic():
    result = simplify_prompt("boost the reverb and cut the filter")
    assert "reverb_shimmer" in result
    assert "series_filter" in result


def test_simplify_prompt_deduplicates():
    result = simplify_prompt("boost the reverb shimmer and tweak the reverb")
    parts = result.split("/")
    assert parts.count("reverb_shimmer") == 1  # deduplicated


def test_simplify_prompt_no_pedals():
    result = simplify_prompt("hello world")
    # Falls back to original text stripped
    assert result == "hello world"


def test_simplify_prompt_multiple_pedals():
    result = simplify_prompt("warm up the spatial and add some delay echo")
    assert "spatial" in result
    assert "ping_pong_delay" in result
