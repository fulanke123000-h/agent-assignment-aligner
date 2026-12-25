# agent交办对齐使者（agent-assignment-aligner）

> **把「我要什么」变成一份能开工、可验收的交办单。**
> 交给 agent 的活做出来总差一截？你说得出「不对」，说不出「我要什么」。这套东西不替你写话术、不发消息、不催办——它只管你交给 agent 的那句话对齐没有。

[![SkillHub](https://img.shields.io/badge/SkillHub-100%2B%20downloads-2ea44f)](https://skillhub.cn/skills/user_7fe4e887/agent-assignment-aligner)
![version](https://img.shields.io/badge/version-1.15.9-blue)
![license](https://img.shields.io/badge/license-MIT-green)

**核心问题只有一个：你说的和它做的，是不是同一个东西。**

- 🧩 **先判要不要用单子**：终态可判吗／代价可逆吗／一句话能说清吗，任一否就走轻路径，别套模板
- 🚧 **两道硬闸门**：验收终态定不出、交付边界说不清——缺任一，不许派活；要求本身是空的则触发换路阀，先问「这事实际做了吗」
- ❓ **高风险项一次只问一个**：答错会让活干成反面的，问前先复述、给 3 个从原话推的具体候选；不答就写进假设区照常出单
- 🚫 **不产出**任何发给对方的文稿、话术、催办消息；不写正式任务书，不给交办质量打分

---

## 安装

```bash
npx skills add fulanke123000-h/agent-assignment-aligner
```

手动安装：把本仓库的 `技能包/` 整个复制到 `~/.claude/skills/agent-assignment-aligner/`（其他 Agent 换成各自约定的 skills 目录即可）。

---

## 装完怎么用

不用背流程，把你那句交代原话贴过来就行：

| 场景 | 开口就这么说 |
|---|---|
| 派活前拿不准 | 「帮我看看这个需求说得清不清楚：[原话]」 |
| 总做偏 | 「我这么交代够不够：[原话]」 |
| 不知道漏了什么 | 「交办漏了什么：[原话]」 |
| 想省事一句话 | 「你看着办 / 按上次那样 / 写得好一点」 |
| 想把这套视角装进流程 | 「我想装这套空白位视角」 |

产出是一份**交办单**：验收终态／已知缺口／落地有位／假设区／未决区；或走装载档时，给出你自己的空白位高频区＋一句合格追问。

---

## 它和 `agent-error-cheker` 是一对

- **agent-assignment-aligner**：查「我要的东西说清没有」（**事前**）
- [agent-error-cheker](https://github.com/fulanke123000-h/agent-error-checker)：查「它交的东西可不可信」（**事后**）

---

## 包里有什么

仓库的 `技能包/` 就是技能本体：

| 路径 | 内容 |
|---|---|
| `技能包/SKILL.md` | 技能本体：判定流程、两道硬闸门、十六条必跑项、高风险提问规则 |
| `技能包/references/` | 空白位/示例/案例/安装向导/变更记录与触发评测 |
| `技能包/scripts/` | 门禁、自检、反馈观察、钩子安装等脚本（纯 Python 标准库） |
| `技能包/template/` | 空白位交底模板 |

---

## 关于作者与协议

作者：**学马克思的侯学长（有易）**。
首发与发布渠道：[SkillHub · agent交办对齐使者](https://skillhub.cn/skills/user_7fe4e887/agent-assignment-aligner)。

## License

[MIT](LICENSE) © 2026 侯泽宇（学马克思的侯学长 / 有易）

> 商用、二创、二次分发均无需另行授权，保留版权声明即可；也欢迎把改进提回本仓库。

---

## For English readers

**agent-assignment-aligner** turns a vague delegation into an executable, verifiable brief for an AI agent. It decides first whether a brief is needed at all, blocks unclear acceptance criteria or delivery boundaries, asks one high-risk clarifying question at a time, and outputs a structured handoff brief — never message drafts or follow-up nudges. Pure Markdown + stdlib Python, MIT licensed.

```bash
npx skills add fulanke123000-h/agent-assignment-aligner
```
