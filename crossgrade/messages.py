"""What a student is told about a run that couldn't be graded."""

from crossgrade.result import Fault, UngradableReason

_NO_GRADE = "No grade was produced. Any 0 shown here is not a grade."


def student_message(reason: UngradableReason) -> str:
    if reason.fault is not Fault.SUBMISSION:
        return (
            "Your submission could not be graded because of a problem with the "
            f"autograder. This was not caused by your submission. {_NO_GRADE}\n\n"
            "Please contact your instructor."
        )
    if reason.fault_declared:
        return (
            f"Your submission could not be graded. {_NO_GRADE}\n\n"
            f"{reason.message}\n\nPlease fix this and resubmit."
        )
    return (
        f"Your submission could not be graded because of an error in your code. {_NO_GRADE}"
        f"\n\n{reason.error_type}: {reason.message}\n\n"
        "Please fix this and resubmit. If you believe your code is correct, contact your "
        "instructor."
    )
