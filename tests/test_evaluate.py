import tempfile
import unittest
from pathlib import Path

from scripts.evaluate import evaluate
from scripts.regress import chord_groups, similarity, score_groups, read_score


def note(pitch="C", duration=2, voice=1, tags="", staff=1):
    return (f"<note>{tags}<pitch><step>{pitch}</step><octave>4</octave></pitch>"
            f"<duration>{duration}</duration><voice>{voice}</voice><staff>{staff}</staff></note>")


class ComparisonTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ref = Path(tmp.name) / "ref.xml"
        self.pred = Path(tmp.name) / "pred.xml"

    def score(self, path, body, div=2, number=1):
        path.write_text(f'<score-partwise><part id="P1"><measure number="{number}">'
                        f'<attributes><divisions>{div}</divisions></attributes>'
                        f'{body}</measure></part></score-partwise>')

    def test_voice_partition_and_divisions(self):
        self.score(self.ref, note() + note("D"))
        self.score(self.pred, note(duration=1, voice=4) + note("D", 1, 4), 1)
        self.assertTrue(evaluate(self.ref, self.pred)["zero_differences"])
        self.score(self.pred, note() + note("D", voice=2))
        self.assertEqual(evaluate(self.ref, self.pred)["issues_by_bar"], {"声部": 1})

    def test_pickup_and_chord(self):
        self.score(self.ref, note() + note("D", tags="<chord/>"))
        self.score(self.pred, note("D") + note(tags="<chord/>"), number=0)
        self.assertFalse(evaluate(self.ref, self.pred)["zero_differences"])
        self.assertTrue(evaluate(self.ref, self.pred, 1)["zero_differences"])

    def test_tie_and_rest(self):
        self.score(self.ref, note() + '<note><rest/><duration>2</duration></note>')
        self.score(self.pred, note(tags='<tie type="stop"/>'))
        self.assertEqual(evaluate(self.ref, self.pred)["issues_by_bar"], {"休止": 1, "延音线": 1})
        self.assertEqual(list(score_groups(read_score(self.pred))), [])

    def test_backup_staff_duration_and_duplicates(self):
        backup = "<backup><duration>2</duration></backup>"
        self.score(self.ref, note() + backup + note(voice=2))
        self.score(self.pred, note() + backup + note(duration=1, voice=2, staff=2))
        r = evaluate(self.ref, self.pred)
        self.assertEqual(r["pitch_onset_duration"]["matched"], 1)
        self.assertEqual(r["issues_by_bar"], {"时值": 1, "谱表": 1})
        self.score(self.pred, note())
        self.assertEqual(evaluate(self.ref, self.pred)["pitch_onset"]["recall"], .5)

    def test_invalid_backup(self):
        self.score(self.ref, "<backup><duration>2</duration></backup>" + note())
        with self.assertRaises(ValueError):
            read_score(self.ref)

    def test_group_anchor_and_octave_blind_diagnostic(self):
        self.assertEqual(chord_groups([(0, 64), (.03, 60), (.06, 65)]), [[60, 64], [65]])
        self.assertEqual(similarity([[60], [62], [60]], [[72], [72]]), .8)
        self.assertEqual(similarity([[60], [62]], [[62], [60]]), .5)

    def test_lcs_positions(self):
        matched = set()
        self.assertEqual(similarity([[0, 1], [2], [3]], [[0], [2], [3]], matched), 6/7)
        self.assertEqual(matched, {0, 2, 3})

    def test_baseline_requires_same_input_and_detects_losses(self):
        from scripts.regress import regressions
        old = dict(hashes={"pdf.json": "a", "input.json": "b"}, flags=[], opening_exact=True,
                   comparison=None, excerpt=None)
        previous = dict(cases={"x": {}}, results={"x": old})
        new = dict(old, opening_exact=False, flags=["拍号"])
        self.assertEqual(len(regressions(previous, previous["cases"], {"x": new})), 2)
        with self.assertRaises(ValueError):
            regressions(previous, {}, {"x": new})
