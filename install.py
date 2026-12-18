#!/usr/bin/env python3
"""将本仓库的 Codex 成员链接到指定项目。"""

import argparse
from pathlib import Path
import re
import tomllib


ROOT = Path(__file__).resolve().parent
AGENTS = Path(".codex/agents")
SKILLS = Path(".agents/skills")
SHARED_DOCS = AGENTS / "docs_shared"
MAP_SKILL = SKILLS / "project-map"
SHARED_SKILLS = (SKILLS / "maintain-docs", MAP_SKILL, SKILLS / "git-workflow")


def member_paths(name: str) -> list[Path]:
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
        raise ValueError(f"无效成员名 {name!r}")
    role = AGENTS / f"{name}.toml"
    skill = SKILLS / name
    docs = AGENTS / f"docs_{name}"
    if not (ROOT / role).is_file() or not (ROOT / skill / "SKILL.md").is_file():
        raise ValueError(f"{name} 缺少角色定义或技能入口")
    with (ROOT / role).open("rb") as file:
        if tomllib.load(file).get("name") != name:
            raise ValueError(f"{role} 中的角色名与文件名不一致")
    paths = [role, skill]
    if (ROOT / docs).is_dir():
        paths.append(docs)
    return paths


def install(project: Path, members: list[str]) -> None:
    project = project.expanduser().resolve(strict=True)
    if not project.is_dir() or project == ROOT:
        raise ValueError("请指定团队仓库以外的现有项目目录")

    links = [path for name in dict.fromkeys(members) for path in member_paths(name)]
    for source in (
        SHARED_DOCS / "团队成员通用规范.md",
        SHARED_DOCS / "人机协作经验.md",
        *(skill / "SKILL.md" for skill in SHARED_SKILLS),
        MAP_SKILL / "scripts/project_map.py",
    ):
        if not (ROOT / source).is_file():
            raise ValueError(f"缺少团队共享文件 {source}")
    links.extend([SHARED_DOCS, *SHARED_SKILLS])
    directories = [AGENTS, SKILLS]
    if "rd-engineer" in members:
        directories.append(Path("docs/研发笔记"))

    # 预检整批目标，避免顺着已有的目录链接写入其他项目。
    for directory in directories:
        current = project
        for part in directory.parts:
            current /= part
            if current.is_symlink() or (current.exists() and not current.is_dir()):
                raise ValueError(f"目录路径冲突，已停止安装 {current}")
    pending = []
    for path in links:
        dest = project / path
        if dest.is_symlink() and dest.resolve() == (ROOT / path).resolve():
            print(f"已安装  {dest}")
        elif dest.exists() or dest.is_symlink():
            raise ValueError(f"已有其他文件或链接，拒绝覆盖 {dest}")
        else:
            pending.append(path)

    for directory in directories:
        (project / directory).mkdir(parents=True, exist_ok=True)
    for path in pending:
        (project / path).symlink_to(ROOT / path, target_is_directory=(ROOT / path).is_dir())
        print(f"已链接  {project / path} -> {ROOT / path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="目标项目根目录")
    parser.add_argument("members", nargs="+", help="一个或多个成员名，如 rd-engineer")
    args = parser.parse_args()
    try:
        install(args.project, args.members)
    except (OSError, ValueError, RuntimeError) as error:
        parser.error(str(error))
