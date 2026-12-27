# Crossgrade

## Terminology

- **PL** stands for PrairieLearn.
- **GS** stands for Gradescope.

## Responses

- Be brief in responses and avoid being overly verbose. However, when specifically asked for more detail on a topic, feel free to fully expound on it. 
- When referencing an item within the spec give a name/brief description of the item instead of just referencing it as "§X item Y"
    - Ex: Instead of  "§6 item 6" say "§6 item 6 (Should score_floor/score_ceiling exist at the TestCase or per-test level, in addition to run level?)
- Always apply the unslop skill in conversation

## Platform docs

`docs/references.md` links the official PL and GS documentation. Read the relevant page before writing or changing anything that depends on how PL or GS behaves.

## Before pushing

- Run `scripts/check`. It takes about two minutes and needs Docker.
- If the change touches `crossgrade/isolation.py`, `crossgrade/adapters/`, or anything a student can see, run the `mattpocock-skills:code-review` skill on it too.

## Agent skills

### Issue tracker

Issues live as GitHub issues in `mfbutner/crossgrade`, managed via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

The five canonical triage roles, used verbatim as label strings. See `docs/agents/triage-labels.md`.

### Domain docs

`GLOSSARY.md` and `docs/adr/` take precedence over `SPEC.md`, most of which isn't built. See `docs/agents/domain.md`.