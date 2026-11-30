"""Plane RWS 共享执行回执的数据访问。"""

from __future__ import annotations

from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.storage.postgres.models_business import PlaneRwsRun


class PlaneRwsRunRepository:
    """封装 plane_rws_runs 回执的幂等写入。"""

    _PROJECTION_COLUMNS = (
        "study_id",
        "working_copy_id",
        "grant_id",
        "branch",
        "execution_workspace",
        "execution_assets",
        "ok",
        "content",
        "changed_paths",
        "outputs",
        "plane_receipt",
    )

    def __init__(self, db_session: AsyncSession):
        self.db_session = db_session

    async def upsert(self, projection: dict[str, Any]) -> PlaneRwsRun:
        """按 run_id 幂等写入回执；同一 run 的重复投影覆盖旧值。"""
        values = {column: projection.get(column) for column in self._PROJECTION_COLUMNS}
        values["run_id"] = projection["run_id"]
        statement = (
            insert(PlaneRwsRun)
            .values(**values)
            .on_conflict_do_update(
                index_elements=[PlaneRwsRun.run_id],
                set_={column: values[column] for column in self._PROJECTION_COLUMNS},
            )
        )
        await self.db_session.execute(statement)
        await self.db_session.flush()
        return await self.db_session.get(PlaneRwsRun, projection["run_id"])
