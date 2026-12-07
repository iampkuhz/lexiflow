# 1. 独立工具：局部检查与本机维护

> 位置：[工程地图](../README.md) → [Reference](../reference.md) → 独立工具。这里仅列无持久运行状态的只读能力；被 Verify 选中时，它们按模块声明运行。带报告／submission 状态的命令仍归对应 workflow，见[Verify](verification.md)与[Delivery Gate](delivery-gate.md)。

## 1.1. 只读检查器

| 要确认的事实 | 命令 | 源码与证明边界 |
| --- | --- | --- |
| 链接、标题、图源围栏等静态结构 | `python3 -m scripts.checks.repository.documentation.check_documentation` | [check_documentation.py](../../scripts/checks/repository/documentation/check_documentation.py)；不证明中文语义、图像布局或正式验收 |
| Catalog 的静态一致性 | `python3 -m scripts.checks.repository.catalog.check_task_catalog` | [check_task_catalog.py](../../scripts/checks/repository/catalog/check_task_catalog.py)；planning-only 合法不表示可派发或已验收 |
| 本机 skill 安装来源可用 | `python3 -m scripts.local.manage_local_skill_links check` | [manage_local_skill_links.py](../../scripts/local/manage_local_skill_links.py)；不安装或自动下载 |
| scripts 的 Ruff check、Ruff format、Pylint 中文文档字符串三项检查 | `python3 -m scripts.checks.repository.python.check_python_quality` | [check_python_quality.py](../../scripts/checks/repository/python/check_python_quality.py)；Ruff 配置在 config/engineering，固定 docstring 规则在实现，不自动 fix 或安装 |

文档检查器固定 mandatory roots，并使用单个 DocIndex 复用本次文档上下文；本机 skill 来源仅为 `CODEX_HOME/skills`、目标仅为 `.agents/skills/`。日常检查器从仓库入口定位规则与文件，不接受 root 覆盖；隔离测试在函数层注入 root。它们可以被全局 Verify 编排；从总览下沉到此处不表示取消检查。

`check_task_catalog.py` 不带参数时执行 Catalog 静态检查；显式 `--task-id` 只读取指定 Task 及一跳上下文，不执行所列 Check 或判断派发资格，操作见[任务定界](../scenarios/delegate-work.md#12-派发前后交接什么)。两种用途复用 `task_catalog_rules.py` 的当前 Catalog 加载，不保存任务镜像。

`task_source` 定位随 Git checkout 取得的长期任务材料。`task-source-temporary` 表示来源指向 `openspec/changes/`，即使本机草稿仍在也须改到长期材料。若报来源缺失，核对报错 Task 及其一跳关系，再用原 `--task-id` 复查。提出人、采纳决定和任务拆解按[需求收件规则](../../harness/task-writing.md#13-从-codex-登记需求)追溯。

## 1.2. 有副作用的操作不是 check

以下只在明确需要改变本机状态时使用，不能为了检查自动执行：

- `local_skills link`：创建 ignored `.agents/skills/` 链接，已有不同目标拒绝覆盖，缺源 BLOCKED；不修改用户安装。
- `start_api`：启动本机 API，是运行环境操作而非 checker；准备、启动和停止见[本地体验](../scenarios/local-development.md)。

skill 来源由 `CODEX_HOME/skills`（默认 `~/.codex/skills`）定位。绝对本机路径不写入共享 manifest。

## 1.3. 哪些命令不归这里

`delivery_gate status` 需要具体 submission，见[Delivery Gate](delivery-gate.md)。原生工作包按精确 run ID 核对，见 [Agent workflow](../scenarios/delegate-work.md)。Java task 见[原生检查](java-checks.md)，API 启动见[本地体验](../scenarios/local-development.md)。

失败时保留原 reason、位置和证据，返回[按阶段排障](troubleshooting.md)；不要把“局部检查通过”扩大为整个交付通过。

Codex / Qoder Stop 配置、加载和安全停用见[交付 Hook](hooks.md)。文件存在或命令夹具通过不证明真实客户端已受信任或触发。
