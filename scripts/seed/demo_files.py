"""P12 演示数据集 —— 受控业务文件生成（真字节 PDF / PNG）。

存储契约与后端 `com.ruoyi.asset.security.AssetFileStorage`、`scripts/a/migrate_asset_files.py` 一致：

```text
物理根： <uploads>/secure            （本脚本默认 .local/aredesign/demo-uploads/secure）
DB 值：  只存相对键 asset/<deviceId>/<32hex>.pdf
        safety/<issueId>/<32hex>.png、inventory/<taskId>/<32hex>.png
解析：   root.resolve(key).normalize() 且必须 startsWith(root)
```

为什么文件不放在 `<uploads>/asset/...`：`/profile/**` 是静态目录 + permitAll，
文件只有在 `secure/` 下才只能经业务接口（对象 + 分类鉴权）读取。生成器**只写 secure/**，
并在 `--verify` 里断言公开命名空间（`<uploads>/{asset,safety,inventory}`）里 0 个业务文件。

所有文件名/字节都由 `hashlib` 决定，不使用 uuid4 / random 时间：同参数两次生成
必须得到完全相同的字节数与 SHA-256（幂等校验的一部分）。
"""

from __future__ import annotations

import hashlib
import pathlib
import struct
import zlib
from dataclasses import dataclass

SECURE_DIR = "secure"
NAMESPACES = ("asset", "safety", "inventory")


@dataclass(frozen=True)
class FileSpec:
    key: str          # 相对键，例如 asset/8001/ab12....pdf
    data: bytes
    content_type: str

    @property
    def size(self) -> int:
        return len(self.data)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


# --------------------------------------------------------------------------- 编码器


def _png(width: int, height: int, rows) -> bytes:
    raw = bytearray()
    for row in rows:
        raw.append(0)
        raw.extend(row)

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))


def mini_pdf(lines: list[str]) -> bytes:
    """一页最小合法 PDF（Helvetica，ASCII），用于说明书/合同/凭证等演示附件。"""

    def esc(text: str) -> str:
        # Helvetica/WinAnsi 字体只保证 ASCII；中文设备名以 ? 占位，文件仍是合法 PDF，
        # 内容用于验证「真实字节 + hash 一致」，不承担排版职责。
        text = text.encode("latin-1", "replace").decode("latin-1")
        return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")

    ops = ["BT"]
    for idx, line in enumerate(lines):
        size = 16 if idx == 0 else 11
        ops.append(f"/F1 {size} Tf")
        ops.append("1 0 0 1 60 {} Tm".format(800 - idx * 22))
        ops.append(f"({esc(line)}) Tj")
    ops.append("ET")
    stream = "\n".join(ops).encode("latin-1")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_at}\n%%EOF\n").encode()
    return bytes(out)


def _rng(seed: str):
    """由字符串种子派生一个确定性 64 位 LCG，避免依赖 random 的版本细节。"""
    state = int(hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16], 16)

    class _R:
        def next(self) -> int:
            nonlocal state
            state = (state * 6364136223846793005 + 1442695040888963407) & 0xFFFFFFFFFFFFFFFF
            return (state >> 33) & 0x7FFFFFFF

        def randint(self, lo: int, hi: int) -> int:
            if hi <= lo:
                return lo
            return lo + self.next() % (hi - lo + 1)

        def uniform(self, lo: float, hi: float) -> float:
            return lo + (hi - lo) * (self.next() / 0x7FFFFFFF)

    return _R()


def photo_png(seed: str, width: int = 480, height: int = 360) -> bytes:
    """「现场照片」质感示例图：地面/墙面、机身、铭牌、缺陷点与颗粒。"""
    rnd = _rng(seed)
    left, top = rnd.randint(40, 110), rnd.randint(30, 80)
    right = min(width - 30, left + rnd.randint(150, 250))
    bottom = min(height - 20, top + rnd.randint(120, 200))
    plate_top = top + 26
    defect_x = rnd.randint(left + 15, max(left + 16, right - 40))
    defect_y = rnd.randint(top + 70, max(top + 71, bottom - 20))
    rows = []
    for y in range(height):
        row = bytearray()
        wall = 26 + int(38 * y / height)
        for x in range(width):
            if left <= x <= right and top <= y <= bottom:
                base = 150 if y < top + 18 else 118
                if (x - left) % 46 < 3:
                    base += 12
                if right - 62 <= x <= right - 12 and plate_top <= y <= plate_top + 26:
                    base = 232
                if abs(x - defect_x) < 11 and abs(y - defect_y) < 7:
                    base = 74
            elif x < left or x > right:
                base = wall
            else:
                base = wall + 6
            grain = rnd.randint(-7, 7)
            row += bytes((max(0, min(255, base + grain + 4)),
                          max(0, min(255, base + grain)),
                          max(0, min(255, base + grain - 5))))
        rows.append(row)
    return _png(width, height, rows)


