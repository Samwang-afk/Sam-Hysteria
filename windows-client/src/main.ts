import { invoke } from "@tauri-apps/api/core";
import avatar from "./avatar.png";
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
}

const app = document.querySelector<HTMLElement>("#app")!;
let state: ClientState | null = null;
let busy = false;
const previewMode = import.meta.env.DEV ? new URLSearchParams(location.search).get("preview") : null;
const preview = previewMode === "main";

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

async function call<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  if (!preview) return invoke<T>(command, args);
  const current = state ?? {
    activated: true, account: "sammod #6738", usedBytes: 38.4 * 1024 ** 3, quotaBytes: 2 * 1024 ** 4,
    resetAt: 0, mode: "rule", status: "connected", error: "", downloadBps: 2.7 * 1024 ** 2,
    uploadBps: 184 * 1024, tip: "CN2 GIA 线路价格不菲，好用记得去 GitHub/Samwang-afk 支持下作者！",
  } satisfies ClientState;
  if (command === "set_mode" && args?.mode) current.mode = args.mode as Mode;
  return current as T;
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

function renderActivation(message = ""): void {
  const canRecover = /(系统代理|另一个进程|遗留 core)/.test(message);
  app.innerHTML = `
    <section class="activation">
      <img class="avatar activation-avatar" src="${avatar}" alt="" />
      <p class="eyebrow">DESKTOP CLIENT</p>
      <h1>激活 Sam's Hysteria2</h1>
      <p class="activation-copy">输入一次性激活码和账号名。普通账号每月包含 200 GB 流量。</p>
      <form id="activation-form">
        <label>激活码<input id="code" required minlength="16" maxlength="128" autocomplete="off" spellcheck="false" /></label>
        <label>账号名<input id="account" required maxlength="32" pattern="[A-Za-z0-9][A-Za-z0-9_.\\-]{0,31}" autocomplete="username" spellcheck="false" /><small>1–32 位英文字母、数字、点、下划线或连字符</small></label>
        <p class="error" role="status">${message}</p>
        ${canRecover ? '<button id="recovery-button" class="soft wide" type="button">恢复系统代理</button>' : ""}
        <button class="primary wide" type="submit">激活</button>
      </form>
    </section>`;
  document.querySelector<HTMLFormElement>("#activation-form")!.addEventListener("submit", activate);
  document.querySelector<HTMLButtonElement>("#recovery-button")?.addEventListener("click", recoverProxy);
}

function renderMain(): void {
  if (!state) return;
  const connected = state.status === "connected";
  const pending = !["stopped", "connected", "error"].includes(state.status);
  const progress = state.quotaBytes ? Math.min(100, state.usedBytes / state.quotaBytes * 100) : 0;
  const face = connected ? "*(´・ω・`)" : pending ? "(・▽・…)" : "(´・_・`)";
  app.innerHTML = `
    <div class="shell">
      <header class="topbar">
        <img class="avatar" src="${avatar}" alt="" />
        <div><h1>Sam's Hysteria2 desktop client</h1><p class="status-line"><span class="dot ${connected ? "live" : ""}"></span>${statusText[state.status]}</p></div>
      </header>
      <aside class="tip"><span class="bulb" aria-hidden="true">◇</span><div><strong>PRO TIP</strong><p>${state.tip}</p></div></aside>
      <section class="dashboard">
        <article class="card connection ${connected ? "connected" : ""}">
          <div class="card-head"><span>◉&nbsp; 代理连接</span><button id="connection-button" class="soft" ${pending || busy ? "disabled" : ""}>${connected ? "断开" : "连接"}</button></div>
          <div class="connection-title"><div><strong>${statusText[state.status]}</strong><p>台湾 · TW-04 &nbsp; ◈ Hysteria 2</p></div><span class="face ${pending ? "thinking" : ""}">${face}</span></div>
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
        <div><strong>代理模式</strong><p>Rule 按规则分流；Global 将客户端接管的流量发送到台湾节点，局域网仍直连。</p></div>
        <div class="segments" role="group" aria-label="代理模式"><button data-mode="rule" class="${state.mode === "rule" ? "active" : ""}" ${pending || busy ? "disabled" : ""}>Rule</button><button data-mode="global" class="${state.mode === "global" ? "active" : ""}" ${pending || busy ? "disabled" : ""}>Global</button></div>
      </section>
      <p class="runtime-error" role="status">${state.error}</p>
    </div>`;
  document.querySelector<HTMLButtonElement>("#connection-button")!.addEventListener("click", toggleConnection);
  document.querySelectorAll<HTMLButtonElement>("[data-mode]").forEach(button => button.addEventListener("click", () => setMode(button.dataset.mode as Mode)));
}

async function activate(event: SubmitEvent): Promise<void> {
  event.preventDefault();
  if (busy) return;
  busy = true;
  const code = document.querySelector<HTMLInputElement>("#code")!.value.trim();
  const accountName = document.querySelector<HTMLInputElement>("#account")!.value.trim();
  try {
    state = await call<ClientState>("activate", { code, accountName });
    renderMain();
  } catch {
    renderActivation("激活失败，请检查网络、激活码和账号名后重试");
  } finally { busy = false; }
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
    if (needsRender) state.activated ? renderMain() : renderActivation(state.error);
  } catch { /* app startup can briefly race Rust setup */ }
}

if (previewMode === "activation") renderActivation();
else {
  void refresh();
  window.setInterval(refresh, 1000);
}
