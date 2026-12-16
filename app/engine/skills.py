"""Skills: complex tasks the OS has done successfully, saved as reusable templates.

A skill is the same step language the planner writes, with blanks ({{param}})
for the details of a request. Running a skill needs no planning, so a small
model can repeat complex tasks quickly and reliably.
"""
import json
import re
from datetime import datetime

from .config import DATA

PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z_]\w*)\s*\}\}")
STEP_REF = re.compile(r"^step\d+$")


def slug(name):
    s = re.sub(r"[^a-z0-9_]+", "_", name.lower()).strip("_")
    return s[:48] or "skill"


def placeholders(obj):
    found = set()
    if isinstance(obj, str):
        found |= {m for m in PLACEHOLDER.findall(obj) if not STEP_REF.match(m)}
    elif isinstance(obj, dict):
        for v in obj.values():
            found |= placeholders(v)
    elif isinstance(obj, list):
        for v in obj:
            found |= placeholders(v)
    return found


class SkillLibrary:
    def __init__(self, valid_tools):
        self.dir = DATA / "skills"
        self.valid_tools = set(valid_tools)
        self.skills = {}
        for f in sorted(self.dir.glob("*.json")):
            try:
                s = json.loads(f.read_text())
                self.skills[s["name"]] = s
            except (OSError, ValueError, KeyError):
                pass

    def active(self):
        return [s for s in self.skills.values() if not s.get("disabled")]

    def prompt_list(self):
        if not self.active():
            return "(none yet)"
        lines = []
        for s in self.active():
            params = ", ".join(p["name"] for p in s["params"])
            lines.append(f"- {s['name']}({params}): {s['description']}")
        return "\n".join(lines)

    def describe_all(self):
        if not self.skills:
            return "No skills learned yet."
        return "\n".join(f"{s['name']}: {s['description']} (used {s.get('uses', 0)} times"
                         f"{', disabled' if s.get('disabled') else ''})" for s in self.skills.values())

    def get(self, name):
        s = self.skills.get(name) or self.skills.get(slug(name or ""))
        return s if s and not s.get("disabled") else None

    def validate(self, skill):
        """Return an error message, or None if the skill is safe to save."""
        if not skill.get("steps") or len(skill["steps"]) < 2:
            return "a skill needs at least two steps"
        for step in skill["steps"]:
            if step.get("tool") not in self.valid_tools:
                return f"unknown tool {step.get('tool')}"
        declared = {p["name"] for p in skill.get("params", [])}
        used = placeholders(skill["steps"])
        if used - declared:
            return f"undeclared parameters: {', '.join(sorted(used - declared))}"
        return None

    def add(self, skill, source_request):
        skill["name"] = slug(skill.get("name", ""))
        skill["params"] = [p for p in skill.get("params", []) if p.get("name")]
        error = self.validate(skill)
        if error:
            return None, error
        if skill["name"] in self.skills:
            return None, f"a skill named {skill['name']} already exists"
        skill.update({"uses": 0, "failures": 0, "created": datetime.now().isoformat(timespec="seconds"),
                      "learned_from": source_request})
        self.skills[skill["name"]] = skill
        self._save(skill)
        return skill, None

    def record(self, name, ok):
        s = self.skills.get(name)
        if not s:
            return
        s["uses" if ok else "failures"] = s.get("uses" if ok else "failures", 0) + 1
        if s.get("failures", 0) >= 3 and s["failures"] > s.get("uses", 0):
            s["disabled"] = True  # keeps failing: stop using it, plan from scratch instead
        self._save(s)

    def delete(self, name):
        s = self.skills.pop(slug(name), None)
        if not s:
            return f"No skill named {name}"
        (self.dir / f"{s['name']}.json").unlink(missing_ok=True)
        return f"Deleted skill {s['name']}"

    def _save(self, s):
        (self.dir / f"{s['name']}.json").write_text(json.dumps(s, indent=1, ensure_ascii=False))
