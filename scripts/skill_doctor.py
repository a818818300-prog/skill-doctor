#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""skill-doctor — 本地 skill 体检器。

对 SKILL.md 技能包做静态检查：frontmatter 合规性、资源引用完整性、
可移植性依赖、脚本语法、换行/编码、跨 skill 触发冲突。

用法:
    python scripts/skill_doctor.py <skill_dir>
    python scripts/skill_doctor.py <parent_dir> --all
    python scripts/skill_doctor.py <skill_dir> --json
    python scripts/skill_doctor.py <skill_dir> --fix
    python scripts/skill_doctor.py <parent_dir> --all --strict

退出码: 0 无致命/错误；1 存在致命或错误；2 参数或路径问题。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import warnings
from dataclasses import dataclass, field
from pathlib import Path

SEVERITY_LABEL = {"F": "致命", "E": "错误", "W": "警告", "I": "提示"}
SEVERITY_RANK = {"F": 0, "E": 1, "W": 2, "I": 3}

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
PATH_RE = re.compile(r"(?<![\w/.-])((?:scripts|references|assets)/[A-Za-z0-9_\-./]*[A-Za-z0-9_\-])")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{2,}")
BLOCK_SCALAR_RE = re.compile(r"^([A-Za-z_][\w-]*):[ \t]*([|>][-+]?[0-9]?)[ \t]*$")

# 已知的外部工具/运行时命名空间，出现即意味着不可移植
NON_PORTABLE_PATTERNS = [
    (r"\bhub_[a-z_]+\b", "MiniMax Hub 专有工具"),
    (r"not portable to generic agent harnesses", "作者已声明不可移植"),
    (r"Requires the .{0,60}(Hub|agent) .{0,40}(runtime|harness)", "声明依赖特定运行时"),
]

TRIGGER_HINTS = (
    "use when", "when the user", "use this", "use for", "when asked",
    "触发", "觸發", "适用于", "適用於", "當需要", "當使用", "使用時", "時使用",
    "遇到", "需要", "用于", "用於",
)

MAX_DESCRIPTION_CHARS = 1200
MIN_DESCRIPTION_CHARS = 60
MAX_SKILL_MD_TOKENS = 5000
MAX_SKILL_MD_BYTES = 60_000

FIXED: list = []


@dataclass
class Finding:
    rule: str
    severity: str
    message: str
    path: str = ""
    hint: str = ""

    def as_dict(self) -> dict:
        d = {"rule": self.rule, "severity": self.severity, "message": self.message}
        if self.path:
            d["path"] = self.path
        if self.hint:
            d["hint"] = self.hint
        return d


@dataclass
class SkillReport:
    name: str
    path: str
    findings: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    def add(self, rule: str, severity: str, message: str, path: str = "", hint: str = "") -> None:
        self.findings.append(Finding(rule, severity, message, path, hint))

    def count(self, severity: str) -> int:
        return sum(1 for f in self.findings if f.severity == severity)

    @property
    def ok(self) -> bool:
        return self.count("F") == 0 and self.count("E") == 0


def read_text(path: Path) -> tuple:
    """读取文件，返回 (文本, 编码问题描述或 None)。"""
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            return raw.decode("utf-8-sig"), "UTF-8 BOM"
        except UnicodeDecodeError:
            return raw.decode("utf-8-sig", errors="replace"), "UTF-8 BOM + 解码失败"
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc), None
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "非 UTF-8 编码"


def split_frontmatter(text: str) -> tuple:
    """返回 (frontmatter 文本或 None, 正文)。"""
    if text.startswith("\ufeff"):
        text = text[1:]
    m = re.match(r"^---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", text, re.DOTALL)
    if not m:
        return None, text
    return m.group(1), text[m.end():]


def parse_frontmatter(block: str) -> dict:
    """极简 YAML 解析：只取顶层 key: value，兼容 | 与 > 块标量。"""
    data = {}
    lines = block.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        i += 1
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0] in " \t" or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if BLOCK_SCALAR_RE.match(f"{key}: {value}"):
            collected = []
            while i < len(lines) and (not lines[i].strip() or lines[i][0] in " \t"):
                collected.append(lines[i].strip())
                i += 1
            value = " ".join(x for x in collected if x)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        data[key] = value
    return data


def collapse_block_scalar(fm_block: str) -> tuple:
    """把 frontmatter 里的块标量压成单行，返回 (新文本, 是否改动)。"""
    lines = fm_block.splitlines()
    out, i, changed = [], 0, False
    while i < len(lines):
        line = lines[i]
        m = BLOCK_SCALAR_RE.match(line)
        if m:
            buf = []
            i += 1
            while i < len(lines) and (not lines[i].strip() or lines[i][0] in " \t"):
                buf.append(lines[i].strip())
                i += 1
            out.append(f"{m.group(1)}: " + " ".join(x for x in buf if x))
            changed = True
        else:
            out.append(line)
            i += 1
    return "\n".join(out), changed


