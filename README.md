# skill-doctor

给 `SKILL.md` 技能包做体检的命令行工具。装之前先扫一遍，别等用户用了才发现它根本没被加载。

写 skill 最容易犯的错，都不是「写得不好」，而是「装了但不工作」：`name` 和目录名不一致、description 用了 YAML 块标量被截断、正文指向一个不存在的 `references/`、`.bat` 存成 LF 在 cmd 里静默失败。这些错误没有任何报错，只是安静地不生效。

`skill-doctor` 把这些做成可检查的规则：**23 条，覆盖 F（致命）/ E（错误）/ W（警告）三级**。

## 安装

```bash
git clone https://github.com/<your-name>/skill-doctor.git ~/.workbuddy-ai/skills/skill-doctor
```

或用任意支持 `SKILL.md` 的 agent（WorkBuddy / Claude Code / 自建 harness）：把仓库放进 skills 目录即可，无需安装依赖，只用 Python 3.8+ 标准库。

## 用法

```bash
# 单个技能
python scripts/skill_doctor.py ./my-skill

# 批量扫描 skills 目录
python scripts/skill_doctor.py ~/.workbuddy-ai/skills --all

# 自动修复安全项（块标量压平 / 补 agent_created / .bat 转 CRLF）
python scripts/skill_doctor.py ./my-skill --fix

# 发布门槛：警告也算失败
python scripts/skill_doctor.py ./my-skill --strict

# 机器可读
python scripts/skill_doctor.py ./my-skill --json
```

退出码：`0` 无致命与错误，`1` 存在致命或错误（或 `--strict` 下有警告），`2` 路径问题。可直接接进 CI。

## 输出长这样

```
skill-doctor 报告
扫描目标: /home/me/.workbuddy-ai/skills
技能数量: 25

[FAIL] my-skill  (0F/2E/1W)
        1333 tokens, 6 KB, 0 script(s)
  E E001  正文引用的文件不存在：references/missing.md
        at /home/me/.workbuddy-ai/skills/my-skill/references/missing.md
        -> 改成实际路径，或把文件补上
  E E005  description 使用了 YAML 块标量（| 或 >），部分加载器只读首行
        at /home/me/.workbuddy-ai/skills/my-skill/SKILL.md
        -> 压成单行，用空格连接
  W W012  引用的是其他 skill 的资源：references/base-en.txt（属于 other-skill）
        -> 独立发布时会断链，改为说明来源或复制进来

[PASS] good-skill  (0F/0E/0W)
        820 tokens, 4 KB, 1 script(s)

————————————————————————————————————
合计: 0 致命 / 2 错误 / 1 警告
结论: 需要修复后才能发布
```

## 检查什么

| 类别 | 例子 |
|---|---|
| frontmatter | 缺字段、`name` 不合规、`name` 与目录名不一致、description 含尖括号、块标量截断 |
| 引用完整性 | 正文提到的 `scripts/` `references/` `assets/` 路径不存在；跨 skill 引用会断链 |
| 可执行性 | `scripts/*.py` 语法错误；`.bat` 为 LF 换行 |
| 可移植性 | 依赖 `hub_*` 等专有工具、作者已声明不可移植 |
| 体量 | SKILL.md 超 5000 词 / 60 KB |
| 卫生 | BOM、空目录、残留 TODO、非 UTF-8 |
| 冲突 | 多个技能同名；description 相似度 ≥ 60% 互抢触发 |

完整规则表与修法见 [`references/rules.md`](references/rules.md)。

## 设计取舍

- **只做静态检查。** 不执行被检技能的逻辑，不联网。可预测、可进 CI。
- **`--fix` 只改语义中立的东西。** 压平块标量、补标记位、转行尾。改名、删文件、改描述一律不碰——那些需要人判断。
- **跨 skill 引用降级为警告而非错误。** 一个技能引用另一个技能的资源在本地是合理的，只是单独发布时会断，所以提示但不拦。
- **严重度按「在哪一步失败」分。** F 是加载阶段就废，E 是跑到某分支必废，W 是能跑但打折。

## 已知限制

- 简易 YAML 解析只读顶层标量键，嵌套结构与列表不做完整解析（技能 frontmatter 也不需要）。
- description 相似度用 token 集合 Jaccard，是粗筛，不是语义判断。误报时以人工判断为准。
- 不检查内容正确性、不检查依赖的外部服务是否可用。

## License

MIT
