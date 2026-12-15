# 日常更新统一走 scripts/deploy.sh

状态：implemented
类型：process
Owner：scripts/deploy.sh

## 问题

日常更新的步骤分散在部署文档里，开发 Compose 与生产 Compose 的生效方式不同（源码挂载热重载 vs 镜像重建），手工执行容易漏掉生产环境重建 api 后必须重启 web 这一步，也容易把更新打到另一套环境。

## 决策

新增 `scripts/deploy.sh` 作为日常更新的唯一入口。环境必须用位置参数显式给出：`test` 使用 `docker-compose.yml` 与 `.env`，`prod` 使用 `docker-compose.prod.yml` 与 `.env.prod`，没有默认值。`--web` 与 `--backend` 限定更新范围，都不给时前后端都更新；`--skip-pull` 部署当前检出而不执行 `git pull --ff-only`。

测试环境只执行 `up -d`：后端靠 bind mount 热重载，不重建镜像。生产环境构建镜像后 `up -d`，并在 api 可能被重建时 `restart web`。两种环境在更新前都比对源码中的 schema 版本常量与数据库 `yuxi_schema_migrations`，不一致即拒绝。

### 实现方案

脚本自身拥有参数解析、环境到 Compose 文件的映射和执行顺序。schema 版本的事实仍在 `backend/package/yuxi/storage/postgres/manager.py` 的常量与数据库版本表，脚本只读取、不复制版本号。迁移的事实仍由 `storage-migrator` 服务拥有，脚本不调用 `scripts/migrate-storage.sh`。

主链路：解析环境与范围 → 可选 `git pull --ff-only` → 读取数据库 schema 版本并与源码常量比对 → 按环境执行更新 → 轮询 `/api/system/ready`。生产环境的就绪请求走 web 反代，以同时证明 nginx 上游解析有效。

失败边界：env 文件缺失、schema 版本不一致、迁移器退出非 0、就绪超时，均以非 0 退出并打印原因。schema 不一致时不停止、不迁移任何服务。数据库还没有版本表时视为首次部署，放行并由 `up` 触发的迁移器初始化。

## 替代方案

- 照搬 Plane 仓库 `scripts/deploy.sh` 的参数形态（Caddy、admin、pnpm build）。否决：本仓库的前端由 Compose 的 web 服务托管，没有 Caddy 与 admin 应用，参数会对不上实际拓扑。
- 不传环境时默认走测试环境。否决：默认值会让生产主机上漏写环境的命令悄悄更新错目标；强制显式参数把这个错误变成立即失败。
- 在脚本内自动执行 schema 变更的停机迁移。否决：停机、备份与沙盒清场是独立的人工窗口，自动化会在没有备份的情况下停掉写入服务。

## 后果

- schema 变更的更新不能用本脚本完成，必须先按部署文档执行停机迁移，再运行本脚本。
- 测试环境改了 Python 依赖或 Dockerfile 时，本脚本不会重建镜像，需要另行 `docker compose build`。
- 生产环境的 `build api` 会使共用同一镜像的 worker 与 storage-migrator 一并被视为过期并重建。

## 验证

- `bash -n scripts/deploy.sh` 通过。
- 本地测试环境（schema 15/2 与代码一致）执行 `./scripts/deploy.sh test --skip-pull` 后 `/api/system/ready` 返回成功。
- 去掉 `--build` 后再次执行 `./scripts/deploy.sh test --skip-pull --backend`，无镜像构建、容器未重建、就绪检查通过。
- 用临时库（business=14、knowledge=2）单独调用 schema 校验，脚本以非 0 退出并指出版本差异，未停止或迁移任何服务；临时库随后删除。
- 未验证：生产环境路径（本机没有 `.env.prod`）、`--web` 单独执行。