def token_count(text: str) -> int:
    return len(CJK_RE.findall(text)) + len(re.findall(r"[A-Za-z0-9_]+", text))


def strip_code_fences(body: str) -> str:
    """移除 fenced code block 里的输出行，保留命令行。

    文档里的示例输出常带不存在的路径（`references/missing.md`），
    直接扫会把示例当引用误报。命令行（cat / python / ./ 之类）保留，
    因为那里的路径通常是真引用。
    """
    out, in_fence = [], False
    for line in body.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            out.append("")
            continue
        if in_fence:
            keep = re.search(r"\b(cat|less|more|head|tail|python3?|bash|sh|source|open|read)\b|\./", line)
            out.append(line if keep else "")
        else:
            out.append(line)
    return "\n".join(out)


def referenced_paths(body: str) -> list:
    seen, out = set(), []
    for m in PATH_RE.finditer(strip_code_fences(body)):
        p = m.group(1).rstrip(".,;:)`'\"")
        if "*" in p or "<" in p or p.endswith("/"):
            continue
        if p in seen:
            continue
        seen.add(p)
        out.append(p)
    return out


def resolve_elsewhere(skill_dir: Path, rel: str) -> str:
    """检查同级的其他 skill 里是否存在该相对路径（跨 skill 引用）。"""
    parent = skill_dir.parent
    try:
        for sibling in parent.iterdir():
            if sibling.is_dir() and sibling != skill_dir and (sibling / rel).exists():
                return sibling.name
    except OSError:
        return ""
    return ""


