import { checkFollowup } from "./check-playback.mjs";
import { assign } from "./assignment.mjs";
const { chromium } = require("playwright-core");
import path from "node:path";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const require = createRequire(new URL("../../frontend/package.json", import.meta.url));
const folder = path.resolve(import.meta.dirname, "../../.runtime");
const browser = await chromium.launch({
  channel: "chrome",
  args: [
    "--use-fake-ui-for-media-stream",
    "--use-fake-device-for-media-stream",
    "--autoplay-policy=no-user-gesture-required",
    "--use-file-for-fake-audio-capture=" + path.join(folder, "answer.wav"),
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
try {
  await page.goto("http://127.0.0.1:8765/", { waitUntil: "networkidle" });
  await assign(page, btn, snap);
  await snap("home");
  await btn("测试麦克风");
  await page.waitForFunction(
    () => document.querySelector("meter")?.value > 5,
    null,
    { timeout: 8000 },
  );
  await btn("结束测试");

  await btn("开始面试");
  await page.locator(".dialogue").waitFor();
  await snap("room");
  await page.getByText("正在提问").waitFor({ timeout: 32000 });
  await page.getByText("等待回答").waitFor({ timeout: 20000 });
  assert(await page.locator("audio").evaluate((a) => a.currentTime > 0));
  console.log("LiveKit playback OK");
  await btn("语音回答");
  await page.getByText("正在倾听").waitFor();
  await page.waitForFunction(
    () =>
      document.querySelectorAll("meter").length === 2 &&
      Array.from(document.querySelectorAll("meter")).every((m) => m.value > 5),
    null,
    { timeout: 8000 },
  );
  await page.waitForFunction(
    () => document.querySelector("textarea")?.value.length > 0,
    null,
    { timeout: 8000 },
  );
  await snap("mic");
  console.log("Both meters and live transcript OK");
  await page.waitForTimeout(2300);
  await btn("回答完毕");
  await page.waitForFunction(
    () => !document.querySelector("textarea").disabled,
  );
  const text = await page.locator("textarea").inputValue();
  console.log("Recognition:", text);
  assert(text.length > 0);
  await page.locator("textarea").fill("我负责提高后端性能。");
  await btn("提交回答");
  await page.getByText(/题.*追问/).waitFor({ timeout: 24000 });
  await checkFollowup(page, "等待回答");
  await btn("语音回答");
  await page.getByText("正在倾听").waitFor();
  await page.waitForFunction(
    () => document.querySelector("textarea")?.value.length > 0,
    null,
    { timeout: 9000 },
  );
  await btn("回答完毕");
  await page.waitForFunction(
    () => !document.querySelector("textarea").disabled,
  );
  console.log("second answer OK");
  await page.locator("textarea").fill("响应时间减少了50%。");
  await btn("提交回答");
  await page.getByText("面试已完成").waitFor();
  assert.equal(await page.getByText("下载报告").count(), 0);
  const select = page.getByLabel("模拟身份");
  await select.selectOption("hr");
  await btn("查看报告");
  await page.getByText("逐题回顾").waitFor();
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    btn("下载报告"),
  ]);
  assert.equal(await download.failure(), null);
  assert.equal(download.suggestedFilename(), "interview.json");
  await snap("report");
  await page.locator(".toprow button").click();
  await btn("调用记录");
  await page.locator(".trace").first().waitFor();
  await page.getByText("export_report", { exact: true }).first().waitFor();
  await page.getByText("评价字段权限 · followup", { exact: true }).first().waitFor();
  await page.getByText(/评价字段权限 · accuracy、clarity、depth、evidence、suggestion/).first().waitFor();
  console.log("traces", await page.locator(".trace").count());
  await snap("traces");
  await page
    .locator("aside")
    .screenshot({ path: path.join(folder, "audit-panel.png") });
  console.log("OK");
} catch (e) {
  console.log((await page.locator("body").innerText()).slice(0, 400));
  throw e;
} finally {
  await browser.close();
}
