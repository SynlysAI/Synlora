# Plane 自动化判定使用既有科研只读 MCP

状态：implemented
类型：bug-fix
Owner：backend/package/yuxi/services/plane_context_service.py

## 问题

自动化判定需要验证 Plane 系统授权并读取目标事实。交互式会话的 MCP 连接属于普通用户，通用聊天图也会隐式提供文件、待办和交付工具，不能作为系统运行的权限边界。

## 决策

### 实现方案

Plane 签发的 SYSTEM 上下文绑定委托用户、会话、只读端点和短期凭证。Synlora 回验签发方与完整元数据，系统运行使用专用的聊天图装配路径，仅加载 grant 已允许的科研读取工具，不注入通用中间件工具。交互式 Agent Dock 仍使用用户 MCP 连接。

## 替代方案

为 SYSTEM 另发普通 MCP 连接会引入第二套权限和凭证生命周期；只靠预设或提示词隐藏工具无法约束运行时装配。

## 后果

系统判定限定为清单声明了对应任务角色的可信预置，当前只有 `plane-alert-judge`，准入规则见 [发布 Plane 可发现的智能体清单](./2026-12-18-plane-agent-manifest.md)。有 MCP 声明时名单、目标和凭证不匹配会拒绝请求；工具装配失败不能伪装为正常判定。无需修改 v1 请求体或新增存储表。

提示词与构图走同一条边界：系统判定不挂交互式人设、文件系统约束与交付 / 写规则，见
[Plane 系统判定使用专用提示词，不挂交互式脚手架](./2026-12-07-plane-system-judge-prompt.md)。

## 验证

`test_plane_session_compat_service.py` 覆盖系统连接的准确端点、绑定 ID 与封闭工具名单。`system-tests.yml` 执行
`test_plane_automation_e2e.py`：通过真实 Synlora API 与 worker，回验本地 Plane 替身签发的上下文，拒绝普通 API
使用系统令牌或篡改授权；当替身同时公布额外读取和写入工具时，回放模型要求工具集恰为获准的读取工具，并验证实际读取结果。
该自动化检查不代替真实 Plane 工作区和实际模型的联调。
