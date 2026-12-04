"""Correct a recognised word to a known word one edit away. For closed or largely known vocabularies
(such as amounts in words), not for names.

    python scripts/htr_research/lexicon.py --root <dataset> --layout gt --run-dir <run folder>

The word list is the training labels only. Settings are chosen on the validation split, then applied once to the
test predictions the run already saved.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@dataclass(frozen=True)
class Setting:
    enabled: bool = True
    ties: str = "skip"              # "skip": only a single candidate; "frequent": a strictly most common one
    max_confidence: float = 1.01    # readings at or above this are left alone


SETTINGS = [Setting(enabled=False)] + [Setting(ties=t, max_confidence=c)
                                       for t in ("skip", "frequent") for c in (0.8, 0.9, 0.95, 0.98, 0.99, 1.01)]


def _deletes(word: str) -> set[str]:
    return {word} | {word[:i] + word[i + 1:] for i in range(len(word))}


def _one_edit(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) > 1 or a == b:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = next((k for k in range(len(a)) if a[k] != b[k]), len(a))
    return a[i + (len(a) == len(b)):] == b[i + 1:]


class Lexicon:
    def __init__(self, words) -> None:
        self.counts = Counter(words)
        self._index: dict[str, set[str]] = defaultdict(set)
        for word in self.counts:
            for key in _deletes(word):
                self._index[key].add(word)
        self._memo: dict[str, list[str]] = {}

    def neighbours(self, word: str) -> list[str]:
        if word not in self._memo:
            found = set().union(*(self._index.get(key, set()) for key in _deletes(word)))
            self._memo[word] = [c for c in found if _one_edit(word, c)]
        return self._memo[word]

    def correct(self, word: str, confidence: float, setting: Setting) -> str:
        if not setting.enabled or word in self.counts or confidence >= setting.max_confidence:
            return word
        candidates = sorted(self.neighbours(word), key=lambda c: -self.counts[c])
        if len(candidates) == 1:
            return candidates[0]
        if setting.ties == "frequent" and len(candidates) > 1 and self.counts[candidates[0]] > self.counts[candidates[1]]:
            return candidates[0]
        return word


def score(rows: list[dict], lexicon: Lexicon, setting: Setting) -> dict:
    fixed = broken = wrong_before = wrong_after = 0
    for row in rows:
        new = lexicon.correct(row["prediction"], row["confidence"], setting)
        before, after = row["prediction"] != row["reference"], new != row["reference"]
        wrong_before += before
        wrong_after += after
        fixed += before and not after
        broken += after and not before
    n = max(1, len(rows))
    return {"n": len(rows), "wer_before": wrong_before / n, "wer_after": wrong_after / n, "fixed": fixed, "broken": broken}


def choose_setting(validation_rows: list[dict], lexicon: Lexicon) -> Setting:
    """Lowest validation word error; "no correction" is first, so it wins a tie."""
    return min(SETTINGS, key=lambda s: score(validation_rows, lexicon, s)["wer_after"])


def _validation_rows(run_dir: Path, samples) -> list[dict]:
    import torch
    from htr_research.crnn import CRNN
    from htr_research.fit import _charset_from, evaluate
    state = torch.load(run_dir / "best.pt", map_location="cpu", weights_only=False)
    charset = _charset_from(state["chars"])
    model = CRNN(num_classes=charset.size, height=state["height"])
    model.load_state_dict(state["state_dict"])
    result = evaluate(model, samples, charset, height=state["height"], max_width=state["max_width"], batch_size=64,
                      device="cpu", known_words=set(), workers=4, return_predictions=True, mirror=state.get("mirror", False))
    return result["predictions"]


def main() -> int:
    from htr_research.dataset import load_splits
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True)
    ap.add_argument("--layout", choices=["ids", "text", "gt"], required=True)
    ap.add_argument("--run-dir", required=True)
    a = ap.parse_args()
    run_dir = Path(a.run_dir)
    splits = load_splits(a.root, a.layout)
    missing = sum(1 for s in splits["val"] if not s.path.exists())
    if missing:
        print(f"error: {missing} validation images are missing", file=sys.stderr)
        return 2
    lexicon = Lexicon(s.text for s in splits["train"])
    validation = _validation_rows(run_dir, splits["val"])
    setting = choose_setting(validation, lexicon)
    with open(run_dir / "test_predictions.tsv", encoding="utf-8") as f:
        test = [{**r, "confidence": float(r["confidence"])} for r in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE)]
    known = [r for r in test if r["reference"] in lexicon.counts]
    new = [r for r in test if r["reference"] not in lexicon.counts]
    report = {"vocabulary": len(lexicon.counts), "setting": asdict(setting),
              "validation": score(validation, lexicon, setting), "test": score(test, lexicon, setting),
              "test_known_words": score(known, lexicon, setting), "test_new_words": score(new, lexicon, setting) if new else None}
    (run_dir / "lexicon_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
