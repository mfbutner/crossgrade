"""Shows each example results file without running a grader."""

import json
from pathlib import Path

FAILED_JOB = "failed grading job"


def examples_directory(data):
    course = Path(data["options"]["server_files_course_path"]).parent
    return course / "elements" / "flexible-autograder-results" / "examples"


def generate(data):
    names = sorted(path.stem for path in examples_directory(data).glob("*.json"))
    data["params"]["examples"] = [
        {"name": name, "first": "true" if index == 0 else "false"}
        for index, name in enumerate([*names, FAILED_JOB])
    ]


def grade(data):
    chosen = data["submitted_answers"]["example"]
    (name,) = [
        answer["html"].strip() for answer in data["params"]["example"] if answer["key"] == chosen
    ]
    if name == FAILED_JOB:
        feedback = {"succeeded": False, "message": "The grading job took too long."}
    else:
        results = json.loads((examples_directory(data) / f"{name}.json").read_text("utf-8"))
        feedback = {"succeeded": True, "results": results}
    data["feedback"].clear()
    data["feedback"].update(feedback)
    data["score"] = feedback.get("results", {}).get("score", 0)
