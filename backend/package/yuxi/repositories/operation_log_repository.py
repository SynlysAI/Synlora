"""操作审计的数据访问层。"""

from sqlalchemy import cast, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.storage.postgres.models_business import OperationLog


class OperationLogRepository:
    """封装操作审计的读取。"""

    def __init__(self, db_session: AsyncSession):
        self.db_session = db_session

    async def latest_for_instance(self, *, operation: str, instance_id: str) -> OperationLog | None:
        """按操作类型与实例标识读取最近一条审计记录。

        Args:
            operation: 审计操作名。
            instance_id: 写入 ``details.instance_id`` 的实例标识。

        Returns:
            最近一条匹配记录；没有时返回 ``None``。
        """
        result = await self.db_session.execute(
            select(OperationLog)
            .where(
                OperationLog.operation == operation,
                cast(OperationLog.details, JSONB)["instance_id"].astext == str(instance_id),
            )
            .order_by(OperationLog.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()
