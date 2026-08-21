use reqwest::blocking::Client;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs,
    net::TcpListener,
    os::windows::io::AsRawHandle,
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::Mutex,
    thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use tauri::{
    menu::MenuBuilder, tray::TrayIconBuilder, AppHandle, Emitter, Manager, State, WindowEvent,
};
use windows::{
    core::PCWSTR,
    Win32::{
        Foundation::{CloseHandle, LocalFree, HANDLE, HLOCAL},
        Security::Cryptography::{
            BCryptGenRandom, CryptProtectData, CryptUnprotectData, BCRYPT_USE_SYSTEM_PREFERRED_RNG,
            CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB,
        },
        System::JobObjects::{
            AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
            SetInformationJobObject, TerminateJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
        },
    },
};

const API: &str = "https://hy2.localhost.gs.cn:17748";
const NODE_IP: &str = "168.93.198.4";
const CORE_HASH: &str = "a4476dd768168a77e249050066bb32774addefcc37da123978623e7b2819de28";
const GEOSITE_HASH: &str = "40b73b6ceb3571fed76e5811b06865ce4c9a709b7ccfa3297d22656eedf27866";
const GEOIP_HASH: &str = "0acf5dad38fba9db2dade29ce5e4edc6902220944f30628ae46ed16cb0ec5edd";
const FIRST_TIP: &str = "CN2 GIA 线路价格不菲，好用记得去 GitHub/Samwang-afk 支持下作者！";
const TIPS: &[&str] = &[
    "Rule 模式适合日常使用，兼顾速度与局域网访问。",
    "网络切换后连接异常时，先断开再重新连接。",
    "保持 Windows 系统时间自动同步，有助于 TLS 正常验证。",
    "Global 模式仍保留局域网直连，不会隔离打印机和 NAS。",
];

#[derive(Clone, Serialize, Deserialize)]
struct Account {
    display_name: String,
}

#[derive(Clone, Serialize, Deserialize)]
struct Subscription {
    used_bytes: u64,
    quota_bytes: u64,
    period_start: String,
    period_end: String,
}

#[derive(Clone, Serialize, Deserialize)]
struct Tls {
    sni: String,
}

#[derive(Clone, Serialize, Deserialize)]
struct Connection {
    server: String,
    auth: String,
    tls: Tls,
}

#[derive(Clone, Serialize, Deserialize)]
struct Session {
    account: Account,
    subscription: Subscription,
    connection: Connection,
}

#[derive(Deserialize)]
struct Profile {
    account: Account,
    subscription: Subscription,
}

