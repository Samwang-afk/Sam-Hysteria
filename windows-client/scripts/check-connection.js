// Run with a local Vite server and an open playwright-cli session:
// playwright-cli run-code --filename=scripts/check-connection.js
async (page) => {
  const origin = await page.evaluate(() => location.origin);
  const check = (value, message) => { if (!value) throw new Error(message); };
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(origin + '/?preview=idle');
  await page.evaluate(() => localStorage.clear());
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.reload();
  await page.setViewportSize({ width: 920, height: 720 });
  const phase = value => page.waitForFunction(expected => document.querySelector('.center-stage')?.dataset.phase === expected, value);
  await page.getByRole('button', { name: 'Select a node', exact: true }).click();
  check((await page.locator('.node-stats').allTextContents()).join('|') === '900 Mbps / 63 ms4.3×|600 Mbps / 120 ms|295 Mbps / 79 ms|82 Mbps / 219 ms', 'Demo node metrics differ from the supplied screenshots');
  await page.getByRole('option', { name: /Kuala Lumpur/ }).click();
  await phase('ready');
  await page.evaluate(() => { window.retainedConnection = document.querySelector('.connection'); window.retainedButton = document.querySelector('#connect'); });
  await page.getByRole('button', { name: 'Connect', exact: true }).click();
  await phase('authenticating');
  check(await page.locator('#phase-title').textContent() === 'Connecting to Auth API...', 'Authentication must keep the original heading');
  check(await page.locator('#phase-title').evaluate(el => el.getAnimations().length === 0), 'Unchanged authentication heading replayed its animation');
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  await phase('ready');
  await page.waitForTimeout(6400);
  check(await page.locator('.center-stage').getAttribute('data-phase') === 'ready', 'Late success revived a cancelled connection');
  check(await page.locator('.connection').getAttribute('data-motion') === 'ready', 'Cancelled choreography resumed');
  check(await page.locator('.laptop-outline').evaluate(el => parseFloat(getComputedStyle(el).strokeDashoffset) === 1), 'Cancelled laptop drawing did not reset');
  const iconMarkup = await page.locator('.endpoint svg, .button-label svg').evaluateAll(elements => elements.map(element => element.outerHTML).join(''));
  await page.evaluate(() => {
    window.motionSteps = [];
    window.maxAlignmentError = 0;
    window.maxCdnLinkError = 0;
    window.authCdnOverlap = false;
    window.laptopDrew = false;
    window.laptopFinishedBeforeLink = true;
    window.webDrew = false;
    window.waitedAtCdn = false;
    window.webStartedEarly = false;
    window.webStarts = {};
    window.webFinishedAt = 0;
    window.webIdle = Infinity;
    window.cdnStartedEarly = false;
    const sampleAlignment = () => {
      const center = element => { const r = element.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; };
      const local = center(document.querySelector('.button-core'));
      const label = center(document.querySelector('.local-caption'));
      const phase = document.querySelector('.center-stage').dataset.phase;
      const motion = document.querySelector('.connection').dataset.motion;
      if (phase === 'routing' && motion === 'cdn') window.waitedAtCdn = true;
      if (phase !== 'connected' && (motion === 'web' || parseFloat(getComputedStyle(document.querySelector('.link-web')).opacity) > .01)) window.webStartedEarly = true;
      if (document.querySelector('.connection').dataset.motion !== 'connected' && (getComputedStyle(document.querySelector('.cdn-speed-trail')).animationName !== 'none' || getComputedStyle(document.querySelector('.link-node')).animationName !== 'none' || parseFloat(getComputedStyle(document.querySelector('.cdn-speed')).opacity) > 0)) window.cdnStartedEarly = true;
      const drawn = parseFloat(getComputedStyle(document.querySelector('.laptop-outline')).strokeDashoffset);
      if (drawn > 0 && drawn < 1) window.laptopDrew = true;
      if (document.querySelector('.connection').dataset.motion === 'auth' && drawn !== 0) window.laptopFinishedBeforeLink = false;
      if (document.querySelector('.connection').dataset.motion === 'web') {
        const strokes = [...document.querySelectorAll('.web-endpoint svg > *')].map(el => parseFloat(getComputedStyle(el).strokeDashoffset));
        if (strokes.some(offset => offset > 0 && offset < 1)) window.webDrew = true;
        if (!window.webStarts.stroke && strokes.some(offset => offset > 0 && offset < 1)) window.webStarts.stroke = performance.now();
        if (!window.webStarts.line && parseFloat(getComputedStyle(document.querySelector('.link-web')).opacity) > .01) window.webStarts.line = performance.now();
      }
      if (document.querySelector('.connection').dataset.motion === 'cdn') {
        const cdn = document.querySelector('.cdn-endpoint');
        const link = document.querySelector('.link-auth');
        const wire = link.getBoundingClientRect();
        const gap = parseFloat(getComputedStyle(document.querySelector('.connection')).getPropertyValue('--wire-gap'));
        window.maxCdnLinkError = Math.max(window.maxCdnLinkError, Math.abs(wire.left - local.x - gap), Math.abs(wire.right - center(cdn).x + gap));
        if (parseFloat(getComputedStyle(cdn).opacity) > .1 && parseFloat(getComputedStyle(document.querySelector('.auth-endpoint')).opacity) > .1) window.authCdnOverlap = true;
        if (parseFloat(getComputedStyle(link).opacity) < .6) window.maxCdnLinkError = Infinity;
      }
      const visibleIcons = [...document.querySelectorAll('.endpoint')].filter(el => Number(getComputedStyle(el).opacity) > 0.05);
      window.maxAlignmentError = Math.max(window.maxAlignmentError, Math.abs(local.x - label.x), ...visibleIcons.map(el => Math.abs(center(el.querySelector('svg')).y - local.y)));
      if (document.querySelector('.connection').dataset.motion !== 'connected') requestAnimationFrame(sampleAlignment);
    };
    requestAnimationFrame(sampleAlignment);
    new MutationObserver(records => records.forEach(record => {
      if (record.attributeName === 'data-motion') {
        window.motionSteps.push(record.target.dataset.motion);
        if (record.target.dataset.motion === 'web') window.webFinishedAt = performance.now() + Math.max(...[...document.querySelectorAll('.web-endpoint svg > *')].map(el => {
          const style = getComputedStyle(el);
          return (parseFloat(style.transitionDuration) + parseFloat(style.transitionDelay)) * 1000;
        }));
        if (record.target.dataset.motion === 'connected') window.webIdle = performance.now() - window.webFinishedAt;
      }
    })).observe(document.querySelector('.connection'), { attributes: true });
  });
  await page.getByRole('button', { name: 'Connect', exact: true }).click();
  await phase('connected');
  await page.waitForFunction(() => document.querySelector('.connection').dataset.motion === 'connected');
  check(await page.evaluate(() => window.motionSteps.join(',') === 'morph,auth,cdn,node,web,connected'), 'CDN demo motion sequence was not preserved');
  check(await page.evaluate(() => window.authCdnOverlap && window.maxCdnLinkError < .75), 'Auth-to-CDN handoff lost its crossfade or moving connection line');
  check(await page.locator('.cdn-endpoint').getAttribute('aria-hidden') === 'false' && await page.locator('.auth-endpoint').getAttribute('aria-hidden') === 'true', 'CDN must remain after authentication fades');
  check(await page.evaluate(() => window.maxAlignmentError < 0.75), 'Labels or icons drifted away from their connection anchors during animation');
  check(await page.evaluate(() => window.laptopDrew && window.laptopFinishedBeforeLink), 'Laptop must draw before the authentication link appears');
  check(await page.evaluate(() => window.webDrew && Math.abs(window.webStarts.stroke - window.webStarts.line) < 40), 'Web drawing and the node-to-Web line must start together');
  check(await page.evaluate(() => window.waitedAtCdn && !window.webStartedEarly), 'KL must wait at CDN until the client reports connected before drawing the server and Web');
  check(await page.evaluate(() => window.webFinishedAt > 0 && window.webIdle >= -20 && window.webIdle < 100), 'Chart must follow Web drawing without an idle pause');
  check(await page.evaluate(() => !window.cdnStartedEarly), 'Purple cloud flow started before the connection completed');
  const balanced = () => page.evaluate(() => {
    const x = selector => { const r = document.querySelector(selector).getBoundingClientRect(); return r.x + r.width / 2; };
    const gaps = document.querySelector('.connection').classList.contains('cdn-demo') ? [x('.cdn-endpoint') - x('.button-core'), x('.node-endpoint') - x('.cdn-endpoint'), x('.web-endpoint') - x('.node-endpoint')] : [x('.node-endpoint') - x('.button-core'), x('.web-endpoint') - x('.node-endpoint')];
    return Math.max(...gaps) - Math.min(...gaps) < 0.75;
  });
  check(await balanced(), 'Connected topology is not evenly spaced');
  check(await page.evaluate(() => {
    const font = getComputedStyle(document.body).fontFamily;
    return ['.button-label', '.local-caption', '.caption b', '.node-heading', '.node-description', '.connection-controls .secondary'].every(selector => getComputedStyle(document.querySelector(selector)).fontFamily === font);
  }), 'The connection UI mixes font stacks');
  check(await page.getByRole('button', { name: 'Disconnect', exact: true }).isVisible(), 'Connection action is not sentence case');
  check(await page.locator('#phase-node-name').textContent() === 'Kuala Lumpur, Malaysia' && await page.locator('#change-node').isHidden(), 'Connected route action must be the node name without a duplicate button');
  check(await page.locator('#phase-node-name, #endpoint-city').evaluateAll(elements => elements.every(el => getComputedStyle(el).animationName === 'none' && getComputedStyle(el).backgroundImage === 'none')), 'Name color flow must stay inside node cards');
  await page.locator('#phase-node').focus();
  await page.keyboard.press('Enter');
  await phase('selecting');
  await page.keyboard.press('Escape');
  await phase('connected');
  check(await page.evaluate(() => document.activeElement?.id === 'phase-node'), 'Closing the node picker did not return focus to the node name');
  check(await page.locator('.endpoint svg, .button-label svg').evaluateAll(elements => elements.map(element => element.outerHTML).join('')) === iconMarkup, 'Animation changed an icon');
  check(await page.evaluate(() => window.retainedConnection === document.querySelector('.connection') && window.retainedButton === document.querySelector('#connect')), 'Connection DOM was replaced during state transitions');
  check(await page.locator('.web-endpoint').getAttribute('aria-hidden') === 'false', 'Connected endpoint is inaccessible');
  await page.getByRole('button', { name: 'Open settings', exact: true }).click();
  check(await page.locator('.settings-tab').count() === 4 && await page.locator('[data-lab], [data-tab="prototype"], [data-tab="rootservers"], #connection-status, .preview-note, .demo-label').count() === 0, 'Settings are incomplete, or removed controls remain in the interface');
  await page.getByRole('button', { name: 'Appearance', exact: true }).click();
  await page.getByRole('button', { name: 'Light', exact: true }).click();
  await page.getByRole('button', { name: 'Dark', exact: true }).click();
  await page.locator('label.toggle').click();
  check(await page.locator('html').evaluate(el => el.classList.contains('reduce-motion')), 'Reduced motion was not applied');
  await page.locator('label.toggle').click();
  await page.keyboard.press('Escape');
  check(await page.evaluate(() => window.retainedConnection === document.querySelector('.connection')), 'Settings recreated the connection');
  await page.getByRole('button', { name: 'Change node', exact: true }).click();
  await page.getByRole('option', { name: /Kowloon/ }).click();
  await page.getByRole('button', { name: 'Keep current', exact: true }).click();
  await phase('connected');
  check((await page.locator('#endpoint-city').textContent()) === 'Kuala Lumpur', 'Dismissed switch changed the node');
  await page.waitForFunction(() => document.querySelector('#connection-chart').dataset.open === 'true');
  check(await page.locator('.chart-axis').evaluateAll(elements => elements.map(el => el.getAttribute('d')).join('|')) === 'M38 118H528|M38 118V16', 'Chart axes must start at bottom left and extend right/up');
  check(await page.locator('#chart-secondary').getAttribute('d') !== '', 'Upload series is missing');
  for (const metric of ['rtt', 'load', 'speed']) {
    await page.locator(`[data-chart-metric="${metric}"]`).click();
    check(await page.locator(`[data-chart-metric="${metric}"]`).getAttribute('aria-pressed') === 'true', 'Metric switch did not update selection');
    check(await page.locator('#chart-secondary').evaluate(el => el.style.opacity === '1') === (metric === 'speed'), 'Upload must only appear in the speed chart');
  }
  for (const nodeId of ['hk-prem', 'my-prem']) {
    await page.locator('#phase-node').click();
    check(await page.locator('.fast-node').count() === 1 && await page.locator('.fast-node .bolt-flow').count() === 1, 'Only the fast node should have a lightning icon');
    check(await page.locator('.fast-node').evaluate(el => {
      const city = getComputedStyle(el.querySelector('.node-city')), bolt = getComputedStyle(el.querySelector('.bolt-flow'));
      return bolt.maskImage.includes('data:image/svg+xml') && bolt.backgroundImage === city.backgroundImage && bolt.animationName === city.animationName && bolt.animationDuration === city.animationDuration;
    }), 'Lightning must share the city gradient and flow timing');
    check(await page.locator('.fast-node .node-city').evaluate(el => getComputedStyle(el).backgroundImage.includes('gradient') && getComputedStyle(el).animationName === 'cdn-transfer'), 'KL city name must carry the color flow');
    check(await page.locator('.fast-node .node-country').evaluate(el => getComputedStyle(el).backgroundImage === 'none' && getComputedStyle(el).animationName === 'none'), 'Malaysia must keep a static text color');
    await page.locator(`[data-node="${nodeId}"]`).click();
    await page.getByRole('button', { name: 'Switch and connect', exact: true }).click();
    await phase('closing');
    check(await page.locator('.connection').getAttribute('data-exiting') === 'true', 'Connected switch skipped exit choreography');
    await phase('connecting');
    check(await page.locator('.connection').getAttribute('data-motion') === 'morph', 'Connected switch did not restart from morph');
    check(await page.locator('#connection-chart').getAttribute('aria-hidden') === 'true', 'Previous session chart survived switching');
    await page.waitForFunction(() => document.querySelector('.connection').dataset.motion === 'connected');
    check(await page.locator('.connection').evaluate(el => el.classList.contains('cdn-demo')) === (nodeId === 'my-prem'), 'Connected switch kept the previous topology');
    check(await page.locator('.cdn-endpoint').isVisible() === (nodeId === 'my-prem'), 'Cloud leaked into an ordinary route');
    check(await balanced(), 'Connected switch left misaligned endpoints');
    check(await page.locator('#phase-cn2').evaluate(el => getComputedStyle(el).animationName === 'none'), 'CN2 badge must remain static');
    check(await page.locator('#chart-primary').getAttribute('d').then(path => path.length < 500), 'New route inherited the previous chart history');
  }
  await page.getByRole('button', { name: 'Disconnect', exact: true }).click();
  await phase('closing');
  check(await page.locator('.connection').evaluate(el => el.getAnimations({ subtree: true }).some(animation => animation.effect?.getTiming().fill === 'forwards')), 'Disconnect removed artwork without an exit animation');
  await phase('ready');
  await page.goto(origin + '/?preview=failed');
  await page.getByRole('button', { name: 'Retry', exact: true }).click();
  await phase('connected');
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 });
    check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Horizontal overflow at ' + width);
    check(await balanced(), 'Topology is not centered at ' + width);
    await page.getByRole('button', { name: 'Change node', exact: true }).click();
    await phase('selecting');
    await page.keyboard.press('ArrowDown');
    check(await page.evaluate(() => document.activeElement?.getAttribute('data-node') === 'hk-prem'), 'Arrow navigation did not focus the next available route');
    await page.keyboard.press('Escape');
    await phase('connected');
  }
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.waitForFunction(() => document.documentElement.classList.contains('reduce-motion') && getComputedStyle(document.querySelector('.cdn-speed-trail')).opacity === '0');
  check(await page.locator('.button-mover').evaluate(el => parseFloat(getComputedStyle(el).transitionDuration) < 0.01), 'System reduced motion was ignored');
  check(await page.locator('.laptop-outline').evaluate(el => parseFloat(getComputedStyle(el).transitionDelay) === 0 && parseFloat(getComputedStyle(el).transitionDuration) < 0.01), 'Laptop drawing ignored reduced motion');
  check(await page.locator('.web-endpoint svg > *, .link-web').evaluateAll(elements => elements.every(el => parseFloat(getComputedStyle(el).transitionDelay) === 0)), 'Web drawing ignored reduced motion');
  check(await page.locator('.cdn-speed-trail').evaluate(el => getComputedStyle(el).animationName === 'none' && parseFloat(getComputedStyle(el).opacity) === 0), 'Purple cloud flow ignored reduced motion');
  check(await page.locator('.link-node').evaluate(el => getComputedStyle(el).animationName === 'none' && parseFloat(getComputedStyle(el).opacity) > 0), 'CDN transfer ignored reduced motion or hid the line');
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.setViewportSize({ width: 920, height: 720 });
  await page.waitForTimeout(700);
  await page.evaluate(() => {
    window.routeSteps = [];
    new MutationObserver(records => records.forEach(record => {
      if (record.attributeName === 'data-motion') window.routeSteps.push(record.target.dataset.motion);
    })).observe(document.querySelector('.connection'), { attributes: true });
  });
  for (const nodeId of ['hk-prem', 'jp-prem', 'us-prem', 'my-prem']) {
    await page.getByRole('button', { name: 'Disconnect', exact: true }).click();
    await phase('ready');
    await page.getByRole('button', { name: 'Change node', exact: true }).click();
    await page.locator(`[data-node="${nodeId}"]`).click();
    await phase('ready');
    const cdn = nodeId === 'my-prem';
    check(await page.locator('.connection').evaluate(el => el.classList.contains('cdn-demo')) === cdn, 'Wrong topology for ' + nodeId);
    await page.evaluate(() => { window.routeSteps = []; });
    await page.getByRole('button', { name: 'Connect', exact: true }).click();
    await phase('connected');
    await page.waitForFunction(() => document.querySelector('.connection').dataset.motion === 'connected');
    check(await page.evaluate(() => window.routeSteps.join(',')) === (cdn ? 'morph,auth,cdn,node,web,connected' : 'morph,auth,shift,node,fade,contract,web,connected'), 'Wrong animation for ' + nodeId);
    check(await page.locator('.cdn-endpoint').getAttribute('aria-hidden') === String(!cdn), 'Wrong CDN accessibility for ' + nodeId);
    check(await page.locator('.cdn-endpoint').isVisible() === cdn, 'Wrong CDN visibility for ' + nodeId);
    check(await page.locator('#phase-cn2').isVisible() === cdn, 'CN2 label appeared on the wrong route');
    check(await page.locator('.cdn-speed-trail').evaluate(el => getComputedStyle(el).animationName) === (cdn ? 'cdn-stream' : 'none'), 'Purple cloud flow appeared on the wrong route');
    check(await page.locator('.link-node').evaluate(el => getComputedStyle(el).animationName) === (cdn ? 'cdn-transfer' : 'none'), 'CDN transfer appeared on the wrong route');
    if (cdn) check(await page.locator('.link-node').evaluate(el => getComputedStyle(el, '::after').content === 'none' && getComputedStyle(el).height === '1px' && getComputedStyle(el).boxShadow === 'none'), 'CDN line uses an overlay instead of changing its own color');
    check(await balanced(), 'Wrong node spacing for ' + nodeId);
  }
  check(errors.length === 0, errors.join('\n'));
  console.log('PASS: cancel race, stable DOM, connection, settings, theme, reduced motion, switch cancellation, retry, keyboard and 320/390px layouts');
}
