"""P11 取证：关闭前 /profile 下 A 资产文件的匿名直出。

只读/临时落一个探针文件，取证后删除；不改业务数据。
"""

import json
import urllib.error
import urllib.request
from pathlib import Path

PROFILE = Path(r"D:\RuoYi-Vue\uploads_a")
PROBE = PROFILE / "asset" / "1" / "p11-probe.txt"
BASE = "http://127.0.0.1:18092"
OUT = Path(r"D:\GP-WebAutoTest\.local\aredesign\evidence\p11-profile-exposure.json")


def fetch(url):
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read(200).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(200).decode("utf-8", "replace")


def main():
    PROBE.parent.mkdir(parents=True, exist_ok=True)
    PROBE.write_text("P11 anonymous profile probe\n", encoding="utf-8")
    url = f"{BASE}/profile/asset/1/p11-probe.txt"
    status, body = fetch(url)
    result = {
        "url": url,
        "anonymousStatus": status,
        "bodyPrefix": body,
        "verdict": "EXPOSED" if status == 200 else "BLOCKED",
        "probeFile": str(PROBE),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    # 无论暴露还是已关闭，都删掉探针文件；只保留证据 JSON
    PROBE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
