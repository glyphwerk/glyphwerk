---
name: glyphwerk-release
description: Accept and publish a translation build with proof - byte-level acceptance against the last release, title and version check, before/after images, readback of every published file, and cleanup of older releases. Use before tagging a release, publishing patches, or posting release news for a Glyphwerk project.
---

# Accept and publish a release

## Acceptance (before anything is public)

1. **Diff against the last release, not the last build.** Apply every change file made since the last release and compare the candidate byte by byte; every changed byte must belong to a listed change. Unexplained bytes mean red.
2. **Gates:** run all text and binary gates (`glyphwerk gate ...`, `glyphwerk l10n check`). Errors block.
3. **Title and version:** look at the title screen image of the candidate. The version shown must equal the release tag.
4. **Images:** open every after-image yourself. A fix without a before/after image from the real game is not listed as fixed.
5. **Offsets:** when a report names byte offsets, count them from dumped bytes, never by hand.
6. **Crashes:** replay every bot crash on the original ROM; only crashes the original lacks block the release.

## Publish

1. Build patches with `glyphwerk release` / `glyphwerk bps`, record MD5 and SHA-256 of base and output.
2. Tag, upload, then **read back**: download every asset and compare hashes; load every image link (HTTP 200); check the web patcher serves the same patches.
3. Update everything that names a version in one go: README (text, title images, English section), organisation profile, `llms.txt`, machine-readable stats, changelog with images.
4. Older releases stay for developers: prefix their titles with "Archive:" and add a first line that points to the current release; the newest release stays "latest".
5. News text passes the decisions gate before posting.

## Rules

- Never ship a patch to a base the project promised not to touch (for example a fix for the original game that its author has not approved).
- Collect small wording reports into one bundled update instead of many single releases.
- Report hashes, links and what was checked; say plainly what was not checked.
