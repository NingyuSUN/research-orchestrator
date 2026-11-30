# research-orchestrator 项目索引

## 当前状态（2026-11-20 14:30 JST 核验；已定版 v1.0.0，见下一节）

- **目标：** 把 2026-11-19 面试用的两张图（递归委派＋证据检查；共享项目记忆）做成有程序约束的命令行编排器。方案来源：原始工程设计稿 v1.3；任务分配部分参考 https://tuva.ai/rao 展示的做法。
- **阶段：** v1.0.0 已定版（2026-11-20）。P0、P1 完成；P2 部分完成；模型与 effort 已按公开证据选定；真实任务上的调试和 P3 对照评测留到 v1 之后。
- **位置：** `<project_root>`，分支 main；远端 https://github.com/NingyuSUN/research-orchestrator （private，2026-11-20 起）。

## v1 之后的使用记录

### 2026-11-30 P3 多梯队评测并入本仓库 `benchmarks/p3_multitier/`（零新仓库整合，分支 `feat/consolidate-p3-bench`，本地核验，未提交）

- **入口：** 技术报告 [`benchmarks/p3_multitier/REPORT.md`](benchmarks/p3_multitier/REPORT.md)，说明与复现命令见 [`benchmarks/p3_multitier/README.md`](benchmarks/p3_multitier/README.md)。P3 评测不再另建独立仓库，本仓库是它唯一的公开位置。
- **并入内容：** 汇总数据 `data/p3_multitier_summary.json`、4 张图（各有 SVG 与 300 dpi PNG）、`scripts/generate_figures.py`、`scripts/render_report.py`、`REPORT.md`、`README.md`、`tests/test_benchmark_integrity.py`。数据、报告和 8 个图文件与来源逐字节一致；在本仓库重新生成图后 SHA-256 不变。新增 `requirements.txt`（`matplotlib`、`numpy`、`pillow`），编排器本身仍无第三方依赖。
- **路径调整：** 两个脚本的数据、图、报告路径都从脚本文件自身定位，与当前目录无关。`render_report.py` 按 `__package__` 选择相对或同目录导入，因此 `python -m scripts.render_report`（评测目录内）、`python benchmarks/p3_multitier/scripts/render_report.py` 与 `python -m benchmarks.p3_multitier.scripts.render_report`（仓库根）都能运行。测试从自身位置把 `scripts/` 加入 `sys.path`，在仓库根、评测目录或其他目录下结果相同。测试里原有的私有标识符清单已删除，改为读取 `tools/check_public_hygiene.py` 的 `RULES`，私有名称只保留在这一处。
- **关键结论（以报告为准）：** 10 个模型、三家厂商、固定 `effort = high`，共 `1,301` 份评测回执（多梯队新增 `931` 次隔离调用 + 基线 `370` 份）。① Stage-4 是 `$0` 公证闸：单独拦下 `10/24` 缺陷、误拦 `0/24`，中位 `1.59s`，模型花费 `$0.00`。② 复核席位非对称：配 Stage-4 后轻量模型 `flash38` 达 `24/24` 召回、`1/24` 误拦、`J = +0.958`，旗舰 `fable` 为 `J = +0.708`。③ `2/3` 多数决在四个带闸面板都保持 `24/24` 召回，误拦分别从 `10/11/14/13` 降到 `8/7/7/5`（共 24），Budget 面板 `J = +0.792`。④ 被误拦后交回返工的干净项有 `30%–50%` 被改错；`2/3` 多数决把单票异议记为 dissent 而不触发返工，消除了这条退化路径。多数票拦截后的返工没有单独测量。
- **文档与 CI：** 根 `README.md` 新增「Measured: the P3 multi-tier verification benchmark」一节并嵌入图 2；`docs/ROUTING_AND_QUORUM.md` 的 P3 证据一节改为直接链接本仓库报告，并嵌入图 1、图 2 与「策略—依据」对照表，原先指向独立仓库的链接已删除；`.github/workflows/ci.yml` 安装评测依赖，分别运行 `tests` 与 `benchmarks/p3_multitier/tests`，`ruff` 范围加入评测的脚本与测试。
- **本地核验（Python 3.12）：** `PYTHONPATH=src pytest tests benchmarks/p3_multitier/tests -q` 为 `185 passed, 5 skipped`（其中评测 `9` 项）；`python benchmarks/p3_multitier/scripts/generate_figures.py` 输出 4 张图；`python tools/check_public_hygiene.py` 通过（`125` 个文件）；`ruff check src tests benchmarks/p3_multitier/scripts benchmarks/p3_multitier/tests` 通过。在 `benchmarks/p3_multitier/` 目录内运行 `python -m pytest -q` 同样 `9 passed`。
- **说明：** 汇总数据各表列出的匹配调用合计 `1,157` 次（`480` 盲审 + `504` 写作、自审与修复 + `173` 成对返工），另有 `48` 次 Stage-4 检查；`1,301` 是下方「P3 多梯队扩展对照评测」记录的物理回执口径，两者统计范围不同。来源目录的 `LICENSE`（MIT）与 `CITATION.cff` 未并入，本仓库目前没有根 `LICENSE`，许可方式待定。

### 2026-11-30 基于 P3 多梯队四条硬规律的非对称路由与三档门禁固化（`standard` / `deep` / `budget`）

