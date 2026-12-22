// artifacts.ts　截图加载工具。
// 把有权限限制的产物转换成浏览器可展示的临时地址。

import { http } from "./api";

/** 证据图片是受保护的二进制，只能用带 token 的请求取回再转成 object URL。
 *  每个组件持有自己的 loader，卸载时统一 revoke，避免 blob 泄漏。 */
export function createArtifactLoader() {
  const urls = new Map<number, string>();
  const pending = new Map<number, Promise<string>>();

  // 同一编号的图片可能被多处引用，复用加载结果可以减少重复下载。
  async function url(id?: number | null): Promise<string> {
    if (!id) return "";
    const hit = urls.get(id);
    if (hit) return hit;
    const flight = pending.get(id);
    if (flight) return flight;
    const task = http
      .get(`/artifacts/${id}`, { responseType: "blob" })
      .then((res) => {
        const value = URL.createObjectURL(res.data);
        urls.set(id, value);
        return value;
      })
      .finally(() => pending.delete(id));
    pending.set(id, task);
    return task;
  }

  // 离开页面后释放临时对象地址，避免连续浏览报告时一直占用图片内存。
  function revoke() {
    for (const value of urls.values()) URL.revokeObjectURL(value);
    urls.clear();
    pending.clear();
  }

  return { url, revoke };
}
