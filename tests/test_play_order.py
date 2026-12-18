"""反复和跳房子的演奏顺序。小节下标从零开始。"""
import unittest
import xml.etree.ElementTree as ET

from scripts.check_score import play_order


def score(count, *, starts=(), repeats=(), endings=()):
    root = ET.fromstring("<score-partwise><part/></score-partwise>")
    measures = [ET.SubElement(root[0], "measure", number=str(i + 1)) for i in range(count)]

    def bar(i, location):
        return ET.SubElement(measures[i], "barline", location=location)

    for i in starts:
        ET.SubElement(bar(i, "left"), "repeat", direction="forward")
    for i, times in repeats:
        repeat = ET.SubElement(bar(i, "right"), "repeat", direction="backward")
        if times != 2:
            repeat.set("times", str(times))
    for first, last, number, stop in endings:
        ET.SubElement(bar(first, "left"), "ending", type="start", number=number)
        ET.SubElement(bar(last, "right"), "ending", type=stop, number=number)
    return root


class PlayOrderTests(unittest.TestCase):
    def test_simple(self):
        xml = score(6, starts=[1], repeats=[(3, 2)])
        self.assertEqual(play_order(xml)[0], [0, 1, 2, 3, 1, 2, 3, 4, 5])

    def test_repeat_from_start(self):
        xml = score(5, repeats=[(2, 2)])
        self.assertEqual(play_order(xml)[0], [0, 1, 2, 0, 1, 2, 3, 4])

    def test_two_endings(self):
        xml = score(8, starts=[1], repeats=[(4, 2)],
                    endings=[(4, 4, "1", "stop"), (5, 5, "2", "discontinue")])
        self.assertEqual(play_order(xml)[0], [0, 1, 2, 3, 4, 1, 2, 3, 5, 6, 7])

    def test_multi_measure_endings(self):
        xml = score(9, starts=[0], repeats=[(4, 2)],
                    endings=[(3, 4, "1", "stop"), (5, 6, "2", "stop")])
        self.assertEqual(play_order(xml)[0], [0, 1, 2, 3, 4, 0, 1, 2, 5, 6, 7, 8])

    def test_shared_ending(self):
        xml = score(8, starts=[1], repeats=[(3, 3)],
                    endings=[(3, 3, "1, 2", "stop"), (4, 4, "3", "stop")])
        self.assertEqual(play_order(xml)[0], [0, 1, 2, 3, 1, 2, 3, 1, 2, 4, 5, 6, 7])

    def test_three_passes(self):
        xml = score(5, starts=[1], repeats=[(2, 3)])
        self.assertEqual(play_order(xml)[0], [0, 1, 2, 1, 2, 1, 2, 3, 4])

    def test_independent_sections(self):
        xml = score(8, starts=[0, 3], repeats=[(1, 2), (5, 2)],
                    endings=[(5, 5, "1", "stop"), (6, 6, "2", "stop")])
        self.assertEqual(play_order(xml)[0], [0, 1, 0, 1, 2, 3, 4, 5, 3, 4, 6, 7])

    def test_warn_on_unexpanded_jump(self):
        xml = score(4)
        ET.SubElement(xml[0][2], "words").text = "D.S. al Coda"
        order, message = play_order(xml)
        self.assertEqual(order, [0, 1, 2, 3])
        self.assertIn("未展开", message)