- **代码与配置固化：** 新增渠道级 `channels.<name>.review_model` 与档位级 `tiers.<name>.review_models` 校验与路由支持（`config.py`、`routing.py`、`cli.py`），将作者/总控（`manage`/`code`/`analysis`/`literature`）与盲审复核席位解耦。
- **四条实证规律落盘（`configs/recommended.toml` 与 Antigravity `research-workflow` 插件同步）：**
  1. **前置 Stage-4 零成本铁闸（`auto_from_claims = true`）：** `EvidPort` + `BioAI Evidence Validator`（`1.59s`、`0%` 误拦）在任何 LLM 复核投票前强制执行，兜底轻量复核者的溯源盲区（`flash38`/`haiku55` `22/24 -> 24/24`）并为写作提供 `2x–4x` 零复核成本修复增益。
  2. **作者用旗舰带工具模型、复核用高特异度轻量模型：** 作者保持 `Claude Fable 5.2`、`GPT-6.2 Astra`、`Gemini 4 Carbon`，按任务与渠道能力分配；复核席位默认切至 `claude-opus-5-5`（`24/24` 召回、`20.8%` 误拦、`J = +0.792`、`20.4s`，观测到的 Claude 成本为 $3.18，Fable 为 $11.46）与 `gemini-3.8-flash`（配 `Stage-4` 达 `24/24` 召回、`4.2%` 误拦、`J = +0.958`、`93.9s`），Codex 复核保留 `gpt-6.2-astra`（因 `Sol 6.2` `45.8%`、`Terra 6.1` `50.0%` 误拦偏高）。
  3. **三档校准策略（`standard` / `deep` / `budget`）：**
     - `standard`（默认日常档）：`Stage-4 + 1x` 跨厂商非对称复核（`panel = "single"`，按可用性与作者回避顺序优先选 `Opus 5.5` 或 `Flash 3.8`，再回退 `Astra 6.2`）。
     - `deep`（`--tier deep` 高风险/发版档）：Lead 用 `Fable 5.2`（`xhigh`）做拆分预审，复核采用 `Stage-4 + 2/3` 多数决（`Opus 5.5 + Flash 3.8 + Astra 6.2`，P3 汇总未单列该组合）。
     - `budget`（`--tier budget` 高吞吐批量省额度档）：`Stage-4 + 2/3` 多数决（`Haiku 5.5 + Terra 6.1 + Flash 3.8`，实测同样 `24/24` 召回、`20.8%` 误拦、`J = +0.792`，观测到的 Claude 成本为 $0.12，其他渠道未报告成本）。
  4. **禁用三厂商全票否决（`max_dissent = 0`）：** 三家面板一律启用 `majority_quorum = true`（`2/3` 接受且无 `escalate` 即记为 `accepted_with_dissent`，保留少数派意见而不触发 `30%–50%` 由对改错返工退化）。

### 2026-11-30 P3 多梯队扩展对照评测（10 模型 × 4 梯队，N = 48 盲审 + N = 24 写作与修复，1,301 份物理回执）

- **评测设计（只读封存基准 `SEAL_SHA256 = efd49ebc...` 零字节改动，同级仓 `P3 扩展评测` 提交 `4f1ca79`）：** 固定 `effort = high`，将 `P3` 盲审（`N = 48`）与端到端写作修复（`N = 24`）扩展至 Tier-2（`claude-opus-5-5`、`gpt-6.2-sol`、`gemini-4-neon-high`）、Tier-3（`claude-sonnet-5-5`、`gpt-6.1-terra`、`gemini-3.8-flash-high`）与 Tier-4 底线锚点（`claude-haiku-5-5`），新增 `931` 次 `bwrap` 隔离调用（`336` 盲审 + `456` 写作/自审/修复 + `139` 成对返工），合计 `1,301` 份物理回执，`pytest` `12/12` 通过。
- **Stage-4 确定性门禁对中低梯队盲审与写作的零成本兜底增益：** 单独盲审时 `flash38` 与 `haiku55` 均漏检 `2` 例文献溯源缺陷（`22/24 = 91.7%`）；前置 `$0` `Stage-4`（`1.59s`，`0%` 误拦）将两者召回率均补齐至 **`24/24`（`100.0%`，`+2 TP`）**，其中 **`Stage-4 + flash38`** 达 **`FP = 1/24`（`4.2%`）、`Youden's J = +0.958`（`BA = 97.9%`，对比 Tier-1 `Arm 4` 精确 McNemar `p = 0.0312`）**，**`Stage-4 + opus55`**（`20.4s`，`$3.18`）与 **`Stage-4 + haiku55`**（`17.1s`，**`$0.12`**，成本仅为 `fable` 的 `1/95`）均达 **`24/24` 召回、`5/24`（`20.8%`）误拦、`J = +0.792`**；`Stage-4 + neon4`（`87.8s`）以 `3.5x` 速度优势追平 `carbon`（`307.4s`，`J = +0.708`）。写作端仅靠 `$0` `Stage-4` 反馈修复（Pass 2A）即将 `neon4` 从 `1/24` 提升至 `4/24`（`4x`）、`flash38` 从 `2/24` 提升至 `4/24`（`2x`）。
- **跨梯队多厂商面板法定人数与返工退化规律：** 全票一致（`max_dissent=0`）误拦率随梯队下探单调恶化（Tier-1 `41.7%` -> Tier-2 `45.8%` -> Tier-3 `58.3%`），而 **`Stage-4 + 2/3 法定人数（`max_dissent=1`）`** 在全部四个面板均保持 `24/24`（`100%`）召回，并将 `J` 分别提升 `+0.083`（Tier-1 `+0.667`）、`+0.167`（Tier-2 `+0.708`）、`+0.292`（Tier-3 `+0.708`）与 **`+0.333`（Budget 面板 `haiku55+terra61+flash38` 达 `FP = 5/24`、`J = +0.792`）**；成对返工显示把误拦意见交回作者在所有梯队均诱发 **`30%–50%` 由对改错退化**（`astra` `40.0%`、`sol62` `36.4%–40.0%`、`terra61` `30.0%–50.0%`）。

### 2026-11-27 四仓库闭环契约（EvidPort + Validator + Orchestrator + PKN）与 P3 对照评测（本地 main 核验）

- **闭环改动（分支 `feat/four-repo-closed-loop` 快进合并至本地 `main`）：** `EvidPort.inspect_citation()` 改为按引文句对绑定的逐条复核状态判定，阻断同块已审句污染未审句；`run_gate()` 与 `Engine` 在盲审面板结束后及存储水位未知时强制 `refresh=True` 二次复查撤销状态；`Validator.validate()` 严格校验 `overall_status` 与 `findings` 字段并按路径摘要隔离并发验证报告名；`claims_to_validator_record()` 将 `profile`、`summary` 与引文一并纳入确定性 `record_id` 哈希并以随机后缀防覆盖；`record_run()` 保证重放幂等与 EvidPort `MemoryLedger` 导入闭环；`AntigravityCliAdapter` 适配 `agy 1.5.18` 只读 `plan` 模式；SQLite 新增 `call_outcome` 与 `review_finding` 遥测表；`ro panel` / `ro gate` 支持 `--rework-rounds` 异议法定人数；四仓共享字节一致的 `tests/fixtures/golden_contract_vectors_v1.json`（SHA-256 `c177b91e...0721d2a`）。
- **本地核验与 Stage-5 盲审：** Python 3.12 `pytest` 与 Python 3.14 `unittest`（`-W error::ResourceWarning`）均 `180/180` 通过；三厂商盲审面板在 `rework_rounds=1` 下以 `2/3`（Claude + Gemini 接受，Codex 异议归档）达成 `accepted_with_dissent`。
- **P3 预注册对照评测（`N = 48` 盲审任务，`370` 份物理回执）与 `recommended.toml` 策略更新：** Stage-4 确定性门禁 `0/24`（`0.0%`）误拦、中位耗时 `1.59s`；`Stage-4 + 1x Fable 5.2` 与 `Stage-4 + 1x Carbon` 均达 `24/24`（`100.0%`）缺陷召回与 `7/24`（`29.2%`）误拦（Youden `J = +0.708`，优于 `3x Astra` 同源复核 `41.7%` 误拦，`φ = 0.936–1.000`，以及全票三厂商复核 `41.7%` 误拦与 `4/10` 被迫返工退化）；`2/3` 多数决法定人数（Arm 6b，`J = +0.667`）消除单模型 `S` 层误拦。据此已将 `configs/recommended.toml` 默认日常策略（`standard` 档）更新为 `Stage-4 (auto_from_claims = true) + 单异构复核者 (panel = "single")`，`deep` 档保留 `2/3` 多数决三厂商盲审面板（`panel = "all"`, `majority_quorum = true`）。

