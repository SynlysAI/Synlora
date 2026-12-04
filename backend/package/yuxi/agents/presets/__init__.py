"""预置角色定义；每个模块导出一个 PRESET。"""

from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from typing import Any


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


# Plane 自动化 preset 只能使用 grant 运行时注入的只读工具；任何内置能力都会让无人应答的
# 自动化 run 进入 interrupted，或在 Plane 治理之外产生副作用。
AUTOMATION_PRESET_PACKAGE = "plane_automation"


def _validate_automation_preset(module_name: str, preset: AgentPreset) -> None:
    """拒绝带内置能力的 Plane 自动化 preset。"""
    if not module_name.startswith(f"{AUTOMATION_PRESET_PACKAGE}."):
        return
    capabilities = {key: preset.context.get(key) for key in ("tools", "skills", "subagents") if preset.context.get(key)}
    if preset.backend_id != "ChatbotAgent" or capabilities:
        raise ValueError(f"Plane 自动化预置 Agent 不得配置内置能力或非 Chatbot 后端: {preset.slug} {capabilities}")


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
        _validate_automation_preset(module_name, preset)
        if preset.slug in presets:
            raise ValueError(f"重复的预置 Agent slug: {preset.slug}")
        presets[preset.slug] = preset
    return list(presets.values())
