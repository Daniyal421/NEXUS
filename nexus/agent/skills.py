"""Skills: how-tos the agent can reuse, in the common SKILL.md format.

    ~/.local/share/nexus/skills/<name>/SKILL.md
    ---
    name: weekly-invoice-check
    description: Find this week's invoices in Downloads and list them in my notes
    source: learned | imported
    ---
    ## Steps
    1. …

- *Learned*: after an agent run succeeds you can save it ("save that as a skill"); its plan becomes
  the steps.
- *Imported*: copy in a SKILL.md you trust ("import the skill at ~/skills/x/SKILL.md"). It is shown
  to you for approval first. Only the text is used, as guidance for the planner: scripts or other
  files that come with a skill are never run, and a skill can't change NEXUS's safety rules.
When a goal matches a skill's name or description, the planner sees its steps.
"""
from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path

MAX_BODY = 6000
_FRONT = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)
_STOP = {"the", "a", "an", "and", "or", "to", "of", "in", "on", "for", "my", "me", "it", "this", "that", "with", "from", "is", "be"}


@dataclass
class Skill:
    name: str
    description: str
    body: str
    source: str
    path: Path

    def words(self) -> set[str]:
        return _words(f"{self.name.replace('-', ' ')} {self.description}")


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.casefold()) if w not in _STOP and len(w) > 2}


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")
    return s[:48] or "skill"


def parse(text: str, path: Path) -> Skill:
    m = _FRONT.match(text.strip() + "\n")
    if not m:
        raise ValueError("not a SKILL.md: it needs a --- front matter block with name and description")
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip().strip("\"'")
    if not meta.get("name") or not meta.get("description"):
        raise ValueError("SKILL.md front matter needs name and description")
    return Skill(meta["name"][:64], meta["description"][:400], m.group(2).strip()[:MAX_BODY], meta.get("source", "imported"), path)


def render(name: str, description: str, body: str, source: str) -> str:
    clean = lambda t: t.replace("\n", " ").strip()
    return f"---\nname: {clean(name)}\ndescription: {clean(description)}\nsource: {source}\n---\n\n{body.strip()}\n"


class SkillStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def all(self) -> list[Skill]:
        out = []
        for f in sorted(self.root.glob("*/SKILL.md")):
            try:
                out.append(parse(f.read_text(encoding="utf-8", errors="replace"), f))
            except (OSError, ValueError):
                continue
        return out

    def get(self, name: str) -> Skill | None:
        want = slug(name)
        return next((s for s in self.all() if slug(s.name) == want), None)

    def match(self, goal: str, min_overlap: int = 2) -> Skill | None:
        g = _words(goal)
        best, score = None, 0
        for s in self.all():
            n = len(g & s.words())
            if n > score:
                best, score = s, n
        return best if score >= min_overlap else None

    def save(self, name: str, description: str, body: str, source: str) -> Skill:
        d = self.root / slug(name)
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        f = d / "SKILL.md"
        f.write_text(render(name, description, body[:MAX_BODY], source), encoding="utf-8")
        return parse(f.read_text(encoding="utf-8"), f)

    def learn(self, name: str, goal: str, steps: list[str]) -> Skill:
        body = "## Steps\n" + "\n".join(f"{i + 1}. {s}" for i, s in enumerate(steps))
        return self.save(name, goal, body, "learned")

    def import_file(self, path: Path) -> Skill:
        if path.is_dir():
            path = path / "SKILL.md"
        if path.stat().st_size > 200_000:
            raise ValueError("that file is too big for a skill")
        sk = parse(path.read_text(encoding="utf-8", errors="replace"), path)
        return self.save(sk.name, sk.description, sk.body, "imported")  # only the text is copied, never scripts

    def delete(self, name: str) -> bool:
        sk = self.get(name)
        if sk is None:
            return False
        shutil.rmtree(sk.path.parent)
        return True
