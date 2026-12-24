# Related work: text of the draft's Related work section

Written on 2026-12-24 for #916. This is the related-work section as standalone
text. It replaced the `\open{...}` paragraph in `main.tex` on 2026-12-24, after
#925 merged, and the Related work section of the draft is now its LaTeX form.
Keep the two in step: a change to one is a change to the other. How the text
was applied, and where the draft differs from it, is recorded under
"Corrections this text makes to the draft, and their status" below.

Rule from `BRIEF.md`: the paper cites only what has been read. So the prose
below cites only works read in full. Works known only by title or abstract are
listed at the end, each with the sentence it would support. They are not to be
cited until they have been read.

A sentence that says "we found none" is a statement about the search recorded
in [`search-log.md`](search-log.md), with the limits listed there. The prose
opens by saying how far that search went, and it keeps open, by name, the
topics whose works have not been read in full.

## Prose

The citations are written as author and year. The keys of the works in
`refs.bib` are given in the next section.

### Opening of the section

The works in this section were read in full. Where we say that nothing was
found, the statement covers a search of arXiv, OpenAlex, Crossref and GitHub
made on 24 December 2026. DBLP, Semantic Scholar, IEEE Xplore, Google Scholar,
the ACM Digital Library and Web of Science could not be searched.

### Train large and compress, or train small

Two published results disagree, at sizes far above ours. Li et al. (2020)
train Transformers of three to twenty-four layers and compress each one after
training, by quantising its weights to four to eight bits and by removing the
smallest weights in steps, with further training after each step. A large
model loses less accuracy than a small one at the same memory, so a model
trained large and compressed hard is more accurate than one trained small and
compressed lightly. The smallest model in their compression plots, counted by
weights, has twelve layers and a hidden width of 256, about twenty million
weights by our count. Their result weakens when data is scarce: with one
percent of the pretraining data, the largest models lose their advantage.

Liu et al. (2018) find the opposite for convolutional networks. When whole
channels are pruned, fine-tuning the pruned network does no better than
training the same architecture from random weights, given as many epochs, or
as much computation, as the large model's training. They also show where the
large model still earns its keep. The architecture that pruning finds can be
better than one pruned evenly: on VGG it reaches an accuracy with five times
fewer parameters. On ResNet and DenseNet it is not. And when single weights
are pruned to 95 percent sparsity, or on ImageNet, fine-tuning the pruned
network can win.

### The comparison at kilobyte sizes

The comparison has been made at a size near ours, in bytes of parameters, and
the small model trained directly won. Bonsai (Kumar et al., 2017) trains one
shallow tree under a limit on the number of non-zero weights. It compares that
tree with methods which train a large ensemble or network first and prune it
afterwards, and is more accurate than all of them at every model size the
authors tried. Its largest gains are below two kilobytes on its binary
datasets, and it runs on an 8-bit microcontroller with models of 300 to 500
bytes. One result inside its own training points the other way: initialising
the tree with 300 steps of unconstrained training and then thresholding gains
up to 1.5 percent in accuracy. ProtoNN (Gupta et al., 2017) trains a
nearest-neighbour model under the same kind of limit, reaches the same result
from two to sixteen kilobytes, and argues for imposing the size limit during
training rather than by pruning afterwards.

Three things keep our question open. In both papers the budget counts
parameters only. The program that evaluates them is not counted, and we pay
for ours from the same 512 bytes. The pruned tree baselines in both papers
split on one input at a time, where Bonsai's nodes combine inputs, so part of
their loss may come from the kind of split and not from pruning. And their
results are single numbers at each size, with time in milliseconds on one
board.

Kızılateş (2026) comes closest to our setting without asking our question. A
small recurrent network is compressed in steps to 566 bytes of weights and run
on a 16-bit microcontroller with 512 bytes of RAM and no multiplier. There is
no arm that trains the small network directly. The deployed program is compared
with its model by predicted class on the 3,399 test windows, and all agree for
the model put on the chip. Its activations come from look-up tables, so the
program is close to the model and not equal to it. The paper also measures how
long the answer takes to settle, a median of 74 samples, but has no rule for
deciding early.

