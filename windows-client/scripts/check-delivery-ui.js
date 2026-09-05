// playwright-cli run-code --filename=windows-client/scripts/check-delivery-ui.js
async page => {
  const origin = await page.evaluate(() => location.origin);
  const tab = await page.context().newPage();
  const check = (ok, why) => { if (!ok) throw Error(why); };
  try {
    await tab.addInitScript(() => {
      window.isTauri = true;
      window.state = { activated:true, account:'test#1234', usedBytes:0, quotaBytes:0, resetAt:0,
        mode:'rule', status:'stopped', error:'', downloadBps:0, uploadBps:0, rttMs:63, nodeLoadPercent:42, tip:'',
        accountMode:true, migrationClaimed:true, canAutoClaim:false, migrationError:'',
        nodeId:'my-prem', selectedNodeId:'my-prem', updateRequired:false, updateNotice:null };
      const base = {lineDescription:'HK Broadband // 600Mbps', accentToken:'blue',usageMultiplierTenths:10,default:false,selectable:true,available:true,status:'ok',unavailableReason:null};
      window.__TAURI_INTERNALS__ = {invoke: async command => {
        if (command === 'list_nodes') return [
          {...base,nodeId:'closed',displayName:'Closed, node',default:true,selectable:false,available:false},
          {...base,nodeId:'hk-prem',displayName:'Kowloon, Hong Kong'},
          {...base,nodeId:'my-prem',displayName:'Kuala Lumpur, Malaysia',lineDescription:'CN2 Carrier // 900Mbps'}];
        if (command === 'connect') {
          window.motionAtConnect = document.querySelector('.connection').dataset.motion;
          window.state.status = 'connected';
        }
        if (command === 'disconnect') window.state.status = 'stopped';
        return structuredClone(window.state);
      }};
    });
    await tab.setViewportSize({width:820,height:640});
    await tab.goto(origin);
    await tab.waitForFunction(() => document.querySelector('#selected-meta')?.textContent === 'CN2 Carrier');
    check(await tab.locator('#account-usage').textContent() === '-/- GB', 'No-plan footer is wrong');
    await tab.locator('#select-node').click();
    check(await tab.locator('.node-card').last().getAttribute('data-node') === 'closed', 'Closed default node is not last');
    check((await tab.locator('.node-carrier').allTextContents()).some(text => text.includes('// 600Mbps')), 'Full backend card description was removed');
    await tab.locator('#close-nodes').click();
    await tab.locator('#open-settings').click();
    check(await tab.locator('#copy-account, #reauth-account').count() === 0, 'Removed settings actions remain');
    check((await tab.locator('.quota-summary').textContent()).includes('-/- GB'), 'No-plan settings are wrong');
    await tab.locator('[data-tab="attribution"]').click();
    check((await tab.locator('.settings-page').textContent()).includes('Samwang-afk'), 'Author attribution missing');
    await tab.locator('#close-settings').click();
    await tab.locator('.settings-sheet').waitFor({state:'detached'});
    await tab.evaluate(() => {
      window.titleRaced = false;
      window.watch = setInterval(() => {
        if (document.querySelector('#phase-title').textContent.startsWith('Connected') && document.querySelector('.connection').dataset.motion !== 'connected') window.titleRaced = true;
      }, 16);
    });
    await tab.locator('#connect').click();
    await tab.waitForFunction(() => window.motionAtConnect !== undefined);
    check(await tab.evaluate(() => motionAtConnect === 'morph'), 'Native connection began before animation setup');
    await tab.waitForFunction(() => document.querySelector('.connection').dataset.motion === 'connected');
    check(await tab.evaluate(() => !titleRaced), 'Connected title raced the artwork');
    await tab.evaluate(() => clearInterval(window.watch));
    await tab.locator('[data-chart-metric="rtt"]').click();
    await tab.waitForFunction(() => document.querySelector('#chart-values').textContent.includes('63'));
    await tab.locator('[data-chart-metric="load"]').click();
    await tab.waitForFunction(() => document.querySelector('#chart-values').textContent.includes('42'));
    await tab.evaluate(() => { window.state.rttMs = null; window.state.nodeLoadPercent = null; });
    await tab.waitForFunction(() => document.querySelector('#chart-values').textContent.includes('—'));
    for (const [width,height] of [[820,640],[920,720]]) {
      await tab.setViewportSize({width,height});
      check(await tab.evaluate(() => {
        const main = document.querySelector('.main-content'), plot = document.querySelector('.chart-plot').getBoundingClientRect(), footer = document.querySelector('.bottom').getBoundingClientRect();
        return document.documentElement.scrollHeight <= innerHeight && main.scrollHeight <= main.clientHeight + 1 && plot.bottom <= footer.top && document.querySelector('.topbar').getBoundingClientRect().height === 44;
      }), 'Layout overflows or chart overlaps footer at ' + width + 'x' + height);
    }
    await tab.screenshot({path:'output/playwright/desktop-compact-connected.png'});
  } finally { await tab.close(); }
}
