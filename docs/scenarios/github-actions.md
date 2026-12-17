# 1. GitHub 检查与正式发行边界

> 位置：[仓库生命周期](../README.md) → GitHub Actions。普通工程反馈与正式发行是两层；任何快速检查都不是 Formal receipt。


首次在 GitHub 发布请从[第一次 Release 操作手册](github-actions/first-release.md)按顺序执行：先管理员配置与材料，后主线候选、原生验收、打标签和手动晋升。本页保留工作流模型与合同，不以流程图代替实际操作步骤。

## 1.1. 分支与 PR：共享快速入口

| 任务 | 命令或操作 | 成功判据 |
| --- | --- | --- |
| 检查 PR | `python3 -m scripts.triggers.run_ci_quick_checks quick --base <完整commit>`；新分支用 `--all` | 必需与受影响 Check 完成；不等于 full Verify/Formal |
| 下载并测试扩展包 | 从同次 quick run 下载 ZIP，校验 `.zip.sha256` 后加载解压目录 | artifact 对应目标 commit；Smoke 不替代真实观看或发行验收 |
| 准备正式候选 | 从 `refs/heads/main` 显式 dispatch `operation=prepare`，填写 `expected_commit` 与 `release_tag` | 精确主线提交的私有候选与固定交接完成；不创建或推送 tag，后续独立执行完整 Repository Verify |
| 晋升公开发行 | 原标签手动续办，已有独立 Formal 链、唯一人审授权与 `PUBLISH` | release资产摘要复核并发布；缺证/漂移立即停止 |

`.github/workflows/ci.yml` 在分支 push、`pull_request` 和手动运行时调用：

```sh
python3 -m scripts.triggers.run_ci_quick_checks quick --base <完整commit>
```

有可比较的前序 commit 时按该基线比较合同锁。新分支或手动运行没有可比较的前序 commit 时，先核对当前提交的两个合同锁，再使用 `--all`；预检失败不进入 quick。本机可用 `plan` 只查看选择，不执行检查。


```plantuml
@startuml
skinparam backgroundColor white
skinparam defaultFontName SansSerif
skinparam defaultFontSize 14
skinparam shadowing false
skinparam nodesep 40
skinparam ranksep 45
skinparam activityBackgroundColor #EAF2FF
skinparam activityBorderColor #46699A
skinparam noteBackgroundColor #F3F4F6
skinparam noteBorderColor #94A3B8
title quick CI：工程反馈，不签发 Formal
start
:S1 准备隔离环境;
note right
入口：.github/workflows/ci.yml 的隔离服务与工具准备
作用：准备临时 Redis、运行时和 Chromium
<color:#995A00><b>预期：10 分钟规划预算（按 45 分钟 workflow 上限分配；非实测/SLA）</b></color>
end note
if (环境准备成功？) then (是)
else (否：停止 workflow)
stop
endif
:S2 选闭包并冻结;
note right
入口：scripts/triggers/run_ci_quick_checks.py::main()（quick）
作用：选择常驻与受影响 Check 并冻结输入
<color:#995A00><b>预期：3 分钟规划预算（按 45 分钟 workflow 上限分配；非实测/SLA）</b></color>
end note
if (计划与输入有效？) then (是)
else (否：FAIL)
stop
endif
:S3 跑受选检查;
note right
入口：scripts/triggers/run_ci_quick_checks.py + config/engineering/module-checks.yaml
作用：执行所选命令并核对无遗漏、跳过或缺结果
<color:#995A00><b>预期：25 分钟规划预算（按 45 分钟 workflow 上限分配；非实测/SLA）</b></color>
end note
if (quick 最终 PASS？) then (是)
else (否：FAIL / BLOCKED)
stop
endif
:S4 打包扩展;
note right
入口<U+FF1A>extension<U+002F>scripts<U+002F>packaging<U+002F>package<U+002D>extension<U+002D>release<U+002E>mjs<U+3001>check<U+002D>extension<U+002D>archive<U+002E>mjs<U+3001>tests<U+002F>archive<U+002D>smoke<U+002E>mjs
作用：构建扩展 ZIP、核对归档并运行 Chromium smoke
<color:#995A00><b>预期：5 分钟规划预算（按 45 分钟 workflow 上限分配；非实测/SLA）</b></color>
end note
if (归档与 smoke 成功？) then (是)
else (否：停止 workflow)
stop
endif
:S5 上传产物;
note right
入口：.github/workflows/ci.yml 的 actions/upload-artifact
作用：仅上传校验过的 ZIP 和 checksum，保留 14 天
<color:#995A00><b>预期：2 分钟规划预算（按 45 分钟 workflow 上限分配；非实测/SLA）</b></color>
end note
stop
legend bottom
S1–S5 是 workflow 的顺序；S2–S3 是 quick 命令内部阶段。
quick 使用诊断内核收集独立问题，不等于完整 Repository Verify。
任何前置或最终结果失败均停止后续 workflow；缺必需项不称 PASS。
endlegend
@enduml
```

