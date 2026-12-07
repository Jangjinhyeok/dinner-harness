# Game pitch / proposal — structural patterns (lookup reference)

Lookup-only reference for the game planning stage: writing or reviewing a pitch, concept
proposal or early GDD. It is not auto-loaded and does not define a skill or role. Read it when
a task asks to draft, critique or turn a design proposal into implementation goals.

Provenance: patterns abstracted from a third-party pitch document (a short AAA PC/console
open-world driving + transforming-mech action proposal) the user shared on 2026-12-07. The
original is not stored here and its text is not reproduced; examples below are paraphrased.

## 1. One-glance summary table

Open with a small table a reader can judge in under a minute:

| Row | What makes it useful |
|---|---|
| Genre / visual target | Genre plus fidelity and platform tier (e.g. realistic, PC/console). |
| Positioning | "Reference title A's X + reference title B's Y (+ C)" — names the feel borrowed from each, not just genres. |
| Target player | Defined by play pattern (session length, weekday vs weekend tension), not only age band. |
| IP strategy | Original vs licensed, and which licensing risks that choice avoids. |
| Business model | Primary model plus how post-launch content is sold. |

## 2. Market rationale

- Cite demand evidence for each genre being combined, with numbers **and sources**.
- State the gap: why the combination does not exist yet at the target quality.
- Tie target-player rhythm to content rhythm (e.g. short low-tension sessions on weekdays,
  dense high-tension content on weekends) so retention is designed, not hoped for.

## 3. Pair every ambition with a scope/cost control

The strongest habit in the source: each expensive promise names the control that keeps it
buildable. Review a pitch by checking that each major feature has one.

| Ambition (generic) | Paired control (generic) |
|---|---|
| Large open world | Use the setting to remove the costliest content (dense civilian AI, many interiors); reinvest in the core feel. |
| Fast traversal (flight, high speed) | Gate it in tiers so the world is not consumed early; tie unlocks to reputation, tests or combat objectives. |
| Two play modes that could clash | Separate them spatially (open exploration vs dedicated combat zones). |
| Many vehicles/characters | Few high-quality base frames plus many modular parts under fixed bounding/skeleton rules. |
| Licensed brands | Launch on original brands first; add partners in stages; pre-write delisting and damage-depiction terms. |
| Signature cinematic (e.g. transformation) | Compress it into a short interruptible action so repetition does not fatigue. |

## 4. Technical risks with quantitative budgets

- List each technical risk next to its mitigation (e.g. baked vertex animation for heavy
  deformation, rigid skinning for hard-surface parts, GPU-driven culling, altitude-aware HLOD
  and separate streaming budgets for fast flight, atmospheric masking of distant detail).
- Give a measurable budget: frame rate on a **named hardware tier**, max transition time,
  "no streaming hitch" over a defined traversal.
- For a programmer, these budgets are the first acceptance criteria to carry into
  implementation (see `skills/perf-profile` and `skills/goal-driven-execution`).

## 5. Vertical slice as hypotheses with pass criteria

Frame pre-production as a few (about three) core hypotheses, each with one test location and a
measurable pass line:

1. **Game feel** — a specific input chain (speed, transition time, follow-up action) in one
   test zone; pass = playtest score above a stated threshold.
2. **Performance/streaming** — worst-case traversal and combat load; pass = frame floor on the
   named hardware tier, zero hitches.
3. **Content pipeline** — combine N modular parts on one base; pass = zero clipping and a
   recorded per-asset production cost baseline.

## 6. Review checklist — gaps the source left open

Use these as questions when reviewing any pitch, including ones that follow the patterns above:

- Are market figures sourced and dated?
- Is there a direct competitor comparison (not only genre references)?
- Are team size, schedule and budget (or at least order of magnitude) stated?
- Do playtest goals have numeric thresholds, not just "secure satisfaction"?
- Does each hypothesis say what happens if it fails (pivot, cut, re-scope)?
- Is the business model sized (price point, expansion cadence), not only named?
- Is the vertical slice time-capped, and is its measured velocity used as the production-rate estimate?
- Does the review end with a verdict (greenlight / prototype first / pivot / pass) and the top 3 risks with mitigations?

## 7. External skills surveyed (2026-12-07, pointers only)

Fetched with `gh` and compared; none is installed here. All carry heavy framework preambles
(state dirs, hooks, sibling skills), so port only the review content, never as-is.

| Source | License | Use |
|---|---|---|
| `fagemx/gstack-game` `skills/pitch-review` (+ `references/feasibility.md`) | MIT | Best single fit for pitch review: weighted score (market, differentiation, feasibility, business, pitch quality), stage-dependent forcing questions, sourced market data, team-size vs content-volume check. Port with trimming if a skill is made. |
| `bmad-code-org/bmad-module-game-dev-studio` `gds-gdd` `gdd-validation-checklist.md` | MIT + BMad trademark notice | Cleanest GDD-level checklist: measurability, vision→pillars→loop→mechanics traceability, explicit out-of-scope, no marketing language. |
| `Donchitos/Claude-Code-Game-Studios` `vertical-slice`, `design-review`, `brainstorm` | MIT | Pattern source: one falsifiable slice question, time cap, proceed/pivot/kill; per-system GDD sections with testable acceptance criteria. Framework-bound. |
| `MRCalderon3D/everything-game-dev-code` `gdd-writing` | MIT | Small generic quality bar (decisions / assumptions / open questions listed separately). |
| `Stanestane/game-design-skills-bundle` `game-design-pitch-deck-audit` | PolyForm Noncommercial 1.0.0 | Ideas only (who/why/what/proof/business/ask lenses, budget naivety). Do not copy text; commercial use needs a paid license. |
