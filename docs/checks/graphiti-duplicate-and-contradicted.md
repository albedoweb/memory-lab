# Check: an old fact named as duplicate AND contradicted, so the new fact is not stored
December 25, 2026. Check of the second lead in `graphiti-same-date.md`. **Verdict: it holds, with one condition. No
upstream report found.** How often a real model answers "both" was not measured here.

Script `scripts/check_graphiti_dup.py`: own endpoint and data, no model; the harness only starts Neo4j.
graphiti-core 1.0.1 with stock `Graphiti()` defaults (`OpenAIClient`), and again with `OpenAIGenericClient`.

## 1. Is it true without our scripted model code? Yes, under one condition
Two saves, 18 days apart. Same result with both clients.

| Case | Dedupe answer names the old fact as | After save 2 |
|---|---|---|
| "support tier of Northwind Freight is Silver" / "now Gold" | contradicted (control) | old ended, new stored |
| same | both | only Silver, no end date |
| same | duplicate only | same result as "both" |
| "Dana Reyes works at Northwind Freight as a (senior) software engineer" | contradicted (control) | old ended, new stored |
| same | both | only the old title, no end date |
| "both", second save through `add_episode_bulk` | both | as "both" |
| "both", but edges go Northwind → Silver and Northwind → Gold | both | correct: old ended, new stored |

**Condition:** both facts join the same two entities; only then is the old one among EXISTING FACTS, the one list a
duplicate may come from. Otherwise Graphiti drops the index (`invalid duplicate_facts idx`) and the contradiction works.

What a user gets in the "both" case:
- `search()` (edges): the old fact only, `invalid_at` and `expired_at` empty. It now lists **both** episodes as sources.
- Entity summaries: old sentence only. No summary call is made at save 2 (`graphiti.py:1634` passes `new_edges` only;
  `node_operations.py:1205-1216` keeps a short summary as it is). Long or empty summaries do get a model call with the
  episode text (read in code, not run), so the change could appear there.
- The new text: only in the episode, returned if the caller asks `search(..., scope=["episodes"])`.
- `add_episode` returns the old fact in `edges`; `graphiti_core` logs no warning.

Cause (`utils/maintenance/edge_operations.py`): the first duplicate replaces the new edge (lines 1127-1130), the old
edge stays in the contradiction list, and it is compared with itself (`edge_valid_at < resolved_edge_valid_at`, line 833).

## 2. Is "both" permitted by the prompt? For these sentences: mostly no
`prompts/dedupe_edges.py`:
> "NEVER mark facts as duplicates if they have key differences, particularly around numeric values, dates, or key qualifiers."
> "A fact from EXISTING FACTS can be both a duplicate AND contradicted only when the same assertion is restated with an explicit incompatible change."
> Example: "software engineer" → "senior engineer": `duplicate_facts=[], contradicted_facts=[1]` (... "contradiction, NOT a duplicate")

- Model error: a new value or title is a key difference; the example answers this case with contradicted only.
- Permitted: the second quoted sentence names this state; "now Gold" is the same assertion with an incompatible change.
- Either way the sentence conflicts with the code: an explicit incompatible change needs the new fact stored, and a
  duplicate index never stores it. We see no case where "both" gives a right graph for a new change.
- History: [a200ff2](https://github.com/getzep/graphiti/commit/a200ff2) (Feb 2026) allowed it "(e.g., semantically the
  same but the new fact updates/supersedes it)", so it was then the invited answer for an update.
  [6ba19a1](https://github.com/getzep/graphiti/commit/6ba19a1) (Oct 2026) narrowed it to today's wording.

## 3. Is it intended?
- No comment or test found that wants the contradiction of the chosen duplicate ignored. The resolution tests looked at
  use different indices; Jev and OpenAI Decisions client tests return one index in both lists (mapping only).
- Those two clients ask "duplicate?" and "contradicted?" separately per fact, so "both" can arise there. The concurrent
  ingestion path (`ingestion/phases.py`) substitutes the same way (read, not run).
- `main` at 6a2a9da differs from v1.0.1 only in the CLA signature file.

## 4. Upstream reports (issues and pull requests, open and closed; read only): none of this cause
| Item | Relation |
|---|---|
| [#1865](https://github.com/getzep/graphiti/issues/1865) open, fix [#1867](https://github.com/getzep/graphiti/pull/1867) | Neighbour: a "duplicate" swallows a new occurrence. About ended intervals; by its diff two open facts still merge |
| [#1672](https://github.com/getzep/graphiti/issues/1672) closed, [#1673](https://github.com/getzep/graphiti/pull/1673) | Neighbour: duplicate index outside EXISTING FACTS. Maintainers keep the lists separate |
| [#1666](https://github.com/getzep/graphiti/issues/1666), [#1784](https://github.com/getzep/graphiti/pull/1784) open | Same call, small models miss contradictions. Not "both" |
| [#1940](https://github.com/getzep/graphiti/pull/1940), [#2083](https://github.com/getzep/graphiti/pull/2083), [#1957](https://github.com/getzep/graphiti/pull/1957), [#1729](https://github.com/getzep/graphiti/pull/1729), [#1772](https://github.com/getzep/graphiti/pull/1772) | Same file; no change to the substitution seen in a grep of their diffs |

## 5. What is promised
- README, [Why Graphiti](https://github.com/getzep/graphiti#why-graphiti): "When information changes, old facts are
  invalidated — not deleted. Query what's true now, or what was true at any point in time."
- [Paper](https://arxiv.org/abs/2501.13956) (v1 read): "Graphiti consistently prioritizes new information when determining
  edge invalidation."

In the "both" case this is not kept: "what's true now" answers with the replaced value.

## 6. What in our set-up could make it look worse
- Not the small model, client class, schema, invented words or `reference_time`: none is needed (table above).
- **Edge endpoints matter.** Our replay forced subject → attribute. With subject → value nodes it cannot happen. How a
  real model splits "The X of S is A" was not measured ([#2358](https://github.com/getzep/graphiti/issues/2358): such
  values are often not extracted as edges at all). A title or status between two real entities is the natural case.
- Frequency is a model matter: our 8 of 12 is Qwen3-8B Q4, two seeds, not Graphiti's rate.
- Wording for any report: "both facts join the same two entities and the dedupe answer puts the old one in both lists".
  Possible fix (not tried): do not reuse a duplicate that is also in `contradicted`.
