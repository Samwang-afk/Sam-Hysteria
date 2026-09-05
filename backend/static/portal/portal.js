const app = document.querySelector('#app');
const tabs = ['Overview', 'Connect', 'Devices', 'Security', 'Documentation'];
let profile = null, view = 'Overview', step = 'identity', identity = '', message = '', subscription = '';
let verification = new URLSearchParams(location.hash.slice(1)).get('verify') || '';
let needsPassword = true;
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
  const headings = {identity:'Sign in',password:'Welcome back',email:'Set up your account',verify:'Verify your email',sent:'Check your inbox'};
  let fields = '';
  if (step === 'identity') fields = '<label>Account name<input name="identity" autocomplete="username" placeholder="name#1234" required></label>';
  if (step === 'password') fields = '<label>Password<input name="password" type="password" autocomplete="current-password" required></label>';
  if (step === 'email') fields = '<label>Email address<input name="email" type="email" autocomplete="email" required></label><p class="muted">Follow the email link to verify your address and set a password.</p>';
  if (step === 'verify') fields = needsPassword ? '<label>New password<input name="password" type="password" autocomplete="new-password" minlength="8" maxlength="128" required></label>' : '<p class="muted">Confirm this email address for your account.</p>';
  return `<main class="auth"><section class="auth-card"><div class="brand">United Portal</div><h1>${headings[step]}</h1>${step !== 'identity' && identity ? `<p class="muted">${escape(identity)}</p>` : ''}${step === 'sent' ? '<p class="muted">If your account is eligible, a verification email will arrive shortly. The link expires in 30 minutes.</p>' : `<form id="auth-form">${fields}<button class="primary">${step === 'email' ? 'Send verification link' : step === 'verify' ? 'Verify and continue' : 'Continue'}</button></form>`}<p class="message" role="status">${escape(message)}</p><div class="auth-links">${step === 'password' ? '<button class="text" data-action="reset">Forgot password?</button>' : support()}<button class="text" data-action="back">Back to sign in</button></div></section></main>`;
}

function usage() {
  const data = profile.subscription, remaining = Math.max(0, data.quota_bytes - data.used_bytes);
  return `<div class="usage"><div class="metric"><h3>Remaining data</h3><div class="usage-value">${gb(remaining)}<span>GB</span></div><progress aria-label="Data remaining" max="${data.quota_bytes || 1}" value="${remaining}"></progress></div><div class="metric"><h3>Used this month</h3><div class="usage-value">${gb(data.used_bytes)}<span>GB</span></div><small>of ${gb(data.quota_bytes)} GB · Includes multipliers</small></div><div class="metric"><h3>Next reset</h3><div class="usage-value" style="font-size:22px">${date(data.period_end)}</div><small>${escape(data.status.replaceAll('_', ' '))}</small></div></div>`;
}