### 2026-11-24 lead 改回 Fable 5.2（xhigh），由它裁决记忆 Network v1 的遗留意见（11:40 JST 核验）

- **用户决定：** “现在换成 fable 5.2 extra 来做决定”。`configs/recommended.toml`：claude 渠道主模型改回 `claude-fable-5-2`；`manage` 规则改为 claude 优先、起始 effort `xhigh`（该渠道上限）。代码类任务仍由 codex 优先，因为只有它的执行者能跑测试。
- **任务：** `examples/memory_network_v1_finish_task.json`（manage、可写、basic、standard 档）。运行 `r20261124T003744-44fa`，15 次调用，报告费用 32.26 美元（9 次调用未报告费用）。
- **lead 的裁决：** 6 条遗留意见中修 4 条（交错导出、FIFO 挂起、符号链接根下的证据路径、`state_dir` 非字符串时 hook 崩溃），2 条记为已知问题（含 `::` 的 ID 直查、孤立代理字符的 lint 诊断）；另自查出并修了 1 条（非 UTF-8 文件名中断整轮扫描）。修复派给 Astra（3 个修复任务、2 个只运行的核验任务），新增 7 项测试。
- **复核：** 第一轮 Carbon、Fable 接受，Astra 指出交错导出的第一次修法仍有反例；lead 改为“同一状态库的导出互斥”后重修。第二轮 Carbon（自己重跑了测试）、Fable 接受，Astra 要求修改，理由是最后改文档后没有重跑测试。形式状态仍为 rejected。
- **我复核的事实：** 在克隆最终工作树上重跑全部测试：PC 的 WSL 和 另一台 Linux 主机 的 `/tmp` 临时副本（用后删除）结果相同，引擎加 v1 共 53 项（默认跳过 1 项，指定安装夹具后零跳过）、查重 21 项、冒烟检查 PASS、Node 13 组通过；提交后在 另一台 Linux 主机 又跑一遍，结果相同。生产代码改动共约 45 行，我逐处读过。克隆已本地提交 `ea3c671`（分支 v1，8 个文件），未推送。
- **终审后我做的决定：** 复核者留下的次要意见全部记为已知问题，不再改代码（写入克隆 `V1_CHANGES.md` 的 “After the final review (2026-11-24)” 和 “Known issues”）；其中 Node 守卫 `guard/pretool.mjs` 读到非字符串 `state_dir` 会崩溃一条，列为部署后第一个待修。
- **未做：** 未部署。PC 线上目录未切换，另一台 Linux 主机 未安装，hook 未改；打包后解包的验收没有重做；导出互斥用的目录 `flock` 没有在真实状态目录上跑过。这些都需用户批准后进行。
- **编排器自身：** 修了一条靠固定 0.15 秒等待判断并发的测试（机器忙时偶发失败，与逻辑无关），改为等三个任务都在运行才放行。单元测试 124 项通过。
- **观察：** 这次卡住形式通过的仍是 Astra，但两次意见都成立（一次是真实反例，一次是流程上的漏洞：lead 不能运行命令，改完文档后无法自己重跑测试）。可考虑让编排器在 lead 汇总之后自动安排一次只运行的核验。留待调试。

### 2026-11-20 修复：Gemini 渠道不能运行命令（分支 `fix/gemini-commands`）

- **用户决定：** 给 Gemini 开放命令权限（即 v1 待定事项第 4 条里的这一项），要求修复。
- **原因：** 不是 `agy` 无交互模式本身的限制。适配器固定传 `--mode plan`（只读）或 `--mode accept-edits`（可写），这两种模式下每条命令都要审批，无交互时只能被拒。此前“Gemini 在无交互模式下不能跑任何命令”的说法有误。
- **实测（agy 1.5.13，WSL，空目录）：** `plan` 和 `accept-edits` 下命令都被拒（`denied_actions: command/Bash`）；默认模式加 `--sandbox` 下命令执行（读到随机 UUID，与写入文件一致），编辑工具也能在工作目录写文件；在工作目录外写文件被沙箱挡住。`--mode auto` 对本账户不可用，会退回默认模式。
- **改动：** 适配器默认不传 `--mode`，一律 `--sandbox`；提示开头说明沙箱限制，只读任务写明不得改文件；新配置项 `channels.gemini.run_commands`（默认 true，false 时恢复 plan／accept-edits 的旧行为）；记录里增加 `commands_allowed`、`read_only_enforced`。
- **限制：** 只读任务的“只读”只靠提示约束，`agy` 没有只读沙箱，也没有按次调用设置权限的参数（只有全局 `settings.json`）。`permissions.allow` 规则对沙箱内外都生效：本机 `~/.gemini/antigravity-cli/settings.json` 里的 `command(powershell.exe)`、`command(cmd.exe)` 让 Gemini 可以不经批准在沙箱外运行这两个程序，未改动，需用户决定。

### 2026-11-20 至 11-24 用 v1 流程一次性构建记忆 Network v1 候选版（11-24 09:40 JST 核验）

