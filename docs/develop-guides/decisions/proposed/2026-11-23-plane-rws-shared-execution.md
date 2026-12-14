# 以 yuxi Sandbox 实现 Plane RWS 共享工作区执行

状态：proposed
类型：feature
Owner：backend/package/yuxi/services/plane_rws_runtime.py

## 问题

Plane 兼容层（[2026-11-19 主提案](./2026-11-19-plane-compat-layer.md)）只剩余
`POST /api/v1/research/rws-runs` 一个 503 占位：Plane BFF 持服务凭证提交一个由
Plane 签发的 WorkspaceAgentRun（run_id + 短期 token + 固定 argv），Synlora 必须在
与 Plane 共享的 WorkingCopy 上执行并把回执交回 Plane。老平台（Synlora-main）的
实现依赖本机 Docker 执行器与 MongoDB 回执集合；yuxi 的执行基础设施是
sandbox-provisioner + 一次性 Sandbox 容器，且不允许普通 Service 接触宿主路径。

## 提案

按老平台口径闭合一次共享执行：Plane `verify` 复验绑定（含 `run.execute` 能力）
→ Runner `binding.execution-start` → `binding.resolve`（解析 WorkingCopy 宿主路径）
→ `assets.materialize`（只读资产）→ 共享 Sandbox 执行（每 2s 轮询 `binding.resolve`
监测撤销）→ 容器删除确认 → `binding.execution-finish` → Plane `finalize`（回执、
候选改动与 PR）→ `plane_rws_runs` 回执落库（schema v13）。短期 token 只在内存中
传递，不落库、不写日志；任何一步失败 fail-closed，绝不回落个人工作区。

### 实现方案

| 模块 | 职责 |
|---|---|
| `server/routers/plane_compat_router.py` | `/v1/research/rws-runs` 端点：服务凭证（403）、RWS 三项配置齐备检查（503）、请求体边界校验（run_id 契约正则、argv 非空、timeout 有限正数、cwd 相对路径）、`PlaneRwsRuntimeError` → 502 |
| `package/yuxi/services/plane_rws_runtime.py` | `PlaneRwsRuntime` 编排（verify/resolve/materialize/监测/清理确认/finalize，取消安全）与 `PlaneRwsRunService`（回执持久化事务 Owner） |
| `package/yuxi/agents/backends/sandbox/shared_executor.py` | 一次性共享 Sandbox 执行器：经 provisioner 创建（挂载请求）、脚本注入（shlex 全引用、stdin 关闭、输出尾部 64KiB、PIPESTATUS 精确退出码）、轮询完成、deadline 终止、`confirm_stopped` 删除确认 |
| `docker/sandbox_provisioner/app.py` | `CreateSandboxRequest.shared_mounts`：宿主路径必须在允许根（`DOCKER_SHARED_ROOT_HOST_PATH`，挂载于 `/app/shared-root` 只读视图）内、真实目录、逐层 no-follow 校验；绑定到固定容器路径 `/workspace`（rw）与 `/assets`（ro）；容器用户对齐 WorkingCopy 属主 uid/gid（root 属主维持默认非 root 用户）；共享 Sandbox 使用 internal 网络；storage-mode=shared 与 persistent/ephemeral 互不复用 |
| `package/yuxi/repositories/plane_rws_run_repository.py` + `models_business.py` + `manager.py` | `plane_rws_runs` 回执表（business schema v12→v13，按 run_id 幂等 upsert，不含 token） |
| `docker-compose.yml`、`docker-compose.prod.yml` + `.env.template` | 开发与生产 Compose 同样为 provisioner 挂载 `SANDBOX_SHARED_ROOT_HOST_PATH`（默认 `/dev/null` 占位）并传 `DOCKER_SHARED_ROOT_HOST_PATH`；api/worker 经各自的环境文件读取 `PLANE_RWS_API_URL` / `PLANE_RWS_RUNNER_URL` / `PLANE_RWS_RUNNER_TOKEN` |

关键语义决策：

