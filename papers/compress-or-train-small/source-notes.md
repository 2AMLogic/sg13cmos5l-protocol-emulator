# Source notes for the compress-or-train-small paper

Notes taken on 2026-12-24 for #916. Each cited source has a note saying what
was read, what it supports, and where the draft says more or less than the
source does. The draft is on the branch of #925 and is not edited here; the
changes are proposals for when that branch merges.

How the sources were read: the PDF text was extracted and read in full, except
where a note says otherwise. Figures were not readable as text, so every number
below comes from a table or a sentence. Notes and links only are kept here, not
copies of the papers.

## Summary

| Source | Read | Verdict on the draft's use of it |
|---|---|---|
| Li et al. 2020, [arXiv:2002.11794v2](https://arxiv.org/abs/2002.11794) | full, 14 pages | Supported. Two additions worth making. |
| Liu et al. 2019, [arXiv:1810.05270v2](https://arxiv.org/abs/1810.05270) | full, 21 pages | Supported. One result bears on the study design. |
| Frosst and Hinton 2017, [arXiv:1711.09784v1](https://arxiv.org/abs/1711.09784) | full, 8 pages | Supported. The tree is not small and is worse than its teacher. |
| Kumar et al. 2017, Bonsai, PMLR 70 | full, 10 pages | The draft says less than the source. It already ran our comparison. |
| Gupta et al. 2017, ProtoNN, PMLR 70 | full, 10 pages | The draft says less than the source. It already ran our comparison. |
| doubleAI 2026, web page | full text, about 4,500 words | Partly supported. "Exact equivalents" overstates. |

Two works found by the search are close enough to need the same notes. They are
in the last section.

## Li et al. 2020, "Train Large, Then Compress"

**What was read.** arXiv:2002.11794v2, 23 June 2020, the ICML 2020 version.
The whole PDF, appendices included.

**What it supports in the draft.** The abstract and Sections 4 and 5.3 support
"large Transformers tolerate pruning and quantisation better than small ones,
and recommend training large and then compressing". The compression is applied
after training. It is uniform quantisation to 4, 6 or 8 bits, and magnitude
pruning in steps of 15 percent with further training after each step.

**What the draft leaves out.**

- The result depends on how much data there is. With the pretraining data cut
  to 1 percent, the largest models overfit and lose their advantage
  (Section 5.1). That is a published reason to expect a different answer for a
  small task.
- The authors chose not to use distillation, because of its training cost and
  its loss of accuracy (footnote 3). So their "compress" is pruning and
  quantisation only.
- Their RoBERTa models have 3 to 24 layers and hidden widths of 256 to 1,536.
  The draft's "thousands of times larger" is true and understated.

**Change proposed.** None to the sentence cited. Add the dependence on data
size where the Introduction says why the answer may differ here.

## Liu et al. 2019, "Rethinking the Value of Network Pruning"

**What was read.** arXiv:1810.05270v2, 5 March 2019, the ICLR 2019 version.
The whole PDF. Appendix G is tables of sparsity patterns and was skimmed.

**What it supports in the draft.** The abstract and Sections 4.1 and 4.2
support "for the structured pruning methods they examined, the pruned network
does no better than the same architecture trained from random weights". The
networks trained from scratch get the same number of epochs as the large
model, or a longer schedule that matches its computation. On ImageNet the
longer schedule is twice the epochs, which is less computation.

**What the draft leaves out.**

- The architecture that pruning finds can be worth keeping. On VGG it reaches
  an accuracy with five times fewer parameters than pruning every layer by the
  same percentage. On ResNet and DenseNet it is no better (Section 5).
  "The same architecture" therefore gives the small model something that the
  large model found. Our direct arm has to be given a comparable choice of
  inputs, or it is a weak baseline.
- The finding is not uniform. With 95 percent of single weights removed,
  fine-tuning can win, and on ImageNet it is mostly better (Section 4.3).
- Each CIFAR result is a mean over five seeds. ImageNet results are single
  runs.

**Change proposed.** None to the sentence cited. A sentence on the value of
the pruned architecture would make the "direct with rules" control easier to
justify.

## Frosst and Hinton 2017, "Distilling a Neural Network Into a Soft Decision Tree"

**What was read.** arXiv:1711.09784v1, 27 November 2017. The whole PDF.

**What it supports in the draft.** The abstract and Section 4 support "a tree
taught by a network can beat a tree taught by the data". A tree of depth 8
reaches 96.76 percent on MNIST when trained on the network's softened outputs,
against 94.45 percent when trained on the labels. The network itself reaches
99.21 percent.

**What the draft leaves out.**

- The tree is worse than the network that taught it. The authors say so in
  their conclusion.
- The tree is not a small model. Each internal node holds one learned weight
  per input dimension, 784 for MNIST. A tree of depth 8 has 255 internal
  nodes, which is about 200,000 weights by our count.
- The tree is not extracted from the network. Its depth is chosen first and it
  is then trained by gradient descent on the network's outputs. Its splits are
  not aligned with the input axes.
- The motive is explainability. Size is not claimed.

**Change proposed.** Add that the tree is trained rather than extracted, and
that it stays below its teacher.

## Kumar et al. 2017, Bonsai, "Resource-efficient Machine Learning in 2 KB RAM for the Internet of Things"

**What was read.** The PMLR version, PMLR 70, pages 1935 to 1944. The whole
PDF. The supplementary material that the paper links to was not read.

**What it supports in the draft.** "2 KB-class classifiers" is correct: it
runs on an Arduino Uno with 2 KB of RAM.

**Where the draft says less than the source.** The related-work paragraph
presents Bonsai as a classifier built for a small device. Bonsai also ran the
comparison this paper calls new, at its own size.

- Bonsai is a single shallow tree trained directly under a limit on the number
  of non-zero parameters.
- Its baselines include methods that train a large model first and prune it:
  pruned boosted-tree ensembles (Dekel et al. 2016), pruned random forests
  (Nan et al. 2016) and network pruning after Han et al. (2016).
- It reports higher accuracy than every baseline "for all model sizes", with
  the largest gains from 0 to 2 KB on its binary datasets (Section 5).
- Table 5 gives deployed models of 0.30 to 0.50 KB on the Arduino Uno, with
  accuracy, prediction time in milliseconds and energy in millijoules.
- Its related-work section describes the usual alternative as training an
  ensemble for accuracy and then pruning it to the budget. It says that this
  leads to poor accuracy.
- Inside Bonsai's own training there is a small result the other way. Starting
  from 300 unconstrained steps and then thresholding gains up to 1.5 percent
  (Section 4).

**Why our question is still open after Bonsai.**

- Its budget counts parameters. The program that evaluates them is not counted.
- Its pruned tree baselines split on one feature at a time. Bonsai's nodes do
  not. Part of the baselines' loss may come from that, not from pruning.
- Time is wall-clock on one board. There are no exact cycle counts.
- Results are single numbers per size. There are no paired seeds or intervals.
- The fixed-point model is measured separately. It is not checked against the
  trained model.

**Change proposed.** Replace the first two sentences of the related-work
paragraph. The text is in `related-work.md`.

## Gupta et al. 2017, ProtoNN, "Compressed and Accurate kNN for Resource-scarce Devices"

**What was read.** The PMLR version, PMLR 70, pages 1331 to 1340. The whole
PDF. The appendix with the proof and the dataset table is not in that PDF and
was not read. The values in its Figure 4 are in a figure and were not read.

**What it supports in the draft.** "2 KB-class classifiers" is correct.

**Where the draft says less than the source.** The same point as for Bonsai.

- ProtoNN is trained directly with limits on the number of non-zero
  parameters. The paper argues for imposing the limit during training rather
  than by pruning afterwards.
- It compares against BudgetRF, Decision Jungle, LDKL, Tree Pruning, GBDT,
  Budget Prune and NeuralNet Pruning at 2 to 16 kB, and finds ProtoNN more
  accurate on every dataset, most clearly at 2 kB.
- On an Arduino Uno it compares a 2 kB model with three baselines on
  prediction time and energy.

**Why our question is still open after ProtoNN.** The same five reasons as for
Bonsai. One more applies to the deployed program: the integer version for the
Arduino uses one-byte residuals and a stored table of exponentials, and "loses
only a little accuracy". It is an approximation of the model, measured rather
than checked.

**Change proposed.** See `related-work.md`.

## doubleAI 2026, "Compression and Mechanistic Intervention"

**What was read.** The whole text of the
[page](https://www.doubleai.com/research/compression-and-mechanistic-intervention),
dated 22 December 2026, including its footnotes. The figures were not
readable. `CLAIMS.md` records that the first half had been read before.

**What it supports in the draft.** "Replaces parts of a trained network, one
at a time, with exact or cheaper equivalents" is fair. A 19-million-parameter
network is brought down in eleven steps to 305,203 parameters, and its score
falls from 83.88 to 74.38 percent.

**Where the draft says more than the source.** `CLAIMS.md` gives its use as
"stepwise replacement of parts by exact equivalents". Most steps approximate.

- Three replacements leave the output unchanged: a rank-14 factorisation, an
  attention head written as a histogram over tokens, and three rules for a
  switch table of 84 numbers. The rules were found by an SMT solver, and their
  effect was checked on 288 development puzzles, not on every input.
- The other steps approximate. They prune units, fit a polynomial, remove 94
  percent of weights and retrain, and quantise weights into shared codes.
- One step adds hand-written procedures such as flood fill.

**What the draft leaves out.** The post has a section called "Why not just
train a small model?", which is this paper's question. Its evidence is thin.

- The small model is not trained by the authors. They cite the best published
  model under a million parameters, at 41.5 percent, trained by others.
- Distillation is one run. A 300,000-parameter student matched its teacher's
  top choice on 94 percent of symbols and scored 3.62 percent. No seeds.
- The final model contains the hand-written procedures. There is no test of a
  small model given the same procedures. That is the control in contribution 2
  of our draft.

**Change proposed.** In `CLAIMS.md`, change "exact equivalents" to "exact or
approximate equivalents, plus hand-written procedures". In the related work,
describe the "why not train small" section and its limits.

## Two works found by the search

### Kızılateş 2026, arXiv:2606.17249v1

**What was read.** arXiv:2606.17249v1, 15 June 2026. The whole PDF, 11 pages.
A single-author preprint. The code is public under Apache 2.0.

**What it does.** A small recurrent network, FastGRNN, is compressed in steps
to 566 bytes of weights. It runs on an MSP430G2553, which has 16 KB of flash,
512 bytes of SRAM and no multiplier, and on an Arduino Uno. The task is
recognising six activities from a phone's accelerometer, in windows of 128
samples.

**Why it matters to us.**

- It is the same byte scale, on a part with no multiplier.
- It compresses a trained model in steps. It has no arm that trains the small
  model directly, so it does not answer our question.
- Its check of the deployed program compares predicted classes on the 3,399
  test windows. All agree for the model it put on the microcontroller. Across
  five seeds, 99.91 to 100 percent agree in a copy of its C code run on a host.
  Its look-up tables approximate the network's activations. The program is
  close to the model, not equal to it.
- Time is wall-clock: 9.21 ms per sample on the Arduino and 13 ms on the
  MSP430, against a 20 ms budget.
- It reports five seeds with standard deviations, and names the lack of paired
  significance tests as a limitation.
- It measures how long the network's answer takes to settle: a median of 74
  samples. There is no rule for deciding early.

### Bai et al. 2019, arXiv:1903.05965v2, "Rectified Decision Trees"

**What was read.** The abstract, the introduction, the related work and the
start of Section 3. The results tables were not read.

**What it does.** A classical decision tree is grown using labels that mix the
true label with a teacher's output. The abstract reports fewer nodes than a
tree grown on the labels alone, at similar accuracy. It bears on our
"distilled" arm. It is not cited until it has been read in full.
