---
name: grilling
description: Relentless one-question-at-a-time requirement and design interrogation using a decision tree until shared understanding is reached. Use when requirements are ambiguous, a plan needs stress-testing, or the user mentions "grilling", "grill me", "grill-me", or "challenge my thinking".
---

# Grilling

Interview the user until you reach a shared understanding on high-impact decisions. Map open decisions as a **design tree**: every decision branches into the sub-decisions that depend on it.

## How to run the session

1. **Look up facts first (in parallel).** If a question can be answered from the codebase, Specs, Contracts, ADRs, or environment, check it yourself with batched/parallel read-only lookups. Never ask the user to confirm verifiable facts.
2. **Prune from the root first.** Order questions by maximum pruning value: scope & Non-Goals → core architecture/route → contracts → edge behavior. Answering one root question should eliminate whole downstream subtrees.
3. **Skip reversible defaults.** Do NOT spend a round on low-risk, easily reversible engineering defaults (naming, standard timeouts/pagination, routine copy). Pick the best-practice default and list adopted defaults in one compact line at closure.
4. **One focused question at a time, with fast-track.** Never dump a multi-question checklist. Ask only the single highest-value frontier question, and optionally name remaining branches in one short line so the user can say `"A，其余按建议直接做"` to fast-track into implementation.
5. **Verify every answer independently.** Check each answer against approved Specs, Contracts, code, or reproduction evidence. Never silently accept a factually false premise; distinguish verifiable factual conflicts from explicit business trade-offs.

## Style

Keep each turn scannable in 3 seconds — **no rigid multi-label boilerplate**:

- 1–2 short sentences for context and trade-off.
- Lettered options with the recommended choice first (`A（推荐）...` / `B ...`).
- 1 direct question (plus optional one-line hint of remaining branches).

When a user's answer contradicts verifiable Spec, Contract, code, or reproduction evidence, state the factual discrepancy and its consequence concisely, then ask for confirmation before moving on.

## Stopping condition

The session ends when all high-impact branches are resolved (or the user fast-tracks remaining reversible defaults). Close with a brief summary of confirmed decisions and adopted defaults.

`grilling` only surfaces assumptions and drives decisions; confirmed behavior changes still need to be written into the project's Spec, Contract, or ADR before implementation.
