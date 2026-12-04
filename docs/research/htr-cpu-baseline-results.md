# Handwriting recognition on CPU: results by language

Research use only. The IIIT-Indic-HW-Words data has no stated licence, and the authors' permission is needed before any use in a bank product. No customer or bank data was used. Tools: `scripts/htr_research/`.

> **Correction (2026-11-27).** The first version of this document, written 2026-11-24, reported Kannada and Hindi figures from quick pipeline checks as if they were results. They were not: a fixed 3,000-step schedule (about one pass over the data), scored on a 1,000-image sample of the validation split, with the test split never scored. Those numbers are kept below for the record, marked **superseded**. The proper runs, described next, replace them.

## Proper runs (current)

Method, from `scripts/htr_research/train_full.py`:

- every training image in every epoch, with small random changes to training images only (tilt, slant, width, blur, contrast);
- the **whole validation split** scored after every epoch, the best checkpoint by validation character error kept, the learning rate halved when validation stalls, early stopping after 4 epochs without improvement (or 30 epochs);
- the **whole test split scored once**, at the end, with the best checkpoint, with 95% intervals from resampling the test images;
- the same small CRNN with CTC loss, one CPU, seed 1.

### Gujarati (finished)

Best epoch 17 of 19 trained. Stopped by hand after epoch 19, because validation had been flat since epoch 17 and the saved best checkpoint is what the test score uses. 82,563 training, 17,643 validation and 16,490 test images.

| Test split, all 16,490 images | Character error | Word error |
|---|---|---|
| Overall | **3.4%** (95% interval 3.2% to 3.5%) | **16.6%** (16.0% to 17.2%) |
| Words seen in training (12,105) | 2.6% | 13.1% |
| Words never seen in training (4,385) | 5.5% | 26.3% |

If the model answers only when its confidence is at least 0.95, it answers 65% of words and reads 91% of those exactly right (83% of all words are exactly right without that filter).

The earlier quick check on Gujarati had given 12.9% character error and 52.4% word error, a large difference caused by the method, not the model.

**Caveat.** The Gujarati files do not name the writer of each image, so we cannot confirm that the test writers are absent from training. The test score may be optimistic by an unknown amount.

### Kannada (finished)

Best epoch 17 of 17 trained. Stopped by hand after epoch 17, because validation character error had been flat at 1.1% to 1.2% since epoch 13 (the learning rate had been halved twice). 73,517 training, 13,752 validation and 15,730 test images.

| Test split, all 15,730 images | Character error | Word error |
|---|---|---|
| Overall | **1.3%** (95% interval 1.2% to 1.4%) | **8.3%** (7.9% to 8.7%) |
| Words seen in training (9,214) | 1.1% | 6.9% |
| Words never seen in training (6,516) | 1.6% | 10.3% |

If the model answers only when its confidence is at least 0.95, it answers 67% of words and reads 94% of those exactly right (92% of all words are exactly right without that filter).

The earlier quick check on Kannada had given 5.0% character error and 28.3% word error.

**Caveat.** The Kannada files do not name writers, so the test score may be optimistic by an unknown amount. 41.4% of test words never appear in training, which makes this a fairly demanding test of new words, and the model handled them well (10.3% word error).

### Tamil (finished)

Best epoch 8 of 11 trained. Stopped by the early-stopping rule (3 epochs in a row with no improvement of at least 0.05 points): epochs 9, 10 and 11 did not beat epoch 8. 75,736 training, 11,598 validation and 16,184 test images.

| Test split, all 16,184 images | Character error | Word error |
|---|---|---|
| Overall | **1.3%** (95% interval 1.2% to 1.4%) | **9.1%** (8.6% to 9.5%) |
| Words seen in training (10,224) | 1.3% | 9.0% |
| Words never seen in training (5,960) | 1.2% | 9.1% |

If the model answers only when its confidence is at least 0.95, it answers 65% of words and reads 94% of those exactly right (91% of all words are exactly right without that filter).

Unlike Gujarati and Kannada, Tamil reads unseen words about as well as seen ones (9.1% against 9.0% word error), even though 36.8% of its test words never appear in training. The Tamil files, like the others in this layout, do not name writers, so the score may be optimistic by an unknown amount.

### Oriya (finished)

Best epoch 19 of 20 trained. Stopped by hand after epoch 20, because validation character error had been flat at 4.5% to 4.6% since the learning rate was halved at epoch 16. 73,400 training, 11,217 validation and 16,851 test images. Oriya's validation and test archives had unpacked one folder too deep; the images were moved up before training and every labelled image was verified present.