#[derive(Clone, Serialize, Deserialize)]
struct Settings {
    device_id: String,
    mode: String,
    tip_seen: bool,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct ClientState {
    activated: bool,
    account: String,
    used_bytes: u64,
    quota_bytes: u64,
    reset_at: u64,
    mode: String,
    status: String,
    error: String,
    download_bps: u64,
    upload_bps: u64,
    tip: String,
}

struct CoreProcess {
    child: Child,
    job: HANDLE,
    config: PathBuf,
}

unsafe impl Send for CoreProcess {}

impl Drop for CoreProcess {
    fn drop(&mut self) {
        unsafe {
            let _ = TerminateJobObject(self.job, 0);
            let _ = CloseHandle(self.job);
        }
        let _ = self.child.wait();
        let _ = fs::remove_file(&self.config);
    }
}

struct Runtime {
    data_dir: PathBuf,
    settings: Settings,
    session: Option<Session>,
    status: String,
    error: String,
    tip: String,
    core: Option<CoreProcess>,
    api_port: u16,
    api_secret: String,
    traffic_download_total: u64,
    traffic_upload_total: u64,
    download_bps: u64,
    upload_bps: u64,
    last_traffic: Instant,
}

impl Runtime {
    fn load(data_dir: PathBuf) -> Result<Self, String> {
        fs::create_dir_all(&data_dir).map_err(|error| error.to_string())?;
        let settings_path = data_dir.join("settings.json");
        let mut settings: Settings = fs::read(&settings_path)
            .ok()
            .and_then(|bytes| serde_json::from_slice(&bytes).ok())
            .unwrap_or(Settings {
                device_id: random_hex(16)?,
                mode: "rule".into(),
                tip_seen: false,
            });
        let tip = if settings.tip_seen {
            let index = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap_or_default()
                .as_secs() as usize
                % TIPS.len();
            TIPS[index].to_string()
        } else {
            settings.tip_seen = true;
            FIRST_TIP.to_string()
        };
        fs::write(&settings_path, serde_json::to_vec(&settings).unwrap())
            .map_err(|error| error.to_string())?;
        let session = fs::read(data_dir.join("session.bin"))
            .ok()
            .and_then(|bytes| unprotect(&bytes).ok())
            .and_then(|bytes| serde_json::from_slice(&bytes).ok());
        let runtime_dir = data_dir.join("runtime");
        if runtime_dir.exists() {
            let _ = fs::remove_file(runtime_dir.join("config.json"));
        }
        Ok(Self {
            data_dir,
            settings,
            session,
            status: "stopped".into(),
            error: String::new(),
            tip,
            core: None,
            api_port: 0,
            api_secret: String::new(),
            traffic_download_total: 0,
            traffic_upload_total: 0,
            download_bps: 0,
            upload_bps: 0,
            last_traffic: Instant::now(),
        })
    }

    fn save_settings(&self) -> Result<(), String> {
        fs::write(
            self.data_dir.join("settings.json"),
            serde_json::to_vec(&self.settings).unwrap(),
        )
        .map_err(|error| error.to_string())
    }

    fn save_session(&self) -> Result<(), String> {
        let session = self.session.as_ref().ok_or("missing session")?;
        let encrypted = protect(&serde_json::to_vec(session).map_err(|error| error.to_string())?)?;
        fs::write(self.data_dir.join("session.bin"), encrypted).map_err(|error| error.to_string())
    }

