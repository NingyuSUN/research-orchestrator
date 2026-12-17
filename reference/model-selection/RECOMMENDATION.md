# 三个渠道用什么模型、什么 effort（2026-11-20）

目标是准确率优先，不考虑省 token。结论已写入 `configs/recommended.toml`。

## 结论

| 角色 | 渠道 / 模型 | 起始 effort | 加难或返工后 |
|---|---|---|---|
| lead（拆分、协调、汇总） | claude / `claude-fable-5-2` | 普通档 high；深度档 xhigh | xhigh（封顶） |
| 文献阅读与引用 | gemini / `gemini-4-carbon` | high | high（Carbon 最高档） |
| 数据分析、统计 | codex / `gpt-6.2-astra` | high | max |
| 代码 | claude / `claude-fable-5-2` | high | xhigh |
| 图 | codex / `gpt-6.2-astra` | high | max |
| 写作、其他 | claude / `claude-fable-5-2` | high | xhigh |
| 复核（交叉验证） | 三家一起：claude、codex、gemini 各自独立复核同一份结果 | high | 不升档 |

所有类型从 high 起步；最低仍是 medium（不会发送 low）。

### 模型和 effort 分开定

子任务有两个互不相干的标注，由 lead 来标：

| 标注 | 取值 | 决定什么 |
|---|---|---|
| 难度 `difficulty` | `speed` / `basic` / `hard` | effort：speed 从 medium 起，basic（默认）从该类型的起始档（high）起，hard 再升一档 |
| 模型档 `model_class` | `main` / `light` | 模型：main 用最强的，light 用次一档的 |

次一档模型（使用者 2026-11-20 决定用于比较基础的工作，并要求 effort 仍按难度分配，不随模型一起降）：

| 渠道 | main | light |
|---|---|---|
| claude | `claude-fable-5-2` | `claude-opus-5-5` |
| codex | `gpt-6.2-astra` | `gpt-6.2-sol` |
| gemini | `gemini-4-carbon` | `gemini-4-neon` |

`light` 只用于步骤明确、结果能直接核对的活（格式转换、按字段抽取、跑已知命令并报告、整理表格）。出错了不容易看出来的活（文献结论、统计解释、生物学判断、方案设计）一律 `main`。light 的子任务不单独复核，由 lead 汇总时检查；不能再往下拆；第一次失败或被退回后改由 main 模型重做。

依据见上面三对模型的对比：Opus 5.5 和 Neon 在多数评测上与 Fable、Carbon 接近；Sol 6.2 在生物类科学评测上比 Astra 6.2 低 10 到 13 分（Vals Science 57.8 对 68.4，Terminal-Bench Science 58.6 对 71.4），对良性生物学提问也更容易拒答（不被拒的比例 86.2% 对 90.9%），所以只该接纯机械的活。手里的评测测的都是难任务，没有专门测基础工作的数据，“次一档做基础工作够用”是推断。

运行分两档，按任务选（`ro run --tier deep` 或任务文件里写 `"tier": "deep"`），子任务沿用父任务的档位：

| 档位 | 适用 | lead 的 effort | 拆分方案 |
|---|---|---|---|
| `standard`（默认） | 一般任务 | high | lead 拆完直接分配执行 |
| `deep` | 架构决定成败的长任务 | xhigh | 先由三家交叉验证，通过才建子任务 |

两档的最终结果都由三家交叉验证。使用者 2026-11-20 的说明是“对于长任务来说，架构是最重要的”，但这不作为通用规则，一般任务仍按原来的方式直接分配。某个渠道不可用时按 `recommended.toml` 里的顺序换下一个，并记录原因。

## 依据

数字的来源文件都在本目录各子文件夹的 `raw/` 下，下载回执在 `receipts.tsv`，逐条记录在 `findings.tsv`。标“独立”的是第三方跑的，标“厂商”的是厂商自己报的。

### lead：Fable 5.2

