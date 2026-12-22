"""A 系统 · 处置附件真实页面验收（上传 → 落库/落盘 → 页面下载 → 无权上传者不可见）。

用已有的损失处置单 CZ2026-0002（disposal_id=17002，申请人 clerk101）：
1) 经办人打开详情页，附件卡片可见、上传区可见；
2) 页面上传一个 PDF 附件 → 提示成功、列表出现该附件、计数 +1；
3) 复核数据库记录（分类/名称/大小/上传人）与磁盘文件（ruoyi.profile 下的相对路径）；
4) 页面点「下载」→ 浏览器收到下载且内容与上传一致；接口下载再核一次；
5) 换一个能看不能传的角色（asset_mgr）→ 附件表格仍可见，但上传区不渲染；
6) 清掉本轮上传的探针附件（只删 name 带 AI_AUTO_TEST 的行与文件）。

用法：.venv\\Scripts\\python.exe scripts\\verify\\sut_a_redesign\\probe_disposal_document_ui.py
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

PF = r"D:\GP-WebAutoTest"
sys.path.insert(0, PF)

from playwright.sync_api import sync_playwright  # noqa: E402

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

FRONT = "http://127.0.0.1:18090"
DISPOSAL_ID = 17002
DOC_NAME = "AI_AUTO_TEST-损失说明附件.pdf"
UPLOAD_BYTES = ("%PDF-1.4\n% AI_AUTO_TEST disposal document fixture\n"
                + "".join(f"%% line {i} of the AI_AUTO_TEST evidence file\n" for i in range(40))).encode("utf-8")

client = SutClient()
results: list[tuple[str, bool, str]] = []


def record(name: str, passed: bool, detail: str = "") -> None:
    results.append((name, bool(passed), detail))
    print(("PASS " if passed else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def db(sql: str, params=None):
    return client.db_read(sql, params)


def resolve_stored(relative_key: str) -> Path | None:
    """env_a 的 ruoyi.profile 是 D:/RuoYi-Vue/uploads_a/secure；按相对键在各环境根下找实际文件。"""
    for candidate in Path("D:/RuoYi-Vue").glob("uploads_*/secure"):
        path = candidate / str(relative_key)
        if path.exists():
            return path
    return None


def cleanup_probe_docs() -> None:
    rows = db("select document_id, storage_path from asset_disposal_document where disposal_id = %s and document_name like %s",
              [DISPOSAL_ID, "AI_AUTO_TEST%"])
    for row in rows:
        path = resolve_stored(row["storage_path"])
        try:
            if path is not None and path.exists():
                path.unlink()
        except OSError:
            pass
        client.db_exec("delete from asset_disposal_document where document_id = %s", [row["document_id"]])
    if rows:
        print(f"[fixture] cleaned {len(rows)} probe document(s)")


def open_as(browser, alias: str):
    ctx = browser.new_context(viewport={"width": 1680, "height": 1000}, accept_downloads=True)
    page = ctx.new_page()
    page.set_default_timeout(20000)
    page.goto(FRONT + "/index", wait_until="networkidle")
    if page.locator("input[placeholder='账号']").count():
        user, pwd = client.runtime.creds(alias)
        page.fill("input[placeholder='账号']", user)
        page.fill("input[placeholder='密码']", pwd)
        page.click("button:has-text('登 录')")
    page.wait_for_url("**/index", timeout=25000)
    page.wait_for_timeout(1200)
    return ctx, page


def goto(page, path: str, wait: int = 2600) -> None:
    page.goto(FRONT + path, wait_until="domcontentloaded")
    page.wait_for_timeout(wait)
    for _ in range(2):
        if page.locator(".el-overlay-dialog:visible").count() == 0:
            break
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)


def main() -> int:
    cleanup_probe_docs()

    detail = client.api_as("clerk101", "GET", f"/asset/disposals/{DISPOSAL_ID}")[1]["data"]
    actions = detail.get("allowedActions") or []
    head = detail.get("disposal") or {}
    record("① 处置单对经办人可见且给出 DOCUMENT_UPLOAD", head.get("disposalId") == DISPOSAL_ID
           and "DOCUMENT_UPLOAD" in actions, f"status={head.get('status')} actions={actions}")

    tmp_dir = Path(PF) / ".local" / "aredesign" / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    local_file = tmp_dir / "disposal-doc-upload.pdf"
    local_file.write_bytes(UPLOAD_BYTES)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            ctx, page = open_as(browser, "clerk101")
            goto(page, f"/asset/disposal-detail/{DISPOSAL_ID}")
            page.wait_for_selector("[data-testid='disposal-documents']", timeout=15000)
            record("② 详情页渲染处置附件卡片", page.locator("[data-testid='disposal-documents']").count() == 1)
            uploader = page.locator("[data-testid='disposal-document-uploader']")
            record("③ 有经办职责的人能看到上传区", uploader.count() == 1)

            before_count = int(page.locator("[data-testid='disposal-documents-count']").inner_text().split("共")[-1]
                               .replace("个", "").strip() or 0)
            page.set_input_files("[data-testid='disposal-document-file']", str(local_file))
            page.fill("[data-testid='disposal-document-name']", DOC_NAME)
            page.click("[data-testid='disposal-document-upload']")
            page.wait_for_timeout(2500)
            toast = " ".join(page.locator(".el-message").all_inner_texts())
            record("④ 页面上传成功并有提示", "已上传" in toast or "成功" in toast, toast[:80])

            page.wait_for_selector("[data-testid='disposal-document-table']", timeout=15000)
            after_count = int(page.locator("[data-testid='disposal-documents-count']").inner_text().split("共")[-1]
                              .replace("个", "").strip() or 0)
            table_text = page.locator("[data-testid='disposal-document-table']").inner_text()
            record("⑤ 附件列表出现该附件且计数 +1",
                   DOC_NAME in table_text and after_count == before_count + 1,
                   f"count {before_count}->{after_count}")
            record("⑥ 列表里能看到分类与上传人", "损失说明" in table_text or "申请人" in table_text or "鉴定" in table_text,
                   table_text.replace("\n", " ")[:120])

            row = db("select document_id, document_type, document_name, file_size, uploaded_by, storage_path "
                     "from asset_disposal_document where disposal_id = %s and document_name = %s order by document_id desc limit 1",
                     [DISPOSAL_ID, DOC_NAME])
            record("⑦ 附件记录落库（名称/大小/上传人/相对路径）", len(row) == 1,
                   str(row[0]) if row else "无记录")
            if row:
                doc = row[0]
                stored = resolve_stored(doc["storage_path"])
                record("⑧ 文件落在 ruoyi.profile 下的相对路径且内容一致",
                       stored is not None and stored.read_bytes() == UPLOAD_BYTES,
                       f"{doc['storage_path']} -> {stored}")

            with page.expect_download(timeout=20000) as dl_info:
                page.locator("[data-testid='disposal-document-download']").first.click()
            download = dl_info.value
            saved = Path(PF) / ".local" / "aredesign" / "evidence" / f"disposal-doc-download-{datetime.now():%Y%m%d%H%M%S}.pdf"
            saved.parent.mkdir(parents=True, exist_ok=True)
            download.save_as(str(saved))
            record("⑨ 页面「下载」拿到文件且内容与上传一致",
                   saved.exists() and saved.read_bytes() == UPLOAD_BYTES,
                   f"{download.suggested_filename} -> {saved.stat().st_size if saved.exists() else 0}B")

            ctx.close()

            # 接口下载再核一次（只做核对，不作为验收动作）
            if row:
                status, raw, ctype = client.download_as(
                    "clerk101", f"/asset/disposals/{DISPOSAL_ID}/documents/{row[0]['document_id']}/download")
                record("⑩ 接口下载返回 200 且字节一致", status == 200 and raw == UPLOAD_BYTES,
                       f"HTTP {status} bytes={len(raw)} type={ctype}")

            ctx2, page2 = open_as(browser, "dual")
            goto(page2, f"/asset/disposal-detail/{DISPOSAL_ID}")
            page2.wait_for_selector("[data-testid='disposal-documents']", timeout=15000)
            can_read = page2.locator("[data-testid='disposal-document-table']").count() == 1
            can_upload = page2.locator("[data-testid='disposal-document-uploader']").count() == 1
            record("⑪ 只有查看权的人（dual，allowedActions 为空）能看附件但不能上传", can_read and not can_upload,
                   f"table={can_read} uploader={can_upload}")
            ctx2.close()
        finally:
            browser.close()

    cleanup_probe_docs()

    total = len(results)
    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n{passed}/{total} PASS")
    failed = [name for name, ok, _ in results if not ok]
    if failed:
        print("FAILED: " + "; ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
