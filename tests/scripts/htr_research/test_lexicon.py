"""Word-list correction of recogniser output: settings chosen on validation, applied unchanged to test."""
from htr_research.lexicon import Lexicon, Setting, choose_setting, score

WORDS = ["పదులు", "పదులు", "పలుకు", "cart", "card", "care", "care", "dog"]


def test_a_known_word_is_never_changed():
    assert Lexicon(WORDS).correct("cart", 0.1, Setting()) == "cart"


def test_unknown_word_one_edit_from_one_known_word_is_replaced():
    lex = Lexicon(WORDS)
    assert lex.correct("పదులుు", 0.9, Setting()) == "పదులు"        # one added vowel mark
    assert lex.correct("dg", 0.9, Setting()) == "dog"               # one missing
    assert lex.correct("dag", 0.9, Setting()) == "dog"              # one wrong


def test_ambiguous_or_distant_words_are_left_alone():
    lex = Lexicon(WORDS)
    assert lex.correct("carz", 0.9, Setting()) == "carz"            # cart, card and care all one away
    assert lex.correct("zzzzzz", 0.9, Setting()) == "zzzzzz"


def test_most_frequent_candidate_can_break_ties_when_chosen():
    assert Lexicon(WORDS).correct("carz", 0.9, Setting(ties="frequent")) == "care"


def test_tie_between_equally_frequent_words_is_never_guessed():
    assert Lexicon(["cart", "card"]).correct("carz", 0.9, Setting(ties="frequent")) == "carz"


def test_confident_readings_can_be_protected():
    lex = Lexicon(WORDS)
    assert lex.correct("dag", 0.97, Setting(max_confidence=0.95)) == "dag"
    assert lex.correct("dag", 0.90, Setting(max_confidence=0.95)) == "dog"


def _rows(*triples):
    return [{"reference": r, "prediction": p, "confidence": c} for r, p, c in triples]


def test_score_counts_fixed_and_broken_words():
    got = score(_rows(("dog", "dag", 0.5), ("dig", "dag", 0.5), ("dug", "dug", 0.5)), Lexicon(["dog"]), Setting())
    assert got["n"] == 3 and got["fixed"] == 1 and got["broken"] == 1      # "dug" was right, is now "dog"
    assert got["wer_before"] == 2 / 3 and got["wer_after"] == 2 / 3


def test_setting_is_chosen_by_validation_error_and_may_be_no_correction():
    lex = Lexicon(["dog"])
    helps = _rows(("dog", "dag", 0.5))
    assert score(helps, lex, choose_setting(helps, lex))["wer_after"] == 0
    harms = _rows(("dag", "dag", 0.5), ("dug", "dug", 0.5))              # new words, read correctly
    assert choose_setting(harms, lex).enabled is False
