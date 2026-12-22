"""把 P1 夹具账号的本地口令与库内 BCrypt 对齐（走真实 ``resetPwd`` 接口）。

**已不需要**：``prepare_accounts.py`` 现在单遍幂等，遇到「账号存在但本地口令对不上」
会自己走 ``PUT /system/user/resetPwd`` 重置并回写 ``.local`` 运行时配置。
这个脚本保留为兼容入口：只对齐口令，不碰业务授权。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.verify.sut_a_redesign.prepare_accounts import repair_passwords  # noqa: E402


def main() -> int:
    report = repair_passwords()
    print(json.dumps(report, ensure_ascii=False))
    if report["missing"]:
        print("提示：以下别名在库里没有账号（先跑 prepare_accounts.py）:",
              ", ".join(report["missing"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
