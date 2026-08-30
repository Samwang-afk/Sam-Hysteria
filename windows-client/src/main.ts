import { invoke } from "@tauri-apps/api/core";
import avatar from "./avatar.png";
import { isPremiumAccent } from "./node-style";
import { connectionButtonDisabled } from "./update-policy";
import "./styles.css";

type Mode = "rule" | "global";
type Status = "stopped" | "connecting" | "authenticating" | "tunneling" | "routing" | "connected" | "reconnecting" | "error";

interface ClientState {
  activated: boolean;
  account: string;
  usedBytes: number;
  quotaBytes: number;
  resetAt: number;
  mode: Mode;
  status: Status;
  error: string;
  downloadBps: number;
  uploadBps: number;
  tip: string;
  accountMode: boolean;
  migrationClaimed: boolean;
  canAutoClaim: boolean;
  migrationError: string;
  nodeId: string;
  selectedNodeId: string;
  updateRequired: boolean;
  updateNotice: UpdateNotice | null;
}

interface UpdateNotice {
  version: string;
  mandatory: boolean;
  notes: string;
}

interface NodeEntry {
  nodeId: string;
  displayName: string;
  lineDescription: string;
  accentToken: string;
  usageMultiplierTenths: number;
  default: boolean;
  selectable: boolean;
  available: boolean;
  status: string;
  unavailableReason: string | null;
}

const app = document.querySelector<HTMLElement>("#app")!;
let state: ClientState | null = null;
let busy = false;
let accountError = "";
let activationError = "";
let nodes: NodeEntry[] = [];
let nodesOpen = false;
let nodesError = "";
let nodesBusy = false;
let nodesLoaded = false;
const previewMode = import.meta.env.DEV ? new URLSearchParams(location.search).get("preview") : null;
const preview = previewMode === "main" || previewMode === "nodes";
if (previewMode === "nodes") nodesOpen = true;
const previewNodes: NodeEntry[] = [
  { nodeId: "my-prem", displayName: "Kumpur,Malaysia", lineDescription: "CN2 GIA 高速跨国专线 · 4.3× 用量", accentToken: "gold", usageMultiplierTenths: 43, default: true, selectable: true, available: true, status: "healthy", unavailableReason: null },
  { nodeId: "hk-prem", displayName: "Kowloon,HongKong", lineDescription: "HKB 香港宽频", accentToken: "blue", usageMultiplierTenths: 10, default: false, selectable: true, available: true, status: "healthy", unavailableReason: null },
  { nodeId: "jp-prem", displayName: "Osaka,Japan", lineDescription: "SoftBank 普通线路", accentToken: "orange", usageMultiplierTenths: 10, default: false, selectable: false, available: false, status: "disabled", unavailableReason: "closed" },
];

const statusText: Record<Status, string> = {
  stopped: "未连接",
  connecting: "连接中",
  authenticating: "正在认证",
  tunneling: "启动代理",
  routing: "应用规则",
  connected: "已连接",
  reconnecting: "重新连接中",
  error: "连接失败",
};
const nodeUnavailableText: Record<string, string> = {
  closed: "未开放",
  maintenance: "维护中",
  shadow: "影子模式",
  stale: "心跳过期",
  stats_unavailable: "统计不可用",
  cache_stale: "缓存未同步",
  down: "离线",
  degraded: "降级",
  unknown: "未知",
};

async function call<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  if (!preview) return invoke<T>(command, args);
  if (command === "list_nodes") return previewNodes as T;
  const current = state ?? {
    activated: true, account: "sammod #6738", usedBytes: 38.4 * 1024 ** 3, quotaBytes: 2 * 1024 ** 4,
    resetAt: 0, mode: "rule", status: "connected", error: "", downloadBps: 2.7 * 1024 ** 2,
    uploadBps: 184 * 1024, tip: "CN2 GIA 线路价格不菲，好用记得去 GitHub/Samwang-afk 支持下作者！",
    accountMode: true, migrationClaimed: true, canAutoClaim: false, migrationError: "", nodeId: "my-prem", selectedNodeId: "my-prem",
    updateRequired: false, updateNotice: null,
  } satisfies ClientState;
  if (command === "set_mode" && args?.mode) current.mode = args.mode as Mode;
  if (command === "select_node" && args?.nodeId) {
    current.nodeId = args.nodeId as string;
    current.selectedNodeId = args.nodeId as string;
  }
  if (command === "dismiss_update") current.updateNotice = null;
  return current as T;
}

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, character => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]!);
}

