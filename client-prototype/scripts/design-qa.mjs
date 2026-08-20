import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";

const output = new URL("../design-qa/", import.meta.url);
await mkdir(output, { recursive: true });

const browser = await chromium.launch({ channel: "msedge" });
const page = await browser.newPage({ viewport: { width: 1400, height: 1200 }, deviceScaleFactor: 1 });
const consoleErrors = [];
const failedResponses = [];
page.on("console", (message) => {
  if (message.type() === "error") consoleErrors.push(`${message.text()} ${message.location().url}`.trim());
});
page.on("response", (response) => {
  if (response.status() >= 400) failedResponses.push(`${response.status()} ${response.url()}`);
});

try {
  await page.goto("http://127.0.0.1:4173/", { waitUntil: "networkidle" });
  await page.getByTestId("device-picker").click();
  await page.getByTestId("device-option-pixel-10").click();

  const title = page.locator(".profile-copy h1");
  assert.equal(await page.getByTestId("signed-in").isVisible(), true);
  assert.equal(await page.getByText("切换节点", { exact: true }).count(), 0);
  assert.equal(await page.getByText("扫码导入", { exact: true }).count(), 0);
  assert.equal(await page.getByText("节点", { exact: true }).count(), 0);
  assert.equal(await page.getByText("日志", { exact: true }).count(), 0);
  assert.equal(await title.evaluate((element) => element.scrollWidth <= element.clientWidth), true);

  const toggle = page.getByTestId("connection-toggle");
  await toggle.click();
  assert.equal(await toggle.textContent(), "连接");
  await toggle.click();
  assert.equal(await toggle.textContent(), "断开");

  await page.mouse.move(8, 8);
  await page.locator(".home-screen").screenshot({ path: fileURLToPath(new URL("home-pixel.png", output)) });
  assert.deepEqual({ consoleErrors, failedResponses }, { consoleErrors: [], failedResponses: [] });

  const metrics = await page.evaluate(() => {
    const screen = document.querySelector('[data-testid="device-screen"]');
    const home = document.querySelector(".home-screen");
    const titleElement = document.querySelector(".profile-copy h1");
    if (!(screen instanceof HTMLElement) || !(home instanceof HTMLElement) || !(titleElement instanceof HTMLElement)) {
      throw new Error("QA elements missing");
    }
    return {
      browser: navigator.userAgent,
      deviceScreen: [screen.clientWidth, screen.clientHeight],
      homeScreen: [home.clientWidth, home.clientHeight],
      title: [titleElement.clientWidth, titleElement.scrollWidth],
      viewport: [window.innerWidth, window.innerHeight],
      deviceScaleFactor: window.devicePixelRatio,
    };
  });
  console.log(JSON.stringify(metrics, null, 2));
} finally {
  await browser.close();
}
