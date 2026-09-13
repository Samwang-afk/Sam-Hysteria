import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import thirdPartyNotices from "../THIRD-PARTY-NOTICES.md?raw";
import geistLicense from "./assets/Geist-OFL.txt?raw";
import manropeLicense from "./assets/Manrope-OFL.txt?raw";
import tauriMitLicense from "../node_modules/@tauri-apps/api/LICENSE_MIT?raw";
import tauriApacheLicense from "../node_modules/@tauri-apps/api/LICENSE_APACHE-2.0?raw";
import { connectionButtonDisabled } from "./update-policy";
import packageMetadata from "../package.json";
import "./styles.css";

const clientVersion = packageMetadata.version;

type Mode = "rule" | "global" | "strict";
type Status = "stopped" | "connecting" | "authenticating" | "tunneling" | "routing" | "connected" | "reconnecting" | "error";
type SettingsTab = "account" | "appearance" | "connection" | "attribution";
type NodeView = "normal" | "loading" | "error" | "empty" | "all-unavailable" | "latency-missing";
type LocalAction = "connecting" | "cancelling" | "disconnecting" | "switching" | null;

interface ClientState {
  rttMs?: number | null; nodeLoadPercent?: number | null;
  reauthRequired?: boolean; activated: boolean; account: string; usedBytes: number; quotaBytes: number; resetAt: number;
  mode: Mode; status: Status; error: string; downloadBps: number; uploadBps: number; tip: string;
  accountMode: boolean; migrationClaimed: boolean; canAutoClaim: boolean; migrationError: string;
  nodeId: string; selectedNodeId: string;
  updateRequired: boolean; updateNotice: { version: string; mandatory: boolean; notes: string } | null;
}

interface NodeEntry {
  nodeId: string; displayName: string; lineDescription: string; accentToken: string;
  usageMultiplierTenths: number; default: boolean; selectable: boolean; available: boolean;
  status: string; unavailableReason: string | null;
}

interface ModalOptions {
  title: string; body: string; primary: string; secondary: string;
  strictWarning?: boolean;
  onPrimary: () => void | Promise<void>; onSecondary?: () => void;
}

const app = document.querySelector<HTMLElement>("#app")!;
const params = new URLSearchParams(location.search);
const preview = import.meta.env.DEV && params.has("preview");
const previewMode = params.get("preview") || "main";
const isMac = /Mac/i.test(navigator.platform) || (preview && params.get("platform") === "macos");
type MacPreferences = { showDock: boolean; launchAtLogin: boolean };
let macPreferences: MacPreferences | null = preview && isMac ? { showDock: true, launchAtLogin: false } : null;
let macPreferencesBusy = false, macPreferencesError = "";
const reducedBySystem = matchMedia("(prefers-reduced-motion: reduce)");
const darkBySystem = matchMedia("(prefers-color-scheme: dark)");

const previewNodes: (NodeEntry & { demoMetrics: string })[] = [
  { nodeId: "my-prem", displayName: "Kuala Lumpur, Malaysia", lineDescription: "CN2 Carrier 跨国专线", demoMetrics: "900 Mbps / 63 ms", accentToken: "gold", usageMultiplierTenths: 43, default: true, selectable: true, available: true, status: "healthy", unavailableReason: null },
  { nodeId: "hk-prem", displayName: "Kowloon,HongKong", lineDescription: "HK Broadband", demoMetrics: "600 Mbps / 120 ms", accentToken: "blue", usageMultiplierTenths: 10, default: false, selectable: true, available: true, status: "healthy", unavailableReason: null },
  { nodeId: "jp-prem", displayName: "Osaka,Japan", lineDescription: "SoftBank 住宅向け通信回線", demoMetrics: "295 Mbps / 79 ms", accentToken: "orange", usageMultiplierTenths: 10, default: false, selectable: true, available: true, status: "healthy", unavailableReason: null },
  { nodeId: "us-prem", displayName: "Los Angeles,CA", lineDescription: "*AT&T Fallback", demoMetrics: "82 Mbps / 219 ms", accentToken: "blue", usageMultiplierTenths: 10, default: false, selectable: true, available: true, status: "healthy", unavailableReason: null },
];

function makePreviewState(): ClientState {
  const unauthenticated = ["login", "activation", "register"].includes(previewMode);
  const noNode = previewMode === "idle" || unauthenticated;
  const statusMap: Partial<Record<string, Status>> = { connecting: "connecting", auth: "authenticating", node: "tunneling", authorized: "routing", connected: "connected", reconnecting: "reconnecting", failed: "error" };
  return {
    activated: !unauthenticated, account: "sammod #6738", usedBytes: 126.4 * 1024 ** 3,
    quotaBytes: 1000 * 1024 ** 3, resetAt: 0, mode: params.get("route") === "strict" ? "strict" : "rule", status: statusMap[previewMode] || "stopped",
    error: previewMode === "failed" ? "Demo connection could not be restored." : "",
    downloadBps: 2.7 * 1024 ** 2, uploadBps: 184 * 1024, tip: "", accountMode: true,
    migrationClaimed: true, canAutoClaim: false, migrationError: "", nodeId: noNode ? "" : "my-prem",
    selectedNodeId: noNode ? "" : "my-prem", updateRequired: false, updateNotice: null,
  };
}

let state: ClientState | null = preview ? makePreviewState() : null;
let nodes: NodeEntry[] = preview ? previewNodes : [];
let reauthenticating = false;
let startupError = "";
let settingsOpen = previewMode === "settings";
let settingsTab: SettingsTab = "account";
let nodesOpen = previewMode === "nodes";
let nodeView: NodeView = "normal";
let nodesLoaded = preview;
let nodesError = "";
let localAction: LocalAction = null;
let dismissedError = false;
let operation = 0;
let modal: ModalOptions | null = null;
let lastFocus: HTMLElement | null = null;
let accountRefresh: "fresh" | "loading" | "stale" = "fresh";
let theme = localStorage.getItem("sam-theme") || "dark";
let reduceMotion = localStorage.getItem("sam-reduce-motion") === "true";
let overlayMarkup = "";
let pickerMarkup = "";
let motionRun = 0, motionStep = -1, motionTarget = -1, motionRunning = false;
let exitAnimations: Animation[] = [];
let exitMotion: Promise<void> = Promise.resolve();
type ChartMetric = "speed" | "rtt" | "load";
const chartWindowSeconds = 30;
type ChartSample = { time: number; download: number; upload: number; rtt: number | null; load: number | null };
let chartMetric: ChartMetric = "speed", chartNode = "", chartStarted = 0, chartLastSample = 0, chartScale = 1;
let chartSamples: ChartSample[] = [];
let chartTimes: number[] = [];

function drawChartSeries(id: string, series: (number | null)[], elapsed: number, right: number, animate: boolean, duration: number): void {
  const element = document.getElementById(id)!;
  const coordinates = series.map((value, index) => value === null ? null : [38 + (chartSamples[index].time - Math.max(0, elapsed - chartWindowSeconds)) / chartWindowSeconds * (right - 38), 118 - value / chartScale * 102]);
  const path = (points: (number[] | null)[]) => points.map((point, index) => point ? `${index ? "L" : "M"}${point[0].toFixed(2)} ${point[1].toFixed(2)}` : "").join(" ");
  const next = path(coordinates);
  const wasHidden = element.style.opacity === "0";
  element.style.opacity = next ? "1" : "0";
  if (!next && animate) return;
  if (element.getAttribute("d") === next && animate) return;
  const previous = (getComputedStyle(element).getPropertyValue("d").match(/-?\d+(?:\.\d+)?(?:e[+-]?\d+)?/gi) || []).map(Number);
  const oldPoints = new Map(chartTimes.map((time, index) => [time, previous.slice(index * 2, index * 2 + 2)]));
  element.getAnimations().filter(animation => !(animation instanceof CSSTransition)).forEach(animation => animation.cancel());
  element.setAttribute("d", next);
  if (!animate || !next || wasHidden || previous.length < 2) return;
  const from = path(coordinates.map((point, index) => {
    const old = oldPoints.get(chartSamples[index].time);
    return point ? old?.length === 2 ? old : previous.slice(-2) : null;
  }));
  element.animate([{ d: `path("${from}")` }, { d: `path("${next}")` }], { duration, easing: getComputedStyle(element).getPropertyValue("--chart-ease").trim() });
}

const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
const h = (value: unknown) => String(value ?? "").replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]!);
const selectedId = () => state?.selectedNodeId || state?.nodeId || "";
const selectedNode = () => nodes.find(node => node.nodeId === selectedId()) || null;
const usesCdn = () => selectedId() === "my-prem";
const bytes = (value: number) => {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let size = Math.max(0, value), unit = 0;
  while (size >= 1024 && unit < units.length - 1) { size /= 1024; unit += 1; }
  return `${size.toFixed(unit < 2 ? 0 : 1)} ${units[unit]}`;
};
const rate = (value: number) => value > 0 ? `${bytes(value)}/s` : "0 B/s";