- **用户决定（11-20）：** Fable 5.2 本周额度将用完，lead 换模型；记忆 Network 面向所有项目；不分阶段，直接做一版。lead 和代码类任务改为 gpt-6.2-astra（理由见 `configs/recommended.toml` 的规则备注），claude 渠道改为 claude-opus-5-5。
- **构建：** 任务 `examples/memory_network_v1_build_task.json`，可写模式，工作目录是独立克隆 `<memory_checkout>`（分支 v1）。运行 `r20261120T060324-ad39`，共 12 次调用：Astra 产出三版（2197、1378、1325 秒）；三轮复核。
- **复核结论：** 独立复核者全部接受（Opus 5.5 第一、二轮；Carbon 三轮，第三轮它自己在沙箱里复跑了全部测试）。Astra 自审三轮都要求修改，每轮提出新的边界情况。第三轮 claude 复核因登录过期失败（`claude auth login` 需用户本人操作）。形式状态为 rejected。
- **我复核的事实：** 克隆里引擎加 v1 测试 46 项通过（1 项跳过）、查重 21 项通过；在 另一台 Linux 主机 临时目录（带 Git 历史）同样 46 项通过，另一台 Linux 主机 的 SQLite 3.46.1 支持 FTS5 和 JSON 函数。线上安装目录仍在 93613dc 且工作区干净。克隆已本地提交。
- **未处理（已在 11-24 那一轮处理，见上一节）：** Astra 第三轮的 2 条 blocking（交错导出时旧快照可能覆盖新快照；非 Git 项目首次扫描遇到命名管道会挂起）和 4 条 minor。未部署：PC 线上目录未切换，另一台 Linux 主机 未安装，hook 未改。
- **本轮暴露并修复的编排器缺陷：** 重试失败任务时重置了轮次编号，新版本被旧版本的复核结论判定（已修，加回归测试）；因复核不通过而结束的任务没有保留最后一轮意见（已修）；可写任务增加“一次只允许一个执行者”。编排器单元测试 124 项通过。
- **观察：** 同一模型自审比独立复核者更严，三轮都卡在它自己身上；按现行规则“任何一家要求修改即退回”，这类任务很难以 accepted 结束。留待调试。

### 2026-11-20 用 v1 流程为共享记忆 Network 出完善方案（15:40 JST 核验）

- **任务：** `examples/memory_network_plan_task.json`，deep 档、hard 难度，只读，工作目录是记忆 Network 的程序仓库（`<memory_checkout>`）。目标是对照用户的示意图评估现状并给出分阶段完善方案，含编排器双向接入和 另一台 Linux 主机。
- **运行：** `r20261120T050325-3862` 因任务书里一条错误事实被取消（1 次调用）：我用非登录 shell 查 另一台 Linux 主机，误判为没有代理 CLI；实际登录环境下有 claude 2.1.329、codex 0.171.0、agy 1.5.13，且有会话在运行，但记忆 Network 在 另一台 Linux 主机 上完全不存在。改正后重跑 `r20261120T050914-f0b0`：failed／rejected，8／40 次调用，约 43 分钟。lead 没有拆分；两轮复核里 gpt-6.2-astra 和 gemini-4-carbon 都要求修改，claude-fable-5-2（非独立）都接受。Gemini 这次正常完成复核（448 和 644 秒）。
- **产出：** 六阶段方案第二版，未通过验收，保存在 `state/runs/r20261120T050914-f0b0/PLAN_v2_not_accepted.md` 和同目录 `REPORT.md`（含两轮各家意见）。两家独立复核者的 blocking 意见集中在阶段 3 至 5（另一台 Linux 主机 采集补录、编排器回写的事务边界、两机复制的范围与合并规则）；对阶段 1（只读的决策简报命令）没有 blocking 的设计异议，只要求补一条经理简报和子代理任务的端到端验收。
- **观察：** 返工带上一版之后耗时没有下降（702 秒对 763 秒）。两次 hard 难度的设计类任务都以 rejected 结束：独立复核者对长篇设计文档总能提出 blocking 意见，而返工只允许一次。这是 v1 留待调试的事项，未处理。
- **未做：** 没有改记忆 Network 的任何文件，没有在 另一台 Linux 主机 上安装任何东西。方案里列了 12 项需要用户决定的事。

## v1.0.0 定版（2026-11-20 14:30 JST）

用户决定：先这样，具体的调试以后再说，把现在的状态固定为 v1。标签 `v1.0.0`。

**GitHub（2026-11-20 13:57 JST 核验）：** 按用户要求新建 private 仓库 https://github.com/NingyuSUN/research-orchestrator 并推送。核验依据：`gh repo view` 返回 visibility PRIVATE；远端 main 和标签 v1.0.0 都指向 43b875f，与本地一致；远端 main 共 90 个文件，`state/`、`configs/local.toml` 和各 `raw/` 目录不在其中。上传前扫描入库文件，未发现密钥或令牌。之后的提交是否已推送，以 `git status -sb` 和远端为准。定版时 121 项单元测试通过，工作区干净。

### v1 里有什么

| 部分 | 内容 |
|---|---|
| 任务分配 | lead 决定是否拆分；子任务带类型、难度（speed／basic／hard）、模型档（main／light）和依赖；无依赖的并行，有依赖的等上游；lead 可追加一轮 |
| 路由 | 类型定渠道，难度定 effort，模型档定模型，三者互不相干；最低 medium；规则来源写进每次路由记录 |
| 模型 | claude：Fable 5.2／Opus 5.5；codex：GPT-6.2 Astra／GPT-6.2 Sol；gemini（经 Antigravity `agy`）：Carbon／Neon。依据在 `reference/model-selection/RECOMMENDATION.md` |
| 交叉验证 | 三个 CLI 各自独立、并行复核；有人要求修改即退回（带上一版只做修改）；三家中两家接受且无人反对才通过 |
| 档位 | standard（默认）：拆分后直接分配；deep：lead 用 xhigh，拆分方案先过三家，不通过时等人放行 |
| 程序约束 | 深度、子任务数、调用预算（含复核预留）、超时、截止时间、取消 |
| 恢复 | 状态存 SQLite；中断后已完成的不重跑；可写调用中断后等人工核对；失败任务可经确认后重试 |
| 现有组件 | 共享记忆 Network、EvidPort、Validator 通过各自命令行接入，不改它们 |
| 记录 | 每次调用的提示、命令行、原始输出；实际回答的模型与请求不一致时标出；报告含各轮各家的复核意见 |

### 实测过的（真实模型）

- 单任务加复核、三家并行复核、一次带拆分的运行（3 个子任务）、失败任务经确认后续跑、一次 hard 难度的完整运行（被判不通过，交叉验证抓到实质问题）。
- 六个候选模型对四个普通遗传学问题全部作答，无拒答，Claude 未被换成 Opus 5。
- 三个组件的只读调用。

### 留待以后调试（v1 不包含）