function bytes(value: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let size = Math.max(0, value);
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) { size /= 1024; unit += 1; }
  return `${size.toFixed(unit < 2 ? 0 : 1)} ${units[unit]}`;
}

function rate(value: number): string {
  return value > 0 ? `${bytes(value)}/s` : "0 B/s";
}

function renderActivation(message = activationError): void {
  const canRecover = /(系统代理|另一个进程|遗留 core)/.test(message);
  app.innerHTML = `
    <section class="activation">
      <img class="avatar activation-avatar" src="${avatar}" alt="" />
      <p class="eyebrow">DESKTOP CLIENT</p>
      <h1>创建或登录账号</h1>
      <p class="activation-copy">激活码仅用于首次注册；之后使用完整账号和密码登录。</p>
      ${updateNoticePanel()}
      <form id="activation-form">
        <label>激活码<input id="code" required minlength="16" maxlength="128" autocomplete="off" spellcheck="false" /></label>
        <label>账号名<input id="account" required maxlength="32" pattern="[A-Za-z0-9][A-Za-z0-9_.\\-]{0,31}" autocomplete="username" spellcheck="false" /><small>1–32 位英文字母、数字、点、下划线或连字符</small></label>
        <label>自选 tag<input id="tag" required minlength="4" maxlength="4" pattern="[A-Za-z0-9]{4}" spellcheck="false" /><small>4 位英文字母或数字；完整账号为 name#tag</small></label>
        <label>密码<input id="register-password" type="password" required minlength="8" maxlength="128" autocomplete="new-password" /></label>
        <button class="primary wide" type="submit">创建账号</button>
      </form>
      <p class="eyebrow">已有账号</p>
      <form id="login-form">
        <label>账号<input id="login-identity" required maxlength="37" autocomplete="username" spellcheck="false" placeholder="name#0000" /></label>
        <label>密码<input id="login-password" type="password" required minlength="8" maxlength="128" autocomplete="current-password" /></label>
        <button class="primary wide" type="submit">登录</button>
      </form>
      <p class="error" role="status">${message}</p>
      ${canRecover ? '<button id="recovery-button" class="soft wide" type="button">恢复系统代理</button>' : ""}
      <details class="alternative"><summary>使用管理员迁移码</summary>${migrationForm("activation")}</details>
    </section>`;
  document.querySelector<HTMLFormElement>("#login-form")!.addEventListener("submit", loginAccount);
  document.querySelector<HTMLFormElement>("#activation-form")!.addEventListener("submit", activate);
  document.querySelector<HTMLFormElement>("#migration-form-activation")!.addEventListener("submit", claimMigration);
  document.querySelector<HTMLButtonElement>("#recovery-button")?.addEventListener("click", recoverProxy);
  bindUpdateActions();
}

function migrationForm(scope: "activation" | "main"): string {
  return `<form id="migration-form-${scope}" class="compact-form">
    <label>账号<input id="migration-identity-${scope}" required maxlength="37" autocomplete="username" spellcheck="false" placeholder="name#0000" /></label>
    <label>迁移码<input id="migration-code-${scope}" required minlength="16" maxlength="128" autocomplete="off" spellcheck="false" /></label>
    <label>新密码（账号尚未设置时填写）<input id="migration-password-${scope}" type="password" minlength="8" maxlength="128" autocomplete="new-password" /></label>
    <button class="soft wide" type="submit">完成迁移</button>
  </form>`;
}

