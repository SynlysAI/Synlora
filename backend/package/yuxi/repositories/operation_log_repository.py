"""操作审计的数据访问层。"""

import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.storage.postgres.models_business import OperationLog

# LIKE 命中行仍需逐条解析校验；同一实例的审计量很小，扫描上限足够覆盖。
INSTANCE_SCAN_LIMIT = 200


def _like_literal(value: str) -> str:
    """转义 LIKE 通配符，避免标识里的特殊字符扩大匹配范围。

    Args:
        value: 需要原样匹配的文本。

    Returns:
        可安全放进 LIKE 模式的文本（配合 ``escape="\\"`` 使用）。
    """
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class OperationLogRepository:
    """封装操作审计的读取。"""

    def __init__(self, db_session: AsyncSession):
        self.db_session = db_session

    async def latest_for_instance(self, *, operation: str, instance_id: str) -> OperationLog | None:
        """按操作类型与实例标识读取最近一条审计记录。

        ``details`` 是文本列且大量行存的是非 JSON 文本，不能在 SQL 里 cast 成 JSONB；
        这里先用 ``operation`` 与实例标识字面量 LIKE 收窄（实例标识是 UUID，不会互相包含，
        因此不依赖写入侧的 JSON 分隔符），再在 Python 里解析并校验实例标识。

        Args:
            operation: 审计操作名。
            instance_id: 写入 ``details.instance_id`` 的实例标识。

        Returns:
            最近一条匹配记录；没有时返回 ``None``。
        """
        pattern = f"%{_like_literal(str(instance_id))}%"
        rows = (
            await self.db_session.execute(
                select(OperationLog)
                .where(
                    OperationLog.operation == operation,
                    OperationLog.details.like(pattern, escape="\\"),
                )
                .order_by(OperationLog.id.desc())
                .limit(INSTANCE_SCAN_LIMIT)
            )
        ).scalars().all()
        for row in rows:
            try:
                payload = json.loads(row.details or "")
            except ValueError:
                continue
            if isinstance(payload, dict) and str(payload.get("instance_id") or "") == str(instance_id):
                return row
        return None
