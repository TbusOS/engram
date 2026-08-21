# KB 写侧改造:从「人写章节」到「LLM 编译 + 人确认」

> **For agentic workers:** REQUIRED SUB-SKILL: 用 `superpowers:subagent-driven-development` 或
> `superpowers:executing-plans` 逐任务执行。每个 step 用 checkbox(`- [ ]`)跟踪。
> 本 plan 的任务已登记进 `TASKS.md` 的 **M6**(T-220 ~ T-227)。

**Goal:** 把 Knowledge Base 资产的写侧模型从「人写正文、工具做机械摘要」改成
**「LLM 编译正文、人做确认与校对、机械摘要作兜底」**,并补上与之配套的
consent gate、audit 回路、Obsidian 互通,以及 KB 资产进索引这条被堵死的路。

**Non-goal:** 不改 KB 的目录格式(`SPEC.md §6.1` 的 `kb/<topic>/README.md + NN-slug.md +
assets/` 保持不变)。格式是对的,缺的是写它的人手。

---

## 1. 为什么要改

### 1.1 现状:KB 的写侧是空的

三条实证,全部可复现:

| # | 事实 | 证据 |
|---|---|---|
| 1 | SPEC 把正文写作明确划给人 | `SPEC.md:1267` — *"**Authorship model:** Humans write the primary material (chapters)."* |
| 2 | 编译器是纯机械摘要,不调模型 | `cli/engram/kb/compiler.py:3` — *"The default compile is **rule-based and fully offline** (`model: local/none`)"*;`:217` 写死 `model="local/none"` |
| 3 | 原计划本来是要调模型的,交付时降级了 | `TASKS.md` T-91 计划栏:*"Calls LLM provider (configurable); writes digest"*;交付注记:*"rule-based offline digest"* |

于是 KB 目前的完整写侧流程是:**人打开编辑器,自己把每一章敲出来。**

### 1.2 这为什么不成立

KB 按定义装的是「多章领域参考」(`SPEC.md:1265`)。这类材料的真实来源,
通常是已经散落在别处的东西 —— 长篇工作流文档、几十上百条零散笔记、
往来邮件、供应商资料、历史调试记录。

**把它们整理成连贯章节,恰好是 LLM 最擅长而人最不愿做的工作。**
要求人手写,实际结果不是「写得慢」,而是**根本不会有人写** ——
KB 目录会长期空着,而知识继续散在原处。

