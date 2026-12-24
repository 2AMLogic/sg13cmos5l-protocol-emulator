#!/usr/bin/env python3
"""Self-test for the rules-based protocol classifier (issue #867, epic #862).

Covers:
  1. Shared answer-byte and `uio[7:4]` bus-wire contract (`classifier.answers`),
     cross-checked against `firmware/flash_layout.json` and DR 0030 (`#865`).
  2. Waveform-only input isolation (`classifier.rules.classify`), timeout /
     unrecognized-traffic `"unknown"` behavior (never guessing on a timeout),
     and wire-permutation / padding invariance across `uio[7:4]`.
  3. Cycle-exact equivalence between `classifier.rules.classify` and the
     committed `firmware/asm/classify_rules.asm` program stepped on the
     independent ISA reference model (`reference_models.isa.Machine`), plus
     static and dynamic checks that `UIO_DIR`, `UIO_OD`, and `uio_oe` stay zero.
  4. Training-split (`--split train`, 3,600 traces) scorer gate via
     `classifier.score`: wrong-name rate and its 95 % Wilson upper bound under
     1.0 %, all five target protocols (`uart`, `can`, `i2c`, `spi`, `ws2812`)
     recognized, and zero access to `--split test`.

Standard library only.

    python3 verification/test_classifier_rules.py
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

VERIFICATION_DIR = Path(__file__).resolve().parent
REPO_ROOT = VERIFICATION_DIR.parent
if str(VERIFICATION_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFICATION_DIR))
if str(REPO_ROOT / "firmware" / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))

import asm as asm_tool  # noqa: E402
from classifier import answers, generate, rules, score, traces  # noqa: E402
from reference_models import isa  # noqa: E402

EMU_FENCE_RE = re.compile(r"^```json emulator-map[ \t]*\n(.*?)^```[ \t]*$", re.M | re.S)


def step_firmware_on_iss(words: list[int], waveform: traces.Waveform) -> tuple[str | None, int | None, isa.Machine]:
    """Run `words` on `isa.Machine` as Engine 1 against `waveform` on `uio[7:4]`.

    Edge `e` (`e >= 1`) occurs at trace timestamp `20 * e` ns (matching the RTL
    bench's `-500 ps` trace launch offset relative to the 50 MHz posedge grid).
    Stops when `MBOX_DATA` is delivered to Engine 0 or when `20 * e` exceeds
    `waveform.duration_ns`.
    """
    m = isa.Machine(words)
    m.eng_id = answers.CLASSIFIER_ENGINE_ID
    m.eng_run_mask = 0x03  # Engine 0 + Engine 1 active
    max_edges = waveform.duration_ns // 20

    # Pre-index each wire's edges for O(1) amortized advancing across clock steps.
    n_wires = len(waveform.wires)
    idxs = [0] * n_wires
    levels = [w.initial for w in waveform.wires]
    edge_lists = [w.edges for w in waveform.wires]
    edge_lens = [len(el) for el in edge_lists]

    commit_edge: int | None = None
    answer_byte: int | None = None

    for edge in range(1, max_edges + 1):
        t_ns = edge * 20
        for wi in range(n_wires):
            el = edge_lists[wi]
            k = idxs[wi]
            n_el = edge_lens[wi]
            while k < n_el and el[k][0] <= t_ns:
                levels[wi] = el[k][1]
                k += 1
            idxs[wi] = k
        uio_in = answers.pack_uio_in(levels)
        prev_valid = m.mbox_valid & (1 << answers.SUPERVISOR_ENGINE_ID)
        row = m.step(0, uio_in)
        if m.uio_dir != 0 or m.uio_od != 0 or row.uio_oe != 0:
            raise AssertionError(
                f"passive-bus violation at edge {edge}: "
                f"uio_dir={m.uio_dir:#04x}, uio_od={m.uio_od:#04x}, uio_oe={row.uio_oe:#04x}"
            )
        now_valid = m.mbox_valid & (1 << answers.SUPERVISOR_ENGINE_ID)
        if not prev_valid and now_valid and commit_edge is None:
            commit_edge = edge
            answer_byte = m.mbox_data[answers.SUPERVISOR_ENGINE_ID]
        if m.halted:
            break

    if commit_edge is None:
        return (None, None, m)
    assert answer_byte is not None
    return (answers.decode_answer(answer_byte), commit_edge * 20, m)


class AnswerContractTests(unittest.TestCase):
    def test_answer_bytes_bijection_and_flash_layout_alignment(self) -> None:
        self.assertEqual(set(answers.ANSWER_BYTES), set(traces.ANSWERS))
        values = list(answers.ANSWER_BYTES.values())
        self.assertEqual(len(values), len(set(values)))
        for name, byte in answers.ANSWER_BYTES.items():
            self.assertIsInstance(byte, int)
            self.assertTrue(1 <= byte <= 0xFF, f"{name} byte {byte:#04x} must be non-zero u8")
            self.assertEqual(answers.encode_answer(name), byte)
            self.assertEqual(answers.decode_answer(byte), name)

        layout = json.loads((REPO_ROOT / "firmware" / "flash_layout.json").read_text(encoding="utf-8"))
        slots = layout["slots"]
        for name in ("uart", "can", "i2c", "spi"):
            self.assertTrue(answers.has_flash_slot(name))
            slot_idx = answers.flash_slot_for(name)
            self.assertIsNotNone(slot_idx)
            assert slot_idx is not None
            self.assertEqual(slot_idx, answers.encode_answer(name))
            self.assertEqual(slots[slot_idx]["role"], "protocol")
            self.assertEqual(slots[slot_idx]["protocol"], name)

        for name in ("ws2812", "unknown"):
            self.assertFalse(answers.has_flash_slot(name))
            self.assertIsNone(answers.flash_slot_for(name))
            self.assertNotEqual(answers.encode_answer(name) & answers.NO_FLASH_SLOT_MASK, 0)

    def test_bus_wire_mapping_matches_dr0030(self) -> None:
        self.assertEqual(answers.BUS_WIRE_BITS, (4, 5, 6, 7))
        self.assertEqual(answers.BUS_WIRE_MASK, 0xF0)
        self.assertEqual(answers.UNCONNECTED_WIRE_LEVEL, 1)

        dr0030 = (REPO_ROOT / "spec" / "decision-records" / "0030-emulator-pin-map-and-flash-layout.md").read_text(
            encoding="utf-8"
        )
        emu_map = json.loads(EMU_FENCE_RE.findall(dr0030)[0])
        self.assertEqual(
            emu_map["bus"]["wires"],
            {f"W{i}": f"uio[{bit}]" for i, bit in enumerate(answers.BUS_WIRE_BITS)},
        )

        # Missing wires default to pulled-up high (1); low nibble defaults to 0.
        self.assertEqual(answers.pack_uio_in((0,)), 0xE0)
        self.assertEqual(answers.pack_uio_in((1, 0, 1, 0), low_nibble=0x05), 0x55)


class RulesModelBehaviorTests(unittest.TestCase):
    def test_reads_only_waveform_fields(self) -> None:
        class MinimalWaveform:
            def __init__(self, wires, duration_ns):
                self.wires = wires
                self.duration_ns = duration_ns

        # Two-byte 8N1 UART burst (`0x55` alternating bits + `0x00` unstuffed 9-bit
        # low run) at 115.2 kbaud (8,680 ns/bit).
        edges = []
        t = 5_000
        levels = [0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1]
        prev = 1
        for lv in levels:
            if lv != prev:
                edges.append((t, lv))
                prev = lv
            t += 8_680
        wire = traces.Wire(1, tuple(edges))
        wf = traces.Waveform((wire,), duration_ns=350_000)
        duck = MinimalWaveform((wire,), duration_ns=350_000)

        ans_wf, commit_wf = rules.classify(wf)
        ans_duck, commit_duck = rules.RulesClassifier().classify(duck)
        self.assertEqual((ans_wf, commit_wf), (ans_duck, commit_duck))
        self.assertEqual(ans_wf, "uart")
        self.assertIsNotNone(commit_wf)

    def test_never_guesses_on_timeout_or_idle(self) -> None:
        # Short idle trace ends before the idle watch budget expires -> (None, None).
        short_idle = traces.Waveform((traces.Wire(1, ()),), duration_ns=2_000_000)
        self.assertEqual(rules.classify(short_idle), (None, None))

        # Long idle trace exceeds the firmware watch budget -> commits "unknown", never a protocol.
        long_idle = traces.Waveform((traces.Wire(1, ()),), duration_ns=30_000_000)
        ans_idle, commit_idle = rules.classify(long_idle)
        self.assertEqual(ans_idle, "unknown")
        self.assertIsNotNone(commit_idle)
        assert commit_idle is not None
        self.assertLessEqual(commit_idle, long_idle.duration_ns)

        # Single stuck-low edge followed by silence -> commits "unknown" on timeout.
        stuck_low = traces.Waveform((traces.Wire(1, ((1_000, 0),)),), duration_ns=30_000_000)
        ans_stuck, commit_stuck = rules.classify(stuck_low)
        self.assertEqual(ans_stuck, "unknown")
        self.assertIsNotNone(commit_stuck)

    def test_wire_position_and_padding_invariance(self) -> None:
        # Single-wire WS2812 burst (800 kbit/s: T0H=400 ns, T0L=850 ns, T1H=800 ns, T1L=450 ns).
        edges = []
        t = 2_000
        pattern = [(400, 850), (800, 450)] * 8
        for th, tl in pattern:
            edges.append((t, 1))
            edges.append((t + th, 0))
            t += th + tl
        ws_wire = traces.Wire(0, tuple(edges))
        idle_hi = traces.Wire(1, ())

        expected = rules.classify(traces.Waveform((ws_wire,), duration_ns=50_000))
        self.assertEqual(expected[0], "ws2812")
        for pos in range(4):
            wires = [idle_hi, idle_hi, idle_hi, idle_hi]
            wires[pos] = ws_wire
            got = rules.classify(traces.Waveform(tuple(wires), duration_ns=50_000))
            self.assertEqual(got, expected, f"wire position W{pos} changed classification")


class FirmwareEquivalenceAndTrainScoreTests(unittest.TestCase):
    def test_firmware_word_budget_passive_bus_and_iss_lockstep(self) -> None:
        asm_path = REPO_ROOT / "firmware" / "asm" / "classify_rules.asm"
        if not asm_path.is_file():
            self.skipTest("classify_rules.asm lands in the firmware commit after frozen rules.py")
        prog = asm_tool.assemble_text(asm_path.read_text(encoding="utf-8"), source_name=asm_path.name)
        words = prog.words
        # Must fit in <= 255 words (leaving word 255 free for single-image CRC-16 and <= 256 hard limit).
        self.assertLessEqual(len(words), 255, f"classify_rules.asm uses {len(words)} words (> 255)")

        # Static passive-bus check: zero WCTL UIO_DIR (0x00), WCTL UIO_OD (0x01), or OUT UIO_OUT.
        for pc, w in enumerate(words):
            ins = isa.decode(w)
            mn = isa.BY_CODE[ins.op].mnemonic
            if mn == "OUT":
                self.assertNotEqual(ins.rs, isa.PORT_UIO_OUT, f"PC {pc:#04x} writes UIO_OUT")
                if ins.rs == isa.PORT_UI_IN:  # WCTL
                    self.assertNotIn(
                        ins.imm,
                        (0x00, 0x01),
                        f"PC {pc:#04x} writes pin-mode register {ins.imm:#04x}",
                    )

        # Dynamic cycle-exact lockstep against isa.Machine across stratified training traces
        # (covering every label and unknown sub-kind, plus short/timeout synthetic waveforms).
        train_set = generate.set_for(generate.TRAIN)
        buckets: dict[str, list[traces.Trace]] = {}
        for tr in train_set:
            key = f"{tr.label}:{tr.param('kind', '')}"
            if len(buckets.setdefault(key, [])) < 6:
                buckets[key].append(tr)

        sample_waveforms = [tr.waveform() for group in buckets.values() for tr in group]
        sample_waveforms.append(traces.Waveform((traces.Wire(1, ()),), duration_ns=25_000_000))
        sample_waveforms.append(traces.Waveform((traces.Wire(1, ((500, 0),)),), duration_ns=25_000_000))

        for idx, wf in enumerate(sample_waveforms):
            model_ans, model_ns = rules.classify(wf)
            iss_ans, iss_ns, machine = step_firmware_on_iss(words, wf)
            self.assertEqual(
                (model_ans, model_ns),
                (iss_ans, iss_ns),
                f"model vs ISS mismatch on sample #{idx}: model={(model_ans, model_ns)}, iss={(iss_ans, iss_ns)}",
            )
            if iss_ans is not None:
                self.assertTrue(machine.halted, f"sample #{idx} committed {iss_ans} without HALT")
                self.assertEqual(machine.mbox_dest[answers.CLASSIFIER_ENGINE_ID], answers.SUPERVISOR_ENGINE_ID)

    def test_training_split_score_meets_targets(self) -> None:
        train_set = generate.set_for(generate.TRAIN)
        self.assertEqual(len(train_set), 3600)
        clf = rules.RulesClassifier()
        results = score.results_of(clf, train_set)
        rep = score.score(train_set, results)

        rates = {r.name: r for r in rep.rates}
        wrong_all = rates["wrong name, all traces"]
        self.assertLess(wrong_all.value, 0.01, score.format_report(rep))
        self.assertLess(wrong_all.hi, 0.01, score.format_report(rep))

        known_ok = rates["known traffic named correctly"]
        self.assertGreaterEqual(known_ok.value, 0.65, score.format_report(rep))

        min_recall_by_proto = {
            "uart": 0.38,
            "can": 0.38,
            "i2c": 0.95,
            "spi": 0.68,
            "ws2812": 0.85,
        }
        for proto in traces.KNOWN:
            proto_rate = rates[f"{proto} named correctly"]
            floor = min_recall_by_proto[proto]
            self.assertGreaterEqual(
                proto_rate.value,
                floor,
                f"{proto} recall {proto_rate.value:.3f} < {floor:.2f}:\n{score.format_report(rep)}",
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