图中主干箭头表示同一 workflow run 的顺序调用；quick 内部使用诊断内核收集独立问题，最终结果非 PASS 时停止后续 workflow，不把它描述为逐 Check 早停。`S4` 与 `S5` 是 Quick 成功后的同 run 扩展打包/上传步骤，不是 Quick 的独立验收。实际耗时随闭包、缓存及 CI 冷启动变化；图注提供 workflow 总预算分配，不是实测样本。

| 节点 | 命令 | 成功判据 |
| --- | --- | --- |
| S1 准备隔离环境 | `.github/workflows/ci.yml` 的 setup、`pip install`、`npm ci`、Playwright 安装 | Python/Java/Node 与SQLite 临时文件、Redis 与 Chromium 就绪；缺项则 workflow 停止 |
| S2 选闭包并冻结 | `python3 -m scripts.triggers.run_ci_quick_checks quick --base <完整commit>` 或 `--all` | 常驻版本/docs，加上按变更触发的规划与受影响依赖闭包被选中；正式专属检查排除在 quick 外 |
| S3 执行受选检查 | `scripts/triggers/run_ci_quick_checks.py` 按 `config/engineering/module-checks.yaml` 执行声明命令 | 无必需 Check 被跳过或缺失；失败/缺环境时不得称 PASS |
| S4 打包扩展 | `node extension/scripts/packaging/package-extension-release.mjs`、`archive-check.mjs`、`archive-smoke.mjs` | 同次 run 的 ZIP 身份、checksum 与 Chromium smoke 匹配 |
| S5 上传产物 | GitHub `actions/upload-artifact` | 只上传 ZIP 和 checksum，14 天保留；非永久发行渠道 |

每节点时间只可作计划预算：S1 10 分钟、S2 3 分钟、S3 25 分钟、S4 5 分钟、S5 2 分钟；这是按 [`ci.yml`](../../.github/workflows/ci.yml) 的 45 分钟 workflow timeout 分配的规划预算，不是实测或 SLA。依赖冷启动、受影响检查、网络及人工下载另计；workflow 超时不能证明该预算充足。入口与边界分别见 [`ci.yml`](../../.github/workflows/ci.yml)、[`module-checks.yaml`](../../config/engineering/module-checks.yaml)、[`run_ci_quick_checks.py`](../../scripts/triggers/run_ci_quick_checks.py)。

检查仍由 `config/engineering/module-checks.yaml` 的模块命令负责，`config/engineering/module-checks.yaml` 的 `scenario_policy.ci_quick` 仅决定 CI 范围：版本与文档始终核对；规划按实际变更触发，受影响模块连同必要依赖执行编译、静态检查、业务测试及扩展构建/浏览器测试。真实发行生命周期留到标签流程，不默认导入真实词库。

快速入口保留输入冻结、缺环境 BLOCKED、测试跳过拒绝和覆盖缺口；输出固定说明 `formal_eligible=false`。托管 Linux runner 只是隔离的工程检查环境，不新增产品交付平台，也不代替 M 芯片 Mac/Podman 验收。临时 Redis 仅服务本次合成测试，不能接到用户安装。

