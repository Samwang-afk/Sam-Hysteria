// Run through playwright-cli run-code --filename=windows-client/scripts/check-settings.js.
async (page) => {
  const origin = await page.evaluate(() => location.origin);
  const check = (value, message) => { if (!value) throw new Error(message); };
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(origin + '/?preview=connected');
  await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async value => { window.copiedSettingsText = value; } } }));
  await page.evaluate(() => { window.connectionBeforeSettings = document.querySelector('.connection'); });
  await page.locator('#open-settings').click();
  check((await page.locator('.settings-tab').allTextContents()).join(',') === 'Account,Appearance,Connection,Attribution', 'Incorrect settings navigation');
  for (const width of [920, 320]) {
    await page.setViewportSize({ width, height: 720 });
    for (const tab of ['account', 'appearance', 'connection', 'attribution']) {
      await page.locator(`[data-tab="${tab}"]`).click();
      if (tab !== 'account') check(await page.locator('.settings-page').evaluate(el => el.getAnimations().some(animation => animation.effect.getTiming().duration === 240)), 'Settings page switched without a transition');
      await page.waitForTimeout(300);
      check(await page.locator('#settings-usage').isVisible(), 'Remaining data is hidden on '+tab);
      check(await page.locator('#settings-usage').textContent().then(text => text.includes('873.6 GB')), 'Persistent allowance is wrong');
      check(await page.locator('.settings-sheet').evaluate(sheet => {
        const header = sheet.querySelector('.settings-toolbar').getBoundingClientRect();
        const content = sheet.querySelector('.settings-content');
        const heading = sheet.querySelector('.settings-page h3').getBoundingClientRect();
        const close = sheet.querySelector('#close-settings').getBoundingClientRect();
        return close.top >= header.top && close.bottom <= header.bottom && heading.top > header.bottom && content.scrollWidth <= content.clientWidth + 1;
      }), `Settings overflow or misplaced heading at ${width}/${tab}`);
    }
    await page.locator('[data-tab="account"]').click();
    check(await page.locator('.quota-progress').evaluate(el => Math.abs(el.value - 12.64) < .01 && el.max === 100 && el.getAttribute('aria-valuetext') === '126.4 GB used of 1000.0 GB'), 'Usage bar does not represent the account quota');
    check(await page.locator('.quota-remaining').textContent() === '873.6 GB remaining', 'Remaining quota is missing');
    check(await page.locator('#copy-account').count() === 0, 'Removed Copy account action returned');
    check(await page.getByText('Sign in again', { exact: true }).count() === 0, 'Removed Sign in again action returned');
    await page.locator('#refresh-account').click();
    await page.waitForFunction(() => !document.querySelector('#refresh-account').disabled);
    check(await page.locator('.settings-page').evaluate(el => el.getAnimations().length === 0), 'Refreshing usage replayed the page entrance');
    await page.locator('#sign-out').click();
    await page.locator('#modal-secondary').click();
    await page.locator('[data-tab="appearance"]').click();
    for (const theme of ['light', 'dark']) {
      await page.locator(`button[data-theme="${theme}"]`).click();
      check(await page.locator(`button[data-theme="${theme}"]`).evaluate(el => el.classList.contains('active')), 'Theme did not change');
    }
    await page.locator('#reduce-motion').check({ force: true });
    check(await page.locator('html').evaluate(el => el.classList.contains('reduce-motion')), 'Reduce motion stopped working');
    await page.locator('[data-tab="connection"]').click();
    check(await page.locator('.settings-page').evaluate(el => el.getAnimations().length === 0), 'Settings ignored reduced motion');
    await page.locator('[data-tab="appearance"]').click();
    await page.locator('#reduce-motion').uncheck({ force: true });
    await page.locator('[data-tab="connection"]').click();
    for (const mode of ['global', 'rule']) {
      await page.locator(`[data-mode="${mode}"]`).click();
      await page.waitForFunction(value => document.querySelector(`[data-mode="${value}"]`).classList.contains('active'), mode);
    }
    await page.locator('summary').focus();
    await page.keyboard.press('Enter');
    await page.locator('#copy-diagnostics').click();
    check(await page.evaluate(() => window.copiedSettingsText.includes('route_mode=rule') && !window.copiedSettingsText.includes('token=')), 'Diagnostic report is missing state or contains a credential');
    const download = page.waitForEvent('download');
    await page.locator('#save-diagnostics').click();
    check((await download).suggestedFilename() === 'hy2-diagnostics.txt', 'Diagnostic export did not download');
    await page.locator('[data-tab="attribution"]').click();
    check(await page.locator('.attribution-row').count() === 6, 'Attribution is missing bundled components');
    await page.getByText('Geist license', { exact: true }).click();
    check(await page.locator('details[open] .license-text').textContent().then(text => text.includes('Copyright 2024 The Geist Project Authors') && text.includes('SIL OPEN FONT LICENSE')), 'Local license text is missing');
  }
  await page.keyboard.press('Escape');
  check(await page.locator('.settings-sheet').evaluate(el => el.inert && el.getAnimations().some(animation => animation.effect.getTiming().fill === 'forwards')), 'Settings close skipped the exit animation');
  await page.locator('.settings-sheet').waitFor({ state: 'detached' });
  check(await page.evaluate(() => window.connectionBeforeSettings === document.querySelector('.connection')), 'Settings replaced the connection artwork');
  await page.locator('#phase-node').click();
  check(await page.locator('[data-node="my-prem"] .node-carrier').textContent() === 'CN2 Carrier 跨国专线', 'KL description was translated');
  check(await page.locator('[data-node="jp-prem"] .node-carrier').textContent() === 'SoftBank 住宅向け通信回線', 'Japan description was translated');
  await page.keyboard.press('Escape');
  await page.setViewportSize({ width: 920, height: 720 });
  await page.locator('#open-settings').click();
  await page.locator('[data-tab="account"]').click();
  await page.keyboard.press('Escape');
  await page.locator('.settings-sheet').waitFor({state:'detached'});
  check(await page.locator('#account-usage').textContent() === '873.6 GB remaining', 'Home allowance is missing');
  await page.locator('#account-usage').click();
  check(await page.locator('.settings-page h3').textContent() === 'Account', 'Home allowance did not open Account');
  check(errors.length === 0, errors.join('\n'));
}
