#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""只读扫描 RuoYi 业务模块的接口权限面。

输出：每条 HTTP 接口一行（模块/类/方法/动词/路径/是否有 @PreAuthorize/权限点/是否 @RepeatSubmit），
并单独列出「写接口没有权限注解」的高危集合。

用法： .venv\\Scripts\\python.exe scripts\\audit\\scan_authz.py
不写库、不改代码，只读 .java 源码。

实现要点：不做逐行正则（RuoYi 常见写法是注解与方法签名同一行），
而是在字符流上从方法签名往回吃掉连续的 @Ann(...) 注解组，能正确处理 @PreAuthorize 里的嵌套括号。
"""
from __future__ import annotations

import csv
import pathlib
import re
import sys

MODULES = {
    "A": pathlib.Path(r"D:\RuoYi-Vue\ruoyi-asset"),
}
OUT = pathlib.Path(__file__).resolve().parents[2] / ".local" / "audit" / "authz.csv"

METHOD_RE = re.compile(
    r"\b(?:public|protected)\s+(?:<[^>]{0,80}>\s*)?[\w<>\[\],\.\?\s]{1,80}?\s+(\w+)\s*\("
)
CLASS_RE = re.compile(r"\bpublic\s+class\s+(\w+)")
PERM_RE = re.compile(r"@ss\.hasPermi\(\s*'([^']+)'\s*\)")
ROLE_RE = re.compile(r"hasRole\('([^']+)'\)")
MAPPING_RE = re.compile(r"@(Get|Post|Put|Delete|Patch|Request)Mapping\s*(?:\(\s*(?:value\s*=\s*)?\{?\s*\"([^\"]*)\")?")
SKIP_NAMES = {"if", "for", "while", "switch", "catch", "return", "new", "class"}


def strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"//[^\n]*", " ", text)
    return text


def annotations_before(text: str, pos: int) -> list[str]:
    """从 pos 往回收集连续的注解（含括号内嵌套内容）。"""
    anns: list[str] = []
    i = pos
    while i > 0:
        while i > 0 and text[i - 1] in " \t\r\n":
            i -= 1
        if i == 0:
            break
        if text[i - 1] == ")":
            depth = 0
            j = i - 1
            while j >= 0:
                if text[j] == ")":
                    depth += 1
                elif text[j] == "(":
                    depth -= 1
                    if depth == 0:
                        break
                j -= 1
            if j < 0:
                break
            k = j - 1
            while k >= 0 and (text[k].isalnum() or text[k] in "_$@."):
                k -= 1
            token = text[k + 1 : j]
            if not token.startswith("@"):
                break
            anns.append(text[k + 1 : i])
            i = k + 1
            continue
        # 无括号注解，如 @RepeatSubmit / @Override
        k = i
        while k > 0 and (text[k - 1].isalnum() or text[k - 1] in "_$@."):
            k -= 1
        token = text[k:i]
        if token.startswith("@") and len(token) > 1 and token[1].isalpha():
            anns.append(token)
            i = k
            continue
        break
    anns.reverse()
    return anns


def parse_file(path: pathlib.Path) -> list[dict]:
    text = strip_comments(path.read_text(encoding="utf-8", errors="replace"))
    class_match = CLASS_RE.search(text)
    if not class_match:
        return []
    class_path = ""
    for ann in annotations_before(text, class_match.start()):
        m = MAPPING_RE.search(ann)
        if m and m.group(1) == "Request":
            class_path = m.group(2) or ""

    rows: list[dict] = []
    for match in METHOD_RE.finditer(text):
        name = match.group(1)
        if name in SKIP_NAMES or not name[:1].islower():
            continue
        anns = annotations_before(text, match.start())
        verb = None
        sub = ""
        for ann in anns:
            m = MAPPING_RE.search(ann)
            if not m:
                continue
            kind, p = m.group(1), (m.group(2) or "")
            if kind == "Request":
                verb = verb or "ANY"
                sub = sub or p
            else:
                verb = kind.upper()
                sub = p
        if verb is None:
            continue
        perm = ""
        roles = ""
        repeat = False
        for ann in anns:
            if "@PreAuthorize" in ann:
                pm = PERM_RE.search(ann)
                perm = pm.group(1) if pm else "EXPR:" + ann.split("(", 1)[-1][:80]
                roles = ",".join(ROLE_RE.findall(ann))
            if "@RepeatSubmit" in ann:
                repeat = True
        path_full = (class_path.rstrip("/") + "/" + sub.lstrip("/")) or "/"
        rows.append(
            {
                "module": "",
                "class": path.stem,
                "method": name,
                "verb": verb,
                "path": path_full,
                "preauthorize": "YES" if perm else "NONE",
                "perm_code": perm,
                "roles": roles,
                "repeat_submit": "YES" if repeat else "",
            }
        )
    return rows


def main() -> int:
    out_rows: list[dict] = []
    for mod, root in MODULES.items():
        for path in sorted(root.rglob("*Controller.java")):
            for row in parse_file(path):
                row["module"] = mod
                out_rows.append(row)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    fields = ["module", "class", "method", "verb", "path", "preauthorize", "perm_code", "roles", "repeat_submit"]
    with OUT.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(out_rows)

    writes = [r for r in out_rows if r["verb"] in ("POST", "PUT", "DELETE", "PATCH")]
    no_perm = [r for r in out_rows if r["preauthorize"] == "NONE"]
    no_perm_write = [r for r in writes if r["preauthorize"] == "NONE"]
    no_repeat = [r for r in writes if not r["repeat_submit"]]

    print(f"endpoints      : {len(out_rows)}  (A {sum(1 for r in out_rows if r['module']=='A')} / B {sum(1 for r in out_rows if r['module']=='B')})")
    print(f"write endpoints: {len(writes)}")
    print(f"no @PreAuthorize (all)  : {len(no_perm)}")
    print(f"no @PreAuthorize (write): {len(no_perm_write)}")
    print(f"write w/o @RepeatSubmit : {len(no_repeat)}")
    print(f"csv -> {OUT}")
    if no_perm:
        print("\n[SUSPECT-NO-PERM]")
        for r in no_perm:
            print(f"  {r['module']} {r['class']}.{r['method']}  {r['verb']:6s} {r['path']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
