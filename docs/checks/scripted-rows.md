# Seven undecided rows, replayed with scripted answers (test 10)

December 27, 2026. Rules: `docs/RULES.md`, test 10. Script: `scripts/scripted_rows.py` (series run at commit `bf3bcac`; verdicts recomputed later from the same
run folders). Records: `records/scripted-1/`, one entry per message in `verdict.json.gz`. No model.

**Answer: all seven rows can be replayed. With right answers and ordinary use none of the wrong records appears (0 of 66 trials); with the wrong answer copied from
the real run each appears every time (66 of 66). So no row is the system's code alone. One row becomes the system's code when both facts start at the same time, here because the caller gave both saves one time (3 of 3).**
Both date rows were checked by an independent worker with its own script: [graphiti-dates-independent.md](graphiti-dates-independent.md). They reproduce; neither is called a bug here, reasons there.
Another 3 x 3 trials are observations without a verdict: 144 trials in all, no unexpected model call. The stored content is the same in all three trials of each of the 48 groups.

| Row (test 8 or 9) | Messages | Verdict | What the store holds after the wrong answer |
|---|---|---|---|
| Graphiti, details | until-1, until-2, until-4 | **answer wrong, code does not notice** | a fact that ends in 2026, before it starts; no warning |
| | condition-5, two versions | needs the model | names that were not offered become new entities; the code warns: "Materialized 3 dangling edge endpoint node(s)" |
| | condition-4, amount-4 | needs the model; **the prompt asks for it** | no fact, the source text stays |
| | condition-1 | needs the model; whether the prompt asks for it is open to dispute | the same |
| | not-1, not-3 | needs the model | the same |
| Hindsight, raw memories | until-1 | needs the model | "When: 2026-01-08" |
| Hindsight, order as a done action | amount-2 | needs the model | "User ordered 35 chairs" |
| Mem0, details | until-1, until-2, until-4, revised-4, condition-4, condition-5 | needs the model | the year 2026; a word from another message; nothing stored |
| Mem0, order as a done action | amount-2 | needs the model | "User ordered 35 chairs" |
| Graphiti, only the old fact | old fact named duplicate and contradicted | **answer wrong, code does not notice** | only the old fact, as current (our #2397) |
| | other entity named a duplicate of the subject | **answer wrong, code does not notice** | only the old fact; the new one is dropped, logged at INFO only |
| Graphiti, both facts current | each save with its own time, model writes the same midnight | needs the model | both current; the contradiction the model named is dropped without a word |
| | right answers, both facts start at the same time (caller gives both saves one time) | **system's code** (3 of 3) | both current |

"Needs the model" does not say that the system is good, only that a right answer gives a right record.

## The comparison behind each "does not notice"

- until-1, -2, -4: `invalid_at` is earlier than `valid_at` of the same fact.
- Duplicate and contradicted: one number stands in both lists of the answer.
- Entity merged: after the entity answer both ends of the fact are one entity; this compares two answers of the same save.

## "The prompt asks for it"

Graphiti's entity prompt forbids "Generic common nouns or bare object words" and "Ambiguous bare nouns", and ends with "When in doubt, do NOT extract"; the fact prompt
takes only names from the entity list. In "Wake Oriana at night only when the server is down" and "Marguerite takes half a tablet in the evening" the second end would be
`server` or `tablet`. An answer without a fact follows the prompt, so here the loss is the design. `library` (condition-1) is a place and can be argued both ways.

## Reported by others already (searched December 27, open and closed)

| Case | Upstream |
|---|---|
| Entity merged, fact dropped | [#2359](https://github.com/getzep/graphiti/issues/2359), open; [#2365](https://github.com/getzep/graphiti/pull/2365) would log it at WARNING. A test of theirs treats the drop as intended |
| Duplicate and contradicted | ours, [#2397](https://github.com/getzep/graphiti/issues/2397), open, no comments |
| Both current, facts without dates | [#2400](https://github.com/getzep/graphiti/issues/2400), open, filed December 27 by someone else. It covers missing dates, not two **equal** dates |
| End date before start date | no issue. But a test on main, added with [#1964](https://github.com/getzep/graphiti/pull/1964), keeps such a value on purpose in the bulk path, and the open [#1957](https://github.com/getzep/graphiti/pull/1957) mentions that it is never validated. Our first search missed both |

## An observation, closed

On a store that already holds another message, Graphiti sets `expired_at` to the time of saving on a fact whose right end date is in the future (3 cases, 3 of 3 each); on
an empty store it does not. This is [#2012](https://github.com/getzep/graphiti/issues/2012), closed; a reply there says it is intended: use `invalid_at` to find what is true now. Not a finding.

## What to know before using these results

- The exact rules (a) to (e) were written after single trial runs had been seen. Rule (b) moved two rows (Hindsight until-1, Mem0 until-1) from "does not notice" to "needs the model":
  there the weekday and the date disagree inside a sentence.
- until-1 is judged by the date itself, not by test 9's pattern; the script was changed for this after one trial run.
- The right answers correct only the wrong part of the recorded ones. Some are not right in everything: names that are not in the entity list, a fact without the shop's name;
  in the duplicate-and-contradicted case the recorded entity answer is kept.
- "Right" is our reading of each prompt. The wrong answers come from one small model, Qwen3-8B Q4; how often a stronger model gives them is not known.
- The shared-time case rests on fixed answers and one pair of facts. It has had no independent attempt and stays a lead, not a finding.
- Eleven trial runs before the series are not counted.