function accountPanel(): string {
  if (!state) return "";
  const message = accountError || state.migrationError;
  if (state.migrationClaimed && !message) return "";
  if (state.migrationClaimed) return `<section class="account-upgrade">
    <div><strong>账号资料未刷新</strong><p>本地 HY2 凭据和节点配置未更改。可重试，会话失效时请重新登录。</p></div>
    <button id="account-refresh" class="soft" type="button">重试</button>
    <details><summary>重新登录</summary><form id="login-form-main" class="compact-form"><label>账号<input id="login-identity-main" required maxlength="37" autocomplete="username" placeholder="name#0000" /></label><label>密码<input id="login-password-main" type="password" required minlength="8" maxlength="128" autocomplete="current-password" /></label><button class="soft wide" type="submit">登录</button></form></details>
    <p class="error" role="status">${message}</p>
  </section>`;
  if (state.canAutoClaim) return `<section class="account-upgrade">
    <div><strong>设置账号密码</strong><p>旧连接已安全升级，设置密码后可在其他设备登录。</p></div>
    <form id="claim-form" class="inline-form"><input id="claim-password" aria-label="新密码" type="password" required minlength="8" maxlength="128" autocomplete="new-password" placeholder="至少 8 位密码" /><button class="soft" type="submit">设置密码</button></form>
    ${message ? '<details><summary>密码已设置？重新登录</summary><form id="login-form-main" class="compact-form"><label>账号<input id="login-identity-main" required maxlength="37" autocomplete="username" placeholder="name#0000" /></label><label>密码<input id="login-password-main" type="password" required minlength="8" maxlength="128" autocomplete="current-password" /></label><button class="soft wide" type="submit">登录</button></form></details>' : ""}
    <p class="error" role="status">${message}</p>
  </section>`;
  return `<section class="account-upgrade">
    <div><strong>完成账号迁移</strong><p>当前 HY2 凭据已保留。可用已设置的账号密码登录，或使用管理员迁移码。</p></div>
    <button id="account-refresh" class="soft" type="button">重试自动升级</button>
    <details><summary>使用账号密码</summary><form id="login-form-main" class="compact-form"><label>账号<input id="login-identity-main" required maxlength="37" autocomplete="username" placeholder="name#0000" /></label><label>密码<input id="login-password-main" type="password" required minlength="8" maxlength="128" autocomplete="current-password" /></label><button class="soft wide" type="submit">登录并迁移</button></form></details>
    <details><summary>使用管理员迁移码</summary>${migrationForm("main")}</details>
    <p class="error" role="status">${message}</p>
  </section>`;
}

function isPremiumNode(nodeId: string): boolean {
  const node = nodes.find(entry => entry.nodeId === nodeId);
  return node ? isPremiumAccent(node.accentToken) : nodeId === "my-prem";
}

function nodeMenu(): string {
  if (!state) return "";
  const currentState = state;
  const selectedNodeId = currentState.selectedNodeId || currentState.nodeId;
  const current = nodes.find(node => node.nodeId === selectedNodeId);
  const label = current?.displayName || selectedNodeId || "当前线路";
  const premium = isPremiumNode(selectedNodeId);
  const options = nodes.map(node => {
    const disabled = !node.selectable || !node.available;
    const selected = node.nodeId === selectedNodeId;
    const selectedPremium = selected && isPremiumAccent(node.accentToken);
    const accent = ["gold", "blue", "orange"].includes(node.accentToken) ? node.accentToken : "blue";
    const status = disabled ? (nodeUnavailableText[node.unavailableReason || ""] || "不可用") : "可用";
    return `<label class="node-option accent-${accent}${disabled ? " unavailable" : ""}" title="${escapeHtml(disabled ? status : node.lineDescription)}">
      <span class="node-accent" aria-hidden="true"></span>
      <input class="node-radio" type="radio" name="selected-node" value="${escapeHtml(node.nodeId)}" data-node-id="${escapeHtml(node.nodeId)}" aria-label="${escapeHtml(node.displayName)}${selectedPremium ? "，高速线路" : ""}" ${selected ? "checked" : ""} ${disabled || nodesBusy ? "disabled" : ""} />
      <span class="node-copy"><span class="node-name"><strong>${escapeHtml(node.displayName)}</strong>${selectedPremium ? '<i class="premium-node-icon" aria-hidden="true">&#xE945;</i>' : ""}</span><small><b>线路</b> ${escapeHtml(node.lineDescription)}</small></span>
      <span class="node-status ${disabled ? "unavailable" : "available"}"><i aria-hidden="true"></i>${escapeHtml(status)}</span>
    </label>`;
  }).join("");
  const showPremiumNote = nodes.some(node => isPremiumAccent(node.accentToken));
  return `<button id="node-trigger" class="node-trigger" type="button" aria-label="${premium ? "高速线路 " : ""}${escapeHtml(label)} · 线路" aria-haspopup="dialog" aria-expanded="${nodesOpen}" ${busy || nodesBusy || !currentState.accountMode ? "disabled" : ""}>${premium ? '<i class="premium-node-icon" aria-hidden="true">&#xE945;</i>' : ""}${escapeHtml(label)} <span>· 线路</span><b aria-hidden="true">▾</b></button>
    ${nodesOpen ? `<dialog id="node-dialog" class="node-dialog" aria-labelledby="node-dialog-title" aria-describedby="node-dialog-subtitle">
      <header class="node-dialog-head"><h2 id="node-dialog-title">选择线路</h2><p id="node-dialog-subtitle">仅在这台 Windows 设备上生效</p></header>
      <div class="node-list" role="radiogroup" aria-label="可用线路">${nodesBusy && !options ? '<p class="node-dialog-message">正在更新线路…</p>' : options || '<p class="node-dialog-message">暂无线路</p>'}</div>
      ${nodesError ? `<p class="node-dialog-error" role="status">${escapeHtml(nodesError)}</p>` : ""}
      ${showPremiumNote ? '<aside class="node-note"><strong>CN2 GIA 专线说明</strong><p>CN2 GIA 是当前最顶级跨国线路，去程中国移动专线，回程 CN2 AS4809 线路，网络高峰不拥堵。</p></aside>' : ""}
    </dialog>` : ""}`;
}

