type Target = {
  name: string;
  locator_type?: string;
  locator_value?: string;
};

// 只解释明确的整页定位，不把 body 下的表格、弹窗等子元素当成整页。
export function isPageBody(element?: Target) {
  return element?.locator_type === "css" && element.locator_value?.trim() === "body";
}

export function assertionTarget(element?: Target) {
  return isPageBody(element) ? "当前页全部内容" : element?.name;
}
