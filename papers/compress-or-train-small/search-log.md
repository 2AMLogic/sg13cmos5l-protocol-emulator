# Search log for the compress-or-train-small paper

Search run on **2026-12-24** for #916, before any training compute was spent.
It records what was asked, where, what came back, and what was kept or
dropped, so that it can be repeated. The notes on each cited source are in
[`source-notes.md`](source-notes.md). The text they support is in
[`related-work.md`](related-work.md) and in the Related work section of the
draft, which were brought into line with each other on 2026-12-24.

## 1. Scope and method

- **In scope:** papers and open-source tools, as `BRIEF.md` says. Patents
  were not searched.
- **Services:** arXiv, OpenAlex, Crossref and GitHub, through their public
  APIs. Each query asked for the top few results by relevance.
- **Not searched:** DBLP returned a bot-check page on both of its queries
  and Semantic Scholar refused both requests with HTTP 429. Google Scholar,
  IEEE Xplore, the ACM Digital Library and Web of Science accept no
  automated client, so they were not searched. A person with library access
  should repeat the queries in topics A and C there.
- **The two Semantic Scholar attempts are not in the stored hits.** They were
  not made through `tools/litsearch.py`, which has no Semantic Scholar
  service, so the script's rule that a refused request shows in the log did not
  cover them. Their queries were not recorded; the only trace of them is the
  sentence above, a gap noted by the review of #937. The DBLP refusals are
  in the stored file, each with its query.
- **Depth:** titles and abstracts, except for the works marked *read in full*
  below.
- **Not chased:** the works named in the reference lists of the sources read in
  full were not themselves searched for or read. The few that matter are
  listed at the end of topic A.
- **Totals:** the "reported" column is the service's own hit count. For arXiv
  it is exact. For OpenAlex, and especially Crossref, it is a fuzzy count of
  everything that matches any word, so a large number says nothing about how
  many results were relevant.
- **Stored hits:** [`search-hits-2026-12-24.jsonl`](search-hits-2026-12-24.jsonl)
  holds every query and the titles, years and identifiers it returned,
  without abstracts.

80 queries were run: 77 returned results and 3 were refused
(2 dblp, 1 github).
By service, the successful ones were 32 on arxiv, 3 on crossref, 9 on github, 33 on openalex.
A few results were read past the abstract. These are marked in the tables.

## 2. Decision on claim 8

`CLAIMS.md` says: "No earlier work compares these two at a few hundred
instructions."

**Answer: partly.** In its exact words it stands. In substance the comparison
has been made at this size, counted in bytes of parameters, and training the
small model directly won.

| Question | Answer | Closest work |
|---|---|---|
| Has anyone compared training small with training large and compressing, below a few kilobytes? | Yes | Bonsai and ProtoNN (2017). Both beat pruned-large baselines at matched model size. Bonsai deployed models of 0.30 to 0.50 KB. |
| Has anyone compressed a model in steps to about 500 bytes and run it on a microcontroller without a multiplier? | Yes, without the train-small arm | arXiv:2606.17249 (2026). 566 bytes of weights on an MSP430G2553. |
| Has anyone asked the question and given the small model the same data and tuning? | No, not at this size | doubleAI (2026) asks it at 305,000 parameters with a comparison to other groups' models and one distillation run. |
| Has anyone done it where the budget is instruction words and includes the code? | Not found | None. Bonsai, ProtoNN and arXiv:2606.17249 count parameters only. |
| With exact cycle counts, or a time-against-accuracy measure for a decision taken as samples arrive? | Not found | Closest: arXiv:2606.17249 reports milliseconds and a settling time with no stopping rule. |
| With the small model paired by seed, given equal tuning and reported with intervals? | Not found | arXiv:2606.17249 uses five seeds and names the lack of paired tests as a limitation. |
| With a control that separates compression from hand-written rules? | Not found | doubleAI adds hand-written procedures with no such control. |
| With the deployed program checked against its model on every quantised input and state? | Not found | Closest: class agreement on test windows (arXiv:2606.17249), and enumeration over a quantised input space for the ACAS Xu networks (arXiv:2108.07961, abstract read). |

The same answer was posted on #909 on 2026-12-24. It was applied to
`CLAIMS.md` and to the draft on the same day: claim 8 has the two sentences
below, and the Related work section of the draft is written to assert no more
than they do.

**Proposed wording for claim 8.** No earlier work that we found compares
training a small model with training a large one and compressing it where the
budget is counted in instruction words with the code included, or reports exact
cycle counts, or checks the deployed program against its model on every input.
Below a few kilobytes, counted in bytes of parameters, the comparison has been
made and favours training the small model directly. The evidence is this
search, on the services in Section 1.

**What the search changes for the study.**

- The published result at byte scale is against claim 1 as worded. The pilot
  should be ready for "no difference", or for the direct model winning.
- Liu et al. (Section 5) find that the architecture pruning discovers can be
  worth keeping. The direct arm needs a comparable choice of inputs, or it is
  a weak baseline.
- The related-work paragraph of the draft describes Bonsai and ProtoNN only as
  classifiers built for small devices. They ran the comparison first.

The first and third of these were applied to the draft on 2026-12-24. The
second is a change to the study design, and it is left for #911.

