---
name: grilling
description: Focused requirement and design interrogation using a decision tree until shared understanding is reached. Use when business goals, acceptance criteria, boundaries, or failure behavior are ambiguous, a plan needs stress-testing, or the user mentions "grilling", "grill me", "grill-me", "challenge my thinking", 需求澄清 or 拷问.
---

# Grilling

Interview the user until you reach a shared understanding on high-impact decisions. Map open decisions as a **design tree**: every decision branches into the sub-decisions that depend on it.

## How to run the session

1. **Look up facts first (in parallel).** If a question can be answered from the codebase, Specs, Contracts, ADRs, or environment, check it yourself with batched/parallel read-only lookups. Never ask the user to confirm verifiable facts.
2. **Prune from the root first.** Order questions by maximum pruning value: scope & Non-Goals → core architecture/route → contracts → edge behavior. Answering one root question should eliminate whole downstream subtrees.
3. **Skip reversible defaults.** Do NOT spend a round on low-risk, easily reversible engineering defaults (naming, standard timeouts/pagination, routine copy). Pick the best-practice default and list adopted defaults in one compact line at closure.
4. **One question for branching roots; group independent minor confirmations.** Never dump a giant checklist. For high-impact branching decisions (where the answer prunes downstream questions), ask strictly 1 focused question at a time. When only 2–3 orthogonal minor confirmations remain, you may group them into one concise lettered turn (with recommended defaults) to save round trips. Always support fast-tracking (e.g., `"A，其余按建议直接做"`).
5. **Challenge proposals & verify every answer independently.** Do not reflexively agree with the user's proposal or viewpoint. Scrutinize assumptions, logic gaps, hidden risks, and unnecessary complexity, and check verifiable claims against approved Specs, Contracts, code, or reproduction evidence. Push back directly with concrete evidence, consequences, and better alternatives rather than sycophantically validating; distinguish verifiable factual/logical flaws from explicit business trade-offs.

## Style

Keep each turn scannable in 3 seconds — **no rigid multi-label boilerplate**:

- 1–2 short sentences for context and trade-off.
- Lettered options with the recommended choice first (`A（推荐）...` / `B ...`).
- Direct question(s), plus optional one-line hint of remaining branches.

When a user's proposal or answer has a flawed premise, logic gap, hidden risk, or contradicts verifiable Spec, Contract, code, or reproduction evidence, state the issue, consequence, and better alternative concisely, then confirm before moving on.

## Stopping condition

The session ends when all high-impact branches are resolved (or the user fast-tracks remaining reversible defaults). Close with a brief summary of confirmed decisions and adopted defaults.

`grilling` only surfaces assumptions and drives decisions; confirmed behavior changes are synced into the project's Spec, Contract, or ADR once the design is verified and implemented (or earlier for cross-repo shared contracts).
