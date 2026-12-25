"""预置角色定义；每个模块导出一个 PRESET。"""

from dataclasses import dataclass, field
from functools import cache
from importlib import import_module
from pathlib import Path
from typing import Any

from yuxi.agents.bot_manifest import BotDeclaration
from yuxi.agents.manifest import AgentManifest, validate_headless_agent


@dataclass(frozen=True)
class AgentPreset:
    """复用既有执行后端的角色配置。"""

    slug: str
    name: str
    description: str
    backend_id: str = "ChatbotAgent"
    context: dict[str, Any] = field(default_factory=dict)
    # Shipped earlier and now replaced. A persisted agent whose system_prompt still equals one of
    # these is upgraded on the next ensure_preset; administrator edits are left untouched.
    superseded_system_prompts: tuple[str, ...] = ()
    manifest: AgentManifest | None = None
    # Bot 声明由代码拥有：预置即官方模板，目录发布时按代码声明计算生效入口。
    bot: BotDeclaration | None = None


def get_agent_preset(slug: str) -> AgentPreset | None:
    """按 slug 读取代码拥有的预置定义。"""
    return _presets_by_slug().get(slug)


def discover_agent_presets() -> list[AgentPreset]:
    """递归发现角色，拒绝重复标识和无效定义。"""
    presets = {}
    root = Path(__file__).parent
    for path in sorted(root.rglob("*.py")):
        if path.name.startswith("_"):
            continue
        module_name = ".".join(path.relative_to(root).with_suffix("").parts)
        module = import_module(f"{__name__}.{module_name}")
        preset = module.PRESET
        if not isinstance(preset, AgentPreset):
            raise TypeError(f"{module.__name__}.PRESET 必须是 AgentPreset")
        if preset.manifest is not None and "schedule" in preset.manifest.surfaces:
            validate_headless_agent(backend_id=preset.backend_id, context=preset.context)
        if preset.bot is not None and "automation" in preset.bot.surfaces:
            validate_headless_agent(backend_id=preset.backend_id, context=preset.context)
        if preset.slug in presets:
            raise ValueError(f"重复的预置 Agent slug: {preset.slug}")
        presets[preset.slug] = preset
    return list(presets.values())


@cache
def _presets_by_slug() -> dict[str, AgentPreset]:
    """缓存代码定义；实际 Agent 配置和共享权限仍从数据库读取。"""
    return {preset.slug: preset for preset in discover_agent_presets()}
