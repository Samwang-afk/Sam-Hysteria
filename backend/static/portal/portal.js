const app = document.querySelector('#app');
const tabs = ['Overview', 'Connect', 'Devices', 'Security', 'Documentation'];
let profile = null, view = 'Overview', step = 'identity', identity = '', message = '', subscription = '';
let verification = new URLSearchParams(location.hash.slice(1)).get('verify') || '';
let needsPassword = true;
if (location.hash === '#register') { step = 'register'; history.replaceState(null, '', '/'); }
// Keep verification tokens out of browser history and subsequent navigation.
if (verification) { history.replaceState(null, '', '/'); step = 'verify'; }
const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const support = () => `<a href="mailto:${escape(profile?.support || 'support@samutcheck.pro')}?subject=United%20Portal%20support">Contact support</a>`;
const button = (label, target) => `<button class="secondary" data-view="${target}">${label}</button>`;
const date = seconds => new Date(seconds * 1000).toLocaleDateString('en-GB', {timeZone:'Asia/Shanghai',year:'numeric',month:'short',day:'numeric'});
const gb = value => (Math.max(0, value) / 1024 ** 3).toLocaleString('en-GB', {maximumFractionDigits:1});

async function api(action, data) {
  const response = await fetch('/portal-api/' + action, data === undefined ? {cache:'no-store'} : {
    method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':profile?.csrf || ''}, body:JSON.stringify(data)
  });
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 401 && profile) { profile = null; subscription = ''; step = 'identity'; }
    throw Error(result.error || 'Please try again.');
  }
  return result;
}

function auth() {
  const headings = {register:'Create account',identity:'Sign in',password:'Welcome back',email:'Set up your account',verify:'Verify your email',sent:'Check your inbox'};
  let fields = '';
  if (step === 'identity') fields = `<label>Account name<input name="identity" autocomplete="username" placeholder="name#1234" value="${escape(identity)}" required></label>`;
  if (step === 'register') fields = '<label>Account name<input name="name" autocomplete="username" maxlength="32" required></label><label>Email address<input name="email" type="email" autocomplete="email" required></label><p class="muted">Verify your email and set a password. A new account has no data plan until an allowance is added.</p>';
  if (step === 'password') fields = '<label>Password<input name="password" type="password" autocomplete="current-password" required></label>';
  if (step === 'email') fields = '<label>Email address<input name="email" type="email" autocomplete="email" required></label><p class="muted">Follow the email link to verify your address and set a password.</p>';
  if (step === 'verify') fields = needsPassword ? '<label>New password<input name="password" type="password" autocomplete="new-password" minlength="8" maxlength="128" required></label>' : '<p class="muted">Confirm this email address for your account.</p>';
  return `<main class="auth"><section class="auth-card"><div class="brand">United Portal</div><h1>${headings[step]}</h1>${step !== 'identity' && identity ? `<p class="muted">${escape(identity)}</p>` : ''}${step === 'sent' ? '<p class="muted">If your account is eligible, a verification email will arrive shortly. The link expires in 30 minutes.</p>' : `<form id="auth-form">${fields}<button class="primary">${step === 'email' ? 'Send verification link' : step === 'verify' ? 'Verify and continue' : 'Continue'}</button></form>`}<p class="message" role="status">${escape(message)}</p><div class="auth-links">${step === 'identity' ? '<button class="text" data-action="register">Create account</button>' : ''}${step === 'password' ? '<button class="text" data-action="reset">Forgot password?</button>' : support()}<button class="text" data-action="back">Back to sign in</button></div></section></main>`;
}

function usage() {
  const data = profile.subscription, remaining = Math.max(0, data.quota_bytes - data.used_bytes);
  const active = data.quota_bytes > 0;
  return `<div class="usage"><div class="metric"><h3>Remaining data</h3><div class="usage-value">${active ? gb(remaining) + '<span>GB</span>' : '-/- GB'}</div><progress aria-label="Data remaining" max="${data.quota_bytes || 1}" value="${remaining}"></progress></div><div class="metric"><h3>Current plan</h3><div class="usage-value">${active ? gb(data.used_bytes) + ' / ' + gb(data.quota_bytes) : '-/-'}<span>GB</span></div><small>${active ? 'Includes route multipliers' : 'No active allowance'}</small></div><div class="metric"><h3>Plan ends</h3><div class="usage-value" style="font-size:22px">${data.period_end ? date(data.period_end) : '—'}</div><small>${active ? 'Top-ups keep this expiry date' : 'Starts with your first allowance'}</small></div></div>`;
}