1. **速度。** Gemini Carbon 复核一次约 10 分钟，是最慢的一席；复核席位换 Neon 需先验证准确率，未做。返工带上一版后能省多少时间未测。没有每次调用的起止时间，算不出并行和排队。
2. **没有真实跑过的功能。** deep 档的方案复核；lead 对难度和模型档的实际标注（含 `gemini-4-neon-medium` 这个 id）；子任务间的依赖、追加一轮成功的情形；带 EvidPort 证据包的文献任务；可写模式。
3. **hard 测试里查出、尚未处理的两处不一致。** lead 被标为 speed 时会以 medium 运行，而推荐文档写 lead 不用 medium；文档说 light 子任务“被退回后由主模型重做”，但 light 不复核，实际只有调用失败时才重做。
4. **需要使用者决定的事项。** hard 测试第二版结果里列的 7 项（准确率门槛取多少、文献和分析类是否也禁止 medium、是否给 Gemini 开放命令权限等），见 `state/runs/r20261120T024711-aff5/RESULT_v2_not_accepted.md`（该目录不入库）。
5. **未实现。** claim 自动生成 Validator 记录；按历史表现调整路由；持续性故障时换渠道；每种角色单独的超时。
6. **环境。** Windows 版 `codex.exe` 缺执行组件，codex 渠道走 WSL（0.170.0）；新版每次调用打印 arg0 临时目录警告；`agy` 和 `codex` 不回报实际运行的模型。
7. **评测。** 模型选择基于公开评测和厂商文档，没有在自己的任务上做过对照（方案里的 P3）。没有证据表明多模型比单模型更准或更快。

### 入口

- 使用说明：[README.md](README.md)；模型依据：[reference/model-selection/RECOMMENDATION.md](reference/model-selection/RECOMMENDATION.md)
- 配置：`configs/recommended.toml`（入库）加 `configs/local.toml`（本机路径，不入库）
- 运行记录：`state/runs/<run_id>/`（不入库）

下面是按时间倒序的各轮记录，保留原样。

## 2026-11-20 第十轮：hard 难度真实测试及其暴露问题的修复（14:10 JST 核验）

**测试。** 运行 `r20261120T024711-aff5`，任务 `examples/model_selection_task.json`（在保证准确率的前提下尽量快，模型和 effort 怎么选），`difficulty = hard`，档位 standard。结果：failed／rejected，8／40 次调用，约 31 分钟。

- lead（claude-fable-5-2，xhigh）没有拆分，直接作答，791 秒；返工一版 728 秒。
- 两轮复核：gpt-6.2-astra 两轮都要求修改（第一轮 4 条、第二轮 3 条 blocking，64 和 53 秒）；claude-fable-5-2（非独立）两轮都接受并附小问题（165 和 152 秒）；gemini-4-carbon 两轮都没有产出（93 和 65 秒）。按规则有人要求修改即退回，返工一次后仍被要求修改，任务判为不通过。
- 交叉验证起了作用：Astra 指出的是实质问题（期望耗时公式漏算必经的复核；置信上界不成立并给出反例），同一模型自审时只把其中一条标为小问题。
- 第二版结果保存在该运行的 `REPORT.md` 和 `RESULT_v2_not_accepted.md`，未通过验收，可作设计参考，不能当已验收的结论。它列出 7 处需要使用者决定的事项。

**暴露并已修复的问题（121 项单元测试通过）：**

| 问题 | 原因 | 修复 |
|---|---|---|
| Gemini 复核两次无产出 | `agy` 无交互模式下想运行命令被自动拒绝，随后返回空答案但状态为 SUCCESS；适配器记成了解析失败 | 只读调用的提示开头写明本次会话不能运行命令；出现被拒且无答案时报出真实原因，并在记录里列出被拒的动作 |
| 返工从头重做 | 退回时只给了复核意见，没有给它自己的上一版 | 返工和重新规划的提示里带上上一版结果或上一版方案，要求只改被指出的部分 |
| 旧意见一直带到后续提示 | 意见只追加不清除 | 一次成功的调用处理过意见后清空；方案通过并建好子任务后清除存放的方案 |
| 不通过的结果缺少落盘和上下文 | 任务目录的 `result.json` 只在通过时写；报告里没有复核意见 | 不通过时也写 `result.json`（标明 failed 和验收状态）；`REPORT.md` 增加各轮各家的复核意见，结果标题标明未通过 |

更正：此前对用户说“不通过的结果没有存成文件”不准确，根任务的结果当时已经写进 `REPORT.md`；缺的是上表最后一行所列内容。

**修复后的真实验证（1 次调用）。** 用该运行第二轮的真实复核提示重放 Gemini 复核（`tasks/t1/replay_gemini_review_after_fix/`）：gemini-4-carbon-high 完成复核，结论 revise，4 条 blocking、1 条 minor，其中独立复现了 Astra 指出的置信上界反例，并指出文稿里两处对代码现状的描述已因本轮修复而过时。**耗时 637 秒。**

**由此得到的事实：** Carbon 在真实长度的复核上约需 10 分钟，是三家里最慢的一席（同一提示下 Astra 53 秒、Fable 152 秒）；三家并行时一轮复核要等它。这是目前最明确的耗时瓶颈。是否把复核席位换成 Neon 需要先验证准确率，未做。

**NOT VERIFIED：** 返工带上一版之后实际能省多少时间没有实测；修复后没有重跑完整任务；`agy` 不能运行命令意味着 Gemini 复核时所有数字都靠它自己读文件核算；没有为它开放任何命令权限。

## 2026-11-20 第九轮：难度改名为 speed / basic / hard（12:00 JST 核验）

用户要求改名。难度的三个值由 easy／routine／hard 改为 **speed／basic／hard**（含义不变：speed 从 `effort.speed`＝medium 起，basic 是默认、从该类型规则的起始档起，hard 再升一档）。配置键 `effort.easy` 改为 `effort.speed`。模型档 main／light 未改。旧名 easy、routine 在任务文件里仍被读取并换成新名。下文第八轮及更早的条目里出现的 easy／routine 是当时的名字。118 项单元测试通过；未做真实模型运行。注意：这里的 basic 指“普通难度”，不是第八轮讨论里“基础工作”的意思；基础工作对应的是模型档 light。

## 2026-11-20 第八轮：基础工作交给次一档模型，模型和 effort 分开标（11:50 JST 核验）

用户决定：比较基础的工作交给次一档模型（Opus 5.5、Sol 6.2、Neon）；随后补充：用次一档模型不一定同时降 effort，effort 仍按任务难度分配。