async function call<T>(command: string, args?: Record<string, unknown>): Promise<T> {
  if (!preview) {
    if (!isTauri()) throw new Error("Open the desktop client to sign in and connect.");
    return invoke<T>(command, args);
  }
  await sleep(160);
  if (command === "get_macos_preferences") return macPreferences as T;
  if (command === "set_macos_preference") return { ...macPreferences, [String(args?.name)]: args?.enabled } as T;
  if (command === "list_nodes") return previewNodes as T;
  if (!state) state = makePreviewState();
  if (command === "login_account") state = { ...makePreviewState(), activated: true, status: "stopped", nodeId: "", selectedNodeId: "" };
  if (command === "connect") { await sleep(usesCdn() ? 4725 : 6075); return { ...state, status: "connected", error: "" } as T; }
  if (command === "disconnect") { await sleep(260); return { ...state, status: "stopped", error: "", downloadBps: 0, uploadBps: 0 } as T; }
  if (command === "select_node" && args?.nodeId) state = { ...state, nodeId: String(args.nodeId), selectedNodeId: String(args.nodeId) };
  if (command === "set_mode" && args?.mode) state = { ...state, mode: args.mode as Mode };
  if (command === "dismiss_update") state = { ...state, updateNotice: null };
  if (command === "open_update_download") return undefined as T;
  if (command === "refresh_account") state = { ...state, migrationError: "" };
  if (command === "logout") state = { ...makePreviewState(), activated: false, nodeId: "", selectedNodeId: "", status: "stopped" };
  return structuredClone(state) as T;
}

function applyTheme(): void {
  const resolved = theme === "system" ? (darkBySystem.matches ? "dark" : "light") : theme;
  document.documentElement.dataset.theme = resolved;
  const motionChanged = document.documentElement.classList.contains("reduce-motion") !== (reduceMotion || reducedBySystem.matches);
  document.documentElement.classList.toggle("reduce-motion", reduceMotion || reducedBySystem.matches);
  if (motionChanged && state?.activated) syncConnectionMotion(homePhase(), true);
}
darkBySystem.addEventListener?.("change", applyTheme);
reducedBySystem.addEventListener?.("change", applyTheme);
applyTheme();

function openModal(options: ModalOptions): void {
  lastFocus = document.activeElement as HTMLElement;
  modal = options;
  render();
  requestAnimationFrame(() => document.querySelector<HTMLButtonElement>("#modal-primary")?.focus());
}
function closeModal(): void { modal = null; render(); requestAnimationFrame(() => lastFocus?.focus()); }

function render(): void {
  if (!preview && !isTauri()) {
    app.innerHTML = `<div class="auth-shell"><main class="auth-pane"><section class="auth-card" aria-labelledby="auth-title"><h2 id="auth-title">Open the desktop client</h2><p>Real account sign-in and VPN connections require the Windows or macOS app.</p><a class="settings-link" href="https://download.samutcheck.pro/" target="_blank" rel="noopener noreferrer">Download the client ↗</a>${import.meta.env.DEV ? '<p class="auth-switch"><a class="settings-link" href="?preview=connected">View interface preview →</a></p><p class="settings-note">The preview uses simulated data and does not connect to a VPN.</p>' : ""}</section></main></div>`;
    return;
  }
  if (!state) {
    app.innerHTML = startupError
      ? `<div class="auth-shell"><main class="auth-pane"><section class="auth-card"><h2>Account could not be loaded</h2><p role="alert">${h(startupError)}</p><button id="retry-startup" class="primary" type="button">Retry</button></section></main></div>`
      : `<section class="boot"><span class="brand-mark">S/H</span><p>Starting SAM'S HY2</p></section>`;
    return;
  }
  const focusId = (document.activeElement as HTMLElement)?.id;
  if (state.activated && !reauthenticating) {
    if (!app.querySelector(".client-shell")) { app.innerHTML = renderClient(); overlayMarkup = ""; pickerMarkup = ""; }
    app.querySelector<HTMLElement>("#main-content")!.inert = settingsOpen || !!modal;
    updateHome();
    const updateSlot = document.getElementById("update-slot")!;
    const updateMarkup = renderUpdateNotice();
    if (updateSlot.innerHTML !== updateMarkup) updateSlot.innerHTML = updateMarkup;
    const overlays = app.querySelector<HTMLElement>("#overlays")!;
    const markup = (settingsOpen ? renderSettings() : "") + (modal ? renderModal() : "");
    if (overlayMarkup !== markup && !overlays.querySelector('.settings-sheet[data-closing="true"]')) {
      const sheetWasOpen = !!overlays.querySelector(".settings-sheet");
      const previousTab = overlays.querySelector<HTMLElement>('.settings-tab[aria-selected="true"]')?.dataset.tab;
      overlays.innerHTML = markup;
      overlayMarkup = markup;
      if (sheetWasOpen) overlays.querySelector<HTMLElement>(".settings-sheet")?.classList.add("was-open");
      if (sheetWasOpen && previousTab !== settingsTab && !reduceMotion && !reducedBySystem.matches) {
        overlays.querySelector(".settings-page")?.animate([{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "translateY(0)" }], { duration: 240, easing: "cubic-bezier(.22,1,.36,1)" });
      }
    }
    app.querySelector<HTMLElement>(".topbar")!.inert = settingsOpen || !!modal;
    app.querySelector<HTMLElement>(".bottom")!.inert = settingsOpen || !!modal;
    const settingsSheet = app.querySelector<HTMLElement>(".settings-sheet");
    settingsSheet?.toggleAttribute("inert", !!modal || settingsSheet.dataset.closing === "true");
  } else app.innerHTML = renderAuth() + (modal ? renderModal() : "");
  bindRenderedEvents();
  if (focusId && document.activeElement === document.body) document.getElementById(focusId)?.focus({ preventScroll: true });
}

function renderUpdateNotice(): string {
  const notice = state?.updateNotice;
  if (!notice) return "";
  return `<aside class="update-notice" role="status"><div><strong>${notice.mandatory ? "Update required" : "Update available"} · ${h(notice.version)}</strong><p>${h(notice.notes)}</p></div><div class="update-actions"><button id="update-download" class="secondary" type="button">Download</button>${notice.mandatory ? "" : '<button id="update-later" class="text-button" type="button">Later</button>'}</div></aside>`;
}

async function openUpdateDownload(): Promise<void> {
  try { await call<void>("open_update_download"); }
  catch (error) { openModal({ title: "Download could not open", body: String(error), primary: "Retry", secondary: "Close", onPrimary: () => { closeModal(); void openUpdateDownload(); }, onSecondary: closeModal }); }
}

async function dismissUpdate(): Promise<void> {
  try { state = await call<ClientState>("dismiss_update"); render(); }
  catch { /* Keep the notice if dismissal races startup. */ }
}

function renderAuth(): string {
  return `<div class="auth-shell"><main class="auth-pane"><section class="auth-card" aria-labelledby="auth-title"><h2 id="auth-title">Welcome back</h2><p>Sign in with your SAM account.</p><div id="update-slot">${renderUpdateNotice()}</div><form id="auth-form" novalidate><label class="field">Account<input id="identity" autocomplete="username" ${reauthenticating ? `value="${h(state!.account.replace(/\s*#\s*/, "#"))}" readonly` : ""} placeholder="name#0000" aria-describedby="identity-error"><small id="identity-error"></small></label><label class="field">Password<input id="password" type="password" autocomplete="current-password" placeholder="Enter your password" aria-describedby="password-error"><small id="password-error"></small></label><button class="primary wide" type="submit">Sign in</button></form><p class="auth-switch">${reauthenticating ? '<button id="cancel-reauth" class="text-button" type="button">Back to connection</button>' : '<button id="create-account" class="text-button" type="button">Create account in United Portal ↗</button>'}</p><button id="open-portal" class="text-button" type="button">Forgot password or haven't set one? United Portal ↗</button></section></main></div>`;
}

