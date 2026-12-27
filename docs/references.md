# Platform documentation

Official documentation for the platforms Crossgrade runs on, and what each page covers.

## PrairieLearn

- [External grading](https://docs.prairielearn.com/externalGrading/): enabling an external grader, the directories in the grading container, the grading process, the results format, and running it locally.
- [Questions](https://docs.prairielearn.com/question/overview/): a question's directory structure, `info.json`, `question.html`, `server.py`, and partial credit.
- [Question runtime environment](https://docs.prairielearn.com/question/runtime/): the environment question code runs in, and installing Python libraries in a course.
- [Building elements](https://docs.prairielearn.com/devElements/): an element's files, its functions, the `data` dictionary, and dependencies.
- [Building element extensions](https://docs.prairielearn.com/elementExtensions/): an extension's files, its Python controller, and dependencies.
- [Assessments](https://docs.prairielearn.com/assessment/overview/): starting page for assessment configuration.

## Gradescope

- [Autograder specifications](https://gradescope-autograders.readthedocs.io/en/latest/specs/): the container's file hierarchy, the `results.json` format, test and output visibility, and leaderboards.
- [Manual Docker configuration](https://gradescope-autograders.readthedocs.io/en/latest/manual_docker/): requirements for a custom image, private Docker Hub repositories, and running images locally.
- [Submission metadata](https://gradescope-autograders.readthedocs.io/en/latest/submission_metadata/): the submission metadata file, and rate limiting schemes.
- [gradescope-utils](https://github.com/gradescope/gradescope-utils): Gradescope's Python package for autograders, whose decorators inspired Crossgrade's style. [`test_simple.py`](https://github.com/gradescope/autograder_samples/blob/master/python/src/tests/test_simple.py) shows them in use.