- **做法：** 子任务有两个独立标注。`difficulty`（easy／routine／hard）只决定 effort：easy 从 `effort.easy`（medium）起，routine 从该类型规则的起始档起，hard 再升一档，返工每次再升一档。`model_class`（main／light）只决定模型：light 用渠道的 `light_model`。两者可以任意组合，例如 light 加 hard 是次一档模型跑高一档 effort。
- **light 的附带规则：** 不单独复核（lead 汇总时检查，做法说明里写明）；不能再拆分；只在第一次尝试时用次一档模型，失败或被退回后改由 main 模型重做（事件 `light_escalated`）。根任务即使标 light 也照常复核。
- **配置：** `configs/recommended.toml` 里三个渠道的 `light_model` 分别是 `claude-opus-5-5`、`gpt-6.2-sol`、`gemini-4-neon`；`effort.easy = "medium"`。命令行加了 `--model-class`，`--difficulty` 增加 `easy`。
- **过程：** 第一版把“基础”做成一个难度值 basic，同时换模型和降到 medium；用户指出两者不该绑在一起后改成现在的两个标注，basic 这个值已去掉，没有单独提交过。
- **VERIFIED：** 117 项单元测试通过（新增：五种难度与模型档组合各自得到的模型和 effort、light 不单独复核且不能拆分、light 失败后由 main 重做、渠道没配次一档模型时退回主模型、方案里显示每块的模型和 effort、推荐配置的 light 模型与 easy 档、低于下限的设置被拒绝）。
- **NOT VERIFIED：** 没有做真实模型运行。lead 实际会怎么标难度和模型档、标得准不准，没有任何实测。三个 light 模型此前各自单独调通过（Opus 5.5 high、Sol 6.2 medium、Neon high），但没有经编排器按 light 路由跑过；`gemini-4-neon-medium` 这个 id 只在 `agy models` 列表里见过，没有实际调用过。

## 2026-11-20 第七轮：改为分档，一般任务恢复直接分配（11:30 JST 核验）

用户说明：方案复核不用写成通用规则，一般任务按之前的直接分配，做成分档的。本节取代第六轮里“根任务的方案一律先过三家、lead 一律 xhigh”的说法；第六轮的机制保留，只是改为按档位启用。

- **做法：** 配置新增 `tiers` 和 `default_tier`。`standard`（默认）：lead 为 high，拆分后直接分配执行。`deep`：lead 为 xhigh，根任务的拆分方案先由三家交叉验证。选档用 `ro run --tier deep` 或任务文件里的 `"tier": "deep"`；子任务沿用父任务的档位。一个档位可以设置 `plan`（none／root／all）和按任务类型的起始 `effort`；可以自己加档位。两档的最终结果都由三家交叉验证。
- **VERIFIED：** 111 项单元测试通过（新增：普通档不审方案且 lead 为 high、深度档审方案且 lead 为 xhigh、子任务继承档位、未知档位被拒绝、档位配置校验）。`ro capabilities` 显示默认档 standard；`ro route manage` 显示普通档下 lead 为 `claude-fable-5-2` high。
- **过程中的问题：** `default_tier` 一开始写在了 `[routing.review]` 表之后，按 TOML 规则会被当成该表的键而不是顶层设置，已移到文件开头并加了测试。
- **NOT VERIFIED：** 没有做真实模型运行。深度档的方案复核仍未在真实方案上跑过。档位由人选，程序不会自己判断一个任务该用哪一档。

## 2026-11-20 第六轮：架构（拆分方案）先过三家，lead 提到 xhigh（11:10 JST 核验）

用户说明：对于长任务来说，架构是最重要的。此前拆分方案由 Fable 5.2 以 high 单独给出、不经复核直接执行，是整条流程把关最弱的一步。

- **做法：** `routing.review.plan = "root"`（`configs/recommended.toml`）。根任务提出拆分后，程序先做自身检查，再由三家各自独立审方案（覆盖、切分、依赖顺序、类型与难度标注、是否自足、检索词），通过后才建子任务。有人要求修改时退回 lead 重拆一次（`max_plan_rework = 1`）；再次不通过、有人要求人工裁决或复核者不够时，任务停在 blocked（`plan_held`），子任务一个都不建，由人用 `ro resume <run> --approve-plan` 放行或 `--retry-blocked` 让 lead 再拆。`tools/show_plan.py` 会列出被搁置的方案和每家的意见。通过条件与结果复核相同（三家中两家）。
- **lead 的 effort：** `manage` 规则起步由 high 改为 xhigh（Claude 渠道封顶档）。这一项是按“架构最重要、不省 token”定的；没有评测显示 xhigh 的拆分比 high 好，Anthropic 自己说 high 以上收益不稳定。
- **预算：** 被拆分的根任务多 3 次调用（方案复核），拆分时从子任务额度里预留。
- **VERIFIED：** 107 项单元测试通过（新增 8 项：通过后才建子任务、被退回后重拆、两次不通过后搁置并可人工放行、升级后可重拆、一家缺席时两家通过、预算预留、`--plan-only` 在方案通过后停下、root 模式只审根任务方案）。测试抓到并修掉一个缺陷：人工选择重拆后新方案沿用旧轮次编号，旧的复核结论被当成新方案的结论。
- **NOT VERIFIED：** 这一轮没有做真实模型运行（用户说不用测试）。方案复核的提示词、三家对真实方案的判断质量、xhigh 下 lead 的耗时都没有实测。

## 2026-11-20 第五轮：交叉验证改为三个 CLI 一起（10:45 JST 核验）

用户说明：cross validation 一直是三个 CLI 一起做。本节取代此前“复核由另一家模型做”“复核首选 claude，claude 的工作由 codex 复核”的说法。

- **做法：** `routing.review.panel = "all"`（已写入 `configs/recommended.toml`）。被复核的结果由 claude、codex、gemini 各自独立复核，并行启动，互相看不到结论。一家要求修改即退回返工（带全部意见）；一家要求人工裁决即标为待复核；三家都接受才算 accepted；复核者失败、预算不够或不可用时停在待复核。执行者所在的渠道也参加，标为非独立，只有它接受不算数。`quorum` 可调（0 表示全部）。
- **预算：** 被复核的任务从 2 次调用变成 4 次（1 次执行加 3 次复核），拆分时为每个被复核的子任务和父任务自己都预留 3 次复核。`recommended.toml` 把 `max_calls` 提到 40、`max_parallel` 提到 3。
- **VERIFIED：** 80 项单元测试通过（新增 11 项：全部接受、互不可见、一家要求修改、一家升级、一家失败、法定数、非独立、不可用、预算不足、拆分预留、重启后只补跑缺的那一家）。真实运行 `r20261120T013832-3a8a`：Fable 5.2 执行，GPT-6.2 Astra、Gemini 4 Carbon、Fable 5.2 三家在同一秒启动复核，3／3 接受，结果 accepted，共 4 次调用，Carbon 的复核用了 130 秒。
- **法定数（同日用户决定）：** `quorum = 2`。没有人要求修改或人工裁决且至少两家接受即通过；三家都答复时仍须三家都接受，两家通过只在一家失败、超时、预算不够或不可用时生效。接受的两家里可以包含执行者自己那一家（标为非独立），但至少一家必须不是执行者。84 项单元测试通过；这一改动没有做真实模型运行。
- **NOT VERIFIED：** 真实运行里没有出现意见分歧、返工或某一家失败的情况，这些只有单元测试。三家一致不证明结论正确。内置默认仍是单复核者（`panel = "single"`），不带 `recommended.toml` 的配置不会启用三家复核。

