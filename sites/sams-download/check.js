// With the preview served on port 8767:
// npx --package @playwright/cli playwright-cli -s=landing run-code --filename=sites/sams-download/check.js
async page => {
  const check = (condition, message) => { if (!condition) throw Error(message); };
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('http://127.0.0.1:8767/');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  check(await page.locator('h1').count() === 1, 'Missing unique page heading');
  check(await page.locator('[data-platform]').count() === 3, 'Missing platform download');
  check(await page.locator('h1').innerText() === 'Hysteria2 Client Gen3\nStable Release', 'Release title changed');
  for (const link of await page.locator('a[href^="#"]').all()) {
    const href = await link.getAttribute('href');
    if (href !== '#') check(await page.locator(href).count() === 1, 'Broken anchor: ' + href);
  }
  for (const width of [1440, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 960 });
    check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Overflow at ' + width);
    const slider = page.getByRole('slider', { name: 'Compare clients: slide right to reveal Gen3' });
    await slider.scrollIntoViewIfNeeded();
    const bounds = await page.locator('.comparison-window').boundingBox();
    await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2);
    await page.mouse.down();
    await page.mouse.move(bounds.x + bounds.width * .8, bounds.y + bounds.height / 2, { steps: 8 });
    await page.mouse.up();
    check(Number(await slider.inputValue()) >= 75, 'Comparison drag failed');
    await slider.focus();
    await slider.press('Home');
    check(await page.locator('.comparison-window').evaluate(el => el.style.getPropertyValue('--split') === '0%'), 'Previous client endpoint failed');
    await slider.press('End');
    check(await page.locator('.comparison-window').evaluate(el => el.style.getPropertyValue('--split') === '100%'), 'Gen3 endpoint failed');
    await slider.fill('50');
    await page.locator('.desktop-downloads summary').click();
    check(await page.locator('[data-platform="macos"]').isVisible(), 'Mac download is hidden');
    check(await page.locator('[data-platform="windows"]').isVisible(), 'Windows download is hidden');
    check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Download menu overflow at ' + width);
    await page.locator('.desktop-downloads summary').click();
    await page.getByText('Light', { exact: true }).click();
    check(await page.locator('.connection-visual').evaluate(el => getComputedStyle(el).backgroundColor === 'rgb(243, 240, 233)'), 'Light diagram failed');
    await page.getByText('Dark', { exact: true }).click();
    check(await page.locator('.connection-visual').evaluate(el => getComputedStyle(el).backgroundColor === 'rgb(16, 17, 20)'), 'Dark diagram failed');
  }
  await page.locator('#installation summary').click();
  check(await page.locator('#installation').getAttribute('open') !== null, 'Installation accordion failed');
  await page.locator('#installation summary').click();
  await page.locator('#portal').scrollIntoViewIfNeeded();
  await page.locator('#portal img').evaluate(image => image.decode());
  check(await page.locator('.connection-icons > g').count() === 3, 'Normal connection must have three endpoints');
  check(await page.locator('.connection-wires path').count() === 2, 'Normal connection must have two wires');
  await page.getByText('Light', { exact: true }).click();
  check(await page.locator('img').evaluateAll(images => images.every(img => img.complete && img.naturalWidth > 0)), 'An image failed to load');
  for (const [name, width] of [['desktop', 1440], ['mobile', 390]]) {
    await page.setViewportSize({ width, height: 960 });
    await page.evaluate(() => scrollTo(0, 0));
    await page.screenshot({ path: 'output/playwright/sams-download-' + name + '.png', fullPage: true });
  }
  check(errors.length === 0, errors.join('\n'));
  console.log('PASS: four viewport widths, desktop downloads, themes, installation notes, anchors and images.');
}