function content() {
  if (view === 'Overview') return usage() + `<section class="panel"><div class="panel-head"><h2>RootServers</h2>${button('Route guide →','Documentation')}</div><div class="table-wrap"><table><thead><tr><th>Server</th><th>Data usage</th><th>Access</th></tr></thead><tbody>${profile.nodes.map(node => `<tr><td>${escape(node.display_name)}<small>${escape(node.line_description)}</small></td><td>${node.usage_multiplier_tenths / 10}×</td><td>${node.available ? 'Available' : 'Unavailable'}</td></tr>`).join('') || '<tr><td colspan="3">No routes assigned.</td></tr>'}</tbody></table></div></section>`;
  if (view === 'Connect') return `<section class="section"><h2>Windows / MacOS Client</h2><p class="muted">Download the client, sign in with your account and select a route.</p><a class="secondary" href="https://download.samutcheck.pro/" target="_blank" rel="noopener noreferrer">Download client ↗</a></section><section class="section"><h2>Shadowrocket / Hiddify</h2><p class="muted">Get your subscription link and import it into your app.</p>${button('Get subscription →','Devices')}</section>`;
  if (view === 'Devices') return `<section class="section"><h2>Your subscription</h2><p class="muted">One subscription credential for your apps. Keep it private.</p><div class="code">${subscription ? escape(subscription) : 'Subscription URL hidden'}</div><div class="actions"><button class="secondary" data-action="subscription">Show subscription</button><button class="secondary" data-action="copy-hiddify">Copy for Hiddify</button><button class="secondary" data-action="copy-shadowrocket">Copy for Shadowrocket</button></div>${subscription ? `<div class="actions"><a href="hiddify://import/${escape(subscription)}#Sam-Hysteria2">Open in Hiddify ↗</a></div>` : ''}</section><details><summary>Replace subscription link</summary><p>The previous Portal link will stop working. Import the new link in each app. Older links issued before Portal are managed by support.</p><form id="rotate-form"><label>Current password <input name="password" type="password" autocomplete="current-password" required></label><div class="actions"><button class="secondary">Replace link</button></div></form></details>`;
  if (view === 'Security') return `<section class="section"><div class="entry"><div><h3>Account</h3><p>${escape(profile.account.display_name)}</p></div></div><div class="entry"><div><h3>Email</h3><p>${escape(profile.email || 'Not bound')}</p></div><span class="badge">${profile.email ? 'Verified' : 'Setup needed'}</span></div><details><summary>${profile.email ? 'Change email' : 'Bind email'}</summary><form id="email-form"><label>Email <input name="email" type="email" autocomplete="email" required></label><label>Current password <input name="password" type="password" autocomplete="current-password" required></label><div class="actions"><button class="secondary">Send verification link</button></div></form></details><div class="entry"><div><h3>Password</h3><p>Use your verified email to set a new password.</p></div><button class="secondary" data-action="reset" ${profile.email ? '' : 'disabled'}>Send reset email</button></div><p>${support()}</p></section>`;
  return `<section class="section"><h2>Getting connected</h2><details><summary>Windows / MacOS</summary><p>Download the official client from Connect, sign in, choose an available route and connect.</p></details><details><summary>Shadowrocket / Hiddify</summary><p>In Devices, copy the link for your app and import it as a subscription. Both formats use the same credential. Refresh to receive route updates.</p></details></section><section class="section"><h2>RootServers</h2>${profile.nodes.map(node => `<details><summary>${escape(node.display_name)}</summary><p class="docs-copy"><strong>Why this?</strong><br>${escape(node.why || 'No introduction published yet.')}</p><p class="docs-copy"><strong>Specs</strong><br>${escape(node.specs || node.line_description)}<br>${node.usage_multiplier_tenths/10}× data usage</p></details>`).join('')}</section><section class="section"><h2>Usage & support</h2><p>1 GB on a 4.3× route deducts 4.3 GB from your allowance. Usage resets on the date shown in Overview, using UTC+8.</p><p>If a route fails, refresh your subscription and try another available route. If you have lost your account name or email access, ${support()}.</p></section>`;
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
    if (action === 'back') { verification = ''; step = 'identity'; identity = ''; }
    if (action === 'logout') { await api('logout', {}); profile = null; subscription = ''; step = 'identity'; }
    if (action === 'reset') { await api('reset', {identity}); message = 'If the account has a verified email, a reset link has been sent.'; }
    if (['subscription','copy-hiddify','copy-shadowrocket'].includes(action)) {
      subscription = (await api('subscription', {})).url;
      if (action.startsWith('copy-')) { await navigator.clipboard.writeText(subscription + (action === 'copy-shadowrocket' ? '?format=base64' : '')); message = 'Subscription copied.'; }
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
      if (step === 'identity') { identity = data.identity.trim(); step = (await api('identify', {identity})).step; }
      else if (step === 'password') { await api('login', {identity, password:data.password}); await refresh(); }
      else if (step === 'email') { await api('claim', {identity,email:data.email}); step = 'sent'; }
      else if (step === 'verify') { await api('verify', {token:verification,password:data.password || ''}); verification = ''; step = 'identity'; message = 'Email verified. Sign in to continue.'; }
    } else if (form.id === 'email-form') { await api('email', data); message = 'Check your new email address for the verification link.'; }
    else if (form.id === 'rotate-form') { subscription = (await api('subscription/rotate', data)).url; message = 'Link replaced. Import the new link in your apps.'; }
  } catch (error) { message = error.message; }
  render();
});

if (verification) api('verify-info',{token:verification}).then(data=>{needsPassword=data.needs_password;}).catch(error=>{verification='';step='identity';message=error.message;}).finally(render);
else refresh().catch(error => { if (error.message !== 'Please sign in.') message = error.message; }).finally(render);