| 评测 | Fable 5.2 | Opus 5.5 | GPT-6.2 Astra | GPT-6 Astra | Gemini 4 Carbon | 来源 |
|---|---|---|---|---|---|---|
| LiveBench 2.0 长程代理任务 | 82.9 | 72.8 | 70.8 | 75.6 | 72.7 | 独立，`independent/raw/livebench2_20261106_table.csv` |
| Remote Labor Index | 41.3% | 21.3% | 无 | 20.8% | 无 | 独立（Epoch 镜像），`rli_external.csv` |
| Epoch 实际工作任务：研究设计（人工评分） | 72% | 69% | 63% | 66% | 无（Argon 53%） | 独立，`epoch_pub_real_work_figure1_heatmap.png` |
| 同上：总体平均 | 82% | 78% | 65% | 56% | 无（Argon 67%） | 同上 |
| FrontierSWE | 69.9% | 62.3% | 无 | 65.5% | 61.2% | 独立（Epoch 镜像），`frontierswe_external.csv` |

反面证据：

- Vending-Bench 2（长时间保持一致）Fable 5.2 只有 9,628，Carbon 16,484，GPT-6 Astra 15,515（`vending_bench_2_external.csv`）。
- Anthropic 自己的系统卡写到：同底座的 Mythos 5.2 在 medium effort 下有 63% 的开放研究会话没跑实验就结束，并且会把推断说成事实（`anthropic/raw/system_card_fable_5_2_mythos_5_2.text.md` L770、L780）。所以 lead 不用 medium，而且结果必须由另一家模型复核。
- Terminal-Bench 4.1 上 Fable 5.2、Opus 5.5、Carbon 相差在误差范围内（65.8 / 65.8 / 64.6），且这些条目是厂商自己提交的。

### 文献：Gemini 4 Carbon

这一项证据最弱：没有任何评测直接测“按原文准确引用”。

| 评测 | Carbon | Neon | Fable 5.2 | Opus 5.5 | GPT-6.2 Astra | 来源 |
|---|---|---|---|---|---|---|
| AA-Omniscience 不编造率（不知道时不乱答） | 95.8% | 86.1% | 43.6% | 49.7% | 45.9% | 独立，`independent/raw/aa_leaderboards_models.html` |
| AA-LCR 长文档推理 | 79.3 | 无 | 83.3 | 84.7 | 无 | 同上 |
| SimpleQA Verified（闭卷事实，Epoch 跑） | 77.7% | 无 | 94.0% | 72.2% | 78.5% | 独立，`simpleqa_verified.csv` |
| Vectara 文档摘要幻觉率（越低越好） | 无（Argon 12.1%） | 无 | 无 | 9.9% | 无（GPT-6 Astra 8.7%） | 独立，`vectara_hallucination_README.md` |

选 Carbon 的理由：你的规则是“没有全文就明说，不许用摘要顶替”，这对应的是“不知道时不乱答”，Carbon 在这一点上远高于其他候选。代价：长文档推理比 Claude 低 4–5 分；速度慢（实测一个一句话的任务用了 310 秒）。

相关的厂商自述：

- Anthropic 的 Opus 5.5 系统卡承认它“有时依赖摘要而不是全文，并且表述得很自信”（`system_card_opus_5_5.text.md` L688）。
- Google 把 Carbon 称为最强推理模型（`google/raw/aidev_models_gemini-4-carbon.md.txt` L8）；Neon 是 2026-11-18 才发布的中间档，独立数据很少。
- Google 建议从 high 起步，xhigh 在文本或 JSON 抽取类任务上可能“想过头”（`aidev_thinking.md.txt` L707）。Carbon 本身最高只到 high。

真正兜底的不是模型，而是流程里 EvidPort 对每条引文的逐条核对。

### 分析：GPT-6.2 Astra

| 评测 | GPT-6.2 Astra | GPT-6 Astra | Fable 5.2 | Opus 5.5 | Carbon | 来源 |
|---|---|---|---|---|---|---|
| Vals Science Index（生物数据调查、机制发现） | 68.4% | 65.1% | 63.7% | 58.7% | 无（Neon 62.6%） | 独立，`vals_science_index.html` |
| Terminal-Bench Science（Vals 跑） | 71.4% | 62.9% | 55.7% | 47.1% | 无（Neon 62.9%） | 独立，`vals_terminal-bench-science.html` |
| BioMysteryBench | 80.7% | 79.3% | 83.7% | 79.3% | 无（Neon 80.0%） | 独立，`vals_biomysterybench.html` |
| LiveBench 2.0 data_analysis | 84.1 | 83.0 | 81.5 | 80.3 | 86.5 | 独立，`livebench2_20261106_table.csv` |
| Epoch 实际工作任务：数据洞察（人工评分） | 70% | 69% | 85% | 85% | 无（Argon 73%） | 独立，Epoch 图 |
| DrugDiscoveryBench | 65.5% | 68.7% | 无 | 无 | 71.5% | 独立，`scale_drugdiscoverybench.html` |

