// Start python backend/check_portal.py --serve-browser and open its loopback origin first.
async page => {
  const fixtureOrigin = await page.evaluate(() => location.origin);
  const check = (value, message) => { if (!value) throw Error(message); };
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('https://portal.test/**', async route => {
    const request = route.request();
    const response = await page.request.fetch(request.url().replace('https://portal.test',fixtureOrigin), {
      method:request.method(), data:request.postData() || undefined,
      headers:{...request.headers(), Host:'portal.test','X-Real-IP':'192.0.2.20','X-Forwarded-Proto':'https'}
    });
    await route.fulfill({response});
  });
  await page.goto('https://portal.test/');
  await page.locator('input[name="identity"]').fill('browser#1234');
  await page.getByRole('button',{name:'Continue',exact:true}).click();
  await page.locator('input[name="password"]').fill('browser-test-password');
  await page.getByRole('button',{name:'Continue',exact:true}).click();
  await page.locator('.nav').waitFor();
  check(await page.locator('.usage').textContent().then(text=>text.includes('-/- GB')),'Account without a plan was given an allowance');
  for (const width of [1280,390,320]) {
    await page.setViewportSize({width,height:860});
    for (const tab of ['Overview','Connect','Devices','Security','Documentation']) {
      await page.locator(`.nav [data-view="${tab}"]`).click();
      check(await page.locator('body').evaluate(el=>el.scrollWidth<=innerWidth),'Overflow '+width+'/'+tab);
      if (tab==='Documentation') {
        check(await page.getByRole('link',{name:'Open node guide ↗'}).getAttribute('href') === '/docs/nodes','Standalone node guide is missing');
      }
    }
  }
  await page.locator('.nav [data-view="Devices"]').click();
  await page.locator('#device-form input[name="name"]').fill('My iPhone');
  await page.getByRole('button',{name:'Create subscription',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('.code')?.textContent.startsWith('https://api.test/v1/sub/'));
  const original = await page.locator('.code').textContent();
  check(await page.getByRole('heading',{name:'My iPhone',exact:true}).count()===1,'Device name missing');
  await page.getByText('Replace this subscription',{exact:true}).click();
  await page.locator('[data-device-form="rotate"] input[name="password"]').fill('browser-test-password');
  await page.getByRole('button',{name:'Replace link',exact:true}).click();
  await page.waitForFunction(previous=>document.querySelector('.code')?.textContent!==previous,original);
  page.once('dialog', dialog => dialog.accept());
  await page.getByRole('button',{name:'Revoke access',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('.message')?.textContent.includes('Access revoked'));
  check(await page.getByRole('button',{name:'Revoke access',exact:true}).count()===0,'Revoked device remains enabled');
  await page.locator('.nav [data-view="Security"]').click();
  await page.getByRole('button',{name:'Send reset email',exact:true}).click();
  await page.waitForFunction(()=>document.querySelector('.message')?.textContent.includes('not configured'));
  check((await page.locator('a[href^="mailto:"]').first().getAttribute('href')).includes('support@samutcheck.pro'),'Support link missing');
  await page.getByRole('button',{name:'Light mode',exact:true}).click();
  await page.setViewportSize({width:1280,height:860});
  await page.waitForTimeout(350);
  await page.screenshot({path:'output/playwright/portal-runtime-security.png'});
  await page.getByRole('button',{name:'Sign out',exact:true}).click();
  await page.locator('input[name="identity"]').waitFor();
  await page.reload();
  await page.locator('input[name="identity"]').waitFor();
  check(errors.length===0,errors.join('\n'));
  await page.unroute('https://portal.test/**');
}
