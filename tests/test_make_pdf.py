import unittest

import numpy as np

from scripts.make_pdf import FOOTER, MM, PAGE_MARGIN, layout


def block(height):
    return dict(img=np.zeros((height, 100), dtype=np.uint8), staff_x=0,
                ink_top=0, ink_bottom=height)


class PaginationTests(unittest.TestCase):
    def paginate(self, heights, title=None):
        # 版心宽、高各 100 mm，便于按毫米构造边界样本。
        blocks = [block(h) for h in heights]
        width = 100 * MM + 2 * PAGE_MARGIN
        pages, counts, _ = layout(blocks, title, width, width + FOOTER)
        actual = []
        for page in pages:
            end = PAGE_MARGIN
            for i, (item, _, y, _, h) in enumerate(page):
                self.assertGreaterEqual(y + 1e-8, end + (3 * MM if i else 0))
                end = y + h
                self.assertLessEqual(end, width - PAGE_MARGIN + 1e-8)
                if item is not title:
                    actual.append(id(item))
        self.assertEqual(actual, list(map(id, blocks)))
        return counts

    def test_compact_title_saves_page(self):
        self.assertEqual(self.paginate([28] * 6, block(5)), [3, 3])

    def test_keep_normal_spacing_if_page_count_unchanged(self):
        self.assertEqual(self.paginate([31, 31, 31, 20, 20]), [2, 3])

    def test_move_one_system_to_lonely_last_page(self):
        self.assertEqual(self.paginate([27] * 4), [2, 2])

    def test_leave_last_page_if_move_would_overflow(self):
        self.assertEqual(self.paginate([13, 13, 55, 50]), [3, 1])

    def test_oversize_system_is_reported(self):
        with self.assertRaises(ValueError):
            self.paginate([101])
