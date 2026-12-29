# 常驻 Bot 主对话的 Plane 兼容读取面

状态：implemented
类型：feature
Owner：backend/server/routers/bot_compat_router.py

## 问题

Synlora 已有按当前用户隔离的常驻 Bot 主对话读取能力，但此前只暴露在
`GET /api/bots/{instance_id}/chat`。Plane Agent Dock 只使用 `/api/v1` 用户态兼容面，
不能直接复用原生路由的认证约定；由 Plane 再读取通用事项列表并自行过滤，会重复私密
会话规则，也会在分页和排序上产生第二套语义。

## 决策

### 实现方案

在 Bot v1 兼容路由增加薄的
`GET /api/v1/bots/{instance_id}/chat?limit=50`。该端点只做当前用户校验与参数校验，
直接调用既有 `bot_service.list_chat`，继续按当前用户的 `DISPATCH` 事项投影主对话，
不复制消息存储，不增加写操作，也不改变原生路由。

## 替代方案

- Plane 调用原生 `/api/bots/{instance_id}/chat`：跨过兼容面的用户态认证约定。
- Plane 读取事项列表后在 BFF 过滤：需要复制私密会话规则，分页时还要额外补页。
- 新增消息表或发送接口：当前主对话是既有事项账本的投影，两者都会形成第二套状态。

## 后果

- Plane 可沿用既有委托用户和工作区绑定校验，读取当前用户自己的 Bot 对话。
- Synlora 只增加一个只读兼容端点；旧客户端和原生 Web 行为不变。
- 读取结果仍只包含本人发起的派发轮次，不包含其他成员、自动化或隐藏运行内容。

## 验证

- `test/unit/routers/test_bot_router_boundaries.py`：兼容路由把当前用户、实例与 limit
  原样交给 `bot_service.list_chat`。
- `test/integration/api/test_bot_chat_api.py`：真实 HTTP 下原生与 v1 兼容端点都只返回
  当前成员自己的派发轮次；另一成员读取同一实例返回 `404 bot_instance_not_found`。
- Plane `test_resident_bots.py` 与 `test_bot_runtime_overview.py`：BFF 只转发有效绑定，
  拒绝未绑定实例，并调用 `/api/v1/bots/{instance_id}/chat`。
