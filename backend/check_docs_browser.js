// Open the disposable loopback Portal fixture before running with playwright-cli.
async page => {
  const origin = await page.evaluate(() => location.origin), tab = await page.context().newPage();
  const check = (ok, why) => { if (!ok) throw Error(why); };
  const errors = [];
  tab.on('pageerror', error => errors.push(error.message));
  try {
    await tab.route('https://portal.test/**', async route => {
      const response = await tab.request.fetch(route.request().url().replace('https://portal.test', origin), {
        headers:{Host:'portal.test','X-Real-IP':'192.0.2.20','X-Forwarded-Proto':'https'}
      });
      await route.fulfill({response});
    });
    await tab.goto('https://portal.test/docs/nodes');
    await tab.locator('.route').waitFor();
    check((await tab.locator('.route-content').textContent()).includes('<script>'),'Guide was lost');
    check(await tab.locator('.route-content script').count() === 0,'Guide executed as HTML');
    check(await tab.locator('.chart').count() === 3,'Missing measurement chart');
    check(await tab.locator('.chart .empty').count() === 3,'Invented measurements without samples');
    for (const theme of ['light','dark']) {
      await tab.evaluate(theme => document.documentElement.dataset.theme = theme, theme);
      for (const width of [1280,390,320]) {
        await tab.setViewportSize({width,height:900});
        check(await tab.locator('body').evaluate(body => body.scrollWidth <= innerWidth), 'Docs overflow '+theme+'/'+width);
      }
    }
    await tab.setViewportSize({width:1280,height:900});
    await tab.screenshot({path:'output/playwright/portal-node-docs.png',fullPage:true});
    const data = await tab.evaluate(async () => (await fetch('/portal-api/documentation')).json());
    data.nodes[0].measurements = [0, 1800, 2400, 8400, 12000].map((age, index) => ({
      sampled_at:data.generated_at-age, rtt_ms:index === 0 ? null : 40+index,
      response_ms:120+index, download_bps:1250000+index*125000, source:'Isolated browser fixture'
    }));
    await tab.route('https://portal.test/portal-api/documentation', route => route.fulfill({json:data}));
    await tab.locator('#refresh').click();
    await tab.locator('.chart .curve').first().waitFor();
    check(await tab.locator('.chart').first().locator('p').textContent() === '—', 'Failed latest RTT reuses an old number');
    check(await tab.locator('.chart').first().locator('circle').count() === 4, 'Missing samples or null value was plotted');
    check((await tab.locator('.chart').first().locator('.curve').getAttribute('d')).match(/M/g).length === 2, 'Measurement gap was joined');
    check(await tab.locator('.chart').nth(2).locator('p').textContent() === '10.0 Mbps', 'Download bytes/sec conversion is wrong');
    check(await tab.locator('.grid').first().evaluate(el => getComputedStyle(el).fill) === 'none', 'Chart grid renders as a filled triangle');
    await tab.screenshot({path:'output/playwright/portal-node-docs-samples.png',fullPage:true});
    check(errors.length === 0, errors.join('; '));
    console.log('PASS: standalone docs, empty and populated charts, missing RTT/gaps, units, safe metadata, light/dark and 320/390/1280 widths');
  } finally { await tab.close(); }
}
