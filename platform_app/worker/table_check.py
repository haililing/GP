"""网页数据表格同行定位与单元格断言辅助模块（worker/table_check.py）。

职责概述：
在单次浏览器 DOM 脚本执行（READ_TABLE）中同时完成加载遮罩检测、表头列名索引解析、唯一业务键所在行锁定（key_field = key_value）及同行目标列取值（column），
彻底避免分步读取期间因列表异步重排导致的跨行误判。支持 row_exists / row_missing / row_count / cell_equals / cell_contains 五种表格断言。
"""

# 一次读取完成表头解析、行筛选和取值，避免表格刷新后按旧行号读到另一条记录。
# Element Plus 的表头与表体可能分属两张表。当前只处理单层、无合并单元格的可见数据行。
READ_TABLE = r"""
(root, params) => {
  const clean = s => String(s ?? "").replace(/\s+/g, " ").trim();
  const visible = el => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden";
  const text = el => clean(el.innerText);
  if (root.getAttribute("aria-busy")==="true" ||
      [...root.querySelectorAll(".el-loading-mask")].some(visible)) return {problem:"列表加载中"};
  const ep = root.classList.contains("el-table");
  const header = ep ? root.querySelector(".el-table__header thead") : root.querySelector("thead");
  const body = ep ? root.querySelector(".el-table__body tbody") : root.querySelector("tbody");
  if (!header || !body || header.rows.length !== 1) return {problem:"需要单层表头与表体"};
  const headers = [...header.rows[0].cells].map(text);
  const rows = [...body.rows].filter(r => visible(r) && (!ep || r.classList.contains("el-table__row")));
  if (rows.some(r => [...r.cells].some(c => c.colSpan !== 1 || c.rowSpan !== 1)))
    return {problem:"无法按列检查合并单元格"};
  if (params.kind==="row_count") return {count:rows.length};
  const index = name => headers.indexOf(name) === headers.lastIndexOf(name) ? headers.indexOf(name) : -1;
  const key = index(params.key_field);
  const col = params.column ? index(params.column) : key;
  if (key < 0 || col < 0) return {problem:"表头缺失或同名列不唯一"};
  if (rows.some(r => !r.cells[key] || !r.cells[col])) return {problem:"表格列数与表头不符"};
  const matches = rows.filter(r => text(r.cells[key]) === clean(params.key_value));
  const result = {count:matches.length};
  if (matches.length === 1 && params.column) result.value = text(matches[0].cells[col]);
  return result;
}
"""


# 表格同行断言按业务键匹配记录，再比较该行目标列。例如工单状态必须来自指定工单，其他行的“已完成”不能算通过。
def check_table(locator, params, timeout):
    # key_field 和 key_value 指定业务记录，column 指定要比较的字段。例如按工单编号找到对应的状态。
    actual = locator.evaluate(READ_TABLE, params, timeout=timeout)
    actual.update({k: params[k] for k in ("key_field", "key_value", "column") if k in params})
    kind = params["kind"]
    count = actual.get("count")
    # 缺少表头或仍在加载时没有可靠的匹配数。即使期望记录不存在，也不能把读取失败当成零行。
    if count is None:
        return False, actual
    if kind == "row_count":
        return count == params["expected"], actual
    if kind == "row_missing":
        return count == 0, actual
    # 存在性和单元格检查都要求业务键唯一，重号时拒绝任取第一行。
    if count != 1:
        actual["problem"] = "未找到目标记录" if not count else "定位值对应多行，请改用唯一编号"
        return False, actual
    if kind == "row_exists":
        return True, actual
    expected = " ".join(params["expected"].split())
    return (expected in actual["value"] if kind == "cell_contains" else expected == actual["value"]), actual