- **宿主路径的 owning filesystem boundary 在 provisioner**：运行时服务只把 Runner
  签发的路径原样转交，不在 api/worker 进程解析；provisioner 在只读视图内逐层
  no-follow 校验并拒绝允许根之外的路径。api/worker 不挂载 Runner 数据目录。
- **执行保真**：argv 经 shlex 写入一次性脚本由 `bash` 执行，stdin 关闭
  （`</dev/null`，命令读 stdin 得 EOF），合并输出保留尾部 64KiB，退出码取
  `PIPESTATUS[0]`；不经交互式终端捕获，输出无 PTY 失真。
- **终止以容器删除为准**：deadline 由执行器持有，超时取消轮询后由
  `confirm_stopped` 删除容器（SIGTERM→SIGKILL）保证进程终止；清理失败时不向
  Runner 发 `binding.execution-finish`（目录占用保留，fail-closed）。
- **失败也 finalize**：沙箱创建失败或命令非零退出仍以 `exit_status=1` finalize，
  Plane 侧 run 收敛为 FAILED 并释放租约（老平台口径）；仅运行时异常（绑定失效、
  Runner 不可达）返回 502 且不落回执。
- **known deviation**：超时路径不提供部分输出（老平台经 Docker 日志可得尾部）；
  输出截断不落 spill 文件。

## 替代方案

- **在 yuxi 内再实现一个本机 Docker 执行器**（老平台 `DockerCodeExecutor` 形态）：
  绕过 provisioner 会形成第二套容器生命周期与宿主路径边界，破坏既有不变量。
- **经 agent 沙盒（用户 Workdir）承载共享执行**：共享 WorkingCopy 不是任何用户的
  UserWorkspace，挂载语义（工作副本 rw + 资产 ro + 断网 + uid 对齐）无法表达。
- **持久化执行状态机（执行中行 + 恢复器）**：崩溃后恢复需要短期 token，而 token
  不允许落库；Runner 的 execution 占用本身即持久事实，api 崩溃由 uvicorn 取消
  路径清理，残余容器由 provisioner idle reaper 兜底回收。

## 验收标准