## 3. Queries by topic

Each row is one request. "n/a" marks a request the service refused.

```sh
python3 papers/compress-or-train-small/tools/litsearch.py \
    --topic <topic> --service <service> --n 8 --date YYYY-MM-DD \
    --out hits.jsonl 'query as written below' ...
```

### A. Classifiers of a few hundred bytes or instructions

The first question: has anyone trained a small model against a large one and compressed it, at a size near ours?

| Service | Query | Reported | Returned | Status |
|---|---|---|---|---|
| openalex | `tiny machine learning microcontroller kilobyte classifier` | 531 | 8 | ok |
| openalex | `resource-efficient machine learning 2 KB RAM internet of things` | 7319 | 8 | ok |
| openalex | `sub-kilobyte neural network` | 2423 | 8 | ok |
| openalex | `network pruning versus training small model from scratch` | 24683 | 8 | ok |
| openalex | `knowledge distillation microcontroller tiny model kilobyte` | 250 | 8 | ok |
| openalex | `learning certifiably optimal rule lists` | 1343 | 8 | ok |
| openalex | `compact decision tree size constraint optimal sparse decision tree` | 43057 | 8 | ok |
| arxiv | `all:"sub-kilobyte" OR all:"sub-kB" OR all:"sub-KB"` | 2 | 2 | ok |
| arxiv | `all:"few hundred bytes" AND all:classif*` | 1 | 1 | ok |
| arxiv | `abs:"model size" AND abs:"bytes" AND abs:microcontroller` | 2 | 2 | ok |
| arxiv | `abs:"code size" AND abs:"neural network" AND abs:microcontroller` | 1 | 1 | ok |
| arxiv | `abs:"program size" AND abs:classif* AND abs:budget` | 1 | 1 | ok |
| arxiv | `ti:"pruning" AND ti:"from scratch"` | 6 | 6 | ok |
| arxiv | `abs:"differentiable logic gate networks"` | 22 | 8 | ok |
| arxiv | `abs:"Bonsai" AND abs:"ProtoNN"` | 1 | 1 | ok |
| arxiv | `abs:"MLPerf Tiny" OR abs:"MicroNets"` | 26 | 6 | ok |
| arxiv | `abs:FastGRNN OR abs:"FastGRNN"` | 7 | 6 | ok |
| arxiv | `abs:"MCUNet" AND abs:"SRAM"` | 5 | 5 | ok |
| arxiv | `abs:"knowledge distillation" AND abs:"decision tree"` | 12 | 6 | ok |
| arxiv | `abs:"few-shot" AND abs:"program" AND abs:"instructions" AND abs:classif* AND abs:"budget"` | 0 | 0 | ok |
| arxiv | `abs:"Kolmogorov" AND abs:"program synthesis" AND abs:"sample efficiency"` | 0 | 0 | ok |
| dblp | `tiny machine learning kilobyte` | n/a | n/a | JSONDecodeError: Expecting value: line 1 column 1 (char 0) |
| dblp | `pruning training from scratch comparison` | n/a | n/a | JSONDecodeError: Expecting value: line 1 column 1 (char 0) |

### B. Early classification of time series and sequential tests

Deciding as samples arrive, and tests that stop when sure.

| Service | Query | Reported | Returned | Status |
|---|---|---|---|---|
| openalex | `early classification on time series` | 2704218 | 8 | ok |
| openalex | `early classification of time series cost` | 1263251 | 8 | ok |
| openalex | `sequential probability ratio test classification stopping rule` | 34462 | 8 | ok |
| openalex | `early exit neural network confidence adaptive computation time` | 24128 | 8 | ok |
| openalex | `early decision making time series reinforcement learning` | 257663 | 8 | ok |
| openalex | `early classification time series survey` | 1375380 | 8 | ok |
| arxiv | `abs:"early classification" AND abs:"time series" AND abs:cost` | 4 | 4 | ok |
| arxiv | `abs:"sequential probability ratio test" AND abs:"neural"` | 6 | 6 | ok |
| arxiv | `abs:"learning to stop" OR abs:"adaptive computation time"` | 51 | 6 | ok |
| arxiv | `ti:"sequential tests of statistical hypotheses"` | 1 | 1 | ok |
| openalex | `sequential tests of statistical hypotheses Wald` | 20362 | 5 | ok |
| openalex | `cost-based early classification time series ECONOMY` | 414338 | 5 | ok |

### C. Protocol detection

Naming a protocol from its signal. Papers and open-source tools only.

