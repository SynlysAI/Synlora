"""常驻 Bot 的稳定错误码与异常。"""

from __future__ import annotations

from typing import Any

# 协议错误码到 HTTP 状态的固定映射；客户端按 code 处理，不解析 message。
ERROR_STATUS: dict[str, int] = {
    "bot_not_found": 404,
    "bot_instance_not_found": 404,
    "bot_workspace_not_found": 404,
    "bot_instance_invalid": 409,
    "bot_instance_pending_binding": 409,
    "bot_instance_archived": 409,
    "bot_not_askable": 403,
    "bot_item_not_found": 404,
    "bot_item_already_closed": 409,
    "bot_decision_forbidden": 403,
    "bot_decision_expired": 409,
    "bot_decision_already_answered": 409,
    "bot_run_busy": 429,
    # Plane 实例并发授权超限：瞬时冲突，可重试，不把事项收敛为 failed。
    "bot_grant_in_flight": 409,
    "bot_run_not_found": 404,
    "bot_unattended_not_approved": 403,
    "bot_quota_exceeded": 429,
    "bot_automation_invalid": 422,
    "bot_memory_forbidden": 403,
    "bot_manifest_invalid": 422,
    "bot_avatar_unknown": 422,
    "bot_avatar_invalid": 422,
    "bot_avatar_upload_failed": 502,
    "bot_name_conflict": 409,
    "bot_definition_invalid": 422,
    "bot_draft_not_found": 404,
    "bot_request_conflict": 409,
    "plane_authorize_denied": 403,
    "plane_account_not_linked": 409,
    "plane_unavailable": 503,
    # M1 扩展：总开关关闭、管理动作越权与通用请求校验。
    "bot_disabled": 404,
    "bot_forbidden": 403,
    "bot_invalid_request": 422,
    "bot_revision_conflict": 409,
    "bot_binding_revision_conflict": 409,
    "bot_binding_state_conflict": 409,
    "bot_binding_command_required": 409,
    "bot_workspace_operation_in_progress": 409,
    "bot_workspace_instance_exists": 409,
    "bot_workspace_feature_disabled": 409,
    "bot_workspace_conflict": 409,
    "bot_plane_binding_required": 409,
    "bot_plane_context_missing": 409,
    "plane_workspace_required": 422,
    # 可见范围治理：范围请求非法、需审批、审批不存在或已裁决、快照过期且无法复核。
    "bot_scope_invalid": 422,
    "bot_scope_approval_not_found": 404,
    "bot_scope_approval_decided": 409,
    "bot_scope_unverified": 503,
    # M3 协作执行：目录/适配器/强制规则、提案接受与异步执行。
    "bot_collaboration_invalid_request": 422,
    "bot_collaboration_capability_unavailable": 409,
    "bot_collaboration_capability_denied": 403,
    "bot_collaboration_scope_denied": 403,
    "bot_collaboration_target_denied": 403,
    "bot_collaboration_target_not_allowed": 422,
    "bot_collaboration_delivery_not_allowed": 422,
    "bot_collaboration_instance_not_bound": 403,
    "bot_collaboration_domain_permission_denied": 403,
    "bot_collaboration_delivery_unverified": 409,
    "bot_collaboration_protocol_unsupported": 409,
    "bot_collaboration_adapter_missing": 409,
    "bot_collaboration_rule_missing": 409,
    "bot_collaboration_catalog_unavailable": 503,
    "bot_collaboration_target_changed": 409,
    "bot_collaboration_delivery_busy": 409,
    "bot_collaboration_delivery_unavailable": 503,
    "bot_collaboration_proposal_not_found": 404,
    "bot_collaboration_proposal_invalid": 409,
    "bot_collaboration_proposal_not_executable": 409,
    "bot_collaboration_proposal_expired": 409,
    "bot_collaboration_confirmation_required": 409,
    "bot_collaboration_request_conflict": 409,
    "bot_collaboration_unavailable": 503,
    "bot_execution_attempt_not_found": 404,
    # M4-C 无人值守写入批准：平台管理员权限、批准不存在与能力禁止无人值守。
    "bot_collaboration_admin_required": 403,
    "bot_collaboration_approval_not_found": 404,
    "bot_collaboration_unattended_forbidden": 422,
    # M4 持续协作事实层：Thread、Run 关联、发现与业务决定。
    "bot_thread_not_found": 404,
    "bot_thread_conflict": 409,
    "bot_run_link_conflict": 409,
    "bot_finding_evidence_required": 422,
    "bot_finding_conflict": 409,
    "bot_decision_not_found": 404,
    "bot_decision_not_executable": 409,
    "bot_decision_already_resolved": 409,
    "bot_decision_revision_conflict": 409,
    "bot_decision_already_pending": 409,
    "bot_decision_conflict": 409,
    # M4-B 自动化事件快照、检查点与增量补查。
    "bot_event_snapshot_conflict": 409,
    "bot_checkpoint_conflict": 409,
    # M4-D 策略迁移：固定自动化种类与四处看看开关已停止新建。
    "bot_automation_kind_retired": 422,
    "bot_setting_retired": 422,
}


class BotError(Exception):
    """Bot 协议错误；``code`` 稳定，``message`` 面向用户。

    Args:
        code: 协议错误码。
        message: 面向用户的说明，不含凭据。
        details: 可选的补充字段（如授权拒绝原因）。
        status_code: 可选的 HTTP 状态覆盖；运行层的业务错误沿用上游状态。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        status_code: int | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = int(status_code) if status_code else ERROR_STATUS.get(code, 400)
        self.details = details or {}

    def to_payload(self) -> dict[str, Any]:
        """返回协议统一的错误响应体。"""
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            payload.update(self.details)
        return payload


class BotStartFailed(BotError):
    """运行创建失败：事项已按 ``failed`` 收敛并提交，调用方可返回事项而不是只抛错。

    Args:
        code: 稳定错误码。
        message: 面向用户的说明，不含凭据。
        item: 已关闭的事项；同一 ``request_id`` 重放会返回它。
        details: 可选的补充字段。
        status_code: 可选的 HTTP 状态覆盖。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        item: Any,
        details: dict[str, Any] | None = None,
        status_code: int | None = None,
    ):
        super().__init__(code, message, details=details, status_code=status_code)
        self.item = item