| Test split, all 16,851 images | Character error | Word error |
|---|---|---|
| Overall | **4.8%** (95% interval 4.7% to 5.0%) | **22.9%** (22.2% to 23.5%) |
| Words seen in training (11,706) | 4.4% | 21.3% |
| Words never seen in training (5,145) | 5.8% | 26.5% |

If the model answers only when its confidence is at least 0.95, it answers 60% of words and reads 88% of those exactly right (77% of all words are exactly right without that filter).

New words are only moderately harder than known ones (26.5% against 21.3% word error), although 30.5% of test words never appear in training. The files do not name writers, so the score may be optimistic by an unknown amount.

### Punjabi (finished)

Best epoch 17 of 20 trained. Stopped by the early-stopping rule (3 epochs in a row with no improvement of at least 0.05 points): epochs 18, 19 and 20 did not beat epoch 17. The run was interrupted twice by the computer, once by a Windows restart and once by an overnight sleep, and resumed from its last saved epoch each time, so no completed epoch was lost. 81,042 training, 13,627 validation and 17,947 test images.

| Test split, all 17,947 images | Character error | Word error |
|---|---|---|
| Overall | **4.6%** (95% interval 4.4% to 4.8%) | **17.0%** (16.5% to 17.6%) |
| Words seen in training (13,632) | 2.5% | 10.4% |
| Words never seen in training (4,315) | 11.2% | 38.0% |

If the model answers only when its confidence is at least 0.95, it answers 70% of words and reads 92% of those exactly right (83% of all words are exactly right without that filter).

**Punjabi leans on words it has seen.** Its unseen words (24.0% of the test) have more than four times the character error and almost four times the word error of its seen words. That is the opposite of Tamil, Malayalam and Bengali, which read new words as well as known ones. Punjabi's unseen-word word error (38.0%) is the second highest of the languages tried, after Telugu's (61.9%), so it is a weaker fit for open-vocabulary names such as payees. The files do not name writers, so the score may be optimistic by an unknown amount.

### Bengali (finished)

Best epoch 17 of 17 trained. Stopped by hand after epoch 17: validation character error had stayed at 4.8% to 4.9% since the learning rate was halved at epoch 15, and each further epoch was adding about 0.1 points. 82,554 training, 12,947 validation and 17,574 test images. Bengali was the slowest language to start (42% character error after epoch 1, training loss still above 3), then learned normally.

| Test split, all 17,574 images | Character error | Word error |
|---|---|---|
| Overall | **4.6%** (95% interval 4.5% to 4.8%) | **20.7%** (20.1% to 21.3%) |
| Words seen in training (7,956) | 4.6% | 20.7% |
| Words never seen in training (9,618) | 4.6% | 20.7% |

If the model answers only when its confidence is at least 0.95, it answers 59% of words and reads 89% of those exactly right (79% of all words are exactly right without that filter).

**Bengali's test set is mostly new words: 54.7% of test words never appear in training**, the highest share of any language, and the model reads them exactly as well as the known ones (20.66% against 20.66% word error, equal to the fourth decimal place). That is the strongest evidence so far that the model is reading the letters and not recalling memorised words, which is what payee names need. It also means a word list would help Bengali far less than it helps Telugu. The files do not name writers, so the score may be optimistic by an unknown amount.

### Malayalam (finished)

Best epoch 12 of 15 trained. Stopped by the early-stopping rule (3 epochs in a row with no improvement of at least 0.05 points): epochs 13, 14 and 15 did not beat epoch 12, and validation drifted steadily worse while training loss kept falling. 85,270 training, 11,878 validation and 19,635 test images.

| Test split, all 19,635 images | Character error | Word error |
|---|---|---|
| Overall | **1.6%** (95% interval 1.6% to 1.7%) | **11.7%** (11.2% to 12.2%) |
| Words seen in training (14,409) | 1.7% | 12.4% |
| Words never seen in training (5,226) | 1.3% | 9.7% |

If the model answers only when its confidence is at least 0.95, it answers 49% of words and reads 95% of those exactly right (88% of all words are exactly right without that filter).

Malayalam is the third language, after Kannada and Tamil, to reach about 1.5% character error. Its unseen words read at least as well as its seen ones (9.7% against 12.4% word error), even though 26.6% of its test words never appear in training. The files do not name writers, so the score may be optimistic by an unknown amount.

### Telugu (finished)

Best epoch 16 of 17 trained. Stopped by hand after epoch 17: validation character error had stayed between 8.7% and 9.3% since epoch 13 (the learning rate had been halved twice), and epoch 17 was worse than epoch 16. 80,637 training, 19,980 validation and 17,898 test images.

