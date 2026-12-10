# Think Intensity 思考强度

[English](README.md) · **简体中文**

一个插件：根据你本机的会话记录，评估**你**在和 AI 编程助手协作时投入了多少批判性思维。它能在 **Claude Code** 和 **GitHub Copilot（VS Code）** 里运行。

**只需在其中一个 Agent 里装一次。** 它会先找出本机所有有会话记录的 AI 编程 Agent，让你选要评哪些，然后放在一起评分，同时给每个 Agent 单独算分，让你看出自己在哪个工具上更容易“放手”。目前能评：Claude Code、GitHub Copilot（VS Code）、GitHub Copilot CLI、Codex、Hermes Agent、Pi、Antigravity。

> 本仓库是 [10XTeams/ThinkIntensity](https://github.com/10XTeams/ThinkIntensity)（MIT 许可）的多 Agent 版本。评分细则、打分和报告都来自原项目，这里增加了对其他 Agent 的支持：GitHub Copilot（VS Code 和 CLI）、Codex、Hermes Agent、Pi、Antigravity。插件本身装在 Claude Code 或 GitHub Copilot（VS Code）里。

**Claude Code**
```
/plugin marketplace add Restry/ThinkIntensity
/plugin install think-intensity@think-intensity
```
然后说："评测我最近 30 天的思考强度"。

**Antigravity**（应用、IDE 和 CLI 共用同一份安装）
```
agy plugin install https://github.com/Restry/ThinkIntensity
```
`agy` 会把这个 Claude Code 格式的插件转换后装到 `~/.gemini/config/plugins/think-intensity`。装好后在 Antigravity 的对话里输入 `/think-intensity`，或者直接用大白话说。插件自带的评分员 `ti-rater` 用的是 Claude Code 的写法，Antigravity 会跳过它；技能会改用 Antigravity 自己的子代理，按同一份说明评分。以后更新：先 `agy plugin uninstall think-intensity`，再重新安装。

**GitHub Copilot（VS Code）**

插件功能需要较新的 VS Code，目前还是预览功能。两种装法任选一种：
- 命令面板 → **Chat: Install Plugin from Source** → 输入 `https://github.com/Restry/ThinkIntensity`；
- 在设置里加上插件市场，再到 **Agent Customizations → Plugins** 安装 **think-intensity**：
  ```json
  "chat.plugins.marketplaces": ["Restry/ThinkIntensity"]
  ```

装好后在 Copilot Chat 的 **Agent** 模式里输入 `/think-intensity 快速复测一下我最近 30 天的思考强度`，或者直接用大白话说。Copilot 运行终端命令的那台机器上需要有 Python 3。在 WSL 窗口里运行时，会自动找到 Windows 那边 `/mnt/c/Users/*/AppData/Roaming/Code/User` 下的 Copilot 会话。

## 为什么

"测试全部通过 ✅" → `ok，提交` → 上线。有了 agent，你很容易批准了一段总结，却一个决定都没做。

Addy Osmani 把这种状态的终点叫作**认知投降**（cognitive surrender）：AI 的答案悄悄成了你的答案（[*Critical thinking when agents do the work*](https://x.com/addyosmani/article/2117512471930167377)，X）。研究也印证了这一点：

- **Shaw & Nave，沃顿 2026**（[SSRN](https://papers.ssrn.com/abstract=6097646)）：借助 AI 时，AI 答对正确率提高约 25 个百分点，AI 答错则下降约 15 个百分点；两种情况下信心都上升了。
- **Lee 等，微软研究院，CHI 2025**（[论文](https://www.microsoft.com/en-us/research/?p=1135061)）：知识工作者越信任生成式 AI，自报的批判性思考越少。

Think Intensity 按你实际做了什么来告诉你处在哪个位置，而不是按你记得自己做了什么。

## 评什么

会话历史会被切成一个个**问题**（一个目标从提出到完成）。

**1. 问题有多难。** 看五个特征，每项 0–2 分：不确定性、主干决定数、后果（可撤销 → 撤销有成本 → 不可逆或对外）、新颖度、需求冲突。按总分把每个问题归入三类任务，每类的要求不同：

| 任务类型 | 特征分 | 怎样算做得好 |
|---|---|---|
| 例行任务 | 0–3 | 讲清目标后放手，不必逐一检验 |
| 需要把关的任务 | 4–6 | 放行前检验结果，弄懂 Claude 的取舍 |
| 需要你主导的任务 | 7–10 | 先有自己的判断、定好标准，再让 Claude 执行，交付前检验 |

**2. 思考是谁做的。** 每个问题按五项协作习惯打分，每一步标出是**你**做的、**Claude** 做的（你接受了），还是**没人**做。有多个主干决定的任务，逐个决定判。

| 协作习惯 | 问的是 |
|---|---|
| 意图清晰 | Claude 动手前，你讲清目标、约束和完成标准了吗？ |
| 独立判断 | 关键决定上，你有自己的看法，还是直接接受？ |
| 验证 | 你看的是真实证据，还是只看了总结？ |
| 理解 | 你知道 Claude 做了哪些取舍、为什么吗？ |
| 担当与标准 | 不可撤销或对外的操作前，你把关了吗？结论和教训沉淀下来了吗？ |

**3. 总分，满分 100。** 三类任务按难度固定配分：例行 16.7、把关 33.3、主导 50（1 : 2 : 3）。每类得分 = 配分 × 该类五项习惯的平均表现。没做过的那类任务不得分，所以亲自主导高难度任务才能把总分拉上去。

**4. 你的位置。** 每类任务单独落在一条**依赖光谱**上：回避使用 · 过度把控 · *协作增强* · *合理放手* · 被动依从 · 放弃判断。例行任务完全放手算好事；在关键决定上让 Claude 的答案不知不觉成了你的结论，就不算了。

**5. 态度。** 五项态度（1–5 分）取自德尔菲专家共识和 CCTDI 量表里的批判性思维倾向：求真、开放、好奇、推理自信（独立）、审慎。报告把每项态度和它应该体现出来的那项习惯放在一起对照，不计入总分。

多个评分子代理并行，按固定[细则](skills/think-intensity/references/rubric.md)（v4.6）和[校准样例](skills/think-intensity/references/calibration.md)打分，再由一个独立评分员抽样复评，计算一致率。

## 报告

输出本地 **HTML / PDF**（页面上也能一键导出 PDF），分四部分：

1. **总分**：总分、三类任务分布的饼图，以及每类任务一张五项习惯雷达图。
2. **依赖光谱**：每类任务一条，附解读方法。
3. **态度对应表**：每项态度对应的传统批判性思维倾向、在与 AI 协作中具体看什么、对应哪项习惯。
4. **亮点与提升点**：需要把关和需要你主导的两类任务，各选 2 个亮点、2 个提升点，逐步回顾过程（你问了什么、Claude 做了什么、你怎么回应），用大白话说明判断，并给出下次可以直接照着说的建议；最后是按优先级排列的行动清单。

附录是评测方法、分项目和逐个问题的数据、复评一致率和局限。

## 使用

```
评测我最近 30 天的思考强度
快速复测一下，只看 Pose3D 和 Opera        # 抽样模式，更省
生成 PDF
把这台和另一台机器的结果合并
```

参与评测的项目和对话由你来选，选完会显示预估 token，你确认后才开始评分。

<details>
<summary><b>报告语言</b></summary>

- 根据你在选中对话里自己输入的内容（不算代码、路径、链接）自动检测语言，能区分简体和繁体。
- 评分前会让你确认一次，也可以一开始就指定（"用英文出报告"）。语言必须在评分前定下来，因为评分员会用这个语言写标题和理由；你的原话保留原文。
- 内置简体中文、繁體中文、英文三套界面文字（`assets/i18n/`），其他语言在生成报告时从英文翻译。
</details>

<details>
<summary><b>评测范围</b></summary>

只读**本机**的会话记录（在 WSL 里运行时也读 Windows 那边的）：Claude Code `~/.claude/projects`；VS Code 里的 GitHub Copilot Chat `<VS Code 用户数据>/workspaceStorage/*/chatSessions`；Copilot CLI `~/.copilot/session-state`；Codex `~/.codex/sessions`；Hermes `~/.hermes/state.db`（只读打开）；Pi `~/.pi/agent/sessions`；Antigravity `~/.gemini/antigravity/conversations`（读取副本）。每个提取脚本都会去掉不是你亲手输入的内容：脚本或非交互的运行、定时任务和子代理会话、编排器下发的任务说明、系统通知，以及 Hermes 群聊里别人的消息。一次可以同时评多个，项目名带 Agent 标签（`claude:…`、`codex:…`），报告里另有各 Agent 对比。下表说的是 Claude Code。

| | |
|---|---|
| ✅ 包含 | 终端；VS Code 扩展及 Cursor、Windsurf 等；JetBrains；通过 IDE 协议接入的 Neovim / Emacs；Claude Desktop 的 Code 标签页 |
| ❌ 程序化调用 | `sdk-*` 会话（`claude -p`、Agent SDK）默认排除，Zed（ACP）等基于 Agent SDK 的前端也因此被排除 |
| ❌ 不在本机 | claude.ai/code 与云端会话；GitHub Actions；Slack 里的 Claude；claude.ai / Desktop 普通聊天 |
| ❌ 其他工具 | Cursor 自带的 Agent、github.com 上的 Copilot 等（上面列出的 Agent 各有提取脚本） |

Copilot 的记录里，点 **Try Again** 按钮自动发出的请求会被去掉；开着 **Autopilot** 的轮次会单独标出，Autopilot 替你回答的选择题不算你的决定。

编辑器自动附带的打开文件和选中代码不算你写的话。`--skip-entrypoints ''` 保留全部来源，`--entrypoints cli,claude-vscode` 只收你指定的来源。
</details>

<details>
<summary><b>多台机器</b></summary>

在每台机器上分别运行，把各自的 `~/.think-intensity/runs/<run>/`（只需要 `results/` 和 `data/manifest.json`）拷到一处，再让它合并。细则版本或评分模型不同的结果会被标为"不可直接比较"。
</details>

## 隐私

- 只读本机记录，评分在你自己的 Claude 或 GitHub Copilot 账号下由子代理完成。
- 所有输出都写在 `~/.think-intensity/runs/<时间>/`，不上传。
- 报告里有你的原话，分享前请先看一遍。

## 成本

约 1.5 token / 字符。30 天全量（约 1500 轮）加复评和案例回顾约 **260 万 token**；抽样模式（每个项目最近 40 轮）通常在 **50 万以内**。

## 引用来源

| 来源 | 用于 |
|---|---|
| Addy Osmani，[*Critical thinking when agents do the work*](https://x.com/addyosmani/article/2117512471930167377)（[原帖](https://x.com/addyosmani/status/2117512471930167377)），X，2026 | 卸载 → 依从 → 投降光谱；意图债务；验证本身也被交出去 |
| Shaw & Nave，[*Thinking—Fast, Slow, and Artificial*](https://papers.ssrn.com/abstract=6097646)，沃顿，2026（[解读](https://executiveeducation.wharton.upenn.edu/thought-leadership/wharton-at-work/2026/05/thinking-fast-slow-and-artificially/)） | 认知投降的概念与实验证据 |
| Lee 等，[*The Impact of Generative AI on Critical Thinking*](https://www.microsoft.com/en-us/research/?p=1135061)，CHI 2025 | 批判性思维转向核实与任务把关 |
| Facione，[*Delphi 报告*](https://philarchive.org/rec/FACCTA)，美国哲学学会，1990 | 批判性思维技能与倾向的专家共识定义 |
| CCTST / CCTDI、W-GCTA、HCTA（[综述](https://plato.stanford.edu/entries/critical-thinking/assessment.html)） | 技能维度与五项态度 |

[`docs/`](docs/AI时代批判性思维打分表.md) 里有一份 16 项自评打分表，逐项对照上面这些测评（另有[交互版](docs/scorecard.html)）。

## 局限

- 只看得到「评测范围」里的本机记录。Claude 的回复会被截断，截图看不到。
- 细则**未经外部效度验证**，适合追踪自己的变化，不适合和别人比较。

## 目录

```
agents/ti-rater.md          评分员与案例撰写（Claude 格式，VS Code 会为 Copilot 自动转换）
skills/think-intensity/
  SKILL.md                  提取 → 选择 → 分批 → 评分 → 复评 → 汇总 → 案例回顾 → 报告
  references/               rubric.md、calibration.md
  scripts/                  纯 Python 3，无依赖
    agents.py               登记有哪些 Agent、记录存在哪里
    detect.py               列出本机检测到的 Agent
    extract_all.py          把选中的 Agent 提取成一份数据
    extract.py              提取 Claude Code 会话
    extract_copilot.py      GitHub Copilot Chat（VS Code）
    extract_copilot_cli.py  GitHub Copilot CLI
    extract_codex.py        Codex
    extract_hermes.py       Hermes Agent
    extract_pi.py           Pi
    extract_antigravity.py  Antigravity
  assets/                   report.html、i18n/
docs/                       自评打分表
```

## 许可

[MIT](LICENSE)
