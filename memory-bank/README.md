# Memory bank

Durable project knowledge for humans and AI coding sessions. A new session reads these files
first; every session writes back what it learned. Nothing secret goes in here: no tokens,
passwords or private addresses.

| File | Content | Update when |
|---|---|---|
| `projectbrief.md` | goal, scope, non-goals | the scope changes |
| `productContext.md` | the house, heat pump and Home Assistant setup the product is built for | a fact about the installation is learned or corrected |
| `systemPatterns.md` | architecture, model equations, control loop, invariants | the design changes |
| `techContext.md` | stack, repository layout, CI, release, data files | tooling or layout changes |
| `decisions.md` | dated decision log (what, why, alternatives) | a decision is made or reversed |
| `learnings.md` | findings from data, tests and operation (numbers, pitfalls) | something non-obvious is found |
| `activeContext.md` | current state, features under trial, standing decisions, open questions, next steps; below 15 KB | at the end of every session |
| `activeContext-archive.md` | older text of `activeContext.md`, unchanged; search it, do not read it at the start | a block of `activeContext.md` is outdated |
| `progress.md` | what works, what is missing, known issues, release history | a feature lands or an issue is found |

Rules:
- Update the memory bank in the same commit as the change it describes. `scripts/check_docs.py`,
  the Claude Code Stop hook and CI enforce this for code changes.
- Keep `activeContext.md` below 15 KB: replace outdated text instead of adding a section per release, and move finished
  blocks unchanged to the top of `activeContext-archive.md`.
- Prefer correcting an entry over appending a contradicting one. Keep dates absolute (YYYY-MM-DD).
- Facts about the user's installation come from the user. Mark assumptions as such.
