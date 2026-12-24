import { checkFollowup } from "./check-playback.mjs";
import { assign } from "./assignment.mjs";
import path from "node:path";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const require = createRequire(new URL("../../frontend/package.json", import.meta.url));
const { chromium } = require("playwright-core");
const folder = path.resolve(import.meta.dirname, "../../.runtime");
const browser = await chromium.launch({
  channel: "chrome",
  args: [
    "--use-fake-ui-for-media-stream",
    "--use-fake-device-for-media-stream",
    "--autoplay-policy=no-user-gesture-required",
    "--use-file-for-fake-audio-capture=" + path.join(folder, "automatic.wav"),
  ],
});
const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
page.on("pageerror", (e) => console.error(e.message));
page.on("response", (r) => {
  if (r.status() >= 400) console.log(r.url(), r.status());
});
const btn = (name) => page.getByRole("button", { name, exact: true }).click();
const snap = (name) =>
  page.screenshot({ path: path.join(folder, name + ".png"), fullPage: true });

let posts = 0;
page.on("request", (req) => {
  if (req.url().endsWith("/answer")) posts++;
});
try {
  await page.goto("http://127.0.0.1:8765/", { waitUntil: "networkidle" });
  await assign(page, btn, snap);

  await btn("开始面试");
  await page.getByText("正在提问").waitFor({ timeout: 32000 });
  await page.getByRole("checkbox", { name: /自动接话/ }).check();
  await page.getByText("正在倾听").waitFor({ timeout: 20000 });
  console.log("Listening after initial playback");
  await page.getByText(/题.*追问/).waitFor({ timeout: 24000 });
  await checkFollowup(page, "正在倾听");
  console.log("Auto answer advanced the graph");
  await page.getByText("面试已完成").waitFor({ timeout: 19000 });
  assert.equal(posts, 0);
  console.log("No browser answer posts. Report ready.");
  await page.getByLabel("模拟身份").selectOption("hr");
  await btn("调用记录");
  await page.locator(".trace").first().waitFor();
  await snap("trace-new");
  await page.locator("aside button").click();
  const select = page.getByLabel("模拟身份");
  await select.selectOption("bob");
  await page.getByText("暂无分配给你的面试").waitFor();
  await select.selectOption("hr");
  await btn("查看报告");
  await page.getByText("下载报告").waitFor();
  await page.locator(".toprow button").click();
  await btn("工具权限");
  await page.getByText("工具注册表").waitFor();
  const tools = page.locator('[data-access="tools"] .capability');
  await tools.nth(3).waitFor();
  assert.equal(await tools.count(), 4);
  const dataAccess = page.locator('details[data-access="operations"]');
  assert.equal(await dataAccess.locator(".capability:visible").count(), 0);
  await dataAccess.locator("summary").click();
  assert.equal(await dataAccess.locator(".capability:visible").count(), 5);
  await dataAccess.locator("summary").click();
  await snap("hr-tools");
  console.log("Mock JWT account switching OK");
} catch (e) {
  console.log((await page.locator("body").innerText()).slice(0, 390));
  throw e;
} finally {
  await browser.close();
}
