// Run through playwright-cli run-code --filename=scripts/check-traffic.js with Vite running.
async (page) => {
  const origin = await page.evaluate(() => location.origin);
  const check = (value, message) => { if (!value) throw new Error(message); };
  await page.goto(origin + '/?preview=connected');
  await page.evaluate(() => localStorage.removeItem('sam-reduce-motion'));
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.reload();
  await page.waitForTimeout(1000);
  check(await page.locator('#chart-primary').evaluate(el => {
    const animation = el.getAnimations()[0];
    return animation && animation.effect.getTiming().duration === 560 && animation.effect.getKeyframes().every(frame => frame.d?.startsWith('path('));
  }), 'New samples must interpolate path coordinates, not jump');
  await page.locator('#phase-node').click();
  await page.waitForTimeout(500);
  await page.keyboard.press('Escape');
  check(await page.locator('.chart-plot').evaluate(async el => {
    const animation = el.getAnimations().find(animation => animation.transitionProperty === 'clip-path');
    const duration = Math.min(750, Math.max(350, 320 + (el.clientWidth - 54) * .45)) / .7;
    if (!animation || Math.abs(animation.effect.getTiming().duration - duration) > .1) return false;
    animation.pause(); await animation.ready;
    animation.currentTime = duration * .25;
    const early = Number(getComputedStyle(el).clipPath.match(/[\d.]+/g)[1]);
    animation.currentTime = duration * .5;
    const middle = Number(getComputedStyle(el).clipPath.match(/[\d.]+/g)[1]);
    animation.finish();
    return early < 40 && early > middle && middle > 0 && middle < 10;
  }), 'Chart reveal must remain visible midway and decelerate toward completion');
  check(await page.locator('#endpoint-country').isHidden() && await page.locator('.node-endpoint').getAttribute('title') === 'Kuala Lumpur, Malaysia', 'Compact node label must keep the full name available');
  check(await page.evaluate(async () => {
    const line = document.querySelector('#chart-primary');
    const numbers = value => (value.match(/-?\d+(?:\.\d+)?/g) || []).map(Number);
    // Interrupt each morph halfway: the next metric must start at the visible curve.
    for (const metric of ['rtt', 'load', 'speed', 'rtt', 'speed']) {
      const before = numbers(getComputedStyle(line).getPropertyValue('d'));
      const upload = document.querySelector('#chart-secondary');
      const opacity = metric === 'speed' ? '1' : '0';
      const visibilityChanged = upload.style.opacity !== opacity;
      document.querySelector(`[data-chart-metric="${metric}"]`).click();
      const animation = line.getAnimations().find(item => !(item instanceof CSSTransition));
      if (!animation) throw new Error(`No morph for ${metric}`);
      const frames = animation.effect.getKeyframes();
      const from = numbers(frames[0].d), to = numbers(frames[1].d);
      if (!before.every((value, index) => Math.abs(value - from[index]) < .02)) throw new Error(`Interrupted curve jumped for ${metric}: ${before} -> ${from}`);
      if (upload.style.opacity !== opacity || (visibilityChanged && !upload.getAnimations().some(item => item.transitionProperty === 'opacity') && Math.abs(Number(getComputedStyle(upload).opacity) - Number(opacity)) > .01)) throw new Error(`Missing upload fade for ${metric}`);
      animation.pause(); await animation.ready;
      animation.currentTime = animation.effect.getTiming().duration * .4;
      const middle = numbers(getComputedStyle(line).getPropertyValue('d'));
      if (!middle.some((value, index) => Math.abs(value - from[index]) > .1 && Math.abs(value - to[index]) > .1)) throw new Error(`Curve did not interpolate for ${metric}: ${from} -> ${middle} -> ${to}`);
    }
    line.getAnimations().forEach(animation => animation.finish());
    return true;
  }), 'Metric switches must morph from the visible curve and fade the upload line, including rapid switches');
  await page.waitForTimeout(800);
  check(await page.evaluate(async () => {
    const unit = document.querySelector('#chart-unit');
    const old = unit.textContent;
    document.querySelector('[data-chart-metric="rtt"]').click();
    if (unit.textContent !== old) return false;
    const fade = unit.getAnimations().find(animation => animation.id === 'chart-label');
    if (!fade) return false;
    fade.pause(); await fade.ready;
    fade.currentTime = 45;
    const opacity = Number(getComputedStyle(unit).opacity);
    if (opacity < .1 || opacity > .9 || unit.textContent !== old) return false;
    fade.finish(); await fade.finished;
    if (unit.textContent !== 'ms') return false;
    document.querySelector('[data-chart-metric="load"]').click();
    document.querySelector('[data-chart-metric="speed"]').click();
    return true;
  }), 'Metric labels must fade before changing, including interrupted switches');
  await page.waitForTimeout(400);
  check(await page.locator('#chart-unit').textContent() === 'MB/s' && await page.locator('#chart-values .upload').count() === 1, 'Rapid switches restored stale metric text');
  await page.locator('[data-chart-metric="rtt"]').click();
  await page.waitForTimeout(350);
  check(await page.evaluate(() => document.querySelector('#phase-title').textContent === document.querySelector('#chart-values').textContent.replace('RTT ', 'Connected @ ')), 'Connected heading must use the same RTT as the chart');
  await page.locator('[data-chart-metric="speed"]').click();
  await page.waitForTimeout(350);
  check(await page.evaluate(async () => {
    const tabs = document.querySelector('#chart-tabs');
    const x = () => new DOMMatrixReadOnly(getComputedStyle(tabs, '::after').transform).m41;
    const start = x();
    document.querySelector('[data-chart-metric="rtt"]').click();
    const first = x();
    await new Promise(resolve => setTimeout(resolve, 80));
    const middle = x();
    document.querySelector('[data-chart-metric="load"]').click();
    const interrupted = x();
    await new Promise(resolve => setTimeout(resolve, 350));
    const indicator = getComputedStyle(tabs, '::after');
    const selected = tabs.querySelector('[aria-pressed="true"]');
    const centered = Math.abs(parseFloat(indicator.left) + x() + parseFloat(indicator.width) / 2 - selected.offsetLeft - selected.offsetWidth / 2) < .5;
    document.querySelector('[data-chart-metric="speed"]').click();
    return Math.abs(first - start) < .5 && middle > start && middle < 42 && Math.abs(interrupted - middle) < .5 && centered;
  }), 'Tab underline must slide continuously and center beneath the latest metric');
  await page.waitForTimeout(400);
  const initialScale = Number(await page.locator('#chart-max').textContent());
  // Drive the existing preview waveform; no test controls are added to the app.
  await page.evaluate(() => { window.originalSin = Math.sin; Math.sin = () => 1000; });
  await page.waitForFunction(initial => Number(document.querySelector('#chart-max').textContent) > initial, initialScale);
  check(await page.locator('#chart-primary').evaluate(async el => {
    const animation = el.getAnimations()[0];
    if (!animation || animation.effect.getTiming().duration !== 320) return false;
    animation.pause();
    await animation.ready;
    animation.currentTime = 160;
    const numbers = value => value.match(/-?\d+(?:\.\d+)?/g).map(Number);
    const middle = numbers(getComputedStyle(el).getPropertyValue('d'));
    const frames = animation.effect.getKeyframes();
    animation.finish();
    const from = numbers(frames[0].d), to = numbers(frames[1].d);
    return middle.some((value, index) => Math.abs(value - from[index]) > .1 && Math.abs(value - to[index]) > .1);
  }), 'Axis expansion must interpolate the curve over 320ms');
  check(await page.locator('.chart-curves').evaluate(el => el.parentElement.getAttribute('clip-path') === 'url(#chart-clip)'), 'Burst must remain clipped inside the plot');
  check(await page.locator('.cdn-speed-trail, .link-node').evaluateAll(elements => elements.every(el => el.getAnimations().some(animation => animation instanceof CSSAnimation && animation.playbackRate > 1 && animation.playbackRate <= 1.35))), 'Traffic flow must accelerate without exceeding its cap');
  check(await page.locator('.link-web').evaluate(el => getComputedStyle(el).animationName === 'none'), 'Traffic feedback changed the previously restored Web link');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.locator('[data-chart-metric="rtt"]').click();
  check(await page.locator('#chart-unit').textContent() === 'ms' && await page.locator('#chart-unit').evaluate(el => el.getAnimations().length === 0), 'Reduced motion must update labels immediately');
  await page.locator('[data-chart-metric="speed"]').click();
  await page.evaluate(() => { Math.sin = () => 2000; });
  await page.waitForFunction(() => Number(document.querySelector('#chart-max').textContent) >= 2048);
  check(await page.locator('.chart-curves').evaluate(el => el.getAnimations({ subtree: true }).every(animation => animation.playState !== 'running')), 'Reduced motion must skip axis interpolation');
  check(await page.locator('.cdn-speed-trail').evaluate(el => el.getAnimations().every(animation => !(animation instanceof CSSAnimation))), 'Reduced motion must disable flow animation');
  await page.evaluate(() => { Math.sin = window.originalSin; });
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  check(await page.locator('.preview-note, #connection-status').count() === 0, 'Preview label or redundant header status remains visible');
  await page.locator('#disconnect').click();
  await page.waitForFunction(() => document.querySelector('.center-stage').dataset.phase === 'ready');
  check(await page.locator('.chart-curves').evaluate(el => el.getAnimations({ subtree: true }).length === 0), 'Disconnect must clear scale animation');
  await page.reload();
  check(await page.locator('#chart-start').textContent() === '0 s' && await page.locator('#chart-end').textContent() === '30 s', 'Chart must begin with a 30-second window');
  await page.waitForTimeout(1000);
  await page.evaluate(() => {
    const clock = performance.now.bind(performance);
    performance.now = () => clock() + 31000;
  });
  await page.waitForFunction(() => parseInt(document.querySelector('#chart-start').textContent) > 0);
  const start = parseInt(await page.locator('#chart-start').textContent());
  check(parseInt(await page.locator('#chart-end').textContent()) - start === 30, 'Rolling axis must keep a 30-second span');
  check(await page.locator('#chart-primary').evaluate(el => (el.getAttribute('d').match(/[ML]/g) || []).length < 3), 'Expired samples must leave the rolling window');
  await page.waitForFunction(previous => parseInt(document.querySelector('#chart-start').textContent) > previous, start);
  await page.reload();
}
