# EvoAI · AI 进化工坊

> Learn. Adapt. Evolve.<br>
> 学习，适应，进化。

EvoAI 是一个通过实践、反馈与知识积累持续进化的 AI 团队。

本仓库用 Git 管理团队角色、技能、设计原则和成长档案。各研发项目的代码与实验数据在各自的项目中维护。

## 将成员安装到项目

在本仓库根目录运行 [安装脚本](install.py)，需要 Python 3.11 及以上版本。第一个参数是已有的项目目录，后面可以列出一个或多个成员名。

```bash
./install.py /home/sure/robot/QY rd-engineer
```

脚本将所选成员的角色定义、技能入口和已有的专属文档目录链接到目标项目，同时链接团队共享文档目录和文档维护技能。已有项目可重新运行原安装命令补齐缺失的链接。脚本会跳过相同的链接，遇到同名文件或其他链接会停止。软链接依赖本仓库的路径，修改共享文件会影响所有使用该成员的项目。

安装研发工程师时，团队研发笔记随专属文档目录一起链接到项目。项目研发笔记保存在 `docs/研发笔记/`。两类笔记的收录范围见[研发工程师人设](.codex/agents/rd-engineer.toml)。

从目标项目根目录开启新的 Codex 会话，输入 `$rd-engineer` 手动加载人设。作为子代理使用时，Codex 还需信任该项目。脚本不会更改信任设置。从嵌套的 Git 仓库单独启动时，Codex 可能只发现子仓库内的配置。

## 手动读取 T3 会话

[t3-sessions 技能](.agents/skills/t3-sessions/SKILL.md)随成员安装，支持跨项目、跨工作树读取本机 T3 新增用户发言、回查上下文和按观察者确认进度。只读会话历史，不启用定时巡检。

## 文件位置

- [角色定义](.codex/agents/)中的 `<角色名>.toml` 定义职责和权限，`docs_<角色名>/` 存放角色专属文档。
- [技能目录](.agents/skills/)包含角色入口和共享技能。成员按[团队成员通用规范](.codex/agents/docs_shared/团队成员通用规范.md)调用[文档维护技能](.agents/skills/maintain-docs/SKILL.md)，也可输入 `$maintain-docs` 手动加载。
- [底层原则](.codex/agents/docs_founder-2/底层原则.md)记录团队设计共识。
- [成长档案](.codex/agents/docs_growth-assistant/)包含成员纠偏记录和团队周统计，其中可能涉及用户原话。

