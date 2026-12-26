"""Plane 科研自动化 preset（零内置能力）。"""

# 科研预警类 Bot 共用的通知默认值：导师/主 PI 两级路由、24 小时升级、站内通知、频率限制。
RESEARCH_ALERT_NOTIFICATION_DEFAULTS = {
    "recipients": {"mode": "roles", "roles": ["mentor", "main_pi"], "include_owner": True},
    "escalation": {"enabled": True, "after_hours": 24, "mode": "roles", "roles": ["main_pi"]},
    "channels": {"inbox": True, "email": False, "webhook": False},
    "limits": {"daily_cap": 5, "cooldown_hours": 24},
}
