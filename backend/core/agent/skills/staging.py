"""Stage a skill's helper ``scripts/`` into the run_python session.

The sandbox has no bash/subprocess, so ChatGPT-style ``python script.py``
becomes ``import``. ``load_skill`` copies the skill's ``scripts/`` package
into the session's runner directory (which is ``sys.path[0]`` for the
sandbox subprocess) under the reserved, always-allowlisted import root
``lodge_skills``. After staging, sandbox code can ``from lodge_skills.<skill>
import ...``.
"""

from __future__ import annotations

import shutil
import uuid

#: Reserved import root for staged skill helpers. Always present in the
#: run_python import allowlist so staged packages import inside the jail.
SKILLS_IMPORT_ROOT = "lodge_skills"


def stage_skill_scripts(conversation_id: uuid.UUID, skill) -> str | None:
    """Copy ``skill``'s scripts into the session; return the importable module.

    Returns the dotted module the agent imports (e.g. ``lodge_skills.docx``),
    or None when the skill ships no scripts.
    """
    if skill.scripts_module is None:
        return None
    from backend.core.agent.run_python.session_executor import session_workdir

    source = skill.path / "scripts"
    if not (source / "__init__.py").is_file():
        return None

    runner_dir = session_workdir(conversation_id).parent / "runner"
    runner_dir.mkdir(parents=True, exist_ok=True)
    pkg_root = runner_dir / SKILLS_IMPORT_ROOT
    pkg_root.mkdir(exist_ok=True)
    init_file = pkg_root / "__init__.py"
    if not init_file.exists():
        init_file.write_text("", encoding="utf-8")

    # "lodge_skills.docx" -> submodule "docx"; fall back to the skill name.
    submodule = (
        skill.scripts_module.split(".", 1)[1]
        if "." in skill.scripts_module
        else skill.name
    )
    dest = pkg_root / submodule
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(source, dest)
    return skill.scripts_module
