# 1. Delivery Gate 命令与记录核对

> 上级：[交付验收体系](../system/delivery-acceptance.md)；整体关系见[工程治理三体系](../system/engineering.md)。本页只供核对公开命令与阶段特有参数；机器合同以 [Harness](../../harness/README.md) 为准。

## 1.1. 唯一命令入口

所有子命令都经 `python3 -m scripts.acceptance` 分派。普通 Multica 任务走 [原生 handoff](../../harness/task-writing.md#141-普通代码交接)。`submit.py`、`validate.py`、`review.py`、`check.py` 是内部实现文件，不是独立 CLI。

命令使用所执行代码所属的仓库根作为 `repository_root`。多 checkout 时先明确工作目录和模块来源，也可执行目标 checkout 内的 `scripts/acceptance/__main__.py` 绝对路径；不要仅切目录后继续使用另一仓库已导入的 Python 模块。目标核验、真实身份与独立性按 [Agent 协作规则](../../harness/agent-policy.md#真实身份与回调)执行，Session 启动目录不是目标选择器。

| 操作 | 命令 | 主要输入 |
| --- | --- | --- |
| 本机 Formal 代码送验 | `python3 -m scripts.acceptance submit --task-id <id> --formal-change-report-id <uuid> [--producer-run-id <id>]` | 当前 Task、PASS 开发报告；producer run 仅用于核对真实来源 |
| 发行候选送验 | `python3 -m scripts.acceptance submit --task-id <id> --release-handoff [--producer-run-id <id>]` | 同一干净 checkout 的固定本机 handoff；仅正式发行 Task 可用，不接收开发报告或自选候选路径 |
| 独立验证 | `python3 -m scripts.acceptance validate --submission-id <uuid>` | 冻结 submission；需验证的 actor 与 producer/submitter 不同 |
| 有界批量验证 | 重复 `--submission-id <uuid>` 参数，最多 16 个唯一 submission | 各 Task 分别保留计划、报告和 validation record |
| 独立审查 | `python3 -m scripts.acceptance review --validation-id <uuid> --findings-json <absolute-path>` | 仅验收计划要求时使用；必须提供真实审查意见，由 findings 派生状态，不接受自报 decision；审查者与实现者及 validator 不同 |
| 核对验收条件 | `python3 -m scripts.acceptance check --submission-id <uuid>` | 已发布证据、当前依赖与精确绑定的批准（若要求） |
| 只读观察 | `python3 -m scripts.acceptance status --submission-id <uuid>` | 指定 submission；不推断 latest，也不推进链路 |
| 消费既有 PASS | `python3 -m scripts.acceptance consume-existing --submission-id <uuid>` | 只读重核唯一、完整且当前的 Gate 链 |
| 消费候选产物 | `python3 -m scripts.acceptance consume-candidate --submission-id <uuid> --candidate-directory <absolute-path>` | 既有 PASS 链、完整发行基线证据及与报告绑定的候选字节 |

尖括号项是调用者替换的值。命令返回 `PASS`、`BLOCKED` 或 `FAIL`；退出码或 stdout 单独不能证明验收通过。`status` 仅观察指定记录，`consume-*` 只读消费既有证据，不补签 receipt、不重跑测试。

## 1.2. 阶段核对要点

| 阶段 | 核对要点 |
| --- | --- |
| `submit` | 代码主体由真实 diff 与 Catalog scope 派生；发行主体由固定 handoff、干净提交和 target 单运行镜像候选派生。两种模式互斥，均保留 Task/version、依赖和真实 producer；不得由调用者自选风险、检查范围或过滤路径。 |
| `validate` | 只由独立 actor 对冻结计划调用 Verification；正式验收复用[质量检查能力](../system/quality-checks.md)，不是第二套检查实现。输入漂移、缺项或未执行不能 PASS。 |
| `review` | 仅高风险工程与正式发行计划要求独立 review；只读 frozen diff/evidence 并形成真实意见，不运行检查。机械或局部风险不造伪 review。 |
| `check` | 只核对计划要求的 validation/review、receipt/hash DAG、当前依赖和精确批准；不重跑命令。缺少前置条件返回 `BLOCKED`。 |

审查者把实际观察保存为非空 JSON 数组。每项包含唯一的 `finding_id`、`severity`（`PASS`、`BLOCKED` 或 `FAIL`）、`code` 和非空 `evidence`；每条证据应有非空 `detail`，说明核对了什么及其可回读位置。没有阻断问题时，仍须记录带证据的 `PASS` 意见，而不是省略文件或传入 `[]`。有问题则保留相应意见，不以其他通过项抵消。

风险计划由当前 policy 和 Task 必需检查派生：机械／局部功能使用 `development-change`，高风险工程使用 `development-baseline` 并要求 review；正式发行使用 `repository-baseline` 并要求 review。日常开发报告不等于 Formal validation，局部验收链也不代表完整工作区验收。

发行入口只读由目标仓库 `ops/release/version.txt` 派生的 `tmp/quality/release-workflow/<version>/handoff.json` 及其绑定的请求、runtime request 和候选；不补造无差异开发报告。正式发行资格仍由 Task 必需 Check 命中现有 formal-only 集合派生，独立 validator 执行完整基线，review/check 不重跑。固定输入变化后旧 submission 不能继续使用。

唯一活动 schema 为 submission.v8、validation/review.v6、check.v5。本机 Formal 代码 Task 的 `release_subject` 为 `null`，发行 Task 不伪造开发报告或 diff 附件。不接受 legacy flags、scope confirmation 或自报决策。旧 `current/` 目录不进入活动扫描。历史记录保留原始字节。

本机正式记录的角色、原生来源和创建时间是核对输入。记录自填的校验器名称、信任声明和第二份时间戳没有签发效力，当前结构不保存这些字段。

每层记录位于 ignored `tmp/quality/delivery-gate/records-v8/`，并绑定 Task/version、输入、身份与内容哈希。只删除同一冻结父中可完整派生的镜像/子 hash；外部 runtime metadata 与附件 raw hashes 仍独立核对。后续读取会重新核对来源和当前输入；历史 PASS 不覆盖漂移、损坏、歧义依赖或缺失批准。实现细节见 [submit](../../scripts/acceptance/task_operations/submit_task_for_acceptance.py)、[validate](../../scripts/acceptance/task_operations/run_independent_task_validation.py)、[review](../../scripts/acceptance/task_operations/record_independent_task_review.py)、[check](../../scripts/acceptance/task_operations/evaluate_task_acceptance.py)；执行步骤见[编码后执行门禁](../scenarios/run-repository-gates.md)。

候选消费只执行一次固定 Node candidate integrity proof，最后仍重读 Gate 与附件；每次实际 publish 前再次消费并认证新鲜证据。共享的纯 candidate runtime 环境合同不代替消费者两侧真实来源认证。

## 1.3. 跨席证据边界

| 调用链 | 当前证据来源 |
| --- | --- |
| 普通 Multica 接力 | 工单的原生 Agent 回执、来源 Run 和同一远端 Git 候选，在独立 checkout 核对。本机代码 Formal 记录不能作为此入口的通过依据。 |
| 本机委派工作包 | 当前 Codex 子代理、冻结任务合同和精确工作包。供本机协作核对，单个子任务结果不构成独立验收结论。 |
| 本机 Formal 和发行晋升 | 核对精确冻结输入、独立角色及实际候选。当前发布消费者仍使用本机来源；迁移到平台来源须证明发布消费者能读取同一候选的实际验收和审查记录。 |
