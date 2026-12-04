"""Let the recogniser score listed words against the image, instead of matching spelling afterwards.

    python scripts/htr_research/rescore.py --root <dataset> --layout gt --run-dir <run folder>

Candidates are training words within two edits of the model's own reading. Each is costed with the CTC loss on the
same image. The setting is chosen on validation, then applied once to the test split.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from itertools import product
from pathlib import Path

import torch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from htr_research.crnn import edit_distance  # noqa: E402


@dataclass(frozen=True)
class Setting:
    enabled: bool = True
    max_dist: int = 2
    prior: float = 0.0            # how much a word's training frequency counts
    margin: float = math.inf      # a listed word may cost at most this much more than the model's own reading
    change_known: bool = False    # may a reading that is already a listed word be changed


SETTINGS = [Setting(enabled=False)] + [Setting(max_dist=d, prior=p, margin=m, change_known=k) for d, p, m, k in
                                       product((1, 2), (0.0, 0.25, 0.5, 1.0, 2.0), (2.0, 4.0, 8.0, 16.0, math.inf), (False, True))]


def _deletes(word: str, depth: int) -> set[str]:
    found, edge = {word}, {word}
    for _ in range(depth):
        edge = {w[:i] + w[i + 1:] for w in edge for i in range(len(w))}
        found |= edge
    return found


def deletion_index(words, depth: int) -> dict:
    index = defaultdict(set)
    for word in words:
        for key in _deletes(word, depth):
            index[key].add(word)
    return index


def candidates_within(word: str, words, index: dict, distance: int) -> list[str]:
    near = set().union(*(index.get(key, set()) for key in _deletes(word, distance)))
    return [c for c in near if edit_distance(word, c) <= distance]


def ctc_costs(log_probs: torch.Tensor, targets: list[list[int]]) -> list[float]:
    """CTC cost of each target against one image's (T, C) log probabilities; impossible targets cost infinity."""
    if not targets:
        return []
    k, steps = len(targets), log_probs.shape[0]
    flat = torch.tensor([i for t in targets for i in t], dtype=torch.long)
    return torch.nn.functional.ctc_loss(log_probs.unsqueeze(1).expand(steps, k, log_probs.shape[1]), flat,
                                        torch.full((k,), steps), torch.tensor([len(t) for t in targets]),
                                        blank=0, reduction="none", zero_infinity=False).tolist()


def pick(row: dict, setting: Setting) -> str:
    """row["candidates"] holds (word, cost, training count, edits from the model's reading)."""
    own = row["prediction"]
    listed = any(edits == 0 for *_, edits in row["candidates"])
    if not setting.enabled or (listed and not setting.change_known):
        return own
    best, best_total = own, math.inf
    for word, cost, count, edits in row["candidates"]:
        if edits > setting.max_dist or cost - row["own_cost"] > setting.margin:
            continue
        total = cost - setting.prior * math.log(count)
        if total < best_total:
            best, best_total = word, total
    return best


def score(rows: list[dict], setting: Setting) -> dict:
    fixed = broken = before_n = after_n = 0
    for row in rows:
        before = row["prediction"] != row["reference"]
        after = pick(row, setting) != row["reference"]
        before_n += before
        after_n += after
        fixed += before and not after
        broken += after and not before
    n = max(1, len(rows))
    return {"n": len(rows), "wer_before": before_n / n, "wer_after": after_n / n, "fixed": fixed, "broken": broken}


def choose_setting(validation_rows: list[dict]) -> Setting:
    return min(SETTINGS, key=lambda s: score(validation_rows, s)["wer_after"])


def _rows(run_dir: Path, samples, counts: Counter, index: dict) -> list[dict]:
    from torch.utils.data import DataLoader
    from htr_research.crnn import CRNN, ctc_greedy_decode
    from htr_research.fit import _charset_from
    from htr_research.preprocess import collate
    from htr_research.train import WordImages
    state = torch.load(run_dir / "best.pt", map_location="cpu", weights_only=False)
    charset = _charset_from(state["chars"])
    model = CRNN(num_classes=charset.size, height=state["height"])
    model.load_state_dict(state["state_dict"])
    model.eval()
    loader = DataLoader(WordImages(samples, charset, height=state["height"], max_width=state["max_width"], augment=None,
                                   mirror=state.get("mirror", False)), batch_size=64, shuffle=False, collate_fn=collate, num_workers=4)
    rows, memo, at = [], {}, 0
    with torch.no_grad():
        for images, _, input_lengths, _ in loader:
            logits = model(images)
            for b, ids in enumerate(ctc_greedy_decode(logits)):
                # the whole padded width is scored, exactly as the run's own greedy reading does
                log_probs = logits[:, b, :].log_softmax(1)
                word = charset.decode(ids)
                if word not in memo:
                    memo[word] = [(c, charset.encode(c), edit_distance(word, c)) for c in candidates_within(word, counts, index, 2)]
                costs = ctc_costs(log_probs, [ids] + [t for _, t, _ in memo[word]])
                rows.append({"reference": samples[at].text, "prediction": word, "own_cost": costs[0],
                             "candidates": [(c, cost, counts[c], d) for (c, _, d), cost in zip(memo[word], costs[1:])]})
                at += 1
    return rows


def main() -> int:
    from htr_research.dataset import load_splits
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True)
    ap.add_argument("--layout", choices=["ids", "text", "gt"], required=True)
    ap.add_argument("--run-dir", required=True)
    a = ap.parse_args()
    run_dir = Path(a.run_dir)
    splits = load_splits(a.root, a.layout)
    missing = sum(1 for s in splits["val"] + splits["test"] if not s.path.exists())
    if missing:
        print(f"error: {missing} images are missing", file=sys.stderr)
        return 2
    counts = Counter(s.text for s in splits["train"])
    index = deletion_index(counts, 2)
    validation = _rows(run_dir, splits["val"], counts, index)
    setting = choose_setting(validation)
    test = _rows(run_dir, splits["test"], counts, index)
    new = [r for r in test if r["reference"] not in counts]
    report = {"setting": asdict(setting), "validation": score(validation, setting), "test": score(test, setting),
              "test_known_words": score([r for r in test if r["reference"] in counts], setting),
              "test_new_words": score(new, setting) if new else None}
    (run_dir / "rescore_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