| Test split, all 17,898 images | Character error | Word error |
|---|---|---|
| Overall | **11.0%** (95% interval 10.8% to 11.2%) | **63.7%** (63.0% to 64.3%) |
| Words seen in training (15,779) | 10.8% | 63.9% |
| Words never seen in training (2,119) | 12.8% | 61.9% |

If the model answers only when its confidence is at least 0.95, it answers 49% of words and reads 53% of those exactly right (36% of all words are exactly right without that filter).

**Telugu is the weakest result so far, apart from Hindi's strictest test.** Two points stand out:
- Word error (63.7%) is very high next to character error (11.0%): Telugu words are long with many joined letters, so one wrong letter spoils a whole word.
- The test score (11.0%) is worse than the best validation score (8.7%). The gap is about 2.3 points and cannot be explained by unseen words, since only 11.8% of test words are new. The Telugu files do not name writers, so we cannot tell whether the test writers differ from those in validation and training, which would explain it. Treat the 8.7% validation figure as optimistic and 11.0% as the number to quote.

Telugu's character set is mid-sized (87 characters, against 79 for Gujarati, 83 for Kannada, 72 for Tamil and 108 for Hindi), so the size of the alphabet alone does not explain the result. It also has only 11 writers. It is a candidate for a bigger model or more writer variety, not just more epochs.

**What the errors look like (analysis of the 17,898 saved test predictions, 2026-11-30).**
- It is not a spelling-form problem: normalising the Unicode form of the answers and predictions does not change the word error at all.
- It is not a length problem: none of 3,000 sampled test images has an answer that needs more output steps than the model has. (27% of images are squeezed by the 320-pixel width cap, which may still cost detail.)
- **66% of the wrong words differ from the answer by exactly one character, and the dominant mistake is an added vowel mark.** About 7,400 edits insert a vowel sign or joining mark that is not in the answer (*i* 2,579 times, *u* 2,119, the joining mark 915, *oo* 761, *ee* 573, *ii* 455); deletions are rare.
- Looking at examples, the handwriting is legible and the answers are correct. The model adds a trailing *i* after words ending in a big looped consonant (for example ద or ల), with over 90% confidence, because the natural curl on those letters resembles the arc of the real *i* sign. This is a limit of a small model reading cursive at 64 pixels of height, not noisy labels.
- **Indicative effect of a word list.** 88% of Telugu test words also appear in the training word list. With one fixed rule, chosen in advance and not tuned on the test set (if a prediction is not a training word and exactly one training word is one edit away, use that word), the test word error falls from 63.7% to 28.3% (6,384 words fixed, 51 broken). This applies where the vocabulary is closed or largely known, as in this dataset and in amounts in words. It would help much less for open-vocabulary names, so it is not a general fix. A proper version would be built with tests and its settings chosen on validation data.

### Hindi (finished)

Best epoch 15 of 16 trained. Stopped by hand after epoch 16, because validation character error had been flat at 8.1% to 8.4% since epoch 13 and epoch 16 was worse than epoch 15. 69,853 training, 12,708 validation and 12,869 test images.

| Test split, all 12,869 images | Character error | Word error |
|---|---|---|
| Overall | **6.8%** (95% interval 6.6% to 7.0%) | **26.7%** (26.0% to 27.5%) |

If the model answers only when its confidence is at least 0.95, it answers 53% of words and reads 86% of those exactly right (73% of all words are exactly right without that filter).

The earlier quick check on Hindi had given 21.1% character error and 63.4% word error.

**This is the strictest test of the three.** Hindi is the one language where writers are identifiable (7 train, 2 validation, 3 test, none shared between splits), so the test measures reading **new handwriting**. Every test word also appears in training (0% unseen words), so the seen/unseen split does not apply. Even so, Hindi's error is about twice Gujarati's and five times Kannada's, which fits the explanation that only 7 training writers limit how well the model generalises to new hands. The test score (6.8%) is better than the validation score (8.1%) because the 3 test writers happen to be easier than the 2 validation writers; with so few writers, scores swing with who is in the split.

The Hindi folder was found damaged on 2026-11-27 (all test images and most validation images missing, cause unknown) and was re-extracted from the original archive, verified complete, before use.

### Other languages

Urdu, the last of the ten, is on hold part-trained (4 Dec 2026), so it has no result. Two data problems were found and fixed on the way: Oriya's validation and test images had unpacked one folder too deep, and about 15 Urdu label rows use a space instead of a tab.