### Changing the form of the model

A third line of work changes what the small model is, not only how big it is.
Frosst and Hinton (2017) train a decision tree of chosen depth on a network's
softened outputs. The tree classifies better than one of the same depth trained
on the labels, 96.76 against 94.45 percent on MNIST, and worse than the network
that taught it. It is not small. Each internal node holds one weight per input,
which is about 200,000 weights for that tree, by our count. And the tree is
trained to a size fixed in advance. It is not read out of the network.

doubleAI (2026) does read things out of a network. It brings a
19-million-parameter network down in eleven steps to 305,000 parameters, by
pruning, by approximating parts, and in three places by replacing a part
without changing the output. One of the three uses a solver to find the
shortest rules for a table of 84 numbers, and checks the result on 288
development puzzles, not on every input. One step adds hand-written procedures.
The post asks our question in a section called "Why not just train a small
model?", and its answer is thin. The small model it compares against was
trained by other people. Its own distillation is one run, which scored 3.62
percent. And the hand-written procedures are never given to a small model on
their own.

### Naming a protocol

We found no paper or open tool that names a serial-wire protocol from its
edges. In sigrok, the open logic-analyser software (sigrok project, 2022), a
decoder is written for each protocol and the user chooses which to run. Its
UART decoder takes the baud rate as a setting.

### Position of this paper

None of the work above reports a size for the program, gives a decision time
in cycles, pairs the two arms by seed, separates compression from hand-written
rules, or checks the deployed program against its model on every input. Those
are the gaps that the contributions in the Introduction aim at.

### Kept open by name

The draft keeps an `\open{...}` after the paragraphs above. It reads: not yet
covered, because the works found were read only by title or abstract: early
classification of time series and sequential tests; trees and programs read out
of trained networks; formal checking of quantised models. The candidates are
in the last section of this file, each with the sentence it would support.

## Citation keys

| In the prose | Key in `refs.bib` | Note |
|---|---|---|
| Li et al. (2020) | `li2020trainlarge` | Read as arXiv v2. |
| Liu et al. (2018) | `liu2018rethinking` | The entry gives 2018, the arXiv date, as the key and the `BRIEF.md` do. The PDF read is v2 of 5 March 2019, the ICLR 2019 version. |
| Kumar et al. (2017) | `kumar2017bonsai` | |
| Gupta et al. (2017) | `gupta2017protonn` | |
| Frosst and Hinton (2017) | `frosst2017distilling` | |
| doubleAI (2026) | `doubleai2026compression` | |
| Kızılateş (2026) | `kizilates2026fastgrnn` | Entry below. Added to `refs.bib` on 2026-12-24. |
| sigrok project (2022) | `libsigrokdecode` | Added to `refs.bib` on 2026-12-24. The year is that of commit `e556e11`, the last change to the UART decoder file. |

```bibtex
@article{kizilates2026fastgrnn,
  title={From Compression to Deployment: Real-Time and Energy-Efficient {FastGRNN} on Ultra-Constrained Microcontrollers},
  author={K{\i}z{\i}late{\c{s}}, Emre Can},
  journal={arXiv preprint arXiv:2606.17249}, year={2026}}
@misc{libsigrokdecode,
  title={sigrok decode library ({libsigrokdecode})}, author={{sigrok project}},
  howpublished={\url{https://github.com/sigrokproject/libsigrokdecode}}, year={2022},
  note={Commit \texttt{e556e11}, 23 April 2022. {UART} decoder \texttt{decoders/uart/pd.py}, read 24 December 2026}}
```

The count of about twenty million weights is ours. It assumes twelve layers
of the standard Transformer shape at width 256 and RoBERTa's vocabulary. The
paper gives the layer counts and widths but not the vocabulary size.

