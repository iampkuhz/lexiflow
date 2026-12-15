# LexiFlow Harness

本目录维护 LexiFlow 按任务加载的工程规则。先遵守 [AGENTS.md](../AGENTS.md)，再按下表读取相关规则，不必读完整个目录。

## 工程流程入口

**Multica 原生 Workflow。** 从当前已认证的任务上下文和平台回执核对工作区、LexiFlow 项目、工单和实际 Run。核实建卡、换列、原生解阻、单卡唤醒或失败回调的实际来源，确认执行者符合当前阶段或有效唤醒绑定且本轮授权覆盖任务范围。无处理人的等待列只由已核实的原接手人或事件指定席核查。核对项目绑定的实际 Git 根、仓库和目标分支，再核对约定的起点或待验证的候选版本。托管片段、卡片状态、全局同名 Skill 均不能证明来源、身份或授权。来源核验见<a href="agent-policy.md#真实身份与回调">真实身份与回调</a>。

从本 Run 的实际挂载依次完整读取 `feitato-worker-contract/SKILL.md`、同包 `worker.md`、当前生效的阶段处理人所对应角色的 `SKILL.md` 和该角色命中的 Playbook。进入任务动作前，按 Playbook 和下方「按任务加载」读取适用项目规约与专项 Skill。

| Workflow 阶段 | 本席应挂载的角色 Skill |
| --- | --- |
| `todo` | `feitato-mode-analyst` |
| `in_progress` | `feitato-mode-implementer` |
| `in_review` | `feitato-mode-verifier` |
| `started_2` | `feitato-mode-coordinator` |

**派工前核对。** 协调席创建或恢复任务前，分析席转交实现前，分别对照当前 Workflow 和目标仓库核实依赖、实际处理人、所需挂载、允许改动的范围、可取回的候选与独立验收方式。新任务写明如何产出候选，已有候选写明如何复验。角色和包版本只记在当次回执。原生接手不要求检出内安装总 Mode，不能用固定版本号替代身份和实际挂载检查。

**纠正过期约定。** 分派时发现旧版前提或要求互相等待，先核对原卡、有效决定和相关卡的阶段。协调席在授权内修正派工内容，分析席按正文修订号静默更新已确认的事实并回读，保留原目标、手工决定和验收边界。仅在进入受影响阶段前检查对应依赖，禁止两卡互相要求先合入。遇到权限不明或材料缺失，写明缺项、责任方和恢复条件，避免重复派发。仓规问题在本项目修正，只有核实共享声明与实装存在相关差异时才提请运维评估部署。

**其他入口。** 非 Workflow 的 Multica 显式线程触发须先核对真实触发、任务归属和授权，再走项目安装的 Feitato Mode。其他会话仅在本轮显式启用 `$feitato-mode` 时走项目安装入口。两种情形都从目标 checkout 完整读取 `.agents/skills/feitato-mode/SKILL.md`，再完整读所选 Playbook 或 Skill。未显式启用的其他会话直接按下表加载。显式线程的来源、目标和范围见<a href="task-writing.md#14-在-multica-触发执行">派工与接手</a>。

**接手停点。** 来源无法核验，身份、项目、阶段、目标或授权失配，或所选路线的必读入口缺失、不可读或不符时，记为 `BLOCKED`。记录具体缺失路径或失配项及恢复条件，停止依赖动作。必读入口不得用全局同名 Skill 替代，接手受阻时不得改走另一入口。

**Multica 回报。** 核实回报目标的归属和写入授权后，有触发评论的 Run 在原触发线程回复。经认证的原生 Workflow Run 无触发评论时，在当前工单发一条以 `/note` 开头的静默顶层回执。回报目标或写入授权无法核实时，保留本轮停点和恢复条件。

各入口均执行下表适用的 LexiFlow 规约。Git、正式验收和发布权限分别依据本轮授权及项目门禁。

## 按任务加载