function content() {
  if (view === 'Overview') return usage() + `<section class="panel"><div class="panel-head"><h2>RootServers</h2>${button('Route guide →','Documentation')}</div><div class="table-wrap"><table><thead><tr><th>Server</th><th>Data usage</th><th>Access</th></tr></thead><tbody>${profile.nodes.map(node => `<tr><td>${escape(node.display_name)}<small>${escape(node.line_description)}</small></td><td>${node.usage_multiplier_tenths / 10}×</td><td>${node.available ? 'Available' : 'Unavailable'}</td></tr>`).join('') || '<tr><td colspan="3">No routes assigned.</td></tr>'}</tbody></table></div></section>`;
  if (view === 'Connect') return `<section class="section"><h2>Windows / MacOS Client</h2><p class="muted">Download the client, sign in and select a route.</p><a class="secondary" href="https://download.samutcheck.pro/" target="_blank" rel="noopener noreferrer">Download desktop client ↗</a></section><section class="section"><h2>Android Client</h2><p class="muted">Use the same account on Android.</p><a class="secondary" href="https://download.samutcheck.pro/" target="_blank" rel="noopener noreferrer">Download Android client ↗</a></section><section class="section"><h2>iPhone / iPad</h2><p class="muted">Create one device link for Shadowrocket or Hiddify. Each subscription includes all available routes.</p>${button('Manage subscriptions →','Devices')}</section>`;
  if (view === 'Devices') return `<section class="section"><h2>Devices</h2><p class="muted">Each device has its own access. Revoking one device keeps your other devices connected.</p>${(profile.devices || []).map(device => `<div class="entry"><div><h3>${escape(device.display_name || device.platform + ' device')}</h3><p>${escape(device.platform)} · ${device.enabled ? 'Enabled' : 'Revoked'} · ${device.last_seen_at ? 'Last active ' + date(device.last_seen_at) : 'Not connected yet'}</p><small>${escape(device.id)}</small></div><div class="actions">${device.enabled && device.subscription ? `<button class="secondary" data-action="show-device" data-device="${escape(device.id)}">Subscription</button>` : ''}${device.enabled ? `<button class="secondary" data-action="revoke-device" data-device="${escape(device.id)}">Revoke access</button>` : ''}</div></div><details><summary>Rename device</summary><form id="rename-${escape(device.id)}" data-device-form="rename"><input type="hidden" name="device_id" value="${escape(device.id)}"><label>Device name<input name="name" value="${escape(device.display_name)}" maxlength="64" required></label><button class="secondary">Save name</button></form></details>${device.enabled && device.subscription ? `<details><summary>Replace this subscription</summary><form data-device-form="rotate"><input type="hidden" name="device_id" value="${escape(device.id)}"><label>Current password<input name="password" type="password" autocomplete="current-password" required></label><button class="secondary">Replace link</button></form></details>` : ''}`).join('') || '<p>No devices yet.</p>'}</section><section class="section"><h2>Add a subscription device</h2><form id="device-form"><label>Device name<input name="name" placeholder="My iPhone" maxlength="64" required></label><button class="secondary">Create subscription</button></form>${subscription ? `<div class="code">${escape(subscription)}</div><div class="actions"><button class="secondary" data-action="copy-hiddify">Copy for Hiddify</button><button class="secondary" data-action="copy-shadowrocket">Copy for Shadowrocket</button><a href="hiddify://import/${escape(subscription)}#Sam-Hysteria2">Open in Hiddify ↗</a></div>` : ''}</section>`;
  if (view === 'Security') return `<section class="section"><div class="entry"><div><h3>Account</h3><p>${escape(profile.account.display_name)}</p></div></div><div class="entry"><div><h3>Email</h3><p>${escape(profile.email || 'Not bound')}</p></div><span class="badge">${profile.email ? 'Verified' : 'Setup needed'}</span></div><details><summary>${profile.email ? 'Change email' : 'Bind email'}</summary><form id="email-form"><label>Email <input name="email" type="email" autocomplete="email" required></label><label>Current password <input name="password" type="password" autocomplete="current-password" required></label><div class="actions"><button class="secondary">Send verification link</button></div></form></details><div class="entry"><div><h3>Password</h3><p>Use your verified email to set a new password.</p></div><button class="secondary" data-action="reset" ${profile.email ? '' : 'disabled'}>Send reset email</button></div><p>${support()}</p></section>`;
  return `<section class="section"><h2>Getting connected</h2><details><summary>Windows / MacOS / Android</summary><p>Download the official client from Connect, sign in, choose an available route and connect.</p></details><details><summary>Shadowrocket / Hiddify</summary><p>In Devices, copy the link for your app and import it as a subscription. The subscription includes every available node for this device. Refresh to receive route updates.</p></details></section><section class="section"><h2>我如何选择节点？</h2><p>Why this, Specs, route measurements and connection comparisons.</p><a class="secondary" href="/docs/nodes" target="_blank" rel="noopener noreferrer">Open node guide ↗</a></section><section class="section"><h2>Usage & support</h2><p>1 GB on a 4.3× route deducts 4.3 GB from your allowance. Your first allowance starts a 30-day plan. Top-ups add data without extending its end date. At expiry, unused data is cleared and your account remains available without an active plan.</p><p>If a route fails, refresh your subscription and try another available route. If you have lost your account name or email access, ${support()}.</p></section>`;
}

