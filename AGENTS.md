# AGENTS.md

Instructions for coding agents that work in this repository.

Read [`CONTRIBUTING.md`](CONTRIBUTING.md) first. It holds the icon rules: metadata, file name,
SVG markup, size, border, tests and file scope. Follow it. This file adds only the rules that an
agent needs and that `CONTRIBUTING.md` does not say.

## Icon contributions

These rules apply when you add or change an icon.

- Convert only the artwork that the brand owner or the issue supplies. Never draw, trace or
  replace a brand mark. When you must convert artwork and none is supplied, stop and ask for it.
- Keep the original SVG locally to compare with the converted icon. Commit the original only
  after you check that it is suitable for a public repository, for example that it holds no
  private metadata. A separate commit for the original is optional.
- Check the rendered icon with the svg-validator skill in
  [`.agents/skills/svg-validator/SKILL.md`](.agents/skills/svg-validator/SKILL.md) before you
  open a pull request. It checks the declared 38×24 size and a smaller and a larger size, on
  light and dark backgrounds, with a local renderer and no network access. Report `INCOMPLETE`,
  not a pass, when visual evidence is missing.
- Run `CHANGED_ICONS="<name>" NEW_ICONS="<name>" bundle exec rails test` (omit `NEW_ICONS` when
  you change an existing icon) and `bundle exec rake lint:file_scope`. Keep an icon contribution
  inside the file scope that `CONTRIBUTING.md` lists.

## Maintenance changes

Changes to tests, CI, dependencies, tasks or agent skills are allowed when the task asks for
them. `bundle exec rake lint:file_scope` then gives a warning, and a maintainer reviews the
change. Run `bundle exec rails test` before you open a pull request.

## Every change

This repository is public. Do not write internal links, team or channel names, private text,
personal names or email addresses in files, commit messages or pull request text. Use a public
GitHub handle to name a person. Git author data and `Co-authored-by` trailers are the only
exception.
