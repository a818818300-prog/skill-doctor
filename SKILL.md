---
name: skill-doctor
description: 体检并修复本地 SKILL.md 技能包：frontmatter 合规性、资源引用完整性、跨 skill 断链、不可移植依赖、脚本语法、Windows 换行与编码、跨技能触发冲突。当用户要求「检查这个 skill 能不能用／能不能上架」「为什么这个 skill 不触发」「发布前体检」「修一下 SKILL.md 格式」，或刚写完 skill 想自检、批量扫描 skills 目录时使用。触发词：skill 体检、skill doctor、SKILL.md 校验、skill 不触发、上架前检查、frontmatter 报错、skill 冲突、技能包检查、linter。
agent_created: true
---

# skill-doctor

技能包的静态体检器。只做一件事：在安装或发布之前，把「装了但不工作」的问题提前暴露出来。

## 什么时候用

- 写完新 skill，准备安装或发布
- 从别处拿到的 skill 装上了但从不触发
- 一次升级后一批 skill 集体失效
- 维护多个 skill，担心描述互相抢触发

## 工作流

1. 确认目标路径。单个技能传技能目录，批量传 skills 父目录。
2. 先跑只读体检，拿到报告：

   ```bash
   python scripts/skill_doctor.py <目标路径> [--all]
   ```

3. 按严重度修复，顺序不可颠倒：**F（致命）→ E（错误）→ W（警告）**。F/E 未清零前不要谈优化。
4. 能机械修复的交给脚本，其余手改：

   ```bash
   python scripts/skill_doctor.py <目标路径> --fix
   ```

   `--fix` 只做三件不会改变语义的事：把块标量 description 压成单行、补 `agent_created: true`、把 `.bat` 转成 CRLF。其余一律不动，改坏了不负责。
5. 复跑确认，并把 `--strict` 作为发布门槛（警告也算失败）：

   ```bash
   python scripts/skill_doctor.py <目标路径> --strict
   ```

## 报告怎么读

```
[FAIL] my-skill  (0F/2E/1W)
        1333 tokens, 6 KB, 0 script(s)
  E E001  正文引用的文件不存在：references/missing.md
        at /path/to/my-skill/references/missing.md
        -> 改成实际路径，或把文件补上
```

`[PASS]` 只代表没有 F/E，不代表没警告。每行 `E001` 是规则号，查 `references/rules.md` 拿原因和修法。

## 规则速查

| 级别 | 规则 | 一句话 |
|---|---|---|
| F | F001–F006 | 缺 SKILL.md、frontmatter 不合法、name/description 缺失或含尖括号 |
| E | E001 | 正文引用的文件不存在 |
| E | E002 | `scripts/*.py` 语法错误 |
| E | E003 | `.bat` 是 LF 换行，cmd.exe 会静默失败 |
| E | E004 | SKILL.md 非 UTF-8 |
| E | E005 | description 用了 YAML 块标量，部分加载器只读首行 |
| E | E006 | 多个 skill 同名 |
| W | W001–W004 | description 过短／过长／无触发条件／无中文 |
| W | W005 | 缺 `agent_created: true` |
| W | W006 | 依赖特定运行时（如 `hub_*` 工具），换环境必挂 |
| W | W007 | SKILL.md 正文超 5000 词或 60 KB |
| W | W008 | 残留 TODO 占位符 |
| W | W009–W012 | BOM、空目录、描述相似抢触发、跨 skill 断链 |

完整说明与修法见 `references/rules.md`。

## 边界

- 只做静态检查，不执行被检技能的业务逻辑，不联网。
- 不判断内容好坏——写得对不对是人的事，能不能加载是脚本的事。
- `--fix` 之前先 `git commit` 或备份。脚本安全，但你的仓库不一定。
