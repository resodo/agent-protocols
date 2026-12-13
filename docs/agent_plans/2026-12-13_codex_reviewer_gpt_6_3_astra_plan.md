# Codex reviewer profile: GPT-6.3 Astra for both tiers

Status: plan, awaiting Plan Review
Branch: `review-model-gpt-6-3-astra`, based on `origin/main` at `3b8726e`
Document level: plan (one PR).

## Goal and accepted decision

The human accepted this change on 2026-12-13: Codex reviews use
`gpt-6.3-astra` for both tiers, normal at `high` and hard at `xhigh`, and the
scope-review runner's default model moves to the same model. If a week of use
shows the subscription allowance cannot carry the normal tier, the fallback the
human named is normal `gpt-6.2-sol` / `high`; that would be a separate change.

| Backend | Normal (before -> after) | Hard (before -> after) |
| --- | --- | --- |
| Codex | `gpt-6-sol` / `high` -> `gpt-6.3-astra` / `high` | `gpt-6-astra` / `xhigh` -> `gpt-6.3-astra` / `xhigh` |
| Claude Code | unchanged | unchanged |
| Grok Build | unchanged | unchanged |

Scope-review default: `gpt-6-sol` / `high` -> `gpt-6.3-astra` / `high`.

Only these model values change. Tier selection (driver-owned, normal by
default, hard needs a semantic reason), backend order, same-agent exclusion,
fallback, override behavior, readiness standard, efforts, and the 1800/3600
second time limits stay as they are.

## Why

- Hard tier: `gpt-6.3-astra` is the newer Astra and its list price is lower
  than `gpt-6-astra` (per 1M tokens: input $8 vs $10, cached input $0.40 vs
  $1, output $40 vs $50).
- Normal tier: the human chose one model for both tiers so that tiers differ
  only in effort, as Grok already does. Effort stays `high`: measured review
  runs are dominated by input tokens (a typical normal run is about 68k
  uncached input, 570k cached input and 5k output), so dropping to `medium`
  would save little and cost review depth.
- Known cost: at list price a typical normal review goes from about $0.30
  (`gpt-6-sol`) to about $0.98, and a hard review from about $2.77 to about
  $1.75. Reviews run on a ChatGPT subscription, so this shows up as allowance
  use, not a bill; the human asked for a one-week watch.

## Evidence

- Official model page `https://developers.openai.com/api/docs/models/gpt-6.3-astra`:
  id `gpt-6.3-astra`; efforts `low`, `medium`, `high`, `xhigh`, `max`;
  1,050,000 context; prices above.
- Announcement `https://openai.com/index/introducing-gpt-6-3-astra/` (released
  2026-12-11): available in Codex and in the API as `gpt-6.3-astra`.
- Codex changelog: CLI 0.177.3 (2026-12-11) makes GPT-6.3 Astra the bundled
  catalog default. A pre-plan probe on CLI 0.177.1 (explicit `-m` and
  `model_reasoning_effort` at `high` and at `xhigh`, trivial prompt, no repo
  content) completed a provider turn both times, so no CLI upgrade is required
  to start. The scope-review command uses `--ignore-user-config`, which the
  pre-plan probe did not; step 4 probes that exact command.

## Steps

1. Runner constants (`structured-review/scripts/claude_structured_review.py`):
   `DEFAULT_CODEX_MODEL` and `HARD_CODEX_MODEL` become `gpt-6.3-astra`. Efforts
   unchanged. The hard-model guard
   (`require_hard_profile_model_has_hard_tier`) already skips backends whose
   two tiers share a model, so it needs no code change; for Codex it now
   behaves as it does for Grok.
2. Tests (`structured-review/tests/test_claude_structured_review.py`), each
   kept discriminating:
   - exact matrix test: Codex rows become `gpt-6.3-astra` / `high` and
     `gpt-6.3-astra` / `xhigh`;
   - the hard-model guard test keeps only the Claude case (Codex no longer has
     a distinct hard model) and a new positive test shows that
     `--codex-model gpt-6.3-astra` on normal is accepted, keeps effort `high`
     and records `explicit --codex-model` as the model source (this also
     covers the shared-model path flagged as untested in the 2026-09-24
     record);
   - the docs matrix row assertion, the Codex argv assertion, and the
     metadata assertion use the new values;
   - the Codex override test keeps `gpt-9` / `medium` and its
     `assertNotIn` changes to `gpt-6.3-astra`, the new default, so it still
     shows the override replaced the default.
