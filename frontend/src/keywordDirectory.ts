import { all } from "./api";

// 关键字管理 · 加载操作目录
export async function keywordDirectory() {
  // 帮助页和步骤编辑器共用关键字目录，避免展示的参数规则与可选操作不同步。
  const rows = await all("/keywords");
  // 旧版 API 进程尚未重启时，只补齐内置帮助，保留管理员维护的说明与限制。
  if (rows.some((row) => !row.help?.scenario)) {
    const { default: guides } = await import(
      "../../platform_app/keyword_help.json"
    );
    for (const row of rows) {
      const guide = guides[row.code as keyof typeof guides];
      if (!row.help?.scenario && guide) row.help = guide;
    }
  }
  return rows;
}