PR 没有发布权限，不使用 `pull_request_target`、self-hosted 或发布 Environment，不上传 `tmp/`、API 原始日志、字幕正文或观看记录。Action 固定完整 commit SHA；源码不能在取得 token 后随意替换。参考 [GitHub 安全使用说明](https://docs.github.com/en/actions/reference/security/secure-use)。

### 1.1.1. 下载与加载扩展

Quick checks 成功后，同一 run 使用现有 `extension/scripts/packaging/package-extension-release.mjs` 构建并校验 ZIP，在隔离 Playwright Chromium profile 加载 service worker 和 popup，再上传 `lexiflow-chrome-extension-<完整commit>` artifact，保留 14 天。此结果是自动化加载 smoke，不是人工 Chrome 安装或正式 Release 验收。run 的 event、分支及完整 commit 必须与目标源码对应；PR run 可能对应 GitHub 合并测试 commit，而非 PR head。

Actions 网页下载的是外层 artifact ZIP；先解开它，得到内层 `lexiflow-extension-<softwareVersion>.zip` 与同名 `.zip.sha256`。可使用 `gh run download <run-id> --name lexiflow-chrome-extension-<完整commit> --dir <目录>` 直接解开外层。下载需要 GitHub 登录及仓库读取权限；过期后不能将旧下载入口承诺为永久发行。校验内层：

```sh
cd <下载目录>
shasum -a 256 -c lexiflow-extension-<softwareVersion>.zip.sha256
```

随后将内层 ZIP 解压到稳定目录；该目录根部必须有 `manifest.json`、`build-identity.json` 与运行资源。打开 `chrome://extensions`，启用开发者模式，点击“加载已解压的扩展程序”，选择这个目录，而不是外层 artifact 目录。API 仍需单独按本机安装说明运行；ZIP 不包含后端或词库。更新后替换该解压目录并在扩展管理页重新加载。

开发者可加载可信的解压扩展；ZIP 仅是 Chrome Web Store 上传格式，须经商店审核才可作为普通用户安装方式。GitHub ZIP、自签名 CRX 与自动生成的 Source code ZIP 都不是通用安装包；自托管还受企业策略约束，本项目不修改浏览器策略。参见[Chrome 分发规则](https://developer.chrome.com/docs/extensions/how-to/distribute)、[加载解压扩展](https://developer.chrome.com/docs/extensions/get-started/tutorial/hello-world#load-unpacked)及[商店上传](https://developer.chrome.com/docs/webstore/publish)。

## 1.2. 正式标签：完整验证与独立验收

`.github/workflows/release.yml` 将打标签前的私有候选准备与正式 tag 上的显式手动晋升分开。`operation=prepare` 只能从 `refs/heads/main` 手动 dispatch；`expected_commit` 必须匹配本次受保护主线 checkout 的精确提交，`release_tag` 是预期正式版本标签名，目标标签必须尚不存在。此阶段不创建或推送 tag。只在 `release-internal` 增加精确 `main` 的 Environment 部署分支策略；main ruleset 要求 PR 与现有 GitHub Actions CI 通过、review 数为 0，并禁止删除或强推。不得新增 secret，也不改变 `release-public` 的既有准入标准。托管 `source` 是单一准入 job，先确认主线来源、提交、干净源码及三段正式版本一致，再由唯一专用 Apple Silicon macOS/Podman runner 构建 JAR、扩展和 ARM64 镜像，组装真实候选并留下固定本机 handoff。

Actions 的职责止于构建和交接，不先跑开发差异报告或完整 Repository Verify。负责人在原 checkout 用现有 `prepare <request>` 生成候选，再以正式发行 Task 的 `submit --release-handoff` 送验干净提交和精确候选；正式验收主体可没有 tag，但仍绑定预期版本、`origin/main` 祖先关系、提交和精确制品摘要。独立原生 validator 负责完整 `repository-baseline`，reviewer 只读复核，`check` 只核 receipt/hash DAG。正式链通过后，使用 `python3 -m scripts.acceptance consume-candidate --submission-id <uuid> --candidate-directory <absolute>` 再次核对原候选，只有该精确主体仍匹配才创建新正式 tag；不得改写或移动既有 tag。普通代码 Task 仍使用开发报告送验，两种输入不混用。

下图只表示成功路径；任何来源、候选、验证、证据或保护前置失败均以 `FAIL` / `BLOCKED` 停止，不进入后续发布。

```plantuml
@startuml
skinparam backgroundColor white
skinparam defaultFontName SansSerif
skinparam defaultFontSize 14
skinparam shadowing false
skinparam nodesep 40
skinparam ranksep 35
skinparam activityBackgroundColor #EAF2FF
skinparam activityBorderColor #46699A
title 正式发行<U+FF1A>打标签前验收与晋升
start
:S1 主线候选准备;
:S2 原生独立验收;
:S3 消费候选打标签;
:S4 标签触发晋升;
:S5 唯一审批发布;
stop
@enduml
```

S1 是从 `refs/heads/main` 手动 dispatch `operation=prepare` 并完成私有候选准备；S2 是原 checkout 的原生 Formal，不是 Actions 自动签证。Formal 通过后，S3 运行 `consume-candidate` 重核原候选；成功后维护者显式创建并推送新 tag。随后负责人从 `refs/tags/<release_tag>` 显式 dispatch `operation=publish`，填写同一 `submission_id` 与 `PUBLISH`；workflow 核实真实 tag 与同一 submission，S4 的只读预检必须 PASS 才能进入公开 job，使用无审批的 `release-internal`；S5 在 `release-public` 获得本次唯一真实人类审批且无管理员绕过后发布。单维护者可按既定保护批准本人触发的发行，但不能代替独立自动验证或原生角色。

| 节点 | 命令或操作 | 成功判据 |
| --- | --- | --- |
| S1 主线候选准备 | workflow `operation=prepare`；本机现有 `prepare <request>` | 仅 `refs/heads/main`；精确核验 `expected_commit`、目标 `release_tag` 不存在及正式版本；私有候选、无发布凭据，不创建 tag |
| S2 独立验收候选 | `"$LEXIFLOW_RELEASE_NODE_BIN/node" ops/release/workflow/run-release-workflow.mjs formal <action> <id>` | 固定 handoff 送验；不同真实 actor 完成完整基线、只读审查及 DAG 核对，无需开发 diff |
| S3 消费候选并打标签 | `python3 -m scripts.acceptance consume-candidate --submission-id <uuid> --candidate-directory <absolute>`，成功后维护者显式创建新 tag | 重新验证同一正式主体和精确候选；既有 tag 不改动 |
| S4 标签触发晋升 | workflow `operation=publish`，ref 为 `refs/tags/<release_tag>` | 显式填写同一 `submission_id` 与 `PUBLISH`；只读预检不构建、不重新验收或发布 |
| S5 唯一审批并发布 | GitHub Environment `release-public` | 同一运行唯一真实人类审批、管理员不能绕过；批准后重核并只晋升原候选 |

内部构建和只读预检均在 `release-internal` 下显式设置 `deployment: false`，保留实际打包、验证、隔离能力和失败阻断，不创建内部 Deployment；正式公开使用 `release-public` 并保留部署记录。Actions 日志、独立验收与审查及 Gate 不隐藏、不省略。此开关不决定是否上传制品；内部候选仅本机保存，正式阶段才公开原制品。具体配置见[发行准备](github-actions/first-release/preparation.md#11-github-配置字段)。

job timeout 是单次执行上限，不是任务估时或逐次累积的发布审批预算：source 5 分钟，prepare 180 分钟，promotion-precheck 30 分钟，promotion 45 分钟。完整原生验收的执行与审阅另按本次冻结计划安排，不重复计入 Actions prepare。命令与精确参数见 [Delivery Gate](../reference/delivery-gate.md) 和[首次发行准备](github-actions/first-release/preparation.md)。

正式晋升仍须同候选制品摘要、来源与许可、干净初始化、同卷重启、初始化中断恢复和关键组件故障、真实独立 Formal 链。两代合成资料测试不替代真实候选；镜像标签、JAR/扩展内嵌身份、manifest 的 `buildIdentity`、源码摘要和 commit 必须一致。晋升只消费原候选，不重新构建或覆盖已有正式身份，不承诺任意历史数据库迁移。

## 1.3. 仓库管理员准备

1. 按[Runner 安装与管理](github-actions/first-release/preparation.md#16-runner-安装与日常管理)通过共享 Release 工具自动配置；使用唯一、独立、受控的 Mac runner，标签为 `self-hosted`、`macOS`、`ARM64`、`lexiflow-release`；该标签不能匹配多台机器。专用工作目录不得被其他 workflow 使用、清理或切换源码。不要使用日常开发目录或实际用户安装；禁止不可信 PR 和普通分支进入该宿主。公共仓库更需严格限制专用 runner 的执行来源。
2. 预装 Node.js 22、Python 与 `requirements-dev.txt`、Temurin 25、Podman Compose、Docker 兼容客户端及扩展依赖/Playwright。只使用已确认的 Podman Unix endpoint；流程不创建或更改 machine。
3. 创建 `release-internal` 和 `release-public` 两个 Environment，只允许受保护正式标签。private 无 required reviewer，仅给隔离测试能力；promotion 要求 owner 人工批准，单维护者允许本人审批，管理员 bypass 保持关闭；原生验证与审查仍按 [Harness](../../harness/agent-policy.md#冻结验证与独立性) 保持不同真实 actor。限制标签创建/移动与 workflow 修改权限；Environment 本身不是 Formal 验收。参考 [GitHub Environment 配置](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)。
4. 配置同一固定 checkout 的绝对路径 `LEXIFLOW_RELEASE_WORKSPACE` 和私有构建请求文件绝对路径 `LEXIFLOW_RELEASE_REQUEST_FILE`；工作流不在该路径执行 checkout，负责人须先在已授权的干净源码目录准备精确标签和 commit。两处 Environment 的 workspace 必须一致。在两个 Environment 配置相同的 `LEXIFLOW_RELEASE_NODE_BIN` 和验证能力变量 `LEXIFLOW_RELEASE_JAVA_HOME`、`LEXIFLOW_RELEASE_TEST_REDIS_ENDPOINT`、`LEXIFLOW_RELEASE_ARM64_DOCKER_HOST`、`LEXIFLOW_RELEASE_GRADLE_CACHE`、`LEXIFLOW_RELEASE_NPM_CACHE`；候选构建及验收不连接来源数据库，不配置 JDBC secret；仅显式离线导出时向管理命令提供隔离 SQLite 文件目标。缓存仅为构建依赖，不包含用户脚本或私有数据。
5. 在同一 OS 用户与稳定 checkout 配置真实 Codex 运行环境，确保历史 actor 元数据、Gate records 与 Verify 附件可重读。仅复制 JSON、UUID 或将原始记录上传为 Actions artifact 不满足此条件。
6. 确认上述隔离和保护后，再将 repository variable `LEXIFLOW_RELEASE_RUNNER_READY` 设为 `true`。它仅是管理员配置确认，不是测试、机器身份或独立验收证据。

发行原生角色通过[首次发行准备](github-actions/first-release/preparation.md#13-在原-checkout-完成真实独立-formal)的 `formal` 入口共用受控执行环境；既有链与同候选 runtime 输出由同环境的 `resume` 只读消费，缺 check 不会补签。Formal receipt 依赖真实原生 actor/session 元数据和固定输入附件，不能跨机器仅复制 UUID 或填写一个 PASS JSON。执行状态及缺失资源见变更状态页；实际 GitHub 配置、发布和标签操作需要单独授权。


## 1.4. 候选完整性消费

`node ops/release/workflow/run-release-build-pipeline.mjs verify /absolute/request.json` 接收 `candidateDirectory`（绝对路径）与 `candidateSha256`。入口只读核对 marker、规范 manifest、摘要 sidecar、全部制品和许可 notice，以及扩展 ZIP 内嵌身份；缺失、额外文件、非普通文件、symlink 或漂移均拒绝。返回 `scope=candidate-integrity-only`，不执行候选脚本或容器；结果不永久信任可变目录，消费前须重核实际字节。clean SNAPSHOT 可用于机制验证；正式发布还须匹配精确正式标签及独立验收报告中的同一候选摘要。


## 1.5. 真实单容器候选验收

`eng.release.candidate-runtime` 消费 `LEXIFLOW_CANDIDATE_RUNTIME_REQUEST` 指向的严格请求。请求只含 `target` 和 `podmanBindingSha256`。前者包含 `candidateDirectory` 与 `candidateSha256`，后者绑定构建时核实的 Podman socket、引擎与存储。验证时显式传入同一 `LEXIFLOW_RELEASE_ARM64_DOCKER_HOST`。固定请求由本机工作流生成，路径按干净正式软件版本派生为 `tmp/quality/release-workflow/<softwareVersion>/candidate-runtime-request.json`，不接受任意 handoff。既有版本的原始交接文件不移动、不覆盖、不删除；同版本残留仍失败关闭。

目标候选必须与干净源码完整身份一致。Check 在 Apple Silicon macOS + Podman 以唯一归属名字/卷和固定 loopback 18082运行单镜像；证明初始化、精确软件/协议/资料及扩展身份、单容器、同卷停止重启、初始化中断恢复、不兼容卷拒绝、关键组件异常与精确清理。没有真实故障观测、事实不完整或清理不确定不能 PASS。正式18080与开发18081不因此被停止；公开发行后另从真实渠道在正式端口安装及 Chrome for Testing 试跑，不把候选18082结果冒充该安装。

合成两代资料通过现有 `eng.release.lifecycle-runtime` 验证构建与运行机制。两代从首次预检到清理使用同一绑定，按各自候选摘要和资料版本逐代核验。合成资料不具备正式再分发资格，不能替代真实资料候选。API端口冲突、名字冲突、镜像不可用或未知资源均清晰失败，不自动接管、删除或放宽超时。

## 1.6. 联合消费候选与既有验收

```sh
python3 -m scripts.acceptance consume-candidate --submission-id <uuid> --candidate-directory /absolute/candidate
```

从本次完整 Formal 链的 repository-baseline 报告取得候选 Check stdout，核对附件字节、摘要、冻结输入、完整运行阶段和来源。候选摘要从证据派生，不由调用者另传。消费执行固定 Node integrity proof，末尾重读链与附件，不能补签、构建或启动容器。完整干净正式标签及来源许可仍是晋升前置；clean SNAPSHOT 不因此取得发行资格。

## 1.7. 正式候选晋升

```sh
python3 -m ops.release.workflow.promote_verified_release --submission-id <uuid> --candidate-directory /absolute/candidate
```

默认只读预检，不构建、归档、加载、推送或写 GitHub/GHCR，不需要发布凭据；通过后返回最终 Release Markdown，现有 Node `resume` 入口同时传出预览。只有显式 `--publish` 及受保护 Environment 对本次 dispatch 的人工批准才进入远端写入；重跑旧 run 不继承批准，恢复须新 dispatch 和新批准。每次写前重核固定候选、干净正式源码、tag、不可变配置、真实独立 Formal 链和许可核准；同版本不同内容拒绝。

新正式发行只晋升一份候选 `runtime-image` 到 `ghcr.io/<owner>/<repo>`，仅 `linux/arm64`。推送后匿名按 registry manifest digest 读取并确认 config ID，不能拿候选 archive hash 或 image config ID 代替 registry digest。候选、离线 image archive 和内部 marker 不作为用户附件。

Release 只上传三项自定义附件：扩展 ZIP、第三方对应源码包、`release.json`；逐项核对名称、大小与 SHA-256 后才发布。对应源码包在候选 assemble 时完成并参与验收，晋升原样复制，不在发布阶段重新构建。`release.json` 绑定软件/源码/API/SQL/资料身份、唯一镜像 digest/config/platform 和两个下载制品及全部来源对应关系。正文保留简明说明与下载入口，详细摘要只在 `release.json`，正文不作为机器输入。

正文来自精确发布提交的 `ops/release/notes/<version>.md`，从[唯一模板](../../ops/release/notes/TEMPLATE.md)填写“本版变化、两步使用、数据与限制”三个章节。“本版变化”只写用户可感知的新增、修复和变化，不重复介绍产品或罗列内部验证；前置条件写在“两步使用”内。发布器拒绝缺失、重复、空章节、占位符残留和版本不一致，人工不另写安装命令或下载章节。安装命令和真实下载链接由同一正文函数自动生成，预览与实际发布使用相同正文；命令使用明确软件版本 tag，摘要与完整身份仍在不可变 `release.json`。预览是已核验候选的正文检查，不重新构建或发布，也不以旧候选的通过记录验证新源码。

GHCR 与 Release 不具备原子事务。镜像已上传不等于发行成功；私有 package、draft、部分资产或写请求未知都保留现场，先只读查明，不盲目重复写入、删除或覆盖。同一原候选只有在远端状态确定且摘要完全一致时才可按恢复合同续办。首次 package public 设置由管理员完成，认证拉取不等于匿名拉取。[GHCR](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)、[不可变发行](https://docs.github.com/en/code-security/concepts/supply-chain-security/immutable-releases)。

凭据隔离不变：`GITHUB_TOKEN` 的 Contents/Packages write 仅在 promotion job 注入；其 Actions read 只用于核对当前运行和批准历史；`LEXIFLOW_RELEASE_CONFIG_TOKEN` 仅用作 Administration read 配置查询，固定HTTPS目的地、无重定向、不传构建子进程或日志。不以本机 token 存在替代人类批准。

## 1.8. 构建资料与本机交接

负责人先以实际 JAR 的 `ReleaseDatasetCommand export` 从已发布资料及真实 `approval-file` 导出发布 ZIP，并由实际 JAR 校验；来源词库 ZIP 不是发布格式。来源/版本/摘要未变的静态许可材料可按证据复用，旧 PASS 不能复用为新候选资格。

本机入口 `node ops/release/workflow/run-release-workflow.mjs prepare /absolute/private-request.json` 的请求含 `releaseTag`、`dataset`（`path`/`sha256`/`releaseId`/`preparationId`/`ruleId`/`sqlVersion`）、`noticesRoot`、已存在且为空的 `outputParent`、本机 Podman Unix `endpoint`。JAR、扩展、SQL、基础镜像锁和许可关联由固定源码派生，不接受任意shell或完整descriptor。新单容器验收不要求历史双镜像 previous 候选，失败恢复由目标本身真实中断与重试证明。

`prepare` 留下同版本目录的固定 `handoff.json` 与 runtime request；这些私有文件不上传。原 checkout 的真实不同原生 actor 完成 Formal 后，负责人先以 `consume-candidate` 对原始候选作最终精确复核，再创建并推送正式 tag。随后从 `refs/tags/<release_tag>` dispatch `operation=publish`，填写同一 `submission_id` 与 `PUBLISH`；workflow 核验真实 tag 与同一 submission，执行自动只读预检，再由 `release-public` 要求本次唯一人类 GitHub 审批后发布。该审批必须是唯一真实审批且无管理员绕过。运行环境和精确命令见[准备页](github-actions/first-release/preparation.md)。

## 1.9. 安装与开发隔离

使用者只复制正式 Release 正文的明确软件版本 tag 单条 run 命令，再安装启用同页扩展；不下载主 tar、镜像 tar、源码或执行初始化脚本。Podman 已安装并运行、Chrome 已安装是前置，不宣称全新机器从零两步。本机容器槽位和独立验收资源见[环境隔离](docker-release.md#15-环境隔离)；正式数据库不映射宿主。
