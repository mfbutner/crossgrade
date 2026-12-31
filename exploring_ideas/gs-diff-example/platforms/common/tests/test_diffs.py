"""Every kind of diff that Crossgrade can send to Gradescope."""

from crossgrade import CrossgradeTestCase

RECEIPT = "Order received\nApples   3   1.50\nPears    2   2.00\nTotal: 3.50\n"
TABLE = "".join(f"{n} squared is {n * n}\n" for n in range(1, 61))
MARKUP = "#include <stdio.h>\n<b>not bold</b> &amp; <script>alert(1)</script>\n"


class TestDiffs(CrossgradeTestCase):
    def check(self, name: str, expected: str, *, hide_expected: bool = False) -> None:
        result = self.run_student_program(["python3", "student.py", name])
        self.assert_output(result, expected, hide_expected=hide_expected)

    def test_1_small(self) -> None:
        self.check("receipt", RECEIPT)

    def test_2_unchanged_lines_are_collapsed(self) -> None:
        self.check("table", TABLE)

    def test_3_markup_is_text(self) -> None:
        self.check("markup", MARKUP)

    def test_4_too_long_to_show_all_of(self) -> None:
        self.check("long", "".join(f"line {n}\n" for n in range(1, 1201)))

    def test_5_hidden_expected_output(self) -> None:
        self.check("receipt", RECEIPT, hide_expected=True)

    def test_6_two_comparisons_and_partial_credit(self) -> None:
        for name, expected in (("receipt", RECEIPT), ("table", TABLE)):
            result = self.run_student_program(["python3", "student.py", name])
            self.does_out_match(result, expected)
        self.cur_test.score = 0.5
        self.cur_test.message = "Neither output is right, but both are close."

    def test_7_plain_text(self) -> None:
        self.fail("This test has no diff, so it is plain text: <stdio.h>   three spaces")
