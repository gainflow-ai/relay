# Does sharing improve research?

Measure the price of an answer a reviewer can verify. A fast reader can save downloads while adding tool calls or omitting the qualification that makes a quote true.

**Status** · Public development set and runnable harness. The [100-client demo](demo.json) is a contention test on one URL. No live model comparison or Gainflow quality result is claimed here.

## Two comparisons

1. **WebFetch vs isolated Relay** measures how a change of tool and instructions affects the entire session. The baseline uses native WebFetch. Isolated Relay asks the agent to try Relay first, gives each session an empty, private store and allows WebFetch as a fallback.
2. **Isolated vs shared Relay** changes only whether sessions can read each other's public documents. The tool, prompt, fallback and model settings stay identical. This is the comparison that estimates the value of sharing.

Both Relay arms use the [compact tool](../README.md#compact-mcp-for-research) with a URL and question in a single call. Cache reuse is automatic. Count alternate URLs, retries and fallback calls in the session cost. This profile requires a URL on every call. It does not expose offline pin or question-only lookups. When a different page is returned, check evidence against the actual source.

Each question is assigned to all three arms. We ask for two facts with a source and short quote for each. Agents get a topic and question without a URL, injected answer, or WebSearch. Official host permissions constrain navigation. The model still needs to choose a page. This is guided discovery within known publishers. The test does not measure unrestricted search.

## Public calibration

[24 questions](tasks.json) cover six categories. Each has two topics and two related questions per topic. Every category receives equal weight. Questions are visible to maintainers, so use them to diagnose problems and reserve unseen publishers for headline claims.

| Category | Typical failure | Reviewer check |
| :- | :- | :- |
| Technical documentation | The latest version behaves differently | Version, default, edge case |
| Multi-page research | Two claims derive from one page | Two distinct primary pages, each supporting its own fact |
| SaaS pricing | A free quota is confused with a paid allowance | Tier, interval, included amount and overage |
| Tables and quotas | Correct number from the wrong row | Row, column, unit and exception |
| Release history | Announcement confused with final availability | Exact release line, status and date |
| Regional commerce | Right symbol, wrong market | Merchant country, currency, billing period and conditions |

Before collecting responses, freeze a reference record for each task using two reviewers. Record both expected facts, units, accepted equivalents, primary URLs, access time, region and short supporting passages with table headers. Verify all tasks are answerable within scope. Revise any invalid task **before** freezing the catalog. Keep reference records away from agents. Do not silently drop changed or hard pages.

## Inspect seven pages without a model

For a quick diagnostic, build the reader and run this command from the project root. It sends GET requests to seven fixed public URLs and writes excerpts to a new local directory.

```sh
python3 -m bench.probe public runs/probe
```

[The probe](probe.py) takes one task per category. For each page it runs the full question first, then asks shorter questions against the same pinned copy offline. It uses no LLM, account or Gainflow calls. Check the two required facts in `initial.excerpts` and `followups` and note which needed another read of the snapshot. Check for wrong rows and regions even if the request succeeded.

These follow-ups were written after inspecting example outputs. Their combined text budget is larger. This is a debugging aid with supplied URLs, excluded from the three-arm evaluation. It cannot establish a quality or cost advantage.

## Run

From the repository root, preview the schedule without network or model calls.

```sh
python3 -m bench.run plan
```

For a live study, use a clean checkout, build the reader and use an authenticated Claude Code CLI with the flags in [run.py](run.py). Run on a clean profile without extensions or hooks. The runner passes a restricted environment, uses temporary working directories and asks the CLI to load project settings only. It does not forward API key variables. Use a fixed model ID, machine, locale and network. Record the Git commit, CPU, OS, region, time window and any host or provider caching you cannot control.

**Each live command starts up to 72 Claude Code sessions and can cost money.** Set an external spending limit first. These examples use a model placeholder. The two commands together schedule 144 sessions. Neither configures the Gainflow adapter.

```sh
python3 -m bench.run live runs/p1 MODEL_ID 1701 parallel
python3 -m bench.run live runs/s1 MODEL_ID 1701 sequential
```

- **Parallel** launches both related questions across all three arms in one wave of six sessions. This measures the opportunity to join a simultaneous read.
- **Sequential** runs one question across three arms, waits, then launches its sibling. Use a fresh directory. This measures the opportunity for reuse after a previous read. The second agent may choose an entirely different URL.
- Both include initial startup and cold local acquisition. Topic order, question order and launch order are seeded. WebFetch and external caches cannot be forced cold. Keep the two modes separate. Use several precommitted seeds to balance ordering.
- The four-call instruction is a request. Extra calls are counted. The CLI has an eight-turn limit and a 180-second subprocess timeout. An incomplete wave or missing usage prevents a complete report. Retain the interruption and its incurred costs in the study log. Do not rerun only losers.

## Grade before opening the arm labels

The runner writes private responses under random IDs, together with a blank `grades.json`. Give reviewers only the response files, task list, reference records and grade sheet. Shuffle review order, strip identifying self-references and never share raw CLI traces. The ID hides the assignment, but writing style can still hint at a tool.

1. Mark `values` true only if **both** facts match the reference, with correct units, version, date, locale and scope. Equivalent representations count. An abstention on these answerable tasks fails.
2. Mark `evidence` true only when values passed and both literal quotes support the facts on the cited pages. Check context, including headings, qualifiers and neighboring rows. Normalize whitespace only. Research requires two distinct underlying pages. Redirect aliases do not count twice.
3. Two independent reviewers grade every response. Resolve disagreements before unmasking. For volatile facts, compare time-stamped copies from the run window. Flag changes and report a sensitivity analysis alongside the complete set.
4. Save the adjudicated booleans to the original `grades.json`. Before reporting, audit tool traces for actual use of the cited evidence and log any tool-policy violations. Do not publish private paths, full pages, agent histories, keys or identifiers.

```sh
python3 -m bench.score runs/p1
python3 -m bench.score runs/s1
```

The scorer checks assignments, the task hash, main model, completeness, errors, tool use and basic citation shape. It accepts a two-item JSON array, optionally fenced, with official HTTPS sources and quotes of 1 to 16 words. It cannot verify meaning or verbatim provenance without the human grades.

## Read the results

Report the full denominator, grounded successes, factual successes without requiring evidence, paired wins and losses, permission denials, fallback calls, total tokens and estimated cost per grounded success for each category and mode. Include all measured failures in cost. With zero grounded answers the cost ratio is undefined. CLI totals include reported secondary models and cache tokens. List-price estimates can differ from invoices and subscription costs.

Session p50 and p95 include process launch. A wave time covers competing arms together. It cannot establish an isolated swarm speedup. `reader-counts.json` records local reader starts, joins and hits per store. Count requested URLs separately from starts. A join saves a reader start but says nothing about hidden HTTP retries inside WebFetch.

## Before publishing a performance claim

The following is a proposed validation study. The small public runner does not implement these extra experiments or confidence intervals.

- Freeze a private holdout with at least 10 independent publishers per category and four questions each. That is 240 tasks and 720 sessions per three-arm condition. Size the final sample using variance and disagreement from the pilot. Exclude calibration publishers and freeze code before revealing tasks.
- Cross content categories with static HTML, JS-heavy pages, redirects, short and long documents. Record observed difficulty independently of Relay. Include unrelated pages, partial overlap and repeated pages. Let natural discovery determine reuse on the primary track. Separately give all arms identical URLs to isolate extraction. Report unsupported and intentionally unanswerable cases as a separate abstention test.
- Repeat on at least three dates. Run each arm alone in randomized order at fixed concurrency for wall time, process-tree CPU and peak memory. Keep cold and warm runs separate. Publish the exact workload, resource sampling method, failure taxonomy and anonymized per-task measurements.
- Compare paired differences. Resample whole publishers within each category, keeping all questions, arms and repeats together. Use 10,000 resamples. An example preregistered gate requires a one-sided 95% lower bound above minus 2 percentage points on grounded success, no category point loss over 5 points, and an upper 95% bound below 1 on the cost ratio. A wide interval means inconclusive. Four tasks per category cannot establish equivalence.
- To test the optional Gainflow adapter, add a separate, explicitly budgeted arm against shared Relay on the **same** regional tasks. Count corrected answers, regressions, provider attempts, actual charges, and end-to-end delay for every assigned question. Score all regional questions even when no fallback fired. Keep replays separate from live latency and billing.
