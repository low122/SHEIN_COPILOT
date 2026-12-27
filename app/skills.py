"""Filesystem-backed on-demand skills (progressive disclosure, inspired by dsh-skill).

Only a compact, sorted catalog goes into the static system prompt (KV-cache friendly).
Full workflow SOPs are loaded on demand via `load_skill` and are never pruned."""

from dataclasses import dataclass
from functools import cache
from pathlib import Path

from app.llm import Tool

SKILLS_DIR = Path(__file__).parent / "skills"


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    instructions: str


def _parse_skill(path: Path) -> Skill:
    raw = path.read_text(encoding="utf-8").strip()
    meta: dict[str, str] = {}
    body = raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            for line in parts[1].splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
            body = parts[2].strip()
    name = meta.get("name", path.stem)
    description = meta.get("description", "")
    return Skill(name=name, description=description, instructions=body)


@cache
def load_skills(skills_dir: Path = SKILLS_DIR) -> dict[str, Skill]:
    """Load all *.md skills sorted by name so catalog & enum ordering stay deterministic."""
    skills = [_parse_skill(p) for p in sorted(skills_dir.glob("*.md"))]
    return {s.name: s for s in sorted(skills, key=lambda s: s.name)}


def build_skill_catalog(names: tuple[str, ...] | None = None) -> str:
    """Compact static directory for the system prompt."""
    registry = load_skills()
    selected = [registry[n] for n in sorted(names) if n in registry] if names else list(registry.values())
    if not selected:
        return ""
    lines = [f"- {s.name}：{s.description}" for s in selected]
    return "## 按需技能（命中对应场景时先调用 load_skill 加载详细规则）\n" + "\n".join(lines)


def load_skill_tool(names: tuple[str, ...] | None = None) -> Tool:
    """Tool that returns full SOP instructions on demand (never pruned)."""
    registry = load_skills()
    allowed = tuple(sorted(names)) if names else tuple(registry.keys())

    def load_skill(name: str):
        if name not in allowed or name not in registry:
            return {"error": f"没有这个技能：{name}。可用技能：{', '.join(allowed)}"}
        skill = registry[name]
        return {"name": skill.name, "instructions": skill.instructions}

    return Tool(
        name="load_skill",
        description="按需加载指定业务场景的详细分析规则（SOP）。命中技能目录中的场景时先调用它。",
        run=load_skill,
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "enum": list(allowed), "description": "技能名称"},
            },
            "required": ["name"],
        },
    )
