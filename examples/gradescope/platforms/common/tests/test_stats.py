"""Grades stats.py, which must define mean(numbers) and median(numbers)."""

import importlib
import sys
from typing import Any, override

from crossgrade import CrossgradeTestCase, UngradableSubmissionError, weight


class TestStats(CrossgradeTestCase):
    stats: Any

    @classmethod
    @override
    def setUpClass(cls) -> None:
        if not (cls.student_dir / "stats.py").exists():
            raise UngradableSubmissionError("Your submission has no file named stats.py.")
        sys.path.insert(0, str(cls.student_dir))
        try:
            cls.stats = importlib.import_module("stats")
        except SyntaxError as error:
            raise UngradableSubmissionError(
                f"stats.py is not valid Python: {error}"
            ) from error

    @weight(0.2)
    def test_mean_of_one_number(self) -> None:
        self.assertEqual(self.stats.mean([4]), 4)

    # The tests without a weight split the other 0.8 equally.

    def test_mean(self) -> None:
        self.assertEqual(self.stats.mean([1, 2, 6]), 3)

    def test_median_of_odd_count(self) -> None:
        self.assertEqual(self.stats.median([5, 1, 3]), 3)

    def test_median_of_even_count(self) -> None:
        self.assertEqual(
            self.stats.median([4, 1, 3, 2]), 2.5,
            "the median of an even count is the mean of the middle two",
        )

    def test_median_of_nothing(self) -> None:
        self.assertIsNone(self.stats.median([]))
