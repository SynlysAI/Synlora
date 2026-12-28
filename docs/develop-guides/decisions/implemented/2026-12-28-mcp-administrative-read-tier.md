# MCP 行政项目只读档位与 GFZ 巡检模板

状态：implemented
类型：feature
Owner：backend/package/yuxi/agents/bot_manifest.py
日期：2026-12-28

## 问题

Plane 统一 MCP 已把 `administrative.read` 登记为行政项目只读档位，用于展开行政项目、任务、上下文、资源与文件读取工具。Synlora 的 Bot 声明与自建草稿仍按旧档位词表校验，会把声明该档位的草稿判为未登记档位。缺少获准无值守运行的官方模板时，即使档位可以解析，用户仍需平台管理员手工批准自建 Bot 的自动化。

## 决策

### 实现方案

1. `yuxi.agents.bot_manifest.BOT_TOOL_TIERS` 登记 `administrative.read`，与 Plane 的 `plane.mcp.bot_tiers.BOT_TOOL_TIERS` 保持同名。Synlora 只负责声明层词表校验；实际工具展开、工作区授权和收窄仍由 Plane 在 `authorize-run` 中完成。
2. 新增可信预置模板 `plane-gfz-patrol`。它同时发布对话/定时声明的派发与自动化入口，声明 `administrative.read`、`findings` 结果和每日 09:00（Asia/Shanghai）默认周期；`administrative.gfz_patrol` 是保留业务角色，使该类自动化必须接入 Plane 工作区。自动化默认仍不启用，由用户或 MCP 显式创建。
3. 模板参数限定行政项目巡检范围：项目名称筛选、停滞回看天数、逾期宽限天数、最多项目数与每项目任务上限。人设只使用行政项目读取工具，不调用只描述科研链的 `plane_get_workspace_tree`，也不执行任何写操作。
4. 模板保留 `unattended_approved` 作为可信预置的发布输入；目录仍按既有无人值守合规检查计算 `automation_state`，不把声明本身当成已启用自动化。

## 替代方案

- 只在 Plane 侧登记档位：Synlora 会拒绝自建草稿和模板声明，无法完成创建。
- 要求每个用户提交自建草稿并等待管理员批准：创建链路可用，但 GFZ 巡检无法直接启用定时自动化。
- 复用 `research.read`：该档位只展开科研工具，无法读取行政项目任务。
- 把行政读取并入 `workspace.read`：会让现有只读 Bot 隐含获得行政项目数据权限，扩大既有授权语义，不采用。

## 后果

- 已具备 Bot 权限的统一 MCP 连接可以列出并创建 `plane-gfz-patrol`，并在通过 Plane 权限检查后创建定时自动化。
- 自建 Bot 也可以声明 `administrative.read`，但无值守自动化仍需平台管理员批准；官方 GFZ 模板不需要额外自建审批。
- 该档位的实际数据边界仍由 Plane 的成员资格、行政项目可见性和每次运行签发的只读 MCP 连接共同执行；Synlora 的档位词表不授予权限。

## 验证

- `backend/test/unit/services/test_bot_draft_service.py` 验证自建草稿接受 `administrative.read`。
- `backend/test/unit/agents/test_builtin_discovery.py` 验证 GFZ 预置的档位、入口、周期与参数表。
- `backend/test/unit/repositories/test_agent_repository_deep_research.py` 验证新预置能随启动发现落库。