function render() {
  if (!profile) { app.innerHTML = auth(); return; }
  app.innerHTML = `<div class="shell"><header class="masthead"><div class="masthead-inner"><div class="identity"><div class="brand">United Portal</div><span class="divider">/</span><div class="account">${escape(profile.account.display_name)}</div></div><div class="header-actions"><button class="text" data-action="theme">${document.documentElement.dataset.theme === 'dark' ? 'Light mode' : 'Dark mode'}</button><button class="text" data-action="logout">Sign out</button></div></div></header><div class="nav-wrap"><nav class="nav" aria-label="Portal sections">${tabs.map(tab => `<button data-view="${tab}" ${view === tab ? 'aria-current="page"' : ''}>${tab}</button>`).join('')}</nav></div><main class="main"><div class="heading"><h1>${view}</h1></div><p class="message" role="status">${escape(message)}</p><div class="view">${content()}</div><footer class="foot"><span>United Portal</span>${support()}</footer></main></div>`;
}

async function refresh() { profile = await api('profile'); identity = profile.account.display_name; }

document.addEventListener('click', async event => {
  const target = event.target.closest('button');
  if (!target || (target.form && target.type === 'submit')) return;
  if (target.dataset.view) { view = target.dataset.view; message = ''; render(); return; }
  target.disabled = true;
  try {
    const action = target.dataset.action;
    message = '';
    if (action === 'theme') document.documentElement.dataset.theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    if (action === 'register') { identity = ''; step = 'register'; }
    if (action === 'back') { verification = ''; step = 'identity'; identity = ''; }
    if (action === 'logout') { await api('logout', {}); profile = null; subscription = ''; step = 'identity'; }
    if (action === 'reset') { await api('reset', {identity}); message = 'If the account has a verified email, a reset link has been sent.'; }
    if (action === 'show-device') subscription = (await api('devices/show', {device_id:target.dataset.device})).url;
    if (action === 'revoke-device' && confirm('Revoke this device? Its subscription and active connections will stop working.')) {
      await api('devices/revoke', {device_id:target.dataset.device}); subscription = ''; await refresh(); message = 'Access revoked. Connected nodes will disconnect this device after synchronization.';
    }
    if (['copy-hiddify','copy-shadowrocket'].includes(action) && subscription) {
      await navigator.clipboard.writeText(subscription + (action === 'copy-shadowrocket' ? '?format=base64' : '')); message = 'Subscription copied.';
    }
  } catch (error) { message = error.message; }
  render();
});

document.addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.target, data = Object.fromEntries(new FormData(form));
  form.querySelector('button').disabled = true;
  try {
    message = '';
    if (form.id === 'auth-form') {
      if (step === 'register') { await api('register', data); step = 'sent'; }
      else if (step === 'identity') { identity = data.identity.trim(); step = (await api('identify', {identity})).step; }
      else if (step === 'password') { await api('login', {identity, password:data.password}); await refresh(); }
      else if (step === 'email') { await api('claim', {identity,email:data.email}); step = 'sent'; }
      else if (step === 'verify') { const result = await api('verify', {token:verification,password:data.password || ''}); identity = result.identity || ''; verification = ''; step = 'identity'; message = 'Email verified. Save your account name and sign in to continue.'; }
    } else if (form.id === 'email-form') { await api('email', data); message = 'Check your new email address for the verification link.'; }
    else if (form.id === 'device-form') { subscription = (await api('devices/create', data)).url; await refresh(); message = 'Device created. Import its subscription below.'; }
    else if (form.dataset.deviceForm === 'rename') { await api('devices/rename', data); await refresh(); }
    else if (form.dataset.deviceForm === 'rotate') { subscription = (await api('devices/rotate', data)).url; await refresh(); message = 'Old link revoked. Import the new subscription below.'; }
  } catch (error) { message = error.message; }
  render();
});

if (verification) api('verify-info',{token:verification}).then(data=>{needsPassword=data.needs_password;}).catch(error=>{verification='';step='identity';message=error.message;}).finally(render);
else refresh().catch(error => { if (error.message !== 'Please sign in.') message = error.message; }).finally(render);
