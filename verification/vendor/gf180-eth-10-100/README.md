# verification/vendor — pinned third-party RTL for verification only

Files here are **copied verbatim from another repository** and are not this
repo's work. They exist so a bench can check this design against a block
that was designed separately, against its own model, and so the evidence
records under `verification/records/` can hash the exact bytes a run used.

Nothing in this directory is this chip's RTL. It is never listed in
`info.yaml`'s `source_files`, never synthesised, placed or routed, and
never copied into `src/` or `rtl/`. It is read only by
`klt functional-verification` through a request under `verification/`.

## gf180-eth-10-100 — `eth_10baset.v`

The 10BASE-T line-side slice (Manchester coder, receiver, link integrity,
jabber) of [2AMLogic/gf180-eth-10-100](https://github.com/2AMLogic/gf180-eth-10-100),
a 10/100BASE-TX PHY on the gf180mcu PDK. It is used by
`verification/test_eth_10bt_crosscheck.py` (issue #928) as a second,
separately designed receiver for the frames `firmware/asm/eth_10bt_{p,n}.asm`
transmit, next to `verification/reference_models/ethernet_10bt.py`.

| | |
|---|---|
| Upstream path | `rtl/eth_10baset.v` |
| Pinned commit | `e2674a94e3d971fe73d2c1bbe1b80e9fede42b9b` (2026-12-26T00:17:07Z) |
| What that commit is | the merge of upstream PR #83, "fix(rtl): 10BASE-T Manchester in IEEE 802.3 order, a 1 low then high", which closed upstream issue #45 |
| Local copy | `eth_10baset.v` |
| sha256 | `5da1f857a117799f9fcb0d6a3e7b6539ed8606739dfa2479fddc4a01276481d1` |
| Licence | Apache-2.0 (the upstream repository's `LICENSE`) |
| Modifications | **None.** Byte-for-byte copy. |

Re-derive with:

```bash
gh api -H "Accept: application/vnd.github.raw" \
  "repos/2AMLogic/gf180-eth-10-100/contents/rtl/eth_10baset.v?ref=e2674a94e3d971fe73d2c1bbe1b80e9fede42b9b" \
  | sha256sum
```

### Why this commit

Upstream issue #45 found that, through `b885f2971`, this receiver sent and
received a 1 as high then low, the reverse of IEEE 802.3, and so rejected
every frame this chip's firmware sends. The fix is upstream PR #83, merged
as the commit pinned above. The file's header now states the IEEE order
("a 1 is low then high") in its transmit and receive descriptions. The
cross-check bench is not relaxed to work around the receiver: it pins the
fixed commit and requires the receiver to accept the frames as transmitted.

### Licence

The file carries **no licence header of its own**. It is licensed by the
upstream repository's `LICENSE`, the Apache License 2.0, at the pinned
commit (sha256 `cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30`,
byte-identical to this repository's root `LICENSE`). The Apache-2.0 terms
apply to this file: it is distributed as-is under that licence, with its
origin recorded here.

### What it is not

This block has not been fabricated, and it has not been proven against
commercial equipment. Passing this receiver's model in simulation is a
second design agreeing with the first, not a link partner.
