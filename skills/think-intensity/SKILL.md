---
name: think-intensity
description: Evaluate the user's "think intensity" — the critical thinking they invest when collaborating with an AI coding agent (Claude Code or GitHub Copilot in VS Code) — from their local session transcripts. Scores five dimensions (意图清晰、独立判断、验证、理解、担当与标准) and five attitudes, places each task group on a reliance spectrum (回避使用/过度把控/协作增强/合理放手/被动依从/放弃判断), and renders a local HTML/PDF report. Use when the user asks to evaluate, assess or re-test their critical thinking / 思考强度 / AI collaboration habits, or to merge results from several machines.
---

# Think Intensity evaluation

Everything stays on this machine: transcripts are read locally, rated by subagents under the user's own account, and the report is a local file. Never publish or upload the report or the extracted data unless the user explicitly asks.

Paths: `SK` = the folder that contains this SKILL.md (in Claude Code that is `${CLAUDE_PLUGIN_ROOT}/skills/think-intensity`; in GitHub Copilot and Antigravity use the path you loaded this file from). The rater's instructions are in `$SK/../../agents/ti-rater.md`. Run directory: `RUN=~/.think-intensity/runs/<YYYY-MM-DD-HHMM>` (create it; on Windows `~` is `%USERPROFILE%`). All scripts are plain Python 3 with no dependencies; run them with `python3 -I` (on Windows without `python3`, use `py -3 -I` or `python -I`).

## Agents: whose transcripts, and where this runs
The plugin is installed in one agent (the **host**) and can rate the transcripts of **every supported agent on this machine**, not only the host's. Step 0 finds them; the user picks which to include.

