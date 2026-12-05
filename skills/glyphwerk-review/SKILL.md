---
name: glyphwerk-review
description: Prepare and support human review of AI drafts in a Glyphwerk catalog - start the local review workshop, pre-sort drafts by findings and style hints, propose more natural wording, and report progress with glyphwerk l10n stats. Use when asked to review AI translations, make drafts sound human, or show translation progress.
---

# Help people review AI drafts

You prepare; people decide. You may suggest wording, but approvals (`reviewed_by`) come only from named people in the review workshop or the team's translation tool.

## Steps

1. **Progress first.**
   ```bash
   glyphwerk l10n stats --catalog catalog.json --profile PROFILE --glossary terms.json --html progress.html
   ```
   Report translated, reviewed, AI drafts waiting, errors, and the `next_steps` list.
2. **Pre-sort.** Run `glyphwerk l10n check ... --style style.json` and group the AI drafts (`"review": "ai"`) into: errors (must fix), style hints (should look at), clean (quick approval).
3. **Make drafts sound human.** For drafts with style hints, propose a rewrite per entry: shorter sentences, spoken word order, modal particles where a person would use them, no stiff connectors. Keep control codes and official terms. Put proposals in `target` only if the user asked you to edit; otherwise list them.
4. **Start the workshop** for the reviewer:
   ```bash
   glyphwerk l10n review --catalog catalog.json --profile PROFILE --glossary terms.json --style style.json \
     --reviewer NAME --consensus 2 --out catalog.json --open
   ```
   It runs on 127.0.0.1 only. Each reviewer uses their own name.
5. **After the session**, run `l10n stats --previous` with the earlier stats JSON to show what changed.

## Rules

- Never add a name to `reviewed_by` or remove `"review": "ai"` yourself.
- Recurring corrections belong in the team's `style.json` so the next AI run avoids them. Suggest new rules with an example and how often you saw the pattern.
