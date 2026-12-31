"""Randomized regression and stress sets for the host scanner. No changes to the contests."""
from collections import Counter
from random import Random

from .common import Wave
from .structure import test
from .detect import identify
from .sources import EXTRAS, ORIGINAL, from_wires, roster

SEED = 702130
PER_PROFILE = 50


def noise(rng):
    n = rng.randint(1, 13)
    t = 0
    v = rng.randrange(1 << n)
    step = 10 ** rng.uniform(0, 6)
    events = [(t, v)]
    for _ in range(rng.randint(0, 100)):
        t += max(1, round(step*rng.uniform(.1, 4)))
        v ^= rng.randrange(1, 1 << n)
        events.append((t, v))
    return Wave(n, tuple(events))


def score(seed=SEED, repeats=PER_PROFILE, negatives=5000):
    """Compare the same messages with and without the roster channel."""
    rng = Random(seed)
    clean, stress, false = Counter(), Counter(), Counter()
    timing = {k: Counter() for k in ("clean", "stress", "random")}
    mistakes = []
    for label in (*ORIGINAL, *EXTRAS):
        for i in range(repeats):
            draw = Random(rng.getrandbits(64))
            raw = roster.build(label, draw)
            trial = roster.finish(raw, draw, roster.impairments(raw), f"scan-{i}")
            impaired = from_wires([(w.initial, w.edges) for w in trial.wires])
            for record, signal in [(clean, from_wires(raw.wires)), (stress, impaired)]:
                kind = "clean" if record is clean else "stress"
                timing[kind][test(signal)["result"]] += 1
                answers = list(identify(signal))
                if answers and answers != [label]:
                    mistakes.append([kind, label, i, answers])
                if len(answers) == 1:
                    record["match" if answers == [label] else "wrong"] += 1
                else:
                    record["ambiguous" if answers else "unknown"] += 1
    for _ in range(negatives):
        sample = noise(rng)
        timing["random"][test(sample)["result"]] += 1
        verdict = list(identify(sample))
        if verdict:
            false[" + ".join(verdict)] += 1
    return dict(seed=seed, repeats=repeats, clean=dict(clean), stress=dict(stress),
                noise=negatives, hits=dict(false), timing=timing, mistakes=mistakes)


if __name__ == "__main__":
    print(score())