function focusNodeOption(): void {
  const options = [...document.querySelectorAll<HTMLInputElement>(".node-radio:not(:disabled)")];
  const selectedNodeId = state?.selectedNodeId || state?.nodeId;
  (options.find(option => option.dataset.nodeId === selectedNodeId) || options[0])?.focus();
}

function closeNodes(): void {
  nodesOpen = false;
  renderMain();
  requestAnimationFrame(() => document.querySelector<HTMLButtonElement>("#node-trigger")?.focus());
}

async function loadNodes(render = true): Promise<void> {
  if (!state?.accountMode || nodesBusy) return;
  nodesBusy = true;
  if (render) renderMain();
  try {
    nodes = await call<NodeEntry[]>("list_nodes");
    nodesError = "";
    nodesLoaded = true;
  } catch (error) {
    nodesError = String(error);
  } finally {
    nodesBusy = false;
    if (render) renderMain();
  }
}

async function toggleNodes(): Promise<void> {
  if (nodesBusy) return;
  if (nodesOpen) {
    closeNodes();
    return;
  }
  nodesOpen = true;
  renderMain();
  await loadNodes();
  focusNodeOption();
}

async function selectNode(nodeId: string): Promise<void> {
  if (!state || nodesBusy || busy) return;
  nodesBusy = true;
  nodesError = "";
  renderMain();
  try {
    state = await call<ClientState>("select_node", { nodeId });
    nodesOpen = false;
  } catch (error) {
    nodesError = String(error);
    try { state = await call<ClientState>("get_state"); } catch { /* keep the last snapshot */ }
  } finally {
    nodesBusy = false;
    renderMain();
    if (!nodesOpen) requestAnimationFrame(() => document.querySelector<HTMLButtonElement>("#node-trigger")?.focus());
  }
}

