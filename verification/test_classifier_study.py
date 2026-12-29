#!/usr/bin/env python3
"""Self-test of the #910 pilot (`classifier_study/pilot*.py`), stdlib only."""

from __future__ import annotations

import random
import unittest

from classifier_study import pilot, pilot_kernel as kernel, pilot_report

CLASSES = ("uart", "can", "i2c", "spi", "ws2812")


def random_model(layout, seed):
    rng = random.Random(seed)
    columns = tuple(
        tuple(rng.randint(-32, 31) if rng.random() < 0.2 else rng.randint(-4, 12) for _ in CLASSES)
        for _ in range(kernel.SCHEMA.num_tokens(layout))
    )
    return kernel.KernelModel(CLASSES, layout, 40, columns)


class KernelTest(unittest.TestCase):
    def test_fits_both_budgets_and_matches_isa(self):
        for budget, layout, words in ((128, (0, 1), 116), (256, (0, 1, 2, 3), 236)):
            model = random_model(layout, budget)
            firmware = model.build_firmware(budget)
            self.assertTrue(firmware.word_count.deployable)
            self.assertEqual(firmware.word_count.total_words, words)
            self.assertEqual(len(firmware.image), words)
            self.assertGreater(model.verify_substeps(budget), 0)
            rng = random.Random(budget)
            answered = 0
            for _ in range(12):
                stream = [(rng.randrange(len(model.columns)), 100 * n) for n in range(rng.randrange(0, 80))]
                model_answer = model.classify_tokens(stream)[0]
                stub = type("Stub", (), {"tokens": lambda self, _w, s=stream: s, "classes": CLASSES})()
                self.assertEqual(kernel.KernelModel.run_image(stub, firmware, None), model_answer)
                answered += model_answer is not None
            self.assertGreater(answered, 0)

    def test_every_layout_fits_its_budget(self):
        for budget in pilot.BUDGETS:
            for layout in pilot.layouts_for(budget):
                random_model(layout, 1).build_firmware(budget)

    def test_rules_lock_the_same_cells_for_both_rule_arms(self):
        cells = pilot.locked_cells(True, (0, 1), CLASSES)
        self.assertEqual(cells, {(0, 2): -15, (1, 2): -15})
        self.assertEqual(pilot.locked_cells(False, (0, 1), CLASSES), {})

    def test_arms_share_their_draws(self):
        self.assertEqual(pilot.draw_trials(1, 128, 5), pilot.draw_trials(1, 128, 5))
        self.assertNotEqual(pilot.draw_trials(1, 128, 5), pilot.draw_trials(2, 128, 5))


class ReportTest(unittest.TestCase):
    def test_t_quantile(self):
        self.assertAlmostEqual(pilot_report.t_quantile(0.975, 9), 2.262, places=3)

    def test_verdicts(self):
        self.assertEqual(pilot_report.verdict(0.05, 0.03, 0.07), "effect")
        self.assertEqual(pilot_report.verdict(-0.05, -0.07, -0.03), "effect")
        self.assertEqual(pilot_report.verdict(0.005, 0.001, 0.01), "no worthwhile effect")
        self.assertEqual(pilot_report.verdict(0.01, -0.01, 0.03), "unresolved")


class RunTest(unittest.TestCase):
    def test_repeated_seed_gives_the_same_result(self):
        first, _ = pilot.run("tiny")
        second, _ = pilot.run("tiny")
        self.assertEqual(first, second)
        self.assertEqual(len(first["runs"]), len(pilot.ARMS) * len(pilot.BUDGETS))
        self.assertEqual(pilot_report.table(first), pilot_report.table(second))
        self.assertEqual(pilot_report.plot(first), pilot_report.plot(second))
        for row in first["runs"]:
            self.assertEqual(row["trials"], pilot.CONFIGS["tiny"]["trials"])
            self.assertLessEqual(row["words"], row["budget"])


if __name__ == "__main__":
    unittest.main()
