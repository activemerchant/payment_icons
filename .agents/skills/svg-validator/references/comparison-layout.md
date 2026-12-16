# Validation image layouts

Choose the layout from the correction needed. A PASS does not need two identical before-and-after panels. Keep the neutral canvas, Arial typography, large border previews, and light and dark host backgrounds described below.

## Choose a layout

| Finding | Image | Report explanation |
| --- | --- | --- |
| PASS with no visual correction proposed, including optional size advice | `preview`: submitted icon, with light and dark backgrounds as the two columns | No corrections required; list any optional advice separately. |
| Source-only corrections, such as title, ID, filename, or single-line formatting | `preview`: submitted icon on both backgrounds | Show the exact required source edits. The image does not illustrate these changes. The verdict remains FAIL when a mandatory rule fails. |
| A supported correction changes the visible border, spacing, color, or artwork | `comparison`: submitted and proposed sources | Describe the specific visual correction. |
| No justified proposed source, or missing rendering evidence | `preview`, with an unavailable state when needed | State the unresolved correction or missing check. Do not invent an after image. |

When one source cannot render but a justified correction can, a comparison with an explicitly unavailable panel can still explain the fix. Do not use historical revisions as before-and-after inputs unless the user asks for a revision comparison.

## Preserve and prepare the sources

1. Grade the submission and preserve its exact bytes as `submitted.svg`.
2. If a correction is supported by the findings, create a separate `recommended.svg`. Preserve brand artwork, colors, transforms, title, and accessibility metadata unless that property needs correction. Validate that copy separately; the verdict still grades the original.
3. Select preview or comparison using the table above. Do not create a duplicate recommended file for a PASS. A source-only correction can have a corrected SVG without an after panel.

Use a new review folder outside the repository clone, such as `/tmp/svg-validator/<Icon>/<YYYY-MM-DD-HHMMSS>/`. Store the submitted source, proposed source when needed, `report.md`, image specification, PNG, and renderer evidence there. Keep scratch renders under `/tmp`.

## File size labels

The renderer measures the source SVG bytes, including any terminal line ending, and adds a label such as **SVG file size: 2.31 KB (2,367 bytes)**. KB means 1,024 bytes, as in the CI size test (15 KB limit, 10 KB recommendation). These labels describe the SVG source, not the generated PNG. The report, not the image, gives the size verdict.

In preview mode, place the submitted size beneath each light and dark background heading. In comparison mode, place each source's size beneath its submitted or proposed heading. If identical renders collapse into preview mode, show the submitted size. Do not enter sizes in the JSON specification; measure them from the files to avoid stale labels. A readable source can still have a measured size when rendering fails. If the file is absent or unreadable, display **SVG file size unavailable**.

## Preview specification

Use `mode: "preview"` with one `icon` source. The image columns are **Light background** and **Dark background**, with enlarged, actual-size, and smaller previews. There are no BEFORE or AFTER labels.

```json
{
  "mode": "preview",
  "title": "milpay: validation preview",
  "subtitle": "PASS. No corrections required.",
  "icon": { "svg": "submitted.svg" },
  "note_title": "Submitted icon",
  "note": "The required border remains visible around the dark inner fill.",
  "footer": "The same submitted source appears on both host backgrounds."
}
```

For source-only corrections, use a subtitle such as `Source changes required. See the report for the exact edits.` Do not label that preview as a PASS. For unavailable rendering, use `"svg": null` with an `unavailable_reason`, or supply the source and retain the renderer's failure evidence.

## Comparison specification

Use `mode: "comparison"` for a visible correction. Keep changes limited to the findings.

```json
{
  "mode": "comparison",
  "title": "Ministop: border recommendation",
  "subtitle": "Replace the rectangle border with the required two-path template.",
  "before": {
    "svg": "submitted.svg",
    "heading": "Submitted icon",
    "note_title": "Current border",
    "note": "Two rectangles; final shape uses a 7% black stroke."
  },
  "after": {
    "svg": "recommended.svg",
    "heading": "Proposed border correction",
    "note_title": "Required border",
    "note": "Outer path at opacity=\".07\" plus the inset filled path."
  },
  "footer": "Logo and yellow fill preserved. The after panel is a proposed correction."
}
```

The renderer accepts earlier specifications without `mode`. An `icon` selects preview; `before` and `after` select comparison. If both sources produce identical pixels and dimensions at every rendered size on both backgrounds, it collapses the comparison into one submitted-icon preview and records the reason. It does not infer PASS from matching renders. Treat this as a fallback; choose the correct mode and report caption before publishing. Equal renders at tested sizes do not prove source equivalence.

## Render and inspect

```bash
uv run --no-config --no-project --default-index https://pypi.org/simple --with pillow python "$SKILL_DIR/scripts/render_comparison.py" --spec '/path/to/review/visual.json' --output '/path/to/review/validation.png'
```

The existing script name supports both layouts. The bundled rendering workflow requires macOS: it uses Pillow, `rsvg-convert` (Homebrew `librsvg`), macOS `sandbox-exec`, and the macOS Arial fonts. On another system, render with another local, network-isolated tool if one is available and record which one; otherwise mark the visual checks `Not checked` and report the result as INCOMPLETE. It blocks network access and rejects active content and nonlocal resource references. It accepts an `image` element with `data:image/png;base64,...` data only when the data decodes to a valid PNG, because that input is allowed with an advisory. Preview restrictions are separate from the submission rubric and are not automatic reasons to fail an icon.

The JSON output records the actual layout, render sizes, source `size_bytes` for each panel (`null` when unavailable), and failures. The top-level `bytes` field describes the generated PNG. Exit code 2 means the PNG contains an unavailable source. Inspect that reason before writing the report; other failures may produce no PNG.

Both layouts are 1280 pixels wide. Enlargements use the same scale on both backgrounds, capped at 494 by 312 pixels. A 38 by 24 pixel icon renders at 13x. For icons that fit the sample area, the preview also displays native and 75% size renders on both backgrounds; integer rounding can affect their output dimensions. Missing pixel dimensions produce labeled reference-size previews. If native or smaller previews cannot fit, or rounding makes the smaller preview the same size, complete those required visual checks separately and record the evidence.

View the PNG before delivery. Check label fit, file sizes against the source bytes, scale, host backgrounds, and source-specific notes. Confirm that preview captions do not imply an unearned PASS, and that comparisons show a supported visible change. Do not strengthen the border, recolor the logo, or alter opacity for emphasis.

## Local and GitHub handoff

By default, show the Markdown report and give the path of the saved PNG beside it. A local PNG path cannot serve as a GitHub attachment URL.

When the person who runs the skill asks to post to a PR and has the access, follow `pull-requests.md` to post the Markdown report and validation PNG together. Use **Validation preview** in the report for preview mode and **Visual comparison** for comparison mode. Verify the comment and attachment. Do not claim the GitHub upload succeeded unless observed. Open the saved PNG when asked.