## To add after reading

Each item gives a work, how far it has been read, and the sentence it would
support. A sentence here is a draft. It may change on reading.

### Early classification and sequential tests

- Wald (1945), *Sequential Tests of Statistical Hypotheses*. Not read; the
  original was not obtained. Sentence: "A sequential test stops as soon as the
  evidence for one class is strong enough."
- *Early classification on time series* (2011, Knowledge and Information
  Systems). Title only. Sentence: "Early classification of time series decides
  from a partial series and is judged on accuracy and on delay."
- The 2017 paper on optimising accuracy and earliness (IEEE TNNLS), and the
  cost-based paper of 2021 (Machine Learning). Titles only. Sentence: "Later
  work writes accuracy and earliness into one loss, or prices a wrong answer
  against a late one."
- The review of 2020 and the survey with a benchmark of 2024. Title and
  abstract. Sentence: "Nine methods have been compared under one protocol."
- *Early and Revocable Time Series Classification* (2021). Abstract. Sentence:
  "A decision can be withdrawn when later samples disagree with it."
- The sequential-probability-ratio-test paper of 2025. Abstract. Sentence: "The
  classical sequential test has been fitted to a finite horizon."
- *Alert* (2025) and the deep-reinforcement-learning paper of 2018. Abstract,
  and title. Sentence: "The rule for when to stop can be learned apart from the
  classifier."
- Adaptive computation time (2016 to 2018). Titles only. Sentence: "A network
  can learn how long to compute for."
- For all of them: "None reports what a decision step costs in instructions or
  cycles."

### Protocol detection

- *State of the art of network protocol reverse-engineering tools* (2017), and
  the five protocol-recovery papers. Titles only. Sentence: "These recover the
  format of a network protocol from packets or from a binary. None names a
  protocol on a wire."
- PDWA-BSD (2026). Abstract. Sentence: "A detector for attacks on serial buses
  decodes a protocol it already knows and studies the waveform around it."
- *Sums* (2024). Abstract. Sentence: "A learned model finds packet structure in
  an unknown radio signal."

### Trees and programs read out of networks

- The 1995 NeurIPS paper and the 1996 Wisconsin thesis on extracting trees
  from trained networks, and three extraction papers of 1999 to 2002. Titles
  only. Sentence: "Trees have been read out of trained networks since 1995."
- *Symbolic knowledge extraction from trained neural networks: a sound
  approach* (2001). Title only. Sentence: "One method proves that its rules
  follow from the network."
- Rectified Decision Trees (2019). Abstract, introduction and the start of the
  method. Sentence: "A tree grown on a teacher's outputs has fewer nodes than
  one grown on the labels." This one bears on the distilled arm, so read it
  before the pilot is analysed.
- The knowledge-distillation decision tree of 2022. Abstract. Sentence: "A
  decision tree can be distilled from a black-box model to explain it."
- Neural-backed decision trees (2020) and the survey of neural trees (2024).
  Titles only. Sentence: "Trees with network nodes are trained as trees, not
  extracted."
- Automated circuit discovery (2023), causal abstraction (2023), the paper on
  faithfulness metrics (2024), and the review of 2024. Titles only. Sentence:
  "Methods exist for finding parts of a network, and whether a found part is
  faithful is debated."
- *Bayesian Program Learning by Decompiling Amortized Knowledge* (2024). Title
  only. Sentence: "Programs have been read out of a trained sampler."
- For all of them: "None reports the size of what was read out in instructions,
  or checks it against the network on every input."

### Checking quantised models

- *Verifying Low-dimensional Input Neural Networks via Input Quantization*
  (2021). Abstract. Sentence: "A network with few inputs has been checked by
  listing every point of a quantised input space." This is the nearest method
  to ours.
- CEG4N (2022). Abstract. Sentence: "A quantisation has been chosen so that
  the network's output does not change, with a proof that it does not."
