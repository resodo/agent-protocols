# Codex reviewer profile: GPT-6.3 Astra for both tiers

Status: implemented on PR #78; Plan Review ready (pass 2); Implementation Review ready for closeout (pass 2); closeout done; consumer rollout and the one-week allowance watch follow the merge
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
   and its override-guard paragraph (which today names Grok as the only
   backend sharing one model across tiers; Codex now does too), and `docs/shared-development-practice.md` section 5 ("Sol for normal, Astra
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
- User-level reviewer instructions outside this repo change only with the
  human's approval of the exact wording.

## Consumer rollout (completion gate)

Per `AGENTS.md` "Rollout To Consumers", this change is not done at merge:

1. For every consumer that pins `external/agent-protocols`, merge a submodule
   bump PR pointing at this change's merge commit (or a later main commit),
   and close older open bump PRs. Before each merge, check the new pointer
   descends from the consumer's current pointer (no backwards move).
2. Consumers whose `.agent-protocols/docs-check.json` pins
   `scope_review.model` to `gpt-6-sol` drop that key in the same bump PR, so
   they follow the runner default instead of carrying a second copy of it. Any
   overlay prose naming Sol/Astra for scope review is updated in the same PR.
3. Running sessions and subagents update their submodule and reload the
   protocols; the driving session tells them once the bumps merge.
4. Completion check, recorded in the tracking issue: for each consumer,
   `git ls-tree origin/main external/agent-protocols` is at or after the merge
   commit, and `git grep -n gpt-6-sol origin/main -- .agent-protocols` is
   empty.

## One-week allowance watch

- Owner: the driving (master) session that ordered this change.
- Window: seven days from the merge of the first consumer bump.
- Evidence, no new telemetry: the structured-review run metadata each review
  already writes (outcome, error, token usage) and Codex usage-limit errors
  reported by the review and scope-review runners.
- Fallback trigger: any Codex usage-limit error that stops a review in the
  window, or a review deferred because of allowance. Then the owner brings the
  evidence to the human and proposes normal `gpt-6.2-sol` / `high` as a
  separate change. With neither by day seven, the owner records that the
  matrix stays.

## Risks

- Allowance: normal-tier reviews use roughly three times the list-price
  budget. Watched for one week; fallback above.
- Review attempts in progress cannot resume across this runner edit, because
  the resume fingerprint includes the runner hash.
- Probes show the profile is accepted, not that review quality holds; that is
  judged from use.

## Implementation record (2026-12-13)

The candidate changes the two Codex profile constants, the scope-review
default model, the tests and live docs listed in steps 1-4, and nothing else
about reviewer selection. A `git grep` for `gpt-6-sol`, `gpt-6-astra`, `Sol`
and `Astra` outside dated plans is empty.

Bounded live probes (2026-12-13, Codex CLI 0.177.1, short reviewer-shaped
prompt, no repo content, 300-second limit, private output outside the
worktree):

| Profile | Observation | Outcome |
| --- | --- | --- |
| Codex normal: `gpt-6.3-astra` / `high` (`codex exec - --json -m ... -c model_reasoning_effort=high`) | Provider turn completed with the exact short reply. The public JSON stream has no served-model field; the local session `turn_context` recorded `gpt-6.3-astra` / `high` (request configuration, not a provider echo). | CLI acceptance validated; served model not independently exposed |
| Codex hard: `gpt-6.3-astra` / `xhigh` | Same, `turn_context` recorded `gpt-6.3-astra` / `xhigh`. | CLI acceptance validated; served model not independently exposed |
| Scope-review: the runner's exact `DEFAULT_COMMAND` with the new default (`--ignore-user-config`, `--ephemeral`, read-only, tools disabled) | Exit 0 in 7 seconds; the last-message file held the exact short reply. Ephemeral, so no session record. | CLI acceptance validated; served model not independently exposed |

No CLI upgrade was needed. These probes prove the profiles are accepted, not
review quality.

CI on head `d60d4e3` (PR #78, `CI` run 49107215661): success. Repo script
tests 116 OK, structured-review unit tests 127 OK, scout tests 21 OK, compile
OK. No tests were run locally; `git diff --check` was clean.

## Closeout (2026-12-13)

- Docs: the matrix in `runner-operations.md`, its guard paragraph, the
  shared practice section 5 and the plan index agree with the runner
  constants; the step 4 search is empty.
- Validation provenance: CI run 49107215661 on `d60d4e3` passed (all later
  commits touch only Markdown and review records); probes dated 2026-12-13 on
  Codex CLI 0.177.1; Implementation Review pass 1 and 2 ran through this
  candidate runner on `gpt-6.3-astra` / `high` (profile source), so the normal
  cell also ran end to end through the real argv path.
- Git state: branch clean and pushed; nothing outside the plan's scope.
- Handoff: merge (human/master), then the consumer rollout and the allowance
  watch above.

## Revisions

- After Plan Review pass 1: added the override-guard paragraph to step 4, the
  consumer rollout gate, and the executable allowance watch.
- After Implementation Review pass 1: `docs/shared-development-practice.md`
  names the model by its id `gpt-6.3-astra`, so the step 4 search
  (`git grep -nE 'gpt-6-sol|gpt-6-astra|Sol|Astra' HEAD -- . ':(exclude,glob)docs/agent_plans/[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]_*.md'`)
  now returns nothing; the status line is current.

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

复审结论：上一轮三个阻断项均已解决，计划可以进入实施；工作树干净，本次未运行测试。

### Reviewer pass 2 (impl-plan, codex reviewer)

#### Blocking issues

None. The three pass-one findings are resolved:

1. Step 4 includes the override-guard prose for a Codex model shared across tiers.
2. The consumer rollout section requires merged bump PRs, a backwards-pointer check, closure of older PRs, and protocol reloads. It defines a completion check.
3. The one-week allowance watch names an owner, window, existing evidence sources, fallback trigger, and day-seven decision. It adds no telemetry mechanism.

#### Non-blocking issues

None.

#### Overall judgment

**Ready for implementation.** The changes address the three findings without expanding the mechanism beyond what they require.

#### Residual risks and validation gaps

CI and the bounded live probes remain implementation gates. This read-only plan review ran no tests or probes; consumer rollout and the seven-day watch remain future completion checks.

### Reviewer pass 1 (impl, codex reviewer)

The human's accepted change is to use `gpt-6.3-astra` for both Codex review tiers and the scope-review default, preserving the existing effort levels and selection behavior.

#### Blocking issues

1. **The recorded zero-match validation is inaccurate.** Step 4 explicitly requires an empty search outside dated plans, and the implementation record at lines 159–162 claims that result. The following read-only search returns `docs/shared-development-practice.md:301`, which contains `GPT-6.3 Astra`:

   ```bash
   git grep -nE 'gpt-6-sol|gpt-6-astra|Sol|Astra' HEAD -- . ':(exclude,glob)docs/agent_plans/[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]_*.md'
   ```

   The same search against `origin/main` identifies the old profile references, providing a positive control. The remaining match describes the correct new model. Replace its display name with the canonical `gpt-6.3-astra` identifier and repeat the search so the accepted criterion and recorded evidence agree.

#### Non-blocking issues

1. The plan header still says `awaiting Plan Review` despite the resolved Plan Review threads and completed implementation record. Update the status to reflect the current stage.

#### Overall judgment

**Not ready for closeout** until the step 4 validation discrepancy is corrected. The full `origin/main...HEAD` diff otherwise implements the accepted profile change.

| Step | Status | Evidence |
| --- | --- | --- |
| 1. Runner constants | Done | Both Codex constants resolve to `gpt-6.3-astra`. Efforts remain `high` and `xhigh`. The existing guard compares distinct model IDs before rejecting a normal-tier override. |
| 2. Structured-review tests | Done | Exact matrix, documentation rows, default `-m` argument and metadata assertions use the new ID. The `gpt-9` override excludes the new default. The Claude rejection case remains, and the new Codex acceptance case distinguishes explicit model provenance from profile effort provenance. |
| 3. Scope-review default | Done | The docstring, `DEFAULT_MODEL` and default assertion agree. Effort remains `high`, and environment and configuration overrides retain their precedence. |
| 4. Live documentation and index | Partial | The matrix, guard guidance, shared practice and plan index are updated. Historical plans remain untouched. The required zero-match check still has one result. |

#### Residual risks and validation gaps

- The driver reports successful `CI` run `49107215661` on `d60d4e3`, covering 116 repo tests, 127 structured-review tests, 21 scout tests and compilation. The subsequent commit `0efec34` changes only the plan's evidence record. No tests or probes were rerun during this read-only review.
- The three recorded probes accurately distinguish CLI acceptance from independent confirmation of the served model. The local `turn_context` records request configuration, and the ephemeral scope-review invocation leaves no session record. Review quality and allowance consumption remain unproven by these probes.
- The worktree is clean at `0efec34` and matches its remote-tracking branch. Consumer rollout and the seven-day allowance watch remain subsequent completion obligations.

### Reviewer pass 2 (impl, codex reviewer)

The accepted change uses `gpt-6.3-astra` for both Codex review tiers and the scope-review default, preserving existing effort levels and selection behavior.

#### Blocking issues

None.

**Resolved — Step 4 zero-match validation.** Commit `e706cac` replaces the display name in `docs/shared-development-practice.md:301` with the canonical model ID. The exact search from pass 1 finds the previous match on `HEAD^` and returns no matches on `HEAD` (exit 1). The implementation record now agrees with the repository.

#### Non-blocking issues

None.

**Resolved — Plan status.** The header now records implementation on PR #78, completed Plan Review and Implementation Review in progress.

#### Overall judgment

**Ready for closeout.** Both pass-1 findings are resolved. The full `origin/main...HEAD` diff shows no regressions.

| Step | Status | Evidence |
| --- | --- | --- |
| 1. Runner constants | Done | Both Codex tiers use `gpt-6.3-astra`, preserving `high` and `xhigh`. |
| 2. Structured-review tests | Done | Matrix, argv, metadata and override assertions match the new profile. Claude rejection and Codex shared-model acceptance remain covered. |
| 3. Scope-review default | Done | Default, documentation and test assertion agree. Effort and override precedence remain unchanged. |
| 4. Live documentation and index | Done | Matrix, override guidance, practice document and plan index are current. The required search is empty with a verified positive control. |

#### Residual risks and validation gaps

- Driver-reported `CI` run `49107215661` passed on `d60d4e3`. Subsequent changes affect documentation only. No tests or probes were rerun during this review.
- The recorded probes establish CLI acceptance. Served-model identity, review quality and allowance consumption remain independently unverified.
- The worktree is clean at `e706cac` and matches its remote-tracking branch. Consumer rollout and the seven-day allowance watch remain completion obligations.