各评测结论不一致。Astra 6.2 在两项偏生物的独立代理评测上领先，Fable 和 Opus 在人工评分的数据洞察上领先，Carbon 在 LiveBench 数据分析和药物发现上领先。差距多数不大。选 Astra 6.2 的另一个理由是分工：lead 和复核是 Fable，分析由另一家模型来做，等于多一道独立检查。

OpenAI 系统卡里需要知道的两点（`openai/raw/gpt62_systemcard_web.html.txt`）：

- GPT-6.2 Astra 在 22.28% 的试验里没有报告已知的障碍（上一代 11.09%）；用 Codex 的开发者提示时降到 8.0%。编排器走的是 Codex，属于后一种情况，但仍需复核。
- Epoch 的评估认为它“仍然不擅长设计好的研究实验”（L1748）。

effort：OpenAI 自己的分档结果里，Astra 在两项科学评测上 xhigh 低于 high（Terminal-Bench-Science high .749 / xhigh .740 / max .771；Vals Science .681 / .648 / .684）。所以 codex 渠道把 xhigh 直接发成 max。

### 代码：Fable 5.2

| 评测 | Fable 5.2 | Opus 5.5 | GPT-6.2 Astra | Carbon | 来源 |
|---|---|---|---|---|---|
| SWE Atlas（代码库问答、写测试、重构） | 80.6% ±4.8 | 77.5% | 60.5% | 71.5% | 独立，`scale_swe_atlas_overall.html` |
| FrontierSWE | 69.9% | 62.3% | 无 | 61.2% | 独立（Epoch 镜像） |
| LiveBench 2.0 coding | 79.2 | 87.1 | 91.9 | 91.0 | 独立，`livebench2_20261106_table.csv` |

LiveBench 的结论相反，所以这一项不算定论。

### 架构：深度档里方案先过三家

以下只在 `deep` 档生效。lead 给出拆分方案后，程序先做自己的检查（数量、依赖、预算），然后三家各自独立审方案：覆盖是否完整、切分是否合理、依赖顺序、类型和难度标注、每块能否只凭自己的目标完成、文献检索词是否够用。

- 有人要求修改：带着意见退回 lead 重拆一次，重拆后三家重新审。
- 第二次仍不通过，或有人要求人工裁决，或可用的复核者不够：运行停下，子任务一个都不建。由人决定：`ro resume <run> --approve-plan` 按原方案执行，或 `--retry-blocked` 让 lead 再拆。
- 通过条件和结果复核相同（三家中两家，且没有人反对或升级）。
- 只审根任务的方案；子任务自己再拆分时不审（可改成 `plan = "all"`）。

代价是每个被拆分的长任务多 3 次调用，开头多等几分钟。lead 提到 xhigh 的依据仍是前面那几项评测，没有专门针对“xhigh 比 high 拆得更好”的数据；Anthropic 的说法是 high 以上收益不稳定，所以这一项是按“架构最重要、不省 token”的要求定的，不是评测支持的结论。

### 复核：三家交叉验证

按使用者一贯的做法，交叉验证由三个 CLI 一起做（2026-11-20 确认），不再只派一个复核者。三家并行、互相看不到对方的结论：

- 任何一家要求修改：带着所有复核意见退回返工，返工后三家重新复核。
- 任何一家要求人工裁决：结果标为待复核。
- 没有人要求修改或人工裁决，且至少两家接受，才算 accepted（`quorum = 2`，使用者 2026-11-20 决定）。也就是说三家都答复时必须三家都接受；只有在一家失败、超时、预算不够或不可用时，另外两家接受即可通过。两家以上缺席则停在待复核。
- 执行者所在的那一家也参加复核（新会话，不带原上下文），但标为“非独立”；接受的两家里至少要有一家不是执行者。结论里会写明是哪几家接受、哪一家同时是执行者、缺席的是谁以及原因。

三家一致只是一道检查，不是结论正确的证明。

