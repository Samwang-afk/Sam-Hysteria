const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const select = document.querySelector('#node-select');
let documentData = {nodes:[], generated_at:0};
let theme = matchMedia('(prefers-color-scheme:light)').matches ? 'light' : 'dark';
try { theme = localStorage.getItem('sam-portal-theme') || theme; } catch {}
document.documentElement.dataset.theme = theme;
document.querySelector('#theme').onclick = () => {
  theme = theme === 'dark' ? 'light' : 'dark'; document.documentElement.dataset.theme = theme;
  try { localStorage.setItem('sam-portal-theme', theme); } catch {}
};
const time = stamp => new Date(stamp * 1000).toLocaleString('zh-CN', {hour12:false});
function chart(node, key, title, unit, divisor = 1) {
  const samples = [...node.measurements].reverse(), end = documentData.generated_at, start = end - 86400;
  const valid = value => Number.isFinite(value) && value >= 0;
  const values = samples.filter(item => valid(item[key]));
  const peak = Math.max(1, ...values.map(item => item[key] / divisor));
  let path = '', previous = null;
  for (const item of samples) {
    if (!valid(item[key])) { previous = null; continue; }
    const x = 30 + (item.sampled_at - start) / 86400 * 234, y = 104 - item[key] / divisor / peak * 82;
    path += `${previous !== null && item.sampled_at - previous < 5400 ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)} `;
    previous = item.sampled_at;
  }
  const last = samples.at(-1), measured = last && valid(last[key]);
  const circles = values.map(item => `<circle cx="${(30 + (item.sampled_at-start)/86400*234).toFixed(1)}" cy="${(104-item[key]/divisor/peak*82).toFixed(1)}" r="2" fill="currentColor"><title>${escape(time(item.sampled_at))}: ${(item[key]/divisor).toFixed(1)} ${unit}</title></circle>`).join('');
  return `<article class="chart"><h3>${title}</h3><p>${measured ? `${(last[key]/divisor).toFixed(1)} <small>${unit}</small>` : '—'}</p><svg viewBox="0 0 280 140" role="img" aria-label="${title}，过去24小时"><path class="grid" d="M30 20V104H264 M30 62H264"/><text x="26" y="22" text-anchor="end">${peak < 100 ? peak.toFixed(1) : Math.ceil(peak)}</text><text x="26" y="106" text-anchor="end">0</text><text x="30" y="127">−24h</text><text x="264" y="127" text-anchor="end">Now</text>${values.length ? `<path class="curve" d="${path}"/>${circles}` : '<text class="empty" x="145" y="64" text-anchor="middle">暂无实测数据</text>'}</svg><small>${last ? `最近采样 ${escape(time(last.sampled_at))}${measured ? '' : ' · 测量失败或不可用'}` : '尚未采样'}</small></article>`;
}
function draw() {
  const node = documentData.nodes.find(node => node.id === select.value);
  document.querySelector('#charts').innerHTML = node ? chart(node,'rtt_ms','RTT','ms') + chart(node,'response_ms','网站响应','ms') + chart(node,'download_bps','短传输平均速率','Mbps',125000) : '';
  const sources = node ? [...new Set(node.measurements.map(item => item.source))] : [];
  document.querySelector('#source').textContent = sources.length ? `测量来源：${sources.join(' / ')}。记录时间使用你的设备时区。` : '暂未发布实测结果。规格中的参考数值不会被填入图表。';
}
async function load() {
  const button = document.querySelector('#refresh'), message = document.querySelector('#message');
  button.disabled = true;
  try {
    const response = await fetch('/portal-api/documentation', {cache:'no-store'});
    if (!response.ok) throw new Error();
    const data = await response.json();
    if (!Array.isArray(data.nodes) || !Number.isFinite(data.generated_at)) throw new Error();
    documentData = data;
    const selected = select.value;
    select.innerHTML = data.nodes.map(node => `<option value="${escape(node.id)}">${escape(node.display_name)}</option>`).join('');
    if (data.nodes.some(node => node.id === selected)) select.value = selected;
    document.querySelector('#nodes').innerHTML = data.nodes.map(node => `<article class="route"><div class="route-title"><h3>${escape(node.display_name)}</h3><small>${node.usage_multiplier_tenths/10}× · ${node.available ? 'Available' : 'Unavailable'}</small></div><div class="route-content"><p><b>Why this?</b>${escape(node.why || '管理员暂未发布用途介绍。')}</p><p><b>Specs</b>${escape(node.specs || node.line_description || '暂未发布规格。')}</p></div></article>`).join('');
    message.textContent = data.nodes.length ? '' : '暂未发布节点资料。';
    draw();
  } catch { message.textContent = '节点资料读取失败，请点击 Refresh 重试。已有数据可能过期。'; }
  finally { button.disabled = false; }
}
select.onchange = draw;
document.querySelector('#refresh').onclick = load;
load();