| Service | Query | Reported | Returned | Status |
|---|---|---|---|---|
| openalex | `automatic identification serial bus protocol logic analyzer` | 1306 | 8 | ok |
| openalex | `protocol identification industrial control system bus` | 65287 | 8 | ok |
| openalex | `serial protocol recognition machine learning logic analyzer` | 1645 | 8 | ok |
| openalex | `protocol reverse engineering format inference` | 43000 | 8 | ok |
| openalex | `UART baud rate detection` | 3743 | 8 | ok |
| openalex | `protocol classification embedded bus CAN I2C SPI identification` | 616 | 8 | ok |
| github | `serial protocol detection logic analyzer` | 0 | 0 | ok |
| github | `protocol auto-detect logic analyzer decoder` | 1 | 1 | ok |
| github | `bus protocol identification waveform` | 0 | 0 | ok |
| github | `sigrok protocol decoder` | 87 | 6 | ok |
| github | `UART I2C SPI auto detect` | 0 | 0 | ok |
| github | `logic analyzer auto detect protocol in:name,description,readme` | n/a | n/a | HTTPError: HTTP Error 403: rate limit exceeded |
| github | `protocol identification serial in:name,description` | 1 | 1 | ok |
| github | `bus pirate in:name` | 159 | 6 | ok |
| github | `identify serial protocol in:readme` | 55299 | 6 | ok |
| github | `protocol decoder library in:name,description` | 188 | 6 | ok |
| arxiv | `abs:"protocol identification" AND abs:serial` | 0 | 0 | ok |
| arxiv | `abs:"protocol fingerprinting" OR abs:"bus identification"` | 4 | 4 | ok |
| arxiv | `abs:"protocol recognition"` | 5 | 5 | ok |
| arxiv | `abs:"logic analyzer" AND abs:"deep learning"` | 0 | 0 | ok |
| arxiv | `abs:"protocol detection" AND abs:(embedded OR CAN OR UART OR "serial bus")` | 8 | 6 | ok |
| crossref | `automatic identification of serial bus protocol from signal` | 11248959 | 6 | ok |
| crossref | `protocol identification logic analyzer machine learning` | 4467235 | 6 | ok |
| crossref | `automatic protocol recognition serial communication` | 2545265 | 6 | ok |

### D. Extracting trees or programs from trained networks

Turning a trained network into a tree, rules or a program.

| Service | Query | Reported | Returned | Status |
|---|---|---|---|---|
| openalex | `distilling neural network into decision tree` | 34329 | 8 | ok |
| openalex | `extracting decision tree from trained neural network` | 368359 | 8 | ok |
| openalex | `decompiling neural network program synthesis` | 551 | 8 | ok |
| openalex | `mechanistic interpretability circuit discovery transformer` | 6164 | 8 | ok |
| openalex | `neural network to symbolic program extraction rules` | 34268 | 8 | ok |
| openalex | `decision tree extraction neural network interpretability survey` | 129185 | 8 | ok |
| arxiv | `abs:"decision tree" AND abs:"neural network" AND abs:extract* AND abs:distill*` | 0 | 0 | ok |
| arxiv | `abs:"circuit" AND abs:"mechanistic interpretability" AND abs:faithful` | 34 | 6 | ok |
| arxiv | `abs:"decompil*" AND abs:"neural" AND abs:program` | 18 | 6 | ok |
| arxiv | `abs:"tree-structured" AND abs:"trained networks"` | 3 | 3 | ok |

### E. Exhaustive or formal checking of quantised models

Checking a quantised model, or the program that runs it, against what it should compute.

| Service | Query | Reported | Returned | Status |
|---|---|---|---|---|
| openalex | `formal verification quantized neural networks` | 39789 | 8 | ok |
| openalex | `equivalence checking neural network quantization transformation` | 4117 | 8 | ok |
| openalex | `verification of binarized neural networks SAT SMT` | 235 | 8 | ok |
| openalex | `exhaustive testing small neural network all inputs integer` | 32069 | 8 | ok |
| openalex | `sound extraction rules neural networks formal proof` | 13552 | 8 | ok |
| openalex | `neural network verifier survey reachability Marabou Reluplex` | 282 | 8 | ok |
| arxiv | `abs:"quantized" AND abs:"equivalence" AND abs:"neural network" AND abs:verif*` | 9 | 6 | ok |
| arxiv | `abs:"exhaustive" AND abs:"all inputs" AND abs:"neural network" AND abs:small` | 0 | 0 | ok |
| arxiv | `abs:"integer" AND abs:"neural network" AND abs:"exact" AND abs:"fixed-point" AND abs:verif*` | 1 | 1 | ok |
| arxiv | `abs:"quantization" AND abs:"error bound" AND abs:"integer arithmetic" AND abs:"neural network"` | 0 | 0 | ok |
| arxiv | `abs:"delta-equivalence" OR abs:"δ-equivalence" AND abs:quantization` | 9 | 5 | ok |

The script was then run once more on the first arXiv query of topic A, to
check that it still works. It returned the same six hits. That run is not in
the stored file.

## 4. What was kept, and what was dropped

"Title" and "abstract" in the *Read* column say how far a work was read before
it was kept. A work marked "title" or "abstract" must be read in full before
the paper cites it.

### A. Classifiers of a few hundred bytes or instructions

