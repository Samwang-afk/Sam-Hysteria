use reqwest::blocking::Client;
#[cfg(target_os = "macos")]
use security_framework::passwords::{get_generic_password, set_generic_password};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
#[cfg(target_os = "windows")]
use std::os::windows::io::AsRawHandle;
#[cfg(target_os = "windows")]
use std::{collections::VecDeque, io::Read, sync::Arc};
use std::{
    fs,
    net::TcpListener,
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::Mutex,
    thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
#[cfg(target_os = "macos")]
use std::{
    io::{Read, Write},
    os::unix::fs::OpenOptionsExt,
};
use tauri::{
    menu::MenuBuilder, tray::TrayIconBuilder, AppHandle, Emitter, Manager, RunEvent, State,
    WindowEvent,
};
#[cfg(target_os = "windows")]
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
#[cfg(target_os = "windows")]
const CORE_HASH: &str = "a4476dd768168a77e249050066bb32774addefcc37da123978623e7b2819de28";
#[cfg(target_os = "windows")]
const PLATFORM: &str = "windows";
#[cfg(target_os = "macos")]
const PLATFORM: &str = "macos";
#[cfg(target_os = "macos")]
const KEYCHAIN_SERVICE: &str = "win.niin.sam.hysteria2.session";
#[cfg(target_os = "macos")]
const KEYCHAIN_ACCOUNT: &str = "session";
#[cfg(target_os = "macos")]
const OTHER_INSTANCE_ERROR: &str = "Sam's Hysteria2 已在另一个进程中运行";
const GEOSITE_HASH: &str = "40b73b6ceb3571fed76e5811b06865ce4c9a709b7ccfa3297d22656eedf27866";
const GEOIP_HASH: &str = "0acf5dad38fba9db2dade29ce5e4edc6902220944f30628ae46ed16cb0ec5edd";
#[cfg(target_os = "windows")]
const CORE_STDERR_LIMIT: usize = 16 * 1024;

#[cfg(target_os = "windows")]
fn append_stderr_tail(tail: &mut VecDeque<u8>, bytes: &[u8]) {
    tail.extend(bytes);
    let excess = tail.len().saturating_sub(CORE_STDERR_LIMIT);
    tail.drain(..excess);
}
const FIRST_TIP: &str = "CN2 GIA 线路价格不菲，好用记得去 GitHub/Samwang-afk 支持下作者！";
const TIPS: &[&str] = &[
    "Rule 模式适合日常使用，兼顾速度与局域网访问。",
    "网络切换后连接异常时，先断开再重新连接。",
    "保持系统时间自动同步，有助于 TLS 正常验证。",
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
    #[cfg(target_os = "windows")]
    job: HANDLE,
    #[cfg(target_os = "windows")]
    stderr_tail: Arc<Mutex<VecDeque<u8>>>,
    #[cfg(target_os = "windows")]
    stderr_reader: Option<thread::JoinHandle<()>>,
    #[cfg(target_os = "macos")]
    proxy: Option<SystemProxy>,
    config: PathBuf,
}

unsafe impl Send for CoreProcess {}

impl CoreProcess {
    #[cfg(target_os = "windows")]
    fn prepare_stop(&mut self) -> Result<(), String> {
        Ok(())
    }

    #[cfg(target_os = "windows")]
    fn finish_stderr(&mut self) -> String {
        if let Some(reader) = self.stderr_reader.take() {
            let _ = reader.join();
        }
        self.stderr_tail
            .lock()
            .map(|tail| String::from_utf8_lossy(&tail.iter().copied().collect::<Vec<_>>()).into())
            .unwrap_or_default()
    }

    #[cfg(target_os = "macos")]
    fn prepare_stop(&mut self) -> Result<(), String> {
        if let Some(proxy) = self.proxy.as_ref() {
            proxy
                .restore()
                .map_err(|error| format!("无法恢复 macOS 系统代理，连接仍保持：{error}"))?;
        }
        terminate_child(&mut self.child)?;
        if let Some(proxy) = self.proxy.as_ref() {
            proxy.remove_owner()?;
        }
        self.proxy = None;
        Ok(())
    }
}

impl Drop for CoreProcess {
    fn drop(&mut self) {
        #[cfg(target_os = "macos")]
        if self.prepare_stop().is_err() {
            return;
        }
        #[cfg(target_os = "windows")]
        unsafe {
            let _ = TerminateJobObject(self.job, 0);
            let _ = CloseHandle(self.job);
        }
        #[cfg(target_os = "windows")]
        {
            let _ = self.child.wait();
            let _ = self.finish_stderr();
        }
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
        #[cfg(target_os = "macos")]
        let stale_error = cleanup_stale_proxy(&data_dir).err();
        #[cfg(target_os = "windows")]
        let stale_error: Option<String> = None;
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
        let session = load_session(&data_dir);
        let runtime_dir = data_dir.join("runtime");
        if runtime_dir.exists() && stale_error.is_none() {
            let _ = fs::remove_file(runtime_dir.join("config.json"));
        }
        let (status, error) = match stale_error {
            Some(error) => ("error".into(), error),
            None => ("stopped".into(), String::new()),
        };
        Ok(Self {
            data_dir,
            settings,
            session,
            status,
            error,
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
        store_session(&self.data_dir, session)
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

#[cfg(target_os = "windows")]
fn random_hex(bytes: usize) -> Result<String, String> {
    let mut data = vec![0u8; bytes];
    let status = unsafe { BCryptGenRandom(None, &mut data, BCRYPT_USE_SYSTEM_PREFERRED_RNG) };
    if status.0 < 0 {
        return Err("Windows random generator failed".into());
    }
    Ok(data.iter().map(|byte| format!("{byte:02x}")).collect())
}

#[cfg(target_os = "macos")]
fn random_hex(bytes: usize) -> Result<String, String> {
    let mut data = vec![0u8; bytes];
    fs::File::open("/dev/urandom")
        .and_then(|mut file| file.read_exact(&mut data))
        .map_err(|error| error.to_string())?;
    Ok(data.iter().map(|byte| format!("{byte:02x}")).collect())
}

#[cfg(target_os = "windows")]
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

#[cfg(target_os = "windows")]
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

#[cfg(target_os = "windows")]
fn load_session(data_dir: &Path) -> Option<Session> {
    fs::read(data_dir.join("session.bin"))
        .ok()
        .and_then(|bytes| unprotect(&bytes).ok())
        .and_then(|bytes| serde_json::from_slice(&bytes).ok())
}

#[cfg(target_os = "windows")]
fn store_session(data_dir: &Path, session: &Session) -> Result<(), String> {
    let encrypted = protect(&serde_json::to_vec(session).map_err(|error| error.to_string())?)?;
    fs::write(data_dir.join("session.bin"), encrypted).map_err(|error| error.to_string())
}

#[cfg(target_os = "macos")]
fn load_session(_data_dir: &Path) -> Option<Session> {
    get_generic_password(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT)
        .ok()
        .and_then(|bytes| serde_json::from_slice(&bytes).ok())
}

#[cfg(target_os = "macos")]
fn store_session(_data_dir: &Path, session: &Session) -> Result<(), String> {
    let secret = serde_json::to_vec(session).map_err(|error| error.to_string())?;
    set_generic_password(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT, &secret)
        .map_err(|error| format!("无法保存登录凭据：{error}"))
}

fn api_client() -> Result<Client, String> {
    Client::builder()
        .timeout(Duration::from_secs(10))
        .build()
        .map_err(|error| error.to_string())
}

fn activate_request(code: &str, account_name: &str, device_id: &str) -> Result<Session, String> {
    api_client()?.post(format!("{API}/v1/activate"))
        .json(&json!({"code": code, "account_name": account_name, "device_id": device_id, "platform": PLATFORM}))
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

#[cfg(target_os = "windows")]
fn verify_core(path: &Path) -> Result<(), String> {
    if sha256(path)? != CORE_HASH {
        return Err("VPN Core 损坏，请重新安装客户端".into());
    }
    Ok(())
}

#[cfg(target_os = "macos")]
fn verify_core(path: &Path) -> Result<(), String> {
    let expected = fs::read_to_string(path.with_file_name("sing-box.sha256"))
        .map_err(|_| "VPN Core 校验文件缺失，请重新安装客户端".to_string())?;
    let expected = expected
        .split_whitespace()
        .next()
        .filter(|value| value.len() == 64)
        .ok_or("VPN Core 校验文件无效，请重新安装客户端")?;
    if sha256(path)? != expected {
        return Err("VPN Core 损坏，请重新安装客户端".into());
    }
    Ok(())
}

fn verify_rules(geosite: &Path, geoip: &Path) -> Result<(), String> {
    if sha256(geosite)? != GEOSITE_HASH || sha256(geoip)? != GEOIP_HASH {
        return Err("规则集损坏，请重新安装客户端".into());
    }
    Ok(())
}

#[cfg(target_os = "windows")]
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

#[cfg(target_os = "windows")]
fn write_private_file(path: &Path, bytes: &[u8]) -> Result<(), String> {
    fs::write(path, bytes).map_err(|error| error.to_string())?;
    restrict_file(path)
}

#[cfg(target_os = "macos")]
fn write_private_file(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let name = path
        .file_name()
        .ok_or("私密文件路径缺少文件名")?
        .to_string_lossy();
    let temporary = path.with_file_name(format!(".{name}.{}.tmp", random_hex(16)?));
    let result = (|| {
        let mut file = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&temporary)
            .map_err(|error| error.to_string())?;
        file.write_all(bytes).map_err(|error| error.to_string())?;
        file.sync_all().map_err(|error| error.to_string())?;
        fs::rename(&temporary, path).map_err(|error| error.to_string())
    })();
    if result.is_err() {
        let _ = fs::remove_file(temporary);
    }
    result
}

fn make_config(
    session: &Session,
    mode: &str,
    api_port: u16,
    proxy_port: u16,
    secret: &str,
    geosite: &Path,
    geoip: &Path,
) -> Value {
    json!({
        "log": {"level": "warn", "output": ""},
        "dns": {
            "servers": [
                {"type": "tls", "tag": "cn-dns", "server": "223.5.5.5", "server_port": 853, "tls": {"enabled": true, "server_name": "dns.alidns.com"}},
                {"type": "tls", "tag": "remote-dns", "server": "1.1.1.1", "server_port": 853, "tls": {"enabled": true, "server_name": "cloudflare-dns.com"}, "detour": "proxy"}
            ],
            "rules": [
                {"clash_mode": "Global", "action": "route", "server": "remote-dns"},
                {"clash_mode": "Rule", "rule_set": "geosite-cn", "action": "route", "server": "cn-dns"}
            ],
            "final": "remote-dns", "strategy": "ipv4_only"
        },
        "inbounds": make_inbounds(proxy_port),
        "outbounds": [
            {"type": "hysteria2", "tag": "proxy", "server": NODE_IP, "server_ports": ["17729:17749"], "hop_interval": "30s", "password": session.connection.auth, "tls": {"enabled": true, "server_name": session.connection.tls.sni}},
            {"type": "direct", "tag": "direct"}
        ],
        "route": {
            "rules": [
                {"inbound": ["tun-in"], "network": ["udp"], "ip_cidr": ["172.19.0.2/32"], "port": [1900, 5351], "action": "reject", "method": "drop"},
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

#[cfg(target_os = "windows")]
fn make_inbounds(_proxy_port: u16) -> Value {
    json!([{"type": "tun", "tag": "tun-in", "interface_name": "SamHysteria", "address": ["172.19.0.1/30"], "mtu": 1400, "auto_route": true, "strict_route": true, "route_exclude_address": [format!("{NODE_IP}/32")], "stack": "system"}])
}

#[cfg(target_os = "macos")]
fn make_inbounds(proxy_port: u16) -> Value {
    json!([{"type": "mixed", "tag": "mixed-in", "listen": "127.0.0.1", "listen_port": proxy_port}])
}

#[cfg(target_os = "macos")]
#[derive(Clone, Serialize, Deserialize)]
struct ProxySetting {
    kind: String,
    enabled: bool,
    server: String,
    port: u16,
    authenticated: bool,
}

#[cfg(target_os = "macos")]
#[derive(Clone, Serialize, Deserialize)]
struct ProxyService {
    name: String,
    settings: Vec<ProxySetting>,
}

#[cfg(target_os = "macos")]
#[derive(Serialize, Deserialize)]
struct ProxyOwner {
    port: u16,
    services: Vec<ProxyService>,
    #[serde(default)]
    pid: Option<u32>,
    #[serde(default)]
    core_command: Option<String>,
    #[serde(default)]
    core_started: Option<String>,
    #[serde(default)]
    app_pid: Option<u32>,
    #[serde(default)]
    app_command: Option<String>,
    #[serde(default)]
    app_started: Option<String>,
}

#[cfg(target_os = "macos")]
struct SystemProxy {
    owner: ProxyOwner,
    owner_file: PathBuf,
}

#[cfg(target_os = "macos")]
fn proxy_commands(kind: &str) -> Option<(&'static str, &'static str, &'static str)> {
    match kind {
        "web" => Some(("-getwebproxy", "-setwebproxy", "-setwebproxystate")),
        "secure" => Some((
            "-getsecurewebproxy",
            "-setsecurewebproxy",
            "-setsecurewebproxystate",
        )),
        "socks" => Some((
            "-getsocksfirewallproxy",
            "-setsocksfirewallproxy",
            "-setsocksfirewallproxystate",
        )),
        _ => None,
    }
}

#[cfg(target_os = "macos")]
fn networksetup(args: &[&str]) -> Result<String, String> {
    let output = Command::new("/usr/sbin/networksetup")
        .args(args)
        .output()
        .map_err(|error| error.to_string())?;
    if output.status.success() {
        Ok(String::from_utf8_lossy(&output.stdout).into_owned())
    } else {
        Err(String::from_utf8_lossy(&output.stderr).trim().to_string())
    }
}

#[cfg(target_os = "macos")]
fn network_services() -> Result<Vec<String>, String> {
    Ok(networksetup(&["-listallnetworkservices"])?
        .lines()
        .skip(1)
        .map(str::trim)
        .filter(|line| !line.is_empty() && !line.starts_with('*'))
        .map(str::to_string)
        .collect())
}

#[cfg(target_os = "macos")]
fn shell_quote(value: &str) -> String {
    format!("'{}'", value.replace('\'', "'\\''"))
}

#[cfg(target_os = "macos")]
fn networksetup_shell(commands: &[Vec<String>]) -> String {
    let commands = commands
        .iter()
        .map(|args| {
            std::iter::once("/usr/sbin/networksetup".to_string())
                .chain(args.iter().cloned())
                .map(|arg| shell_quote(&arg))
                .collect::<Vec<_>>()
                .join(" ")
        })
        .map(|command| format!("{command} || status=1"))
        .collect::<Vec<_>>()
        .join("; ");
    format!("status=0; {commands}; exit \"$status\"")
}

#[cfg(target_os = "macos")]
fn networksetup_admin(commands: &[Vec<String>]) -> Result<(), String> {
    if commands.is_empty() {
        return Ok(());
    }
    let shell = networksetup_shell(commands);
    let script = format!(
        "do shell script \"{}\" with administrator privileges",
        shell.replace('\\', "\\\\").replace('"', "\\\"")
    );
    let output = Command::new("/usr/bin/osascript")
        .args(["-e", &script])
        .output()
        .map_err(|error| error.to_string())?;
    if output.status.success() {
        Ok(())
    } else {
        Err(String::from_utf8_lossy(&output.stderr).trim().to_string())
    }
}

#[cfg(target_os = "macos")]
fn proxy_field<'a>(output: &'a str, field: &str) -> Option<&'a str> {
    output
        .lines()
        .find_map(|line| line.trim().strip_prefix(field).map(str::trim))
}

#[cfg(target_os = "macos")]
fn automatic_proxy_is_enabled(pac: &str, discovery: &str) -> bool {
    matches!(proxy_field(pac, "Enabled:"), Some("Yes" | "On" | "1"))
        || matches!(
            proxy_field(discovery, "Auto Proxy Discovery:"),
            Some("Yes" | "On" | "1")
        )
}

#[cfg(target_os = "macos")]
fn check_automatic_proxy(service: &str) -> Result<(), String> {
    let pac = networksetup(&["-getautoproxyurl", service])?;
    let discovery = networksetup(&["-getproxyautodiscovery", service])?;
    if automatic_proxy_is_enabled(&pac, &discovery) {
        Err(format!(
            "“{service}”已启用自动代理配置或自动发现，请先关闭后再连接"
        ))
    } else {
        Ok(())
    }
}

#[cfg(target_os = "macos")]
fn read_proxy(service: &str, kind: &str) -> Result<ProxySetting, String> {
    let (get, _, _) = proxy_commands(kind).ok_or("无效的系统代理类型")?;
    let output = networksetup(&[get, service])?;
    Ok(ProxySetting {
        kind: kind.into(),
        enabled: matches!(proxy_field(&output, "Enabled:"), Some("Yes")),
        server: proxy_field(&output, "Server:").unwrap_or_default().into(),
        port: proxy_field(&output, "Port:")
            .and_then(|value| value.parse().ok())
            .unwrap_or(0),
        authenticated: matches!(
            proxy_field(&output, "Authenticated Proxy Enabled:"),
            Some("1" | "Yes")
        ),
    })
}

#[cfg(target_os = "macos")]
fn push_set_proxy(
    commands: &mut Vec<Vec<String>>,
    service: &str,
    kind: &str,
    server: &str,
    port: u16,
    enabled: bool,
) -> Result<(), String> {
    let (_, set, _) = proxy_commands(kind).ok_or("无效的系统代理类型")?;
    commands.push(vec![
        set.into(),
        service.into(),
        server.into(),
        port.to_string(),
    ]);
    push_proxy_state(commands, service, kind, enabled)
}

#[cfg(target_os = "macos")]
fn push_proxy_state(
    commands: &mut Vec<Vec<String>>,
    service: &str,
    kind: &str,
    enabled: bool,
) -> Result<(), String> {
    let (_, _, state) = proxy_commands(kind).ok_or("无效的系统代理类型")?;
    commands.push(vec![
        state.into(),
        service.into(),
        if enabled { "on" } else { "off" }.into(),
    ]);
    Ok(())
}

#[cfg(target_os = "macos")]
fn is_owner_endpoint(setting: &ProxySetting, port: u16) -> bool {
    setting.server == "127.0.0.1" && setting.port == port
}

#[cfg(target_os = "macos")]
fn is_enabled_local_proxy(setting: &ProxySetting) -> bool {
    setting.enabled && setting.server == "127.0.0.1"
}

#[cfg(target_os = "macos")]
fn restore_proxy(owner: &ProxyOwner) -> Result<(), String> {
    let current_services = network_services()?;
    let mut commands = Vec::new();
    let mut errors = Vec::new();
    for service in &owner.services {
        if !current_services.contains(&service.name) {
            continue;
        }
        for original in &service.settings {
            let current = match read_proxy(&service.name, &original.kind) {
                Ok(current) => current,
                Err(error) => {
                    errors.push(format!("{} {}：{error}", service.name, original.kind));
                    continue;
                }
            };
            if current.server != "127.0.0.1" || current.port != owner.port {
                continue;
            }
            let server = if original.server.is_empty() || original.port == 0 {
                "127.0.0.1"
            } else {
                &original.server
            };
            let port = if original.port == 0 {
                owner.port
            } else {
                original.port
            };
            if let Err(error) = push_set_proxy(
                &mut commands,
                &service.name,
                &original.kind,
                server,
                port,
                original.enabled,
            ) {
                errors.push(format!("{} {}：{error}", service.name, original.kind));
            }
        }
    }
    if let Err(error) = networksetup_admin(&commands) {
        errors.push(error);
    }
    let mut disable_commands = Vec::new();
    for service in &current_services {
        for kind in ["web", "secure", "socks"] {
            match read_proxy(service, kind) {
                Ok(current) if is_owner_endpoint(&current, owner.port) => {
                    if let Err(error) =
                        push_proxy_state(&mut disable_commands, service, kind, false)
                    {
                        errors.push(format!("{service} {kind}：{error}"));
                    }
                }
                Ok(_) => {}
                Err(error) => errors.push(format!("{service} {kind}：{error}")),
            }
        }
    }
    if let Err(error) = networksetup_admin(&disable_commands) {
        errors.push(error);
    }
    for service in &current_services {
        for kind in ["web", "secure", "socks"] {
            match read_proxy(service, kind) {
                Ok(current) if current.enabled && is_owner_endpoint(&current, owner.port) => {
                    errors.push(format!("{service} {kind} 仍指向遗留代理"));
                }
                Ok(_) => {}
                Err(error) => errors.push(format!("{service} {kind} 验证失败：{error}")),
            }
        }
    }
    if errors.is_empty() {
        Ok(())
    } else {
        Err(errors.join("；"))
    }
}

#[cfg(target_os = "macos")]
impl SystemProxy {
    fn prepare(port: u16, owner_file: PathBuf, pid: u32) -> Result<Self, String> {
        let services = network_services()?;
        if services.is_empty() {
            return Err("未找到可用的 macOS 网络服务".into());
        }
        let core_command = ps_field(pid, "command=")?.ok_or("无法读取 VPN Core 进程")?;
        let core_started = ps_field(pid, "lstart=")?.ok_or("无法读取 VPN Core 启动标识")?;
        let app_pid = std::process::id();
        let app_command = ps_field(app_pid, "command=")?.ok_or("无法读取当前 app 进程")?;
        let app_started = ps_field(app_pid, "lstart=")?.ok_or("无法读取当前 app 启动标识")?;
        let mut snapshots = Vec::with_capacity(services.len());
        for service in services {
            check_automatic_proxy(&service)?;
            let settings = ["web", "secure", "socks"]
                .into_iter()
                .map(|kind| read_proxy(&service, kind))
                .collect::<Result<Vec<_>, _>>()?;
            if settings
                .iter()
                .any(|setting| setting.enabled || setting.authenticated)
            {
                return Err(format!("“{service}”已启用其他系统代理，请先关闭后再连接"));
            }
            snapshots.push(ProxyService {
                name: service,
                settings,
            });
        }
        let proxy = Self {
            owner: ProxyOwner {
                port,
                services: snapshots,
                pid: Some(pid),
                core_command: Some(core_command),
                core_started: Some(core_started),
                app_pid: Some(app_pid),
                app_command: Some(app_command),
                app_started: Some(app_started),
            },
            owner_file,
        };
        write_private_file(
            &proxy.owner_file,
            &serde_json::to_vec(&proxy.owner).map_err(|error| error.to_string())?,
        )?;
        Ok(proxy)
    }

    fn enable(&self) -> Result<(), String> {
        let mut commands = Vec::new();
        for service in &self.owner.services {
            for kind in ["web", "secure", "socks"] {
                push_set_proxy(
                    &mut commands,
                    &service.name,
                    kind,
                    "127.0.0.1",
                    self.owner.port,
                    true,
                )?;
            }
        }
        networksetup_admin(&commands).map_err(|error| format!("无法设置 macOS 系统代理：{error}"))
    }

    fn restore(&self) -> Result<(), String> {
        restore_proxy(&self.owner)
    }

    fn remove_owner(&self) -> Result<(), String> {
        fs::remove_file(&self.owner_file)
            .or_else(|error| {
                (error.kind() == std::io::ErrorKind::NotFound)
                    .then_some(())
                    .ok_or(error)
            })
            .map_err(|error| error.to_string())
    }
}

#[cfg(target_os = "macos")]
fn process_identity_matches(
    command: &str,
    started: &str,
    recorded_command: &str,
    recorded_started: &str,
) -> bool {
    command == recorded_command && started == recorded_started
}

#[cfg(target_os = "macos")]
fn ps_field(pid: u32, field: &str) -> Result<Option<String>, String> {
    let output = Command::new("/bin/ps")
        .args(["-ww", "-p", &pid.to_string(), "-o", field])
        .output()
        .map_err(|error| error.to_string())?;
    let value = String::from_utf8_lossy(&output.stdout).trim().to_string();
    if output.status.code() == Some(1) || (output.status.success() && value.is_empty()) {
        return Ok(None);
    }
    if !output.status.success() {
        return Err(format!(
            "无法检查进程：{}",
            String::from_utf8_lossy(&output.stderr).trim()
        ));
    }
    Ok(Some(value))
}

#[cfg(target_os = "macos")]
fn owner_app_is_running(owner: &ProxyOwner) -> Result<bool, String> {
    let (Some(pid), Some(recorded_command), Some(recorded_started)) = (
        owner.app_pid,
        owner.app_command.as_deref(),
        owner.app_started.as_deref(),
    ) else {
        return Ok(false);
    };
    if pid == std::process::id() {
        return Ok(false);
    }
    let Some(command) = ps_field(pid, "command=")? else {
        return Ok(false);
    };
    let Some(current_started) = ps_field(pid, "lstart=")? else {
        return Ok(false);
    };
    Ok(process_identity_matches(
        &command,
        &current_started,
        recorded_command,
        recorded_started,
    ))
}

#[cfg(target_os = "macos")]
fn owned_process_running(owner: &ProxyOwner) -> Result<bool, String> {
    let (Some(pid), Some(recorded_command), Some(recorded_started)) = (
        owner.pid,
        owner.core_command.as_deref(),
        owner.core_started.as_deref(),
    ) else {
        return Ok(false);
    };
    let Some(command) = ps_field(pid, "command=")? else {
        return Ok(false);
    };
    let Some(started) = ps_field(pid, "lstart=")? else {
        return Ok(false);
    };
    Ok(process_identity_matches(
        &command,
        &started,
        recorded_command,
        recorded_started,
    ))
}

#[cfg(target_os = "macos")]
fn signal_owned_process(owner: &ProxyOwner, signal: &str) -> Result<(), String> {
    let pid = owner.pid.ok_or("代理恢复文件缺少 core PID")?;
    let output = Command::new("/bin/kill")
        .args([signal, &pid.to_string()])
        .output()
        .map_err(|error| error.to_string())?;
    if output.status.success() || !owned_process_running(owner)? {
        Ok(())
    } else {
        Err(format!(
            "无法终止遗留 core：{}",
            String::from_utf8_lossy(&output.stderr).trim()
        ))
    }
}

#[cfg(target_os = "macos")]
fn terminate_stale_core(owner: &ProxyOwner) -> Result<(), String> {
    if !owned_process_running(owner)? {
        return Ok(());
    }
    signal_owned_process(owner, "-TERM")?;
    for _ in 0..10 {
        thread::sleep(Duration::from_millis(100));
        if !owned_process_running(owner)? {
            return Ok(());
        }
    }
    signal_owned_process(owner, "-KILL")?;
    for _ in 0..10 {
        thread::sleep(Duration::from_millis(100));
        if !owned_process_running(owner)? {
            return Ok(());
        }
    }
    Err("遗留 core 未能在终止后退出".into())
}

#[cfg(target_os = "macos")]
fn terminate_child(child: &mut Child) -> Result<(), String> {
    if child
        .try_wait()
        .map_err(|error| error.to_string())?
        .is_some()
    {
        return Ok(());
    }
    child.kill().map_err(|error| error.to_string())?;
    child.wait().map_err(|error| error.to_string())?;
    Ok(())
}

#[cfg(target_os = "macos")]
fn remove_file_if_exists(path: &Path) -> Result<(), String> {
    fs::remove_file(path)
        .or_else(|error| {
            (error.kind() == std::io::ErrorKind::NotFound)
                .then_some(())
                .ok_or(error)
        })
        .map_err(|error| error.to_string())
}

#[cfg(target_os = "macos")]
fn recover_corrupt_owner(data_dir: &Path, owner_file: &Path) -> Result<(), String> {
    const HELP: &str = "系统代理恢复记录损坏，无法安全自动恢复。请先在 macOS 系统设置中手动关闭 HTTP、HTTPS 和 SOCKS 代理，然后重试连接";
    let services = network_services().map_err(|error| format!("{HELP}：{error}"))?;
    let mut errors = Vec::new();
    let mut local_proxy_enabled = false;
    for service in services {
        for kind in ["web", "secure", "socks"] {
            match read_proxy(&service, kind) {
                Ok(setting) if is_enabled_local_proxy(&setting) => local_proxy_enabled = true,
                Ok(_) => {}
                Err(error) => errors.push(format!("{service} {kind}：{error}")),
            }
        }
    }
    if local_proxy_enabled || !errors.is_empty() {
        return Err(if errors.is_empty() {
            HELP.into()
        } else {
            format!("{HELP}；{}", errors.join("；"))
        });
    }
    remove_file_if_exists(&data_dir.join("runtime/config.json"))?;
    remove_file_if_exists(owner_file)
}

#[cfg(target_os = "macos")]
fn cleanup_stale_proxy(data_dir: &Path) -> Result<(), String> {
    let owner_file = data_dir.join("runtime/system-proxy-owner.json");
    let bytes = match fs::read(&owner_file) {
        Ok(bytes) => bytes,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        Err(error) => return Err(error.to_string()),
    };
    let owner: ProxyOwner = match serde_json::from_slice(&bytes) {
        Ok(owner) => owner,
        Err(_) => return recover_corrupt_owner(data_dir, &owner_file),
    };
    if owner_app_is_running(&owner)? {
        return Err(OTHER_INSTANCE_ERROR.into());
    }
    let proxy = SystemProxy { owner, owner_file };
    proxy
        .restore()
        .map_err(|error| format!("无法恢复上次的 macOS 系统代理：{error}"))?;
    terminate_stale_core(&proxy.owner)?;
    proxy.remove_owner()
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
    let mut command = Command::new(binary);
    command
        .args(["run", "-c"])
        .arg(config)
        .creation_flags(0x08000000)
        .stdout(Stdio::null());
    #[cfg(target_os = "windows")]
    command.stderr(Stdio::piped());
    #[cfg(target_os = "macos")]
    command.stderr(Stdio::null());
    let mut child = command.spawn().map_err(|error| error.to_string())?;
    #[cfg(target_os = "windows")]
    {
        let job =
            unsafe { CreateJobObjectW(None, PCWSTR::null()).map_err(|error| error.to_string())? };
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
        let mut stderr = child.stderr.take().ok_or("无法读取 VPN Core 日志")?;
        let stderr_tail = Arc::new(Mutex::new(VecDeque::with_capacity(CORE_STDERR_LIMIT)));
        let reader_tail = stderr_tail.clone();
        let stderr_reader = thread::spawn(move || {
            let mut buffer = [0u8; 1024];
            while let Ok(count) = stderr.read(&mut buffer) {
                if count == 0 {
                    break;
                }
                let Ok(mut tail) = reader_tail.lock() else {
                    break;
                };
                append_stderr_tail(&mut tail, &buffer[..count]);
            }
        });
        Ok(CoreProcess {
            child,
            job,
            stderr_tail,
            stderr_reader: Some(stderr_reader),
            config: config.to_path_buf(),
        })
    }
    #[cfg(target_os = "macos")]
    {
        Ok(CoreProcess {
            child,
            proxy: None,
            config: config.to_path_buf(),
        })
    }
}

trait CommandFlags {
    fn creation_flags(&mut self, flags: u32) -> &mut Self;
}
#[cfg(target_os = "windows")]
impl CommandFlags for Command {
    fn creation_flags(&mut self, flags: u32) -> &mut Self {
        use std::os::windows::process::CommandExt;
        CommandExt::creation_flags(self, flags)
    }
}

#[cfg(target_os = "macos")]
impl CommandFlags for Command {
    fn creation_flags(&mut self, _flags: u32) -> &mut Self {
        self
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
    #[cfg(target_os = "macos")]
    store_session(&data_dir, &session)?;
    set_status(&app, "tunneling");
    let resources = app
        .path()
        .resource_dir()
        .map_err(|error| error.to_string())?;
    #[cfg(target_os = "windows")]
    let binary = resources.join("binaries/sing-box.exe");
    #[cfg(target_os = "macos")]
    let binary = resources.join("binaries/sing-box");
    let geosite = resources.join("rules/geosite-cn.srs");
    let geoip = resources.join("rules/geoip-cn.srs");
    verify_core(&binary)?;
    if mode == "rule" {
        verify_rules(&geosite, &geoip)?;
    }
    let listener = TcpListener::bind("127.0.0.1:0").map_err(|error| error.to_string())?;
    let api_port = listener
        .local_addr()
        .map_err(|error| error.to_string())?
        .port();
    drop(listener);
    #[cfg(target_os = "windows")]
    let proxy_port = 0;
    #[cfg(target_os = "macos")]
    let proxy_port = {
        let listener = TcpListener::bind("127.0.0.1:0").map_err(|error| error.to_string())?;
        listener
            .local_addr()
            .map_err(|error| error.to_string())?
            .port()
    };
    let api_secret = random_hex(24)?;
    let runtime_dir = data_dir.join("runtime");
    fs::create_dir_all(&runtime_dir).map_err(|error| error.to_string())?;
    let config_path = runtime_dir.join("config.json");
    let config = make_config(
        &session,
        &mode,
        api_port,
        proxy_port,
        &api_secret,
        &geosite,
        &geoip,
    );
    write_private_file(&config_path, &serde_json::to_vec(&config).unwrap())?;
    set_status(&app, "routing");
    let mut core = spawn_core(&binary, &config_path)?;
    thread::sleep(Duration::from_millis(700));
    if core
        .child
        .try_wait()
        .map_err(|error| error.to_string())?
        .is_some()
    {
        return Err("VPN Core 启动失败，请重试".into());
    }
    #[cfg(target_os = "macos")]
    {
        core.proxy = Some(SystemProxy::prepare(
            proxy_port,
            runtime_dir.join("system-proxy-owner.json"),
            core.child.id(),
        )?);
        if let Err(error) = core.proxy.as_ref().unwrap().enable() {
            return Err(match core.prepare_stop() {
                Ok(()) => error,
                Err(cleanup_error) => format!("{error}；{cleanup_error}"),
            });
        }
    }
    {
        let state = app.state::<Mutex<Runtime>>();
        let mut runtime = state.lock().map_err(|_| "state lock failed")?;
        runtime.session = Some(session);
        #[cfg(target_os = "windows")]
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
        if runtime.status == "error" {
            stop(&mut runtime)?;
        }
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
                runtime.status = "error".into();
                runtime.error = error.clone();
                match stop(&mut runtime) {
                    Ok(()) => {
                        runtime.status = "error".into();
                        runtime.error = error;
                    }
                    Err(cleanup_error) => {
                        runtime.status = "error".into();
                        runtime.error = format!("{error}；{cleanup_error}");
                    }
                }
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

fn connection_is_pending(status: &str) -> bool {
    matches!(
        status,
        "connecting" | "authenticating" | "tunneling" | "routing" | "reconnecting"
    )
}

fn stop(runtime: &mut Runtime) -> Result<(), String> {
    if runtime.core.is_none() && connection_is_pending(&runtime.status) {
        return Err("连接尚未完成，请稍候再断开".into());
    }
    #[cfg(target_os = "macos")]
    if runtime.core.is_none() {
        if let Err(error) = cleanup_stale_proxy(&runtime.data_dir) {
            runtime.status = "error".into();
            runtime.error = error.clone();
            return Err(error);
        }
    }
    if let Some(core) = runtime.core.as_mut() {
        if let Err(error) = core.prepare_stop() {
            runtime.error = error.clone();
            return Err(error);
        }
    }
    runtime.core = None;
    runtime.status = "stopped".into();
    runtime.error.clear();
    runtime.api_port = 0;
    runtime.api_secret.clear();
    runtime.traffic_download_total = 0;
    runtime.traffic_upload_total = 0;
    runtime.download_bps = 0;
    runtime.upload_bps = 0;
    Ok(())
}

fn stop_for_exit(runtime: &mut Runtime) -> bool {
    #[cfg(target_os = "macos")]
    if runtime.core.is_none() && runtime.error == OTHER_INSTANCE_ERROR {
        return true;
    }
    stop(runtime).is_ok()
}

fn refresh_traffic(runtime: &mut Runtime) {
    if runtime.status == "error" && runtime.core.is_some() {
        return;
    }
    let exit_status = runtime
        .core
        .as_mut()
        .and_then(|core| core.child.try_wait().ok())
        .flatten();
    if let Some(exit_status) = exit_status {
        let mut exit_message = format!("VPN Core 已退出（{exit_status}），请重连");
        #[cfg(target_os = "windows")]
        if let Some(core) = runtime.core.as_mut() {
            let stderr = core.finish_stderr();
            let report = format!("{exit_status}\n{stderr}");
            let _ = fs::write(runtime.data_dir.join("runtime/core-last-error.log"), report);
            if let Some(last_line) = stderr.lines().rev().find(|line| !line.trim().is_empty()) {
                exit_message = format!("VPN Core 已退出（{exit_status}）：{}", last_line.trim());
            }
        }
        if let Some(core) = runtime.core.as_mut() {
            if let Err(error) = core.prepare_stop() {
                runtime.status = "error".into();
                runtime.error = error;
                return;
            }
        }
        runtime.core = None;
        runtime.status = "error".into();
        runtime.error = exit_message;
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
    stop(&mut runtime)?;
    Ok(runtime.state())
}

fn set_mode_impl(app: &AppHandle, mode: String) -> Result<ClientState, String> {
    if mode != "rule" && mode != "global" {
        return Err("无效的代理模式".into());
    }
    let state = app.state::<Mutex<Runtime>>();
    let mut runtime = state.lock().map_err(|_| "state lock failed")?;
    if connection_is_pending(&runtime.status) {
        return Err("连接完成后再切换模式".into());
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
                if stop(&mut runtime).is_err() {
                    let _ = app.emit("runtime-updated", "error");
                }
            }
        }
        "rule" | "global" => {
            let _ = set_mode_impl(app, id.to_string());
        }
        "quit" => {
            let stopped = app
                .state::<Mutex<Runtime>>()
                .lock()
                .map(|mut runtime| stop_for_exit(&mut runtime))
                .unwrap_or(false);
            if stopped {
                app.exit(0);
            } else {
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.show();
                    let _ = window.set_focus();
                }
                let _ = app.emit("runtime-updated", "error");
            }
        }
        _ => {}
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
                let _ = window.set_focus();
            }
        }))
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
        .build(tauri::generate_context!())
        .expect("error while building Tauri application");
    app.run(|app, event| {
        if let RunEvent::ExitRequested { api, .. } = event {
            let stopped = app
                .state::<Mutex<Runtime>>()
                .lock()
                .map(|mut runtime| stop_for_exit(&mut runtime))
                .unwrap_or(false);
            if !stopped {
                api.prevent_exit();
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.show();
                    let _ = window.set_focus();
                }
                let _ = app.emit("runtime-updated", "error");
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(target_os = "windows")]
    #[test]
    fn dpapi_round_trip() {
        let secret = b"credential-never-plain-at-rest";
        assert_eq!(unprotect(&protect(secret).unwrap()).unwrap(), secret);
    }

    #[cfg(target_os = "windows")]
    #[test]
    fn core_stderr_tail_is_bounded() {
        let mut tail = VecDeque::new();
        append_stderr_tail(&mut tail, &vec![b'a'; CORE_STDERR_LIMIT]);
        append_stderr_tail(&mut tail, b"last-error");
        assert_eq!(tail.len(), CORE_STDERR_LIMIT);
        assert!(tail
            .iter()
            .copied()
            .collect::<Vec<_>>()
            .ends_with(b"last-error"));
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
            19091,
            "api-secret",
            Path::new("geosite-cn.srs"),
            Path::new("geoip-cn.srs"),
        );
        let text = serde_json::to_string(&config).unwrap();
        #[cfg(target_os = "windows")]
        {
            assert!(text.contains("strict_route"));
            assert_eq!(
                config["route"]["rules"][0],
                json!({"inbound": ["tun-in"], "network": ["udp"], "ip_cidr": ["172.19.0.2/32"], "port": [1900, 5351], "action": "reject", "method": "drop"})
            );
            assert_eq!(
                config["inbounds"][0]["route_exclude_address"],
                json!([format!("{NODE_IP}/32")])
            );
        }
        #[cfg(target_os = "macos")]
        assert!(text.contains("mixed-in") && text.contains("19091"));
        assert!(text.contains("clash_mode") && text.contains("geosite-cn"));
        assert!(config["dns"]["servers"][0].get("detour").is_none());
        assert_eq!(config["dns"]["servers"][1]["detour"], "proxy");
        assert_eq!(config["experimental"]["clash_api"]["default_mode"], "Rule");
        assert_eq!(
            make_config(
                &session,
                "global",
                19090,
                19091,
                "api-secret",
                Path::new("a"),
                Path::new("b")
            )["experimental"]["clash_api"]["default_mode"],
            "Global"
        );
    }

    #[test]
    fn pending_connection_states_are_guarded() {
        for status in [
            "connecting",
            "authenticating",
            "tunneling",
            "routing",
            "reconnecting",
        ] {
            assert!(connection_is_pending(status));
        }
        for status in ["stopped", "connected", "error"] {
            assert!(!connection_is_pending(status));
        }
    }

    #[test]
    fn bundled_core_accepts_both_modes() {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("resources");
        #[cfg(target_os = "windows")]
        let binary = root.join("binaries/sing-box.exe");
        #[cfg(target_os = "macos")]
        let binary = root.join("binaries/sing-box");
        let geosite = root.join("rules/geosite-cn.srs");
        let geoip = root.join("rules/geoip-cn.srs");
        verify_core(&binary).unwrap();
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
        #[cfg(target_os = "windows")]
        let proxy_port = 0;
        #[cfg(target_os = "macos")]
        let proxy_port = 19091;
        for mode in ["rule", "global"] {
            let path = std::env::temp_dir().join(format!("sam-hysteria2-{mode}-check.json"));
            fs::write(
                &path,
                serde_json::to_vec(&make_config(
                    &session,
                    mode,
                    19090,
                    proxy_port,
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

    #[cfg(target_os = "macos")]
    #[test]
    fn parses_networksetup_proxy_fields() {
        let output =
            "Enabled: Yes\nServer: 127.0.0.1\nPort: 19091\nAuthenticated Proxy Enabled: 0\n";
        assert_eq!(proxy_field(output, "Enabled:"), Some("Yes"));
        assert_eq!(proxy_field(output, "Server:"), Some("127.0.0.1"));
        assert_eq!(proxy_field(output, "Port:"), Some("19091"));
        assert_eq!(shell_quote("Sam's Ethernet"), "'Sam'\\''s Ethernet'");
        let setting = ProxySetting {
            kind: "web".into(),
            enabled: true,
            server: "127.0.0.1".into(),
            port: 19091,
            authenticated: false,
        };
        assert!(is_owner_endpoint(&setting, 19091));
        assert!(!is_owner_endpoint(&setting, 19092));
        assert!(is_enabled_local_proxy(&setting));
        let mut disabled = setting.clone();
        disabled.enabled = false;
        assert!(!is_enabled_local_proxy(&disabled));
        disabled.enabled = true;
        disabled.server = "localhost".into();
        assert!(!is_enabled_local_proxy(&disabled));
        assert!(automatic_proxy_is_enabled(
            "URL: http://proxy/pac\nEnabled: Yes\n",
            "Auto Proxy Discovery: Off\n"
        ));
        assert!(automatic_proxy_is_enabled(
            "URL: (null)\nEnabled: No\n",
            "Auto Proxy Discovery: On\n"
        ));
        assert!(!automatic_proxy_is_enabled(
            "URL: (null)\nEnabled: No\n",
            "Auto Proxy Discovery: Off\n"
        ));
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn admin_script_runs_every_networksetup_command() {
        let commands = vec![
            vec!["-setwebproxy".into(), "Sam's Ethernet".into()],
            vec!["-setwebproxystate".into(), "Sam's Ethernet".into()],
        ];
        let script = networksetup_shell(&commands);
        assert_eq!(script.matches("|| status=1").count(), 2);
        assert!(!script.contains("&&"));
        assert!(script.contains("'Sam'\\''s Ethernet'"));
        assert!(script.ends_with("exit \"$status\""));
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn stale_process_identity_requires_exact_command_and_start() {
        let command = "/Applications/Sam Hysteria.app/Contents/MacOS/sam --flag";
        let started = "Sat Aug 22 03:00:00 2026";
        assert!(process_identity_matches(command, started, command, started));
        assert!(!process_identity_matches(
            command,
            started,
            "/Applications/Sam Hysteria.app/Contents/MacOS/sam --other",
            started
        ));
        assert!(!process_identity_matches(
            command,
            started,
            command,
            "Sat Aug 22 04:00:00 2026"
        ));

        let legacy: ProxyOwner = serde_json::from_str(r#"{"port":19091,"services":[]}"#).unwrap();
        assert!(
            legacy.pid.is_none()
                && legacy.core_command.is_none()
                && legacy.core_started.is_none()
                && legacy.app_pid.is_none()
                && legacy.app_command.is_none()
                && legacy.app_started.is_none()
        );
    }
}