function renderMain(): void {
  if (!state) return;
  const selectedNodeId = state.selectedNodeId || state.nodeId;
  const connected = state.status === "connected";
  const pending = !["stopped", "connected", "error"].includes(state.status);
  const progress = state.quotaBytes ? Math.min(100, state.usedBytes / state.quotaBytes * 100) : 0;
  const face = connected ? "*(´・ω・`)" : pending ? "(・▽・…)" : "(´・_・`)";
  app.innerHTML = `
    <div class="shell${isPremiumNode(selectedNodeId) ? " premium-theme" : ""}">
      <header class="topbar">
        <img class="avatar" src="${avatar}" alt="" />
        <div><h1>Sam's Hysteria2 desktop client</h1><p class="status-line"><span class="dot ${connected ? "live" : ""}"></span>${statusText[state.status]}</p></div>
      </header>
      <aside class="tip"><span class="bulb" aria-hidden="true">◇</span><div><strong>PRO TIP</strong><p>${state.tip}</p></div></aside>
      ${updateNoticePanel()}
      <section class="dashboard">
        <article class="card connection ${connected ? "connected" : ""}">
          <div class="card-head"><span class="connection-label"><i class="shield-check-icon" aria-hidden="true"><b>&#xEA18;</b><em>&#xE73E;</em></i>代理连接</span><button id="connection-button" class="soft" ${connectionButtonDisabled(state.status, busy, state.updateRequired) ? "disabled" : ""}>${connected ? "断开" : "连接"}</button></div>
          <div class="connection-title"><div><strong>${statusText[state.status]}</strong>${nodeMenu()}</div><span class="face ${pending ? "thinking" : ""}">${face}</span></div>
          <div class="metrics"><div><b>—</b><small>延迟</small></div><div><b>↓ ${rate(state.downloadBps)}</b><small>下载</small></div><div><b>↑ ${rate(state.uploadBps)}</b><small>上传</small></div></div>
        </article>
        <article class="card usage">
          <div class="card-head"><span>▤&nbsp; 本月流量</span></div>
          <p class="usage-number">${bytes(state.usedBytes)} <small>/ ${bytes(state.quotaBytes)}</small></p>
          <div class="progress"><span style="width:${progress}%"></span></div>
          <p class="account">○&nbsp; Signed in as <strong>${state.account}</strong></p>
        </article>
      </section>
      <section class="mode-card">
        <div><strong>代理模式</strong><p>Rule 按规则分流；Global 将客户端接管的流量发送到当前节点，局域网仍直连。</p></div>
        <div class="segments" role="group" aria-label="代理模式"><button data-mode="rule" class="${state.mode === "rule" ? "active" : ""}" ${pending || busy ? "disabled" : ""}>Rule</button><button data-mode="global" class="${state.mode === "global" ? "active" : ""}" ${pending || busy ? "disabled" : ""}>Global</button></div>
      </section>
      ${accountPanel()}
      <p class="runtime-error" role="status">${state.error}</p>
    </div>`;
  document.querySelector<HTMLButtonElement>("#connection-button")!.addEventListener("click", toggleConnection);
  document.querySelector<HTMLButtonElement>("#node-trigger")?.addEventListener("click", toggleNodes);
  const nodeDialog = document.querySelector<HTMLDialogElement>("#node-dialog");
  if (nodeDialog) {
    nodeDialog.addEventListener("cancel", event => { event.preventDefault(); closeNodes(); });
    nodeDialog.addEventListener("click", event => { if (event.target === nodeDialog) closeNodes(); });
    document.querySelectorAll<HTMLInputElement>(".node-radio").forEach(option => option.addEventListener("click", () => {
      if (option.dataset.nodeId === (state?.selectedNodeId || state?.nodeId)) closeNodes();
      else void selectNode(option.dataset.nodeId!);
    }));
    nodeDialog.showModal();
  }
  document.querySelectorAll<HTMLButtonElement>("[data-mode]").forEach(button => button.addEventListener("click", () => setMode(button.dataset.mode as Mode)));
  document.querySelector<HTMLButtonElement>("#account-refresh")?.addEventListener("click", refreshAccount);
  document.querySelector<HTMLFormElement>("#claim-form")?.addEventListener("submit", claimAccount);
  document.querySelector<HTMLFormElement>("#login-form-main")?.addEventListener("submit", loginAccount);
  document.querySelector<HTMLFormElement>("#migration-form-main")?.addEventListener("submit", claimMigration);
  bindUpdateActions();
}

function updateNoticePanel(): string {
  const notice = state?.updateNotice;
  if (!notice) return "";
  return `<aside class="update-notice${notice.mandatory ? " mandatory" : ""}" role="status">
    <div><strong>${notice.mandatory ? "需要更新" : "发现新版本"} ${escapeHtml(notice.version)}</strong><p>${escapeHtml(notice.notes)}</p></div>
    <div class="update-actions"><button id="update-download" class="soft" type="button">下载</button>${notice.mandatory ? "" : '<button id="update-later" class="quiet" type="button">稍后</button>'}</div>
  </aside>`;
}

function bindUpdateActions(): void {
  document.querySelector<HTMLButtonElement>("#update-download")?.addEventListener("click", () => void openUpdateDownload());
  document.querySelector<HTMLButtonElement>("#update-later")?.addEventListener("click", () => void dismissUpdate());
}

async function openUpdateDownload(): Promise<void> {
  try { await call<void>("open_update_download"); }
  catch (error) {
    if (state) {
      state.error = String(error);
      state.activated ? renderMain() : renderActivation(state.error);
    }
  }
}