    fn state(&self) -> ClientState {
        let (account, used, quota) = self
            .session
            .as_ref()
            .map(|session| {
                (
                    session.account.display_name.clone(),
                    session.subscription.used_bytes,
                    session.subscription.quota_bytes,
                )
            })
            .unwrap_or_default();
        ClientState {
            activated: self.session.is_some(),
            account,
            used_bytes: used,
            quota_bytes: quota,
            reset_at: 0,
            mode: self.settings.mode.clone(),
            status: self.status.clone(),
            error: self.error.clone(),
            download_bps: if self.status == "connected" {
                self.download_bps
            } else {
                0
            },
            upload_bps: if self.status == "connected" {
                self.upload_bps
            } else {
                0
            },
            tip: self.tip.clone(),
        }
    }
}

fn random_hex(bytes: usize) -> Result<String, String> {
    let mut data = vec![0u8; bytes];
    let status = unsafe { BCryptGenRandom(None, &mut data, BCRYPT_USE_SYSTEM_PREFERRED_RNG) };
    if status.0 < 0 {
        return Err("Windows random generator failed".into());
    }
    Ok(data.iter().map(|byte| format!("{byte:02x}")).collect())
}

fn protect(data: &[u8]) -> Result<Vec<u8>, String> {
    let input = CRYPT_INTEGER_BLOB {
        cbData: data.len() as u32,
        pbData: data.as_ptr() as *mut u8,
    };
    let mut output = CRYPT_INTEGER_BLOB::default();
    unsafe {
        CryptProtectData(
            &input,
            PCWSTR::null(),
            None,
            None,
            None,
            CRYPTPROTECT_UI_FORBIDDEN,
            &mut output,
        )
        .map_err(|error| error.to_string())?;
        let result = std::slice::from_raw_parts(output.pbData, output.cbData as usize).to_vec();
        let _ = LocalFree(Some(HLOCAL(output.pbData.cast())));
        Ok(result)
    }
}

fn unprotect(data: &[u8]) -> Result<Vec<u8>, String> {
    let input = CRYPT_INTEGER_BLOB {
        cbData: data.len() as u32,
        pbData: data.as_ptr() as *mut u8,
    };
    let mut output = CRYPT_INTEGER_BLOB::default();
    unsafe {
        CryptUnprotectData(
            &input,
            None,
            None,
            None,
            None,
            CRYPTPROTECT_UI_FORBIDDEN,
            &mut output,
        )
        .map_err(|error| error.to_string())?;
        let result = std::slice::from_raw_parts(output.pbData, output.cbData as usize).to_vec();
        let _ = LocalFree(Some(HLOCAL(output.pbData.cast())));
        Ok(result)
    }
}

fn api_client() -> Result<Client, String> {
    Client::builder()
        .timeout(Duration::from_secs(10))
        .build()
        .map_err(|error| error.to_string())
}

fn activate_request(code: &str, account_name: &str, device_id: &str) -> Result<Session, String> {
    api_client()?.post(format!("{API}/v1/activate"))
        .json(&json!({"code": code, "account_name": account_name, "device_id": device_id, "platform": "windows"}))
        .send().and_then(|response| response.error_for_status()).map_err(|_| "激活失败".to_string())?
        .json().map_err(|_| "激活失败".to_string())
}

fn profile_request(auth: &str) -> Result<Profile, String> {
    api_client()?
        .get(format!("{API}/v1/profile"))
        .bearer_auth(auth)
        .send()
        .and_then(|response| response.error_for_status())
        .map_err(|_| "账号资料刷新失败".to_string())?
        .json()
        .map_err(|error| error.to_string())
}

fn sha256(path: &Path) -> Result<String, String> {
    let bytes = fs::read(path).map_err(|error| error.to_string())?;
    Ok(format!("{:x}", Sha256::digest(bytes)))
}

fn verify_rules(geosite: &Path, geoip: &Path) -> Result<(), String> {
    if sha256(geosite)? != GEOSITE_HASH || sha256(geoip)? != GEOIP_HASH {
        return Err("规则集损坏，请重新安装客户端".into());
    }
    Ok(())
}

fn restrict_file(path: &Path) -> Result<(), String> {
    let user = std::env::var("USERNAME").map_err(|_| "missing Windows user")?;
    let domain = std::env::var("USERDOMAIN").unwrap_or_default();
    let principal = if domain.is_empty() {
        user
    } else {
        format!("{domain}\\{user}")
    };
    let status = Command::new("icacls.exe")
        .arg(path)
        .args([
            "/inheritance:r",
            "/grant:r",
            &format!("{principal}:(R,W)"),
            "*S-1-5-32-544:(F)",
            "*S-1-5-18:(F)",
        ])
        .creation_flags(0x08000000)
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .map_err(|error| error.to_string())?;
    if status.success() {
        Ok(())
    } else {
        Err("无法保护临时配置".into())
    }
}

fn make_config(
    session: &Session,
    mode: &str,
    api_port: u16,
    secret: &str,
    geosite: &Path,
    geoip: &Path,
) -> Value {
    json!({
        "log": {"level": "warn", "output": ""},
        "dns": {
            "servers": [
                {"type": "tls", "tag": "cn-dns", "server": "223.5.5.5", "server_port": 853, "tls": {"enabled": true, "server_name": "dns.alidns.com"}, "detour": "direct"},
                {"type": "tls", "tag": "remote-dns", "server": "1.1.1.1", "server_port": 853, "tls": {"enabled": true, "server_name": "cloudflare-dns.com"}, "detour": "proxy"}
            ],
            "rules": [
                {"clash_mode": "Global", "action": "route", "server": "remote-dns"},
                {"clash_mode": "Rule", "rule_set": "geosite-cn", "action": "route", "server": "cn-dns"}
            ],
            "final": "remote-dns", "strategy": "ipv4_only"
        },
        "inbounds": [{"type": "tun", "tag": "tun-in", "interface_name": "SamHysteria", "address": ["172.19.0.1/30"], "mtu": 1400, "auto_route": true, "strict_route": true, "stack": "system"}],
        "outbounds": [
            {"type": "hysteria2", "tag": "proxy", "server": NODE_IP, "server_ports": ["17729:17749"], "hop_interval": "30s", "password": session.connection.auth, "tls": {"enabled": true, "server_name": session.connection.tls.sni}},
            {"type": "direct", "tag": "direct"}
        ],
        "route": {
            "rules": [
                {"action": "sniff"},
                {"protocol": "dns", "action": "hijack-dns"},
                {"ip_is_private": true, "action": "route", "outbound": "direct"},
                {"clash_mode": "Global", "action": "route", "outbound": "proxy"},
                {"clash_mode": "Rule", "rule_set": ["geosite-cn", "geoip-cn"], "action": "route", "outbound": "direct"}
            ],
            "rule_set": [
                {"type": "local", "tag": "geosite-cn", "format": "binary", "path": geosite},
                {"type": "local", "tag": "geoip-cn", "format": "binary", "path": geoip}
            ],
            "final": "proxy", "auto_detect_interface": true, "default_domain_resolver": "remote-dns"
        },
        "experimental": {"clash_api": {"external_controller": format!("127.0.0.1:{api_port}"), "secret": secret, "default_mode": if mode == "global" {"Global"} else {"Rule"}}}
    })
}

fn spawn_core(binary: &Path, config: &Path) -> Result<CoreProcess, String> {
    let checked = Command::new(binary)
        .args(["check", "-c"])
        .arg(config)
        .creation_flags(0x08000000)
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .output()
        .map_err(|error| error.to_string())?;
    if !checked.status.success() {
        return Err(String::from_utf8_lossy(&checked.stderr).trim().to_string());
    }
    let child = Command::new(binary)
        .args(["run", "-c"])
        .arg(config)
        .creation_flags(0x08000000)
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|error| error.to_string())?;
    let job = unsafe { CreateJobObjectW(None, PCWSTR::null()).map_err(|error| error.to_string())? };
    let mut info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    unsafe {
        SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            &info as *const _ as _,
            std::mem::size_of_val(&info) as u32,
        )
        .and_then(|_| AssignProcessToJobObject(job, HANDLE(child.as_raw_handle())))
        .map_err(|error| {
            let _ = CloseHandle(job);
            error.to_string()
        })?;
    }
    Ok(CoreProcess {
        child,
        job,
        config: config.to_path_buf(),
    })
}

