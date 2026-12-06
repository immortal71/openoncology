# Orchestrated agent work

How a central agent runs task agents on OpenOncology without turning the benchmark into something the agents can game. This is a working procedure for Claude Code on the primary checkout. It changes no ranking code, data, thresholds or claims.

## Why it is shaped this way

CLAUDE.md records four real defects that passed the test suite: a deduplication bug in the holdout sampler, leakage between tuning and evaluation sets, a live CIViC call during evaluation, and set-iteration order changing output. An agent rewarded for a higher Hit@3 reproduces that class of bug. So the design separates who may tune, who may score, and who may change protected files.

## Roles

**Central agent.** Reads `BACKLOG.md`, picks the next task, writes one brief per task agent, starts it, checks its output, records the outcome in `BACKLOG.md`, and picks again. It does not edit code. It is the only role that touches the locked evaluation split, and only by running the gate script. It never merges and never opens stacked PRs.

**Task agents.** One per task, started cold with a brief that holds:

1. One goal and one acceptance test.
2. The papers, docs and BACKLOG entries it needs, as paths. Nothing else.
3. A data scope: a copy of only the files it may read, under `.claude/orchestra/<task>/data/`.
4. A write scope: either an unprotected path it may change and open a PR for, or `.claude/orchestra/<task>/out/` where it leaves a patch and a written proposal.
5. Stop conditions.

**Gate agent.** Runs after every task agent. It applies the patch to a scratch checkout, runs both pytest invocations, `scripts/hard_benchmark_gate.py` and ruff, and checks the diff for the leakage patterns below. It reports pass or fail and the exact numbers. It does not decide whether a change is scientifically acceptable.

## Rules that do not bend

- **Protected paths stay protected.** Task agents never write to `api/ai/**`, `api/services/benchmark.py`, `scripts/**`, `data/**`, `validation_results/**`, `test-fixtures/**`, `artifacts/**`, the ranking tests or `PAPER.md`. They hand over a patch. A human applies it with `OO_GUARD_OFF=1` after reading it. The central agent is not run with the guard off.
- **Tune on development, score once on locked.** Per `docs/MSK_CHORD_PRODUCTION_BENCHMARK_PROTOCOL.md`, patients are split by a stable hash of the ID. Task agents see development cases only. The locked split is scored by the gate agent after a patch is frozen, once per patch.
- **Labels never reach prediction.** A patch is rejected if prediction-stage code imports the answer key, reads `targeted_drugs`, treatment dates or `targeted_match`, or if changing those fields can change predictions.
- **No thresholds move.** The hard gate stays at P@3 0.65, Hit@3 0.90 and zero false positives. A patch that needs a lower number is reported, not applied.
- **Offline runs.** No network calls in a scored run. Unreachable evidence is an explicit result.
- **Determinism.** Two runs of the same patch give byte-identical outputs. Sort anything that comes from a set.
- **Every attempted case is reported**, including abstentions and errors.
- **Scientific changes wait for a human.** Anything that changes which drug is recommended is `Risk: scientific` and goes to `## Needs human decision` with the measured effect attached.

## Starting roster

| Agent | Goal | Reads | Output |
| --- | --- | --- | --- |
| `vcf-e2e` | OO-42: a VCF-input benchmark that runs fixtures through `_parse_and_annotate_vcf`, `run_ai_analysis` and ranking, with HTTP mocked | OO-42, OO-21, OO-27, OO-38, `api/tests/test_vcf_ingestion_safety.py` | Patch to add fixtures and a harness, plus a table of outcomes per fixture |
| `withdrawn-drugs` | OO-46: apply the proposed withdrawn-drug filter and prove infigratinib and mobocertinib never rank | OO-46, `api/services/oncokb_evidence.py`, the OncoKB dump | Patch with tests, gate numbers before and after |
| `notation` | OO-21: measure the three options (store both, prefer `HGVS_P`, derive protein) on the shipped sample VCFs | OO-21, `genomic_worker._parse_and_annotate_vcf`, `ai_worker._hgvs_to_short`, samples | Comparison table and one patch per option. A human picks. |
| `gating` | OO-26: cancer-type and alteration-type gating, salt-form deduplication, withdrawn check | OO-26, OO-25, `docs/METHODS.md`, the era-aware misses | Patch scored on development cases only |
| `mskchord` | OO-29 and the #240 protocol: a label-blind runner with a frozen prediction file | The protocol, OO-29, the MSK-CHORD scripts | Allowlist input builder, runner skeleton, leakage test |
| `backend` | Unprotected backend work: job-failure smoke test, documented intake switch, dependency batches | `docs/RUNBOOK_RENDER_DEPLOY.md`, the Dependabot PRs | PRs against main, tested, not merged |

Tasks run one at a time when they share a file, in parallel when they do not. `notation` runs before `gating` and `vcf-e2e` is built before either changes ranking, so later results can be measured through ingestion.

## The loop

```
repeat:
  read BACKLOG.md and open PRs
  choose the next unblocked task from the roster
  write its brief into .claude/orchestra/<task>/brief.md
  start the task agent with that brief only
  wait for out/ or a PR
  start the gate agent on it
  record in BACKLOG.md: task, result, numbers, what needs a human
  stop if: the gate fails twice on the same task, a protected path is touched,
           a threshold would change, a live service is needed, or nothing is left
```

Run it interactively, or pass a permission mode explicitly. `loop.ps1` without one blocks on the first tool that needs approval.

## What a human still does

Apply protected patches, choose between the OO-21 options, review the gate numbers before any figure is quoted, and merge. The quality-control and clinical review stay with the clinical co-founder.