## 2026-11-20 第四轮：按准确率选模型和 effort（10:30 JST 核验）

用户要求：三个渠道用什么模型，去抓评测报告和厂商说明文稿来定，不省 token，要准确率。

- **结论与依据：** [reference/model-selection/RECOMMENDATION.md](reference/model-selection/RECOMMENDATION.md)。lead、代码、写作、复核用 `claude-fable-5-2`；文献用 `gemini-4-carbon`；分析和图用 `gpt-6.2-astra`；全部从 high 起步。已写入 `configs/recommended.toml`，本机 `configs/local.toml` 通过 `include` 引用它。
- **资料：** 四路调研共下载约 340 份原文到 `reference/model-selection/<来源>/raw/`（不入库），回执 `receipts.tsv`、逐条记录 `findings.tsv`（共 4,548 条）、未取到清单 `not_obtained.tsv` 入库。PDF 用 `reference/tools/paper_text.py` 转换，没有逐页读。
- **复核：** Google 564/564、Anthropic 656/656、OpenAI 2,208/2,234 条引文在所标行找到；推荐文档引用的独立评测数字逐个回原文件确认。
- **实测：** `tools/domain_probe.py` 用四个普通遗传学问题问六个候选模型，全部作答、无拒答、Claude 没有被换成 Opus 5。新配置下两次真实运行被接受：`r20261120T011540-783b`（Carbon high 执行 310 秒，Fable high 复核）、`r20261120T012113-472f`（Fable high 执行，GPT-6.2 Astra high 复核）。
- **环境：** WSL 的 codex 由用户运行官方安装脚本升级到 0.170.0（GPT-6.2 需要 0.166.0 以上），0.160.0 保留；自动更新标记因指定版本安装而去掉。新版每次调用打印 `failed to clean up stale arg0 temp dirs` 警告，未处理，不影响运行。
- **代码变化：** 配置支持 `include`；`effort_map` 改为整体替换（原先是合并，会给 Carbon 发出不存在的 xhigh 档）；claude 适配器记录实际回答的模型并标出与请求不一致的情况；gemini 适配器可按档位拼模型 id；策略最高档提到 max。69 项单元测试通过。
- **NOT VERIFIED：** 没有评测直接测科学文献的准确引用；模型选择基于公开评测的平均表现，不是本项目任务上的实测；codex 和 agy 不回报实际模型；真实项目目录下是否触发生物学分类器未知（只测了四个问题）。这份推荐由 Fable 5.2 整理，而结论里 Fable 5.2 占了多个角色，反面证据已列在推荐文档里。
- **取代：** 下文“路由表里 analysis／figure／writing 三条是默认值，没有依据”一句仍适用于内置默认表，但实际使用的是 `recommended.toml`。

## 2026-11-19 第三轮：Gemini 改走 Antigravity（15:25 JST 核验）

用户说明 Gemini CLI 已停用，改用 Antigravity 调用。本节取代下文所有“Gemini 没有适配器／本机没装”的说法。

- **本机入口：** WSL 里的 `$HOME/.local/bin/agy`（Antigravity CLI，核验时 1.5.12，已登录）。Windows 侧只有 Antigravity 桌面程序，没有 `agy`。
- **适配器：** `src/research_orchestrator/adapters/antigravity_cli.py`。调用 `agy -p --output-format json --json-schema <文件> --effort <档位> --mode plan --sandbox`；可写任务用 `--mode accept-edits`。`agy` 不从标准输入读提示词，所以提示词写入文件后由一行 shell 交给 `-p`；超过 120 KB 的提示词会被拒绝并报错。
- **配置：** gemini 渠道在 `configs/local.toml` 里通过 WSL 登录环境启动；`model` 留空，由 `agy` 自己决定。
- **VERIFIED：** 65 项单元测试通过。真实运行 `r20261119T062316-8e37`：literature 类任务路由到 gemini（medium，34 秒，读到文件），claude 复核 accept，结果 accepted，2／3 次调用。
- **NOT VERIFIED：** `agy` 的输出不含模型名，实际用的是哪个 Gemini 模型不知道，记录为 `cli-default`；`--effort` 是否真的生效也无法从输出确认。要明确可在配置里写死 `agy models` 列出的某个 id（id 自带档位后缀，以 `-low` 结尾的会被配置校验拒绝）。可写模式没有真实运行。带 EvidPort 证据包的文献任务仍未用真实模型跑过。
- **路由影响：** literature 类任务现在首选 gemini；复核顺序是 claude、gemini、codex。

## 2026-11-19 第二轮：任务分配系统（参考 RAO）

**参考范围。** RAO 页面是产品介绍：展示把一个问题拆成几步不同性质的工作并行执行、共享研究记忆、可复用 skill、从建议“Launch subagent”。页面没有写模型、effort、递归或预算，这些仍是本项目自己的设计。页面内容经 WebFetch 读取，未保存原文。

**新增（均有单元测试，共 61 项通过）：**

| 能力 | 做法 |
|---|---|
| 是否拆分 | 根任务默认按 lead（manage）路由；lead 的做法说明写明何时拆、何时自己做；`--delegate require` 标记必须拆的长任务（直接回答会被退回一次），`never` 强制单人 |
| 子任务标注 | 每个子任务带类型（literature／analysis／code／figure／writing／general）、难度（routine／hard）、依赖的步骤 id；没有路由规则的类型算协议错误 |
| 路由 | 类型决定渠道和起始 effort；hard 加一档；返工再加一档；规则来源写进每次路由记录 |
| 依赖调度 | 无依赖的并行；有依赖的等上游成功后启动并拿到上游结果；上游失败则不执行并记为失败；循环依赖、未知 id、重复 id 被拒绝 |
| 追加一轮 | lead 汇总时可为一个具体缺口再开一轮（`max_delegation_rounds=2`） |
| 先看方案 | `ro run --plan-only` 在拆分后停下；`tools/show_plan.py` 列出每个子任务的渠道、effort、调用额度；`ro resume` 继续 |
| 做法说明 | `skills/<类型>.md` 随该类型任务下发（manage、literature、analysis、code、figure） |
| 共享记忆 | 子任务继承父任务的项目索引 |
| 失败后重试 | `ro resume --retry-failed`：人工确认后重试失败任务，已完成的子任务不重跑 |

**真实运行 `r20261119T055154-1cc0`（任务：核对 README 三条说法与源码是否一致；`examples/split_task.json`）：**

