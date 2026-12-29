# The results element has its own format, independent of Crossgrade

The PrairieLearn results element, `flexible-autograder-results`, displays a documented `results.json` format that any grader can write. Crossgrade is one program that writes it. An early design copied Crossgrade's own records, such as which student programs ran in `setUpClass`, and that would have tied how results look to how one grader works.

The element displays every field it is given, unless the field is marked hidden. What to send is the grader's decision. The file needs only what PrairieLearn needs, which is `score`, or `gradable: false`. A compressed file also names its encoding.

Any value can be written as an object that says how to treat it, such as `{"value": "1 2 3", "hidden": true}`. A plain string is short for visible, plain text.

## Considered options

- **Reject fields the format doesn't define.** This would catch a misspelled `hidden`, but an instructor's own fields and templates would become second class.
- **List hidden fields by name beside the data**, as in `"hidden": ["stdin"]`. The mark would be separate from what it hides, and a text format would need another list.
- **Show a placeholder for each hidden test.** We show one note saying that hidden tests exist, so a student who passes every visible test knows why they don't have full marks.

## Consequences

- Crossgrade must translate its own records into this format. It writes `at_fault: "grader"` for a harness fault, and puts what a class ran in `setUpClass` in a test group.
- Hidden data is in `results.json`, and the element is what keeps it from students. It removes hidden data before calling a template, except on PrairieLearn's manual grading page, so a custom template can't reveal it.
- A misspelled `hidden` goes unnoticed and shows the value to students.
- Student output is always escaped, with no setting to change that. Otherwise a student program could print a script that runs in an instructor's browser.
- `score`, `gradable` and `format_errors` stay outside the compressed data, because PrairieLearn reads them itself.

Full design: [SPEC.md](../../SPEC.md) §6 item 1 (the PrairieLearn results element).
