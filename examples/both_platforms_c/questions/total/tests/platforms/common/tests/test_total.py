"""Grades total.c, which must print the sum of the integers it reads."""

from pathlib import Path
from typing import override

from crossgrade import CrossgradeTestCase, UngradableSubmissionError


class TestTotal(CrossgradeTestCase):
    @classmethod
    @override
    def setUpClass(cls) -> None:
        if not (cls.student_dir / "total.c").exists():
            raise UngradableSubmissionError("Your submission has no file named total.c.")
        # The sanitizer makes a segmentation fault name the line that caused it.
        cls.compile_student_program("gcc -Wall -g -fsanitize=address total.c -o total")

    def check(self, numbers: str, expected: str, *, hide_details: bool = False) -> None:
        result = self.run_student_program(
            "./total", stdin=numbers, hide_details=hide_details,
            max_output=max(100_000, 10 * len(expected)),
        )
        self.assertEqual(result.exit_code, 0, "total did not exit normally")
        # This message doesn't include the output, so it is safe with hide_details.
        self.assertTrue(result.stdout.split() == [expected], "the total is wrong")

    def test_one_number(self) -> None:
        self.check("5\n", "5")

    def test_several_numbers(self) -> None:
        self.check("1 2 3\n4\n", "10")

    def test_negative_numbers(self) -> None:
        self.check("7 -10\n", "-3")

    def test_hidden_input(self) -> None:
        numbers = (Path(__file__).parent / "hidden_input.txt").read_text()
        self.check(numbers, "5050", hide_details=True)
