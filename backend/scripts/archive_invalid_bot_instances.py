"""按实例 ID 安全归档失效的常驻 Bot 实例。

默认只预览；传入 ``--apply`` 才通过标准 ``archive_instance`` 用例归档。
脚本只接受 ``INVALID`` 实例，保留事项、运行、记忆与审计，不做物理删除。

用法：
    python scripts/archive_invalid_bot_instances.py \
        --instance-id <id> [--instance-id <id>] [--apply]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

APP_ROOT = Path(__file__).resolve().parents[1]
for import_path in (APP_ROOT, APP_ROOT / "package"):
    import_path_str = str(import_path)
    if import_path_str not in sys.path:
        sys.path.insert(0, import_path_str)


def load_project_env() -> None:
    """加载 API 容器内的环境变量，不覆盖部署已经注入的值。"""
    load_dotenv(APP_ROOT / ".env", override=False)
    load_dotenv(APP_ROOT.parent / ".env", override=False)
    load_dotenv(Path.cwd() / ".env", override=False)


def parse_args() -> argparse.Namespace:
    """解析需要清理的实例 ID 与是否实际写入。"""
    parser = argparse.ArgumentParser(description="归档失效的常驻 Bot 实例（默认 dry-run）")
    parser.add_argument("--instance-id", action="append", required=True, help="待归档的 Bot 实例 ID，可重复")
    parser.add_argument("--apply", action="store_true", help="实际写入；省略时只输出预览")
    return parser.parse_args()


async def archive_invalid_instances(instance_ids: list[str], *, apply: bool) -> int:
    """校验并归档指定实例，返回进程退出码。"""
    from sqlalchemy import func, select

    from yuxi.services import bot_service
    from yuxi.storage.postgres.manager import pg_manager
    from yuxi.storage.postgres.models_business import BotAutomation, BotInstance, BotItem, User

    pg_manager.initialize()
    results: list[dict[str, object]] = []
    has_error = False
    try:
        async with pg_manager.get_async_session_context() as session:
            for instance_id in dict.fromkeys(str(item).strip() for item in instance_ids):
                instance = await session.scalar(select(BotInstance).where(BotInstance.id == instance_id))
                if instance is None:
                    results.append({"instance_id": instance_id, "action": "not_found"})
                    has_error = True
                    continue
                item_count = await session.scalar(
                    select(func.count(BotItem.id)).where(BotItem.instance_id == instance.id)
                )
                automation_count = await session.scalar(
                    select(func.count(BotAutomation.id)).where(BotAutomation.instance_id == instance.id)
                )
                row: dict[str, object] = {
                    "instance_id": str(instance.id),
                    "status": instance.status,
                    "invalid_reason": instance.invalid_reason,
                    "archived": instance.archived_at is not None,
                    "items": int(item_count or 0),
                    "automations": int(automation_count or 0),
                }
                if instance.archived_at is not None:
                    row["action"] = "already_archived"
                elif instance.status != "INVALID":
                    row["action"] = "skipped_not_invalid"
                    has_error = True
                elif not apply:
                    row["action"] = "would_archive"
                else:
                    owner = await session.scalar(
                        select(User).where(User.uid == instance.owner_uid, User.is_deleted == 0)
                    )
                    if owner is None:
                        row["action"] = "skipped_owner_inactive"
                        has_error = True
                    else:
                        await bot_service.archive_instance(
                            session,
                            user=owner,
                            instance=instance,
                            payload={
                                "request_id": f"maintenance-archive-{instance.id}-{instance.revision}",
                                "revision": instance.revision,
                            },
                        )
                        row["action"] = "archived"
                        row["revision"] = int(instance.revision)
                results.append(row)
            if not apply:
                await session.rollback()
    finally:
        await pg_manager.close()
    print(json.dumps({"apply": apply, "results": results}, ensure_ascii=False, indent=2))
    return 1 if has_error else 0


def main() -> int:
    """命令行入口。"""
    load_project_env()
    args = parse_args()
    return asyncio.run(archive_invalid_instances(args.instance_id, apply=args.apply))


if __name__ == "__main__":
    raise SystemExit(main())
