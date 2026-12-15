import assert from "node:assert/strict";
export async function assign(page, btn, snap) {
  const identity = page.getByLabel("模拟身份");
  await btn("候选人档案");
  await page
    .getByLabel("上传简历")
    .setInputFiles({
      name: "demo.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("模拟简历：负责数据库查询性能优化。"),
    });
  await page.getByText(/已提取文字/).waitFor();
  await snap("profile");
  await btn("保存新版本");
  await btn("创建面试");
  await page.getByLabel("面试引擎").selectOption("local");
  await page.getByLabel("主问题数量").selectOption("1");
  await snap("settings");
  await btn("发布面试");
  await page.getByText(/已发布给/).waitFor();
  await snap("hr");
  await identity.selectOption("alice");
  await page.getByText("我的面试", { exact: false }).first().waitFor();
  await snap("candidate");
  assert.equal(await page.getByLabel("上传简历").count(), 0);
  assert.equal(await page.getByText("新建面试").count(), 0);
}
