"""核对指定记录，避免用另一行的文本满足断言。"""
from playwright.sync_api import sync_playwright
from platform_app.worker.table_check import check_table


def test_record_checks_on_rendered_table():
    with sync_playwright() as driver:
        browser = driver.chromium.launch()
        page = browser.new_page()
        page.set_content("""
        <table><thead><tr><th>编号</th><th>状态</th></tr></thead><tbody>
        <tr><td>A</td><td>待验收</td></tr><tr><td>B</td><td>已完成</td></tr>
        </tbody></table>""")
        table = page.locator("table")
        key = dict(key_field="编号", key_value="A")

        def check(kind, **values):
            return check_table(table, dict(kind=kind, **values), 2000)[0]

        assert check("row_count", expected=2)
        assert check("row_exists", **key)
        assert check("row_missing", key_field="编号", key_value="C")
        assert not check("row_missing", key_field="错误表头", key_value="C")
        assert check("cell_contains", column="状态", expected="验收", **key)
        assert not check("cell_equals", column="状态", expected="已完成", **key)
        page.locator("tbody").evaluate("el=>el.append(el.rows[0].cloneNode(true))")
        assert not check("row_exists", **key)
        assert not check("cell_equals", column="状态", expected="待验收", **key)
        browser.close()