| Work | Identifier | Read | Why kept |
|---|---|---|---|
| Bonsai, Kumar et al. 2017 | PMLR 70, pages 1935 to 1944 | full | Ran the comparison below 2 KB. |
| ProtoNN, Gupta et al. 2017 | PMLR 70, pages 1331 to 1340 | full | Ran the comparison at 2 to 16 kB. |
| FastGRNN on ultra-constrained microcontrollers, 2026 | [arXiv:2606.17249](https://arxiv.org/abs/2606.17249) | full | 566 bytes of weights on a part with no multiplier. No train-small arm. |
| FastGRNN, 2019 | [arXiv:1901.02358](https://arxiv.org/abs/1901.02358) | abstract | A recurrent cell built to be a few kilobytes. |
| Small LLMs: Pruning vs. Training from Scratch, 2026 | [arXiv:2606.14150](https://arxiv.org/abs/2606.14150) | abstract | The same comparison at large scale. Which side wins depends on how the training budget is counted. |
| Quantitative Analysis of Image Classification Techniques for Memory-Constrained Devices, 2020 | [arXiv:2005.04968](https://arxiv.org/abs/2005.04968) | abstract | Compares ProtoNN, Bonsai and FastGRNN with a memory-optimal CNN at 8 to 128 KB. The CNN wins at every budget. |
| Learning Certifiably Optimal Rule Lists, 2017 | KDD 2017, [arXiv:1704.01701](https://arxiv.org/abs/1704.01701) | title | A small classifier trained directly under a size penalty, with proof that no better one exists. |
| Learning Optimal Decision Sets and Lists with SAT, 2021 | JAIR 2021 | title | The same with a SAT solver. |
| Learning optimal decision trees using constraint programming, 2020 | Constraints, 2020 | title | The same with constraint programming. |
| Strong Optimal Classification Trees, 2024 | Operations Research, 2024 | title | The same, by its title, with a stronger optimisation. |
| LIMITS, 2020 | ICC 2020 | abstract | Picks a model by compiling it with the target's real toolchain. The nearest thing found to counting code. |
| Rectified Decision Trees, 2019 | [arXiv:1903.05965](https://arxiv.org/abs/1903.05965) | abstract, introduction, start of method | A tree grown on a teacher's outputs has fewer nodes than one grown on the labels. |
| MLPerf Tiny, 2021 | [arXiv:2106.07597](https://arxiv.org/abs/2106.07597) | abstract | The standard benchmark for microcontroller inference: accuracy, latency and energy. |
| Works named by the sources read in full: Zhu and Gupta (2018), named by Liu et al.; Dekel et al. (2016), Nan et al. (2015, 2016) and Han et al. (2016), named as pruned baselines by Bonsai; Hinton et al. (2015) and Bucila et al. (2006), named by Frosst and Hinton | as named | none | Zhu and Gupta are reported by Liu et al. to find the opposite of their own result: a small dense model could not match a pruned large sparse one of the same size. The rest are the methods our sources compare against. To obtain. |
| Causal Adaptive sPCEN for Sub-Kilobyte Bioacoustic Event Detection, 2026 | Zenodo | title | A sub-kilobyte front end for sound, by its title. To check how the size is counted. |

| Dropped | Seen in | Reason |
|---|---|---|
| Surveys and reviews: Tiny Machine Learning for Resource-Constrained Microcontrollers (2022), From Tiny Machine Learning to Tiny Deep Learning (2025), Tiny Machine Learning: Progress and Futures (2023), Machine Learning for Microcontroller-Class Hardware (2022), A Machine-Learning-Oriented Survey on Tiny Machine Learning (2024), the Proceedings of the IEEE review of acceleration at the edge (2022), Machine Learning on Mainstream Microcontrollers (2020), a Zenodo overview (2026), and three edge-computing papers (2020, 2023) | OpenAlex | Surveys and reviews. One can be cited for context after it is read. |
| Edge Impulse (2022), FANN-on-MCU (2020), TDMiL (2024) | OpenAlex | A platform and two toolkits. Not a comparison. |
| Surveys of pruning at large scale: "Sparsity in Deep Learning" (2021), "What is the State of Neural Network Pruning?" (2020) | OpenAlex | About large models. |
| "Pruning from Scratch" (2019), LAPP (2023), Auto-Train-Once (2024), Pruner-Zero (2024), one more (2021) | arXiv | The titles say pruning during training. Not the comparison. |
| Only Train Once, 2021 | arXiv:2107.07467 | abstract read. Pruning during training of large networks. |
| Bit-serial Weight Pools (2022), Free Bits (2023) | arXiv | Ways to compress. No train-small arm. |
| Larger convolutional networks: MCUNet (2020), MicroNet (three papers, 2020), SIPA (2020), MATCHA (2026), te-comp (2026), two more (2026) | arXiv | Larger than our budget, and not the comparison. |
| A language model designing TinyML networks, 2025 | arXiv:2504.09685 | abstract read. A convolutional network on a larger microcontroller. |
| Deep Differentiable Logic Gate Networks, 2022 | arXiv:2210.08277 | abstract read. Logic gates trained directly. Size is counted in gates. Not a comparison. |
| Neural networks for sensor data on small embedded systems, 2020 | arXiv:2012.08403 | abstract read. 1,493 parameters. No comparison. |
| Sub-1 kB face compression (2026), semantic communication (2023) | arXiv | Matched on "sub-kilobyte". Not classifiers. |
| CubeSat inference (2022), people counting on infrared arrays (2024) | arXiv | Matched on "few hundred bytes" and "code size". Not the comparison. |
| Three more from the distillation query: a second paper on rectified trees, one on ranking, one on root classification | arXiv | Off topic. Two others from that query are kept in topic D. |
| Password-guessability models, energy disaggregation, quantum neural networks, two on reliability and power (2010 to 2021) | OpenAlex | Keyword matches for "sub-kilobyte neural network". |
| Tree theory and methods: agnostic learning of trees (2008), Tree in Tree (2021), a survey of decision trees (2024), optimality of optimal trees (2026), sparsity in randomised trees (2019), non-greedy optimisation (2015) | OpenAlex | About trees in general. Not about a deployment budget. |

### B. Early classification of time series and sequential tests

| Work | Identifier | Read | Why kept |
|---|---|---|---|
| Early classification on time series, 2011 | Knowledge and Information Systems, 2011 | title | Where the phrase starts. |
| Early Classification of Time Series by Simultaneously Optimizing the Accuracy and Earliness, 2017 | IEEE TNNLS, 2017 | title | States the problem as one loss over accuracy and earliness. |
| Early classification of time series: cost-based optimization criterion and algorithms, 2021 | Machine Learning, 2021 | title | The cost-based form of the problem. |
| Early and Revocable Time Series Classification, 2021 | [arXiv:2109.10285](https://arxiv.org/abs/2109.10285) | abstract | A decision may be taken back as more samples arrive. |
| Approaches and Applications of Early Classification of Time Series: A Review, 2020 | IEEE TAI, 2020 | title | A review. |
| Early Classification of Time Series: A Survey and Benchmark, 2024 | TMLR, [arXiv:2406.18332](https://arxiv.org/abs/2406.18332) | abstract | A review with shared code and a benchmark of nine methods. |
| When is Early Classification of Time Series Meaningful, 2021 | IEEE TKDE, 2021; [arXiv:2104.13257](https://arxiv.org/abs/2104.13257) | title | Asks when early decision is possible at all. |
| Learning the Optimal Stopping for Early Classification within Finite Horizons via Sequential Probability Ratio Test, 2025 | ICLR 2025, [arXiv:2501.18059](https://arxiv.org/abs/2501.18059) | abstract | Puts the classical sequential test into an early classifier with a finite horizon. |
| Alert: Learning Trigger Functions for Early Classification of Time Series using Deep-RL, 2025 | [arXiv:2502.06584](https://arxiv.org/abs/2502.06584) | abstract | Learns when to stop, separately from what to predict. |
| A Deep Reinforcement Learning Approach for Early Classification of Time Series, 2018 | EUSIPCO 2018 | title | An early learned trigger. |
| Early Classification of Time Series in Non-Stationary Cost Regimes, 2026 | [arXiv:2602.00918](https://arxiv.org/abs/2602.00918) | title | Costs that change over time. |
| Sequential Tests of Statistical Hypotheses, 1945 | Wald. Found only as a 1992 reprint and as citing works | none | The sequential probability ratio test. The original must be obtained. |
| Consecutive Sequential Probability Ratio Tests of Multiple Statistical Hypotheses, 2012 | [arXiv:1206.4007](https://arxiv.org/abs/1206.4007) | title | A sequential test for more than two classes. |
| Sequential Classification of Misinformation, 2024 | [arXiv:2409.04860](https://arxiv.org/abs/2409.04860) | title | A sequential test applied to a stream of text. |
| Adaptive computation time: four papers (2016 to 2018) | arXiv:1610.07647, arXiv:1712.00386, arXiv:1803.08165, arXiv:1812.02335 | title | A network decides for itself how long to compute. |
| FastGRNN on ultra-constrained microcontrollers, 2026 | [arXiv:2606.17249](https://arxiv.org/abs/2606.17249) | full | Measures how many samples a tiny recurrent classifier needs before its answer settles: a median of 74. No stopping rule. |

| Dropped | Seen in | Reason |
|---|---|---|
| Four papers on stopping rules in computerised testing (2004, 2018, 2020, 2025) | OpenAlex | Adaptive testing in psychometrics. Not time series. |
| An examination of the Wald stopping bounds for the sequential probability ratio test, 1970 | OpenAlex | A thesis on truncated bounds. Title only. To check if the finite-horizon case matters. |
| Seven papers on reinforcement learning, decision making and the brain (1995 to 2021) | OpenAlex | Matched on "decision making". Off topic. |
| Eight early-exit networks that save compute (2017 to 2026) | OpenAlex | An exit inside a network, not a decision on a stream. Context at most. |
| Eight early-classification methods (2011 to 2021): interpretable features, shapelets, a confidence-based trigger, two on reliability, two cost-aware, one on trend segmentation | OpenAlex | Methods in the same family. The reviews cover them. |
| Three reviews of neighbouring topics: distance-based classification (2018), data augmentation (2021), visual analytics (2019) | OpenAlex | Not about early classification. |
| A modified sequential probability ratio test (2021), the sequential probability ratio test against the sequential Bayes factor test (2022) | OpenAlex | Statistics of the test itself. |
| A spike-code model of bat biosonar, 2002 | arXiv | A sequential test in a model of hearing. Not about deployment. |
| Keyword matches: anomaly detection (2022), network contention (2026), data drift (2025), adaptive-depth language models (2026), spiking transformers (2025) | arXiv | Off topic. |
| Sequential Density Ratio Estimation, 2020 | arXiv:2006.05587 | title only. Speed against accuracy on a stream. To check if a cost-based method is needed. |
| Sequential tests with confidence limits, 2010 | arXiv:1007.4278 | title only. Found by a title search for Wald's paper. Not the original. |

### C. Protocol detection

No paper or open tool was found that names a serial-wire protocol from its
edges. What exists decodes a protocol that the user has already named, or
reverse-engineers a network protocol from packets.

| Work | Identifier | Read | Why kept |
|---|---|---|---|
| sigrok and PulseView decoder library | [libsigrokdecode](https://github.com/sigrokproject/libsigrokdecode), `decoders/uart/pd.py` | source file | One decoder per protocol, chosen by the user. The UART decoder takes the baud rate as a setting, with a default of 115200. |
| Per-protocol decoders written by users: DCC (2020), CCD-PD (2022), one heater (2020), one air conditioner (2020), CRSF (2023) | GitHub | descriptions | The practice is one hand-written decoder for each known protocol. |
| scopehal and ngscopeclient | [ngscopeclient/scopehal](https://github.com/ngscopeclient/scopehal) | description | Another open decoder library. |
| State of the art of network protocol reverse-engineering tools, 2017 | Journal of Computer Virology and Hacking Techniques | title | A survey of the field next door. |
| NetPlier (NDSS 2021), DynPRE (NDSS 2024), BinPRE (CCS 2024), message format extraction (2012), state-machine inference (2025) | as listed | title | Recover the format of a network protocol from packets or binaries. |
| Incremental Fingerprinting in an Open World, 2026 | [arXiv:2601.21680](https://arxiv.org/abs/2601.21680) | abstract | Identifies a protocol's *implementation* by probing it. A different question with a similar name. |
| Reverse engineering of industrial control protocol: a survey, 2025 | Security and Safety | title | The same field for industrial protocols. |
| PDWA-BSD: bus security detection by protocol decoding and waveform analysis, 2026 | KSII Transactions on Internet and Information Systems | abstract | Detects attacks on serial buses. It decodes a protocol it already knows. |
| Sums: sniffing unknown multiband signals under low sampling rates, 2024 | [arXiv:2405.15705](https://arxiv.org/abs/2405.15705) | abstract | Finds packet structure in an unknown radio signal with a learned model. The nearest analogue, in radio. |

| Dropped | Seen in | Reason |
|---|---|---|
| Eight UART papers (2006 to 2026): adaptive baud-rate detection, and UART designs that matched the words | OpenAlex | One setting of one known protocol, or hardware. Not identification. |
| Bus hardware: a multi-serial interface with monitoring (2025), a protocol-conversion gateway (2023), two fuel-cell controllers (2025), an RFID interface (2025), a seatbelt monitor (2020) | OpenAlex | Hardware designs. No identification claimed in the title. |
| An AI-based CAN bus analyser (2025) | OpenAlex | A simulator for a known protocol. |
| Seven papers on industrial control systems and their security (2002 to 2021) | OpenAlex | Security of a known protocol. |
| A hardware man-in-the-middle on PCIe (2020), DICE (2021) | OpenAlex | Keyword matches. Off topic. |
| Eight results of the recognition query: surveys and applications of machine learning | OpenAlex | Keyword noise. |
| Seven results of the bus-identification query: bus designs and verification | OpenAlex | Not identification. |
| All 18 Crossref results | Crossref | Standards documents and keyword noise. Crossref's search was too fuzzy to use. |
| Radio and reservoir computing: PReD (2026), two papers (2021), a quantum-network fingerprint (2026) | arXiv | Radio. Off topic. |
| The arXiv results for the detection query: quantum benchmarks, localisation, swarms and the like | arXiv | Keyword noise. |
| Saleae Logic 2 "auto-detect baud rates" | a third-party repository description | Not checked against Saleae's own documentation. |
| Bus Pirate firmware | GitHub | Found, but its documentation was not read. No claim is made about it. |
| Two MCP servers that drive logic analysers for a language model (2026) | GitHub | They automate decoding by a model that already knows the protocol. |
| A serial-number registry, six large tutorial repositories, and general protocol libraries (pycrate, s2protocol, advlib) | GitHub | Keyword matches. |

### D. Extracting trees or programs from trained networks

| Work | Identifier | Read | Why kept |
|---|---|---|---|
| Extracting Tree-Structured Representations of Trained Networks, 1995 | NeurIPS 1995 | title | The start of the tree line. |
| Extracting comprehensible models from trained neural networks, 1996 | thesis, Wisconsin | title | Its longer form. |
| Extracting decision trees from trained neural networks, 1999 and 2002 | Pattern Recognition 1999; KDD 2002 | title | A later method. |
| Converting a trained neural network to a decision tree, 2000 | ICML 2000 | title | Another. |
| Symbolic knowledge extraction from trained neural networks: a sound approach, 2001 | Artificial Intelligence 2001 | title | Claims a proof that the extracted rules follow from the network. |
| Born-again trees, Breiman and Shang 1996 | named in the Rectified Decision Trees paper | none | A single tree taught by a forest. |
| Neural-Backed Decision Trees, 2020 | [arXiv:2004.00221](https://arxiv.org/abs/2004.00221) | title | A tree that uses a network at its nodes. |
| Neural Networks are Decision Trees, 2022 | [arXiv:2210.05189](https://arxiv.org/abs/2210.05189) | title | A claim that any network is a tree. |
| Knowledge Distillation Decision Tree, 2022 | [arXiv:2206.04661](https://arxiv.org/abs/2206.04661) | abstract | A tree distilled from a black-box model. |
| Improving the Interpretability of Deep Neural Networks with Knowledge Distillation, 2018 | [arXiv:1812.10924](https://arxiv.org/abs/1812.10924) | title | Returned by the distillation query. To check what it distils into. |
| A Survey of Neural Trees, 2024 | IEEE TNNLS | title | A review of trees and networks together. |
| Towards Automated Circuit Discovery for Mechanistic Interpretability, 2023 | NeurIPS 2023 | title | Finds parts of a network automatically. |
| Causal Abstraction: A Theoretical Foundation for Mechanistic Interpretability, 2023 | [arXiv:2301.04709](https://arxiv.org/abs/2301.04709) | title | What it means for a found part to be faithful. |
| Transformer Circuit Faithfulness Metrics are not Robust, 2024 | [arXiv:2407.08734](https://arxiv.org/abs/2407.08734) | title | Found parts may not be faithful. |
| A Practical Review of Mechanistic Interpretability for Transformer-Based Language Models, 2024 | [arXiv:2407.02646](https://arxiv.org/abs/2407.02646) | title | A review. |
| Weight-sparse transformers have interpretable circuits, 2026 | ICML 2026, [arXiv:2511.13653](https://arxiv.org/abs/2511.13653) | title | To check. Sparse weights and readable parts in the same model. |
| Bayesian Program Learning by Decompiling Amortized Knowledge, 2024 | ICML 2024, [arXiv:2306.07856](https://arxiv.org/abs/2306.07856) | title | Reads programs out of a trained sampler. |
| Every Weight Is a Path of Shared Discrete Decisions, 2026 | [arXiv:2610.31931](https://arxiv.org/abs/2610.31931) | title | To check. |
| Interpreting Layered Neural Networks via Hierarchical Modular Representation, 2018 | [arXiv:1810.01588](https://arxiv.org/abs/1810.01588) | title | To check. |
| Rectified Decision Trees, 2019 | [arXiv:1903.05965](https://arxiv.org/abs/1903.05965) | abstract, introduction, start of method | Fewer nodes than a tree grown on the labels. |

| Dropped | Seen in | Reason |
|---|---|---|
| Neural decompilers and their testing: eleven papers (2019 to 2026), plus one from 1991 | arXiv, OpenAlex | Turn a compiled binary back into source code. Same word, opposite direction. |
| Five surveys of interpretability and of decision trees (2021 to 2025) | OpenAlex | General context. |
| Older rule extraction: seven papers (1999 to 2010) | OpenAlex, arXiv | Before deep networks, and not about size. |
| Three small-venue papers on tree extraction (2017, 2019, 2020) | OpenAlex | Titles only. Not needed unless a claim depends on them. |
| A rule-extraction paper on convolutional networks (2019), one on relational knowledge (2015) | OpenAlex | Not about size. |
| Cryptanalytic Extraction of Neural Network Models, 2020 | OpenAlex | Stealing a model. |
| Interpretability tooling: InterpBench, a shared task, PAHQ, contextual decomposition, dictionary learning, three more (2024 to 2026) | arXiv, OpenAlex | Benchmarks and tools. Context. |
| Path-Level Network Transformation (2018) | arXiv | Architecture search. |
| Chemical synthesis planning (2018), one survey result on satisfaction surveys (2016) | OpenAlex | Keyword matches. Off topic. |

### E. Exhaustive or formal checking of quantised models

| Work | Identifier | Read | Why kept |
|---|---|---|---|
| Verifying Low-dimensional Input Neural Networks via Input Quantization, 2021 | [arXiv:2108.07961](https://arxiv.org/abs/2108.07961) | abstract | Checks a network by listing every point of a quantised input space. The nearest method to ours. |
| CEG4N: Counter-Example Guided Neural Network Quantization Refinement, 2022 and 2023 | [arXiv:2207.04231](https://arxiv.org/abs/2207.04231); IEEE TCAD 2023 | abstract | Chooses a quantisation and proves the network's output did not change. |
| QEBVerif: Quantization Error Bound Verification of Neural Networks, 2022 | [arXiv:2212.02781](https://arxiv.org/abs/2212.02781) | abstract | Bounds how far a quantised network is from the original. |
| Parallel Verification for delta-Equivalence of Neural Network Quantization, 2024 | LNCS 2024 | title | By its title, checks that a quantised network stays within a bound of the original. The abstract was not retrieved. |
| Certified Quantization Strategy Synthesis for Neural Networks, 2024 | LNCS 2024 | title | To read. |
| Equivalent and Approximate Transformations of Deep Neural Networks, 2019 | [arXiv:1905.11428](https://arxiv.org/abs/1905.11428) | abstract | Removes units that are always on or always off for any valid input, without changing the output. |
| Verifiers that take a quantised network: Scalable Verification of Quantized Neural Networks (AAAI 2021), QVIP (2022), one more (2023), Towards Efficient Verification of Quantized Neural Networks (AAAI 2024), two more (2024, 2025) | as listed | title | Tools for quantised networks. |
| Exact verification of one-bit networks: two from AAAI and IJCAI 2018, inter-neuron factoring (2018), Efficient Exact Verification of Binarized Neural Networks (NeurIPS 2020), an SMT approach (2021), a portfolio solver (2021) | as listed | title | A quantised network small enough to check exactly. |
| Introduction to Neural Network Verification (2021), Algorithms for Verifying Deep Neural Networks (2021) | Foundations and Trends | title | The two surveys of the field. |
| Abstraction and Refinement: Towards Scalable and Exact Verification of Neural Networks, 2024 | ACM TOSEM | title | To read. |
| Firefly: Multiplier-Free Spiking State-Space Models for Bit-Exact Parallel On-Device Deployment, 2026 | [arXiv:2612.36394](https://arxiv.org/abs/2612.36394) | abstract | Reports no gap between training and deployment, bit for bit, in integer arithmetic. Published two days before this search. |
| FastGRNN on ultra-constrained microcontrollers, 2026 | [arXiv:2606.17249](https://arxiv.org/abs/2606.17249) | full | Compares predicted classes with the model on the test windows only. |
| Compression and Mechanistic Intervention, doubleAI 2026 | web page, 22 December 2026 | full | Uses an SMT solver to find the shortest rules for a table of 84 numbers, then checks 288 development puzzles. |

| Dropped | Seen in | Reason |
|---|---|---|
| Robustness and safety verifiers: ten papers (2017 to 2024), one of them for recurrent networks | OpenAlex | Prove a property over a region of continuous inputs. Context. None checks that a deployed integer program equals its model. |
| Concolic testing for neural networks (2018), coverage-guided testing for recurrent networks (2021) | OpenAlex | Sampling tests, not exhausting them. |
| Zonotopic analysis of quantisation error (2026), quantisation for batch normalisation (2020), approximation speed of quantised networks (2023) | OpenAlex | Error analysis. Not checking. |
| Three knot-theory papers and two on aggregated learning | arXiv | Keyword matches for "delta-equivalence". |
| Verification of bit-flip attacks on quantized neural networks, 2025 | arXiv, OpenAlex | About a hardware fault attack. |
| Some Complexity Results for Robustness Verification for Binarized Neural Networks, 2026 | OpenAlex | The cost of the robustness problem. Not about equality. |
| Chomsky hierarchy (2023), abstract reasoning (2018), GNNExplainer (2019) | OpenAlex | Keyword matches. Off topic. |

## 5. Limits of this search

- **Most results were read at abstract level.** Only the works marked "full"
  were read whole. A conclusion drawn from an abstract can be wrong.
- **Four indexes were not searched.** DBLP and Semantic Scholar refused the
  requests. Google Scholar, IEEE Xplore, the ACM Digital Library and Web of
  Science were not tried, because they block automated clients. Embedded-systems
  work is often indexed only in IEEE Xplore, so topic C is the weakest. Of the
  refusals, only the two from DBLP are in the stored file (Section 1).
- **One GitHub query was refused** for rate limit and was not repeated. Its
  words were covered by the four other GitHub queries, which found nothing.
- **Crossref was not useful.** Its search matched single words in standards
  documents. It is kept in the log because it was run.
- **No citation chasing.** The papers that the sources read in full cite were
  not searched for. One of them, Zhu and Gupta (2018), is reported to support
  training large. It has not been read.
- **Titles and abstracts only.** A paper that does a comparison without calling
  it "train small" or "from scratch" in its abstract would not be found this
  way.
- **English only.** Queries were in English.
- **No full-text check of what was kept.** The "title" rows in Section 4 are
  kept on the strength of a title.

## 6. What is left for this issue

The first three items that stood here were done on 2026-12-24, after #925
merged:

- The changes proposed in `source-notes.md` are applied to the draft and to
  `CLAIMS.md`. Each note in that file now ends with **Change made**.
- The Related work section of the draft carries the text of
  `related-work.md`, and the paragraph it replaced is gone. Three topics are kept open there by name,
  because their works have been read only by title or abstract: early
  classification of time series and sequential tests; trees and programs read
  out of trained networks; formal checking of quantised models.
- Claim 8 is reworded as proposed in Section 2, and names this log as its
  evidence.

Two items remain. Neither is needed to close #916.

- Read every work marked "title" or "abstract" before the paper cites it.
  `CLAIMS.md` names the first four to read. If a reading shows that a work
  answers the question, say so on #909 before the compute is spent, and change
  claim 8.
- Have a person with library access repeat the queries of topics A and C on
  IEEE Xplore and Google Scholar, and add what they find to this log. Section 1
  says why it needs a person, and the tables in Section 3 give the queries as
  they were run.

If the search is repeated, the Related work section of the draft changes with
it. Its sentences that say nothing was found are statements about this search,
and its opening says how far the search went.
