# 工具结果淘汰阈值成为智能体配置项

状态：implemented
类型：feature
Owner：backend/package/yuxi/agents/context.py

## 问题

文件系统中间件在工具返回时判断结果长度：文本超过阈值就写入当前 Workdir 的 `outputs/large_tool_results/`，模型只收到首尾预览和文件路径。该阈值只有代码默认值 3 × 1024 token（按约 4 字符折算 1 token，即 12,288 字符），管理员无法按智能体调整。Plane 统一 MCP 的列表工具把每页装到约 21,000 字符，并以单行 JSON 返回，默认一页即超过阈值：预览只截取该行前 1000 个字符，约等于第一条记录；`read_file` 的续读偏移按行计算，同一行的后半部分无法通过分页读取，模型要先用 `execute` 重新排版才能取回整页。

## 决策

### 实现方案

`BaseContext` 声明 `tool_token_limit` 字段，单位 K，默认 3，`auth` 为 `admin`。字段的保存结构、配置页可配置项、按角色的写入过滤和运行时装载全部沿用 Context 字段机制，前端数值输入按后端下发的类型渲染。主智能体与子智能体构图读取 `context.tool_token_limit` 并乘以 1024 传给 `create_agent_filesystem_middleware`，各自使用自己的配置。运行清单的 `limits` 包含 `tool_token_limit`，记录每次 Run 实际生效的淘汰阈值。

### 边界

不改变阈值换算方式、落盘目录和预览格式；不改变 Plane 工具的返回内容；不引入数值范围校验。

## 替代方案

- 保持代码默认值：管理员无法按智能体调整，Plane 列表页继续被淘汰。
- 把 Plane 工具加入淘汰豁免清单：结果直接进入上下文，但更大的结果没有任何保护，其他工具的大结果问题仍在。
- 在 Plane 侧精简列表字段并输出多行 JSON：从源头减少 token，并恢复 `read_file` 的分页能力；需要修改 Plane 契约并兼容其他调用方，作为后续方向单独决策。

## 后果

调大阈值后，原本被淘汰的工具结果直接进入模型上下文，单次结果最大可达阈值 × 1024 × 4 字符；阈值取 6 时为 24,576 字符，覆盖 Plane 单页 24,000 字符的上限。deepagents 的 `read_file` 用同一阈值作为单次返回上限，调大后单次读取返回更多内容。字段没有范围校验，与现有数值类配置字段一致：`0` 使淘汰失效，负数使所有工具结果都被淘汰，字符串使工具调用抛出 `TypeError`；字段说明要求填写正整数。

## 验证

用 `synlora-yuxi-api:0.7.3` 镜像启动一次性容器并挂载改动后的 `backend/package` 与 `backend/test`，执行 `python -m pytest test/unit/agents/test_context_auth.py test/unit/agents/test_summary_graph_config.py test/unit/services/test_agent_run_manifest_service.py test/unit/backends/test_sandbox_backends.py -m "not slow"`，148 项通过；完整 `test/unit -m "not slow"` 为 2669 项中 2662 通过、58 跳过、1 失败，失败项 `test_builtin_discovery.py::test_builtin_skill_tool_dependencies_resolve` 在镜像内改动前的代码上同样失败，与本决定无关。

负向主张：只挂载 `backend/test`、使用镜像内改动前的代码运行同一批单测，13 项失败且原因与改动一一对应——字段未声明导致已保存配置比对失败（4 项）、管理员可配置项缺少 `tool_token_limit`（1 项）、构图仍使用默认值 `3072 != 6144`（2 项）、运行清单缺少 `tool_token_limit` 键（6 项）。

用内存假后端的一次性脚本调用 `create_agent_filesystem_middleware`：阈值取 6 时 24,576 字符的结果保持原样、24,577 字符的结果被淘汰；取 0 时任何结果都不淘汰；取 -1 时任何结果都被淘汰；取字符串 `"6"` 时中间件抛出 `TypeError`。

`python3 scripts/verify_engineering_contracts.py` 与其自测通过；`ruff check` 和 `ruff format --check`（0.16.4）对改动文件通过；文档构建（`cd docs && pnpm run build`）通过；`git diff --check` 通过。

未执行：`integration` 与 `E2E`。本机只有生产栈，没有测试用 Compose 拓扑；两处真实 HTTP 集成测试已加入 `tool_token_limit` 的断言，留待具备测试拓扑的环境运行。
