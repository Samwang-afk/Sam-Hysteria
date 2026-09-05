// playwright-cli run-code --filename=scripts/check-rule.js (local Vite server required)
async (page) => {
  const origin = await page.evaluate(() => location.origin);
  const check = (value, message) => { if (!value) throw new Error(message); };
  await page.goto(origin + '/?preview=connected');
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.evaluate(() => localStorage.removeItem('sam-reduce-motion'));
  await page.reload();
  await page.waitForFunction(() => getComputedStyle(document.querySelector('.rule-indicator > span')).opacity === '1');
  check(await page.locator('.direct-route').count() === 0, 'Rolled back arc must be removed');
  for (const width of [920, 320]) {
    await page.setViewportSize({ width, height: 844 });
    check(await page.evaluate(() => {
      const r = document.querySelector('.rule-indicator').getBoundingClientRect();
      const laptop = document.querySelector('.button-core').getBoundingClientRect();
      return r.left >= 0 && r.right <= innerWidth && Math.abs(r.left + r.width / 2 - laptop.left - laptop.width / 2) < 1 && r.bottom < laptop.top;
    }), 'Rule label must stay above and centered on Local at ' + width);
  }
  for (const mode of ['global', 'rule']) {
    await page.locator('#route-mode').click();
    await page.locator(`[data-mode="${mode}"]`).click();
    await page.waitForFunction(expected => document.querySelector('.connection').dataset.rule === expected, String(mode === 'rule'));
    await page.keyboard.press('Escape');
    check(await page.locator('.rule-indicator').getAttribute('aria-hidden') === String(mode !== 'rule'), 'Rule annotation leaked across modes');
  }
  await page.locator('#disconnect').click();
  await page.waitForFunction(() => document.querySelector('.center-stage').dataset.phase === 'ready');
  check(await page.locator('.rule-indicator').getAttribute('aria-hidden') === 'true', 'Disconnected route must hide Rule label');
  await page.locator('#change-node').click();
  await page.locator('[data-node="hk-prem"]').click();
  await page.locator('#connect').click();
  check(await page.locator('.rule-indicator').getAttribute('aria-hidden') === 'true', 'Rule label appeared before connection completion');
  await page.waitForFunction(() => document.querySelector('.connection').dataset.motion === 'connected');
  await page.waitForFunction(() => getComputedStyle(document.querySelector('.rule-indicator > span')).opacity === '1');
  check(await page.locator('.rule-indicator').evaluate(el => {
    const r = el.getBoundingClientRect(), laptop = document.querySelector('.button-core').getBoundingClientRect();
    return Math.abs(r.left + r.width / 2 - laptop.left - laptop.width / 2) < 1;
  }), 'Ordinary node must retain Local alignment');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.waitForFunction(() => getComputedStyle(document.querySelector('.rule-indicator > span')).transitionDelay === '0s');
  await page.emulateMedia({ reducedMotion: 'no-preference' });
}
