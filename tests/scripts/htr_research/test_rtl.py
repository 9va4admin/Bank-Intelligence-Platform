"""Right-to-left scripts (Urdu): a label lists characters in reading order, which starts at the RIGHT of the image, while the model reads
the image from left to right and CTC needs the two in the same order. The images are mirrored so that they match."""
import json
import subprocess
import sys
from pathlib import Path

import torch
from PIL import Image, ImageDraw

from htr_research.dataset import Sample, build_charset, is_rtl
from htr_research.fit import FitConfig, final_test, fit
from htr_research.train import WordImages

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = str(ROOT / "scripts" / "htr_research" / "train_full.py")
URDU = ["کتاب", "قلم", "پانی", "گھر"]


def left_marked_image(path):
    img = Image.new("L", (80, 40), 255)
    ImageDraw.Draw(img).rectangle((2, 5, 20, 35), fill=0)   # ink on the left only
    img.save(path)


def test_rtl_is_detected_from_the_letters():
    assert is_rtl(URDU)
    assert not is_rtl(["सुमति", "शेट्टी"])
    assert not is_rtl(["ACME", "Corp 12"])
    assert not is_rtl(["123", "45"])                      # digits alone do not decide
    assert is_rtl(URDU + ["abc"])                         # a stray Latin word does not flip an Urdu set


def test_mirroring_puts_the_ink_on_the_other_side(tmp_path):
    p = tmp_path / "a.png"
    left_marked_image(p)
    sample = [Sample(p, "کتاب", -1)]
    cs = build_charset(["کتاب"])
    plain, _ = WordImages(sample, cs, height=32, max_width=160)[0]
    mirrored, _ = WordImages(sample, cs, height=32, max_width=160, mirror=True)[0]
    half = plain.shape[-1] // 2
    assert plain[..., :half].sum() > plain[..., half:].sum()
    assert mirrored[..., half:].sum() > mirrored[..., :half].sum()
    assert torch.allclose(mirrored, torch.flip(plain, dims=[-1]), atol=0.05)


def make_urdu_set(root, n_train=12, n_val=6, n_test=6):
    for split, n in (("train", n_train), ("val", n_val), ("test", n_test)):
        (root / split / "images").mkdir(parents=True)
        rows = []
        for k in range(1, n + 1):
            left_marked_image(root / split / "images" / f"{k}.png")
            rows.append(f"images/{k}.png\t{URDU[k % len(URDU)]}")
        (root / split / f"{split}_gt.txt").write_text("\n".join(rows) + "\n", encoding="utf-8")


def cfg(**kw):
    base = dict(max_epochs=1, patience=3, lr=0.003, batch_size=4, seed=1, height=32, max_width=160, workers=0, device="cpu", augment=False)
    base.update(kw)
    return FitConfig(**base)


def test_the_best_checkpoint_remembers_mirroring_and_the_test_uses_it(tmp_path):
    root = tmp_path / "d"
    make_urdu_set(root)
    from htr_research.dataset import load_splits
    splits = load_splits(root, "gt")
    cs = build_charset(URDU)
    fit(splits["train"], splits["val"], cs, out_dir=tmp_path / "run", cfg=cfg(mirror=True))
    assert torch.load(tmp_path / "run" / "best.pt", weights_only=False)["mirror"] is True
    res = final_test(tmp_path / "run" / "best.pt", splits["test"], known_words=set(URDU), cfg=cfg(mirror=True), out_dir=tmp_path / "run")
    assert res["n"] == 6


def test_the_command_mirrors_an_urdu_set_by_itself_and_says_so(tmp_path):
    root = tmp_path / "d"
    make_urdu_set(root)
    out = tmp_path / "run"
    done = subprocess.run([sys.executable, SCRIPT, "--root", str(root), "--layout", "gt", "--out-dir", str(out), "--max-epochs", "1", "--patience", "2", "--lr", "0.003",
                           "--batch-size", "4", "--seed", "1", "--height", "32", "--max-width", "160", "--workers", "0", "--no-augment"],
                          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, env={**__import__("os").environ, "PYTHONUTF8": "1"})
    assert done.returncode == 0, done.stdout + done.stderr
    assert "right-to-left" in done.stdout
    assert json.loads((out / "report.json").read_text(encoding="utf-8"))["mirrored"] is True