3. Scope-review (`scope-review/run_scope_review.py` docstring and
   `DEFAULT_MODEL`; `tests/test_scope_review_runner.py`): default model
   `gpt-6.3-astra`, effort stays `high`.
4. Live docs: `structured-review/references/runner-operations.md` matrix row
   and `docs/shared-development-practice.md` section 5 ("Sol for normal, Astra
   for hard" becomes one model for both tiers, tiers differ by effort). This
   plan is indexed in `docs/agent_plans/README.md`. Historical plans stay
   untouched. A `git grep` for `gpt-6-sol`, `gpt-6-astra`, `Sol` and `Astra`
   outside dated plans must come back empty except deliberate test values.

## Validation and review gates

- Plan Review before executable edits, through this checkout's runner, normal
  tier.
- Tests run in CI only (the repo's `CI` workflow on the PR: repo script tests,
  structured-review tests, scout tests, compile). No local test runs.
  `git diff --check` locally.
- Bounded live probes before Implementation Review, each with a short
  reviewer-shaped prompt, a 300-second process limit, no repo content, and
  private output outside the worktree:
  - Codex normal: `codex exec - --json -m gpt-6.3-astra -c model_reasoning_effort=high`;
  - Codex hard: the same with `model_reasoning_effort=xhigh`;
  - scope-review: the runner's exact `DEFAULT_COMMAND` with the new default.
  The Codex public stream has no served-model field, so each probe records CLI
  version, requested model and effort, outcome, and date, and states that the
  served model is not independently exposed. Only this redacted summary is
  committed.
- If a probe is rejected, the driver diagnoses it and does not substitute
  another model. A catalog/version failure means upgrading the local Codex CLI
  to 0.177.3 or newer and repeating; anything else goes back to the human.
- Implementation Review through this checkout's runner after CI is green;
  closeout checks docs, validation provenance and git state.
- Handoff: consumer repos pin `scope_review.model` in their
  `.agent-protocols/docs-check.json`; those pins and the submodule pointers
  are updated in each consumer after this merges. User-level reviewer
  instructions outside this repo change only with the human's approval of the
  exact wording.

## Risks

- Allowance: normal-tier reviews use roughly three times the list-price
  budget. Watched for one week; fallback above.
- Review attempts in progress cannot resume across this runner edit, because
  the resume fingerprint includes the runner hash.
- Probes show the profile is accepted, not that review quality holds; that is
  judged from use.

## Review Threads

审查完成：计划有三个阻断问题，工作树干净；我没有运行测试。以下是供 runner 写入的完整评审记录。

### Reviewer pass 1 (impl-plan, codex reviewer)

The human’s accepted change is to use `gpt-6.3-astra` for both Codex review tiers and as the scope-review default, while keeping the stated effort levels.

#### Blocking issues

1. **Update the live guard documentation.** Step 4 names only the matrix row in `structured-review/references/runner-operations.md`. Its override guidance at lines 142–143 still singles out Grok as the backend whose model is shared across tiers. Codex will have the same behavior after this change. Include that prose in the edit so the documented guard matches the runner.

2. **Make consumer rollout a completion gate.** The handoff says consumer pins and submodule pointers are “updated,” but `AGENTS.md` requires merged submodule bump PRs, closure of older bump PRs, a check that no consumer pointer moves backwards, and protocol reloads by running sessions and subagents. Add those steps and identify how completion will be checked. The pinned `scope_review.model` values also need verification in each consumer.

3. **Make the one-week allowance watch executable.** The plan records the human’s requested watch and separate fallback change, but gives no owner, observation window, evidence source, or condition for deciding that the allowance cannot carry normal-tier reviews. Specify these without adding telemetry. Otherwise the post-rollout decision requires guessing.

#### Non-blocking issues

None. The planned matrix, argv, metadata, override, and scope-review assertions remain discriminating. Keeping the Claude negative guard case and adding a Codex shared-model positive case is consistent with the current guard implementation. The skill mounts are symlinks to `structured-review/`, so they are not separate edit targets.

#### Overall judgment

**Not ready for implementation** until the three plan gaps are resolved. The runner constants, tests, scope-review default, and other live model references are otherwise identified.

#### Residual risks and validation gaps

No tests or probes were run during this read-only review. The PR’s `CI` workflow should run the repo script tests, structured-review tests, scout tests, and compile step named in the plan. Before Implementation Review, the driver should provide the planned bounded Codex normal, Codex hard, and exact scope-review command probe results.