def scan_page(seed: str, width: int = 620, height: int = 860) -> bytes:
    """「扫描件」质感文档页：标题条、正文行、表格线、印章。"""
    rnd = _rng(seed)
    paper = (250, 249, 245)
    ink = (58, 58, 62)
    frame = (188, 188, 194)
    stamp = (176, 62, 58)

    text_lines = []
    cursor = 190
    while cursor < height - 170:
        text_lines.append((cursor, int(width * rnd.uniform(0.35, 0.95))))
        cursor += (22, 26, 30)[rnd.next() % 3]
        if rnd.next() % 100 < 18:
            cursor += 14
    table_top, table_bottom = cursor + 20, min(cursor + 190, height - 70)
    table_rows = [table_top, table_top + 40, table_top + 80, table_top + 120, table_bottom]
    stamp_cx, stamp_cy, stamp_r = width - 110, table_bottom + 46, 44

    rows = []
    for y in range(height):
        line = bytearray()
        for x in range(width):
            color = paper
            if 96 <= y < 150:
                color = ink
            else:
                for line_y, line_w in text_lines:
                    if line_y <= y < line_y + 7 and 60 <= x < 60 + line_w:
                        color = (120, 120, 126)
                if table_top <= y <= table_bottom and 60 <= x <= width - 60:
                    if y in table_rows or x in (60, 230, 400, width - 60):
                        color = frame
                    if y in (table_top, table_bottom):
                        color = ink
            if abs((((x - stamp_cx) ** 2 + (y - stamp_cy) ** 2) ** 0.5) - stamp_r) < 3:
                color = stamp
            line += bytes(color)
        rows.append(line)
    return _png(width, height, rows)


# --------------------------------------------------------------------------- 业务文件


def _key(namespace: str, scope, kind: str, code: str, ext: str) -> str:
    digest = hashlib.sha256(f"{namespace}|{scope}|{kind}|{code}".encode("utf-8")).hexdigest()[:32]
    return f"{namespace}/{scope}/{digest}.{ext}"


def manual_document(device_id: int, asset_code: str, device_name: str, model: str, ext: str = "pdf") -> FileSpec:
    """技术说明书：TECH 级，获准使用者可读（含借用者）。"""
    if ext == "pdf":
        payload = mini_pdf([
            "Equipment Manual (Demo Fixture)",
            f"Asset code : {asset_code}",
            f"Device     : {device_name}",
            f"Model      : {model}",
            "Section 1  Safety notices and grounding",
            "Section 2  Installation and environment",
            "Section 3  Operating procedure",
            "Section 4  Maintenance and calibration interval",
            "Generated for the A-system demo dataset; real bytes, no external content.",
        ])
        ctype = "application/pdf"
    else:
        payload = scan_page(f"manual|{asset_code}")
        ctype = "image/png"
    return FileSpec(_key("asset", device_id, "manual", asset_code, ext), payload, ctype)


def sensitive_document(device_id: int, asset_code: str, kind: str) -> FileSpec:
    """合同/发票/财务凭证：SENSITIVE 级，仅敏感档案岗位可读。"""
    titles = {
        "CONTRACT": "Purchase Contract (Demo Fixture)",
        "INVOICE": "Supplier Invoice (Demo Fixture)",
        "FINANCE": "Finance Posting Voucher (Demo Fixture)",
        "DISPOSAL": "Disposal Certificate (Demo Fixture)",
    }
    title = titles.get(kind, "Business Document (Demo Fixture)")
    if kind == "INVOICE":
        payload = scan_page(f"{kind}|{asset_code}")
        ctype = "image/png"
        ext = "png"
    else:
        payload = mini_pdf([
            title,
            f"Asset code : {asset_code}",
            "This file is a deterministic fixture with real bytes.",
            "Access is restricted to authorized asset/finance/audit roles.",
        ])
        ctype = "application/pdf"
        ext = "pdf"
    return FileSpec(_key("asset", device_id, kind.lower(), asset_code, ext), payload, ctype)


