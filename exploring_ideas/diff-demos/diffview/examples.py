"""Two example expected/actual output pairs for the diff prototype.

SHORT_* is a ~7-line program-output example with a word typo, a digit
transposition, and trailing whitespace -- small enough that no collapsing
is needed.

LONG_* is a generated ~160-line grade report with a handful of mutations
scattered across it, so most of the file collapses into "unchanged lines"
sections while still exercising jump-between-changes navigation.
"""

# --- Short example -----------------------------------------------------

SHORT_EXPECTED = """Running test suite...
Test 1: PASS
Test 2: PASS
Test 3: FAIL (expected 42, got 41)
Test 4: PASS
Test 5: PASS
Result: 4/5 tests passed"""

SHORT_ACTUAL = """Runing test suite...
Test 1: PASS
Test 2: PASS
Test 3: FAIL (expected 42, got 14)
Test 4: PASS
Test 5: PASS
Result: 3/5 tests passed"""


# --- Long example --------------------------------------------------------

def _grade_for(final: int) -> str:
    if final >= 93:
        return "A"
    if final >= 90:
        return "A-"
    if final >= 87:
        return "B+"
    if final >= 83:
        return "B"
    if final >= 80:
        return "B-"
    if final >= 77:
        return "C+"
    if final >= 73:
        return "C"
    if final >= 70:
        return "C-"
    if final >= 60:
        return "D"
    return "F"


def _fmt(i: int, raw: int, curve: int, final: int, grade: str) -> str:
    return f"Student {i:03d}: raw={raw:<3} curve=+{curve} final={final:<3} grade={grade}"


def _build_long_pair(n_students: int = 160):
    curve = 3
    students = []
    for i in range(1, n_students + 1):
        raw = 55 + (i * 37) % 46  # deterministic spread, 55-100
        final = min(raw + curve, 100)
        students.append([i, raw, curve, final])

    expected_finals = [s[3] for s in students]
    expected_body = [_fmt(i, raw, c, final, _grade_for(final)) for i, raw, c, final in students]

    actual_finals = list(expected_finals)
    actual_body = list(expected_body)
    mutations = []

    # 1. Off-by-one curve bug on student 040 -> crosses a grade boundary.
    idx = 39
    i, raw, c, final = students[idx]
    wrong_final = final - 1
    actual_finals[idx] = wrong_final
    actual_body[idx] = _fmt(i, raw, c, wrong_final, _grade_for(wrong_final))
    mutations.append("Student 040: off-by-one curve, changes the letter grade")

    # 2. Trailing whitespace on student 075 (line is otherwise identical).
    idx = 74
    actual_body[idx] = actual_body[idx] + "   "
    mutations.append("Student 075: trailing whitespace (line reads identical)")

    # 3. Garbled grade letter on student 100 (fat-finger 'B' -> '8').
    idx = 99
    i, raw, c, final = students[idx]
    correct_grade = _grade_for(final)
    typo_grade = correct_grade.replace("B", "8") if "B" in correct_grade else correct_grade + "?"
    actual_body[idx] = _fmt(i, raw, c, final, typo_grade)
    mutations.append("Student 100: garbled grade letter")

    # 4. Rounding bug on student 130.
    idx = 129
    i, raw, c, final = students[idx]
    wrong_final = final + 1
    actual_finals[idx] = wrong_final
    actual_body[idx] = _fmt(i, raw, c, wrong_final, _grade_for(wrong_final))
    mutations.append("Student 130: rounding bug bumps final score by 1")

    # 5. Missing student record entirely (student 155 dropped from output).
    idx = 154
    removed = actual_body.pop(idx)
    actual_finals.pop(idx)
    mutations.append("Student 155: record missing entirely from output")

    def _footer(finals, n):
        passing = sum(1 for f in finals if f >= 60)
        avg = sum(finals) / len(finals)
        return f"Summary: {n} students, class average final = {avg:.1f}, passing = {passing}/{n}"

    expected_header = [
        "Grade Report -- CS 225 Midterm",
        "Generated: 2026-07-19",
        f"Students evaluated: {n_students}",
        "",
    ]
    actual_header = [
        "Grade Report -- CS 225 Midterm ",  # trailing space typo in the title
        "Generated: 2026-07-19",
        f"Students evaluted: {n_students}",  # typo: evaluated -> evaluted
        "",
    ]
    mutations.append("Header: trailing space on title, 'evaluated' -> 'evaluted'")

    expected = expected_header + expected_body + ["", _footer(expected_finals, n_students)]
    actual = actual_header + actual_body + ["", _footer(actual_finals, len(actual_finals))]

    return "\n".join(expected), "\n".join(actual), mutations


LONG_EXPECTED, LONG_ACTUAL, LONG_MUTATIONS = _build_long_pair()
