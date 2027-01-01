"""A protocol-independent test for repeated intervals on digital wires.

Learn up to four common durations from the first half of the busiest
wire. Test the hypothesis on unseen gaps. Thresholds describe this
detector, not a probability that the source is meaningful.
"""
from bisect import bisect_left, bisect_right
from statistics import median


def test(w):
    transitions = max((w.edges(b) for b in range(w.n)), key=len)
    gaps = [b-a for a, b in zip(transitions, transitions[1:])]
    split = len(gaps)//2
    train, test = sorted(gaps[:split]), gaps[split:]
    if split < 12 or median(train) < 8:
        return dict(result="Inconclusive", count=len(gaps), widths=[])
    centers = []
    for _ in range(4):
        if not train:
            break
        def support(t):
            return bisect_right(train, t*1.06) - bisect_left(train, t*.94)
        best = max(set(train), key=lambda t: (support(t), -t))
        if support(best) < 2:
            break
        centers.append(best)
        train = [t for t in train if abs(t-best) > .06*best]
    hits = sum(any(abs(t-c) <= .06*c for c in centers) for t in test)
    result = ("Structured" if hits >= .75*len(test) else
              "Noise-like" if hits <= .40*len(test) else "Inconclusive")
    return dict(result=result, hits=hits, tested=len(test), widths=centers, count=len(gaps))
