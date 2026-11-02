"""Release check of repository candidates against this machine's configured secret values."""

import json
import re
import subprocess
from datetime import datetime, timezone

from sqlalchemy.engine import make_url

from platform_app.factory import ROOT


def main():
    configured = []
    config_path = ROOT / ".local/config.json"
    if config_path.exists():
        config = json.loads(config_path.read_text(encoding="utf-8"))
        configured += [
            config.get("jwt_secret"),
            config.get("encryption_key"),
            make_url(config["database_url"]).password,
        ]
    for name in ["credentials.json", "ruoyi.json"]:
        path = ROOT / ".local" / name
        if path.exists():
            values = json.loads(path.read_text(encoding="utf-8"))
            configured += (
                [values["password"]] if "password" in values else [row["password"] for row in values.values()]
            )
    configured = [value for value in configured if isinstance(value, str) and len(value) >= 6]
    candidates = (
        subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=ROOT,
            capture_output=True,
            check=True,
        )
        .stdout.decode("utf-8")
        .split("\0")
    )
    findings, count = [], 0
    jwt = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
    for name in candidates:
        if not name:
            continue
        path = ROOT / name
        if not path.is_file() or path.suffix.lower() in {".png", ".jpg", ".gif", ".ico", ".pdf"}:
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        count += 1
        if any(value in content for value in configured):
            findings.append({"file": name, "reason": "configured secret present"})
        if jwt.search(content):
            findings.append({"file": name, "reason": "recoverable JWT present"})
    result = {
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "text_files_checked": count,
        "passed": not findings,
        "findings": findings,
        "scope": "Git tracked and unignored candidate text files; image masking verified separately",
    }
    (ROOT / "docs/evidence/secret-scan-p1.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Release secret check: {count} text files, {len(findings)} findings (values never printed)")
    if findings:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