Supported transcript sources (registered in `scripts/agents.py`; each home is searched in the current user's home and, from WSL, in the Windows profiles too):

| Label | Agent | Read from | Left out |
|---|---|---|---|
| `claude` | Claude Code | `~/.claude/projects` (`extract.py`) | `sdk-*` sessions |
| `copilot` | GitHub Copilot in VS Code | VS Code's Copilot Chat sessions (`extract_copilot.py`) | Try Again requests |
| `copilot-cli` | GitHub Copilot CLI | `~/.copilot/session-state/*/events.jsonl` (`extract_copilot_cli.py`) | subagent internals, messages sent by agents |
| `codex` | Codex (CLI, IDE, desktop) | `~/.codex/sessions`, `archived_sessions` (`extract_codex.py`) | non-interactive runs (`codex exec`, MCP) |
| `hermes` | Hermes Agent | `~/.hermes/state.db`, read-only (`extract_hermes.py`) | cron and subagent sessions, other people's chat messages, system-written prompts |
| `pi` | Pi | `~/.pi/agent/sessions` (`extract_pi.py`) | orchestrated sessions whose user messages are only a brief file |
| `antigravity` | Antigravity | `~/.gemini/antigravity/conversations/*.db`, read from a temporary copy (`extract_antigravity.py`) | system notifications, subagent conversations |

Hermes conversations held in Feishu chats are named `hermes:feishu-dm` or `hermes:feishu-group-<chat>`. Hermes in group chats can produce many turns; suggest `sample` mode when it dominates the table.

Only two things depend on the host:

| | Claude Code | GitHub Copilot (VS Code) | Antigravity |
|---|---|---|---|
| Rater (Steps 3–5) | the `think-intensity:ti-rater` agent | the `ti-rater` custom agent from this plugin, run as a subagent with Copilot's subagent tool (`runSubagent` / `task`) | a subagent you start with Antigravity's subagent tools (`define_subagent`, then `invoke_subagent`), whose system prompt is the body of `$SK/../../agents/ti-rater.md` and which may read and write files and run commands. Antigravity skips the plugin's own `ti-rater` file because its frontmatter is in Claude Code's format |
| Asking the user | `AskUserQuestion` | Copilot's question tool (`askQuestions`) or plain text | Antigravity's question tool (`ask_question`) or plain text |

If the rater agent is not available (no subagent tool, or `ti-rater` not listed), run each rater as a generic subagent whose prompt is the body of `agents/ti-rater.md` (everything after its frontmatter) followed by the dispatch fields below. Only rate in your own context as a last resort, and then skip Step 4: a re-rating by the same context is not independent.
Where these steps say to send errors back to a rater (`SendMessage`) and the host cannot continue a finished subagent, start a new rater with the same fields plus the error list, and tell it to fix the existing `out` file instead of starting over.

## Arguments
Parse from the user's request (defaults in brackets). Which projects and conversations are rated is always confirmed by the user in Step 1b:
- period: `--days N` [30], or `--since/--until`
- scope: `--include REGEX` / `--exclude REGEX` on project names [all projects]
- mode: `full` [default] | `sample` (quick re-test: `--max-turns-per-project 40`) | `merge` (combine existing runs)
- report language: `--lang CODE` if the user names one ("用英文出报告", "in Japanese") [the user's main language, confirmed in Step 1b]
- `--pdf` to also export a PDF
- `--no-rerate` to skip the reliability check

## Step 0 — Find the agents on this machine
```
python3 -I $SK/scripts/detect.py --days 30
```
Show the user the table (agent, sessions in the period, newest date, status) and ask which **ratable** agents to include; default all of them (the `ratable:` line). Mention agents that are found but not supported yet, so the user knows they were seen and skipped. If the user already named agents ("只评 Copilot"), use those and just state it. If the user names an agent that is not supported yet, say so and continue with the others.

## Step 1 — Extract
```
python3 -I $SK/scripts/extract_all.py --out $RUN/data --agents claude,copilot --days 30 [--include …] [--exclude …] [--max-turns-per-project N]
```
`--agents` takes the chosen labels (or `all`). Project names become `<label>:<project>` (e.g. `copilot:my-app`), so each project shows which agent it came from, and the report scores each agent separately as well as together. If an agent's transcripts live somewhere else, pass `--source <label>=PATH` (repeatable), e.g. `--source copilot=/path/to/Code/User` or `--source codex=/path/to/.codex`.
Copilot projects are named after the workspace folder; sessions opened with no folder are grouped as `(no-folder)`. Copilot requests sent by the Try Again button are dropped; turns run in Autopilot are marked `autopilot`, and questions Autopilot answered are marked as not answered by the user.
`--include/--exclude` only narrow what is extracted; the user still picks in Step 1b.
Sessions from every interactive front end are included (terminal `cli`, VS Code `claude-vscode`, Desktop, JetBrains …); programmatic `sdk-*` sessions (`claude -p`, Agent SDK — prompts written by scripts) are skipped. Use `--skip-entrypoints ''` to keep them, or `--entrypoints cli,claude-vscode` for an explicit allowlist. Mention the per-agent turn counts, `turns_by_entrypoint` and `excluded_sessions` from the output when showing the table in Step 1b. A session that ran this evaluation is always skipped (it is the evaluation, not the user's work). Secrets in the extracted text (provider tokens, keys, passwords, connection strings, JWTs, long high-entropy strings) are masked as `[REDACTED:<kind>]` before anything is written; `redacted` in the output says how many. To mask an older run in place: `python3 -I $SK/scripts/redact.py $RUN/data $RUN/batches`.

## Step 1b — The user picks the conversations (always, before any rating)
Never batch or rate before the user has chosen. Show the numbered list:
```
python3 -I $SK/scripts/select.py --data $RUN/data
```
Paste the table to the user (number, turns, chars, conversations, last date, project) with the period and total est_tokens, and ask in plain text which to include. They may answer with project numbers (`1,3,5-8`, `all`, or "all except 4,9"). If they want to look inside a project, list its conversations (session id, date, turns, first message):
```
python3 -I $SK/scripts/select.py --data $RUN/data --show 3,7
```
and let them keep or drop individual conversations. Do not choose for them and do not use AskUserQuestion for this (too many options). Then apply their choice:
```
python3 -I $SK/scripts/select.py --data $RUN/data --keep <nums|all> [--drop <nums>] [--keep-sessions id,…] [--drop-sessions id,…]
```
The numbers always refer to the full list; the original data stays in `$RUN/data/full/`, so a new choice can be applied again. Show the resulting table and est_tokens. Each full run of ~1.3M characters cost about 1.6M tokens in practice, plus ~0.2M for the re-rating. **Ask the user to confirm before rating** when est_tokens is above 300,000; offer `sample` mode or a smaller selection as cheaper alternatives. In `sample` mode, rerun Step 1 with `--max-turns-per-project` and repeat the selection.

**Report language (before rating, because the raters write titles and reasons in it).** `select.py` prints `lang` for the chosen conversations: `primary` (the language most of the user's turns are written in) and `shares`. If the user already named a language, use it and just state it. Otherwise ask with your question tool (AskUserQuestion in Claude Code): first option the detected primary language, marked "(Recommended)" with its share (e.g. "中文 (92% of your messages)"); then the next language in `shares`, or English/中文 if there is none; the user can type any other language under "Other". Ask this in the user's own language, and in the same AskUserQuestion call as the token confirmation when that is needed. Record the result as a short code `LANG` (`zh` = 简体中文, `zh-Hant` = 繁體中文, `en`, `ja`, `ko`, `fr`, `de`, `es`, `pt`, …). Name Chinese options by script (简体中文 / 繁體中文), never just "中文"; when `shares` has both `zh` and `zh-Hant`, offer both.

## Step 2 — Batch
```
python3 -I $SK/scripts/batch.py --data $RUN/data --out $RUN/batches --target-chars 180000
```

## Step 3 — Rate in parallel
For every `bNN.json` in `$RUN/batches`, dispatch one rater (`think-intensity:ti-rater` in Claude Code, `ti-rater` in Copilot; see the table above), all in a single message so they run in parallel (in the background when possible). Prompt for each:
```
mode: rate
rubric: $SK/references/rubric.md
calibration: $SK/references/calibration.md
data: $RUN/batches/bNN.json
out: $RUN/results/bNN.result.json
prefix: bNN
verify: $SK/scripts/verify.py
lang: $LANG
```
Create `$RUN/results` first. When an agent finishes, run `verify.py` on its result yourself; if it fails, send the errors back to that agent (SendMessage) instead of starting a new one. Report progress to the user in one line as batches finish.

## Step 4 — Re-rate a sample (reliability)
Unless `--no-rerate`:
```
python3 -I $SK/scripts/sample.py --batches $RUN/batches --results $RUN/results --out $RUN/sample.json --per-batch 5
```
Dispatch one more rater with `mode: rerate`, `lang: $LANG`, `data: $RUN/sample.json`, `out: $RUN/rerate.result.json`, `prefix: rr`. It must not read `$RUN/results`.

## Step 5 — Aggregate, retell the examples, render
```
python3 -I $SK/scripts/aggregate.py --results $RUN/results --manifest $RUN/data/manifest.json [--rerate $RUN/rerate.result.json] --out $RUN/summary.json
python3 -I $SK/scripts/cases.py --summary $RUN/summary.json --batches $RUN/batches --results $RUN/results --out $RUN/cases.todo.json
```
`cases.py` picks the report's examples (for 中/高探索性: 2 highlights and 2 gaps each) and bundles their transcript turns. Dispatch one rater with `mode: cases`, `lang: $LANG`, `data: $RUN/cases.todo.json`, `out: $RUN/cases.json`, `verify: $SK/scripts/cases.py`; it retells each case (过程回顾, 判断, 建议) and checks itself with `cases.py --check`. Then:
```
python3 -I $SK/scripts/render.py --summary $RUN/summary.json --cases $RUN/cases.json --out $RUN/report.html --lang $LANG [--pdf $RUN/report.pdf]
```
The report runs: total score with a pie of the three task types and one radar per type; 01 the reliance spectrum; 02 the attitude table (each attitude against its CCTDI disposition and matching habit); 03 highlights and improvements with the retold cases and the action list; appendices (method, data incl. per-project tables, limits). Without `--cases` the examples fall back to the raters' one-line reasons.
Language packs live in `$SK/assets/i18n/` (`zh.json` 简体, `zh-Hant.json` 繁體, `en.json`). For any other language, translate `$SK/assets/i18n/en.json` yourself into `$RUN/i18n.$LANG.json`: same keys, same `{placeholders}`, same list lengths, only the values translated; set `meta.code`, `meta.name`, `meta.html_lang` and the separators (`list_sep`, `semi`, `colon`, `comma`) for that language. Keep labels as short as the English ones (radar labels use `dim_short`). Then add `--i18n $RUN/i18n.$LANG.json`; render.py prints any key it had to fall back to English, so fix those and render again.
To re-render an existing run in another language later, only `--lang` changes the labels; titles and reasons stay in the language the raters wrote (render.py says so). A full switch needs re-rating.
Open the HTML for the user (`open` on macOS, `xdg-open` on Linux, `start` on Windows, `explorer.exe "$(wslpath -w <file>)"` in WSL). The report has an 「导出 PDF」 button (top right) that prints with the same layout; `--pdf` produces the identical file headlessly.

## Merge mode (several machines)
Copy each machine's `~/.think-intensity/runs/<run>/` folder (only `results/`, `data/manifest.json` and optionally `rerate.result.json` are needed) into one place, then:
```
python3 -I $SK/scripts/aggregate.py --results <runA>/results --results <runB>/results --manifest <runA>/data/manifest.json --manifest <runB>/data/manifest.json --out merged/summary.json
python3 -I $SK/scripts/render.py --summary merged/summary.json --out merged/report.html
```
If `summary.comparable` is false (different rubric versions or rater models), say so: the scores cannot be compared directly.

## Step 6 — Report back
Tell the user, briefly and in their language: total /100 and how it splits across the groups (`groups[].points` of `budget`: 低 16.7, 中 33.3, 高 50, so a group with no problems adds 0); the state of each task group (低探索性 / 中探索性 / 高探索性); the weakest dimension and the lowest attitude; when several agents were rated, each agent's total and group states from `agents[]` and where they differ most; agreement figures (flag any dimension with exact agreement below 80% as medium confidence); and where the report files are. Point out that results describe behaviour visible in this machine's transcripts of the evaluated agents only: for Claude Code the terminal, IDE extensions and the Desktop Code tab (not claude.ai chats); for the other agents the local stores listed in the table above (not cloud or web sessions such as Copilot on github.com or Codex cloud tasks). Name what each extractor left out (`excluded_sessions`).

When the user compares with an earlier run, read both `summary.json` files and compare group states and dimensions, noting any change in rubric version or rater model.