trait CommandFlags {
    fn creation_flags(&mut self, flags: u32) -> &mut Self;
}
impl CommandFlags for Command {
    fn creation_flags(&mut self, flags: u32) -> &mut Self {
        use std::os::windows::process::CommandExt;
        CommandExt::creation_flags(self, flags)
    }
}

fn set_status(app: &AppHandle, status: &str) {
    if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
        runtime.status = status.into();
        runtime.error.clear();
    }
    let _ = app.emit("runtime-updated", status);
}

fn connect_worker(app: AppHandle) -> Result<(), String> {
    set_status(&app, "authenticating");
    let (mut session, mode, data_dir) = {
        let runtime = app.state::<Mutex<Runtime>>();
        let runtime = runtime.lock().map_err(|_| "state lock failed")?;
        (
            runtime.session.clone().ok_or("请先激活")?,
            runtime.settings.mode.clone(),
            runtime.data_dir.clone(),
        )
    };
    if session.subscription.used_bytes >= session.subscription.quota_bytes {
        return Err("本月流量已用完".into());
    }
    if let Ok(profile) = profile_request(&session.connection.auth) {
        session.account = profile.account;
        session.subscription = profile.subscription;
    }
    set_status(&app, "tunneling");
    let resources = app
        .path()
        .resource_dir()
        .map_err(|error| error.to_string())?;
    let binary = resources.join("binaries/sing-box.exe");
    let geosite = resources.join("rules/geosite-cn.srs");
    let geoip = resources.join("rules/geoip-cn.srs");
    if sha256(&binary)? != CORE_HASH {
        return Err("VPN Core 损坏，请重新安装客户端".into());
    }
    if mode == "rule" {
        verify_rules(&geosite, &geoip)?;
    }
    let listener = TcpListener::bind("127.0.0.1:0").map_err(|error| error.to_string())?;
    let api_port = listener
        .local_addr()
        .map_err(|error| error.to_string())?
        .port();
    drop(listener);
    let api_secret = random_hex(24)?;
    let runtime_dir = data_dir.join("runtime");
    fs::create_dir_all(&runtime_dir).map_err(|error| error.to_string())?;
    let config_path = runtime_dir.join("config.json");
    let config = make_config(&session, &mode, api_port, &api_secret, &geosite, &geoip);
    fs::write(&config_path, serde_json::to_vec(&config).unwrap())
        .map_err(|error| error.to_string())?;
    restrict_file(&config_path)?;
    set_status(&app, "routing");
    let core = spawn_core(&binary, &config_path)?;
    thread::sleep(Duration::from_millis(700));
    {
        let state = app.state::<Mutex<Runtime>>();
        let mut runtime = state.lock().map_err(|_| "state lock failed")?;
        runtime.session = Some(session);
        runtime.save_session()?;
        runtime.api_port = api_port;
        runtime.api_secret = api_secret;
        runtime.core = Some(core);
        runtime.traffic_download_total = 0;
        runtime.traffic_upload_total = 0;
        runtime.download_bps = 0;
        runtime.upload_bps = 0;
        runtime.last_traffic = Instant::now();
        runtime.status = "connected".into();
    }
    let _ = app.emit("runtime-updated", "connected");
    Ok(())
}

