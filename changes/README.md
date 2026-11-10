# Changelog fragments

Every user-visible change adds one fragment file here instead of editing
`CHANGELOG.md` directly (towncrier style). This keeps parallel branches from
conflicting on the changelog.

- Name: `changes/YYYY-MM-DD-<short-slug>.md` (the date the change was written).
- Content: one or two sentences in the past or present tense, written for
  users of the package. Mention new settings in backticks.
- One fragment per change. Do not edit another change's fragment.

At release time the maintainer folds all fragments into a new `CHANGELOG.md`
section and deletes them (this README stays).
