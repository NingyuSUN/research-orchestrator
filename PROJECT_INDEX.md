# research-orchestrator 项目索引

## 当前状态（2026-11-19 14:20 JST 核验）

- **目标：** 把 2026-11-19 面试用的两张图（递归委派＋证据检查；共享项目记忆）从“写在 Codex 规则和提示词里的做法”变成有程序约束的命令行编排器。方案来源：`C:/Users/n.sun/Documents/ChatGPT/githubrepo/interview-prep-2026-11-19/MULTI_MODEL_ENGINEERING_PLAN_ZH.md` v1.3。
- **阶段：** 方案 P0、P1 完成；P2 部分完成（三个组件已接入，中断恢复已实现）；P3（对照评测）未开始。
- **位置：** `G:/projects/research-orchestrator`，本地 Git，分支 main，无 remote，未 push。运行状态在 `state/`（不入库）；本机路径配置在 `configs/local.toml`（不入库）。

## 已核实

| 项目 | 依据 |
|---|---|
| 任务树、深度上限、子任务数上限、调用预算从父任务扣减、Medium 最低 effort、失败传播、执行与验收分开、取消、截止时间、中断恢复 | `tests/` 44 项单元测试通过（脚本化适配器，不调用模型）。这是控制逻辑的工程检查，不是模型效果 |
| 真实链路：codex 执行 → claude 独立复核 → 接受 | 运行 `r20261119T051822-74c1`：2 次调用，codex（WSL，0.160.0，medium）读取文件 1 条命令，claude 复核（high，实际模型 claude-opus-5-5）accept，结果 accepted |
| 复核能拦住工具失败 | 运行 `r20261119T051056-d0a3`：Windows 版 codex 读不了文件、交回空结果；claude 复核（实际模型 claude-fable-5-2）判 revise；返工时 effort 自动升到 high；预算 3 次用完后没有再复核，结果如实标为 review_required 而不是 accepted |
| 渠道故障被记为失败 | 运行 `r20261119T051632-a371`：WSL 未加载登录环境时 codex 返回 401，两次尝试后任务 failed，没有被当成成功 |
| EvidPort 适配器（真实库，只读） | `tools/component_smoke.py`：检索 5 段；真实引文 → review_required（库中该段尚未复核）；编造引文 → rejected；格式错误或不存在的 citation → rejected |
| Validator 适配器（真实 CLI，只读） | 同一脚本：Validator 自带的合成示例记录，带证据库时 review_required（BEV015），不带时 admitted；退出码映射 0/1/2/3 生效 |
| 记忆 Network 适配器（真实库，只读） | 同一脚本：canine 查询返回 5 条；未登记项目明确报错，不静默跳过 |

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

`C:/Users/n.sun/.local/bin/codex.exe`（0.167.0-alpha.3.2）缺少 `codex-code-mode-host.exe`，非交互模式下任何工具都起不来。`configs/local.toml` 改为通过 WSL 登录环境调用 `/home/ningyu/.local/bin/codex`（0.160.0，CODEX_HOME 指向 Windows 的 `.codex`，已登录）。没有改动 Codex 安装或配置。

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

本地提交见 `git log`；无 remote，未上传。提交身份沿用求职材料仓库的个人身份。