async function dismissUpdate(): Promise<void> {
  try {
    state = await call<ClientState>("dismiss_update");
    state.activated ? renderMain() : renderActivation();
  } catch { /* a notice can remain visible if dismissal races startup */ }
}

async function activate(event: SubmitEvent): Promise<void> {
  event.preventDefault();
  if (busy) return;
  busy = true;
  const code = document.querySelector<HTMLInputElement>("#code")!.value.trim();
  const accountName = document.querySelector<HTMLInputElement>("#account")!.value.trim();
  const tag = document.querySelector<HTMLInputElement>("#tag")!.value.trim();
  const password = document.querySelector<HTMLInputElement>("#register-password")!.value;
  try {
    state = await call<ClientState>("activate", { code, accountName, tag, password });
    activationError = "";
    renderMain();
  } catch (error) {
    activationError = String(error);
    renderActivation();
  } finally {
    busy = false;
    if (state && !state.accountMode) void refreshAccount();
  }
}

async function accountAction(command: string, args: Record<string, unknown>): Promise<void> {
  if (busy) return;
  busy = true;
  try {
    state = await call<ClientState>(command, args);
    accountError = "";
    activationError = "";
    if (state.accountMode) {
      nodesLoaded = true;
      await loadNodes(false);
    }
    busy = false;
    renderMain();
  } catch (error) {
    busy = false;
    if (state) {
      accountError = String(error);
      renderMain();
    } else {
      activationError = String(error);
      renderActivation();
    }
  }
}

async function loginAccount(event: SubmitEvent): Promise<void> {
  event.preventDefault();
  const main = (event.currentTarget as HTMLFormElement).id.endsWith("-main");
  const suffix = main ? "-main" : "";
  const identity = document.querySelector<HTMLInputElement>(`#login-identity${suffix}`)!.value;
  const password = document.querySelector<HTMLInputElement>(`#login-password${suffix}`)!.value;
  await accountAction("login_account", { identity, password });
}

async function claimAccount(event: SubmitEvent): Promise<void> {
  event.preventDefault();
  const password = document.querySelector<HTMLInputElement>("#claim-password")!.value;
  await accountAction("claim_account", { password });
}

async function claimMigration(event: SubmitEvent): Promise<void> {
  event.preventDefault();
  const scope = (event.currentTarget as HTMLFormElement).id.endsWith("-main") ? "main" : "activation";
  const identity = document.querySelector<HTMLInputElement>(`#migration-identity-${scope}`)!.value;
  const migrationCode = document.querySelector<HTMLInputElement>(`#migration-code-${scope}`)!.value;
  const password = document.querySelector<HTMLInputElement>(`#migration-password-${scope}`)!.value;
  await accountAction("claim_migration", { identity, migrationCode, password });
}

async function refreshAccount(): Promise<void> {
  await accountAction("refresh_account", {});
}

async function recoverProxy(): Promise<void> {
  if (busy) return;
  busy = true;
  try {
    state = await call<ClientState>("disconnect");
    renderActivation(state.error);
  } catch (error) {
    renderActivation(String(error));
  } finally { busy = false; }
}

async function toggleConnection(): Promise<void> {
  if (!state || busy) return;
  busy = true;
  try {
    state = await call<ClientState>(state.status === "connected" ? "disconnect" : "connect");
  } catch (error) {
    state.error = String(error);
  } finally { busy = false; renderMain(); }
}

async function setMode(mode: Mode): Promise<void> {
  if (!state || state.mode === mode || busy) return;
  busy = true;
  try { state = await call<ClientState>("set_mode", { mode }); }
  catch (error) { state.error = String(error); }
  finally { busy = false; renderMain(); }
}

async function refresh(): Promise<void> {
  try {
    const next = await call<ClientState>("get_state");
    const needsRender = JSON.stringify(next) !== JSON.stringify(state);
    state = next;
    if (needsRender && !nodesOpen) state.activated ? renderMain() : renderActivation(activationError || state.error);
    if (state.accountMode && !nodesLoaded) {
      nodesLoaded = true;
      void loadNodes();
    }
  } catch { /* app startup can briefly race Rust setup */ }
}

if (previewMode === "activation") renderActivation();
else {
  void refresh();
  window.setInterval(refresh, 1000);
}