def check_skill(skill_dir: Path, fix: bool) -> SkillReport:
    rep = SkillReport(name=skill_dir.name, path=str(skill_dir))
    skill_md = skill_dir / "SKILL.md"

    if not skill_md.is_file():
        rep.add("F001", "F", "缺少 SKILL.md", str(skill_md),
                "技能包根目录必须有 SKILL.md")
        return rep

    text, enc_issue = read_text(skill_md)
    if enc_issue:
        sev = "W" if "BOM" in enc_issue else "E"
        rep.add("W009" if sev == "W" else "E004", sev, f"SKILL.md 编码问题：{enc_issue}",
                str(skill_md), "统一存为无 BOM 的 UTF-8")

    fm_block, body = split_frontmatter(text)
    if fm_block is None:
        rep.add("F002", "F", "SKILL.md 没有合法 frontmatter（必须以 --- 开头并以 --- 结束）",
                str(skill_md), "在文件首行加 ---，写 name/description，再用 --- 收尾")
        return rep

    fm = parse_frontmatter(fm_block)

    # ---- 自动修复（仅安全项）：先修再检，避免同一问题重复报 ----
    if fix:
        new_fm, collapsed = collapse_block_scalar(fm_block)
        notes = []
        if collapsed:
            notes.append("description 块标量已压成单行")
        if "agent_created" not in fm:
            new_fm = new_fm.rstrip() + "\nagent_created: true"
            notes.append("已补 agent_created: true")
        if notes:
            skill_md.write_text("---\n" + new_fm + "\n---\n" + body, encoding="utf-8", newline="\n")
            FIXED.append(f"{rep.name}: " + "，".join(notes))
            text, enc_issue = read_text(skill_md)
            fm_block, body = split_frontmatter(text)
            fm = parse_frontmatter(fm_block)

    name = fm.get("name", "")
    description = fm.get("description", "")

    if not name:
        rep.add("F003", "F", "frontmatter 缺少 name", str(skill_md))
    if not description:
        rep.add("F003", "F", "frontmatter 缺少 description", str(skill_md))

    if name:
        if not NAME_RE.match(name):
            rep.add("F004", "F", f"name 不合规：{name!r}（只允许小写字母、数字、单个连字符）",
                    str(skill_md), "改为 hyphen-case，如 my-skill-name")
        if name != skill_dir.name:
            rep.add("F005", "E", f"name（{name}）与目录名（{skill_dir.name}）不一致",
                    str(skill_md), "安装器按目录名定位，两者必须相同")

    if description:
        if "<" in description or ">" in description:
            rep.add("F006", "F", "description 含尖括号 < >，官方校验会直接判失败", str(skill_md),
                    "改用「小于」「少于」等文字表达")
        if re.search(r"^description:[ \t]*[|>]", fm_block, re.MULTILINE):
            rep.add("E005", "E", "description 使用了 YAML 块标量（| 或 >），部分加载器只读首行",
                    str(skill_md), "压成单行，用空格连接")
        if len(description) < MIN_DESCRIPTION_CHARS:
            rep.add("W001", "W", f"description 只有 {len(description)} 字符，触发率会很低",
                    str(skill_md), "补「做什么 + 什么时候用 + 触发词」")
        if len(description) > MAX_DESCRIPTION_CHARS:
            rep.add("W002", "W", f"description 有 {len(description)} 字符，元数据常驻上下文，过长",
                    str(skill_md), "压到 1200 字符内，细节移到 SKILL.md")
        if not any(h in description.lower() for h in TRIGGER_HINTS):
            rep.add("W003", "W", "description 没有触发条件描述（Use when / 触发 / 适用于）",
                    str(skill_md), "补一句用户会怎么说，模型才判得准")
        if not CJK_RE.search(description):
            rep.add("W004", "W", "description 全英文，中文提问时匹配率偏低",
                    str(skill_md), "可加一行中文触发词，如「触发词：…」")

    if "agent_created" not in fm:
        rep.add("W005", "W", "缺少 agent_created: true", str(skill_md),
                "由 agent 创建的技能应声明，便于后续 skill_manage 修改")

    # 引用完整性
    for p in referenced_paths(body):
        if (skill_dir / p).exists():
            continue
        owner = resolve_elsewhere(skill_dir, p)
        if owner:
            rep.add("W012", "W", f"引用的是其他 skill 的资源：{p}（属于 {owner}）",
                    str(skill_dir / p), "独立发布时会断链，改为说明来源或复制进来")
        else:
            rep.add("E001", "E", f"正文引用的文件不存在：{p}", str(skill_dir / p),
                    "改成实际路径，或把文件补上")

    # 脚本语法（在内存里编译，不落 .pyc，避免 Windows 文件锁）
    py_files = sorted((skill_dir / "scripts").glob("*.py")) if (skill_dir / "scripts").is_dir() else []
    for py in py_files:
        src, _ = read_text(py)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                compile(src, str(py), "exec")
        except SyntaxError as exc:
            rep.add("E002", "E", f"脚本语法错误：{py.name} 第 {exc.lineno} 行：{exc.msg}", str(py))

    # Windows 批次档换行
    if skill_dir.is_dir():
        for bat in skill_dir.rglob("*.bat"):
            raw = bat.read_bytes()
            if b"\r\n" not in raw and b"\n" in raw:
                if fix:
                    bat.write_bytes(raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
                    FIXED.append(f"{rep.name}: {bat.name} 已转 CRLF")
                    continue
                rep.add("E003", "E", f".bat 为 LF 换行，cmd.exe 可能静默失败：{bat.name}", str(bat),
                        "用 --fix 转换，或手动改 CRLF")

    # 可移植性
    for pattern, why in NON_PORTABLE_PATTERNS:
        if re.search(pattern, body, re.IGNORECASE):
            rep.add("W006", "W", f"检测到不可移植依赖：{why}", str(skill_md),
                    "通用环境下会失败，建议在 SKILL.md 显式声明降级方案")
            break

    # 体量
    tokens = token_count(body)
    size = len(text.encode("utf-8"))
    rep.stats = {"body_tokens": tokens, "skill_md_bytes": size, "scripts": len(py_files)}
    if tokens > MAX_SKILL_MD_TOKENS:
        rep.add("W007", "W", f"SKILL.md 正文约 {tokens} 词，超过 {MAX_SKILL_MD_TOKENS}",
                str(skill_md), "把细节移到 references/，SKILL.md 只留流程")
    if size > MAX_SKILL_MD_BYTES:
        rep.add("W007", "W", f"SKILL.md 有 {size // 1024} KB，加载成本偏高", str(skill_md))

    # 占位符残留（只认占位符形态，避免把文档里提到 TODO 当成未完成）
    if re.search(r"\[TODO[^\]]*\]|\bTODO\s*:|\bFIXME\s*:", body):
        rep.add("W008", "W", "残留 TODO 占位符", str(skill_md), "发布前清空模板占位内容")

    # 空目录
    for sub in ("scripts", "references", "assets"):
        d = skill_dir / sub
        if d.is_dir() and not any(d.iterdir()):
            rep.add("W010", "W", f"{sub}/ 是空目录", str(d), "删除空目录，避免安装后结构噪声")

    rep.findings.sort(key=lambda f: (SEVERITY_RANK[f.severity], f.rule))
    return rep


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def desc_tokens(desc: str) -> set:
    toks = {w.lower() for w in LATIN_WORD_RE.findall(desc)}
    cjk = CJK_RE.findall(desc)
    toks |= {"".join(cjk[i:i + 2]) for i in range(len(cjk) - 1)}
    return toks


def cross_skill_checks(reports: list, descs: dict) -> None:
    by_name = {}
    for rep in reports:
        by_name.setdefault(rep.name, []).append(rep)
    for name, group in by_name.items():
        if len(group) > 1:
            for rep in group:
                rep.add("E006", "E", f"skill 名重复：{name}（{len(group)} 处）", rep.path,
                        "同名会互相覆盖，改名")

    names = [r.name for r in reports if r.name in descs]
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            sim = jaccard(desc_tokens(descs[a]), desc_tokens(descs[b]))
            if sim >= 0.6:
                for rep in reports:
                    if rep.name in (a, b):
                        other = b if rep.name == a else a
                        rep.add("W011", "W", f"与 {other} 的 description 相似度 {sim:.0%}，可能抢触发",
                                rep.path, "明确各自边界，或合并")


def collect_targets(target: Path, force_all: bool) -> list:
    if (target / "SKILL.md").is_file() and not force_all:
        return [target]
    return sorted(p for p in target.iterdir() if p.is_dir() and (p / "SKILL.md").is_file())


def render_text(reports: list, target: Path) -> str:
    lines = ["skill-doctor 报告", f"扫描目标: {target}", f"技能数量: {len(reports)}", ""]
    total = {"F": 0, "E": 0, "W": 0, "I": 0}

    for rep in reports:
        for sev in total:
            total[sev] += rep.count(sev)
        head = "PASS" if rep.ok else "FAIL"
        tag = f"{rep.count('F')}F/{rep.count('E')}E/{rep.count('W')}W"
        lines.append(f"[{head}] {rep.name}  ({tag})")
        if rep.stats:
            lines.append(f"        {rep.stats.get('body_tokens', 0)} tokens, "
                         f"{rep.stats.get('skill_md_bytes', 0) // 1024} KB, "
                         f"{rep.stats.get('scripts', 0)} script(s)")
        for f in rep.findings:
            if f.severity == "I":
                continue
            lines.append(f"  {f.severity} {f.rule}  {f.message}")
            if f.path:
                lines.append(f"        at {f.path}")
            if f.hint:
                lines.append(f"        -> {f.hint}")
        lines.append("")

    lines.append("—" * 52)
    lines.append(f"合计: {total['F']} 致命 / {total['E']} 错误 / {total['W']} 警告")
    verdict = "全部通过" if total["F"] == 0 and total["E"] == 0 else "需要修复后才能发布"
    lines.append(f"结论: {verdict}")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="skill-doctor",
        description="体检本地 SKILL.md 技能包：frontmatter、引用、可移植性、语法、冲突。",
    )
    parser.add_argument("target", nargs="?", default=".", help="技能目录，或包含多个技能的父目录")
    parser.add_argument("--all", action="store_true", help="强制按父目录模式扫描所有子技能")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--fix", action="store_true", help="应用安全修复（块标量压平、agent_created、.bat 换行）")
    parser.add_argument("--strict", action="store_true", help="把警告也视为失败")
    args = parser.parse_args(argv)

    target = Path(args.target).expanduser().resolve()
    if not target.is_dir():
        print(f"路径不存在或不是目录: {target}", file=sys.stderr)
        return 2

    try:
        dirs = collect_targets(target, args.all)
    except OSError as exc:
        print(f"无法读取目录: {exc}", file=sys.stderr)
        return 2

    if not dirs:
        print(f"未找到任何含 SKILL.md 的技能目录: {target}", file=sys.stderr)
        return 2

    reports = [check_skill(d, args.fix) for d in dirs]

    descs = {}
    for rep, d in zip(reports, dirs):
        text, _ = read_text(d / "SKILL.md")
        fm_block, _ = split_frontmatter(text)
        fm = parse_frontmatter(fm_block) if fm_block else {}
        if fm.get("description"):
            descs[rep.name] = fm["description"]
    cross_skill_checks(reports, descs)

    if args.json:
        payload = {
            "target": str(target),
            "fixed": FIXED,
            "skills": [
                {"name": r.name, "path": r.path, "ok": r.ok,
                 "stats": r.stats, "findings": [f.as_dict() for f in r.findings]}
                for r in reports
            ],
            "summary": {sev: sum(r.count(sev) for r in reports) for sev in SEVERITY_RANK},
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        if FIXED:
            print("已自动修复:")
            for note in FIXED:
                print(f"  - {note}")
            print()
        print(render_text(reports, target))

    fatal = sum(r.count("F") + r.count("E") for r in reports)
    warn = sum(r.count("W") for r in reports)
    if fatal or (args.strict and warn):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