## Superseded: quick pipeline checks (2026-11-23 and 2026-11-24)

Same small CRNN, 3,000 steps of 32 images (about 1.3 passes), scored on 1,000 validation images only. Do not quote these figures.

| Run | Character error | Word error | Test setting |
|---|---|---|---|
| Kannada, 3,000 steps | 5.0% | 28.3% | unseen words (writers not identifiable) |
| Hindi, 3,000 steps | 21.1% | 63.4% | unseen writers (7 train, 2 val, 3 test writers; no writer in two splits) |

The Hindi figure is the only one that measured new handwriting, and it was poor: a model trained on 7 writers reads new writers badly. That conclusion is likely to stand for Hindi until the proper Hindi run reports.

## What these results do and do not show

- **The pipeline works** and, trained properly, reads held-out word images far better than the quick checks suggested.
- **New words are about twice as hard as known words** (Gujarati: 26.3% against 13.1% word error), so more varied words and writers would help most.
- **Not cheque accuracy.** These are clean word images from a few writers, not cheque crops with stamps, ruled lines, mixed ink and varied scans. A person must still read names the model is unsure of.
- **One seed.** No repeat runs yet.
- **No comparison with large vision models.** That is the bake-off (`docs/research/ocr-bakeoff-plan.md`), which needs a GPU host.

## Next steps

1. Finish the proper runs for all ten languages (`docs/research/indic-htr-all-languages-plan.md`). On this CPU a language takes about 10 to 20 hours.
2. Move to a GPU host for longer runs and the model comparison; the pipeline already takes a device setting.
3. Get the authors' permission to use the data in a product, or keep it to research.
4. Marathi: the IIIT camera-captured dataset (IIIT-Indic-HW-UC) includes Marathi, but no working download was found (its project page is gone and the ICDAR 2025 download links return 404); an email to the authors is drafted. Collecting writing sheets from real writers is the fallback.
5. Collect cheque-style handwriting from many writers: for payee names the number of writers matters more than the number of images.
6. Repeat with several seeds before quoting any figure.

## Reproduce

```
python scripts/htr_research/train_full.py --root <dataset> --layout <ids|text|gt> --out-dir <run folder> \
  --max-epochs 30 --patience 4 --lr 0.001 --batch-size 32 --seed 1 --height 64 --max-width 320 --workers 6
```

A run resumes from its last finished epoch if interrupted (`--fresh` starts over). Result files are kept outside the repository.

## Word-list correction: Telugu and Hindi (4 Dec 2026)

A recognised word that is not a training word is replaced by a training word one edit away (the most common one
if several; none if tied). The setting was chosen on the validation split and applied once to the saved test
predictions. No retraining. Script: `scripts/htr_research/lexicon.py`.

| Language | Word list | Word error before | After | Words fixed | Words broken |
|---|---|---|---|---|---|
| Telugu | 11,737 | 63.7% | 27.9% | 6,471 | 68 |
| Hindi | 9,539 | 26.7% | 14.2% | 1,613 | 0 |

- Telugu test words **in** the list (15,779): 63.9% to 22.9%. Words **not** in the list (2,119): 61.9% to 65.1%,
  that is, correction helps nothing there and breaks 68.
- Every Hindi test word is in the list, so the Hindi figure says nothing about new words.
- Sampling margin on the "after" figures is under 1 point (95%); the real uncertainty is larger because words from
  one writer are not independent.
- Use only where the vocabulary is closed, such as amounts in words (which would need its own list). Do not use for
  payee or person names. These are not cheque images, so this is not cheque accuracy.
- Hindi still has only 7 training writers; more writers is the next lever there.

## Image-based word scoring: Telugu and Hindi (4 Dec 2026)

Training words within two edits of the model's reading are each scored against the image with the model's own CTC
loss, and the best replaces the reading. Setting chosen on validation. Script: `scripts/htr_research/rescore.py`.

| Language | Words wrong: model alone | Spelling match | Image scoring | Fixed | Broken |
|---|---|---|---|---|---|
| Telugu | 63.7% | 27.9% | 15.1% | 8,770 | 76 |
| Hindi | 26.7% | 14.2% | 5.5% | 2,726 | 0 |

- Telugu words in the list: 8.3% wrong. Words not in the list: 61.9% before, 65.5% after (76 broken).
- Every Hindi test word is in the list, so Hindi says nothing about new words.
- The test split has now been read twice for correction methods (spelling match, then image scoring).
- Closed vocabularies only; not for names. Not cheque accuracy.
