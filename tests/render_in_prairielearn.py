"""Call the results element's `render()` the way PrairieLearn does.

This runs inside PrairieLearn's image with its Python. It reads one JSON request per line and
writes one JSON response per line.
"""

import json
import os
import shutil
import sys
import traceback
from pathlib import Path
from typing import Any

PRAIRIELEARN = "/PrairieLearn/apps/prairielearn/python"
ELEMENT = Path("/element")
COURSE = Path("/tmp/course")


def main() -> None:
    sys.path.insert(0, PRAIRIELEARN)
    os.chdir(ELEMENT)
    controller = ELEMENT / json.loads((ELEMENT / "info.json").read_text())["controller"]
    module: dict[str, Any] = {"__file__": str(controller)}
    exec(compile(controller.read_text(), controller, "exec"), module)

    for line in sys.stdin:
        request = json.loads(line)
        shutil.rmtree(COURSE, ignore_errors=True)
        for name, content in request["files"].items():
            path = COURSE / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        data = request["data"]
        data["options"] = {
            "question_path": str(COURSE / "questions/q"),
            "client_files_question_path": str(COURSE / "questions/q/clientFilesQuestion"),
            "client_files_course_path": str(COURSE / "clientFilesCourse"),
            "server_files_course_path": str(COURSE / "serverFilesCourse"),
        }
        try:
            response = {"html": module["render"](request["element"].encode(), data)}
        except Exception:
            response = {"error": traceback.format_exc()}
        print(json.dumps(response), flush=True)


if __name__ == "__main__":
    main()