1. lead（codex，gpt-6.1-sol，high）第一次直接自己回答，被程序以“必须拆分”退回；第二次拆成 3 个互相独立的 code 子任务，路由到 claude／medium。
2. 3 个子任务全部成功（claude 实际模型 claude-opus-5-5，54–70 秒）。
3. lead 汇总时想追加一轮，剩余预算不够，被拒；按当时的逻辑根任务直接失败，3 个好结果被丢弃。**这是分配逻辑的缺陷，已修：** 被程序拒绝不再占用失败重试次数；提示词告知 lead 可分配的调用数和各类型成本。
4. 用 `--retry-failed` 续跑：lead 汇总，claude 复核 accept，结果 accepted。全程 8／9 次调用；claude 回报费用合计约 1.00 美元（4 次调用），codex 4 次不回报费用。

**这次运行查出的代码问题（已修并加测试）：**

- effort 下限只检查了策略名：`effort_map = {medium = "low"}`、`extra_args` 或 `command` 里带 `--effort low` 都能绕过。现在三处都会被配置校验拒绝。
- 可写任务的复核调用被中断后，恢复时被误判为“需人工核对”。复核调用总是只读，现在直接重跑。
- 汇总那一步失败后没有重试机会（单元测试发现）。

**仍未核实／未实现：**

- 只有这一次真实拆分运行，任务是自查代码；`auto` 模式下 lead 在这个任务上选择不拆。lead 的拆分判断是否合理、标注是否准确，没有系统评估。
- 真实运行里没有出现依赖、hard 标注、追加一轮成功的情况，这三项只有单元测试。
- 路由表里 analysis／figure／writing 三条是默认值，没有依据；不参考历史表现。
- 带证据包的真实任务、claim → Validator 记录自动生成、Gemini 适配器、写权限真实运行、单模型对照：同上一轮，均未做。
- 子任务目标里出现了 WSL 路径（`/mnt/<drive>/...`），因为 lead 在 WSL 里运行；claude 子任务在 Windows 下仍读到了文件，但跨环境路径没有统一处理。

**环境变化：** `~/.codex/config.toml` 在 14:40 被改为 `gpt-6.2-sol`（非本项目所改），WSL 的 codex 0.160.0 用不了，运行 `r20261119T054900-ce09` 因此失败。`configs/local.toml` 已把 codex 渠道固定为 `gpt-6.1-sol`；没有改动 Codex 配置。

---

## 第一轮状态（2026-11-19 14:20 JST 核验，保留）

- **目标：** 把 2026-11-19 面试用的两张图（递归委派＋证据检查；共享项目记忆）从“写在 Codex 规则和提示词里的做法”变成有程序约束的命令行编排器。方案来源：原始工程设计稿 v1.3。
- **阶段：** 方案 P0、P1 完成；P2 部分完成（三个组件已接入，中断恢复已实现）；P3（对照评测）未开始。
- **位置：** `<project_root>`，本地 Git，分支 main，无 remote，未 push。运行状态在 `state/`（不入库）；本机路径配置在 `configs/local.toml`（不入库）。

## 已核实

| 项目 | 依据 |
|---|---|
| 任务树、深度上限、子任务数上限、调用预算从父任务扣减、Medium 最低 effort、失败传播、执行与验收分开、取消、截止时间、中断恢复 | 当时 `tests/` 44 项单元测试通过（脚本化适配器，不调用模型）。这是控制逻辑的工程检查，不是模型效果 |
| 真实链路：codex 执行 → claude 独立复核 → 接受 | 运行 `r20261119T051822-74c1`：2 次调用，codex（WSL，0.160.0，medium）读取文件 1 条命令，claude 复核（high，实际模型 claude-opus-5-5）accept，结果 accepted |
| 复核能拦住工具失败 | 运行 `r20261119T051056-d0a3`：Windows 版 codex 读不了文件、交回空结果；claude 复核（实际模型 claude-fable-5-2）判 revise；返工时 effort 自动升到 high；预算 3 次用完后没有再复核，结果如实标为 review_required 而不是 accepted |
| 渠道故障被记为失败 | 运行 `r20261119T051632-a371`：WSL 未加载登录环境时 codex 返回 401，两次尝试后任务 failed，没有被当成成功 |
| EvidPort 适配器（真实库，只读） | `tools/component_smoke.py`：检索 5 段；真实引文 → review_required（库中该段尚未复核）；编造引文 → rejected；格式错误或不存在的 citation → rejected |
| Validator 适配器（真实 CLI，只读） | 同一脚本：Validator 自带的合成示例记录，带证据库时 review_required（BEV015），不带时 admitted；退出码映射 0/1/2/3 生效 |
| 记忆 Network 适配器（真实库，只读） | 同一脚本：示例项目查询返回 5 条；未登记项目明确报错，不静默跳过 |

## 未核实／未实现

- **真实模型下的递归委派没有跑过。** 委派、逐级汇总只用脚本化适配器测试过；三次真实运行都是单任务加复核。
- **带证据包的真实任务没有跑过。** EvidPort 检索结果进入提示词、模型引用后逐条核对，这条完整链路只在测试里用假证据库走过。
- **claim → Validator 记录的自动生成未实现。** 目前只能校验任务里点名的现成记录文件。
- **Gemini 没有适配器，** 本机也没装 Gemini CLI；路由里写了它，运行时会跳过并记录原因。
- **写权限（workspace-write）没有真实运行过。**
- **多模型是否比单模型更好、更省，没有任何对照数据。**
- codex 渠道不回报实际模型名，记录为 `cli-default`；要明确可在配置里写死 `model`。
- claude 渠道默认模型两次运行不同（fable-5-2、opus-5-5），原因未查；复核一次的回报费用约 0.09–0.22 美元。

## 本机环境问题（已绕过，未修复）

`%USERPROFILE%/.local/bin/codex.exe`（0.167.0-alpha.3.2）缺少 `codex-code-mode-host.exe`，非交互模式下任何工具都起不来。`configs/local.toml` 改为通过 WSL 登录环境调用 `$HOME/.local/bin/codex`（0.160.0，CODEX_HOME 指向 Windows 的 `.codex`，已登录）。没有改动 Codex 安装或配置。

## 入口

- 使用说明与限制：[README.md](README.md)
- 引擎：`src/research_orchestrator/engine.py`；路由：`routing.py`；三个组件：`components.py`；渠道：`adapters/`
- 示例任务：`examples/smoke_task.json`
- 每次运行的报告、提示词、原始输出：`state/runs/<run_id>/`

## 下一步（未开始）

1. 用真实模型跑一次带委派的小任务（约 6–8 次调用），确认 manager 拆分和汇总。
2. 用 EvidPort 库里一篇已复核的论文跑一次带引文的任务，看 admitted／review_required／rejected 三种结果。
3. 决定是否做 claim → Validator 记录的自动生成。
4. P3：固定任务集，单模型与多模型对照。

## Git