fn start_connect(app: AppHandle) -> Result<ClientState, String> {
    {
        let state = app.state::<Mutex<Runtime>>();
        let mut runtime = state.lock().map_err(|_| "state lock failed")?;
        if runtime.core.is_some() || !matches!(runtime.status.as_str(), "stopped" | "error") {
            return Ok(runtime.state());
        }
        runtime.status = "connecting".into();
        runtime.error.clear();
    }
    let worker_app = app.clone();
    thread::spawn(move || {
        if let Err(error) = connect_worker(worker_app.clone()) {
            if let Ok(mut runtime) = worker_app.state::<Mutex<Runtime>>().lock() {
                runtime.core = None;
                runtime.status = "error".into();
                runtime.error = error;
            }
            let _ = worker_app.emit("runtime-updated", "error");
        }
    });
    Ok(app
        .state::<Mutex<Runtime>>()
        .lock()
        .map_err(|_| "state lock failed")?
        .state())
}

fn stop(runtime: &mut Runtime) {
    runtime.core = None;
    runtime.status = "stopped".into();
    runtime.error.clear();
    runtime.api_port = 0;
    runtime.api_secret.clear();
    runtime.traffic_download_total = 0;
    runtime.traffic_upload_total = 0;
    runtime.download_bps = 0;
    runtime.upload_bps = 0;
}

