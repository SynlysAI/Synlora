# Synlora 发布检查与依赖安装修复

状态：implemented
类型：bug-fix
Owner：.github/workflows/dependency-audit.yml

## 问题

Yuxi PR #10 的发布契约仍读取已经退役的 Pages 工作流。后端锁文件记录区域镜像的下载地址，导致远端单测及运行链路未进入测试。后端、Web 和 Docs 另有审计阻断项。

## 决策

### 实现方案

发布契约覆盖现役工作流，文档站部署不属于此分支的发布门禁。后端锁文件记录官方 PyPI 发布物，CI 安装与 API 镜像构建都拒绝过期的锁文件。CI 在已安装环境中执行单测，不再隐式同步依赖。Sandbox provisioner 同样使用默认 PyPI 源。

后端、CLI、Web 和 Docs 的清单、锁文件及 pnpm overrides 分别拥有实际依赖解析。依赖升级仅针对审计阻断及其必须联动的依赖；现有审计阈值和负向样例保持不变。

运行链路的业务迁移测试查验 PostgreSQL 中的当前版本和交付表，覆盖从版本 13 升级。Durable Task 的 HTTP 测试自行注册临时 embedding 模型元数据，保留真实知识库创建、worker 解析和文件回读，不需要外部模型凭据。

## 替代方案

恢复 Pages 会重新引入已退役的部署入口。仅覆盖 CI 镜像参数不会替换锁文件记录的下载地址。全量升级会扩大运行时回归面。

## 后果

从空缓存安装依赖时需要访问 PyPI 和发行文件 CDN。Python 依赖、Docs 生产依赖没有审计告警；Web 仍有 `js-yaml` 中危（`GHSA-r3ph-w7gj-g6xm`）和 KaTeX 低危（`GHSA-238p-pmpm-9mq7`），未达到现有门禁的高危阈值。

## 验证

- 工程契约与发布边界单测拒绝删除现役 tag 触发、恢复 CLI 自动发布和取消锁定安装。
- 使用官方 registry 运行 `make audit-dependencies` 和 `make audit-licenses`；Python 和 Node 漏洞样例仍被拒绝。
- 空缓存锁定安装、Python 3.13 单测、CLI 单测、API、sandbox provisioner 和 MinIO 的冷构建通过。Web lint、单测与生产构建及 Docs 构建通过；实际浏览器检查聊天 Markdown 组件的语义 DOM。
- 两组系统测试的运行步骤在隔离 Compose 上验证，包括迁移、Durable Task、确定性 Agent 回放和沙盒隔离。运行链路使用已有的同版本 MinIO 镜像；冷构建独立完成。没有重跑原历史 PR 的 GitHub Actions。
