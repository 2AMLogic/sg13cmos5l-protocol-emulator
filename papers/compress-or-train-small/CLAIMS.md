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
| 8 | No earlier work compares these two at a few hundred instructions | **not established** | proper search. One quick web search on 2026-12-24 found none, which is weak evidence |

## Sources, and how far each has been read

| Source | Read | Used for |
|---|---|---|
| Li et al. 2020, arXiv:2002.11794 | abstract | large models tolerate compression better |
| Liu et al. 2018, arXiv:1810.05270 | abstract | training the small network directly is often as good |
| Frosst and Hinton 2017, arXiv:1711.09784 | abstract | a tree taught by a network can beat a tree taught by the data |
| Kumar et al. 2017 (Bonsai), PMLR 70 | abstract | 2 KB-class classifiers |
| Gupta et al. 2017 (ProtoNN), PMLR 70 | abstract | 2 KB-class classifiers |
| doubleAI 2026, "Compression and Mechanistic Intervention" | first half of the page | stepwise replacement of parts by exact equivalents |

Each must be read in full before the paper is deposited.

## Still to search

- Early classification of time series, and sequential tests that stop when sure.
- Automatic bus and protocol detection: papers and open-source tools only.
- Program synthesis and decision-tree extraction from trained networks.
- Exhaustive or formal checking of quantised classifiers.
