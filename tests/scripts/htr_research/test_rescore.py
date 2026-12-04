"""The model scores listed words against the image; settings are chosen on validation."""
import torch

from htr_research.rescore import Setting, candidates_within, choose_setting, ctc_costs, deletion_index, pick, score


def test_candidates_reach_two_edits_and_no_further():
    words = ["cart", "care", "dog", "carpet"]
    index = deletion_index(words, 2)
    assert candidates_within("cxrz", words, index, 1) == []
    assert sorted(candidates_within("cxrz", words, index, 2)) == ["care", "cart"]


def test_ctc_cost_is_lowest_for_the_word_the_scores_show():
    logits = torch.full((4, 3), -5.0)           # classes: blank, a, b
    for step, cls in enumerate([1, 0, 2, 0]):
        logits[step, cls] = 5.0
    costs = ctc_costs(logits.log_softmax(1), [[1, 2], [2, 1], [1, 1, 1, 1, 1]])
    assert costs[0] < costs[1] and costs[2] == float("inf")   # too long for the image


def _row(reference, prediction, own, *cands):
    return {"reference": reference, "prediction": prediction, "own_cost": own, "candidates": list(cands)}


def test_image_cost_breaks_the_tie():
    row = _row("cart", "carz", 1.0, ("card", 6.0, 1, 1), ("cart", 2.0, 1, 1))
    assert pick(row, Setting()) == "cart"


def test_distance_limit_margin_and_frequency_are_respected():
    row = _row("x", "carz", 1.0, ("cart", 9.0, 2, 2), ("care", 8.0, 1000, 2))
    assert pick(row, Setting(max_dist=1)) == "carz"
    assert pick(row, Setting(max_dist=2, margin=3.0)) == "carz"          # too much worse than the model's own word
    assert pick(row, Setting(max_dist=2, prior=0.0)) == "care"
    assert pick(row, Setting(enabled=False)) == "carz"


def test_a_listed_prediction_changes_only_when_allowed():
    row = _row("x", "dog", 1.0, ("dog", 1.0, 1, 0), ("dig", 1.2, 500, 1))
    assert pick(row, Setting(prior=0.5)) == "dog"
    assert pick(row, Setting(prior=0.5, change_known=True)) == "dig"


def test_validation_may_choose_no_correction():
    rows = [_row("dag", "dag", 1.0, ("dog", 1.1, 5, 1))]
    best = choose_setting(rows)
    assert best.enabled is False and score(rows, best)["wer_after"] == 0


def test_training_can_start_from_an_earlier_model(tmp_path):
    from htr_research.crnn import CRNN
    from htr_research.dataset import build_charset
    from htr_research.fit import warm_start

    charset = build_charset(["ab"])
    earlier = CRNN(num_classes=charset.size, height=32)
    torch.save({"state_dict": earlier.state_dict(), "chars": list(charset.chars), "height": 32}, tmp_path / "best.pt")
    model = CRNN(num_classes=charset.size, height=32)
    warm_start(model, tmp_path / "best.pt", charset, height=32)
    assert torch.equal(model.head.weight, earlier.head.weight)
    with __import__("pytest").raises(ValueError):
        warm_start(model, tmp_path / "best.pt", build_charset(["xy"]), height=32)