这不是假设。同一个人在本项目之前做过一版纯 LLM 写侧的实现
([TbusOS/llm-wiki](https://github.com/TbusOS/llm-wiki)),它的 `ingest` 操作定义是
「LLM 读源文件 → 写摘要页 → 更新概念/实体页 → 更新索引 → 记日志,
一份资料触动 5-15 个页面」。那套跑下来产出过 48 页、25000 词的真实知识库。
**写侧交给 LLM 是被验证过可行的;交给人是没被验证过的。**

### 1.3 engram 内部已经有现成的模式

关键论据:**Memory 层早就是 LLM 写的了**,而且配套齐全。

| 组件 | 任务号 | 做了什么 |
|---|---|---|
| Tier 2 语义蒸馏器 | T-208(done) | `build_distill_prompt` / `distill_sessions`,Provider 沿用 T-204 抽象。失败链:provider 异常 → empty → **mechanical fallback**;fallback 只引用真实 file path,**永不幻觉** |
| consent gate | T-209(done) | `engram distill review / promote / reject`。LLM 产出落在 `.memory/distilled/<name>.proposed.md`,人 `promote` 才成为正式资产,`reject` 归档保留 6 个月 |

**所以本计划不发明任何新机制,只是把 Memory 层已经跑通的三件事复制到 KB 层:**
LLM 生成 → 人确认 → 机械兜底。

### 1.4 顺带修正一个认知

现有的 rule-based 编译**不是要删掉的临时方案**,它正是 LLM 模式的兜底层。
T-208 已经把这个原则写死了。本计划保留它,只是在它上面加一层。

---

## 2. 设计决策

### 2.1 写侧交给 LLM,人退到确认位

```
原始材料 ──LLM 编译──► 章节草稿 ──人确认──► 正式章节 ──机械摘要──► _compiled.md
  raw/                  .proposed        chapters              digest
                            ▲                                     │
                            └────── 人划词提意见(audit)◄──────────┘
```

人的位置从「作者」变成「审校」。**人不写正文,人负责纠错。**
这跟 `SPEC.md:1267` 现在的表述冲突,§6.0 需要改写(见 T-227 的 SPEC 变更清单)。

### 2.2 写侧调模型,读侧不调 —— 两者不矛盾

这一点容易看拧,先锁死:

```
写侧(一次性,花模型成本)          读侧(每次查询,零模型成本)
raw ──LLM 编译──► KB 章节 ──确定性检索──► 喂给 LLM 回答
```

成本前移到编译期,查询期就不必再花。这正是本项目一直参照的
Karpathy LLM Wiki 的原初主张(不用 RAG 每次重新检索拼接),
也和 Zero-Mem(arXiv:2607.29377)「记忆操作全程不调 LLM、只在最终回答调一次」
的结论一致 —— **Zero-Mem 反对的是每次检索都调模型,不是反对编译时调。**

### 2.3 保真优先于压缩

Zero-Mem 的一条论据值得吸收:摘要会「through intermediate representations
丢失原始证据」。落到本计划:

- 原始材料**必须保留**在 `raw/`,章节里的每个结论要能回溯到原文
- LLM 编译产出**必须标注来源**(章节 frontmatter 的 `sources:` 字段,`SPEC.md §6.3` 已有)
- 拿不出来源的断言,**必须显式标注为推断**,不得当作事实陈述

这条是硬要求,写进 Prompt Pack(T-221),并由 validator 抽查(T-224)。

---

## 3. 阻塞项:KB 资产现在根本进不了索引

**必须最先修,否则后面全部任务的产出都是不可见的。**

### 复现

```bash
engram --dir <project> init --adopt
# adopted: registered 0, skipped 2
#   warning: kb/<topic>/README.md: invalid type 'kb';
#            expected one of ['user','feedback','project','reference','workflow_ptr','agent']
```

后果:`engram status` 永远显示 `Assets: 0`,`engram doctor` 永远报 `DOC-GRAPH-001`,
Relevance Gate 看不到任何 KB 文章。

### 根因(不是笔误,是设计层疏漏)

| 位置 | 内容 |
|---|---|
| `cli/engram/core/frontmatter.py:40` | `class MemoryType(str, Enum)`,类 docstring 写着 *"The six Memory subtypes"* —— 六个值,不含 `kb` |
| `cli/engram/kb/format.py:116` | KB 强制 `type == "kb"`,不满足就抛 `KbFormatError` |

**adopt 路径拿 Memory 的子类型枚举去校验所有资产。但 KB 不是 Memory 的子类型 ——
它是与 Memory / Workflow 并列的第三个资产类别**(`SPEC.md:181` 的三类资产表)。
两个模块各自的假设从未对过账。

### 附带问题

`engram doctor` 给出的修复命令本身是错的:

```
→ run: engram init --dir <path> --adopt        # 报 Error: No such option '--dir'
  正确:  engram --dir <path> init --adopt       # --dir 是全局选项,须在子命令前
```

---

## 4. 任务分解

任务详情见 `TASKS.md` M6 段的 T-220 ~ T-227。依赖顺序:

```
T-220 (adopt 认 kb)  ←── 阻塞全部
   │
   ├─► T-221 (Prompt Pack) ─┬─► T-222 (kb ingest) ─► T-224 (consent gate)
   │                        └─► T-223 (compile 接 Provider)
   │
   ├─► T-225 (audit 回路)   ← 依赖 T-224 的 proposed/promote 机制
   │
   ├─► T-226 (Obsidian 互通) ← 独立,可并行
   │
   └─► T-227 (SPEC §6 改写) ← 收尾,把前面的既成事实写回规范
```

`T-228`(实体图检索)依赖本计划全部完成后的真实数据,单独立项,不在本 plan 范围。

---

## 5. 验收:整条链要能一次跑通

全部任务完成后,下面这条链必须无人工编辑正文即可走通:

```bash
# 1. 放进原始材料
cp <some-long-document> <project>/raw/

# 2. LLM 编译成章节草稿
engram kb ingest raw/<some-long-document> --topic <topic>
#    → kb/<topic>/NN-*.proposed.md + README.md chapters 列表更新

# 3. 人确认
engram kb review <topic>            # 看 diff
engram kb promote <topic>           # 草稿转正式

# 4. 生成摘要(优先模型,失败退回机械)
engram kb compile <topic> --model <provider>

# 5. 进索引 —— 本计划开工前这一步是坏的
engram --dir <project> init --adopt
engram status                       # Assets 必须 > 0,不再是 0
engram doctor                       # 不再报 DOC-GRAPH-001

# 6. Obsidian 打开该目录,章节间链接可跳转,@memory 引用可跳转
```

**判定标准:第 5 步的 `Assets` 大于 0,且第 6 步在 Obsidian 里链接可点。**
任一不满足,本计划未完成。

---

## 6. 风险与边界

| 风险 | 应对 |
|---|---|
| LLM 编译产生幻觉,写进 KB 被当权威 | ① 强制 `sources:` 溯源(§2.3)② consent gate 拦一道 ③ mechanical fallback 永不幻觉(照 T-208) |
| 模型 provider 不可用导致流程断掉 | 保留 rule-based 通路作兜底,`--model` 缺省时行为与现在完全一致 |
| 改 §6.0 Authorship model 影响既有 KB 文章 | 格式不变,只改写侧描述;现有文章零改动 |
| consent gate 形同虚设(人闭眼 promote) | `kb review` 默认输出 diff 而非只报数量;`--yes` 需显式传 |

**明确不做:** 不改 KB 目录格式;不引入向量库或 embedding 依赖;
不让任何命令自动 mutate 已确认的正式章节(违反项目「只建议不自动 mutate」的原则)。

---

## 7. 附带发现(与本计划无依赖,顺手可修)

| 发现 | 位置 | 说明 |
|---|---|---|
| 悬空章节引用 | `SPEC.md:413` | 该行引用 `SPEC §1.2 six-month retention floor`,但 SPEC 中不存在 §1.2 章节。六个月保留下限的实际表述在 `SPEC.md:27`(总述)、`:114`(archive 保留策略正文)、`:257`(目录树注释)。`TASKS.md` 的 T-209 描述沿用了同一个错误引用 |
| `doctor` 修复提示不可执行 | `engram doctor` 输出 | 见 T-220 附带项 |
