// Run against the canonical Vite origin through playwright-cli run-code --filename.
async (page) => {
  const origin = await page.evaluate(() => location.origin);
  const tab = await page.context().newPage();
  const errors = [];
  tab.on('pageerror', error => errors.push(error.message));
  const check = (value, message) => { if (!value) throw new Error(message); };
  try {
    await tab.addInitScript(() => {
      window.isTauri = true;
      window.calls = [];
      window.failLoad = true;
      window.saved = {
        activated: true, reauthRequired: false, account: 'friend #Ab12',
        usedBytes: 0, quotaBytes: 250 * 1024 ** 3, resetAt: 0,
        mode: 'rule', status: 'stopped', error: '', downloadBps: 0, uploadBps: 0, tip: '',
        accountMode: true, migrationClaimed: true, canAutoClaim: false, migrationError: '',
        nodeId: 'my-prem', selectedNodeId: 'my-prem', updateRequired: false, updateNotice: null,
      };
      window.__TAURI_INTERNALS__ = { invoke: async (command, args) => {
        calls.push(command);
        if (command === 'get_state' && failLoad) throw new Error('Keychain temporarily unavailable');
        if (command === 'list_nodes') return [{ nodeId: 'my-prem', displayName: 'Kuala Lumpur, Malaysia', lineDescription: 'CN2', accentToken: 'gold', usageMultiplierTenths: 43, default: true, selectable: true, available: true, status: 'ok', unavailableReason: null }];
        if (command === 'connect') {
          saved.status = 'error'; saved.error = 'Connection timed out';
          throw new Error(saved.error);
        }
        if (command === 'login_account') {
          if (args.identity !== 'friend#Ab12' || args.password !== 'test-password-only') throw new Error('Wrong account');
          saved.reauthRequired = false; saved.migrationClaimed = true;
          saved.accountMode = true; saved.status = 'stopped'; saved.error = '';
        }
        return structuredClone(saved);
      } };
    });
    await tab.goto(origin);
    await tab.locator('#retry-startup').waitFor();
    check(await tab.locator('#auth-form').count() === 0, 'Read failure pretends the account is absent');
    await tab.evaluate(() => { failLoad = false; });
    await tab.locator('#retry-startup').click();
    await tab.locator('.client-shell').waitFor();
    await tab.locator('#connect').click();
    await tab.getByText('Connection timed out', { exact: false }).first().waitFor();
    check(await tab.locator('#auth-form').count() === 0, 'Connection failure opened login');
    check(await tab.evaluate(() => saved.activated && !calls.includes('logout')), 'Connection failure erased the account');
    await tab.evaluate(() => { saved.reauthRequired = true; saved.migrationClaimed = false; saved.status = 'stopped'; saved.error = ''; });
    await tab.waitForTimeout(1100); // Let one real 800 ms state poll observe the account change.
    await tab.locator('#connect').click();
    await tab.locator('#modal-primary').click();
    await tab.locator('#auth-form').waitFor();
    check(await tab.locator('#identity').inputValue() === 'friend#Ab12', 'Reauthentication lost saved identity');
    await tab.locator('#password').fill('test-password-only');
    await tab.waitForTimeout(1100);
    check(await tab.locator('#password').inputValue() === 'test-password-only', 'Polling cleared password input');
    await tab.locator('#auth-form button[type=submit]').click();
    await tab.locator('.client-shell').waitFor();
    check(await tab.evaluate(() => saved.activated && calls.includes('login_account') && !calls.some(x => ['logout', 'claim_account', 'claim_migration'].includes(x))), 'Reauthentication uses a retired flow');
    check(errors.length === 0, errors.join('\n'));
    return { passed: true, checks: ['storage retry', 'connection failure preserves account', 'reauthentication without logout', 'password survives polling'] };
  } finally { await tab.close(); }
}