function icon(name: "chevron" | "power" | "node" | "web" | "auth" | "cdn" | "bolt" | "organization"): string {
  const paths = {
    // GitHub Octicons organization-24 (MIT).
    organization: '<g fill="currentColor" stroke="none"><path d="M6.25 12a.75.75 0 0 0 0 1.5h.5a.75.75 0 0 0 0-1.5h-.5ZM5.5 9.25a.75.75 0 0 1 .75-.75h.5a.75.75 0 0 1 0 1.5h-.5a.75.75 0 0 1-.75-.75ZM6.25 5a.75.75 0 0 0 0 1.5h.5a.75.75 0 0 0 0-1.5h-.5ZM9 12.75a.75.75 0 0 1 .75-.75h.5a.75.75 0 0 1 0 1.5h-.5a.75.75 0 0 1-.75-.75Zm.75-4.25a.75.75 0 0 0 0 1.5h.5a.75.75 0 0 0 0-1.5h-.5ZM9 5.75A.75.75 0 0 1 9.75 5h.5a.75.75 0 0 1 0 1.5h-.5A.75.75 0 0 1 9 5.75ZM13.25 12a.75.75 0 0 0 0 1.5h.5a.75.75 0 0 0 0-1.5h-.5Zm-.75-2.75a.75.75 0 0 1 .75-.75h.5a.75.75 0 0 1 0 1.5h-.5a.75.75 0 0 1-.75-.75ZM13.25 5a.75.75 0 0 0 0 1.5h.5a.75.75 0 0 0 0-1.5h-.5Z"/><path d="M2 20V3a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v17c0 .173-.022.34-.063.5H20a.5.5 0 0 0 .5-.5v-8a.5.5 0 0 0-.2-.4l-.5-.375a.75.75 0 0 1 .9-1.2l.5.375c.504.378.8.97.8 1.6v8a2 2 0 0 1-2 2h-3.562a.767.767 0 0 1-.166-.018c-.089.012-.18.018-.272.018h-3.75a.75.75 0 0 1-.75-.75V19h-3v2.25a.75.75 0 0 1-.75.75H4a2 2 0 0 1-2-2Zm2 .5h3v-2.25a.75.75 0 0 1 .75-.75h4.5a.75.75 0 0 1 .75.75v2.25h3a.5.5 0 0 0 .5-.5V3a.5.5 0 0 0-.5-.5H4a.5.5 0 0 0-.5.5v17a.5.5 0 0 0 .5.5Z"/></g>',
    chevron: '<path d="m7 10 5 5 5-5"/>',
    power: '<path d="M12 3v8m-5-6a8 8 0 1 0 10 0"/>',
    node: '<rect x="4" y="3" width="16" height="7" rx="2"/><rect x="4" y="14" width="16" height="7" rx="2"/><path d="M8 6.5h.01M8 17.5h.01m4-11h4m-4 11h4"/>',
    web: '<circle pathLength="1" cx="12" cy="12" r="9"/><ellipse pathLength="1" cx="12" cy="12" rx="4" ry="9"/><path pathLength="1" d="M3 12h18"/>',
    auth: '<path stroke-width="1.35" d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4"/>',
    bolt: '<path d="m13 2-8 12h6l-1 8 9-12h-6l1-8Z"/>',
    cdn: '<defs><linearGradient id="cdn-energy" x1="0%" y1="100%" x2="100%" y2="0%"><stop stop-color="var(--cdn-blue)"/><stop offset=".55" stop-color="var(--cdn-blue)"/><stop offset=".72" stop-color="var(--cdn-indigo)"/><stop offset=".86" stop-color="var(--cdn-violet)"/><stop offset="1" stop-color="var(--cdn-pink)"/></linearGradient><filter id="cdn-soft" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation=".55"/></filter></defs><path id="cdn-outline" pathLength="1" d="M7 19h10a4 4 0 0 0 .8-7.9A6 6 0 0 0 6 9.5 4.8 4.8 0 0 0 7 19Z"/><g class="cdn-speed"><g class="cdn-speed-trail" stroke="url(#cdn-energy)"><use href="#cdn-outline" stroke-dasharray=".55 .45" stroke-width="2.4" opacity=".22" filter="url(#cdn-soft)"/><use href="#cdn-outline" stroke-dasharray=".4 .6" opacity=".38"/><use href="#cdn-outline" stroke-dasharray=".24 .76" opacity=".65"/><use href="#cdn-outline" stroke-dasharray=".07 .93" stroke-width="1.5"/></g></g>',
  };
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name]}</svg>`;
}

function renderClient(): string {
  return `<div class="client-shell"><header class="topbar"><div class="wordmark"><span>Hysteria 2 ${isMac ? "MacOS" : "Windows"} Client Gen3</span><small>v${clientVersion}</small></div><div class="top-actions"><button id="open-settings" class="icon-button" type="button" aria-label="Open settings"><span class="settings-glyph" aria-hidden="true"></span></button></div></header><div id="update-slot"></div><main id="main-content" class="main-content">${renderHome()}</main><footer class="bottom"><button id="account-usage" type="button" aria-label="Open account usage"></button><div class="footer-actions"><button id="route-mode" type="button" aria-label="Open route mode settings"></button></div></footer></div><div id="overlays"></div>`;
}

function renderHome(): string {
  return `<section class="center-stage" aria-label="VPN connection">
    <div class="heading"><div class="heading-stack">
      <div class="node-heading"><h1><button id="select-node" type="button" aria-controls="node-picker" aria-expanded="false"><span id="selected-name"></span>${icon("chevron")}</button></h1><p id="selected-meta"></p></div>
      <div class="phase-heading" aria-hidden="true" aria-live="polite" aria-atomic="true"><h1 id="phase-title"></h1><p id="phase-subtitle"></p><button id="phase-node" class="phase-node" type="button" aria-label="Change node" aria-describedby="phase-node-name phase-cn2" aria-controls="node-picker" aria-haspopup="listbox" aria-expanded="false" hidden><span id="phase-node-name"></span><span id="phase-cn2" class="route-badge" hidden>CN2</span>${icon("chevron")}</button></div>
    </div></div>
    <div id="node-picker" class="picker" inert></div>
    <div class="connection${usesCdn() ? " cdn-demo" : ""}" inert>
      <div class="auth-pair">
        <div class="button-mover"><button id="connect" class="morph-object" type="button"><span class="button-surface"></span><span class="button-edge"></span><span class="button-label">${icon("power")}<span>Connect</span></span><svg class="button-core" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect class="laptop-screen" x="5" y="5" width="14" height="11" rx="1" stroke="none" fill="currentColor"/><path class="laptop-outline" pathLength="1" d="M4 17V5a1 1 0 0 1 1-1h14a1 1 0 0 1 1 1v12l2 2a.6.6 0 0 1-.5 1h-19a.6.6 0 0 1-.5-1l2-2h16"/></svg></button><span class="local-caption">Local</span><span class="rule-indicator" aria-hidden="true"><span>Rule Whitelist</span><i aria-hidden="true"></i></span></div>
        <span class="link link-auth"></span>
        <span class="strict-network" aria-hidden="true"><span class="strict-packet"><i style="--dx:-9px;--dy:-9px"></i><i style="--dx:-12px;--dy:0px"></i><i style="--dx:-9px;--dy:9px"></i><b></b></span></span>
        <div class="endpoint auth-endpoint">${icon("auth")}<span class="caption">Auth</span></div>
        <div class="endpoint cdn-endpoint">${icon("cdn")}<span class="caption">CDN</span></div>
      </div>
      <span class="link link-node"></span>
      <span class="link link-local"></span><span class="link link-web"></span>
      <div class="node-mover"><div class="endpoint node-endpoint">${icon("node")}<span class="caption"><b id="endpoint-city"></b><small id="endpoint-country"></small></span></div></div>
      <div class="endpoint strict-network-endpoint" aria-hidden="true">${icon("organization")}<span class="caption">Local network</span></div>
      <div class="endpoint strict-internet" aria-hidden="true">${icon("web")}<span class="caption">Internet</span></div>
      <div class="endpoint web-endpoint">${icon("web")}<span class="caption">Web</span></div>
    </div>
    <div class="session-panel"><div class="session-toolbar"><div id="chart-tabs" class="chart-tabs" role="group" aria-label="Chart metrics" hidden><button type="button" data-chart-metric="speed" aria-pressed="true">Rate</button><button type="button" data-chart-metric="rtt" aria-pressed="false">RTT</button><button type="button" data-chart-metric="load" aria-pressed="false">Load</button></div><div class="connection-controls"><button id="cancel" class="secondary" type="button" hidden>Cancel</button><button id="disconnect" class="secondary" type="button" hidden>Disconnect</button><button id="retry-connect" class="secondary" type="button" hidden>Retry</button><button id="change-node" class="ghost" type="button" hidden>Change node</button><button id="dismiss-error" class="ghost" type="button" hidden>Back</button><button id="busy-action" class="secondary" type="button" disabled hidden></button></div></div>
    <section id="connection-chart" class="connection-chart" aria-label="Connection chart" aria-hidden="true" inert>
      <div class="chart-summary"><span id="chart-values"></span></div>
      <svg class="chart-plot" viewBox="0 0 544 148" role="img" aria-labelledby="chart-title"><title id="chart-title">Transfer rates, time increasing to the right and values upward</title><g class="chart-grid"><path d="M38 66H528"/><text id="chart-max" x="30" y="18" text-anchor="end"></text><text id="chart-mid" x="30" y="69" text-anchor="end"></text><text x="30" y="121" text-anchor="end">0</text><text id="chart-unit" x="38" y="9"></text><text id="chart-start" x="38" y="140">0 s</text><text id="chart-end" x="528" y="140" text-anchor="end">${chartWindowSeconds} s</text></g><path class="chart-axis" pathLength="1" d="M38 118H528"/><path class="chart-axis" pathLength="1" d="M38 118V16"/><defs><clipPath id="chart-clip"><rect x="38" y="16" width="490" height="102"/></clipPath></defs><g clip-path="url(#chart-clip)"><g class="chart-curves"><path id="chart-primary" class="chart-primary"/><path id="chart-secondary" class="chart-secondary"/></g></g><text id="chart-empty" x="283" y="75" text-anchor="middle"></text></svg>
    </section>
    <p id="session-note" class="session-note"></p>
    </div>
  </section>`;
}

function homePhase(): string {
  if (nodesOpen) return "selecting";
  if (localAction && localAction !== "connecting") return "closing";
  if (!selectedId()) return "idle";
  if (state!.status === "stopped" || (state!.status === "error" && dismissedError)) return "ready";
  return state!.status;
}

function setConnectionMotion(stage: HTMLElement, phase: string): void {
  stage.dataset.motion = phase;
  updateConnectionText();
  const cdn = usesCdn();
  for (const [selector, visible] of [[".auth-endpoint", (cdn ? ["auth"] : ["auth", "shift", "node"]).includes(phase)], [".cdn-endpoint", cdn && ["cdn", "node", "web", "connected", "reconnecting", "error", "disconnecting"].includes(phase)], [".node-endpoint", (cdn ? ["node", "web", "connected", "reconnecting", "error", "disconnecting"] : ["node", "fade", "contract", "web", "connected", "reconnecting", "error", "disconnecting"]).includes(phase)], [".web-endpoint", ["web", "connected"].includes(phase)], [".local-caption", !["idle", "ready"].includes(phase)]] as const) {
    stage.querySelector(selector)?.setAttribute("aria-hidden", String(!visible));
  }
  updateChart();
  updateRuleIndicator();
}

function updateRuleIndicator(): void {
  const connection = app.querySelector<HTMLElement>(".connection");
  if (!connection) return;
  const visible = state?.mode === "rule" && homePhase() === "connected" && connection.dataset.motion === "connected";
  connection.dataset.rule = String(visible);
  connection.querySelector(".rule-indicator")!.setAttribute("aria-hidden", String(!visible));
}

function updateChart(): void {
  const chart = document.getElementById("connection-chart");
  if (!chart || !state) return;
  const connected = state.status === "connected" && !localAction;
  const visible = connected && !nodesOpen && app.querySelector<HTMLElement>(".connection")?.dataset.motion === "connected";
  chart.dataset.open = String(visible);
  chart.setAttribute("aria-hidden", String(!visible));
  chart.inert = !visible;
  const panel = chart.closest<HTMLElement>(".session-panel")!;
  panel.classList.toggle("has-chart", visible || (homePhase() === "closing" && panel.classList.contains("has-chart")));
  document.getElementById("chart-tabs")!.hidden = !visible;
  if (!connected) { chartNode = ""; chartSamples = []; chartTimes = []; chart.querySelectorAll(".chart-curves path").forEach(path => path.getAnimations().forEach(animation => animation.cancel())); return; }
  const now = performance.now();
  if (chartNode !== selectedId()) { chartNode = selectedId(); chartSamples = []; chartTimes = []; chartStarted = now; chartLastSample = 0; chartScale = 1; }
  const elapsed = (now - chartStarted) / 1000;
  if (!chartSamples.length || now - chartLastSample >= 750) {
    const wave = Math.sin(elapsed * .7), base = ({ "my-prem": 63, "hk-prem": 120, "jp-prem": 79, "us-prem": 219 } as Record<string, number>)[chartNode] || 63;
    chartSamples.push({ time: elapsed, download: preview ? (2.7 + wave * .8 + Math.sin(elapsed * 1.9) * .2) * 1024 ** 2 : Math.max(0, state.downloadBps), upload: preview ? (184 + Math.sin(elapsed * .9) * 65) * 1024 : Math.max(0, state.uploadBps), rtt: preview ? base + Math.round(wave * 4) : state.rttMs ?? null, load: preview ? Math.round(34 + Math.sin(elapsed * .3) * 9) : state.nodeLoadPercent ?? null });
    chartSamples = chartSamples.filter(sample => sample.time >= elapsed - chartWindowSeconds);
    chartLastSample = now;
  }
  const last = chartSamples.at(-1)!;
  if (visible) document.getElementById("phase-title")!.textContent = `Connected @ ${last.rtt ?? "—"} ms`;
  const flowRate = 1 + .35 * Math.min(1, Math.log2(1 + (last.download + last.upload) / 1024 ** 2) / Math.log2(101));
  for (const element of !reduceMotion && !reducedBySystem.matches ? app.querySelectorAll(".cdn-speed-trail, .link-node") : []) {
    for (const animation of element.getAnimations()) {
      if (animation instanceof CSSAnimation && ["cdn-stream", "cdn-transfer"].includes(animation.animationName)) animation.updatePlaybackRate(flowRate);
    }
  }
  const values = chartSamples.map(sample => chartMetric === "speed" ? sample.download / 1024 ** 2 : sample[chartMetric]);
  const uploads = chartSamples.map(sample => sample.upload / 1024 ** 2);
  const available = values.some(value => value !== null);
  const peak = Math.max(1, ...values.map(value => value ?? 0), ...(chartMetric === "speed" ? uploads : []));
  const previousScale = chartScale;
  chartScale = chartMetric === "load" ? 100 : Math.max(chartScale, chartMetric === "rtt" ? Math.ceil(peak / 25) * 25 : 2 ** Math.ceil(Math.log2(peak)));
  const metricChanged = !!chart.dataset.metric && chart.dataset.metric !== chartMetric;
  chart.dataset.metric = chartMetric;
  const text = (id: string, value: string, markup = false) => {
    const element = document.getElementById(id)!;
    element.dataset.chartValue = value;
    const apply = () => { if (markup) element.innerHTML = element.dataset.chartValue!; else element.textContent = element.dataset.chartValue!; };
    const active = element.getAnimations().find(animation => animation.id === "chart-label");
    const animateText = visible && !reduceMotion && !reducedBySystem.matches && id !== "chart-title";
    if (active && animateText && !metricChanged) return;
    const opacity = getComputedStyle(element).opacity;
    active?.cancel();
    if (!metricChanged || !animateText || (markup ? element.innerHTML : element.textContent) === value) { apply(); return; }
    const fade = element.animate([{ opacity }, { opacity: 0 }], { duration: 90, fill: "forwards" });
    fade.id = "chart-label";
    void fade.finished.then(async () => {
      apply(); fade.cancel();
      const enter = element.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 180, easing: "ease-out" });
      enter.id = "chart-label";
      await enter.finished;
      apply();
    }).catch(() => {});
  };
  const unit = chartMetric === "speed" ? "MB/s" : chartMetric === "rtt" ? "ms" : "%";
  const width = chart.clientWidth, right = width - 16;
  chart.style.setProperty("--chart-reveal-duration", `${Math.min(750, Math.max(350, 320 + (right - 38) * .45)) / .7}ms`);
  chart.querySelector("svg")!.setAttribute("viewBox", `0 0 ${width} 148`);
  chart.querySelector(".chart-axis")!.setAttribute("d", `M38 118H${right}`);
  chart.querySelector(".chart-grid path")!.setAttribute("d", `M38 66H${right}`);
  chart.querySelector("#chart-clip rect")!.setAttribute("width", String(right - 38));
  document.getElementById("chart-end")!.setAttribute("x", String(right));
  document.getElementById("chart-empty")!.setAttribute("x", String((38 + right) / 2));
  text("chart-max", String(chartScale)); text("chart-mid", String(chartScale / 2)); text("chart-unit", unit);
  text("chart-start", `${Math.floor(Math.max(0, elapsed - chartWindowSeconds))} s`);
  text("chart-end", `${Math.floor(Math.max(chartWindowSeconds, elapsed))} s`);
  text("chart-title", `${chartMetric === "speed" ? "Upload and download rates" : chartMetric === "rtt" ? "RTT" : "Load"}, time increasing to the right and values upward`);
  text("chart-empty", available ? "" : chartMetric === "rtt" ? "RTT unavailable" : "Node load unavailable");
  text("chart-values", chartMetric === "speed" ? `<span class="download">↓ ${rate(last.download)}</span><span class="upload">↑ ${rate(last.upload)}</span>` : `${chartMetric === "rtt" ? "RTT" : "Load"} ${last[chartMetric] === null ? "—" : `${last[chartMetric]} ${unit}`}`, true);
  const animate = visible && !reduceMotion && !reducedBySystem.matches && chartTimes.length > 0;
  const duration = chartScale !== previousScale ? 320 : 560;
  drawChartSeries("chart-primary", values, elapsed, right, animate, duration);
  drawChartSeries("chart-secondary", chartMetric === "speed" ? uploads : [], elapsed, right, animate, duration);
  chartTimes = chartSamples.map(sample => sample.time);
  document.querySelectorAll<HTMLButtonElement>("[data-chart-metric]").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.chartMetric === chartMetric)));
}

function animateConnectionExit(stage: HTMLElement): Promise<void> {
  stage.dataset.exiting = "true";
  if (reduceMotion || reducedBySystem.matches) return Promise.resolve();
  for (const element of stage.querySelectorAll<HTMLElement>(".auth-pair, .node-mover, .button-mover")) {
    const transform = getComputedStyle(element).transform;
    exitAnimations.push(element.animate([{ transform }, { transform }], { duration: 500, fill: "forwards" }));
  }
  for (const element of stage.querySelectorAll<HTMLElement>(".link, .endpoint, .button-core, .local-caption, .strict-network")) {
    const style = getComputedStyle(element);
    if (parseFloat(style.opacity) < .01 || style.display === "none") continue;
    const link = element.classList.contains("link");
    const delay = element.classList.contains("web-endpoint") || element.classList.contains("link-web") ? 0 : element.classList.contains("button-core") || element.classList.contains("local-caption") ? 200 : 90;
    exitAnimations.push(element.animate([{ opacity: style.opacity, ...(link ? { transform: style.transform } : {}) }, { opacity: 0, ...(link ? { transform: "scaleX(0)" } : {}) }], { duration: 300, delay, easing: "cubic-bezier(.4,0,.2,1)", fill: "forwards" }));
  }
  return Promise.allSettled(exitAnimations.map(animation => animation.finished)).then(() => {});
}

function syncConnectionMotion(phase: string, instant = false): void {
  const stage = app.querySelector<HTMLElement>(".connection");
  if (!stage || phase === "selecting") return;
  if (phase === "closing") {
    if (stage.dataset.exiting !== "true") {
      motionRun += 1; motionRunning = false;
      exitMotion = animateConnectionExit(stage);
    }
    return;
  }
  if (stage.dataset.exiting === "true") {
    delete stage.dataset.exiting;
    stage.dataset.motion = "";
    exitAnimations.forEach(animation => animation.cancel());
    exitAnimations = [];
  }
  const cdn = usesCdn();
  stage.dataset.strict = String(state?.mode === "strict");
  const topologyChanged = stage.classList.contains("cdn-demo") !== cdn;
  stage.classList.toggle("cdn-demo", cdn);
  const connectionSteps = cdn ? ["morph", "auth", "cdn", "node", "web", "connected"] : ["morph", "auth", "shift", "node", "fade", "contract", "web", "connected"];
  const connectionHolds = cdn ? [1000, 850, 800, 650, 1150, 0] : [1000, 1300, 1000, 1300, 600, 1000, 1050, 0];
  const target = ({ connecting: 0, authenticating: 1, tunneling: connectionSteps.indexOf(cdn ? "cdn" : "node"), routing: connectionSteps.indexOf(cdn ? "cdn" : "web"), connected: connectionSteps.indexOf("connected") } as Record<string, number>)[phase];
  if (target === undefined || !stage.dataset.motion || topologyChanged || instant || reduceMotion || reducedBySystem.matches) {
    motionRun += 1; motionRunning = false; motionStep = motionTarget = target ?? -1;
    setConnectionMotion(stage, target === undefined ? phase === "closing" ? "disconnecting" : phase : connectionSteps[target]);
    return;
  }
  motionTarget = target;
  if (motionRunning || motionStep >= target) return;
  const run = ++motionRun;
  motionRunning = true;
  void (async () => {
    while (run === motionRun && motionStep < motionTarget) {
      motionStep += 1;
      setConnectionMotion(stage, connectionSteps[motionStep]);
      await sleep(connectionHolds[motionStep] * .9);
    }
    if (run === motionRun) motionRunning = false;
  })();
}

function updateConnectionText(): void {
  const phase = homePhase();
  const motion = app.querySelector<HTMLElement>(".connection")?.dataset.motion;
  const animatedPhase = ({ morph: "connecting", auth: "authenticating", shift: "authenticating", cdn: "tunneling", node: "tunneling", fade: "routing", contract: "routing", web: "routing", connected: "connected" } as Record<string, string>)[motion || ""];
  const displayed = ["connecting", "authenticating", "tunneling", "routing", "connected"].includes(phase) ? animatedPhase || phase : phase;
  const titles: Record<string, string> = { connecting: "Connecting to Auth API...", authenticating: "Connecting to Auth API...", tunneling: "Starting UDP on port :443", routing: "Routing outbound traffic...", connected: `Connected @ ${chartNode === selectedId() ? chartSamples.at(-1)?.rtt ?? "—" : "—"} ms`, reconnecting: "Reconnecting...", error: "Connection failed.", closing: localAction === "cancelling" ? "Closing connection..." : localAction === "switching" ? "Switching node..." : "Disconnecting..." };
  const title = document.getElementById("phase-title")!;
  if (title.textContent !== (titles[displayed] || "")) {
    title.textContent = titles[displayed] || "";
    title.getAnimations().forEach(animation => animation.cancel());
    if (titles[displayed] && !reduceMotion && !reducedBySystem.matches) title.animate([{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "translateY(0)" }], { duration: 360, easing: "cubic-bezier(.22,.8,.2,1)" });
  }
  document.getElementById("phase-node")!.hidden = displayed !== "connected";
}

function updateHome(): void {
  const phase = homePhase(), node = selectedNode();
  const active = !["idle", "ready", "selecting"].includes(phase);
  const busy = phase === "closing";
  const pending = ["connecting", "authenticating", "tunneling", "routing"].includes(phase);
  const [city, ...country] = (node?.displayName || "").split(",").map(part => part.trim());
  const stage = app.querySelector<HTMLElement>(".center-stage")!;
  const previous = stage.dataset.phase;
  stage.dataset.phase = phase;
  stage.dataset.active = String(active);
  const text = (id: string, value: string) => {
    const element = document.getElementById(id)!;
    if (element.textContent !== value) element.textContent = value;
  };
  const show = (id: string, visible: boolean) => { document.getElementById(id)!.hidden = !visible; };
  text("selected-name", phase === "selecting" ? "Select VPN RootServer" : node ? `${city}, ${country.join(", ")}` : selectedId() ? "Select another node" : "Select VPN RootServer");
  text("selected-meta", phase === "ready" && node ? node.lineDescription.split("//", 1)[0].trim() : "");
  const trigger = document.getElementById("select-node") as HTMLButtonElement;
  trigger.disabled = active || phase === "selecting";
  trigger.setAttribute("aria-expanded", String(phase === "selecting"));
  trigger.setAttribute("aria-label", node ? `Change node: ${node.displayName}` : "Select a node");
  app.querySelector<HTMLElement>(".node-heading")!.inert = active;
  app.querySelector<HTMLElement>(".node-heading")!.setAttribute("aria-hidden", String(active));
  app.querySelector<HTMLElement>(".phase-heading")!.setAttribute("aria-hidden", String(!active));
  text("phase-subtitle", phase === "error" ? state!.error || "Retry or change node." : phase === "reconnecting" ? "Connection interrupted. Waiting for the network to recover." : "");
  show("phase-subtitle", phase !== "connected");
  text("phase-node-name", node?.displayName || "");
  show("phase-cn2", usesCdn());
  document.getElementById("phase-node")!.setAttribute("aria-describedby", usesCdn() ? "phase-node-name phase-cn2" : "phase-node-name");
  document.getElementById("phase-node")!.setAttribute("aria-expanded", String(nodesOpen));
  const picker = document.getElementById("node-picker")!;
  picker.inert = phase !== "selecting";
  if (nodesOpen) {
    const markup = renderNodes();
    if (pickerMarkup !== markup) { picker.innerHTML = markup; pickerMarkup = markup; }
  }
  app.querySelector<HTMLElement>(".connection")!.inert = !active && phase !== "ready";
  const connect = document.getElementById("connect") as HTMLButtonElement;
  connect.disabled = phase !== "ready" || !node?.selectable || !node?.available || connectionButtonDisabled(state!.status, !!localAction, state!.updateRequired);
  (document.getElementById("retry-connect") as HTMLButtonElement).disabled = state!.updateRequired;
  connect.tabIndex = active ? -1 : 0;
  connect.setAttribute("aria-hidden", String(active));
  text("endpoint-city", city);
  text("endpoint-country", country.join(", "));
  app.querySelector<HTMLElement>(".node-endpoint")!.title = node?.displayName || "";
  syncConnectionMotion(phase);
  updateConnectionText();
  updateRuleIndicator();
  show("cancel", pending);
  show("disconnect", phase === "connected" || phase === "reconnecting");
  show("retry-connect", phase === "error");
  show("change-node", phase === "error" || phase === "ready");
  show("dismiss-error", phase === "error");
  show("busy-action", busy);
  text("busy-action", localAction === "cancelling" ? "Cancelling" : "Disconnecting");
  text("session-note", phase === "ready" ? node && (!node.available || !node.selectable) ? "This node is unavailable. Select another node." : "" : phase === "error" || phase === "reconnecting" ? "Connection unconfirmed. Check your network and retry." : "");
  updateChart();
  text("account-usage", state!.quotaBytes > 0 ? `${bytes(Math.max(0, state!.quotaBytes - state!.usedBytes))} remaining` : "-/- GB");
  text("route-mode", state!.mode === "strict" ? "Strict mode" : state!.mode === "rule" ? "Rule mode" : "Global mode");
  if (previous && previous !== phase) {
    const focus = phase === "selecting" ? picker.querySelector<HTMLButtonElement>(".node-card:not(:disabled), #retry-nodes, #close-nodes") : document.getElementById(pending ? "cancel" : phase === "connected" ? previous === "selecting" ? "phase-node" : "disconnect" : phase === "ready" ? connect.disabled ? "change-node" : "connect" : phase === "error" ? "retry-connect" : "select-node");
    if (!settingsOpen && !modal) focus?.focus({ preventScroll: true });
  }
}

function sortedNodes(): NodeEntry[] {
  return nodes.map((node, index) => ({ node, index })).sort((a, b) => Number(b.node.selectable) - Number(a.node.selectable) || Number(b.node.available) - Number(a.node.available) || Number(b.node.default) - Number(a.node.default) || a.index - b.index).map(item => item.node);
}

function renderNodes(): string {
  const boltMask = encodeURIComponent(icon("bolt").replace("<svg ", '<svg xmlns="http://www.w3.org/2000/svg" '));
  let body = "";
  if (nodeView === "loading") body = `<div class="node-list"><i class="skeleton"></i><i class="skeleton"></i><i class="skeleton"></i></div>`;
  else if (nodeView === "error") body = `<div class="node-empty"><strong>Nodes could not be loaded</strong><p>${h(nodesError || "This is a fetch failure, not an empty list.")}</p><button id="retry-nodes" class="secondary" type="button">Try again</button></div>`;
  else if (nodeView === "empty") body = `<div class="node-empty"><strong>No nodes are assigned</strong><p>Your account currently has no routes.</p><button id="retry-nodes" class="secondary" type="button">Refresh</button></div>`;
  else {
    const list = sortedNodes();
    body = `<div class="node-list" role="listbox" aria-label="VPN nodes">${list.map(node => {
      const available = node.selectable && node.available;
      const reason = node.unavailableReason === "maintenance" ? "Unavailable: maintenance" : node.unavailableReason ? `Unavailable: ${node.unavailableReason}` : "Unavailable";
      const [city, ...country] = node.displayName.split(",").map(part => part.trim());
      const selected = node.nodeId === selectedId();
      const carrier = node.lineDescription;
      const multiplier = node.usageMultiplierTenths > 10 ? `${node.usageMultiplierTenths / 10}×` : "";
      const metrics = preview ? previewNodes.find(entry => entry.nodeId === node.nodeId)?.demoMetrics : undefined;
      const fast = node.nodeId === "my-prem";
      return `<button class="node-card${fast ? " fast-node" : ""}" type="button" role="option" data-node="${h(node.nodeId)}" aria-selected="${selected}" ${available ? "" : "disabled"} title="${h(`${node.displayName}. ${node.lineDescription}`)}"><span class="node-name"><span class="node-city">${h(city)}</span><span class="node-country">${h(country.join(", "))}</span></span><span class="node-description"><span class="node-carrier">${h(available ? carrier : reason)}</span><span class="node-stats">${h(metrics || "Latency unavailable")}${multiplier ? `<em>${h(multiplier)}</em>` : ""}</span></span><span class="node-metric">${fast ? `<span class="bolt-flow" aria-hidden="true" style="mask-image: url('data:image/svg+xml,${boltMask}')"></span>` : ""}${!available ? "Unavailable" : selected ? "Selected" : node.default ? "Recommended" : "Available"}</span></button>`;
    }).join("")}</div>`;
  }
  return `<div class="node-panel"><div class="node-panel-head"><span>Available routes</span><button id="refresh-nodes" class="text-button" type="button" ${nodeView === "loading" ? "disabled" : ""}>Refresh</button></div>${body}</div><div class="action-row"><button id="close-nodes" class="ghost" type="button">Close ↑</button></div>`;
}

function renderSettings(): string {
  const tabs: SettingsTab[] = ["account", "appearance", "connection", "attribution"];
  return `<button id="settings-backdrop" class="sheet-backdrop" aria-label="Close settings"></button><aside class="settings-sheet" aria-label="Settings"><header class="settings-toolbar"><h2>Settings</h2><button id="close-settings" class="icon-button" type="button" aria-label="Close settings">×</button></header><nav class="settings-nav" aria-label="Settings sections"><div class="settings-nav-links">${tabs.map(tab => `<button class="settings-tab" type="button" data-tab="${tab}" aria-selected="${settingsTab === tab}">${tab[0].toUpperCase() + tab.slice(1)}</button>`).join("")}</div><button id="settings-usage" class="settings-usage" type="button"><span>${state!.quotaBytes > 0 ? bytes(Math.max(0, state!.quotaBytes - state!.usedBytes)) : "-/- GB"}</span><small>remaining</small><small>${state!.quotaBytes > 0 ? `${bytes(state!.usedBytes)} / ${bytes(state!.quotaBytes)} used` : "No active plan"}</small></button></nav><div class="settings-content">${renderSettingsPage()}</div></aside>`;
}

function diagnosticReport(): string {
  const sample = chartNode === selectedId() ? chartSamples.at(-1) : undefined;
  return [`client=Gen3 v${clientVersion}`, `platform=${isMac ? "macOS" : "Windows"}`, `data_source=${preview ? "preview" : "runtime"}`, `node=${selectedNode()?.displayName || "None"}`, `frontend_state=${state!.status}`, `route_mode=${state!.mode}`, `latency=${sample?.rtt == null ? "unavailable" : `${sample.rtt} ms`}`, `download_bytes_per_second=${Math.max(0, state!.downloadBps)}`, `upload_bytes_per_second=${Math.max(0, state!.uploadBps)}`, `chart_window_seconds=${chartWindowSeconds}`].join("\n");
}

function renderSettingsPage(): string {
  if (settingsTab === "attribution") return `<section class="settings-page"><h3>Attribution</h3><div class="settings-group"><h4 class="about-name">Hysteria 2 ${isMac ? "MacOS" : "Windows"} Client Gen3</h4><p class="settings-note">v${clientVersion} · Samwang-afk</p><a class="settings-link" href="https://download.samutcheck.pro/" target="_blank" rel="noopener noreferrer">Downloads ↗</a></div><div class="settings-group"><p class="settings-note">Built with open-source software. Thank you to the maintainers and contributors.</p>${[
    ["sing-box", "1.13.19 · Proxy engine", "GPL-3.0-or-later", "https://github.com/SagerNet/sing-box/tree/v1.13.19", "https://github.com/SagerNet/sing-box/blob/v1.13.19/LICENSE"],
    ["sing-geosite", "SagerNet · Domain routing rules", "GPL-3.0-or-later", "https://github.com/SagerNet/sing-geosite", "https://github.com/SagerNet/sing-geosite/blob/dd64ae0ebf2ee69166c0510042b3e96c085f27df/LICENSE"],
    ["sing-geoip", "SagerNet · IP routing rules", "GPL-3.0-or-later", "https://github.com/SagerNet/sing-geoip", "https://github.com/SagerNet/sing-geoip/blob/ecd02c178af5efbac38d427a8d178f940327de1f/LICENSE"],
    ["Tauri", "Desktop application framework", "MIT OR Apache-2.0", "https://github.com/tauri-apps/tauri", "https://github.com/tauri-apps/tauri#licenses"],
    ["Geist", "The Geist Project Authors · Interface font", "SIL OFL 1.1", "https://github.com/vercel/geist-font", "https://github.com/vercel/geist-font/blob/main/OFL.txt"],
    ["Manrope", "The Manrope Project Authors · Bundled font resource", "SIL OFL 1.1", "https://github.com/google/fonts/tree/main/ofl/manrope", "https://github.com/google/fonts/blob/main/ofl/manrope/OFL.txt"]
  ].map(([name, description, license, source, licenseUrl]) => `<div class="attribution-row"><div><strong>${name}</strong><small>${description}</small><small>${license}</small></div><div class="attribution-links"><a href="${source}" target="_blank" rel="noopener noreferrer">Source ↗</a><a href="${licenseUrl}" target="_blank" rel="noopener noreferrer">License ↗</a></div></div>`).join("")}<p class="settings-note">These projects do not endorse this client.</p></div>${[["Bundled notices", thirdPartyNotices], ["Geist license", geistLicense], ["Manrope license", manropeLicense], ["Tauri MIT license", tauriMitLicense], ["Tauri Apache license", tauriApacheLicense]].map(([title, license]) => `<details class="diagnostic-details"><summary>${title}</summary><pre class="license-text">${h(license)}</pre></details>`).join("")}</section>`;
  if (settingsTab === "account") {
    const used = Math.max(0, state!.usedBytes), total = Math.max(0, state!.quotaBytes), remaining = Math.max(0, total - used);
    const percent = total > 0 ? Math.min(100, used / total * 100) : 0;
    return `<section class="settings-page"><h3>Account</h3><div class="settings-group"><div class="setting-row spread account-identity"><div><strong>${h(state!.account)}</strong><small>${state!.reauthRequired || !state!.accountMode || !state!.migrationClaimed ? "Sign-in needed" : "Signed in"}</small></div><div class="settings-actions"><button id="open-portal" class="text-button" type="button">United Portal ↗</button><button id="sign-out" class="secondary" type="button">Sign out</button></div></div></div><div class="settings-group"><div class="settings-group-heading"><h4>Usage</h4><button id="refresh-account" class="text-button" type="button" ${accountRefresh === "loading" ? "disabled" : ""}>${accountRefresh === "loading" ? "Updating" : "Refresh"}</button></div><div class="quota-summary"><span>${total > 0 ? `<strong>${bytes(used)}</strong> / ${bytes(total)}` : "-/- GB"}</span><span>${total > 0 ? `${percent.toFixed(1)}% used` : "No active plan"}</span></div><progress class="quota-progress" max="100" value="${percent}" aria-label="Data usage" aria-valuetext="${h(`${bytes(used)} used of ${bytes(total)}`)}"></progress><p class="quota-remaining">${total > 0 ? `${bytes(remaining)} remaining` : "Your first allowance starts a 30-day plan."}</p>${state!.resetAt > 0 ? `<p class="settings-note">Plan ends: ${h(new Date(state!.resetAt * 1000).toLocaleString("en-GB"))}</p>` : ""}${accountRefresh === "stale" ? '<small class="quota-status warning" role="status">Could not refresh. Showing last known usage.</small>' : ""}</div>${state!.migrationError ? `<button id="account-error" class="text-button danger" type="button">Review account error</button>` : ""}</section>`;
  }
  if (settingsTab === "appearance") return `<section class="settings-page"><h3>Appearance</h3><div class="setting-row setting-control"><strong>Theme</strong><div class="segmented" role="group" aria-label="Theme">${["system", "light", "dark"].map(option => `<button type="button" data-theme="${option}" class="${theme === option ? "active" : ""}">${option[0].toUpperCase() + option.slice(1)}</button>`).join("")}</div></div><div class="setting-row spread"><div><strong>Reduce motion</strong><small>Use instant state changes and a still connect ring.${reducedBySystem.matches ? " Also enabled by your system." : ""}</small></div><label class="toggle"><input id="reduce-motion" type="checkbox" ${reduceMotion ? "checked" : ""}><span></span><b class="sr-only">Reduce motion</b></label></div>${isMac ? renderMacPreferences() : ""}</section>`;
  if (settingsTab === "connection") return `<section class="settings-page"><h3>Connection</h3><div class="setting-row setting-control"><strong>Route mode</strong><div class="segmented" role="group" aria-label="Route mode"><button type="button" data-mode="rule" class="${state!.mode === "rule" ? "active" : ""}">Rule</button><button type="button" data-mode="global" class="${state!.mode === "global" ? "active" : ""}">Global</button><button type="button" data-mode="strict" class="${state!.mode === "strict" ? "active" : ""}">Strict</button></div></div><p class="settings-note">${state!.mode === "strict" ? "Full tunnel for IPv4, IPv6 and DNS. No mainland direct-routing whitelist. Disconnecting or quitting restores normal networking." : state!.mode === "rule" ? "Mainland China routes connect directly; other traffic uses the selected node." : "Internet traffic handled by this client uses the selected node."}</p>${state!.error ? `<p class="settings-note warning" role="status">${h(state!.error)}</p>` : ""}<details class="diagnostic-details"><summary>Diagnostic report</summary><pre id="diagnostic-report" class="log-box">${h(diagnosticReport())}</pre><div class="settings-actions"><button id="copy-diagnostics" class="text-button" type="button">Copy report</button><button id="save-diagnostics" class="text-button" type="button">Save report (.txt)</button></div></details></section>`;
  return "";
}

function renderMacPreferences(): string {
  return `${([ ["showDock", "Show in Dock", "Show the app icon in the Dock and app switcher."], ["launchAtLogin", "Launch at login", "Open the client when you sign in to macOS. Connect manually."] ] as const).map(([name, title, description]) => `<div class="setting-row spread"><div><strong>${title}</strong><small>${description}</small></div><label class="toggle"><input type="checkbox" data-mac-preference="${name}" ${macPreferences?.[name] ? "checked" : ""} ${macPreferencesBusy || !macPreferences ? "disabled" : ""}><span></span><b class="sr-only">${title}</b></label></div>`).join("")}${macPreferencesError ? `<p class="settings-note warning" role="status">${h(macPreferencesError)}</p>${!macPreferences ? '<button id="retry-mac-preferences" class="text-button" type="button">Retry</button>' : ""}` : ""}`;
}

async function loadMacPreferences(): Promise<void> {
  if (macPreferencesBusy) return;
  macPreferencesBusy = true; macPreferencesError = ""; render();
  try { macPreferences = await call<MacPreferences>("get_macos_preferences"); }
  catch (error) { macPreferencesError = String(error); }
  finally { macPreferencesBusy = false; render(); }
}

async function setMacPreference(name: keyof MacPreferences, enabled: boolean): Promise<void> {
  if (macPreferencesBusy || !macPreferences) return;
  macPreferencesBusy = true; macPreferencesError = ""; render();
  try { macPreferences = await call<MacPreferences>("set_macos_preference", { name, enabled }); }
  catch (error) { macPreferencesError = String(error); }
  finally { macPreferencesBusy = false; render(); document.querySelector<HTMLInputElement>(`[data-mac-preference="${name}"]`)?.focus(); }
}

function renderModal(): string {
  const warning = modal!.strictWarning;
  const primary = `<button id="modal-primary" class="primary" type="button">${warning ? '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10.3 4.4 2.5 18a2 2 0 0 0 1.7 3h15.6a2 2 0 0 0 1.7-3L13.7 4.4a2 2 0 0 0-3.4 0Z"/><path d="M12 9v4m0 4h.01"/></svg>' : ""}${h(modal!.primary)}</button>`;
  const secondary = `<button id="modal-secondary" class="secondary" type="button">${h(modal!.secondary)}</button>`;
  return `<div class="modal-backdrop"></div><section class="modal${warning ? " strict-warning" : ""}" role="${warning ? "alertdialog" : "dialog"}" aria-modal="true" aria-labelledby="modal-title" aria-describedby="modal-body">${warning ? '<button id="modal-close" class="icon-button" type="button" aria-label="Cancel Strict mode"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18"/></svg></button>' : ""}<h3 id="modal-title">${h(modal!.title)}</h3><p id="modal-body">${h(modal!.body)}</p><div class="modal-actions">${warning ? primary + secondary : secondary + primary}</div></section>`;
}

function bindRenderedEvents(): void {
  document.querySelector<HTMLFormElement>("#auth-form")?.addEventListener("submit", submitAuth);
  const motionToggle = document.querySelector<HTMLInputElement>("#reduce-motion");
  if (motionToggle) motionToggle.onchange = event => {
    reduceMotion = (event.currentTarget as HTMLInputElement).checked;
    localStorage.setItem("sam-reduce-motion", String(reduceMotion)); applyTheme();
  };
  document.querySelectorAll<HTMLInputElement>("[data-mac-preference]").forEach(input => {
    input.onchange = () => { void setMacPreference(input.dataset.macPreference as keyof MacPreferences, input.checked); };
  });
}

async function copySettingsText(value: string, button: HTMLButtonElement): Promise<void> {
  button = document.getElementById(button.id) as HTMLButtonElement || button;
  const label = button.textContent;
  try {
    await navigator.clipboard.writeText(value);
    button.textContent = "Copied";
    setTimeout(() => { button.textContent = label; }, 1500);
  } catch (error) {
    openModal({ title: "Could not copy", body: String(error), primary: "Retry", secondary: "Close", onPrimary: () => { closeModal(); void copySettingsText(value, button); }, onSecondary: closeModal });
  }
}

async function closeSettings(): Promise<void> {
  const sheet = app.querySelector<HTMLElement>(".settings-sheet");
  if (!sheet || sheet.dataset.closing === "true") return;
  sheet.dataset.closing = "true";
  sheet.inert = true;
  if (!reduceMotion && !reducedBySystem.matches) {
    const style = getComputedStyle(sheet);
    const animations = [sheet.animate([{ opacity: style.opacity, transform: style.transform }, { opacity: 0, transform: "translateX(100%)" }], { duration: 200, easing: "cubic-bezier(.4,0,.2,1)", fill: "forwards" })];
    const backdrop = app.querySelector(".sheet-backdrop");
    if (backdrop) animations.push(backdrop.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 200, fill: "forwards" }));
    await Promise.allSettled(animations.map(animation => animation.finished));
  }
  delete sheet.dataset.closing;
  settingsOpen = false;
  render();
  lastFocus?.focus({ preventScroll: true });
}

async function submitAuth(event: SubmitEvent): Promise<void> {
  event.preventDefault();
  const identity = document.querySelector<HTMLInputElement>("#identity")!, password = document.querySelector<HTMLInputElement>("#password")!;
  const errors = { identity: "", password: "" };
  if (!identity.value.trim()) errors.identity = "Enter an account.";
  if (!password.value) errors.password = "Enter a password.";
  document.querySelector("#identity-error")!.textContent = errors.identity; document.querySelector("#password-error")!.textContent = errors.password;
  if (Object.values(errors).some(Boolean)) return;
  const button = document.querySelector<HTMLButtonElement>("#auth-form button[type=submit]")!;
  button.disabled = true; button.textContent = "Signing in";
  try {
    state = await call<ClientState>("login_account", { identity: identity.value, password: password.value });
    reauthenticating = false; settingsOpen = false;
    nodes = []; nodesLoaded = false; nodesOpen = false; dismissedError = false; render();
  } catch (error) {
    render(); openModal({ title: "Sign in failed", body: String(error), primary: "Try again", secondary: "Close", onPrimary: closeModal, onSecondary: closeModal });
  }
}

async function openNodes(): Promise<void> { nodesOpen = true; if (!nodesLoaded) await loadNodes(); else render(); }
async function loadNodes(): Promise<void> {
  nodeView = "loading"; render();
  try { nodes = await call<NodeEntry[]>("list_nodes"); nodesLoaded = true; nodesError = ""; nodeView = nodes.length ? "normal" : "empty"; }
  catch (error) { nodesError = String(error); nodeView = "error"; }
  render();
}

function chooseNode(nodeId: string): void {
  const current = selectedId();
  if (state!.status === "connected" && nodeId === current) { nodesOpen = false; render(); return; }
  if (state!.status === "connected" && nodeId !== current) {
    const target = nodes.find(node => node.nodeId === nodeId)!;
    openModal({ title: "Switch node?", body: `The current connection will end before ${target.displayName} starts. Cancel keeps the current route.`, primary: "Switch and connect", secondary: "Keep current", onPrimary: async () => { closeModal(); await selectNode(nodeId, true); }, onSecondary: () => { nodesOpen = false; closeModal(); } });
    return;
  }
  void selectNode(nodeId, false);
}

async function selectNode(nodeId: string, switching: boolean): Promise<void> {
  if (localAction) return;
  const run = ++operation;
  let changed = false;
  if (switching) nodesOpen = false;
  localAction = switching ? "switching" : null;
  document.getElementById("node-picker")!.inert = true;
  if (switching) render();
  try {
    if (switching) {
      if (!/Mac/i.test(navigator.platform)) state = await call<ClientState>("disconnect");
      await exitMotion;
    }
    state = await call<ClientState>("select_node", { nodeId });
    changed = true;
  }
  catch (error) {
    try { state = await call<ClientState>("get_state"); } catch { /* preserve last snapshot */ }
    openModal({ title: "Node was not changed", body: String(error), primary: "Try another", secondary: "Close", onPrimary: () => { closeModal(); void openNodes(); }, onSecondary: closeModal });
  } finally {
    if (switching) await exitMotion;
    nodesOpen = false; localAction = null;
    if (changed && switching && state?.status === "connected") syncConnectionMotion("connecting");
    render();
  }
  if (changed && switching && state?.status !== "connected" && run === operation) {
    await new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    if (run === operation) await startConnection();
  }
}

async function startConnection(): Promise<void> {
  if (localAction || state?.updateRequired) return;
  if (state?.reauthRequired || !state?.accountMode || !state?.migrationClaimed) {
    openModal({ title: "Sign in again", body: "Use your account password. If you haven't set one, open United Portal. Your saved account and route will be kept.", primary: "Sign in", secondary: "Close", onPrimary: beginReauthentication, onSecondary: closeModal });
    return;
  }
  const run = ++operation; dismissedError = false; localAction = "connecting"; state = { ...state!, status: "connecting", error: "" }; render();
  await new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
  if (run !== operation) return;
  if (preview) ([["authenticating", 500], ["tunneling", 1800], ["routing", usesCdn() ? 3000 : 4100]] as const).forEach(([status, delay]) => setTimeout(() => { if (run !== operation || !state) return; state.status = status; render(); }, delay * .9));
  try { const next = await call<ClientState>("connect"); if (run !== operation) return; state = next; }
  catch (error) { if (run !== operation) return; state = { ...state!, status: "error", error: String(error) }; }
  finally { if (run === operation) { localAction = null; render(); } }
}

async function cancelConnection(): Promise<void> {
  operation += 1; localAction = "cancelling"; render();
  try { state = await call<ClientState>("disconnect"); }
  catch (error) { try { state = await call<ClientState>("get_state"); } catch { state = { ...state!, status: "error", error: String(error) }; } }
  finally { await exitMotion; localAction = null; dismissedError = state?.status === "error"; render(); }
}

function confirmStrictExit(action: () => void, label = "Disconnect"): void {
  openModal({ title: "Leave Strict mode?", body: "Continuing restores direct network access. Your traffic will no longer be protected by the full tunnel.", primary: label, secondary: "Stay protected", onPrimary: () => { closeModal(); action(); }, onSecondary: closeModal });
  requestAnimationFrame(() => document.querySelector<HTMLButtonElement>("#modal-secondary")?.focus());
}

async function disconnect(confirmed = false): Promise<void> {
  if (!confirmed && state?.mode === "strict") { confirmStrictExit(() => void disconnect(true)); return; }
  operation += 1; localAction = "disconnecting"; render();
  try { state = await call<ClientState>("disconnect"); }
  catch (error) { openModal({ title: "Could not disconnect", body: String(error), primary: "Retry", secondary: "Close", onPrimary: () => { closeModal(); void disconnect(); }, onSecondary: closeModal }); }
  finally { await exitMotion; localAction = null; render(); }
}

function beginReauthentication(): void {
  modal = null; settingsOpen = false; reauthenticating = true; render();
}

async function refreshAccount(): Promise<void> {
  accountRefresh = "loading"; render();
  try { state = await call<ClientState>("refresh_account"); accountRefresh = "fresh"; } catch { accountRefresh = "stale"; }
  render();
}
async function setMode(mode: Mode, confirmed = false): Promise<void> {
  if (mode === state!.mode) return;
  if (!confirmed && mode === "strict") {
    await closeSettings();
    nodesOpen = false;
    openModal({ strictWarning: true, title: "Enable Strict mode?", body: "Use a full tunnel for IPv4, IPv6 and DNS, without the mainland routing whitelist. Administrator approval may be required, and switching can briefly interrupt your connection. Disconnecting or quitting restores direct network access. Strict mode is not a kill switch.", primary: "Enable Strict mode", secondary: "Keep current mode", onPrimary: async () => { closeModal(); await setMode(mode, true); }, onSecondary: closeModal });
    lastFocus = document.getElementById("route-mode");
    requestAnimationFrame(() => document.querySelector<HTMLButtonElement>("#modal-secondary")?.focus());
    return;
  }
  if (!confirmed && state!.mode === "strict") { confirmStrictExit(() => void setMode(mode, true), "Change mode"); return; }
  try { state = await call<ClientState>("set_mode", { mode }); }
  catch (error) { openModal({ title: "Route mode was not changed", body: String(error), primary: "Close", secondary: "Cancel", onPrimary: closeModal, onSecondary: closeModal }); }
  render();
}
async function logout(confirmed = false): Promise<void> {
  if (!confirmed && state?.mode === "strict") { confirmStrictExit(() => void logout(true), "Sign out"); return; }
  closeModal();
  try { state = await call<ClientState>("logout"); settingsOpen = false; nodes = []; nodesLoaded = false; }
  catch (error) { openModal({ title: "Could not sign out", body: String(error), primary: "Retry", secondary: "Close", onPrimary: () => void logout(), onSecondary: closeModal }); }
  render();
}

app.addEventListener("click", event => {
  const button = (event.target as HTMLElement).closest<HTMLButtonElement>("button"); if (!button) return;
  if (button.id === "update-download") void openUpdateDownload();
  if (button.id === "update-later") void dismissUpdate();
  if (button.id === "retry-startup") void bootstrap();
  if (button.id === "cancel-reauth") { reauthenticating = false; render(); }
  if (button.id === "open-portal" || button.id === "create-account") void call("open_portal", { register: button.id === "create-account" }).catch(error => openModal({ title: "Could not open United Portal", body: String(error), primary: "Close", secondary: "Back", onPrimary: closeModal, onSecondary: closeModal }));
  if (["select-node", "change-node", "phase-node"].includes(button.id)) void openNodes();
  if (button.id === "close-nodes") { nodesOpen = false; render(); }
  if (button.id === "retry-nodes" || button.id === "refresh-nodes") void loadNodes();
  if (button.dataset.node) chooseNode(button.dataset.node);
  if (["speed", "rtt", "load"].includes(button.dataset.chartMetric || "") && chartMetric !== button.dataset.chartMetric) { chartMetric = button.dataset.chartMetric as ChartMetric; chartScale = 1; updateChart(); }
  if (button.id === "connect" || button.id === "retry-connect") void startConnection();
  if (button.id === "cancel") void cancelConnection();
  if (button.id === "disconnect") void disconnect();
  if (button.id === "dismiss-error") { dismissedError = true; render(); }
  if (button.id === "open-settings") { lastFocus = button; settingsOpen = true; render(); requestAnimationFrame(() => document.querySelector<HTMLButtonElement>("#close-settings")?.focus()); }
  if (button.id === "account-usage" || button.id === "settings-usage") { lastFocus = document.getElementById("account-usage"); settingsTab = "account"; settingsOpen = true; render(); requestAnimationFrame(() => document.querySelector<HTMLButtonElement>("#close-settings")?.focus()); }
  if (button.id === "route-mode") { lastFocus = button; settingsTab = "connection"; settingsOpen = true; render(); requestAnimationFrame(() => document.querySelector<HTMLButtonElement>("#close-settings")?.focus()); }
  if (button.id === "close-settings" || button.id === "settings-backdrop") void closeSettings();
  if (button.dataset.tab) { settingsTab = button.dataset.tab as SettingsTab; render(); }
  if (button.dataset.theme) { theme = button.dataset.theme; localStorage.setItem("sam-theme", theme); applyTheme(); render(); }
  if (button.dataset.mode) void setMode(button.dataset.mode as Mode);
  if (button.id === "retry-mac-preferences") void loadMacPreferences();
  if (button.id === "refresh-account") void refreshAccount();
  if (button.id === "copy-diagnostics") void copySettingsText(document.getElementById("diagnostic-report")!.textContent || "", button);
  if (button.id === "save-diagnostics") {
    const url = URL.createObjectURL(new Blob([document.getElementById("diagnostic-report")!.textContent || ""], { type: "text/plain;charset=utf-8" }));
    const link = document.createElement("a"); link.href = url; link.download = "hy2-diagnostics.txt";
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  if (button.id === "account-error") openModal({ title: "Account could not be refreshed", body: state!.migrationError, primary: "Retry", secondary: "Close", onPrimary: () => { closeModal(); void refreshAccount(); }, onSecondary: closeModal });
  if (button.id === "sign-out") openModal({ title: "Sign out?", body: state!.status === "connected" ? "Signing out will disconnect the active route and clear this account from the device." : "This account and its saved node will be cleared from the device.", primary: "Sign out", secondary: "Cancel", onPrimary: logout, onSecondary: closeModal });
  if (button.id === "modal-primary") void modal?.onPrimary();
  if (button.id === "modal-secondary") (modal?.onSecondary || closeModal)();
  if (button.id === "modal-close") closeModal();
});

document.addEventListener("keydown", event => {
  if (event.key === "Escape") { if (modal) closeModal(); else if (settingsOpen) void closeSettings(); else if (nodesOpen) { nodesOpen = false; render(); } else if (["connecting", "authenticating", "tunneling", "routing"].includes(homePhase())) void cancelConnection(); }
  if (nodesOpen && !modal && !settingsOpen && ["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) {
    const cards = [...document.querySelectorAll<HTMLButtonElement>(".node-card:not(:disabled)")];
    const index = cards.indexOf(document.activeElement as HTMLButtonElement);
    if (index >= 0) { event.preventDefault(); cards[event.key === "Home" ? 0 : event.key === "End" ? cards.length - 1 : (index + (event.key === "ArrowDown" ? 1 : -1) + cards.length) % cards.length]?.focus(); }
  }
  if (event.key === "Tab" && (modal || settingsOpen)) {
    const buttons = [...document.querySelectorAll<HTMLElement>(`${modal ? ".modal" : ".settings-sheet"} :is(button, input, summary, a[href]):not(:disabled)`)], first = buttons[0], last = buttons.at(-1);
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
    if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
  }
});

async function refresh(): Promise<void> {
  if (preview || reauthenticating || (localAction && localAction !== "connecting") || modal || !state) return;
  const run = operation, snapshot = state;
  try { const next = await call<ClientState>("get_state"); if (run !== operation || snapshot !== state || (localAction && (localAction !== "connecting" || !["authenticating", "tunneling", "routing"].includes(next.status)))) return; if (JSON.stringify(next) !== JSON.stringify(state)) { const sameAuthForm = !state.activated && !next.activated; state = next; if (sameAuthForm) { const slot = document.getElementById("update-slot"); if (slot) slot.innerHTML = renderUpdateNotice(); } else render(); } }
  catch { /* startup and shutdown can briefly race the Tauri state */ }
}
async function bootstrap(): Promise<void> {
  if (!preview && !isTauri()) { render(); return; }
  if (!state) {
    startupError = ""; render();
    try { state = await call<ClientState>("get_state"); }
    catch (error) { startupError = String(error); }
  }
  render(); if (state?.activated && !nodesLoaded) void loadNodes();
  if (isMac && !macPreferences && !macPreferencesError) void loadMacPreferences();
}

if (isTauri()) void listen("strict-exit-warning", () => confirmStrictExit(() => {
  void call("confirm_exit").catch(error => openModal({ title: "Could not quit", body: String(error), primary: "Close", secondary: "Stay protected", onPrimary: closeModal, onSecondary: closeModal }));
}, "Quit client"));
if (isTauri()) void listen("strict-protection-ended", () => openModal({ title: "Strict protection ended", body: "The tunnel stopped unexpectedly. Direct network access may have resumed. Reconnect before continuing sensitive activity.", primary: "Close", secondary: "Close", onPrimary: closeModal, onSecondary: closeModal }));
void bootstrap();
window.setInterval(() => { void refresh(); updateChart(); }, 800);
document.addEventListener("visibilitychange", () => document.documentElement.classList.toggle("is-hidden", document.hidden));
