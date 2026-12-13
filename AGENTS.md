# LexiFlow Agent 工程规则

先读 [Harness 导航](harness/README.md)，按本轮任务选择工程流程和必读规则。原始诉求与采纳决定见[需求记录](planning/requirements.md)。长期规范在 `openspec/specs/`，本机变更草稿在 `openspec/changes/`。

## 护栏

- 每次汇报先读并执行 $feipi-interaction-review-output 的 SKILL.md。
- 中文沟通；标识符、命令、路径、API 用英文。
- 先定位、按需读取；不覆盖或回滚他人改动。
- 不提交密钥、token、真实字幕、观看历史、模型输入输出或本地运行数据。
- 非平凡产品、agent、harness、gate 或跨模块变更先创建或复用 `openspec/changes/<id>/`。
- LexiFlow 的人类工程规则在 `AGENTS.md` 与 `harness/*.md`；共享工程配置在 `config/engineering/`，固定协议归代码；客户端不复制规则。
- 开发期全仓无历史兼容，仅最新逻辑/SQL；结构变更重建重导，边界见 Harness。

## 架构约束

- 产品后端只用 Java 25；Spring Boot 仅限 `backend/product/api/`、`backend/product/adapters/`。Python 限 `scripts/`、`harness/`、Gate、生成器、审计，禁承载产品业务。
- Modular Monolith；唯一 `:api` 与 `@SpringBootApplication`，统一装配 HTTP 和未来后台任务；不建产品 worker 进程，不按运行方式划分业务。
- 依赖由组合根指向 application，再指向 domain/ports；domain 不依赖 HTTP、数据库、缓存或具体模型 Provider。
- 模块不得直接读写其他 Domain 拥有的数据；跨模块只通过公开 contract。
- Chrome Extension 保持薄；本机显式偏好不上传、不用于推断熟悉度，无账号或同步；领域归属及适配器边界按 Harness 任务表加载。
- 英文不等后端；观看仅用已发布资料，禁用模型（含补全/预取）；模型仅第三阶段事后分析，校验发布供后续观看。
- SQLite 是唯一事实存储；已发布词库 SQLite 只读，显式本机偏好使用独立可写 SQLite；Redis、浏览器缓存和投影均可重建。API 缺库即拒绝，不隐式建库或清库。

## 验证与 Git

- 开发自检、完整 Verify、Stop 与正式验收按 [Harness 执行边界](harness/README.md#执行边界) 执行。
- `scripts/` 与阶段工具的归属和复用边界见 [Harness](harness/README.md#脚本与开发数据)。
- Git 交付按 [默认交付与停点](harness/agent-policy.md#git-交付) 执行。