fn refresh_traffic(runtime: &mut Runtime) {
    let exited = runtime
        .core
        .as_mut()
        .and_then(|core| core.child.try_wait().ok())
        .flatten()
        .is_some();
    if exited {
        runtime.core = None;
        runtime.status = "error".into();
        runtime.error = "VPN Core 已退出，请重连".into();
        return;
    }
    if runtime.status != "connected" || runtime.api_port == 0 {
        return;
    }
    let url = format!("http://127.0.0.1:{}/connections", runtime.api_port);
    let response = Client::builder()
        .timeout(Duration::from_millis(450))
        .build()
        .ok()
        .and_then(|client| client.get(url).bearer_auth(&runtime.api_secret).send().ok())
        .and_then(|response| response.json::<Value>().ok());
    if let Some(response) = response {
        let download = response
            .get("downloadTotal")
            .and_then(Value::as_u64)
            .unwrap_or(runtime.traffic_download_total);
        let upload = response
            .get("uploadTotal")
            .and_then(Value::as_u64)
            .unwrap_or(runtime.traffic_upload_total);
        let elapsed = runtime.last_traffic.elapsed().as_secs_f64().max(0.25);
        runtime.download_bps =
            ((download.saturating_sub(runtime.traffic_download_total)) as f64 / elapsed) as u64;
        runtime.upload_bps =
            ((upload.saturating_sub(runtime.traffic_upload_total)) as f64 / elapsed) as u64;
        runtime.traffic_download_total = download;
        runtime.traffic_upload_total = upload;
        runtime.last_traffic = Instant::now();
    }
}

#[tauri::command]
fn get_state(state: State<'_, Mutex<Runtime>>) -> Result<ClientState, String> {
    let mut runtime = state.lock().map_err(|_| "state lock failed")?;
    refresh_traffic(&mut runtime);
    Ok(runtime.state())
}

#[tauri::command]
fn activate(
    code: String,
    account_name: String,
    state: State<'_, Mutex<Runtime>>,
) -> Result<ClientState, String> {
    let mut runtime = state.lock().map_err(|_| "state lock failed")?;
    let session = activate_request(
        code.trim(),
        account_name.trim(),
        &runtime.settings.device_id,
    )?;
    runtime.session = Some(session);
    runtime.save_session()?;
    Ok(runtime.state())
}

#[tauri::command]
fn connect(app: AppHandle) -> Result<ClientState, String> {
    start_connect(app)
}

#[tauri::command]
fn disconnect(state: State<'_, Mutex<Runtime>>) -> Result<ClientState, String> {
    let mut runtime = state.lock().map_err(|_| "state lock failed")?;
    stop(&mut runtime);
    Ok(runtime.state())
}

fn set_mode_impl(app: &AppHandle, mode: String) -> Result<ClientState, String> {
    if mode != "rule" && mode != "global" {
        return Err("无效的代理模式".into());
    }
    if mode == "rule" {
        let resources = app
            .path()
            .resource_dir()
            .map_err(|error| error.to_string())?;
        verify_rules(
            &resources.join("rules/geosite-cn.srs"),
            &resources.join("rules/geoip-cn.srs"),
        )?;
    }
    let state = app.state::<Mutex<Runtime>>();
    let mut runtime = state.lock().map_err(|_| "state lock failed")?;
    if runtime.status == "connected" {
        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .build()
            .map_err(|error| error.to_string())?;
        client
            .patch(format!("http://127.0.0.1:{}/configs", runtime.api_port))
            .bearer_auth(&runtime.api_secret)
            .json(&json!({"mode": if mode == "global" {"Global"} else {"Rule"}}))
            .send()
            .and_then(|response| response.error_for_status())
            .map_err(|_| "模式切换失败".to_string())?;
    }
    runtime.settings.mode = mode;
    runtime.save_settings()?;
    Ok(runtime.state())
}

#[tauri::command]
fn set_mode(mode: String, app: AppHandle) -> Result<ClientState, String> {
    set_mode_impl(&app, mode)
}

