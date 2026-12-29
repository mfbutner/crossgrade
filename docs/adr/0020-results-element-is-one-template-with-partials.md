# The results element is one main template with partials

An instructor can change how results look by supplying their own mustache files. The element renders one main template, which can use any number of named partials. Our defaults are a main template and the partials `header`, `footer`, `test`, `test-group` and `ungradable`. An instructor replaces one by supplying a partial with the same name, or adds one under a new name. This doesn't need PrairieLearn's element extensions, because an element can read files from the course directly.

Fields don't leak inward. Mustache looks in the enclosing objects for a field it can't find, so a test without a description would show its test group's description. The element prevents this. A template names the outer object instead, as in `{{group.name}}` or `{{results.score}}`. There is no way to turn this off, because a partial written for one setting could show wrong values under the other.

## Considered options

- **One replaceable template for each region.** An instructor couldn't reorder the regions or add one.
- **Choose a template by a `kind` field on each test.** Mustache can already do this with a yes/no field, as in `{{#is_memory_test}}`, so we document that pattern.
- **Check every variable a template uses against `results.json`.** Most fields are optional, and mustache authors rely on a missing one showing nothing. A template can list the fields it needs in a comment, `{{! required: name, points }}`, and only those are checked.

## Consequences

- Our templates get no special treatment. They use the same rules and the same data as an instructor's.
- Mustache shows nothing for a partial that doesn't exist, so the element has to check for that and raise an error.
- An ungradable run uses the `ungradable` partial instead of the main template, so a custom main template can't forget to handle it.
- A grading job that failed gets a fixed message that no template can change.
- Templates come from `serverFilesCourse` by default. Students could download them from `clientFilesCourse`.

Full design: [SPEC.md](../../SPEC.md) §6 item 1 (the PrairieLearn results element).
