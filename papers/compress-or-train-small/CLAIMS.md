# Claims

Statuses: **hypothesis** (not tested), **supported**, **refuted**, **design**
(true by construction, still needs its evidence link).

| # | Claim | Status | What would settle it |
|---|---|---|---|
| 1 | At 256 words, compressing a large model beats training a small one directly | hypothesis | #911, paired over seeds, on the frozen main measure |
| 2 | The answer changes with the budget (64 to 1,024 words) | hypothesis | #911 |
| 3 | Any gain comes from compression, not from the hand-written rules it uses | hypothesis | #911: the direct model given the same rules |
| 4 | Distillation alone does not explain the gain | hypothesis | #911: the distilled arm |
| 5 | The result holds on a task unrelated to protocols | hypothesis | #911, second task |
| 6 | The deployed firmware equals its model for every quantised input and state | design | exhaustive check in #868 and #911; Lean proof if #882 gets there |
| 7 | Every decision step takes an exact, data-independent number of cycles on this chip | design | `no_data_dependent_latency` in `formal/lean/Layer2LatencyLoad.lean`; the program's own path lengths still need checking |
| 8 | No earlier work that we found compares training a small model with training a large one and compressing it where the budget is counted in instruction words with the code included, or reports exact cycle counts, or checks the deployed program against its model on every input. Below a few kilobytes, counted in bytes of parameters, the comparison has been made and favours training the small model directly | supported, as far as the search went | The search of 2026-12-24: `search-log.md`, Sections 1, 2 and 5, with its hits in `search-hits-2026-12-24.jsonl`. The second sentence rests on Bonsai and ProtoNN, read in full. The search did not reach IEEE Xplore, Google Scholar, the ACM Digital Library, Web of Science, DBLP or Semantic Scholar |

Claim 8 was worded "No earlier work compares these two at a few hundred
instructions" and marked not established. The search of 2026-12-24 answered it
*partly*, which is why it now has two sentences. The answer is on
[#909](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/issues/909#issuecomment-8028405668).

## Sources, and how far each has been read

The depth of reading agrees with [`source-notes.md`](source-notes.md), which
says for each source what it supports and what change was made to the draft.

| Source | Read | Used for |
|---|---|---|
| Li et al. 2020, arXiv:2002.11794v2 | full, 14 pages, 23 June 2020 | large models tolerate compression better; the result weakens with little data |
| Liu et al., arXiv:1810.05270v2 (ICLR 2019 version; the draft cites it as 2018, the arXiv date) | full, 21 pages, 5 March 2019 | training the small network directly is often as good; the architecture that pruning finds can be worth keeping |
| Frosst and Hinton 2017, arXiv:1711.09784v1 | full, 8 pages, 27 November 2017 | a tree taught by a network can beat a tree taught by the data; it stays below its teacher |
| Kumar et al. 2017 (Bonsai), PMLR 70 | full, 10 pages; the supplementary material was not read | 2 KB-class classifiers; ran the comparison of training small against training large and pruning, below 2 KB |
| Gupta et al. 2017 (ProtoNN), PMLR 70 | full, 10 pages; the appendix is not in that PDF | 2 KB-class classifiers; the same comparison at 2 to 16 kB |
| doubleAI 2026, "Compression and Mechanistic Intervention" | full text, about 4,500 words, 22 December 2026 | stepwise replacement of parts by exact or approximate equivalents, plus hand-written procedures |
| Kızılateş 2026, arXiv:2606.17249v1 | full, 11 pages, 15 June 2026 | the nearest deployment: 566 bytes on a part with no multiplier, and no arm that trains the small model directly |
| sigrok, `libsigrokdecode`, UART decoder `decoders/uart/pd.py` at commit `e556e11` | source file, 24 December 2026 | one decoder per protocol, chosen by the user; the baud rate is a setting |
| Bai et al. 2019, arXiv:1903.05965v2, "Rectified Decision Trees" | abstract, introduction, related work, start of Section 3 | not cited. It bears on the distilled arm |

The eight sources above the Bai entry are read in full, and they are the only
works the draft cites. Every other work in `search-log.md` is marked there as
read by title or abstract, and is not cited until it has been read in full.

## Search

All five topics below were searched on 2026-12-24. The queries, services,
dates and excluded results are in `search-log.md`.

| Topic | State |
|---|---|
| Classifiers of a few hundred bytes or instructions | Covered in the Related work section of the draft, from works read in full |
| Protocol detection | Covered in the Related work section: nothing was found, and the section says how far the search went |
| Early classification of time series, and sequential tests | Open by name in the Related work section. The works kept were read by title or abstract |
| Extracting trees or programs from trained networks | Partly covered in the Related work section (Frosst and Hinton; doubleAI). The extraction literature is open by name |
| Exhaustive or formal checking of quantised models | Open by name in the Related work section. The works kept were read by title or abstract |

## Still to do

- Read in full every work that the draft will cite from the three open topics.
  First: the 2011 paper on early classification; Wald (1945), not yet obtained;
  Rectified Decision Trees, before the pilot is analysed; and arXiv:2108.07961,
  the nearest method to our exhaustive check.
- Have a person with library access repeat the queries of topics A and C on
  IEEE Xplore and Google Scholar, and add what they find to `search-log.md`.
- Obtain Zhu and Gupta (2018), which Liu et al. report as finding the opposite
  of their own result. It has not been read.