- QEBVerif (2022). Abstract. Sentence: "The gap between a network and its
  quantised version has been bounded."
- The delta-equivalence paper (2024). Title only. Sentence: "A quantised network
  has been checked to stay within a bound of the original."
- The exact verifiers for one-bit networks (2018 to 2021). Titles only.
  Sentence: "A network with one-bit weights has been checked exactly."
- *Equivalent and Approximate Transformations of Deep Neural Networks* (2019).
  Abstract. Sentence: "Units that are always on, or always off, for any valid
  input have been removed without changing the output."
- Firefly (2026). Abstract. Sentence: "A spiking model has been deployed with
  no difference in predicted labels between training and deployment, and with
  bit-exact integer arithmetic."
- For all of them: "None checks that a program compiled for one processor
  equals its model on every quantised input and state."

## Corrections this text makes to the draft, and their status

The corrections were written on 2026-12-24, before #925 merged. Each one's
status was recorded on 2026-12-24, when they were applied.

1. The draft's related-work paragraph says that Bonsai and ProtoNN "design
   classifiers for devices with about 2 KB of memory". They also ran the
   comparison the paper calls new. The paragraph above says so.
   *Status: applied.* The Related work section of the draft opens its
   paragraph on kilobyte sizes with that comparison. The Introduction says that
   the comparison has been made at that scale, and that the model trained small
   won.
2. The draft does not cite the nearest deployment, arXiv:2606.17249.
   *Status: applied.* The sections on the deployed program and on related work
   cite Kızılateş (2026), and `refs.bib` has the entry.
3. The draft does not say that doubleAI asks its question and answers it
   thinly.
   *Status: applied.* It is the second paragraph on changing the form of the
   model, in the Related work section.
4. The draft's claim 8 should be reworded as proposed in Section 2 of
   `search-log.md`.
   *Status: applied.* Claim 8 in `CLAIMS.md` now has the two sentences proposed
   there, and names its evidence. Its status is "supported, as far as the
   search went".
5. The draft's section on the deployed program opens "Reported accuracy
   usually belongs to a floating-point model, while a different, quantised
   program is what runs."
   The closest works do measure their fixed-point programs. Bonsai, ProtoNN
   and arXiv:2606.17249 each report the accuracy of the program that runs.
   What none of them does is prove that the program equals the model. A
   wording that survives the sources: "Reported accuracy usually belongs to a
   quantised program that was measured on test data, not checked against its
   model."
   *Status: applied, with the sources cited.* The wording proposed here is the
   first sentence of that section. A second sentence cites Bonsai, ProtoNN and
   Kızılateş as the work closest to ours. The paragraph then says "Here the
   program can be checked" where it said "Here the gap can be closed", because
   the gap it named is no longer the one described.

### Where the draft differs from the prose above

Only in form. The prose above was changed on 2026-12-24 so that it and the
Related work section of the draft say the same thing. The changes were:

- The count of Li et al.'s smallest model now says "counted by weights". Their
  compression plots also list a 3-layer model, which is wider, and so larger.
- The Bonsai paragraph carries the result that goes the other way, a gain of up
  to 1.5 percent from unconstrained training before thresholding. The review of
  #937 asked for it. The paragraph also says that the largest gains were on
  binary datasets, as the source does.
- "What this paper adds" is now "Position of this paper". One of its five
  items, "a direct arm given the same choice of inputs as the pruned one", was
  dropped. The study plan does not give the direct arm that choice. It is a
  suggestion for #911, recorded in `search-log.md`, and not a property of this
  paper. The other four are reworded as what the work above leaves undone.
- The section opens with the limits of the search, and ends with the topics
  kept open by name. Replacing the whole `\open{...}` with the earlier text
  would have dropped three topics without saying so.
- In the draft, Liu et al. are dated 2018, as `refs.bib` has them. The prose
  above was changed to match.
