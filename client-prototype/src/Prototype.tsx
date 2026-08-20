import {
  BarChartIcon,
  CheckCircledIcon,
  ChevronRightIcon,
  DownloadIcon,
  GearIcon,
  GridIcon,
  LapTimerIcon,
  LockClosedIcon,
  PersonIcon,
  ReaderIcon,
  SewingPinIcon,
  Share2Icon,
  UploadIcon,
} from "@radix-ui/react-icons";
import { useEffect, useState, type ReactNode } from "react";
import { MobileScroll } from "./mobile";

const quote = '"Stay curious. Stay connected."';

function clockText(date: Date) {
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
}

function dateText(date: Date) {
  const weekdays = ["日", "一", "二", "三", "四", "五", "六"];
  return `${date.getMonth() + 1}月${date.getDate()}日 周${weekdays[date.getDay()]}`;
}

function Metric({ icon, value, unit, label }: { icon: ReactNode; value: string; unit: string; label: string }) {
  return (
    <div className="metric">
      <div className="metric-value">
        {icon}
        <strong>{value}</strong>
        <span>{unit}</span>
      </div>
      <span className="metric-label">{label}</span>
    </div>
  );
}

export default function Prototype() {
  const [now, setNow] = useState(() => new Date());
  const [connected, setConnected] = useState(true);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 30_000);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <MobileScroll className="app-screen">
      <main className="home-screen" data-testid="home-screen" aria-label="Hysteria2 首页">
        <header className="profile-header">
          <span className="avatar-shell">
            <img src="/avatar.png" alt="Sam" draggable={false} />
          </span>
          <div className="profile-copy">
            <h1>Sam&apos;s Hysteria2 Android client</h1>
            <p className="encrypted-status">
              <span className="status-dot" aria-hidden="true" />
              连接已加密
            </p>
          </div>
          <span className="settings-icon" aria-label="设置">
            <GearIcon />
          </span>
        </header>

        <section className="time-card" aria-label="时间与 Quote">
          <div className="time-line">
            <time className="clock" dateTime={now.toISOString()}>{clockText(now)}</time>
            <time className="date" dateTime={now.toISOString().slice(0, 10)}>{dateText(now)}</time>
          </div>
          <p className="quote">{quote}</p>
        </section>

        <section className={`connection-card ${connected ? "is-connected" : "is-disconnected"}`} aria-live="polite">
          <div className="connection-topline">
            <div className="card-title">
              <CheckCircledIcon aria-hidden="true" />
              <span>VPN 连接</span>
            </div>
            <button
              className="connection-toggle"
              type="button"
              data-testid="connection-toggle"
              aria-pressed={connected}
              onClick={() => setConnected((value) => !value)}
            >
              {connected ? "断开" : "连接"}
            </button>
          </div>

          <div className="connection-state">
            <strong>{connected ? "已连接" : "未连接"}</strong>
            <span className="kaomoji" aria-label="连接状态颜文字">* (•ᴗ•)</span>
          </div>

          <div className="connection-details">
            <p><SewingPinIcon aria-hidden="true" /><span>新加坡 · SG-02</span></p>
            <p><LockClosedIcon aria-hidden="true" /><span>Shadowsocks 2022</span></p>
          </div>

          <div className="metrics" aria-label="连接指标">
            <Metric icon={<LapTimerIcon aria-hidden="true" />} value={connected ? "42" : "—"} unit="ms" label="延迟" />
            <Metric icon={<DownloadIcon aria-hidden="true" />} value={connected ? "18.6" : "—"} unit="MB/s" label="下载" />
            <Metric icon={<UploadIcon aria-hidden="true" />} value={connected ? "4.2" : "—"} unit="MB/s" label="上传" />
          </div>
        </section>

        <section className="traffic-card" aria-label="本月流量">
          <div className="traffic-title"><BarChartIcon aria-hidden="true" /><span>本月流量</span></div>
          <p className="traffic-value"><strong>68.4 GB</strong><span>/&nbsp; 100 GB</span></p>
          <div className="traffic-progress" role="progressbar" aria-label="已用 68.4 GB，共 100 GB" aria-valuemin={0} aria-valuemax={100} aria-valuenow={68.4}>
            <span />
          </div>
          <div className="traffic-footer">
            <div className="signed-in" data-testid="signed-in"><PersonIcon aria-hidden="true" /><span>Signed in as sam #9178</span></div>
            <div className="subscription-link"><ReaderIcon aria-hidden="true" /><span>查看订阅</span></div>
          </div>
        </section>

        <section className="settings-card" data-testid="settings-card" aria-label="设置">
          <div className="settings-row">
            <Share2Icon aria-hidden="true" />
            <div><strong>代理模式</strong><span>规则</span></div>
            <ChevronRightIcon aria-hidden="true" />
          </div>
          <div className="settings-row">
            <GridIcon aria-hidden="true" />
            <div><strong>应用分流</strong><span>12 个应用</span></div>
            <ChevronRightIcon aria-hidden="true" />
          </div>
        </section>
      </main>
    </MobileScroll>
  );
}