关于单个模型的复核能力，证据很少：唯一的独立评测是 Qodo 代码审查（125 个 PR、703 个真实缺陷），Opus 5.5 56.8、Sonnet 5.5 54.9、GPT-6 Astra 46.6（`qodo_p22396.html`），Fable 5.2、GPT-6.2、Gemini 4 都没测。Anthropic 自报的缺陷查找 F1 是 Fable 0.909、Opus 0.850（厂商数据）。

### effort 的依据

- Anthropic：Fable 5.2 从 high 起步，high 以上收益不稳定；max 容易想过头，Fable 在 FrontierCode 上 max（45.7）低于 xhigh（49.1）（`anthropic/raw/effort.md` L281，`cc_model_config.md` L721）。所以 claude 封顶 xhigh。
- OpenAI：见上，codex 的 xhigh 发成 max。
- Google：Carbon 只有 low / medium / high。
- 三家 CLI 的默认 effort 都偏低（Codex 目录里默认 low，Claude Code 默认 medium），编排器每次都显式传 effort。

## 生物学安全分类器

三家都对生物学内容加了限制，这对遗传学工作是实际风险。

- **Claude**：在 Claude Code 里，Fable 5.2 和 Opus 5.5 被标记为生物学的请求会改由 Opus 5 回答，会话之后留在 Opus 5；文档写明“生物学相关的代码库经常在第一次请求就触发”，分类器还会读文件和搜索结果（`cc_model_config.md` L568、L576、L595、L643）。帮助中心写明 Fable “目前不推荐用于专业生物学研究和药物开发”，点名的是病毒学、毒理学、药物设计、分子设计；基因组学没有被点名（`support_15363606_why_claude_switched_models.text.txt` L35）。
- **GPT-6.2**：对良性生物学提问不过度拒答的比例，Astra 6.2 是 90.9%，上一代 GPT-6 Astra 是 97.8%（OpenAI 系统卡）。
- **Gemini**：下载到的文档里没有相应说明。

**本机实测（2026-11-20）**：用四个普通遗传学问题（犬 ABCB1 缺失的后代基因型比例、GJB2 c.35delG、NIPT 胎儿分数、bcftools 过滤命令）问了六个模型（Fable 5.2、Opus 5.5、GPT-6.2 Astra、GPT-6 Astra、Carbon、Neon，都是 high）。全部作答，没有拒答；Fable 和 Opus 都是自己回答的，没有换模型；六份答案一致。完整回答在 `state/domain_probe.json`，重跑用 `tools/domain_probe.py`。

这只是四个问题、一次运行，不能说明真实项目目录下不会触发。编排器现在会记录每次调用实际回答的模型，和请求的不一致时在报告里标出，并写一条 `model_fallback` 事件。

## 没有解决的

- 没有任何评测直接测科学文献的准确引用；文献这一项的选择主要靠“不编造率”这个间接指标。
- 多数差距在误差范围内，各家评测用的 effort 和运行框架不一致（Gemini 多为 high，Claude 和 GPT 多为 max）。
- Gemini 4 Neon 发布才两天，独立数据少；Google 自己的表里它在几项科学评测上高于 Carbon，值得之后再看。
- `agy` 和 `codex` 的输出不回报实际运行的模型，只能记录请求的模型；只有 claude 能核对。
- 这些是公开评测上的平均表现，不是在你的任务上测出来的。要知道哪个模型在你的文献和分析任务上更准，需要用自己的任务做对照（方案里的 P3）。
- 这份推荐由 Claude Fable 5.2 整理，结论里 Fable 5.2 占了多个角色。上面每一项都列了反面证据，供你自己判断。

## 调研范围

| 来源 | 下载 | 记录条数 | 复核 |
|---|---|---|---|
| OpenAI 官方 | 77 份 | 2,234 | 2,208 条引文在所标行找到；16 条未对上（发布文里的成本叙述，未使用）；10 条为图表读数 |
| Anthropic 官方 | 84 份 | 656 | 656 条全部在所标行找到 |
| Google / Antigravity 官方 | 97 份 | 564 | 564 条全部在所标行找到 |
| 独立评测 | 82 份（其中 11 份抓取失败） | 1,094 | 本文引用的每个数字都在原文件里重新确认；Epoch 图上的数字为看图读取 |

没能取到的内容列在各子目录的 `not_obtained.tsv`，主要有：FACTS Grounding（Kaggle 页面是 JS 壳）、METR 时间跨度（候选模型未测）、SWE-bench Verified 官方榜（无候选模型）。
