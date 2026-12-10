# Think Intensity

**English** · [简体中文](README.zh-CN.md)

A plugin that measures how much critical thinking **you** put into working with an AI coding agent, based on your own local session history. It runs in **Claude Code** and in **GitHub Copilot (VS Code)**.

**Install it once, in either agent.** It first looks for every AI coding agent with session history on this machine, lets you pick which to include, then rates them together and scores each agent separately, so you can see where you hand over more of your thinking. Ratable today: Claude Code, GitHub Copilot (VS Code), GitHub Copilot CLI, Codex, Hermes Agent, Pi and Antigravity.

> This is a multi-agent fork of [10XTeams/ThinkIntensity](https://github.com/10XTeams/ThinkIntensity) (MIT). The rubric, scoring and report are upstream's; this fork adds other agents: GitHub Copilot (VS Code and CLI), Codex, Hermes Agent, Pi and Antigravity. The plugin itself installs in Claude Code or GitHub Copilot (VS Code).

**Claude Code**
```
/plugin marketplace add Restry/ThinkIntensity
/plugin install think-intensity@think-intensity
```
Then ask: *"Evaluate my think intensity for the last 30 days."*

**Antigravity** (app, IDE and CLI share the install)
```
agy plugin install https://github.com/Restry/ThinkIntensity
```
`agy` converts the Claude Code plugin and installs it to `~/.gemini/config/plugins/think-intensity`. Then type `/think-intensity` in an Antigravity conversation (or ask in plain words). Antigravity skips the bundled `ti-rater` agent file, whose frontmatter is in Claude Code's format, so the skill starts its raters as Antigravity subagents with the same instructions. Update later with `agy plugin uninstall think-intensity` and install again.

**GitHub Copilot (VS Code)**

Agent plugins are a preview feature of recent VS Code builds. Either:
- Command Palette → **Chat: Install Plugin from Source** → `https://github.com/Restry/ThinkIntensity`, or
- add the marketplace in Settings, then install **think-intensity** from **Agent Customizations → Plugins**:
  ```json
  "chat.plugins.marketplaces": ["Restry/ThinkIntensity"]
  ```

Then, in Copilot Chat in **Agent** mode: `/think-intensity quick re-test of the last 30 days` (or just ask in plain words). Python 3 must be available where Copilot's terminal runs. In a WSL window, the Windows-side Copilot sessions under `/mnt/c/Users/*/AppData/Roaming/Code/User` are found automatically.

## Why

*"All tests pass ✅"* → `ok, commit` → ship. With agents it's easy to approve a summary without making a single decision.

Addy Osmani calls where this ends up **cognitive surrender**: the AI's answer quietly becomes yours ([*Critical thinking when agents do the work*](https://x.com/addyosmani/article/2117512471930167377), X). Research backs this up:

- **Shaw & Nave, Wharton 2026** ([SSRN](https://papers.ssrn.com/abstract=6097646)): with AI help, accuracy rose ~25 pts when the AI was right and fell ~15 pts when it was wrong. Confidence rose in both cases.
- **Lee et al., Microsoft Research, CHI 2025** ([paper](https://www.microsoft.com/en-us/research/?p=1135061)): the more knowledge workers trusted GenAI, the less critical thinking they reported.

Think Intensity shows where you stand, based on what you actually did rather than what you remember doing.

## What it measures

Your history is split into **problems** (one goal, from ask to done).

**1. How demanding each problem is.** Five features, 0–2 each: uncertainty, number of key decisions, consequence (reversible → costly to undo → irreversible or outward-facing), novelty and conflicting requirements. The sum sorts every problem into one of three task types, each with its own expectation:

| Task type | Feature score | What good looks like |
|---|---|---|
| Routine tasks | 0–3 | State the goal, then let go; no need to check each one |
| Tasks that need your review | 4–6 | Check the result before it ships; understand Claude's trade-offs |
| Tasks you need to lead | 7–10 | Form your own view and set the standard first; check before delivery |

**2. Who did the thinking.** Each problem is scored on five habits, and each step is marked as done by **you**, by **Claude** (and you accepted it), or by **nobody**. Tasks with several key decisions are judged decision by decision.

| Habit | Question |
|---|---|
| Clear intent | Did you state goal, constraints and "done" before Claude started? |
| Own judgement | On key decisions, did you form your own view or just accept? |
| Verification | Did you check real evidence, or only the summary? |
| Understanding | Do you know which trade-offs Claude made, and why? |
| Ownership & standards | Did you review before irreversible or outward-facing actions, or capture what you learned? |

**3. The total, out of 100.** Each task type owns a fixed share in proportion to its demand: routine 16.7, review 33.3, lead 50 (1 : 2 : 3). A type earns its share times its average habit score. A type you never ran adds nothing, so leading demanding work yourself is what lifts the score.

**4. Where you stand.** Each task type lands on a **reliance spectrum**: avoidance · over-control · *augmented* · *sensible delegation* · passive acceptance · surrendered judgement. Handing routine work over completely counts as good; letting Claude's answer quietly become your conclusion on a key decision doesn't.

**5. Attitudes.** Five attitudes, scored 1–5, are taken from the critical-thinking dispositions in the Delphi consensus and the CCTDI: truth-seeking, open-mindedness, inquisitiveness, confidence in your own reasoning (independence) and maturity of judgement (prudence). They are shown next to the habit each should show up in, as a cross-check, and do not count toward the total.

Parallel rater agents score against a fixed [rubric](skills/think-intensity/references/rubric.md) (v4.6) with [calibration examples](skills/think-intensity/references/calibration.md), and an independent rater re-scores a sample to measure agreement.

## The report

A local **HTML / PDF** file (also exportable from the page), in four parts:

1. **Score**: the total, a pie of how your problems split across the three task types, and one radar of the five habits per type.
2. **Reliance spectrum**: one bar per task type, with how to read it.
3. **Attitude table**: each attitude next to its classic critical-thinking disposition, what it looks like when working with AI, and its matching habit.
4. **Highlights and improvements**: for the review and lead task types, two highlights and two gaps each, retold step by step (what you asked, what Claude did, how you responded), with the judgement in plain words and a concrete suggestion you could say next time. Then a prioritized action list.

Appendices cover the method, per-project and per-problem data, inter-rater agreement and limits.

## Usage

```
Evaluate my think intensity for the last 30 days
Quick re-test, only the Pose3D and Opera projects     # sampling mode, cheaper
Make a PDF
Merge the results from this machine and my laptop
```

You choose which projects and conversations are included, see an estimated token cost, and confirm before anything is scored.

<details>
<summary><b>Report language</b></summary>

- The language is detected from what you typed in the selected conversations (code, paths and links are ignored). Simplified and Traditional Chinese are told apart.
- You confirm the language once before scoring, or set it upfront (*"report in English"*). It must be fixed before scoring because raters write titles and reasons in it. Your quotes stay in the original language.
- English, 简体中文 and 繁體中文 are built in (`assets/i18n/`). Other languages are translated from English at render time.
</details>

<details>
<summary><b>Scope</b></summary>

Only transcripts stored on **this machine** are read (and, from WSL, the Windows side too): Claude Code `~/.claude/projects`; GitHub Copilot Chat in VS Code `<VS Code user data>/workspaceStorage/*/chatSessions`; Copilot CLI `~/.copilot/session-state`; Codex `~/.codex/sessions`; Hermes `~/.hermes/state.db` (read-only); Pi `~/.pi/agent/sessions`; Antigravity `~/.gemini/antigravity/conversations` (read from a copy). Each extractor leaves out what you did not type yourself: scripted or non-interactive runs, cron and subagent sessions, orchestrated briefs, system notices, and other people's messages in Hermes group chats. One run can include any of them; project names carry the agent (`claude:…`, `codex:…`), and the report adds a per-agent comparison. The table below is for Claude Code.

| | |
|---|---|
| ✅ Included | Terminal; VS Code extension and forks (Cursor, Windsurf…); JetBrains; Neovim / Emacs via IDE protocol; Claude Desktop Code tab |
| ❌ Programmatic | `sdk-*` sessions (`claude -p`, Agent SDK) are excluded by default. This also excludes Agent-SDK front-ends such as Zed (ACP) |
| ❌ Not local | claude.ai/code and cloud sessions; GitHub Actions; Claude in Slack; regular claude.ai / Desktop chats |
| ❌ Other tools | Cursor's own agent, Copilot on github.com, etc. (the agents above have their own extractors) |

For Copilot: requests sent by the **Try Again** button are dropped; turns run in **Autopilot** are marked, and questions Autopilot answered for you are not counted as your decisions.

Context your editor attaches (open file, selection) doesn't count as your words. Use `--skip-entrypoints ''` to keep every source, or `--entrypoints cli,claude-vscode` to choose which ones to keep.
</details>

<details>
<summary><b>Multiple machines</b></summary>

Run the plugin on each machine, then copy each `~/.think-intensity/runs/<run>/` (only `results/` and `data/manifest.json` are needed) into one place and ask it to merge. Results from a different rubric version or rater model are flagged as not directly comparable.
</details>

## Privacy

- It reads local transcripts only. Scoring runs as subagents under your own Claude or GitHub Copilot account.
- All output goes to `~/.think-intensity/runs/<timestamp>/`. Nothing is uploaded.
- The report quotes you, so read it before you share it.

## Cost

About 1.5 tokens per character. A full 30-day run (~1,500 turns) with re-rating and the retold cases uses **~2.6M tokens**. Sampling mode (latest 40 turns per project) usually stays **under 500K**.

## Sources

| Source | Used for |
|---|---|
| Addy Osmani, [*Critical thinking when agents do the work*](https://x.com/addyosmani/article/2117512471930167377) ([post](https://x.com/addyosmani/status/2117512471930167377)), X, 2026 | Offloading → deferral → surrender spectrum; intent debt; surrendering verification |
| Shaw & Nave, [*Thinking—Fast, Slow, and Artificial*](https://papers.ssrn.com/abstract=6097646), Wharton, 2026 ([summary](https://executiveeducation.wharton.upenn.edu/thought-leadership/wharton-at-work/2026/05/thinking-fast-slow-and-artificially/)) | Cognitive surrender: concept and evidence |
| Lee et al., [*The Impact of Generative AI on Critical Thinking*](https://www.microsoft.com/en-us/research/?p=1135061), CHI 2025 | Shift toward verification and task stewardship |
| Facione, [*The Delphi Report*](https://philarchive.org/rec/FACCTA), APA, 1990 | Consensus definition of critical-thinking skills and dispositions |
| CCTST / CCTDI, W-GCTA, HCTA ([overview](https://plato.stanford.edu/entries/critical-thinking/assessment.html)) | Skill dimensions and the five attitudes |

A 16-item self-assessment scorecard (Chinese) that maps to these instruments is in [`docs/`](docs/AI时代批判性思维打分表.md) ([interactive](docs/scorecard.html)).

## Limitations

- It only sees the local transcripts listed under Scope. Claude's replies are partly truncated, and screenshots aren't visible.
- The rubric is **not externally validated**. Use it to track your own change over time, not to compare yourself with others.

## Layout

```
agents/ti-rater.md          rater and case writer (Claude format; VS Code maps it for Copilot)
skills/think-intensity/
  SKILL.md                  extract → select → batch → rate → re-rate → aggregate → retell cases → report
  references/               rubric.md, calibration.md
  scripts/                  Python 3, no dependencies
    agents.py               which agents exist and where their transcripts live
    detect.py               lists the agents found on this machine
    extract_all.py          extracts the chosen agents into one data set
    extract.py              Claude Code transcripts
    extract_copilot.py      GitHub Copilot Chat (VS Code)
    extract_copilot_cli.py  GitHub Copilot CLI
    extract_codex.py        Codex
    extract_hermes.py       Hermes Agent
    extract_pi.py           Pi
    extract_antigravity.py  Antigravity
  assets/                   report.html, i18n/
docs/                       self-assessment scorecard
```

## License

[MIT](LICENSE)