| 当前任务 | 必须按需读取 | 操作与实现导航 |
| --- | --- | --- |
| 定界、派发、接手、验收、跨线程协作或遇到平台自动注入片段 | [Agent 协作规则](agent-policy.md)；派发前重读 [`codex_model_policy`](agent-policy.md#codex_model_policy) | [Agent workflow](../docs/scenarios/delegate-work.md)、[Delivery Gate](../docs/reference/delivery-gate.md) |
| 产品或跨模块实现与架构审查 | [模块边界](module-boundaries.md) 与本次 OpenSpec | [系统边界](../docs/system/modules.md) |
| 登记或修订需求，编写版本汇总卡或可执行任务卡 | [任务卡编写规范](task-writing.md) | — |
| 文档、内嵌图源或本机 skill 接入 | [文档规则](documentation-policy.md)；按触发读取完整 skill | [图文复核与交接](documentation-policy.md#15-复核文档与交接)、[独立工具](../docs/reference/standalone-tools.md) |
| 维护或优化仓库门禁：检查、冻结范围、风险路径或 Python 工具配置 | 当前 OpenSpec、[门禁变更边界](#门禁变更边界)及[工程配置地图](../docs/reference/configuration.md) | [定位与验证门禁改动](../docs/scenarios/optimize-repository-gates.md)、[Verify](../docs/reference/verification.md) |

理解职责先读[工程三体系总览](../docs/system/engineering.md)，日常操作从[生命周期入口](../docs/README.md)进入；公开命令与参数由真正 CLI 定义，文档按需索引，不维护第二份命令注册表。

## 执行边界

- **开发自检**按完整真实 diff、场景 triggers 与 Check 依赖闭包冻结 profile/report；未知覆盖失败关闭。开发 PASS 不是完整 Verify 或 Formal PASS。自检范围与 CLI／Stop 的选择见[协作规则](agent-policy.md#冻结验证与独立性)，操作见[执行场景](../docs/scenarios/run-repository-gates.md)。
- **本机浏览器验证**先做静态、编译、非浏览器单测和 API 检查。需要浏览器的布局、DOM、截图和交互检查默认无头，并使用独立配置；改动收口后按受影响范围集中跑一次，诊断仅精准重跑失败或变化项。不得自动切到可见窗口或使用用户正在用的浏览器。确需桌面原生交互或用户指定 Chrome 配置时，先说明要验证什么、为什么无头不足，取得用户同意后再集中执行。
- **完整 Verify**按本次证明目标显式运行，不与开发检查、精确诊断惯例性叠跑；同候选的正式完整基线由独立 validator 负责。见[Verify](../docs/reference/verification.md)。
- **正式验收**按[协作规则：冻结、验证与独立性](agent-policy.md#冻结验证与独立性)执行；阶段及证据要求见 [Delivery Gate 合同](../openspec/specs/agent-execution/spec.md#requirement-风险计划驱动的-delivery-gate)。
- **Stop 与 CI**正常 Stop 运行开发检查；中间汇报、提问、等待及只读 review/catalog 以独立行 `<!-- lexiflow:intermediate -->` 结尾，普通交付不使用该标记。Hook 不锁编辑/commit、不替代 Formal，不安装或维护 Git 提醒 Hook；跳过、终态、零退出及失败重试不是 PASS。见[Hook](../docs/reference/hooks.md)与[CI](../docs/scenarios/github-actions.md)。

## 门禁变更边界

用当前 OpenSpec 明确要改的责任节点、非目标和验收标准。核对真实消费者、必需覆盖和失败判据，再改实际实现与直接测试。只删有等价覆盖证据的工作，不减少必需 Check、依赖或断言，不放宽输入冻结、路径安全、身份与独立性、时限、失败关闭、取消或自有资源清理。配置与规则的归属见下方。

## 脚本与开发数据

`scripts/` 只放跨阶段复用、有稳定消费者且直接受测的能力；阶段工具留在 ignored `tmp/phase-tools/<change-id>/`，不得作公开入口、Registry 输入或产品依赖。提升为长期脚本须用户批准并补合同与测试。工程配置、规则和实现分别维护，不以同步投影或重复 policy 门禁证明一致性；Catalog planning-only 不授予派发/验收资格。

发布、开发、试用及 Agent 操作遵守[本机容器槽位合同](../openspec/specs/deployment-images/spec.md#11-两步使用与环境前提)。禁止以临时 helper、预览或手写 `podman run -d` 绕过固定槽位在日常引擎留驻容器。需要独立 API 容器的自动化在隔离验证引擎运行；一次性测试服务和构建工具由执行器限时管理，退出后按完整 ID 与归属证据确认清理（包括停止状态），无法确认则报告 `BLOCKED`。不因名称相似清理未知资源。日常试用更换使用固定槽位的计划及替换入口；身份冲突不换端口或接管。

只维护最新逻辑与唯一最新 SQL。结构变化须显式重建本项目开发库并完整重导；API 不隐式清库、不触及其他项目，不复用缓存或本机偏好仍引用的身份绑定不同资料。来源、事务、发布与隐私约束不变。

## 试用交付与人工接手

本项目维护者已授权 Agent 完成当前及后续的本机开发试用服务准备与替换，限于已核实的项目开发目录、本机 Podman 引擎及固定 `lexiflow-test` 槽位。交付需要更新服务时，Agent 使用[固定试用槽位入口](../docs/scenarios/local-development.md#131-固定试用槽位)自行完成制品准备、预检、替换和验证；可复用已核实的配套制品。只改扩展且现有服务仍匹配时，不替换容器。预检本身不授予授权；计划漂移、归属冲突或验证未通过时按槽位合同失败关闭，不接管未知资源、不删除数据卷。这项授权不涵盖正式槽、其他服务、对外发布或用户的默认浏览器。

交接前确认实际就绪的服务、发布资料和固定目录中的 Chrome 扩展相互匹配。Agent 能在授权范围内完成的操作不交给用户；只给必须人工完成的最小步骤，如在默认 Chrome 重新加载测试扩展。测试交付指向固定产物路径，不另发按日期、版本或构建号区分的目录、临时脚本或手填摘要命令。

## 本机工具与证据

本机链接与 Feitato 项目安装的边界见[本机 skill](documentation-policy.md#14-本机-skill-边界)，操作入口见[独立工具](../docs/reference/standalone-tools.md)。

venv、容器与隔离资源见[验证环境](../docs/scenarios/verification-environment.md)。报告与当前正式记录在 ignored `tmp/quality/verification-reports/` 和 `tmp/quality/delivery-gate/current/`；原始历史记录不改写、不自动消费，不进入共享规则。