| 验收主张 | 失败面 | 语义 Owner | 直接证据 / 命令 | 负向案例 | 当前结果 |
|---|---|---|---|---|---|
| 共享挂载路径必须位于允许根内且为真实目录 | 越权宿主目录被挂入沙盒 | sandbox_provisioner/app.py | unit: test_normalize_shared_mount_path_rejects_invalid_paths、test_docker_create_shared_mounts_reject_path_outside_root、…_reject_symlinked_workspace | 根外路径/`..`/symlink → 400 或 ValueError | Passed |
| 共享 Sandbox 只持有 WorkingCopy rw 与 assets ro | 挂载面扩大 | sandbox_provisioner/app.py | unit: test_docker_create_binds_shared_workspace_and_assets；冒烟：/assets 写入被拒（Read-only file system） | storage-mode 不匹配容器拒绝复用 → ValueError | Passed |
| 容器用户对齐 WorkingCopy 属主 | 共享目录写失败或越权写 | sandbox_provisioner/app.py | 冒烟：宿主文件 owner=10001（Runner uid）；unit: USER_UID/USER_GID 断言 | root 属主维持默认 1000 | Inspected |
| 共享 Sandbox 无外部网络 | 逃逸到宿主内网服务 | sandbox_provisioner/app.py | 冒烟：`ip route` 仅子网路由、无默认路由 | internal 网络不匹配 → RuntimeError | Inspected |
| argv/输出/退出码保真 | 回执内容失真 | shared_executor.py | unit: test_execute_runs_argv_with_script_poll_and_tail_output；冒烟：tab/中文/多行输出逐字节一致、exit=0、PIPESTATUS | cwd 逃逸/绝对路径 → ValueError；空 argv → 422 | Passed |
| deadline 终止并保证容器回收 | 命令超时后仍占用共享目录 | shared_executor.py | unit: test_execute_deadline_exceeded_returns_timed_out、test_confirm_stopped_raises_when_delete_fails；冒烟：sleep 60/timeout 5 → timed_out 且容器删除 | 删除失败 → 不发 execution-finish | Passed |
| 撤销监测 2s 轮询并在清理确认后收尾 | 撤销后继续写共享目录 | plane_rws_runtime.py | unit: test_revoked_binding_stops_execution_and_confirms_cleanup、test_cancellation_waits_for_container_cleanup_before_releasing_pin | 撤销 → 执行取消 + execution-finish，无 finalize | Passed |
| Plane 复验与能力检查先于一切副作用 | 伪造绑定直达 Runner/沙盒 | plane_rws_runtime.py | unit: test_invalid_plane_binding_never_reaches_sandbox、test_capability_mismatch_is_rejected_before_runner_calls | verify 401/能力缺失 → 502，无 Runner 调用 | Passed |
| 失败 run 仍 finalize（exit_status=1） | Plane 侧 run 悬挂 | plane_rws_runtime.py | unit: test_failed_run_still_finalizes_and_confirms_cleanup | 运行时异常 → 502 且不 finalize | Passed |
| token 不进回执/日志 | 短期令牌泄漏 | plane_rws_runtime.py | unit: TOKEN not in result；集成：响应与 plane_rws_runs 行均无 token | — | Passed |
| schema v12→v13 存量升级幂等 | 已部署库无法启动 | manager + storage_migration | 集成：test_plane_compat_schema_upgrade_is_idempotent[None/9/10/11/12]；unit: test_storage_migration 全量 | 非支持版本拒绝 | Passed |
| rws-runs 真实 HTTP + PG 闭环 | mock 掩盖路由/持久化 | plane_compat_router | 集成：test_plane_rws_runs_http_receipt_round_trip（403/503/422/200、重放覆盖同一行、失败不落回执） | 错误凭证 403；未配置 503 | Passed |
| 生产与开发 Compose 为 provisioner 解析出相同的 `/app/shared-root` 只读挂载与 `DOCKER_SHARED_ROOT_HOST_PATH` | 生产配置了 `SANDBOX_SHARED_ROOT_HOST_PATH` 仍被显式拒绝 | docker-compose.prod.yml + docker-compose.yml | 用同一组临时假凭据对两份 Compose 执行 `docker compose config --format json`，按未配置与已配置两种取值比较 provisioner 的 `volumes` 与 `environment`；同时比较改动前后的生产 Compose，其余服务解析结果不变 | 改动前的生产 Compose 解析结果缺该挂载与环境变量 | Passed |
| 真实 Runner/Plane 联调 | 契约形状偏差 | plane_rws_runtime.py | 待 Runner 对 yuxi 容器可达后执行（见风险） | — | Not run |

## 风险

- **Runner 可达性（当前联调阻塞）**：宿主 Runner 只发布在 `127.0.0.1:8008`，
  yuxi api 容器经 host-gateway 实测不可达（老平台 backend 为 host 网络）。需在
  Plane 侧放开端口发布、或将 yuxi api 容器接入 `plane_dev_env` 网络改用
  `http://rws-runner:8008`；代码侧 URL 走配置，不受影响。
- **api 进程被 SIGKILL**：`execution-start` 后强杀会留下 Runner 的持久执行占用
  （`binding.execution-finish` 无法补发，token 不落库），需人工清理 Runner 状态；
  残余 Sandbox 由 provisioner idle reaper 回收。优雅停机（SIGTERM）经取消路径
  正常收尾，但受 uvicorn 5s graceful 窗口约束。
- **宿主允许根配置错误**：`SANDBOX_SHARED_ROOT_HOST_PATH` 与 Runner 的
  `RWS_RUNNER_PUBLIC_ROOT` 不一致时，共享挂载请求会因路径在允许根之外被 400
  拒绝（fail-closed，不产生错误挂载）。
- **内存型/K8s provisioner backend**：共享挂载请求被 HTTP 层显式拒绝（400），
  运行收敛为 FAILED run（exit_status=1）而非 502。