fn tray_action(app: &AppHandle, id: &str) {
    match id {
        "show" => {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
                let _ = window.set_focus();
            }
        }
        "connect" => {
            let _ = start_connect(app.clone());
        }
        "disconnect" => {
            if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
                stop(&mut runtime);
            }
        }
        "rule" | "global" => {
            let _ = set_mode_impl(app, id.to_string());
        }
        "quit" => {
            if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
                stop(&mut runtime);
            }
            app.exit(0);
        }
        _ => {}
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .setup(|app| {
            let data_dir = app.path().app_data_dir()?;
            app.manage(Mutex::new(
                Runtime::load(data_dir).map_err(std::io::Error::other)?,
            ));
            let menu = MenuBuilder::new(app)
                .text("show", "显示主窗口")
                .separator()
                .text("connect", "连接")
                .text("disconnect", "断开")
                .separator()
                .text("rule", "Rule 模式")
                .text("global", "Global 模式")
                .separator()
                .text("quit", "退出")
                .build()?;
            TrayIconBuilder::new()
                .icon(app.default_window_icon().unwrap().clone())
                .tooltip("Sam's Hysteria2")
                .menu(&menu)
                .on_menu_event(|app, event| tray_action(app, event.id().as_ref()))
                .build(app)?;
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .invoke_handler(tauri::generate_handler![
            get_state, activate, connect, disconnect, set_mode
        ])
        .run(tauri::generate_context!())
        .expect("error while running Tauri application");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dpapi_round_trip() {
        let secret = b"credential-never-plain-at-rest";
        assert_eq!(unprotect(&protect(secret).unwrap()).unwrap(), secret);
    }

    #[test]
    fn config_has_distinct_rule_and_global_paths() {
        let session = Session {
            account: Account {
                display_name: "sam #0001".into(),
            },
            subscription: Subscription {
                used_bytes: 0,
                quota_bytes: 200 * 1024 * 1024 * 1024,
                period_start: String::new(),
                period_end: String::new(),
            },
            connection: Connection {
                server: String::new(),
                auth: "secret".into(),
                tls: Tls {
                    sni: "hy2.localhost.gs.cn".into(),
                },
            },
        };
        let config = make_config(
            &session,
            "rule",
            19090,
            "api-secret",
            Path::new("geosite-cn.srs"),
            Path::new("geoip-cn.srs"),
        );
        let text = serde_json::to_string(&config).unwrap();
        assert!(
            text.contains("strict_route")
                && text.contains("clash_mode")
                && text.contains("geosite-cn")
        );
        assert_eq!(config["experimental"]["clash_api"]["default_mode"], "Rule");
        assert_eq!(
            make_config(
                &session,
                "global",
                19090,
                "api-secret",
                Path::new("a"),
                Path::new("b")
            )["experimental"]["clash_api"]["default_mode"],
            "Global"
        );
    }

    #[test]
    fn bundled_core_accepts_both_modes() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("resources");
        let binary = root.join("binaries/sing-box.exe");
        let geosite = root.join("rules/geosite-cn.srs");
        let geoip = root.join("rules/geoip-cn.srs");
        verify_rules(&geosite, &geoip).unwrap();
        let session = Session {
            account: Account {
                display_name: "check #0001".into(),
            },
            subscription: Subscription {
                used_bytes: 0,
                quota_bytes: 1,
                period_start: String::new(),
                period_end: String::new(),
            },
            connection: Connection {
                server: String::new(),
                auth: "config-check-only".into(),
                tls: Tls {
                    sni: "hy2.localhost.gs.cn".into(),
                },
            },
        };
        for mode in ["rule", "global"] {
            let path = std::env::temp_dir().join(format!("sam-hysteria2-{mode}-check.json"));
            fs::write(
                &path,
                serde_json::to_vec(&make_config(
                    &session,
                    mode,
                    19090,
                    "api-secret",
                    &geosite,
                    &geoip,
                ))
                .unwrap(),
            )
            .unwrap();
            let output = Command::new(&binary)
                .args(["check", "-c"])
                .arg(&path)
                .output()
                .unwrap();
            let _ = fs::remove_file(path);
            assert!(
                output.status.success(),
                "{}",
                String::from_utf8_lossy(&output.stderr)
            );
        }
    }
}
