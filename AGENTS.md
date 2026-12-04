# AGENTS.md

Instructions for coding agents that work in this repository.

Read [`CONTRIBUTING.md`](CONTRIBUTING.md) first. It holds the icon rules: metadata, file name,
SVG markup, size, border, tests and file scope. Follow it. This file adds only the rules that an
agent needs and that `CONTRIBUTING.md` does not say.

## Rules

- Convert only the artwork that the brand owner or the issue supplies. Never draw, trace or
  replace a brand mark. When no artwork is supplied, stop and ask for it.
- Commit the original SVG first, unchanged. Then commit the converted icon. The review then shows
  only the changes that the rules need.
- Look at the rendered icon at 64, 32 and 20 px wide before you open a pull request. The logo
  must stay clear and must not change shape or color.
- Before each pull request, run:
  - `CHANGED_ICONS="<name>" NEW_ICONS="<name>" bundle exec rails test` (omit `NEW_ICONS` when
    you change an existing icon)
  - `bundle exec rake lint:file_scope`
- Keep your changes inside the file scope that `CONTRIBUTING.md` lists.
- This repository is public. Do not write internal links, team or channel names, private text,
  personal names or email addresses in files, commit messages or pull request text. Git author
  data and `Co-authored-by` trailers are the only exception.
