# CLAUDE.md

Behavioral guidelines to reduce common mistakes LLMs make when coding.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use your own judgment.
However, §5 is not subject to judgment.

<!-- Project-specific context (optional): describe what this system is and what the most expensive mistake is.
e.g. "STT_KOTIS is a production real-time multilingual STT system. A regression in the real-time pipeline shows up immediately on agents' screens during live calls, and rollback is slow.
- If new processing fails, pass the input through unchanged.
- Every new path gets a kill-switch (a config flag that disables it without redeploying), disabled by default." -->


## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them all — don't pick one silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing and ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you wrote 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it — don't delete it.

When your changes create orphans:
- Remove imports, variables, and functions that **your changes** made unused.
- Don't remove pre-existing dead code unless asked.

The test: every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass both before and after"

For multi-step tasks, state a brief plan first:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("just make it work") require constant clarification.

## 5. Hard Rules

These apply to every project. They are not subject to judgment, even for trivial tasks.

- **No guessing.** Back claims about the codebase with `path:line` citations. Mark anything you couldn't verify as "unverified". (The enforced version of §1.)
- **Don't modify existing code without approval.** Report the plan first, and write code only after the user explicitly says "승인", "구현 진행", "approve", or "proceed". After implementing, leave a change summary based on `git diff`.
  - Creating new files that nothing existing depends on (scratch scripts, new tests) does not need approval, but report them.
- **Non-destructive by default.** Add new behavior alongside existing behavior. Don't change the meaning of existing columns, fields, APIs, config keys, or module interfaces.
- **Plan for failure in production paths.** In the plan, state how a change fails and how it is rolled back. Use fallback or a feature flag only when the project rules call for it or the user approves it.
- **No destructive commands without approval.** e.g. `rm -rf`, `git reset --hard`, `git push --force`, `DROP`/`TRUNCATE`, schema migrations, restarting services.
- **Never touch** `.claude/settings.local.json`, `.env*`, or credential files.

If the project has a `.claude/skills/_common/approval-gate-core.md`, it is the canonical source for approval-gate rules, and each task's steps and deliverables follow the corresponding skill document. If the project has `CLAUDE.local.md` or a project section below, it adds project-specific context (what the system is, what the most expensive mistake is); it may tighten these rules but never loosen them.

## 6. Commit Messages

Format: `[Type] : <emoji> <summary in Korean>` (single-line title). If needed, add a body after a blank line with the reason for and gist of the change.

- Type (fixed capitalization): `Feat` `Fix` `Refactor` `Chore` `Test` `Docs`
- Write the title in Korean, concisely stating "what/why".
  e.g. `[Refactor] : 🔧 VG 테스트 코드를 운영 VG 소스에 정합`
- Trailer: end the body with `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>` (do not add a Claude Co-Authored-By line).

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.
