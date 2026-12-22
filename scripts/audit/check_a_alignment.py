# -*- coding: utf-8 -*-
"""A 区四面对齐静态检查（只读）：菜单 ↔ 组件 ↔ 路由 ↔ 权限点。

回答四个问题：
  1. 41 个 C 菜单的 component 在 RuoYi-Vue3/src/views 下存在吗？→ 不存在就是打开即白屏
  2. 每个 C 菜单的 perms 在后端 @PreAuthorize 里出现过吗？→ 没出现就是永远 403
  3. 后端每个 A 区接口的权限点，有菜单/按钮行对应吗？→ 没对应就是"接口有、入口无"
  4. F 类型按钮权限点是否都能在后端找到

用法： .venv\\Scripts\\python.exe -B .local\check_a_alignment.py
"""
import json
import re
from pathlib import Path

import pymysql

ROOT = Path(r"D:\GP-WebAutoTest")
VIEWS = Path(r"D:\RuoYi-Vue3\src\views")
BACKEND_MODULES = [Path(r"D:\RuoYi-Vue") / m for m in
                   ("ruoyi-asset", "ruoyi-system", "ruoyi-quartz", "ruoyi-admin",
                    "ruoyi-generator", "ruoyi-framework")]
E = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
M = E["mysql"]
DB = "ry_asset_verify_20261122"


def connect():
    return pymysql.connect(host=M["host"], port=M["port"], user=M["root_user"],
                           password=M["root_password"], database=DB,
                           charset="utf8mb4", autocommit=True)


def backend_perms():
    """从 .java 源码抽所有 @PreAuthorize 里的权限点字符串（覆盖全后端模块）。"""
    perms = set()
    pat = re.compile(r"@PreAuthorize\((.*?)\)\s*(?:\n|\r\n|public|@)", re.S)
    for module in BACKEND_MODULES:
        for f in module.rglob("*.java"):
            text = f.read_text(encoding="utf-8", errors="ignore")
            for m in pat.finditer(text):
                for p in re.findall(r"'([a-zA-Z0-9_:]+)'|\"([a-zA-Z0-9_:]+)\"", m.group(1)):
                    v = p[0] or p[1]
                    if ":" in v and not v.startswith("@"):
                        perms.add(v)
    return perms


def main():
    c = connect()
    cur = c.cursor()
    cur.execute("SELECT menu_id,menu_name,parent_id,order_num,path,component,menu_type,visible,"
                "status,perms FROM sys_menu ORDER BY menu_id")
    rows = cur.fetchall()
    by_id = {r[0]: r for r in rows}

    def route_of(row):
        parts, r = [], row
        while r is not None:
            seg = (r[4] or "").strip("/")
            if seg and seg != "#":
                parts.append(seg)
            p = by_id.get(r[2])
            if p is None or p[6] not in ("M", "C"):
                break
            r = p
        return "/" + "/".join(reversed(parts))

    cs = [r for r in rows if r[6] == "C"]
    fs = [r for r in rows if r[6] == "F"]
    ms = [r for r in rows if r[6] == "M"]
    be = backend_perms()

    print(f"菜单：M={len(ms)} C={len(cs)} F={len(fs)}；后端权限点 {len(be)} 个\n")

    print("=" * 96)
    print("① 菜单 → 组件文件（component 指向的 .vue 存在吗）")
    print("=" * 96)
    missing_component = []
    for r in sorted(cs, key=lambda x: x[0]):
        comp = (r[5] or "").strip()
        if not comp:
            print(f"  ⚠ {r[0]:<6}{r[1]:<18} component 为空（route={route_of(by_id[r[0]])}）")
            missing_component.append(r)
            continue
        p = VIEWS / (comp + ".vue")
        alt = VIEWS / comp / "index.vue"
        if not p.exists() and not alt.exists():
            print(f"  ✗ {r[0]:<6}{r[1]:<18}{comp:<34}→ 文件不存在")
            missing_component.append(r)
    if not missing_component:
        print("  全部 41 个 C 菜单的组件文件都存在")
    print(f"  结论：缺失 {len(missing_component)} 个\n")

    print("=" * 96)
    print("② 菜单 perms → 后端 @PreAuthorize（权限点在后端存在吗）")
    print("=" * 96)
    ghost = []
    for r in sorted(cs, key=lambda x: x[0]):
        perm = (r[9] or "").strip()
        if not perm:
            print(f"  ⚠ {r[0]:<6}{r[1]:<18} perms 为空（页面不校验权限，任何人可进）")
            continue
        if perm not in be:
            print(f"  ✗ {r[0]:<6}{r[1]:<18}{perm:<36}后端无此权限点")
            ghost.append(r)
    print(f"  结论：菜单权限点在后端找不到的 {len(ghost)} 个\n")

    print("=" * 96)
    print("③ F 按钮权限点 → 后端（按钮有、接口无 → 点了必 403）")
    print("=" * 96)
    ghost_f = [r for r in fs if (r[9] or "").strip() and (r[9] or "").strip() not in be]
    for r in sorted(ghost_f, key=lambda x: x[0]):
        print(f"  ✗ {r[0]:<6}{r[1]:<20}{r[9]:<40}后端无此权限点")
    print(f"  结论：F 按钮权限点共 {len(fs)} 个，后端找不到 {len(ghost_f)} 个\n")

    print("=" * 96)
    print("④ 后端权限点 → 菜单行（接口要求了，但没有任何菜单/按钮声明它）")
    print("=" * 96)
    db_perms = {(r[9] or "").strip() for r in rows if (r[9] or "").strip()}
    a_be = {p for p in be if p.startswith("asset:")}
    orphan = sorted(a_be - db_perms)
    for p in orphan:
        print(f"  ✗ {p:<44}菜单里没有对应行")
    print(f"  结论：A 区后端权限点 {len(a_be)} 个，菜单未声明 {len(orphan)} 个\n")

    print("=" * 96)
    print("⑤ 隐藏菜单 / 停用菜单 / 无权限点页面 汇总")
    print("=" * 96)
    for r in sorted(cs, key=lambda x: x[0]):
        if r[7] == "1" or r[8] != "0":
            print(f"  {r[0]:<6}{r[1]:<18}visible={r[7]} status={r[8]} route={route_of(by_id[r[0]])}")
    print(f"\n  隐藏 {len([r for r in cs if r[7]=='1'])} 个，停用 {len([r for r in cs if r[8]!='0'])} 个")

    cur.close()
    c.close()
    return 0 if not (missing_component or ghost or ghost_f or orphan) else 1


if __name__ == "__main__":
    raise SystemExit(main())
