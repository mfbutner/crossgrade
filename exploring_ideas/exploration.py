
from typing import Any, Generic, Mapping, Optional, TypedDict, TypeVar, NotRequired
from unittest import TestCase
import dataclasses



class SubmissionData[T]:
    submission:T

@dataclasses.dataclass(kw_only=True)
class SubmissionSchema:
    output_format: Optional[str] = None
    visibility: Optional[str] = None
    age = 6

class GradingSchema(TypedDict, total = False):
    status: NotRequired[str]
    max_score: NotRequired[float]
    tags: NotRequired[list[str]]

class GradingData[T]:
    def __init__(self,) -> None:
            super().__init__()
            self.grading:T = dict()

class CrossgradeTestCase(MockTestCase):
    def __init__(self,) -> None:
        super().__init__()
    


class MyTests(CrossgradeTestCase, SubmissionData[SubmissionSchema], GradingData[GradingSchema]):

    def test_fun1(self):
        self.grading['max_score'] = 25
        self.submission.visibility = 'hidden'

