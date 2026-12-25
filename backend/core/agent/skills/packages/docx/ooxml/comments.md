# OOXML: comments and tracked-change redlines

Comments and tracked changes are stored as separate OOXML parts
(`comments.xml`) and inline markup (`w:ins` / `w:del`), wired up with
relationships and content-type registrations. Hand-rolling them in the
sandbox is error-prone and headless rendering usually does not show
comments, so verify them structurally.

## Preferred path: the document workspace
For comment and redline workflows on a managed document, use the document
workspace tool rather than authoring OOXML by hand — it drives the same
LibreOffice/UNO engine the renderer uses and exposes:
- `add_inline_comment` / `add_comment` — anchor a comment to found text
- `list_comments` — enumerate existing comments
- tracked-change-aware edits

Create or open a document workspace from the source document, apply the
comment/redline actions, then materialize the result.

## If you must touch OOXML directly
- A comment needs: a `commentRangeStart`/`commentRangeEnd` pair around the
  anchored runs, a `commentReference` run, an entry in `word/comments.xml`,
  a relationship in `word/_rels/document.xml.rels`, and a content-type
  override in `[Content_Types].xml`. Missing any one corrupts the file.
- A tracked replacement is a `w:del` (wrapping `w:delText`) plus a `w:ins`
  (wrapping the new `w:r`/`w:t`), both carrying `w:author` and `w:date`.
- After any such edit, re-open the file with `python-docx` to confirm it
  still parses, and render to confirm tracked changes appear.
