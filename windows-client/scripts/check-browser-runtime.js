// Run with playwright-cli run-code --filename=windows-client/scripts/check-browser-runtime.js.
async (page) => {
  const origin = await page.evaluate(() => location.origin);
  const check = (value, message) => { if (!value) throw new Error(message); };
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(origin + '/');
  check(await page.locator('#auth-title').textContent() === 'Open the desktop client', 'Browser root did not explain the required runtime');
  check(await page.locator('#auth-form, .modal').count() === 0, 'Browser exposes unusable sign-in or an invoke error');
  await page.getByRole('link', { name: 'View interface preview →' }).click();
  await page.locator('.client-shell').waitFor();
  check(page.url().includes('preview=connected'), 'Preview was not explicitly selected');

  const desktop = await page.context().newPage();
  try {
    await desktop.addInitScript(() => {
      window.isTauri = true;
      window.runtimeCalls = [];
      window.__TAURI_INTERNALS__ = { invoke: async command => {
        window.runtimeCalls.push(command);
        if (command === 'login_account') throw new Error('Test authentication rejection');
        return { activated: false };
      } };
    });
    await desktop.goto(origin + '/');
    await desktop.locator('#identity').fill('test-account');
    await desktop.locator('#password').fill('test-password');
    await desktop.getByRole('button', { name: 'Sign in', exact: true }).click();
    await desktop.locator('.modal').waitFor();
    check(await desktop.evaluate(() => runtimeCalls.join(',') === 'get_state,login_account'), 'Desktop sign-in bypassed the runtime');
    check(await desktop.locator('#modal-body').textContent().then(text => text.includes('Test authentication rejection')), 'Runtime rejection was replaced by a simulated success');
  } finally { await desktop.close(); }
  check(errors.length === 0, errors.join('\n'));
}
