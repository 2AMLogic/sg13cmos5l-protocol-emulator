"""Test the public playback build using a temporary silent WAV fixture."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "home"))
import performance
from cloudflare.stage import PLAYER, add_performance


class HostedPerformance(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.site = self.root / "assets"
        self.site.mkdir()
        self.source = self.root / "test.wav"
        with wave.open(str(self.source), "wb") as w:
            w.setparams((1, 2, 48000, 0, "NONE", ""))
            w.writeframes(bytes(96000))
        info = performance.load()
        info["wav_sha256"] = hashlib.sha256(self.source.read_bytes()).hexdigest()
        (self.site / "percussion.json").write_text(json.dumps(info))
        self.page = self.site / "black-page.html"
        self.page.write_text(performance.render(info))
        self.home = self.site / "index.html"
        self.home.write_text((Path(performance.__file__).parent / "template.html").read_text())

    def test_public_assembly_is_standalone(self):
        page = self.page.read_text()
        samples = json.loads(page.split('id="examples">', 1)[1].split('</script>', 1)[0])
        self.assertEqual(set(samples), {"kick", "pair", "dshot600", "pulse_train"})
        self.assertNotIn("bar,rise_clock", page)
        self.assertIn('id="local-data"></script>', page)
        for name, mask in [("kick", 1), ("pair", 129)]:
            trigger = samples[name]
            self.assertEqual(trigger["words"], [0x1000 | mask, 0xA200, 0xB005, 0x1000, 0xA200, 0xF000])
            self.assertEqual([s["clock"] for s in trigger["steps"]], [2, 3, 9, 10, 11, 12])
            self.assertEqual([s["r0"] for s in trigger["steps"]], [mask, mask, mask, 0, 0, 0])
            self.assertEqual([s["pins"] for s in trigger["steps"]], [0, mask, mask, mask, 0, 0])

    def test_motion_and_instrument_programs(self):
        programs = performance.examples()
        motor, train = programs["dshot600"], programs["pulse_train"]
        self.assertEqual(len(motor["words"]), 96)
        self.assertEqual(len(train["words"]), 8)
        from engine import Case, simulate
        from asm import assemble_text
        for example in programs.values():
            self.assertEqual(assemble_text(example["source"]).words, example["words"])
            self.assertEqual([s for s in example["source"].splitlines() if not s.endswith(":")], example["lines"])
            reference = simulate(example["words"], Case(example["steps"][-1]["clock"], None))
            for step in example["steps"]:
                self.assertEqual(reference.at(step["clock"]), (step["pins"], 0, 0))
        pulses = [s["clock"] for s in motor["steps"] if motor["lines"][s["pc"]].startswith("OUT")]
        widths = [fall - rise for rise, fall in zip(pulses[::2], pulses[1::2], strict=True)]
        self.assertEqual(widths, [31] * 11 + [62, 31, 31, 31, 62])
        self.assertEqual([(s["clock"], s["pins"]) for s in train["steps"] if s["pc"] in (1, 4)],
                         [(3, 1), (203, 0), (503, 1), (703, 0)])

    def test_mismatched_recording_is_rejected(self):
        self.source.write_bytes(b"wrong take")
        with self.assertRaisesRegex(ValueError, "does not match"):
            add_performance(self.site, self.source)
        self.assertFalse(list(self.site.glob("*.mp3")))

    def test_detailed_export_is_rejected(self):
        self.page.write_text(self.page.read_text().replace('id="local-data">', 'id="local-data">private'))
        with self.assertRaisesRegex(ValueError, "empty player"):
            add_performance(self.site, self.source)
        self.assertFalse(list(self.site.glob("*.mp3")))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is needed for the optional recording")
    def test_only_the_listening_copy_is_added(self):
        before = set(self.site.iterdir())
        add_performance(self.site, self.source)
        track, = set(self.site.iterdir()) - before
        digest = hashlib.sha256(track.read_bytes()).hexdigest()[:16]
        self.assertEqual(track.name, f"performance-{digest}.mp3")
        page = self.page.read_text()
        self.assertIn(f'data-recording="{track.name}"', page)
        self.assertIn("connect-src 'self'", page)
        self.assertIn('id="local-data"></script>', page)
        self.assertNotIn(str(self.root), page)
        self.assertNotIn("bar,rise_clock", page)
        self.assertEqual(page.count('class="listen"'), 1)
        self.assertIn('<a class="listen" href="#player">', page)
        self.assertNotIn(PLAYER, page)
        self.assertNotIn(PLAYER, self.home.read_text())
        self.assertIn('<a class="listen" href="black-page.html#player">', self.home.read_text())

    def test_host_without_recording_has_no_links_to_its_empty_player(self):
        add_performance(self.site, None)
        for path in (self.page, self.home):
            html = path.read_text()
            self.assertNotIn(PLAYER, html)
            self.assertNotIn('class="listen"', html)
        self.assertIn('data-recording="" hidden', self.page.read_text())
        self.assertIn('href="black-page.html#assembly"', self.home.read_text())
        self.assertFalse(list(self.site.glob("*.mp3")))

    def test_other_copies_link_to_the_hosted_player(self):
        self.assertEqual(self.page.read_text().count(f'href="{PLAYER}"'), 2)
        self.assertEqual(self.home.read_text().count(f'href="{PLAYER}"'), 1)


if __name__ == "__main__":
    unittest.main()
