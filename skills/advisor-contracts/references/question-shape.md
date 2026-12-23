---
contract: question-shape
version: 1.0.0
appliers: [team.start, team.processing]
propagation: hire-template
stages: [clarify, design]
tiers: [quick, work]
task_types: [dev, content, research, review, advisory]
binding: required
last_reviewed: "2026-08-12"
---

# Question shape — prose-context + condensed-Ask

Whenever a lifecycle skill puts a choice to the user, split it in two:

1. **In chat, before the call** — the full question, why it is asked, and one short paragraph per
   option: what it locks in, blast radius, reversibility, default. The user must be able to compare
   the options side by side.
2. **In `AskUserQuestion`** — `label` ≤ 5 words, `description` ≤ 1 short sentence.

Do not cram the rationale into `description`, do not call `AskUserQuestion` with no context before
it, and do not list options in prose without the call: the choice would never be captured.