def safety_photo(issue_id: int, phase: str, code: str) -> FileSpec:
    payload = photo_png(f"safety|{code}|{phase}")
    return FileSpec(_key("safety", issue_id, phase.lower(), code, "png"), payload, "image/png")


def inventory_evidence(task_id: int, code: str, kind: str = "png") -> FileSpec:
    if kind == "pdf":
        payload = mini_pdf([
            "Inventory Counting Sheet (Demo Fixture)",
            f"Task code : {code}",
            "Baseline snapshot and on-site counting record.",
        ])
        return FileSpec(_key("inventory", task_id, "sheet", code, "pdf"), payload, "application/pdf")
    payload = photo_png(f"inventory|{code}")
    return FileSpec(_key("inventory", task_id, "site", code, "png"), payload, "image/png")


# --------------------------------------------------------------------------- 落盘/核对


def secure_root(uploads: pathlib.Path) -> pathlib.Path:
    return pathlib.Path(uploads).resolve() / SECURE_DIR


def write_files(uploads: pathlib.Path, specs: list[FileSpec], clean: bool = True) -> dict:
    root = secure_root(uploads)
    uploads = pathlib.Path(uploads).resolve()
    if clean and root.is_dir():
        # 只清 namespace 目录，且必须先确认 root 在 uploads 之内
        if not str(root).startswith(str(uploads)):
            raise SystemExit(f"拒绝清理越界目录：{root}")
        for ns in NAMESPACES:
            folder = root / ns
            if not folder.is_dir():
                continue
            for path in sorted(folder.rglob("*"), key=lambda p: len(p.parts), reverse=True):
                if path.is_file():
                    path.unlink()
                elif path.is_dir():
                    try:
                        path.rmdir()
                    except OSError:
                        pass
    written = 0
    total = 0
    for spec in specs:
        target = root / spec.key
        if not str(target.resolve()).startswith(str(root)):
            raise SystemExit(f"文件键越界：{spec.key}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(spec.data)
        written += 1
        total += spec.size
    return {"count": written, "bytes": total, "root": str(root)}


def manifest(specs: list[FileSpec]) -> dict:
    lines = [f"{s.key}\t{s.size}\t{s.sha256}" for s in sorted(specs, key=lambda x: x.key)]
    digest = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
    return {
        "count": len(specs),
        "bytes": sum(s.size for s in specs),
        "sha256": digest,
        "byNamespace": {
            ns: {
                "count": sum(1 for s in specs if s.key.split("/")[0] == ns),
                "bytes": sum(s.size for s in specs if s.key.split("/")[0] == ns),
            }
            for ns in NAMESPACES
        },
    }


def secure_file_count(uploads: pathlib.Path) -> int:
    root = secure_root(uploads)
    if not root.is_dir():
        return 0
    return sum(1 for p in root.rglob("*") if p.is_file())


def public_namespace_files(uploads: pathlib.Path) -> list[str]:
    """`<uploads>/{asset,safety,inventory}` 下的业务文件（必须为 0）。"""
    root = pathlib.Path(uploads).resolve()
    found: list[str] = []
    for ns in NAMESPACES:
        folder = root / ns
        if not folder.is_dir():
            continue
        for path in folder.rglob("*"):
            if path.is_file():
                found.append(path.relative_to(root).as_posix())
    return sorted(found)


def verify_files(uploads: pathlib.Path, rows: list[dict]) -> dict:
    """按 DB 行（storage_path/file_size/file_hash）核对受控文件真实存在且一致。"""
    root = secure_root(uploads)
    missing, mismatch = [], []
    for row in rows:
        key = row.get("storage_path")
        target = (root / key).resolve() if key else None
        if not key or target is None or not str(target).startswith(str(root)) or not target.is_file():
            missing.append(key)
            continue
        payload = target.read_bytes()
        if len(payload) != int(row.get("file_size") or -1) or \
                hashlib.sha256(payload).hexdigest() != (row.get("file_hash") or ""):
            mismatch.append(key)
    return {
        "rows": len(rows),
        "missing": missing,
        "mismatch": mismatch,
        "publicNamespaceFiles": public_namespace_files(uploads),
    }
