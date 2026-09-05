// Open the unified Vite origin, then use playwright-cli run-code --filename=... .
async (page) => {
  const origin = await page.evaluate(() => location.origin);
  const check = (value, message) => { if (!value) throw new Error(message); };
  const desktop = await page.context().newPage();
  const errors = [];
  desktop.on('pageerror', error => errors.push(error.message));
  try {
    await desktop.addInitScript(() => {
      window.isTauri = true;
      window.runtimeCalls = [];
      window.runtimeState = {
        activated: false, account: 'friend#Ab12', usedBytes: 0, quotaBytes: 250 * 1024 ** 3,
        resetAt: 0, mode: 'rule', status: 'stopped', error: '', downloadBps: 0, uploadBps: 0,
        tip: '', accountMode: true, migrationClaimed: true, canAutoClaim: false, migrationError: '',
        nodeId: 'my-prem', selectedNodeId: 'my-prem', updateRequired: false, updateNotice: null,
      };
      window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
        window.runtimeCalls.push({ command, args });
        if (command === 'activate') window.runtimeState.activated = true;
        if (command === 'disconnect') window.runtimeState.status = 'stopped';
        if (command === 'dismiss_update') window.runtimeState.updateNotice = null;
        if (command === 'logout') window.runtimeState.activated = false;
        if (command === 'list_nodes') return [{ nodeId: 'my-prem', displayName: 'Kuala Lumpur, Malaysia', lineDescription: 'CN2 Carrier 跨国专线', accentToken: 'gold', usageMultiplierTenths: 43, default: true, selectable: true, available: true, status: 'ok', unavailableReason: null }];
        return structuredClone(window.runtimeState);
      } };
    });
    await desktop.goto(origin);
    await desktop.locator('#switch-auth').click();
    await desktop.locator('#identity').fill('friend');
    await desktop.locator('#password').fill('test-password-only');
    await desktop.locator('#confirm-password').fill('test-password-only');
    await desktop.locator('#activation-code').fill('test-code-only');
    await desktop.locator('#tag').fill('bad');
    await desktop.locator('#auth-form button[type=submit]').click();
    check(await desktop.locator('#tag-error').textContent() !== '', 'Invalid tag was accepted');
    check(await desktop.evaluate(() => !runtimeCalls.some(call => call.command === 'activate')), 'Invalid registration reached the runtime');
    await desktop.locator('#tag').fill('Ab12');
    await desktop.locator('#auth-form button[type=submit]').click();
    await desktop.locator('.client-shell').waitFor();
    check(await desktop.evaluate(() => {
      const calls = runtimeCalls.filter(call => ['activate', 'claim_account'].includes(call.command));
      return calls.length === 1 && calls[0].command === 'activate' && JSON.stringify(calls[0].args) === JSON.stringify({ code: 'test-code-only', accountName: 'friend', tag: 'Ab12', password: 'test-password-only' });
    }), 'Registration did not use the atomic 0.2.7 contract');
    await desktop.locator('#select-node').click();
    await desktop.locator('[data-node="my-prem"]').waitFor();
    check(await desktop.locator('.fast-node .bolt-flow').count() === 1, 'KL styling only works in preview');
    check(await desktop.locator('.node-carrier').textContent() === 'CN2 Carrier 跨国专线', 'Backend description was changed');
    await desktop.locator('#close-nodes').click();
    check(await desktop.locator('.connection.cdn-demo .cdn-endpoint').count() === 1, 'Real KL route lost its CDN artwork');
    await desktop.evaluate(() => {
      runtimeState.updateRequired = true;
      runtimeState.updateNotice = { version: '0.2.8', mandatory: true, notes: '<test> update' };
    });
    await desktop.locator('#update-download').waitFor();
    check(await desktop.locator('#connect').isDisabled(), 'Required upgrade allows a new connection');
    check(await desktop.locator('#update-later').count() === 0, 'Required upgrade can be dismissed');
    check(await desktop.locator('.update-notice test').count() === 0, 'Update notes interpreted as HTML');
    await desktop.locator('#update-download').click();
    check(await desktop.evaluate(() => runtimeCalls.some(call => call.command === 'open_update_download')), 'Download bypassed the validated native handler');
    await desktop.evaluate(() => { runtimeState.status = 'connected'; });
    await desktop.locator('#disconnect').waitFor({ state: 'visible' });
    await desktop.locator('#disconnect').click();
    check(await desktop.evaluate(() => runtimeCalls.some(call => call.command === 'disconnect')), 'Required upgrade blocks disconnect');
    await desktop.evaluate(() => {
      runtimeState.updateRequired = false;
      runtimeState.updateNotice.mandatory = false;
    });
    await desktop.locator('#update-later').waitFor();
    await desktop.locator('#update-later').click();
    await desktop.locator('.update-notice').waitFor({ state: 'detached' });
    await desktop.locator('#open-settings').click();
    await desktop.locator('#sign-out').click();
    await desktop.locator('#modal-primary').click();
    await desktop.locator('#auth-form').waitFor();
    await desktop.locator('#identity').fill('unfinished#Ab12');
    await desktop.evaluate(() => { runtimeState.updateNotice = { version: '0.2.8', mandatory: false, notes: 'Optional update' }; });
    await desktop.locator('#update-download').waitFor();
    check(await desktop.locator('#identity').inputValue() === 'unfinished#Ab12', 'Update polling replaced the sign-in form');
    check(errors.length === 0, errors.join('\n'));
  } finally { await desktop.close(); }
}
