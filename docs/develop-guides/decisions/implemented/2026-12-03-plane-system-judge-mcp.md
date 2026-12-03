# Plane 自动化判定使用既有科研只读 MCP

状态：implemented
类型：bug-fix
Owner：backend/package/yuxi/services/plane_context_service.py

## 问题

自动化判定需要验证 Plane 系统授权并读取目标事实。交互式会话的 MCP 连接属于普通用户，通用聊天图也会隐式提供文件、待办和交付工具，不能作为系统运行的权限边界。

## 决策

Plane 签发的 SYSTEM 上下文绑定委托用户、会话、只读端点和短期凭证。Synlora 回验签发方与完整元数据，系统运行使用专用的聊天图装配路径，仅加载 grant 已允许的科研读取工具，不注入通用中间件工具。交互式 Agent Dock 仍使用用户 MCP 连接。

## 替代方案

为 SYSTEM 另发普通 MCP 连接会引入第二套权限和凭证生命周期；只靠预设或提示词隐藏工具无法约束运行时装配。

## 后果

系统判定限定为 `plane-alert-judge`。有 MCP 声明时名单、目标和凭证不匹配会拒绝请求；工具装配失败不能伪装为正常判定。无需修改 v1 请求体或新增存储表。

## 验证

`test_plane_session_compat_service.py` 覆盖系统连接的准确端点、绑定 ID 与封闭工具名单。`test_plane_automation_e2e.py` 覆盖委托、运行幂等和取消。一棵真实 Plane 工作区内的确定性模型回放在两端真实 HTTP 和 worker 下核对允许工具集、实际读取、命中与不命中；同一链路的合成正反样例另由部署默认模型验证。
