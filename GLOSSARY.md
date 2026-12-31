# Crossgrade

Crossgrade runs an instructor's test suite against a student's submission and reports the result to whichever grading platform launched it. This glossary fixes the words used for that job.

## Language

### People and platforms

**Harness**:
Crossgrade itself, as opposed to the code a course writes on top of it.
_Avoid_: Framework, autograder

**Course**:
The owner of the grading code Crossgrade runs: its tests, data model, sections and projection chains.
_Avoid_: Class, assignment

**Instructor**:
A person who writes or maintains a course's grading code.
_Avoid_: Author, test author, course author

**Platform**:
A deployment target that supplies a submission and receives a result, such as PrairieLearn (PL) or Gradescope (GS). A course may declare platforms of its own.
_Avoid_: Profile, target

**Active platform**:
The one platform a given run is reporting to. It is always stated, never inferred.

**Adapter**:
The part of the harness that knows where a platform puts the submission and where it expects the result.

**Platform input**:
Read-only data a platform hands to a run besides the submission itself, such as question parameters or earlier attempts.
_Avoid_: Metadata

**Platform bundle**:
The ready-made models, projection chains and emitter the harness ships for one platform. Adopting one ties a course's tests to that platform.

### Submissions and files

**Submission**:
The student's work being graded. Never the record of results about it.

**Submission record**:
The one set of run-wide values a course's tests write during a run, reported alongside the individual test results.
_Avoid_: Submission (for this record), submission data

**Student program**:
What the student submitted, once it is running. Never the instructor's tests, which are always called tests.
_Avoid_: Program (unqualified)

**Student process**:
Any process the harness starts on a test's behalf with the student's restricted access. This includes the student program, and also a compiler working on the student's files.

**Working copy**:
The copy of the submission that tests and student processes use during a run. It is distinct from the directory the platform supplied.
_Avoid_: Submission root, submission directory

**Fixture**:
A complete stand-in for what a platform supplies, kept by a course for local runs. Each scenario is its own fixture.

### Models

**Data model**:
Everything a course declares it wants to track, made up of a submission model and a per-test model.
_Avoid_: Schema

**Submission model**:
The half of a data model that defines the submission record.
_Avoid_: Submission schema

**Per-test model**:
The half of a data model that defines what is recorded for each test.
_Avoid_: Grading fields, per-test vocabulary

**Projection model**:
Any model passed from one transform to the next within a projection chain.

**Platform model**:
The projection model a chain ends at, holding what one platform needs in the harness's own terms.

**Emitted model**:
The exact shape written for a platform, in that platform's terms. The same word can mean different things here and in a platform model: a GS score is in points.
_Avoid_: Platform model (for this shape)

**Schema**:
The results format a platform defines or reads. Never a course's own model.

### Producing a result

**Run result**:
The complete, unmodified record of what happened in one run, before any totalling or reordering.

**Transform**:
One replaceable step that takes a model and returns a new one.
_Avoid_: Serializer step

**Projection chain**:
The ordered transforms that turn a run result into one platform's model.
_Avoid_: Serializer

**Emitter**:
The part that turns a platform model into the bytes a platform reads.
_Avoid_: Serializer

**Emergency writer**:
The last-resort path that reports an ungradable run when the emitter itself fails.

**Results element**:
The PL element that shows a student the result of a run.
_Avoid_: Renderer, results display

**Region**:
One of the three areas the results element shows by default, in order: the header, the tests and the footer.
_Avoid_: Section, panel

**Test group**:
One or more tests the results element shows together, with the information that applies to all of them.
_Avoid_: Section, category

**Program run**:
One execution of a student program, as shown to a person: what it was given, what it produced and how it ended.
_Avoid_: Run (unqualified)

**Matching output**:
Output with the same words as the expected output, in the same order. A word is a run of characters with no whitespace in it, so spacing and line breaks don't matter.

**Diff**:
A line-by-line comparison of the output a test expected and what the student program printed to stdout.

### Grading

**Score**:
The fraction, from 0.0 to 1.0, of what a test is worth that was earned.
_Avoid_: Points, percentage

**Partial credit**:
A score of more than 0.0 and less than 1.0. A test that earns it is shown as failed, because the student still has something to fix.

**Total score**:
The fraction, from 0.0 to 1.0, of what the whole submission is worth that was earned.
_Avoid_: Score (for the whole run), total points

**Points**:
A score or total score converted to a platform's own scale. Only some platforms use them.

**Section**:
A named group of tests that share a portion of the grade. Unrelated to how tests are divided into classes.
_Avoid_: Category, group

**Main**:
The default section, holding every test not assigned to another one.

**Scope**:
What a weight is a fraction of: the enclosing section, or the whole submission.

**Weight**:
The fraction of its scope that a test or section is worth.
_Avoid_: Points, max points

**Regular-credit pool**:
The weighted tests and sections that together make up exactly 1.0 of a scope's grade, before penalties and extra credit.
_Avoid_: The pool, weighted pool, graded pool, 100% pool

**Extra-credit pool**:
The combined contribution of tests that can only add to a grade.

**Penalty pool**:
The combined contribution of tests that can only subtract from a grade.

**Pool cap**:
A limit on how much an extra-credit pool may add or a penalty pool may subtract.

### When something goes wrong

**Ungradable**:
Describes a run that stopped without producing a grade. Any zero a platform shows for it is not a grade.
_Avoid_: Failed, errored

**Submission fault**:
A problem caused by the student's work. It fails one test, or makes the run ungradable if it blocks grading.
_Avoid_: Student error, student-attributable

**Instructor fault**:
A problem caused by a course's grading code or configuration, including misuse the harness detects. It makes the run ungradable.
_Avoid_: Course fault, harness-attributable

**Harness fault**:
A bug in Crossgrade itself. It makes the run ungradable.
_Avoid_: Harness-attributable (which also covered instructor faults)
