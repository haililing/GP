# -*- coding: utf-8 -*-
"""A 区写接口重复提交防护扫描（尺子）。

规则：控制器里每个"写"映射（POST/PUT/DELETE/PATCH）都应有 `@RepeatSubmit`。
理由：重复提交会真的写两次业务数据（A 区还有一批裸奔）。

判定"有没有"要看**整个注解+签名区**：这个代码库里 `@RepeatSubmit` 有时写在映射注解之前，
有时写在同一行的映射注解之后（`@PostMapping @RepeatSubmit @Log(...)`），只看前半段会误判。

用法：
  .venv\\Scripts\\python.exe -B scripts\\audit\\scan_a_repeat.py            # 只报告
  .venv\\Scripts\\python.exe -B scripts\\audit\\scan_a_repeat.py --apply    # 自动补注解（可重复执行）
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(r"D:\RuoYi-Vue")
MODULES = [ROOT / "ruoyi-asset"]
# 豁免需写明理由：这些要么只读，要么本身幂等，加注解反而挡住正常重试
EXEMPT = {
    ("AssetReportController.java", "export"): "只读导出，重复点只是再下载一次",
    ("AssetReportController.java", "exportDevices"): "只读导出，重复点只是再下载一次",
    ("AssetDeviceDocumentController.java", "remove"): "按 documentId 删除，天然幂等",
    ("AssetSafetyIssuePhotoController.java", "remove"): "按 photoId 删除，天然幂等",
}
WRITE_MAPPING = re.compile(r"@(PostMapping|PutMapping|DeleteMapping|PatchMapping)\b")
IMPORT_LINE = "import com.ruoyi.common.annotation.RepeatSubmit;\n"


def java_files():
    for module in MODULES:
        if not module.exists():
            continue
        for path in module.rglob("controller/*.java"):
            yield path


def annotation_region(text: str, pos: int) -> str:
    """上一个方法结束 → 本方法方法体开始之间的文本（含注解与签名）。

    方法体起点按 ") {" 找：路径里的占位符（@PostMapping("/{deviceId}/custody")）含有大括号，
    直接 find("{") 会停在路径中间，把行内的 @RepeatSubmit 判成"缺失"。
    """
    start = text.rfind("\n}", 0, pos)
    start = 0 if start == -1 else start
    body = re.search(r"\)\s*\{", text[pos:])
    end = pos + body.start() if body else len(text)
    return text[start:end]


def method_name(text: str, pos: int) -> str:
    match = re.search(r"\bpublic\s+[\w<>\[\], .]+\s+(\w+)\s*\(", text[pos:pos + 800])
    return match.group(1) if match else "?"


def scan():
    rows = []
    for path in java_files():
        text = path.read_text(encoding="utf-8")
        for match in WRITE_MAPPING.finditer(text):
            pos = match.start()
            region = annotation_region(text, pos)
            rows.append({
                "file": path.name,
                "path": str(path),
                "mapping": match.group(1),
                "method": method_name(text, pos),
                "pos": pos,
                "has": "@RepeatSubmit" in region,
            })
    return rows


def apply(missing):
    by_file: dict[str, list[dict]] = {}
    for row in missing:
        by_file.setdefault(row["path"], []).append(row)

    added = 0
    for path_str, rows in by_file.items():
        path = Path(path_str)
        text = path.read_text(encoding="utf-8")
        # 从后往前插，避免偏移
        for row in sorted(rows, key=lambda r: -r["pos"]):
            pos = row["pos"]
            # 插在映射注解之前，保留原有缩进
            line_start = text.rfind("\n", 0, pos) + 1
            indent = text[line_start:pos]
            prefix = indent if indent.strip() == "" else "    "
            text = text[:pos] + "@RepeatSubmit\n" + prefix + text[pos:]
            added += 1
        if "import com.ruoyi.common.annotation.RepeatSubmit;" not in text:
            anchor = text.find("import com.ruoyi")
            if anchor == -1:
                pkg = text.find("package ")
                nl = text.find("\n", pkg)
                text = text[:nl + 1] + "\n" + IMPORT_LINE + text[nl + 1:]
            else:
                text = text[:anchor] + IMPORT_LINE + text[anchor:]
        path.write_text(text, encoding="utf-8")
        print(f"  写入 {path.name}（{len(rows)} 处）")
    return added


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="自动补注解（默认只报告）")
    args = parser.parse_args()

    rows = scan()
    for row in rows:
        row["exempt"] = EXEMPT.get((row["file"], row["method"]))
    missing = [r for r in rows if not r["has"] and not r["exempt"]]
    exempted = [r for r in rows if not r["has"] and r["exempt"]]
    print(f"写接口共 {len(rows)} 个：已带 @RepeatSubmit {len(rows) - len(missing) - len(exempted)} 个，"
          f"缺 {len(missing)} 个，豁免 {len(exempted)} 个")
    if exempted:
        print("\n豁免（有理由）：")
        for row in exempted:
            print(f"  {row['file']:<44} {row['method']:<16} {row['exempt']}")
    if missing:
        print("\n缺注解清单：")
        for row in missing:
            print(f"  {row['file']:<44} {row['mapping']:<12} {row['method']}")

    if args.apply and missing:
        print("\n开始补注解……")
        added = apply(missing)
        rows2 = scan()
        for row in rows2:
            row["exempt"] = EXEMPT.get((row["file"], row["method"]))
        missing2 = [r for r in rows2 if not r["has"] and not r["exempt"]]
        print(f"\n补了 {added} 处；复扫仍有 {len(missing2)} 个缺注解")
        return 0 if not missing2 else 2

    return 0 if not missing else 1


if __name__ == "__main__":
    sys.exit(main())
