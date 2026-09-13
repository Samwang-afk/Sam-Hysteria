use reqwest::blocking::Client;
use reqwest::redirect::Policy;
#[cfg(target_os = "macos")]
mod mac_tunnel;
#[cfg(target_os = "macos")]
mod proxy_helper;
mod strict;
#[cfg(target_os = "macos")]
use security_framework::passwords::{
    delete_generic_password, get_generic_password, set_generic_password,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
#[cfg(target_os = "windows")]
use std::os::windows::{ffi::OsStrExt, io::AsRawHandle};
use std::{
    collections::BTreeMap,
    fs,
    net::{IpAddr, TcpListener, ToSocketAddrs},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::Mutex,
    thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
#[cfg(target_os = "windows")]
use std::{
    collections::VecDeque,
    io::{Read, Write},
    sync::Arc,
};
#[cfg(target_os = "macos")]
use std::{
    io::{Read, Write},
    os::unix::fs::OpenOptionsExt,
};
use tauri::{AppHandle, Emitter, Manager, RunEvent, WindowEvent};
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

const ACCOUNT_API: &str = "https://samutcheck.pro";
const RELEASE_MANIFEST_URL: &str = "https://download.samutcheck.pro/release.json";
const DOWNLOAD_HOST: &str = "download.samutcheck.pro";
const ACCOUNT_AUTH_ERROR: &str =
    "账号登录已失效，请重新登录；未设置密码请前往 United Portal。账号资料已保留";
const CLIENT_UPDATE_MESSAGE: &str =
    "当前客户端版本过低，必须更新后才能继续。请打开 https://download.samutcheck.pro/ 下载最新版。";
const PROFILE_REFRESH_INTERVAL: Duration = Duration::from_secs(60);
const UPDATE_CHECK_INTERVAL: Duration = Duration::from_secs(24 * 60 * 60);
const UPDATE_CHECK_MARKER: &str = "last-update-check";
const UPDATE_REQUIRED_MARKER: &str = "client-update-required";
const UPDATE_NOTICE_MARKER: &str = "mandatory-update.json";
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

#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
struct Account {
    display_name: String,
}

#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
struct Subscription {
    used_bytes: u64,
    quota_bytes: u64,
    #[serde(default)]
    period_end_ts: u64,
    period_start: String,
    period_end: String,
}

#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
struct Tls {
    sni: String,
}

#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
struct Connection {
    server: String,
    auth: String,
    tls: Tls,
    #[serde(default)]
    node_id: String,
    #[serde(default)]
    config_version: u64,
}

#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
struct Session {
    account: Account,
    subscription: Subscription,
    connection: Connection,
    #[serde(default)]
    account_session: Option<AccountSession>,
    #[serde(default)]
    migration: Migration,
    #[serde(default)]
    access: Access,
}

#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
struct AccountSession {
    token: String,
    expires_at: String,
}

#[derive(Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
struct Migration {
    claimed: bool,
    can_auto_claim: bool,
}

#[derive(Clone, PartialEq, Eq, Serialize, Deserialize)]
struct Access {
    allowed: bool,
    #[serde(default)]
    reason: Option<String>,
}

impl Default for Access {
    fn default() -> Self {
        Self {
            allowed: true,
            reason: None,
        }
    }
}

#[derive(Clone, Deserialize)]
struct RemoteConnection {
    server: String,
    tls: Tls,
    node_id: String,
    config_version: u64,
}

#[derive(Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
struct KnownNodeConfig {
    config_version: u64,
    server: String,
    sni: String,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(rename_all(serialize = "camelCase", deserialize = "snake_case"))]
struct NodeEntry {
    node_id: String,
    display_name: String,
    line_description: String,
    accent_token: String,
    usage_multiplier_tenths: u16,
    #[serde(rename = "default")]
    is_default: bool,
    selectable: bool,
    available: bool,
    status: String,
    unavailable_reason: Option<String>,
    #[serde(default)]
    cpu_percent: Option<u8>,
    #[serde(default)]
    cpu_sampled_at: Option<u64>,
}

#[derive(Deserialize)]
struct NodeDirectoryPayload {
    nodes: Vec<NodeEntry>,
}

#[derive(Deserialize)]
struct NodeConfigPayload {
    connection: RemoteConnection,
}

#[derive(Deserialize)]
struct V2Payload {
    account: Account,
    subscription: Subscription,
    connection: RemoteConnection,
    #[serde(default)]
    session: Option<AccountSession>,
    #[serde(default)]
    migration: Option<Migration>,
    access: Access,
}

#[derive(Debug, PartialEq, Eq)]
enum AccountApiError {
    UpdateRequired,
    Other(String),
}

impl From<String> for AccountApiError {
    fn from(message: String) -> Self {
        Self::Other(message)
    }
}

#[derive(Clone, Serialize, Deserialize)]
struct Settings {
    device_id: String,
    mode: String,
    tip_seen: bool,
    #[serde(default)]
    selected_node_id: String,
    #[serde(default)]
    known_node_configs: BTreeMap<String, KnownNodeConfig>,
    #[serde(default = "default_show_dock")]
    show_dock: bool,
}

fn default_show_dock() -> bool {
    true
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct MacPreferences {
    show_dock: bool,
    launch_at_login: bool,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
enum MacPreference {
    ShowDock,
    LaunchAtLogin,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct ClientState {
    rtt_ms: Option<u32>,
    node_load_percent: Option<u8>,
    activated: bool,
    reauth_required: bool,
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
    account_mode: bool,
    migration_claimed: bool,
    can_auto_claim: bool,
    migration_error: String,
    node_id: String,
    selected_node_id: String,
    update_required: bool,
    update_notice: Option<UpdateNotice>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct UpdateNotice {
    version: String,
    mandatory: bool,
    notes: String,
    url: String,
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct StoredUpdateNotice {
    client_version: String,
    notice: UpdateNotice,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct ReleaseManifest {
    schema_version: u8,
    published_at: String,
    platforms: ReleasePlatforms,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ReleasePlatforms {
    #[serde(rename = "windows-x64")]
    windows_x64: ReleasePlatform,
    #[serde(rename = "macos-universal")]
    macos_universal: ReleasePlatform,
    #[serde(rename = "android-arm64")]
    android_arm64: AndroidReleasePlatform,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct ReleasePlatform {
    version: String,
    minimum_supported: String,
    mandatory: bool,
    url: String,
    sha256: String,
    notes: String,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct AndroidReleasePlatform {
    version: String,
    version_code: u64,
    minimum_supported: String,
    #[serde(rename = "mandatory")]
    _mandatory: bool,
    url: String,
    sha256: String,
    notes: String,
}

struct LifecycleGate(Mutex<()>);

struct ProfileRefreshGate(Mutex<()>);

struct ExitApproval(std::sync::atomic::AtomicBool);

fn strict_exit_warning(app: &AppHandle) -> bool {
    app.state::<Mutex<Runtime>>()
        .lock()
        .map(|r| {
            r.settings.mode == "strict" && (r.core.is_some() || connection_is_pending(&r.status))
        })
        .unwrap_or(true)
}

fn request_strict_exit(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.set_focus();
    }
    let _ = app.emit("strict-exit-warning", ());
}

#[tauri::command]
fn confirm_exit(app: AppHandle) {
    app.state::<ExitApproval>()
        .0
        .store(true, std::sync::atomic::Ordering::SeqCst);
    app.exit(0);
}

struct ReadyCore {
    core: CoreProcess,
    api_port: u16,
    api_secret: String,
}

struct CoreProcess {
    #[cfg(target_os = "windows")]
    child: Child,
    #[cfg(target_os = "macos")]
    child: mac_tunnel::MacChild,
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
        self.child.stop()?;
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
    rtt_ms: Option<u32>,
    rtt_at: Instant,
    node_load_percent: Option<u8>,
    node_load_at: u64,
    session_load_error: String,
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
    migration_error: String,
    update_required: bool,
    update_notice: Option<UpdateNotice>,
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
                selected_node_id: String::new(),
                known_node_configs: BTreeMap::new(),
                show_dock: true,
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
        let (session, session_load_error) = match load_session(&data_dir) {
            Ok(session) => (session, String::new()),
            Err(error) => (None, error),
        };
        if let Some(session) = session.as_ref() {
            remember_node(&mut settings, &session.connection);
        }
        atomic_private_write(&settings_path, &serde_json::to_vec(&settings).unwrap())?;
        let runtime_dir = data_dir.join("runtime");
        if runtime_dir.exists() && stale_error.is_none() {
            let _ = fs::remove_file(runtime_dir.join("config.json"));
        }
        let update_required = load_update_required_marker(&data_dir);
        let update_notice = if update_required {
            load_stored_update_notice(&data_dir).or_else(|| Some(generic_required_notice()))
        } else {
            let _ = fs::remove_file(data_dir.join(UPDATE_NOTICE_MARKER));
            None
        };
        let (status, error) = if update_required {
            ("stopped".into(), CLIENT_UPDATE_MESSAGE.into())
        } else {
            match stale_error {
                Some(error) => ("error".into(), error),
                None => ("stopped".into(), String::new()),
            }
        };
        Ok(Self {
            rtt_ms: None,
            rtt_at: Instant::now(),
            node_load_percent: None,
            node_load_at: 0,
            session_load_error,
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
            migration_error: String::new(),
            update_required,
            update_notice,
        })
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
            rtt_ms: (self.status == "connected" && self.rtt_at.elapsed() < Duration::from_secs(6))
                .then_some(self.rtt_ms)
                .flatten(),
            node_load_percent: (self.status == "connected"
                && self.node_load_at <= unix_now() + 5
                && unix_now().saturating_sub(self.node_load_at) <= 45)
                .then_some(self.node_load_percent)
                .flatten(),
            activated: self.session.is_some(),
            reauth_required: self.session.as_ref().is_some_and(account_login_required)
                || self.migration_error == ACCOUNT_AUTH_ERROR,
            account,
            used_bytes: used,
            quota_bytes: quota,
            reset_at: self
                .session
                .as_ref()
                .map(|session| session.subscription.period_end_ts)
                .unwrap_or(0),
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
            account_mode: self
                .session
                .as_ref()
                .and_then(|session| session.account_session.as_ref())
                .is_some(),
            migration_claimed: self
                .session
                .as_ref()
                .is_some_and(|session| session.migration.claimed),
            can_auto_claim: self
                .session
                .as_ref()
                .is_some_and(|session| session.migration.can_auto_claim),
            migration_error: self.migration_error.clone(),
            node_id: self
                .session
                .as_ref()
                .map(|session| session.connection.node_id.as_str())
                .filter(|node_id| !node_id.is_empty())
                .unwrap_or("当前节点")
                .to_string(),
            selected_node_id: if self.settings.selected_node_id.is_empty() {
                self.session
                    .as_ref()
                    .map(|session| session.connection.node_id.clone())
                    .unwrap_or_default()
            } else {
                self.settings.selected_node_id.clone()
            },
            update_required: self.update_required,
            update_notice: self.update_notice.clone(),
        }
    }
}

#[cfg(target_os = "windows")]
fn random_bytes(bytes: usize) -> Result<Vec<u8>, String> {
    let mut data = vec![0u8; bytes];
    let status = unsafe { BCryptGenRandom(None, &mut data, BCRYPT_USE_SYSTEM_PREFERRED_RNG) };
    if status.0 < 0 {
        return Err("Windows random generator failed".into());
    }
    Ok(data)
}

#[cfg(target_os = "macos")]
fn random_bytes(bytes: usize) -> Result<Vec<u8>, String> {
    let mut data = vec![0u8; bytes];
    fs::File::open("/dev/urandom")
        .and_then(|mut file| file.read_exact(&mut data))
        .map_err(|error| error.to_string())?;
    Ok(data)
}

fn random_hex(bytes: usize) -> Result<String, String> {
    Ok(random_bytes(bytes)?
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect())
}

fn random_device_auth() -> Result<String, String> {
    const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let data = random_bytes(32)?;
    let mut encoded = String::with_capacity(43);
    for chunk in data.chunks(3) {
        let value = (chunk[0] as u32) << 16
            | (chunk.get(1).copied().unwrap_or(0) as u32) << 8
            | chunk.get(2).copied().unwrap_or(0) as u32;
        encoded.push(TABLE[((value >> 18) & 63) as usize] as char);
        encoded.push(TABLE[((value >> 12) & 63) as usize] as char);
        if chunk.len() > 1 {
            encoded.push(TABLE[((value >> 6) & 63) as usize] as char);
        }
        if chunk.len() > 2 {
            encoded.push(TABLE[(value & 63) as usize] as char);
        }
    }
    Ok(encoded)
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

fn read_session_file(path: &Path) -> Result<Option<Vec<u8>>, String> {
    match fs::read(path) {
        Ok(bytes) => Ok(Some(bytes)),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(_) => Err("暂时无法读取已保存的账号，请重试；账号资料未删除".into()),
    }
}

fn decode_saved_session(bytes: &[u8]) -> Result<Session, String> {
    serde_json::from_slice(bytes).map_err(|_| "已保存的账号资料无法解析；原文件已保留".into())
}

#[cfg(target_os = "windows")]
fn load_session(data_dir: &Path) -> Result<Option<Session>, String> {
    let Some(bytes) = read_session_file(&data_dir.join("session.bin"))? else {
        return Ok(None);
    };
    let plain = unprotect(&bytes).map_err(|_| "暂时无法解锁已保存的账号，请重试".to_string())?;
    decode_saved_session(&plain).map(Some)
}

#[cfg(target_os = "windows")]
fn store_session(data_dir: &Path, session: &Session) -> Result<(), String> {
    let encrypted = protect(&serde_json::to_vec(session).map_err(|error| error.to_string())?)?;
    atomic_private_write(&data_dir.join("session.bin"), &encrypted)
}

#[cfg(target_os = "macos")]
fn load_session(data_dir: &Path) -> Result<Option<Session>, String> {
    let path = data_dir.join("session.json");
    if let Some(bytes) = read_session_file(&path)? {
        return decode_saved_session(&bytes).map(Some);
    }
    let bytes = match get_generic_password(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT) {
        Ok(bytes) => bytes,
        Err(error) if error.code() == -25300 => return Ok(None), // errSecItemNotFound
        Err(_) => return Err("无法访问 macOS 钥匙串，请解锁后重试；账号资料未删除".into()),
    };
    let session = decode_saved_session(&bytes)?;
    atomic_private_write(&path, &bytes)?;
    Ok(Some(session))
}

#[cfg(target_os = "macos")]
fn store_session(data_dir: &Path, session: &Session) -> Result<(), String> {
    let secret = serde_json::to_vec(session).map_err(|error| error.to_string())?;
    // The private 0600 file is authoritative after importing older Keychain storage.
    // Avoid a Keychain access prompt during every connection/profile save.
    atomic_private_write(&data_dir.join("session.json"), &secret)
}

#[cfg(target_os = "windows")]
fn load_pending_auth(data_dir: &Path) -> Option<String> {
    fs::read(data_dir.join("device-auth.bin"))
        .ok()
        .and_then(|bytes| unprotect(&bytes).ok())
        .and_then(|bytes| String::from_utf8(bytes).ok())
        .filter(|value| {
            value.len() == 43
                && value
                    .bytes()
                    .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-'))
        })
}

#[cfg(target_os = "windows")]
fn store_pending_auth(data_dir: &Path, value: &str) -> Result<(), String> {
    atomic_private_write(
        &data_dir.join("device-auth.bin"),
        &protect(value.as_bytes())?,
    )
}

#[cfg(target_os = "windows")]
fn clear_pending_auth(data_dir: &Path) {
    let _ = fs::remove_file(data_dir.join("device-auth.bin"));
}

#[cfg(target_os = "macos")]
fn load_pending_auth(_data_dir: &Path) -> Option<String> {
    const ACCOUNT: &str = "pending-device-auth";
    get_generic_password(KEYCHAIN_SERVICE, ACCOUNT)
        .ok()
        .and_then(|bytes| String::from_utf8(bytes).ok())
        .filter(|value| value.len() == 43)
}

#[cfg(target_os = "macos")]
fn store_pending_auth(_data_dir: &Path, value: &str) -> Result<(), String> {
    const ACCOUNT: &str = "pending-device-auth";
    set_generic_password(KEYCHAIN_SERVICE, ACCOUNT, value.as_bytes())
        .map_err(|error| error.to_string())
}

#[cfg(target_os = "macos")]
fn clear_pending_auth(_data_dir: &Path) {
    let _ = delete_generic_password(KEYCHAIN_SERVICE, "pending-device-auth");
}

fn pending_credentials(
    data_dir: &Path,
    settings: &mut Settings,
) -> Result<(String, String), String> {
    if let Some(auth) = load_pending_auth(data_dir) {
        return Ok((settings.device_id.clone(), auth));
    }
    let device_id = random_hex(16)?;
    let auth = random_device_auth()?;
    settings.device_id = device_id.clone();
    store_settings(data_dir, settings)?;
    store_pending_auth(data_dir, &auth)?;
    Ok((device_id, auth))
}

#[cfg(test)]
fn persist_session(
    data_dir: &Path,
    current: &mut Option<Session>,
    candidate: Session,
) -> Result<(), String> {
    store_session(data_dir, &candidate)?;
    *current = Some(candidate);
    Ok(())
}

#[cfg(target_os = "windows")]
fn clear_stored_session(data_dir: &Path) -> Result<(), String> {
    match fs::remove_file(data_dir.join("session.bin")) {
        Ok(()) => Ok(()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(error.to_string()),
    }
}

#[cfg(target_os = "macos")]
fn clear_stored_session(data_dir: &Path) -> Result<(), String> {
    match delete_generic_password(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT) {
        Ok(()) => {}
        Err(error) if error.code() == -25300 => {}
        Err(error) => return Err(format!("无法删除钥匙串凭据，账号资料已保留：{error}")),
    }
    remove_file_if_exists(&data_dir.join("session.json"))
}

fn store_settings(data_dir: &Path, settings: &Settings) -> Result<(), String> {
    atomic_private_write(
        &data_dir.join("settings.json"),
        &serde_json::to_vec(settings).map_err(|error| error.to_string())?,
    )
}

fn load_update_required_marker_for_version(data_dir: &Path, current_version: &str) -> bool {
    let path = data_dir.join(UPDATE_REQUIRED_MARKER);
    match fs::read_to_string(&path) {
        Ok(version) if version.trim() == current_version => true,
        Ok(_) => {
            let _ = fs::remove_file(path);
            false
        }
        Err(_) => false,
    }
}

fn load_update_required_marker(data_dir: &Path) -> bool {
    load_update_required_marker_for_version(data_dir, env!("CARGO_PKG_VERSION"))
}

fn store_update_required_marker(data_dir: &Path) -> Result<(), String> {
    atomic_private_write(
        &data_dir.join(UPDATE_REQUIRED_MARKER),
        env!("CARGO_PKG_VERSION").as_bytes(),
    )
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
struct AppVersion(u32, u32, u32);

fn parse_app_version(value: &str) -> Option<AppVersion> {
    let mut parts = value.split('.');
    let parse = |part: &str| {
        if part.is_empty()
            || (part.len() > 1 && part.starts_with('0'))
            || !part.bytes().all(|byte| byte.is_ascii_digit())
        {
            None
        } else {
            part.parse::<u32>().ok()
        }
    };
    let version = AppVersion(
        parse(parts.next()?)?,
        parse(parts.next()?)?,
        parse(parts.next()?)?,
    );
    parts.next().is_none().then_some(version)
}

fn valid_release_timestamp(value: &str) -> bool {
    let bytes = value.as_bytes();
    if bytes.len() != 20
        || bytes[4] != b'-'
        || bytes[7] != b'-'
        || bytes[10] != b'T'
        || bytes[13] != b':'
        || bytes[16] != b':'
        || bytes[19] != b'Z'
        || bytes.iter().enumerate().any(|(index, byte)| {
            !matches!(index, 4 | 7 | 10 | 13 | 16 | 19) && !byte.is_ascii_digit()
        })
    {
        return false;
    }
    let number = |start: usize, end: usize| {
        std::str::from_utf8(&bytes[start..end])
            .ok()
            .and_then(|part| part.parse::<u32>().ok())
    };
    let (Some(year @ 2000..=9999), Some(month @ 1..=12), Some(day)) =
        (number(0, 4), number(5, 7), number(8, 10))
    else {
        return false;
    };
    let leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    let days = match month {
        2 if leap => 29,
        2 => 28,
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    };
    (1..=days).contains(&day)
        && matches!(number(11, 13), Some(0..=23))
        && matches!(number(14, 16), Some(0..=59))
        && matches!(number(17, 19), Some(0..=59))
}

fn valid_download_url(value: &str) -> bool {
    reqwest::Url::parse(value).is_ok_and(|url| {
        url.scheme() == "https"
            && url.host_str() == Some(DOWNLOAD_HOST)
            && url.username().is_empty()
            && url.password().is_none()
            && url.port().is_none()
            && url.query().is_none()
            && url.fragment().is_none()
    })
}

fn valid_hash(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|byte| byte.is_ascii_digit() || matches!(byte, b'a'..=b'f'))
}

fn valid_notes(value: &str) -> bool {
    !value.trim().is_empty()
        && value.len() <= 500
        && value
            .chars()
            .all(|character| !character.is_control() || matches!(character, '\n' | '\r' | '\t'))
}

fn validate_release_platform(
    version: &str,
    minimum_supported: &str,
    url: &str,
    sha256: &str,
    notes: &str,
) -> Option<(AppVersion, AppVersion)> {
    let version = parse_app_version(version)?;
    let minimum = parse_app_version(minimum_supported)?;
    (minimum <= version && valid_download_url(url) && valid_hash(sha256) && valid_notes(notes))
        .then_some((version, minimum))
}

fn generic_required_notice() -> UpdateNotice {
    UpdateNotice {
        version: "最新版".into(),
        mandatory: true,
        notes: "当前版本已停止支持，请更新后再建立新的 VPN 连接。".into(),
        url: format!("https://{DOWNLOAD_HOST}/"),
    }
}

fn load_stored_update_notice(data_dir: &Path) -> Option<UpdateNotice> {
    let path = data_dir.join(UPDATE_NOTICE_MARKER);
    let result = fs::read(&path)
        .ok()
        .filter(|bytes| bytes.len() <= 4096)
        .and_then(|bytes| serde_json::from_slice::<StoredUpdateNotice>(&bytes).ok())
        .filter(|stored| stored.client_version == env!("CARGO_PKG_VERSION"))
        .map(|stored| stored.notice)
        .filter(|notice| {
            notice.mandatory
                && parse_app_version(&notice.version)
                    .zip(parse_app_version(env!("CARGO_PKG_VERSION")))
                    .is_some_and(|(latest, current)| latest > current)
                && valid_notes(&notice.notes)
                && valid_download_url(&notice.url)
        });
    if result.is_none() {
        let _ = fs::remove_file(path);
    }
    result
}

fn store_update_notice(data_dir: &Path, notice: &UpdateNotice) -> Result<(), String> {
    atomic_private_write(
        &data_dir.join(UPDATE_NOTICE_MARKER),
        &serde_json::to_vec(&StoredUpdateNotice {
            client_version: env!("CARGO_PKG_VERSION").into(),
            notice: notice.clone(),
        })
        .map_err(|error| error.to_string())?,
    )
}

fn parse_release_update(
    bytes: &[u8],
    current_version: &str,
) -> Result<Option<UpdateNotice>, String> {
    if bytes.len() > 64 * 1024 {
        return Err("release manifest is too large".into());
    }
    let manifest: ReleaseManifest =
        serde_json::from_slice(bytes).map_err(|_| "invalid release manifest")?;
    if manifest.schema_version != 1 || !valid_release_timestamp(&manifest.published_at) {
        return Err("invalid release manifest".into());
    }
    let android = &manifest.platforms.android_arm64;
    if android.version_code == 0
        || validate_release_platform(
            &android.version,
            &android.minimum_supported,
            &android.url,
            &android.sha256,
            &android.notes,
        )
        .is_none()
    {
        return Err("invalid release manifest".into());
    }
    for desktop in [
        &manifest.platforms.windows_x64,
        &manifest.platforms.macos_universal,
    ] {
        validate_release_platform(
            &desktop.version,
            &desktop.minimum_supported,
            &desktop.url,
            &desktop.sha256,
            &desktop.notes,
        )
        .ok_or("invalid release manifest")?;
    }
    let platform = if PLATFORM == "macos" {
        manifest.platforms.macos_universal
    } else {
        manifest.platforms.windows_x64
    };
    let (latest, minimum) = validate_release_platform(
        &platform.version,
        &platform.minimum_supported,
        &platform.url,
        &platform.sha256,
        &platform.notes,
    )
    .ok_or("invalid release manifest")?;
    let current = parse_app_version(current_version).ok_or("invalid current version")?;
    if latest <= current {
        return Ok(None);
    }
    Ok(Some(UpdateNotice {
        version: platform.version,
        mandatory: platform.mandatory || current < minimum,
        notes: platform.notes,
        url: platform.url,
    }))
}

fn fetch_release_update() -> Result<Option<UpdateNotice>, String> {
    let response = Client::builder()
        .timeout(Duration::from_secs(10))
        .redirect(Policy::none())
        .build()
        .map_err(|error| error.to_string())?
        .get(RELEASE_MANIFEST_URL)
        .send()
        .map_err(|error| error.to_string())?;
    if response.status() != reqwest::StatusCode::OK
        || response
            .content_length()
            .is_some_and(|length| length > 64 * 1024)
    {
        return Err("invalid release response".into());
    }
    let mut bytes = Vec::new();
    response
        .take(64 * 1024 + 1)
        .read_to_end(&mut bytes)
        .map_err(|error| error.to_string())?;
    parse_release_update(&bytes, env!("CARGO_PKG_VERSION"))
}

fn unix_now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

fn update_check_due(last: Option<u64>, now: u64) -> bool {
    last.is_none_or(|last| now < last || now - last >= UPDATE_CHECK_INTERVAL.as_secs())
}

fn load_last_update_check(data_dir: &Path) -> Option<u64> {
    fs::read_to_string(data_dir.join(UPDATE_CHECK_MARKER))
        .ok()
        .and_then(|value| value.trim().parse().ok())
}

fn store_last_update_check(data_dir: &Path, timestamp: u64) -> Result<(), String> {
    atomic_private_write(
        &data_dir.join(UPDATE_CHECK_MARKER),
        timestamp.to_string().as_bytes(),
    )
}

fn persist_session_settings(
    data_dir: &Path,
    old_session: Option<&Session>,
    candidate: &Session,
    settings: &Settings,
) -> Result<(), String> {
    store_session(data_dir, candidate).map_err(|_| "无法保存账号资料，旧连接已保留".to_string())?;
    if let Err(error) = store_settings(data_dir, settings) {
        let rollback = match old_session {
            Some(old) => store_session(data_dir, old),
            None => clear_stored_session(data_dir),
        };
        return Err(match rollback {
            Ok(()) => format!("无法保存线路选择，旧连接已保留：{error}"),
            Err(rollback_error) => {
                format!("无法保存线路选择，且登录凭据回滚失败：{error}；{rollback_error}")
            }
        });
    }
    Ok(())
}

fn api_client() -> Result<Client, String> {
    Client::builder()
        .timeout(Duration::from_secs(10))
        .build()
        .map_err(|error| error.to_string())
}

fn require_supported(
    response: reqwest::blocking::Response,
) -> Result<reqwest::blocking::Response, AccountApiError> {
    if response.status() != reqwest::StatusCode::UPGRADE_REQUIRED {
        return Ok(response);
    }
    let update_required = response
        .json::<Value>()
        .ok()
        .and_then(|body| body.get("error").and_then(Value::as_str).map(str::to_owned))
        .is_some_and(|error| error == "client_update_required");
    if update_required {
        Err(AccountApiError::UpdateRequired)
    } else {
        Err(AccountApiError::Other(
            "账号服务暂时不可用，旧连接已保留".into(),
        ))
    }
}

fn v2_response(request: reqwest::blocking::RequestBuilder) -> Result<V2Payload, AccountApiError> {
    let response = request.send().map_err(|error| {
        AccountApiError::Other(if error.is_timeout() {
            "账号服务连接超时，旧连接已保留".into()
        } else {
            "暂时无法连接账号服务，旧连接已保留".into()
        })
    })?;
    let response = require_supported(response)?;
    if response.status() == reqwest::StatusCode::UNAUTHORIZED {
        return Err(AccountApiError::Other(ACCOUNT_AUTH_ERROR.into()));
    }
    response
        .error_for_status()
        .map_err(|_| AccountApiError::Other("账号服务暂时不可用，旧连接已保留".into()))?
        .json()
        .map_err(|_| AccountApiError::Other("账号服务响应无效，旧连接已保留".into()))
}

fn versioned_authenticated_request(
    request: reqwest::blocking::RequestBuilder,
    token: &str,
) -> reqwest::blocking::RequestBuilder {
    request
        .bearer_auth(token)
        .header("X-Sam-Platform", PLATFORM)
        .header("X-Sam-Client-Version", env!("CARGO_PKG_VERSION"))
}

fn v2_profile_request(token: &str) -> Result<V2Payload, AccountApiError> {
    v2_response(versioned_authenticated_request(
        api_client()?.get(format!("{ACCOUNT_API}/api/v2/profile")),
        token,
    ))
}

fn nodes_request_at(base_url: &str, token: &str) -> Result<Vec<NodeEntry>, AccountApiError> {
    let response = versioned_authenticated_request(
        api_client()?.get(format!("{base_url}/api/v2/nodes")),
        token,
    )
    .send()
    .map_err(|_| AccountApiError::Other("线路目录暂时不可用".into()))?;
    require_supported(response)?
        .error_for_status()
        .map_err(|_| AccountApiError::Other("线路目录暂时不可用".into()))?
        .json::<NodeDirectoryPayload>()
        .map(|payload| payload.nodes)
        .map_err(|_| AccountApiError::Other("线路目录响应无效".into()))
}

fn nodes_request(token: &str) -> Result<Vec<NodeEntry>, AccountApiError> {
    nodes_request_at(ACCOUNT_API, token)
}

fn node_config_request_at(
    base_url: &str,
    token: &str,
    requested: &str,
) -> Result<RemoteConnection, AccountApiError> {
    let response = versioned_authenticated_request(
        api_client()?.post(format!("{base_url}/api/v2/nodes/config")),
        token,
    )
    .json(&json!({"node_id": requested}))
    .send()
    .map_err(|error| {
        AccountApiError::Other(if error.is_timeout() {
            "线路配置请求超时，旧线路已保留".into()
        } else {
            "线路配置暂时不可用，旧线路已保留".into()
        })
    })?;
    let response = require_supported(response)?;
    if response.status() == reqwest::StatusCode::UNAUTHORIZED {
        return Err(AccountApiError::Other(ACCOUNT_AUTH_ERROR.into()));
    }
    if response.status() == reqwest::StatusCode::CONFLICT {
        return Err(AccountApiError::Other(
            "该线路当前不可用，旧线路已保留".into(),
        ));
    }
    let payload = response
        .error_for_status()
        .map_err(|_| AccountApiError::Other("线路配置暂时不可用，旧线路已保留".into()))?
        .json::<NodeConfigPayload>()
        .map_err(|_| AccountApiError::Other("线路配置响应无效，旧线路已保留".into()))?;
    if payload.connection.node_id != requested {
        return Err(AccountApiError::Other(
            "线路配置与请求不匹配，旧线路已保留".into(),
        ));
    }
    Ok(payload.connection)
}

fn node_config_request(token: &str, requested: &str) -> Result<RemoteConnection, AccountApiError> {
    node_config_request_at(ACCOUNT_API, token, requested)
}

fn login_request(
    identity: &str,
    password: &str,
    device_id: &str,
    device_auth: &str,
) -> Result<V2Payload, AccountApiError> {
    v2_response(
        api_client()?
            .post(format!("{ACCOUNT_API}/api/v2/session/login"))
            .json(&json!({
                "identity": normalize_identity(identity),
                "password": password,
                "device_id": device_id,
                "device_auth": device_auth,
                "device_name": native_device_name(),
                "platform": PLATFORM,
                "client_version": env!("CARGO_PKG_VERSION"),
            })),
    )
}

fn native_device_name() -> String {
    let name = std::env::var("COMPUTERNAME")
        .ok()
        .or_else(|| {
            #[cfg(target_os = "macos")]
            {
                Command::new("/usr/sbin/scutil")
                    .args(["--get", "ComputerName"])
                    .output()
                    .ok()
                    .filter(|output| output.status.success())
                    .and_then(|output| String::from_utf8(output.stdout).ok())
            }
            #[cfg(not(target_os = "macos"))]
            {
                None
            }
        })
        .unwrap_or_else(|| format!("{PLATFORM} device"));
    let name: String = name
        .chars()
        .filter(|character| !character.is_control())
        .take(64)
        .collect();
    if name.trim().is_empty() {
        format!("{PLATFORM} device")
    } else {
        name.trim().to_string()
    }
}

fn normalize_identity(value: &str) -> String {
    value
        .trim()
        .rsplit_once('#')
        .map(|(name, tag)| format!("{}#{}", name.trim(), tag.trim()))
        .unwrap_or_else(|| value.trim().to_string())
}

fn parse_server_endpoint(value: &str) -> Result<(String, String), String> {
    let (host, ports) = if let Some(rest) = value.strip_prefix('[') {
        let (host, ports) = rest.split_once("]:").ok_or("节点地址无效")?;
        (host, ports)
    } else {
        value.rsplit_once(':').ok_or("节点地址无效")?
    };
    if host.is_empty() || host.chars().any(char::is_whitespace) {
        return Err("节点地址无效".into());
    }
    let (start, end) = ports.split_once('-').unwrap_or((ports, ports));
    let start = start.parse::<u16>().map_err(|_| "节点端口无效")?;
    let end = end.parse::<u16>().map_err(|_| "节点端口无效")?;
    if start == 0 || end < start {
        return Err("节点端口无效".into());
    }
    Ok((
        host.to_string(),
        if start == end {
            start.to_string()
        } else {
            format!("{start}:{end}")
        },
    ))
}

fn resolve_server_ip(server: &str) -> Result<IpAddr, String> {
    if let Ok(address) = server.parse() {
        return Ok(address);
    }
    let mut fallback = None;
    for address in (server, 0)
        .to_socket_addrs()
        .map_err(|_| "无法解析节点地址，请检查 DNS")?
    {
        if address.ip().is_ipv4() {
            return Ok(address.ip());
        }
        fallback = Some(address.ip());
    }
    fallback.ok_or_else(|| "无法解析节点地址，请检查 DNS".into())
}

fn validate_known_node(
    known: &BTreeMap<String, KnownNodeConfig>,
    node_id: &str,
    config_version: u64,
    server: &str,
    sni: &str,
) -> Result<(), String> {
    if node_id.is_empty() || config_version == 0 || sni.trim().is_empty() {
        return Err("线路配置响应无效，旧线路已保留".into());
    }
    parse_server_endpoint(server)?;
    if let Some(previous) = known.get(node_id) {
        if config_version < previous.config_version {
            return Err("线路配置版本回退，旧线路已保留".into());
        }
        if config_version == previous.config_version
            && (server != previous.server || sni != previous.sni)
        {
            return Err("线路配置版本冲突，旧线路已保留".into());
        }
    }
    Ok(())
}

fn remember_node(settings: &mut Settings, connection: &Connection) {
    if connection.node_id.is_empty() || connection.config_version == 0 {
        return;
    }
    let should_update = settings
        .known_node_configs
        .get(&connection.node_id)
        .is_none_or(|known| connection.config_version > known.config_version);
    if should_update {
        settings.known_node_configs.insert(
            connection.node_id.clone(),
            KnownNodeConfig {
                config_version: connection.config_version,
                server: connection.server.clone(),
                sni: connection.tls.sni.clone(),
            },
        );
    }
    if settings.selected_node_id.is_empty() {
        settings.selected_node_id = connection.node_id.clone();
    }
}

fn merge_node_connection(
    current: &Session,
    requested: &str,
    remote: RemoteConnection,
    known: &BTreeMap<String, KnownNodeConfig>,
) -> Result<Session, String> {
    if remote.node_id != requested {
        return Err("线路配置与请求不匹配，旧线路已保留".into());
    }
    validate_known_node(
        known,
        &remote.node_id,
        remote.config_version,
        &remote.server,
        &remote.tls.sni,
    )?;
    let mut candidate = current.clone();
    candidate.connection = Connection {
        server: remote.server,
        auth: current.connection.auth.clone(),
        tls: remote.tls,
        node_id: remote.node_id,
        config_version: remote.config_version,
    };
    Ok(candidate)
}

fn merge_v2(
    current: Option<&Session>,
    local_auth: &str,
    response: V2Payload,
    selected_node_id: &str,
    known: &BTreeMap<String, KnownNodeConfig>,
) -> Result<Session, String> {
    if local_auth.is_empty() {
        return Err("账号服务响应无效，旧连接已保留".into());
    }
    let preserved_connection = (!selected_node_id.is_empty())
        .then(|| current.map(|session| session.connection.clone()))
        .flatten();
    if preserved_connection.is_none() {
        validate_known_node(
            known,
            &response.connection.node_id,
            response.connection.config_version,
            &response.connection.server,
            &response.connection.tls.sni,
        )?;
    }
    let account_session = response
        .session
        .or_else(|| current.and_then(|session| session.account_session.clone()))
        .ok_or("账号会话缺失，旧连接已保留")?;
    let connection = preserved_connection.unwrap_or(Connection {
        server: response.connection.server,
        auth: local_auth.to_string(),
        tls: response.connection.tls,
        node_id: response.connection.node_id,
        config_version: response.connection.config_version,
    });
    Ok(Session {
        account: response.account,
        subscription: response.subscription,
        connection,
        account_session: Some(account_session),
        migration: response
            .migration
            .or_else(|| current.map(|session| session.migration.clone()))
            .unwrap_or_default(),
        access: response.access,
    })
}

fn refresh_candidate(
    session: &Session,
    selected_node_id: &str,
    known: &BTreeMap<String, KnownNodeConfig>,
) -> Result<Session, AccountApiError> {
    let token = account_token(session).map_err(AccountApiError::Other)?;
    let response = v2_profile_request(token)?;
    let candidate = merge_v2(
        Some(session),
        &session.connection.auth,
        response,
        selected_node_id,
        known,
    )
    .map_err(AccountApiError::Other)?;
    if session_error(&candidate).is_some() || selected_node_id.is_empty() {
        return Ok(candidate);
    }
    let token = candidate
        .account_session
        .as_ref()
        .ok_or_else(|| AccountApiError::Other("账号会话缺失，旧连接已保留".into()))?
        .token
        .clone();
    let remote = node_config_request(&token, selected_node_id)?;
    merge_node_connection(&candidate, selected_node_id, remote, known)
        .map_err(AccountApiError::Other)
}

fn resolve_selected_connection(
    candidate: Session,
    selected_node_id: &str,
    known: &BTreeMap<String, KnownNodeConfig>,
) -> Result<Session, AccountApiError> {
    if selected_node_id.is_empty() || session_error(&candidate).is_some() {
        return Ok(candidate);
    }
    let token = candidate
        .account_session
        .as_ref()
        .ok_or_else(|| AccountApiError::Other("账号会话缺失，旧连接已保留".into()))?
        .token
        .clone();
    let remote = node_config_request(&token, selected_node_id)?;
    merge_node_connection(&candidate, selected_node_id, remote, known)
        .map_err(AccountApiError::Other)
}

fn account_login_required(session: &Session) -> bool {
    session.account_session.is_none() || !session.migration.claimed
}

fn account_token(session: &Session) -> Result<&str, String> {
    if account_login_required(session) {
        return Err(ACCOUNT_AUTH_ERROR.into());
    }
    Ok(&session
        .account_session
        .as_ref()
        .expect("account checked above")
        .token)
}

fn connection_after_refresh(
    current: &Session,
    result: Result<Session, AccountApiError>,
) -> Result<Session, AccountApiError> {
    account_token(current).map_err(AccountApiError::Other)?;
    match result {
        Err(AccountApiError::Other(message)) if message != ACCOUNT_AUTH_ERROR => {
            Ok(current.clone())
        }
        result => result,
    }
}

fn access_error(access: &Access) -> Option<&'static str> {
    if access.allowed {
        return None;
    }
    Some(match access.reason.as_deref() {
        Some("expired" | "plan_inactive") => "未挂载有效套餐，请前往 United Portal",
        Some("quota_exhausted") => "当前套餐流量已用完",
        Some("disabled") => "账号已停用",
        _ => "账号暂时不可用",
    })
}

fn session_error(session: &Session) -> Option<&'static str> {
    access_error(&session.access).or_else(|| {
        (session.subscription.used_bytes >= session.subscription.quota_bytes)
            .then_some("当前套餐流量已用完")
    })
}

#[cfg(target_os = "windows")]
fn atomic_private_write(path: &Path, bytes: &[u8]) -> Result<(), String> {
    const MOVEFILE_REPLACE_EXISTING: u32 = 0x1;
    const MOVEFILE_WRITE_THROUGH: u32 = 0x8;
    unsafe extern "system" {
        fn MoveFileExW(existing: *const u16, replacement: *const u16, flags: u32) -> i32;
    }

    let name = path
        .file_name()
        .ok_or("私密文件路径缺少文件名")?
        .to_string_lossy();
    let temporary = path.with_file_name(format!(".{name}.{}.tmp", random_hex(16)?));
    let result = (|| {
        let mut file = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&temporary)
            .map_err(|error| error.to_string())?;
        file.write_all(bytes).map_err(|error| error.to_string())?;
        file.sync_all().map_err(|error| error.to_string())?;
        restrict_file(&temporary)?;
        let existing = temporary
            .as_os_str()
            .encode_wide()
            .chain(Some(0))
            .collect::<Vec<_>>();
        let replacement = path
            .as_os_str()
            .encode_wide()
            .chain(Some(0))
            .collect::<Vec<_>>();
        if unsafe {
            MoveFileExW(
                existing.as_ptr(),
                replacement.as_ptr(),
                MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH,
            )
        } == 0
        {
            return Err(std::io::Error::last_os_error().to_string());
        }
        Ok(())
    })();
    if result.is_err() {
        let _ = fs::remove_file(temporary);
    }
    result
}

#[cfg(target_os = "macos")]
fn atomic_private_write(path: &Path, bytes: &[u8]) -> Result<(), String> {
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
) -> Result<Value, String> {
    let (server, server_ports) = parse_server_endpoint(&session.connection.server)?;
    if mode == "strict" {
        return strict::Parameters {
            server: resolve_server_ip(&server)?,
            ports: server_ports,
            password: session.connection.auth.clone(),
            sni: session.connection.tls.sni.clone(),
            api_port,
            secret: secret.into(),
        }
        .config();
    }
    #[cfg(target_os = "windows")]
    let server = resolve_server_ip(&server)?;
    Ok(json!({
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
        "inbounds": make_inbounds(proxy_port, &server),
        "outbounds": [
            {"type": "hysteria2", "tag": "proxy", "server": server, "server_ports": [server_ports], "hop_interval": "30s", "password": session.connection.auth, "domain_resolver": "cn-dns", "tls": {"enabled": true, "server_name": session.connection.tls.sni}},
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
    }))
}

#[cfg(target_os = "windows")]
fn make_inbounds(_proxy_port: u16, server: &IpAddr) -> Value {
    json!([{
        "type": "tun",
        "tag": "tun-in",
        "interface_name": "SamHysteria",
        "address": ["172.19.0.1/30"],
        "mtu": 1400,
        "auto_route": true,
        "strict_route": true,
        "route_exclude_address": [format!("{server}/{}", if server.is_ipv4() { 32 } else { 128 })],
        "stack": "system"
    }])
}

#[cfg(target_os = "macos")]
fn make_inbounds(proxy_port: u16, _server: &str) -> Value {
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
fn networksetup_admin(commands: &[Vec<String>]) -> Result<(), String> {
    proxy_helper::apply(commands)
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
    proxy_helper::restore(&commands, owner.port)?;
    let mut disable_commands = Vec::new();
    for service in &current_services {
        for kind in ["web", "secure", "socks"] {
            match read_proxy(service, kind) {
                Ok(current) if current.enabled && is_owner_endpoint(&current, owner.port) => {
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
    if let Err(error) = proxy_helper::restore(&disable_commands, owner.port) {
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

#[cfg(target_os = "windows")]
fn terminate_spawned_child(child: &mut Child) -> Result<(), String> {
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

#[cfg(target_os = "windows")]
fn setup_spawned_child<T>(
    child: &mut Child,
    setup: impl FnOnce(&Child) -> Result<T, String>,
) -> Result<T, String> {
    match setup(child) {
        Ok(value) => Ok(value),
        Err(error) => match terminate_spawned_child(child) {
            Ok(()) => Err(error),
            Err(cleanup_error) => Err(format!(
                "{error}；清理未受管 VPN Core 失败：{cleanup_error}"
            )),
        },
    }
}

#[cfg(target_os = "windows")]
fn create_kill_on_close_job(child: &Child) -> Result<HANDLE, String> {
    let job = unsafe { CreateJobObjectW(None, PCWSTR::null()).map_err(|error| error.to_string())? };
    let mut info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    let result = unsafe {
        SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            &info as *const _ as _,
            std::mem::size_of_val(&info) as u32,
        )
        .and_then(|_| AssignProcessToJobObject(job, HANDLE(child.as_raw_handle())))
        .map_err(|error| error.to_string())
    };
    if let Err(error) = result {
        unsafe {
            let _ = CloseHandle(job);
        }
        return Err(error);
    }
    Ok(job)
}

fn check_core_config(binary: &Path, config: &Path) -> Result<(), String> {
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
    Ok(())
}

fn spawn_core(binary: &Path, config: &Path) -> Result<CoreProcess, String> {
    check_core_config(binary, config)?;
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
        let job = setup_spawned_child(&mut child, create_kill_on_close_job)?;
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
            child: mac_tunnel::MacChild::Local(child),
            proxy: None,
            config: config.to_path_buf(),
        })
    }
}

fn local_api_ready(client: &Client, api_port: u16, api_secret: &str) -> bool {
    client
        .get(format!("http://127.0.0.1:{api_port}/connections"))
        .bearer_auth(api_secret)
        .send()
        .is_ok_and(|response| response.status().is_success())
}

#[cfg(target_os = "macos")]
fn reload_core(
    core: &mut CoreProcess,
    binary: &Path,
    config: &Value,
    api_port: u16,
    api_secret: &str,
) -> Result<(), String> {
    write_private_file(
        &core.config,
        &serde_json::to_vec(config).map_err(|error| error.to_string())?,
    )?;
    check_core_config(binary, &core.config)?;
    if core
        .child
        .try_wait()
        .map_err(|error| error.to_string())?
        .is_some()
    {
        return Err("VPN Core exited during node switch".into());
    }
    // SIGHUP keeps the process identity and system proxy owner intact.
    if let mac_tunnel::MacChild::Tunnel(pid) = &core.child {
        proxy_helper::tunnel(mac_tunnel::Request::Reload {
            pid: *pid,
            parameters: strict::Parameters::from_config(config)?,
        })?;
    } else {
        let signal = Command::new("/bin/kill")
            .args(["-HUP", &core.child.id().to_string()])
            .output()
            .map_err(|error| error.to_string())?;
        if !signal.status.success() {
            return Err("Could not reload VPN Core".into());
        }
    }
    let client = Client::builder()
        .no_proxy()
        .timeout(Duration::from_millis(250))
        .build()
        .map_err(|error| error.to_string())?;
    let deadline = Instant::now() + Duration::from_secs(8);
    loop {
        if core
            .child
            .try_wait()
            .map_err(|error| error.to_string())?
            .is_some()
        {
            return Err("VPN Core exited during node switch".into());
        }
        // A new secret distinguishes the reloaded core from the old listener.
        if local_api_ready(&client, api_port, api_secret) {
            return Ok(());
        }
        if Instant::now() >= deadline {
            return Err("VPN Core reload timed out".into());
        }
        thread::sleep(Duration::from_millis(100));
    }
}

#[cfg(target_os = "macos")]
fn apply_macos_candidate(
    app: &AppHandle,
    old_session: &Session,
    old_settings: &Settings,
    candidate: Session,
    new_settings: Settings,
) -> Result<ClientState, String> {
    let resources = app
        .path()
        .resource_dir()
        .map_err(|error| error.to_string())?;
    let binary = resources.join("binaries/sing-box");
    verify_core(&binary)?;
    let (config_path, proxy_port, api_port, data_dir) = {
        let state = app.state::<Mutex<Runtime>>();
        let runtime = state.lock().map_err(|_| "state lock failed")?;
        let core = runtime.core.as_ref().ok_or("VPN Core is not running")?;
        (
            core.config.clone(),
            core.proxy
                .as_ref()
                .map(|proxy| proxy.owner.port)
                .unwrap_or(0),
            runtime.api_port,
            runtime.data_dir.clone(),
        )
    };
    let mut previous: Value =
        serde_json::from_slice(&fs::read(&config_path).map_err(|error| error.to_string())?)
            .map_err(|error| error.to_string())?;
    let secret = random_hex(24)?;
    let rollback_secret = random_hex(24)?;
    previous["experimental"]["clash_api"]["secret"] = json!(rollback_secret);
    let config = make_config(
        &candidate,
        &new_settings.mode,
        api_port,
        proxy_port,
        &secret,
        &resources.join("rules/geosite-cn.srs"),
        &resources.join("rules/geoip-cn.srs"),
    )?;
    set_status(app, "reconnecting");
    let mut core = app
        .state::<Mutex<Runtime>>()
        .lock()
        .map_err(|_| "state lock failed")?
        .core
        .take()
        .ok_or("VPN Core is not running")?;
    let result = reload_core(&mut core, &binary, &config, api_port, &secret).and_then(|()| {
        persist_session_settings(&data_dir, Some(old_session), &candidate, &new_settings)
    });
    let rollback = result
        .as_ref()
        .err()
        .map(|_| reload_core(&mut core, &binary, &previous, api_port, &rollback_secret));
    let state = app.state::<Mutex<Runtime>>();
    let mut runtime = state.lock().map_err(|_| "state lock failed")?;
    let active_secret = if result.is_ok() {
        secret
    } else {
        rollback_secret
    };
    install_ready_core(
        &mut runtime,
        ReadyCore {
            core,
            api_port,
            api_secret: active_secret,
        },
    );
    match (result, rollback) {
        (Ok(()), _) => {
            runtime.session = Some(candidate);
            runtime.settings = new_settings;
            runtime.migration_error.clear();
            runtime.error.clear();
            Ok(runtime.state())
        }
        (Err(error), Some(Ok(()))) => {
            runtime.session = Some(old_session.clone());
            runtime.settings = old_settings.clone();
            runtime.error = restored_switch_error(&error);
            Err(runtime.error.clone())
        }
        (Err(error), Some(Err(restore_error))) => {
            runtime.status = "error".into();
            runtime.error = unrecoverable_switch_error(&error, &restore_error);
            Err(runtime.error.clone())
        }
        _ => unreachable!(),
    }
}

#[cfg(target_os = "windows")]
fn early_core_error(core: &mut CoreProcess, data_dir: &Path, exit_status: &str) -> String {
    let stderr = core.finish_stderr();
    let report = format!("{exit_status}\n{stderr}");
    let _ = fs::write(data_dir.join("runtime/core-last-error.log"), report);
    stderr
        .lines()
        .rev()
        .find(|line| !line.trim().is_empty())
        .map(|line| format!("VPN Core 启动失败：{}", line.trim()))
        .unwrap_or_else(|| format!("VPN Core 启动失败（{exit_status}）"))
}

#[cfg(target_os = "macos")]
fn early_core_error(_core: &mut CoreProcess, _data_dir: &Path, exit_status: &str) -> String {
    format!("VPN Core 启动失败（{exit_status}）")
}

fn start_core_ready(
    app: &AppHandle,
    session: &Session,
    mode: &str,
    data_dir: &Path,
) -> Result<ReadyCore, String> {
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
        session,
        mode,
        api_port,
        proxy_port,
        &api_secret,
        &geosite,
        &geoip,
    )?;
    write_private_file(&config_path, &serde_json::to_vec(&config).unwrap())?;
    set_status(app, "routing");
    #[cfg(target_os = "windows")]
    let mut core = spawn_core(&binary, &config_path)?;
    #[cfg(target_os = "macos")]
    let mut core = if mode == "strict" {
        cleanup_stale_proxy(data_dir)?;
        CoreProcess {
            child: mac_tunnel::start(&config)?,
            proxy: None,
            config: config_path.clone(),
        }
    } else {
        spawn_core(&binary, &config_path)?
    };
    let client = Client::builder()
        .timeout(Duration::from_millis(250))
        .build()
        .map_err(|error| error.to_string())?;
    let deadline = Instant::now() + Duration::from_secs(8);
    loop {
        if let Some(status) = core.child.try_wait().map_err(|error| error.to_string())? {
            return Err(early_core_error(&mut core, data_dir, &status.to_string()));
        }
        if local_api_ready(&client, api_port, &api_secret) {
            break;
        }
        if Instant::now() >= deadline {
            return Err("VPN Core 启动超时，请重试".into());
        }
        thread::sleep(Duration::from_millis(100));
    }
    #[cfg(target_os = "macos")]
    if mode != "strict" {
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
    Ok(ReadyCore {
        core,
        api_port,
        api_secret,
    })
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

fn ensure_client_supported(runtime: &Runtime) -> Result<(), String> {
    if runtime.update_required {
        Err(CLIENT_UPDATE_MESSAGE.into())
    } else {
        Ok(())
    }
}

fn mark_update_required_serialized(app: &AppHandle) -> String {
    if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
        let _ = store_update_required_marker(&runtime.data_dir);
        let mut notice = runtime
            .update_notice
            .take()
            .unwrap_or_else(generic_required_notice);
        notice.mandatory = true;
        let _ = store_update_notice(&runtime.data_dir, &notice);
        runtime.update_notice = Some(notice);
        runtime.update_required = true;
        if runtime.core.is_none() {
            runtime.status = "error".into();
        }
        runtime.error = CLIENT_UPDATE_MESSAGE.into();
        runtime.migration_error.clear();
    }
    let _ = app.emit("runtime-updated", "client_update_required");
    CLIENT_UPDATE_MESSAGE.into()
}

fn account_api_serialized<T>(
    app: &AppHandle,
    result: Result<T, AccountApiError>,
) -> Result<T, String> {
    match result {
        Ok(value) => Ok(value),
        Err(AccountApiError::UpdateRequired) => Err(mark_update_required_serialized(app)),
        Err(AccountApiError::Other(error)) => Err(error),
    }
}

fn account_api_concurrent<T>(
    app: &AppHandle,
    result: Result<T, AccountApiError>,
) -> Result<T, String> {
    match result {
        Err(AccountApiError::UpdateRequired) => {
            let lifecycle = app.state::<LifecycleGate>();
            let _guard = lifecycle.0.lock().map_err(|_| "lifecycle lock failed")?;
            Err(mark_update_required_serialized(app))
        }
        other => account_api_serialized(app, other),
    }
}

fn same_session(current: Option<&Session>, expected: Option<&Session>) -> bool {
    match (current, expected) {
        (None, None) => true,
        (Some(current), Some(expected)) => current == expected,
        _ => false,
    }
}

fn profile_candidate(
    current: &Session,
    expected_session: &Session,
    response: V2Payload,
) -> Option<Session> {
    if current != expected_session {
        return None;
    }
    let mut candidate = current.clone();
    candidate.account = response.account;
    candidate.subscription = response.subscription;
    candidate.access = response.access;
    Some(candidate)
}

fn clear_stale_profile_error(
    previous_access_error: Option<&str>,
    update_required: bool,
    error: &mut String,
) {
    if !update_required && previous_access_error.is_some_and(|previous| error == previous) {
        error.clear();
    }
}

fn commit_quiet_profile(app: &AppHandle, expected_session: &Session, response: V2Payload) {
    let lifecycle = app.state::<LifecycleGate>();
    let Ok(_lifecycle_guard) = lifecycle.0.try_lock() else {
        return;
    };
    let denied = {
        let runtime_state = app.state::<Mutex<Runtime>>();
        let Ok(mut runtime) = runtime_state.lock() else {
            return;
        };
        if runtime.update_required {
            return;
        }
        let Some(current) = runtime.session.as_ref() else {
            return;
        };
        let previous_access_error = session_error(current).map(str::to_owned);
        let Some(candidate) = profile_candidate(current, expected_session, response) else {
            return;
        };
        if store_session(&runtime.data_dir, &candidate).is_err() {
            return;
        }
        let denied = session_error(&candidate).map(|error| (error.to_owned(), candidate.clone()));
        runtime.session = Some(candidate);
        clear_stale_profile_error(
            previous_access_error.as_deref(),
            runtime.update_required,
            &mut runtime.error,
        );
        denied
    };
    if let Some((error, committed_session)) = denied {
        let _ = stop_running_core(app);
        if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
            if runtime
                .session
                .as_ref()
                .is_some_and(|session| session == &committed_session)
            {
                runtime.status = "error".into();
                runtime.error = error;
                reset_runtime_connection(&mut runtime);
            }
        }
    }
    let _ = app.emit("runtime-updated", "account");
}

fn refresh_profile_quiet(app: &AppHandle) {
    let refresh = app.state::<ProfileRefreshGate>();
    let Ok(_refresh_guard) = refresh.0.try_lock() else {
        return;
    };
    let expected_session = {
        let runtime_state = app.state::<Mutex<Runtime>>();
        let Ok(runtime) = runtime_state.lock() else {
            return;
        };
        let Some(session) = runtime.session.as_ref() else {
            return;
        };
        if account_login_required(session) {
            return;
        }
        session.clone()
    };
    let token = &expected_session
        .account_session
        .as_ref()
        .expect("account session checked above")
        .token;
    match v2_profile_request(token) {
        Ok(response) => commit_quiet_profile(app, &expected_session, response),
        Err(AccountApiError::UpdateRequired) => {
            let lifecycle = app.state::<LifecycleGate>();
            if let Ok(_lifecycle_guard) = lifecycle.0.lock() {
                mark_update_required_serialized(app);
            };
        }
        Err(AccountApiError::Other(error)) => {
            if error == ACCOUNT_AUTH_ERROR {
                if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
                    if same_session(runtime.session.as_ref(), Some(&expected_session)) {
                        runtime.migration_error = error;
                    }
                }
            }
        }
    }
}

fn profile_refresh_loop(app: AppHandle) {
    refresh_profile_quiet(&app);
    loop {
        thread::sleep(PROFILE_REFRESH_INTERVAL);
        refresh_profile_quiet(&app);
    }
}

fn check_release_update_quiet(app: &AppHandle) {
    let data_dir = match app.state::<Mutex<Runtime>>().lock() {
        Ok(runtime) => runtime.data_dir.clone(),
        Err(_) => return,
    };
    let now = unix_now();
    if !update_check_due(load_last_update_check(&data_dir), now)
        || store_last_update_check(&data_dir, now).is_err()
    {
        return;
    }
    let Ok(mut notice) = fetch_release_update() else {
        return;
    };
    let runtime_state = app.state::<Mutex<Runtime>>();
    let Ok(mut runtime) = runtime_state.lock() else {
        return;
    };
    if runtime.update_required {
        if let Some(notice) = notice.as_mut() {
            notice.mandatory = true;
        } else {
            return;
        }
    }
    if let Some(notice) = notice.as_ref().filter(|notice| notice.mandatory) {
        let _ = store_update_required_marker(&runtime.data_dir);
        let _ = store_update_notice(&runtime.data_dir, notice);
        runtime.update_required = true;
        runtime.error = CLIENT_UPDATE_MESSAGE.into();
    }
    runtime.update_notice = notice;
    drop(runtime);
    let _ = app.emit("runtime-updated", "release");
}

fn update_check_loop(app: AppHandle) {
    thread::sleep(Duration::from_secs(2));
    loop {
        check_release_update_quiet(&app);
        thread::sleep(Duration::from_secs(60 * 60));
    }
}

fn reset_runtime_connection(runtime: &mut Runtime) {
    runtime.rtt_ms = None;
    runtime.node_load_percent = None;
    runtime.api_port = 0;
    runtime.api_secret.clear();
    runtime.traffic_download_total = 0;
    runtime.traffic_upload_total = 0;
    runtime.download_bps = 0;
    runtime.upload_bps = 0;
}

fn install_ready_core(runtime: &mut Runtime, ready: ReadyCore) {
    runtime.rtt_ms = None;
    runtime.node_load_percent = None;
    runtime.api_port = ready.api_port;
    runtime.api_secret = ready.api_secret;
    runtime.core = Some(ready.core);
    runtime.traffic_download_total = 0;
    runtime.traffic_upload_total = 0;
    runtime.download_bps = 0;
    runtime.upload_bps = 0;
    runtime.last_traffic = Instant::now();
    runtime.status = "connected".into();
}

fn stop_running_core(app: &AppHandle) -> Result<bool, String> {
    let mut core = {
        let state = app.state::<Mutex<Runtime>>();
        let mut runtime = state.lock().map_err(|_| "state lock failed")?;
        runtime.core.take()
    };
    let Some(mut process) = core.take() else {
        return Ok(false);
    };
    if let Err(error) = process.prepare_stop() {
        if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
            runtime.core = Some(process);
            runtime.error = error.clone();
        }
        return Err(error);
    }
    drop(process);
    if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
        reset_runtime_connection(&mut runtime);
    }
    Ok(true)
}

fn restored_switch_error(target_error: &str) -> String {
    format!("切换失败，已恢复原线路：{target_error}")
}

fn unrecoverable_switch_error(target_error: &str, restore_error: &str) -> String {
    format!("切换线路失败：{target_error}；恢复原线路也失败：{restore_error}")
}

#[cfg(target_os = "windows")]
fn restore_previous_core(
    app: &AppHandle,
    old_session: &Session,
    old_settings: &Settings,
    target_error: &str,
) -> Result<ClientState, String> {
    set_status(app, "reconnecting");
    let data_dir = app
        .state::<Mutex<Runtime>>()
        .lock()
        .map_err(|_| "state lock failed")?
        .data_dir
        .clone();
    match start_core_ready(app, old_session, &old_settings.mode, &data_dir) {
        Ok(ready) => {
            let runtime_state = app.state::<Mutex<Runtime>>();
            let mut runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
            runtime.session = Some(old_session.clone());
            runtime.settings = old_settings.clone();
            install_ready_core(&mut runtime, ready);
            runtime.error = restored_switch_error(target_error);
            Ok(runtime.state())
        }
        Err(restore_error) => {
            let message = unrecoverable_switch_error(target_error, &restore_error);
            if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
                reset_runtime_connection(&mut runtime);
                runtime.status = "error".into();
                runtime.error = message.clone();
            }
            Err(message)
        }
    }
}

fn apply_candidate_serialized(
    app: &AppHandle,
    old_session: &Session,
    old_settings: &Settings,
    candidate: Session,
    new_settings: Settings,
) -> Result<ClientState, String> {
    let (connected, data_dir) = {
        let runtime_state = app.state::<Mutex<Runtime>>();
        let runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
        (runtime.core.is_some(), runtime.data_dir.clone())
    };
    let connection_changed = candidate.connection != old_session.connection;
    if !connected || !connection_changed {
        persist_session_settings(&data_dir, Some(old_session), &candidate, &new_settings)?;
        let runtime_state = app.state::<Mutex<Runtime>>();
        let mut runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
        if !same_session(runtime.session.as_ref(), Some(old_session)) {
            return Err("账号状态已变化，请重试".into());
        }
        runtime.session = Some(candidate);
        runtime.settings = new_settings;
        runtime.migration_error.clear();
        return Ok(runtime.state());
    }

    #[cfg(target_os = "macos")]
    return apply_macos_candidate(app, old_session, old_settings, candidate, new_settings);

    #[cfg(target_os = "windows")]
    {
        set_status(app, "reconnecting");
        if let Err(error) = stop_running_core(app) {
            let runtime_state = app.state::<Mutex<Runtime>>();
            let mut runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
            runtime.status = "connected".into();
            runtime.error = restored_switch_error(&error);
            return Ok(runtime.state());
        }
        set_status(app, "tunneling");
        let ready = match start_core_ready(app, &candidate, &new_settings.mode, &data_dir) {
            Ok(ready) => ready,
            Err(error) => return restore_previous_core(app, old_session, old_settings, &error),
        };
        if let Err(error) =
            persist_session_settings(&data_dir, Some(old_session), &candidate, &new_settings)
        {
            drop(ready);
            return restore_previous_core(app, old_session, old_settings, &error);
        }
        let runtime_state = app.state::<Mutex<Runtime>>();
        let mut runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
        runtime.session = Some(candidate);
        runtime.settings = new_settings;
        runtime.migration_error.clear();
        install_ready_core(&mut runtime, ready);
        runtime.error.clear();
        Ok(runtime.state())
    }
}

fn connect_serialized(app: &AppHandle) -> Result<ClientState, String> {
    let (old_session, old_settings, data_dir) = {
        let state = app.state::<Mutex<Runtime>>();
        let mut runtime = state.lock().map_err(|_| "state lock failed")?;
        ensure_client_supported(&runtime)?;
        if runtime.core.is_some() {
            return Ok(runtime.state());
        }
        if connection_is_pending(&runtime.status) {
            return Err("连接操作正在进行".into());
        }
        let session = runtime.session.clone().ok_or("请先登录")?;
        runtime.status = "authenticating".into();
        runtime.error.clear();
        (session, runtime.settings.clone(), runtime.data_dir.clone())
    };
    let _ = app.emit("runtime-updated", "authenticating");

    let refreshed = refresh_candidate(
        &old_session,
        &old_settings.selected_node_id,
        &old_settings.known_node_configs,
    );
    if let Err(AccountApiError::Other(error)) = &refreshed {
        if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
            runtime.migration_error = error.clone();
        }
    }
    let candidate = match connection_after_refresh(&old_session, refreshed) {
        Ok(candidate) => candidate,
        Err(AccountApiError::UpdateRequired) => return Err(mark_update_required_serialized(app)),
        Err(AccountApiError::Other(error)) => {
            if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
                runtime.status = "error".into();
                runtime.error = error.clone();
            }
            return Err(error);
        }
    };
    if let Some(error) = session_error(&candidate).map(str::to_string) {
        if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
            runtime.status = "error".into();
            runtime.error = error.clone();
        }
        return Err(error);
    }
    set_status(app, "tunneling");
    let ready = match start_core_ready(app, &candidate, &old_settings.mode, &data_dir) {
        Ok(ready) => ready,
        Err(error) => {
            if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
                runtime.status = "error".into();
                runtime.error = error.clone();
            }
            return Err(error);
        }
    };
    let mut new_settings = old_settings.clone();
    remember_node(&mut new_settings, &candidate.connection);
    if let Err(error) =
        persist_session_settings(&data_dir, Some(&old_session), &candidate, &new_settings)
    {
        drop(ready);
        if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
            runtime.status = "error".into();
            runtime.error = error.clone();
        }
        return Err(error);
    }
    let runtime_state = app.state::<Mutex<Runtime>>();
    let mut runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
    if !same_session(runtime.session.as_ref(), Some(&old_session)) {
        drop(ready);
        return Err("账号状态已变化，请重试连接".into());
    }
    runtime.session = Some(candidate);
    runtime.settings = new_settings;
    install_ready_core(&mut runtime, ready);
    runtime.error.clear();
    let state = runtime.state();
    drop(runtime);
    let _ = app.emit("runtime-updated", "connected");
    Ok(state)
}

fn start_connect(app: AppHandle) -> Result<ClientState, String> {
    let gate = app.state::<LifecycleGate>();
    let _guard = gate.0.lock().map_err(|_| "lifecycle lock failed")?;
    connect_serialized(&app)
}

fn connection_is_pending(status: &str) -> bool {
    matches!(
        status,
        "connecting" | "authenticating" | "tunneling" | "routing" | "reconnecting"
    )
}

fn disconnect_serialized(app: &AppHandle) -> Result<ClientState, String> {
    let (status, has_core, data_dir) = {
        let runtime_state = app.state::<Mutex<Runtime>>();
        let runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
        (
            runtime.status.clone(),
            runtime.core.is_some(),
            runtime.data_dir.clone(),
        )
    };
    if !has_core && connection_is_pending(&status) {
        return Err("连接尚未完成，请稍候再断开".into());
    }
    #[cfg(target_os = "macos")]
    if !has_core {
        cleanup_stale_proxy(&data_dir)?;
    }
    #[cfg(target_os = "windows")]
    let _ = data_dir;
    stop_running_core(app)?;
    let runtime_state = app.state::<Mutex<Runtime>>();
    let mut runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
    reset_runtime_connection(&mut runtime);
    if runtime.update_required {
        runtime.status = "error".into();
        runtime.error = CLIENT_UPDATE_MESSAGE.into();
    } else {
        runtime.status = "stopped".into();
        runtime.error.clear();
    }
    Ok(runtime.state())
}

fn stop_for_exit_serialized(app: &AppHandle) -> bool {
    #[cfg(target_os = "macos")]
    if app
        .state::<Mutex<Runtime>>()
        .lock()
        .is_ok_and(|runtime| runtime.core.is_none() && runtime.error == OTHER_INSTANCE_ERROR)
    {
        return true;
    }
    disconnect_serialized(app).is_ok()
}

#[cfg(any(target_os = "macos", test))]
fn parse_ping_rtt(output: &str) -> Option<u32> {
    let value = output
        .lines()
        .find_map(|line| line.split_once("time=").map(|(_, tail)| tail))?
        .split_whitespace()
        .next()?
        .parse::<f64>()
        .ok()?;
    (value.is_finite() && (0.0..=1000.0).contains(&value)).then(|| value.round() as u32)
}

#[cfg(target_os = "windows")]
fn probe_rtt(address: std::net::Ipv4Addr) -> Option<u32> {
    use windows::Win32::NetworkManagement::IpHelper::{
        IcmpCloseHandle, IcmpCreateFile, IcmpSendEcho, ICMP_ECHO_REPLY,
    };
    // The buffer must be aligned and hold the reply header, payload and ICMP error data.
    let mut reply = [0u64; 32];
    let payload = b"sam-rtt";
    unsafe {
        let handle = IcmpCreateFile().ok()?;
        let count = IcmpSendEcho(
            handle,
            u32::from_ne_bytes(address.octets()),
            payload.as_ptr().cast(),
            payload.len() as u16,
            None,
            reply.as_mut_ptr().cast(),
            std::mem::size_of_val(&reply) as u32,
            1000,
        );
        let _ = IcmpCloseHandle(handle);
        let echo = &*reply.as_ptr().cast::<ICMP_ECHO_REPLY>();
        (count > 0 && echo.Status == 0 && echo.RoundTripTime <= 1000).then_some(echo.RoundTripTime)
    }
}

#[cfg(target_os = "macos")]
fn probe_rtt(address: std::net::Ipv4Addr) -> Option<u32> {
    let output = Command::new("/sbin/ping")
        .env("LC_ALL", "C")
        .args([
            "-n",
            "-c",
            "1",
            "-W",
            "1000",
            "-t",
            "2",
            &address.to_string(),
        ])
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output()
        .ok()?;
    output
        .status
        .success()
        .then(|| parse_ping_rtt(&String::from_utf8_lossy(&output.stdout)))
        .flatten()
}

fn telemetry_loop(app: AppHandle) {
    let mut last_load = Instant::now() - Duration::from_secs(15);
    let mut last_core = String::new();
    loop {
        let started = Instant::now();
        let snapshot = app
            .state::<Mutex<Runtime>>()
            .lock()
            .ok()
            .and_then(|runtime| {
                let session = runtime.session.as_ref()?;
                (runtime.status == "connected" && runtime.api_port != 0).then(|| {
                    (
                        runtime.api_secret.clone(),
                        session.connection.clone(),
                        session
                            .account_session
                            .as_ref()
                            .map(|session| session.token.clone()),
                    )
                })
            });
        if let Some((core_id, connection, token)) = snapshot {
            // ponytail: deployed nodes are IPv4; add native IPv6 echo when an IPv6 node is provisioned.
            let rtt = parse_server_endpoint(&connection.server)
                .ok()
                .and_then(|(host, _)| (host.as_str(), 0).to_socket_addrs().ok())
                .and_then(|mut addresses| {
                    addresses.find_map(|address| match address.ip() {
                        IpAddr::V4(address) => Some(address),
                        _ => None,
                    })
                })
                .and_then(probe_rtt);
            if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
                if runtime.status == "connected" && runtime.api_secret == core_id {
                    runtime.rtt_ms = rtt;
                    runtime.rtt_at = Instant::now();
                }
            }
            if last_core != core_id || last_load.elapsed() >= Duration::from_secs(15) {
                let sample = token
                    .and_then(|token| nodes_request(&token).ok())
                    .and_then(|nodes| {
                        nodes
                            .into_iter()
                            .find(|node| node.node_id == connection.node_id)
                    });
                if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
                    if runtime.status == "connected" && runtime.api_secret == core_id {
                        runtime.node_load_percent = sample
                            .as_ref()
                            .and_then(|node| node.cpu_percent)
                            .filter(|value| *value <= 100);
                        runtime.node_load_at =
                            sample.and_then(|node| node.cpu_sampled_at).unwrap_or(0);
                    }
                }
                last_core = core_id;
                last_load = Instant::now();
            }
        }
        thread::sleep(
            Duration::from_secs(2)
                .saturating_sub(started.elapsed())
                .max(Duration::from_millis(100)),
        );
    }
}

fn refresh_runtime(app: &AppHandle) {
    let (mut core, data_dir) = {
        let runtime_state = app.state::<Mutex<Runtime>>();
        let Ok(mut runtime) = runtime_state.lock() else {
            return;
        };
        (runtime.core.take(), runtime.data_dir.clone())
    };
    if let Some(mut process) = core.take() {
        let exit_status = match process.child.try_wait() {
            Ok(status) => status.map(|s| s.to_string()),
            Err(error) => Some(format!("Could not monitor VPN Core: {error}")),
        };
        if let Some(exit_status) = exit_status {
            let mut message = format!("VPN Core 已退出（{exit_status}），请重连");
            #[cfg(target_os = "windows")]
            {
                let stderr = process.finish_stderr();
                let report = format!("{exit_status}\n{stderr}");
                let _ = fs::write(data_dir.join("runtime/core-last-error.log"), report);
                if let Some(last_line) = stderr.lines().rev().find(|line| !line.trim().is_empty()) {
                    message = format!("VPN Core 已退出（{exit_status}）：{}", last_line.trim());
                }
            }
            #[cfg(target_os = "macos")]
            let _ = data_dir;
            let _ = process.prepare_stop();
            drop(process);
            if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
                reset_runtime_connection(&mut runtime);
                runtime.status = "error".into();
                runtime.error = message;
                if runtime.settings.mode == "strict" {
                    let _ = app.emit("strict-protection-ended", ());
                }
            }
            return;
        }
        let runtime_state = app.state::<Mutex<Runtime>>();
        if let Ok(mut runtime) = runtime_state.lock() {
            runtime.core = Some(process);
        };
    }

    let snapshot = {
        let runtime_state = app.state::<Mutex<Runtime>>();
        let Ok(runtime) = runtime_state.lock() else {
            return;
        };
        if runtime.status != "connected" || runtime.api_port == 0 {
            return;
        }
        (
            runtime.api_port,
            runtime.api_secret.clone(),
            runtime.traffic_download_total,
            runtime.traffic_upload_total,
            runtime.last_traffic,
        )
    };
    let response = Client::builder()
        .timeout(Duration::from_millis(450))
        .build()
        .ok()
        .and_then(|client| {
            client
                .get(format!("http://127.0.0.1:{}/connections", snapshot.0))
                .bearer_auth(&snapshot.1)
                .send()
                .ok()
        })
        .filter(|response| response.status().is_success())
        .and_then(|response| response.json::<Value>().ok());
    if let Some(response) = response {
        let download = response
            .get("downloadTotal")
            .and_then(Value::as_u64)
            .unwrap_or(snapshot.2);
        let upload = response
            .get("uploadTotal")
            .and_then(Value::as_u64)
            .unwrap_or(snapshot.3);
        let elapsed = snapshot.4.elapsed().as_secs_f64().max(0.25);
        if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
            if runtime.api_port != snapshot.0 || runtime.api_secret != snapshot.1 {
                return;
            }
            runtime.download_bps = ((download.saturating_sub(snapshot.2)) as f64 / elapsed) as u64;
            runtime.upload_bps = ((upload.saturating_sub(snapshot.3)) as f64 / elapsed) as u64;
            runtime.traffic_download_total = download;
            runtime.traffic_upload_total = upload;
            runtime.last_traffic = Instant::now();
        }
    }
}

fn commit_candidate_serialized(
    app: &AppHandle,
    current: Option<&Session>,
    old_settings: &Settings,
    candidate: Session,
    settings: Settings,
) -> Result<ClientState, String> {
    if let Some(old) = current {
        return apply_candidate_serialized(app, old, old_settings, candidate, settings);
    }
    let data_dir = app
        .state::<Mutex<Runtime>>()
        .lock()
        .map_err(|_| "state lock failed")?
        .data_dir
        .clone();
    persist_session_settings(&data_dir, None, &candidate, &settings)?;
    let runtime_state = app.state::<Mutex<Runtime>>();
    let mut runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
    if runtime.session.is_some() {
        return Err("账号状态已变化，请重试".into());
    }
    runtime.session = Some(candidate);
    runtime.settings = settings;
    runtime.migration_error.clear();
    Ok(runtime.state())
}

fn refresh_account_serialized(app: &AppHandle) -> Result<ClientState, String> {
    let (current, settings, data_dir, connected) = {
        let runtime_state = app.state::<Mutex<Runtime>>();
        let runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
        (
            runtime.session.clone().ok_or("请先登录")?,
            runtime.settings.clone(),
            runtime.data_dir.clone(),
            runtime.core.is_some(),
        )
    };
    let candidate = match refresh_candidate(
        &current,
        &settings.selected_node_id,
        &settings.known_node_configs,
    ) {
        Ok(candidate) => candidate,
        Err(AccountApiError::UpdateRequired) => {
            return Err(mark_update_required_serialized(app));
        }
        Err(AccountApiError::Other(error)) => {
            if let Ok(mut runtime) = app.state::<Mutex<Runtime>>().lock() {
                runtime.migration_error = error.clone();
            }
            return Err(error);
        }
    };
    let mut new_settings = settings.clone();
    remember_node(&mut new_settings, &candidate.connection);
    if let Some(error) = session_error(&candidate).map(str::to_string) {
        persist_session_settings(&data_dir, Some(&current), &candidate, &new_settings)?;
        if connected {
            stop_running_core(app)?;
        }
        let runtime_state = app.state::<Mutex<Runtime>>();
        let mut runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
        runtime.session = Some(candidate);
        runtime.settings = new_settings;
        reset_runtime_connection(&mut runtime);
        runtime.status = "error".into();
        runtime.error = error.clone();
        runtime.migration_error = error.clone();
        return Err(error);
    }
    apply_candidate_serialized(app, &current, &settings, candidate, new_settings)
}

fn select_node_serialized(app: &AppHandle, requested: &str) -> Result<ClientState, String> {
    let requested = requested.trim();
    if requested.is_empty() {
        return Err("请选择线路".into());
    }
    let (current, settings) = {
        let runtime_state = app.state::<Mutex<Runtime>>();
        let runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
        if runtime.update_required && runtime.core.is_some() {
            return Err(CLIENT_UPDATE_MESSAGE.into());
        }
        (
            runtime.session.clone().ok_or("请先登录")?,
            runtime.settings.clone(),
        )
    };
    let token = account_token(&current)?.to_string();
    let remote = account_api_serialized(app, node_config_request(&token, requested))?;
    let candidate =
        merge_node_connection(&current, requested, remote, &settings.known_node_configs)?;
    let mut new_settings = settings.clone();
    new_settings.selected_node_id = requested.to_string();
    remember_node(&mut new_settings, &candidate.connection);
    apply_candidate_serialized(app, &current, &settings, candidate, new_settings)
}

#[tauri::command]
async fn get_state(app: AppHandle) -> Result<ClientState, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let gate = app.state::<LifecycleGate>();
        {
            let runtime_state = app.state::<Mutex<Runtime>>();
            let mut runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
            if !runtime.session_load_error.is_empty() {
                match load_session(&runtime.data_dir) {
                    Ok(session) => {
                        if let Some(session) = session.as_ref() {
                            remember_node(&mut runtime.settings, &session.connection);
                        }
                        runtime.session = session;
                        runtime.session_load_error.clear();
                    }
                    Err(error) => return Err(error),
                }
            }
        }
        if let Ok(_guard) = gate.0.try_lock() {
            refresh_runtime(&app);
        }
        Ok(app
            .state::<Mutex<Runtime>>()
            .lock()
            .map_err(|_| "state lock failed")?
            .state())
    })
    .await
    .map_err(|error| error.to_string())?
}

#[cfg(target_os = "windows")]
fn open_official_download(url: &str) -> Result<(), String> {
    Command::new("rundll32.exe")
        .args(["url.dll,FileProtocolHandler", url])
        .creation_flags(0x08000000)
        .spawn()
        .map(|_| ())
        .map_err(|error| format!("无法打开系统浏览器：{error}"))
}

#[cfg(target_os = "macos")]
fn open_official_download(url: &str) -> Result<(), String> {
    Command::new("open")
        .arg(url)
        .spawn()
        .map(|_| ())
        .map_err(|error| format!("无法打开系统浏览器：{error}"))
}

#[tauri::command]
fn open_portal(register: Option<bool>) -> Result<(), String> {
    open_official_download(if register.unwrap_or(false) {
        "https://download.samutcheck.pro/portal#register"
    } else {
        "https://download.samutcheck.pro/portal"
    })
}

#[tauri::command]
fn open_update_download(app: AppHandle) -> Result<(), String> {
    let url = app
        .state::<Mutex<Runtime>>()
        .lock()
        .map_err(|_| "state lock failed")?
        .update_notice
        .as_ref()
        .map(|notice| notice.url.clone())
        .unwrap_or_else(|| format!("https://{DOWNLOAD_HOST}/"));
    if !valid_download_url(&url) {
        return Err("更新下载地址无效".into());
    }
    open_official_download(&url)
}

#[tauri::command]
fn dismiss_update(app: AppHandle) -> Result<ClientState, String> {
    let runtime_state = app.state::<Mutex<Runtime>>();
    let mut runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
    if runtime.update_required
        || runtime
            .update_notice
            .as_ref()
            .is_some_and(|notice| notice.mandatory)
    {
        return Err(CLIENT_UPDATE_MESSAGE.into());
    }
    runtime.update_notice = None;
    Ok(runtime.state())
}

#[tauri::command]
fn refresh_account(app: AppHandle) -> Result<ClientState, String> {
    let gate = app.state::<LifecycleGate>();
    let _guard = gate.0.lock().map_err(|_| "lifecycle lock failed")?;
    refresh_account_serialized(&app)
}

#[tauri::command]
fn login_account(
    identity: String,
    password: String,
    app: AppHandle,
) -> Result<ClientState, String> {
    let gate = app.state::<LifecycleGate>();
    let _guard = gate.0.lock().map_err(|_| "lifecycle lock failed")?;
    let (current, mut settings, data_dir) = {
        let runtime_state = app.state::<Mutex<Runtime>>();
        let runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
        (
            runtime.session.clone(),
            runtime.settings.clone(),
            runtime.data_dir.clone(),
        )
    };
    let authenticated_current = current
        .as_ref()
        .filter(|session| !account_login_required(session));
    let (device_id, auth) = match authenticated_current {
        Some(session) => (settings.device_id.clone(), session.connection.auth.clone()),
        None => {
            settings.selected_node_id.clear();
            settings.known_node_configs.clear();
            let credentials = pending_credentials(&data_dir, &mut settings)?;
            let runtime_state = app.state::<Mutex<Runtime>>();
            runtime_state
                .lock()
                .map_err(|_| "state lock failed")?
                .settings = settings.clone();
            credentials
        }
    };
    let response =
        account_api_serialized(&app, login_request(&identity, &password, &device_id, &auth))?;
    let candidate = merge_v2(
        authenticated_current,
        &auth,
        response,
        &settings.selected_node_id,
        &settings.known_node_configs,
    )?;
    let candidate = account_api_serialized(
        &app,
        resolve_selected_connection(
            candidate,
            &settings.selected_node_id,
            &settings.known_node_configs,
        ),
    )?;
    if let Some(error) = session_error(&candidate) {
        return Err(error.into());
    }
    let mut new_settings = settings.clone();
    remember_node(&mut new_settings, &candidate.connection);
    let result =
        commit_candidate_serialized(&app, current.as_ref(), &settings, candidate, new_settings)?;
    clear_pending_auth(&data_dir);
    Ok(result)
}

#[tauri::command]
async fn list_nodes(app: AppHandle) -> Result<Vec<NodeEntry>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let token = {
            let runtime_state = app.state::<Mutex<Runtime>>();
            let runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
            account_token(runtime.session.as_ref().ok_or("请先登录")?)?.to_string()
        };
        account_api_concurrent(&app, nodes_request(&token))
    })
    .await
    .map_err(|error| error.to_string())?
}

#[tauri::command]
async fn connect(app: AppHandle) -> Result<ClientState, String> {
    tauri::async_runtime::spawn_blocking(move || start_connect(app))
        .await
        .map_err(|error| error.to_string())?
}

#[tauri::command]
async fn disconnect(app: AppHandle) -> Result<ClientState, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let gate = app.state::<LifecycleGate>();
        let _guard = gate.0.lock().map_err(|_| "lifecycle lock failed")?;
        disconnect_serialized(&app)
    })
    .await
    .map_err(|error| error.to_string())?
}

#[tauri::command]
async fn select_node(node_id: String, app: AppHandle) -> Result<ClientState, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let gate = app.state::<LifecycleGate>();
        let _guard = gate.0.lock().map_err(|_| "lifecycle lock failed")?;
        select_node_serialized(&app, &node_id)
    })
    .await
    .map_err(|error| error.to_string())?
}

fn set_mode_impl(app: &AppHandle, mode: String) -> Result<ClientState, String> {
    let gate = app.state::<LifecycleGate>();
    let _guard = gate.0.lock().map_err(|_| "lifecycle lock failed")?;
    if mode != "rule" && mode != "global" && mode != "strict" {
        return Err("无效的代理模式".into());
    }
    let (old_settings, data_dir, connected, api_port, api_secret, status) = {
        let runtime_state = app.state::<Mutex<Runtime>>();
        let runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
        (
            runtime.settings.clone(),
            runtime.data_dir.clone(),
            runtime.status == "connected",
            runtime.api_port,
            runtime.api_secret.clone(),
            runtime.status.clone(),
        )
    };
    if connection_is_pending(&status) {
        return Err("连接完成后再切换模式".into());
    }
    if mode == old_settings.mode {
        return Ok(app
            .state::<Mutex<Runtime>>()
            .lock()
            .map_err(|_| "state lock failed")?
            .state());
    }
    if connected && (mode == "strict" || old_settings.mode == "strict") {
        stop_running_core(app)?;
        set_status(app, "stopped");
        let mut settings = old_settings.clone();
        settings.mode = mode;
        store_settings(&data_dir, &settings)?;
        app.state::<Mutex<Runtime>>()
            .lock()
            .map_err(|_| "state lock failed")?
            .settings = settings;
        return connect_serialized(app);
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
    let patch_mode = |value: &str| -> Result<(), String> {
        Client::builder()
            .timeout(Duration::from_secs(2))
            .build()
            .map_err(|error| error.to_string())?
            .patch(format!("http://127.0.0.1:{api_port}/configs"))
            .bearer_auth(&api_secret)
            .json(&json!({"mode": if value == "global" {"Global"} else {"Rule"}}))
            .send()
            .and_then(|response| response.error_for_status())
            .map(|_| ())
            .map_err(|_| "模式切换失败".to_string())
    };
    if connected {
        patch_mode(&mode)?;
    }
    let mut new_settings = old_settings.clone();
    new_settings.mode = mode;
    if let Err(error) = store_settings(&data_dir, &new_settings) {
        if connected {
            let _ = patch_mode(&old_settings.mode);
        }
        return Err(error);
    }
    let runtime_state = app.state::<Mutex<Runtime>>();
    let mut runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
    runtime.settings = new_settings;
    Ok(runtime.state())
}

#[tauri::command]
async fn set_mode(mode: String, app: AppHandle) -> Result<ClientState, String> {
    tauri::async_runtime::spawn_blocking(move || set_mode_impl(&app, mode))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
fn logout(app: AppHandle) -> Result<ClientState, String> {
    let gate = app.state::<LifecycleGate>();
    let _guard = gate.0.lock().map_err(|_| "lifecycle lock failed")?;
    disconnect_serialized(&app)?;
    let (data_dir, mut settings) = {
        let runtime = app.state::<Mutex<Runtime>>();
        let runtime = runtime.lock().map_err(|_| "state lock failed")?;
        (runtime.data_dir.clone(), runtime.settings.clone())
    };
    settings.selected_node_id.clear();
    settings.known_node_configs.clear();
    store_settings(&data_dir, &settings)?;
    clear_stored_session(&data_dir)?;
    clear_pending_auth(&data_dir);
    let runtime_state = app.state::<Mutex<Runtime>>();
    let mut runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
    runtime.session = None;
    runtime.settings = settings;
    runtime.migration_error.clear();
    runtime.error.clear();
    runtime.status = "stopped".into();
    Ok(runtime.state())
}

#[tauri::command]
fn get_macos_preferences(app: AppHandle) -> Result<Option<MacPreferences>, String> {
    #[cfg(target_os = "macos")]
    {
        use tauri_plugin_autostart::ManagerExt;
        let show_dock = app
            .state::<Mutex<Runtime>>()
            .lock()
            .map_err(|_| "state lock failed")?
            .settings
            .show_dock;
        Ok(Some(MacPreferences {
            show_dock,
            launch_at_login: app.autolaunch().is_enabled().map_err(|e| e.to_string())?,
        }))
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = app;
        Ok(None)
    }
}

#[tauri::command]
async fn set_macos_preference(
    name: MacPreference,
    enabled: bool,
    app: AppHandle,
) -> Result<Option<MacPreferences>, String> {
    tauri::async_runtime::spawn_blocking(move || {
        #[cfg(target_os = "macos")]
        {
            use tauri_plugin_autostart::ManagerExt;
            let gate = app.state::<LifecycleGate>();
            let _guard = gate.0.lock().map_err(|_| "lifecycle lock failed")?;
            match name {
                MacPreference::ShowDock => {
                    let runtime_state = app.state::<Mutex<Runtime>>();
                    let mut runtime = runtime_state.lock().map_err(|_| "state lock failed")?;
                    let mut settings = runtime.settings.clone();
                    settings.show_dock = enabled;
                    app.set_dock_visibility(enabled)
                        .map_err(|e| e.to_string())?;
                    if let Err(error) = store_settings(&runtime.data_dir, &settings) {
                        let _ = app.set_dock_visibility(runtime.settings.show_dock);
                        return Err(error);
                    }
                    runtime.settings = settings;
                }
                MacPreference::LaunchAtLogin => {
                    if enabled {
                        let path = std::env::current_exe()
                            .map_err(|e| e.to_string())?
                            .canonicalize()
                            .map_err(|e| e.to_string())?;
                        let text = path.to_str().ok_or("Unsupported application path")?;
                        // LaunchAgent XML in the upstream plugin does not escape executable paths.
                        if !path.starts_with("/Applications")
                            || !text.contains(".app/Contents/MacOS/")
                            || text.contains(['&', '<', '>'])
                        {
                            return Err(
                                "Move the app to /Applications before enabling launch at login."
                                    .into(),
                            );
                        }
                        app.autolaunch().enable().map_err(|e| e.to_string())?;
                    } else {
                        app.autolaunch().disable().map_err(|e| e.to_string())?;
                    }
                }
            }
            get_macos_preferences(app.clone())
        }
        #[cfg(not(target_os = "macos"))]
        {
            let _ = (name, enabled, app);
            Err("This setting is available on macOS only.".into())
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    #[cfg(target_os = "macos")]
    if std::env::args().nth(1).as_deref() == Some("--proxy-helper") {
        let args: Vec<String> = std::env::args().collect();
        let result = if args.len() == 4 {
            args[3]
                .parse::<u32>()
                .map_err(|_| "Invalid helper user".to_string())
                .and_then(|uid| proxy_helper::run(&args[2], uid))
        } else {
            Err("Invalid proxy helper arguments".into())
        };
        if let Err(error) = result {
            eprintln!("{error}");
            std::process::exit(1);
        }
        return;
    }
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
                let _ = window.set_focus();
            }
        }))
        .setup(|app| {
            #[cfg(target_os = "macos")]
            app.handle().plugin(
                tauri_plugin_autostart::Builder::new()
                    .app_name("win.niin.sam.hysteria2")
                    .build(),
            )?;
            let data_dir = app.path().app_data_dir()?;
            app.manage(Mutex::new(
                Runtime::load(data_dir).map_err(std::io::Error::other)?,
            ));
            app.manage(LifecycleGate(Mutex::new(())));
            app.manage(ProfileRefreshGate(Mutex::new(())));
            app.manage(ExitApproval(std::sync::atomic::AtomicBool::new(false)));
            #[cfg(target_os = "macos")]
            {
                let show_dock = app
                    .state::<Mutex<Runtime>>()
                    .lock()
                    .unwrap()
                    .settings
                    .show_dock;
                app.set_dock_visibility(show_dock);
            }
            let account_app = app.handle().clone();
            thread::spawn(move || profile_refresh_loop(account_app));
            let update_app = app.handle().clone();
            thread::spawn(move || update_check_loop(update_app));
            let telemetry_app = app.handle().clone();
            thread::spawn(move || telemetry_loop(telemetry_app));
            Ok(())
        })
        .on_window_event(|window, event| match event {
            WindowEvent::CloseRequested { api, .. } if strict_exit_warning(window.app_handle()) => {
                api.prevent_close();
                request_strict_exit(window.app_handle());
            }
            WindowEvent::Focused(true) => {
                let app = window.app_handle().clone();
                thread::spawn(move || refresh_profile_quiet(&app));
            }
            _ => {}
        })
        .invoke_handler(tauri::generate_handler![
            get_state,
            refresh_account,
            login_account,
            list_nodes,
            open_update_download,
            open_portal,
            dismiss_update,
            connect,
            disconnect,
            select_node,
            set_mode,
            get_macos_preferences,
            set_macos_preference,
            confirm_exit,
            logout
        ])
        .build(tauri::generate_context!())
        .expect("error while building Tauri application");
    app.run(|app, event| {
        #[cfg(target_os = "macos")]
        if let RunEvent::Reopen { .. } = event {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
        }
        if let RunEvent::ExitRequested { api, .. } = event {
            if !app
                .state::<ExitApproval>()
                .0
                .swap(false, std::sync::atomic::Ordering::SeqCst)
                && strict_exit_warning(app)
            {
                api.prevent_exit();
                request_strict_exit(app);
                return;
            }
            let gate = app.state::<LifecycleGate>();
            let stopped = gate
                .0
                .lock()
                .map(|_guard| stop_for_exit_serialized(app))
                .unwrap_or(false);
            if !stopped {
                api.prevent_exit();
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.show();
                    let _ = window.set_focus();
                }
                let _ = app.emit("runtime-updated", "error");
            }
            #[cfg(target_os = "macos")]
            if stopped {
                proxy_helper::shutdown();
            }
        }
    });
}

#[cfg(test)]
mod tests {
    #[test]
    fn rtt_parser_rejects_errors_and_non_finite_values() {
        assert_eq!(
            super::parse_ping_rtt("64 bytes from 127.0.0.1: icmp_seq=0 ttl=64 time=0.123 ms"),
            Some(0)
        );
        assert_eq!(super::parse_ping_rtt("64 bytes: time=63.7 ms"), Some(64));
        for value in [
            "Request timeout",
            "time=NaN ms",
            "time=-1 ms",
            "time=1001 ms",
        ] {
            assert_eq!(super::parse_ping_rtt(value), None);
        }
    }

    #[test]
    fn native_rtt_loopback() {
        assert!(
            super::probe_rtt(std::net::Ipv4Addr::LOCALHOST).is_some(),
            "Native ICMP probe must receive a loopback reply"
        );
    }

    use super::*;

    fn test_session(auth: &str) -> Session {
        Session {
            account: Account {
                display_name: "sam #0001".into(),
            },
            subscription: Subscription {
                used_bytes: 0,
                quota_bytes: 200 * 1024 * 1024 * 1024,
                period_start: String::new(),
                period_end: String::new(),
                period_end_ts: 0,
            },
            connection: Connection {
                server: "168.93.198.4:17729-17749".into(),
                auth: auth.into(),
                tls: Tls {
                    sni: "hy2.localhost.gs.cn".into(),
                },
                node_id: String::new(),
                config_version: 0,
            },
            account_session: None,
            migration: Migration::default(),
            access: Access::default(),
        }
    }

    fn versioned_session(auth: &str, node_id: &str, version: u64) -> Session {
        let mut session = test_session(auth);
        session.connection.node_id = node_id.into();
        session.connection.config_version = version;
        session.account_session = Some(AccountSession {
            token: "account-token".into(),
            expires_at: "future".into(),
        });
        session
    }

    fn known_config(version: u64, server: &str, sni: &str) -> KnownNodeConfig {
        KnownNodeConfig {
            config_version: version,
            server: server.into(),
            sni: sni.into(),
        }
    }

    fn release_manifest(
        version: &str,
        minimum_supported: &str,
        mandatory: bool,
        url: &str,
    ) -> Vec<u8> {
        serde_json::to_vec(&json!({
            "schemaVersion": 1,
            "publishedAt": "2026-08-27T00:00:00Z",
            "platforms": {
                "windows-x64": {
                    "version": version,
                    "minimumSupported": minimum_supported,
                    "mandatory": mandatory,
                    "url": url,
                    "sha256": "a".repeat(64),
                    "notes": "Windows release"
                },
                "android-arm64": {
                    "version": "0.2.4",
                    "versionCode": 9,
                    "minimumSupported": "0.2.3",
                    "mandatory": false,
                    "url": "https://download.samutcheck.pro/files/Sam-Hysteria-0.2.4-arm64.apk",
                    "sha256": "b".repeat(64),
                    "notes": "Android release"
                },
                "macos-universal": {
                    "version": version,
                    "minimumSupported": minimum_supported,
                    "mandatory": mandatory,
                    "url": url,
                    "sha256": "c".repeat(64),
                    "notes": "macOS release"
                }
            }
        }))
        .unwrap()
    }

    fn update_required_server(request_count: usize) -> (String, thread::JoinHandle<Vec<String>>) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let server = thread::spawn(move || {
            let mut requests = Vec::with_capacity(request_count);
            for _ in 0..request_count {
                let (mut stream, _) = listener.accept().unwrap();
                let mut buffer = [0u8; 8192];
                let count = stream.read(&mut buffer).unwrap();
                requests.push(String::from_utf8_lossy(&buffer[..count]).into_owned());
                let body = r#"{"error":"client_update_required","minimum_version":"0.2.4"}"#;
                let response = format!(
                    "HTTP/1.1 426 Upgrade Required\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                    body.len()
                );
                stream.write_all(response.as_bytes()).unwrap();
            }
            requests
        });
        (format!("http://{address}"), server)
    }

    #[test]
    fn legacy_settings_keep_device_id_and_default_node_fields() {
        let settings: Settings =
            serde_json::from_str(r#"{"device_id":"legacy-device","mode":"rule","tip_seen":true}"#)
                .unwrap();
        assert_eq!(settings.device_id, "legacy-device");
        assert!(settings.selected_node_id.is_empty());
        assert!(settings.known_node_configs.is_empty());
        assert!(settings.show_dock);
    }

    #[test]
    fn selected_node_survives_settings_serialization() {
        let mut known = BTreeMap::new();
        known.insert(
            "my-prem".into(),
            known_config(10, "my.example:17744", "my.example"),
        );
        let settings = Settings {
            device_id: "device".into(),
            mode: "rule".into(),
            tip_seen: true,
            selected_node_id: "my-prem".into(),
            known_node_configs: known,
            show_dock: false,
        };
        let restored: Settings =
            serde_json::from_slice(&serde_json::to_vec(&settings).unwrap()).unwrap();
        assert_eq!(restored.selected_node_id, "my-prem");
        assert_eq!(restored.known_node_configs["my-prem"].config_version, 10);
        assert!(!restored.show_dock);
    }

    #[test]
    fn node_versions_are_scoped_by_node() {
        let mut known = BTreeMap::new();
        known.insert(
            "my-prem".into(),
            known_config(10, "my.example:17744", "my.example"),
        );
        assert!(
            validate_known_node(&known, "hk-prem", 2, "hk.example:17744", "hk.example").is_ok()
        );
        assert!(
            validate_known_node(&known, "my-prem", 9, "my.example:17744", "my.example").is_err()
        );
        assert!(
            validate_known_node(&known, "my-prem", 10, "changed.example:17744", "my.example")
                .is_err()
        );
    }

    #[test]
    fn profile_default_cannot_replace_selected_node() {
        let mut old = versioned_session("local-auth", "my-prem", 10);
        old.connection.server = "my.example:17744".into();
        old.connection.tls.sni = "my.example".into();
        let response: V2Payload = serde_json::from_value(json!({
            "account": {"display_name": "sam #0001"},
            "subscription": {"used_bytes": 3, "quota_bytes": 9, "period_start": "a", "period_end": "b"},
            "access": {"allowed": true, "reason": null},
            "connection": {"server": "hk.example:17744", "tls": {"sni": "hk.example"}, "node_id": "hk-prem", "config_version": 2},
            "session": {"token": "new-token", "expires_at": "future"},
            "migration": {"claimed": true, "can_auto_claim": false}
        }))
        .unwrap();
        let mut known = BTreeMap::new();
        known.insert(
            "my-prem".into(),
            known_config(10, "my.example:17744", "my.example"),
        );
        let merged = merge_v2(Some(&old), "local-auth", response, "my-prem", &known).unwrap();
        assert_eq!(merged.connection.node_id, "my-prem");
        assert_eq!(merged.connection.server, "my.example:17744");
        assert_eq!(merged.connection.auth, "local-auth");
        assert_eq!(merged.account.display_name, "sam #0001");
    }

    #[test]
    fn node_config_must_match_request_and_keeps_local_auth() {
        let old = versioned_session("device-only-secret", "my-prem", 10);
        let mismatched = RemoteConnection {
            server: "hk.example:17744".into(),
            tls: Tls {
                sni: "hk.example".into(),
            },
            node_id: "jp-prem".into(),
            config_version: 2,
        };
        assert!(merge_node_connection(&old, "hk-prem", mismatched, &BTreeMap::new()).is_err());
        let matched = RemoteConnection {
            server: "hk.example:17744".into(),
            tls: Tls {
                sni: "hk.example".into(),
            },
            node_id: "hk-prem".into(),
            config_version: 2,
        };
        let merged = merge_node_connection(&old, "hk-prem", matched, &BTreeMap::new()).unwrap();
        assert_eq!(merged.connection.auth, "device-only-secret");
        assert_eq!(merged.connection.node_id, "hk-prem");
    }

    #[test]
    fn local_ready_probe_requires_authenticated_success() {
        fn serve(
            secret: &str,
            release: Option<std::sync::mpsc::Receiver<()>>,
        ) -> (u16, thread::JoinHandle<()>) {
            let listener = TcpListener::bind("127.0.0.1:0").unwrap();
            let port = listener.local_addr().unwrap().port();
            let secret = secret.to_lowercase();
            let server = thread::spawn(move || {
                let (mut stream, _) = listener.accept().unwrap();
                let mut request = [0u8; 2048];
                let count = stream.read(&mut request).unwrap_or(0);
                if let Some(release) = release {
                    let _ = release.recv_timeout(Duration::from_secs(5));
                }
                let request = String::from_utf8_lossy(&request[..count]).to_lowercase();
                let status = if request.contains(&format!("authorization: bearer {secret}")) {
                    "200 OK"
                } else {
                    "401 Unauthorized"
                };
                let _ = stream.write_all(
                    format!("HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                        .as_bytes(),
                );
            });
            (port, server)
        }

        let client = Client::builder()
            .timeout(Duration::from_millis(250))
            .build()
            .unwrap();
        let (port, server) = serve("ready-secret", None);
        assert!(local_api_ready(&client, port, "ready-secret"));
        server.join().unwrap();

        let (port, server) = serve("expected-secret", None);
        assert!(!local_api_ready(&client, port, "wrong-secret"));
        server.join().unwrap();

        let short_client = Client::builder()
            .timeout(Duration::from_millis(20))
            .build()
            .unwrap();
        let (release, stalled) = std::sync::mpsc::channel();
        let (port, server) = serve("ready-secret", Some(stalled));
        let ready = local_api_ready(&short_client, port, "ready-secret");
        let _ = release.send(());
        server.join().unwrap();
        assert!(!ready);
    }

    #[test]
    fn switch_failure_messages_have_one_restore_attempt() {
        assert_eq!(
            restored_switch_error("target failed"),
            "切换失败，已恢复原线路：target failed"
        );
        let failed = unrecoverable_switch_error("target failed", "old failed");
        assert!(failed.contains("target failed"));
        assert!(failed.contains("old failed"));
        assert!(!failed.contains("第三"));
    }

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
    fn legacy_session_fixture_keeps_hy2_credential() {
        let legacy = r#"{
            "account":{"display_name":"legacy #0001"},
            "subscription":{"used_bytes":1,"quota_bytes":2,"period_start":"a","period_end":"b"},
            "connection":{"server":"168.93.198.4:17729-17749","auth":"legacy-secret","tls":{"sni":"hy2.localhost.gs.cn"}}
        }"#;
        let session: Session = serde_json::from_str(legacy).unwrap();
        assert_eq!(session.connection.auth, "legacy-secret");
        assert_eq!(session.connection.config_version, 0);
        assert!(session.account_session.is_none());
        assert!(!session.migration.claimed);
        assert!(session.access.allowed);
    }

    #[test]
    fn v2_profile_merges_local_credential_and_new_node() {
        let mut old = test_session("local-only-secret");
        old.connection.config_version = 10; // legacy /v1 versions were not node versions
        let response: V2Payload = serde_json::from_value(json!({
            "account": {"display_name": "sam #0001"},
            "subscription": {"used_bytes": 3, "quota_bytes": 9, "period_start": "a", "period_end": "b"},
            "access": {"allowed": true, "reason": null},
            "connection": {"server": "108.165.155.107:17744", "tls": {"sni": "retard.asia"}, "node_id": "hk-prem", "config_version": 9},
            "session": {"token": "opaque-session-token", "expires_at": "future"},
            "migration": {"claimed": false, "can_auto_claim": true}
        }))
        .unwrap();
        let merged = merge_v2(
            Some(&old),
            &old.connection.auth,
            response,
            "",
            &BTreeMap::new(),
        )
        .unwrap();
        assert_eq!(merged.connection.auth, "local-only-secret");
        assert_eq!(merged.connection.server, "108.165.155.107:17744");
        assert_eq!(merged.connection.config_version, 9);
        assert_eq!(
            merged.account_session.unwrap().token,
            "opaque-session-token"
        );
        assert!(merged.migration.can_auto_claim);
    }

    #[test]
    fn account_http_failures_do_not_touch_legacy_session() {
        fn request(
            status: &str,
            body: &str,
            delay: Duration,
            timeout: Duration,
        ) -> Result<V2Payload, AccountApiError> {
            let listener = TcpListener::bind("127.0.0.1:0").unwrap();
            let address = listener.local_addr().unwrap();
            let status = status.to_string();
            let body = body.as_bytes().to_vec();
            let server = thread::spawn(move || {
                let (mut stream, _) = listener.accept().unwrap();
                let mut request = [0u8; 1024];
                let _ = stream.read(&mut request);
                thread::sleep(delay);
                let response = format!(
                    "HTTP/1.1 {status}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                    body.len()
                );
                let _ = stream.write_all(response.as_bytes());
                let _ = stream.write_all(&body);
            });
            let client = Client::builder().timeout(timeout).build().unwrap();
            let result = v2_response(client.get(format!("http://{address}/")));
            server.join().unwrap();
            result
        }

        let legacy = test_session("still-present");
        let unauthorized = request(
            "401 Unauthorized",
            r#"{"error":"authentication failed"}"#,
            Duration::ZERO,
            Duration::from_secs(1),
        );
        assert!(matches!(
            unauthorized,
            Err(AccountApiError::Other(message)) if message == ACCOUNT_AUTH_ERROR
        ));
        let timeout = request(
            "200 OK",
            "{}",
            Duration::from_millis(100),
            Duration::from_millis(20),
        );
        assert!(matches!(
            timeout,
            Err(AccountApiError::Other(message)) if message.contains("旧连接已保留")
        ));
        assert!(matches!(
            request(
                "426 Upgrade Required",
                r#"{"error":"client_update_required","minimum_version":"0.2.3"}"#,
                Duration::ZERO,
                Duration::from_secs(1),
            ),
            Err(AccountApiError::UpdateRequired)
        ));
        assert_eq!(legacy.connection.auth, "still-present");
    }

    #[test]
    fn node_endpoints_send_version_and_preserve_update_required() {
        let (base_url, server) = update_required_server(2);
        assert!(matches!(
            nodes_request_at(&base_url, "token"),
            Err(AccountApiError::UpdateRequired)
        ));
        assert!(matches!(
            node_config_request_at(&base_url, "token", "hk-prem"),
            Err(AccountApiError::UpdateRequired)
        ));
        for request in server.join().unwrap() {
            let request = request.to_ascii_lowercase();
            assert!(request.contains(&format!(
                "x-sam-client-version: {}",
                env!("CARGO_PKG_VERSION")
            )));
        }
    }

    #[test]
    fn update_required_marker_survives_same_build_and_clears_for_new_build() {
        let root =
            std::env::temp_dir().join(format!("sam-update-marker-{}", random_hex(8).unwrap()));
        fs::create_dir(&root).unwrap();
        store_update_required_marker(&root).unwrap();
        assert!(load_update_required_marker_for_version(
            &root,
            env!("CARGO_PKG_VERSION")
        ));
        assert!(root.join(UPDATE_REQUIRED_MARKER).exists());
        assert!(!load_update_required_marker_for_version(&root, "99.0.0"));
        assert!(!root.join(UPDATE_REQUIRED_MARKER).exists());
        fs::remove_dir(root).unwrap();
    }

    #[test]
    fn mandatory_update_action_survives_restart() {
        let root =
            std::env::temp_dir().join(format!("sam-update-notice-{}", random_hex(8).unwrap()));
        fs::create_dir(&root).unwrap();
        let notice = UpdateNotice {
            version: "99.0.0".into(),
            mandatory: true,
            notes: "Required release".into(),
            url: "https://download.samutcheck.pro/files/update.exe".into(),
        };
        store_update_notice(&root, &notice).unwrap();
        assert_eq!(load_stored_update_notice(&root), Some(notice));
        fs::remove_file(root.join(UPDATE_NOTICE_MARKER)).unwrap();
        fs::remove_dir(root).unwrap();
    }

    #[test]
    fn release_manifest_selects_optional_and_mandatory_windows_updates() {
        let optional = parse_release_update(
            &release_manifest(
                "0.2.5",
                "0.2.0",
                false,
                "https://download.samutcheck.pro/files/Sam-Hysteria2-Windows-0.2.5-x64.exe",
            ),
            "0.2.4",
        )
        .unwrap()
        .unwrap();
        assert_eq!(optional.version, "0.2.5");
        assert!(!optional.mandatory);

        let below_minimum = parse_release_update(
            &release_manifest(
                "0.2.5",
                "0.2.4",
                false,
                "https://download.samutcheck.pro/files/Sam-Hysteria2-Windows-0.2.5-x64.exe",
            ),
            "0.2.3",
        )
        .unwrap()
        .unwrap();
        assert!(below_minimum.mandatory);
        assert!(parse_release_update(
            &release_manifest(
                "0.2.4",
                "0.2.0",
                false,
                "https://download.samutcheck.pro/files/Sam-Hysteria2-Windows-0.2.4-x64.exe",
            ),
            "0.2.4"
        )
        .unwrap()
        .is_none());
    }

    #[test]
    fn release_manifest_rejects_unknown_fields_hashes_and_other_hosts() {
        let mut unknown: Value = serde_json::from_slice(&release_manifest(
            "0.2.5",
            "0.2.0",
            false,
            "https://download.samutcheck.pro/files/update.exe",
        ))
        .unwrap();
        unknown["unexpected"] = json!(true);
        assert!(parse_release_update(&serde_json::to_vec(&unknown).unwrap(), "0.2.4").is_err());

        let evil = release_manifest(
            "0.2.5",
            "0.2.0",
            false,
            "https://download.samutcheck.pro.evil.example/update.exe",
        );
        assert!(parse_release_update(&evil, "0.2.4").is_err());

        let mut uppercase: Value = serde_json::from_slice(&release_manifest(
            "0.2.5",
            "0.2.0",
            false,
            "https://download.samutcheck.pro/files/update.exe",
        ))
        .unwrap();
        uppercase["platforms"]["windows-x64"]["sha256"] = json!("A".repeat(64));
        assert!(parse_release_update(&serde_json::to_vec(&uppercase).unwrap(), "0.2.4").is_err());

        let mut bad_date: Value = serde_json::from_slice(&release_manifest(
            "0.2.5",
            "0.2.0",
            false,
            "https://download.samutcheck.pro/files/update.exe",
        ))
        .unwrap();
        bad_date["publishedAt"] = json!("2026-02-31T00:00:00Z");
        assert!(parse_release_update(&serde_json::to_vec(&bad_date).unwrap(), "0.2.4").is_err());
    }

    #[test]
    fn release_manifest_selects_the_running_desktop_platform() {
        let mut manifest: Value = serde_json::from_slice(&release_manifest(
            "0.2.13",
            "0.2.3",
            false,
            "https://download.samutcheck.pro/files/windows.exe",
        ))
        .unwrap();
        manifest["platforms"]["macos-universal"]["url"] =
            json!("https://download.samutcheck.pro/files/mac.dmg");
        let notice = parse_release_update(&serde_json::to_vec(&manifest).unwrap(), "0.2.12")
            .unwrap()
            .unwrap();
        assert!(notice.url.ends_with(if PLATFORM == "macos" {
            "mac.dmg"
        } else {
            "windows.exe"
        }));
    }

    #[test]
    fn update_checks_are_limited_to_once_per_day() {
        assert!(update_check_due(None, 100));
        assert!(!update_check_due(Some(100), 100 + 86_399));
        assert!(update_check_due(Some(100), 100 + 86_400));
        assert!(update_check_due(Some(200), 100));
    }

    #[test]
    fn successful_profile_refresh_clears_only_stale_errors() {
        let mut error = "本月流量已用完".to_string();
        clear_stale_profile_error(Some("本月流量已用完"), false, &mut error);
        assert!(error.is_empty());
        error = "VPN Core 已退出，请重连".into();
        clear_stale_profile_error(Some("本月流量已用完"), false, &mut error);
        assert_eq!(error, "VPN Core 已退出，请重连");
        error = CLIENT_UPDATE_MESSAGE.into();
        clear_stale_profile_error(Some(CLIENT_UPDATE_MESSAGE), true, &mut error);
        assert_eq!(error, CLIENT_UPDATE_MESSAGE);
    }

    #[cfg(target_os = "windows")]
    #[test]
    fn failed_job_setup_reaps_spawned_child() {
        let mut child = Command::new("ping.exe")
            .args(["-t", "127.0.0.1"])
            .creation_flags(0x08000000)
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .unwrap();
        let result: Result<(), String> =
            setup_spawned_child(&mut child, |_| Err("forced job failure".into()));
        assert_eq!(result, Err("forced job failure".into()));
        assert!(child.try_wait().unwrap().is_some());
    }

    #[cfg(target_os = "windows")]
    #[test]
    fn session_replacement_is_atomic_and_save_failure_keeps_old() {
        let root =
            std::env::temp_dir().join(format!("sam-session-test-{}", random_hex(8).unwrap()));
        fs::create_dir(&root).unwrap();
        let old = test_session("old-auth");
        store_session(&root, &old).unwrap();
        let mut current = Some(old.clone());
        let mut replacement = old.clone();
        replacement.connection.auth = "new-auth".into();
        persist_session(&root, &mut current, replacement).unwrap();
        assert_eq!(
            load_session(&root).unwrap().unwrap().connection.auth,
            "new-auth"
        );
        assert!(fs::read_dir(&root).unwrap().all(|entry| !entry
            .unwrap()
            .file_name()
            .to_string_lossy()
            .ends_with(".tmp")));

        let not_directory = root.join("not-a-directory");
        fs::write(&not_directory, b"x").unwrap();
        let mut failed = current.clone();
        let mut candidate = old;
        candidate.connection.auth = "must-not-win".into();
        assert!(persist_session(&not_directory, &mut failed, candidate).is_err());
        assert_eq!(failed.unwrap().connection.auth, "new-auth");

        fs::remove_file(not_directory).unwrap();
        fs::remove_file(root.join("session.bin")).unwrap();
        fs::remove_dir(root).unwrap();
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn mac_session_survives_without_keychain_access() {
        let root =
            std::env::temp_dir().join(format!("sam-session-test-{}", random_hex(8).unwrap()));
        fs::create_dir(&root).unwrap();
        let session = test_session("local-fallback");
        atomic_private_write(
            &root.join("session.json"),
            &serde_json::to_vec(&session).unwrap(),
        )
        .unwrap();

        assert_eq!(
            load_session(&root).unwrap().unwrap().connection.auth,
            "local-fallback"
        );

        fs::remove_file(root.join("session.json")).unwrap();
        fs::remove_dir(root).unwrap();
    }

    #[test]
    fn new_devices_receive_independent_credentials() {
        let first = random_device_auth().unwrap();
        let second = random_device_auth().unwrap();
        assert_eq!(first.len(), 43);
        assert_eq!(second.len(), 43);
        assert_ne!(first, second);
    }

    #[test]
    fn stale_profile_snapshot_cannot_replace_newer_configuration() {
        let old = test_session("same-auth");
        let mut newer = old.clone();
        newer.connection.config_version = 2;
        newer.connection.server = "108.165.155.107:17744".into();
        assert!(same_session(Some(&old), Some(&old)));
        assert!(!same_session(Some(&newer), Some(&old)));
    }

    #[test]
    fn quiet_profile_updates_only_account_subscription_and_access() {
        let current = versioned_session("device-auth", "my-prem", 10);
        let expected = current.clone();
        let response: V2Payload = serde_json::from_value(json!({
            "account": {"display_name": "updated #0001"},
            "subscription": {"used_bytes": 22, "quota_bytes": 99, "period_start": "new-a", "period_end": "new-b"},
            "access": {"allowed": false, "reason": "quota_exhausted"},
            "connection": {"server": "other.example:17744", "tls": {"sni": "other.example"}, "node_id": "hk-prem", "config_version": 99},
            "session": {"token": "replacement-token", "expires_at": "later"},
            "migration": {"claimed": true, "can_auto_claim": false}
        }))
        .unwrap();
        let candidate = profile_candidate(&current, &expected, response).unwrap();
        assert_eq!(candidate.account.display_name, "updated #0001");
        assert_eq!(candidate.subscription.used_bytes, 22);
        assert!(!candidate.access.allowed);
        assert!(candidate.connection == current.connection);
        assert!(candidate.account_session == current.account_session);
        assert!(candidate.migration == current.migration);
    }

    #[test]
    fn stale_same_token_profile_snapshot_is_rejected() {
        let current = versioned_session("device-auth", "my-prem", 10);
        let expected = current.clone();
        let mut newer = current.clone();
        newer.subscription.used_bytes = 23;
        newer.access = Access {
            allowed: false,
            reason: Some("disabled".into()),
        };
        let response: V2Payload = serde_json::from_value(json!({
            "account": {"display_name": "stale"},
            "subscription": {"used_bytes": 1, "quota_bytes": 2, "period_start": "a", "period_end": "b"},
            "access": {"allowed": true, "reason": null},
            "connection": {"server": "other.example:17744", "tls": {"sni": "other.example"}, "node_id": "hk-prem", "config_version": 99}
        }))
        .unwrap();
        assert!(profile_candidate(&newer, &expected, response).is_none());
    }

    #[test]
    fn failed_account_load_is_not_a_logout() {
        let root = std::env::temp_dir().join(format!("sam-load-test-{}", random_hex(8).unwrap()));
        fs::create_dir(&root).unwrap();
        assert!(read_session_file(&root.join("missing")).unwrap().is_none());
        assert!(read_session_file(&root).is_err());
        let path = root.join("session.json");
        fs::write(&path, b"invalid account data").unwrap();
        assert!(decode_saved_session(&read_session_file(&path).unwrap().unwrap()).is_err());
        assert_eq!(fs::read(&path).unwrap(), b"invalid account data");
        fs::remove_file(path).unwrap();
        fs::remove_dir(root).unwrap();
    }

    #[test]
    fn retired_accounts_and_auth_failure_never_use_cached_connection() {
        let legacy = test_session("preserved-device-auth");
        assert!(account_token(&legacy).is_err());
        assert!(connection_after_refresh(&legacy, Ok(legacy.clone())).is_err());
        let mut current = versioned_session("preserved-device-auth", "my-prem", 1);
        current.migration.claimed = true;
        assert!(account_token(&current).is_ok());
        assert!(matches!(
            connection_after_refresh(&current, Err(AccountApiError::Other(ACCOUNT_AUTH_ERROR.into()))),
            Err(AccountApiError::Other(message)) if message == ACCOUNT_AUTH_ERROR,
        ));
        assert_eq!(
            connection_after_refresh(&current, Err(AccountApiError::Other("timeout".into())))
                .unwrap()
                .connection
                .auth,
            "preserved-device-auth",
        );
        assert!(matches!(
            connection_after_refresh(&current, Err(AccountApiError::UpdateRequired)),
            Err(AccountApiError::UpdateRequired)
        ));
        assert_eq!(current.connection.auth, "preserved-device-auth");
    }

    #[test]
    fn production_client_version_is_current() {
        assert_eq!(env!("CARGO_PKG_VERSION"), "0.2.13");
    }

    #[test]
    fn denied_profile_stops_before_starting_the_core() {
        assert_eq!(
            access_error(&Access {
                allowed: false,
                reason: Some("expired".into()),
            }),
            Some("未挂载有效套餐，请前往 United Portal"),
        );
        assert_eq!(access_error(&Access::default()), None);
        let mut quota = test_session("auth");
        quota.subscription.used_bytes = quota.subscription.quota_bytes;
        assert_eq!(session_error(&quota), Some("当前套餐流量已用完"));
    }

    #[cfg(target_os = "windows")]
    #[test]
    fn missing_session_rotates_device_before_account_migration() {
        let root = std::env::temp_dir().join(format!("sam-device-test-{}", random_hex(8).unwrap()));
        let mut runtime = Runtime::load(root.clone()).unwrap();
        let original_id = runtime.settings.device_id.clone();
        let first = pending_credentials(&runtime.data_dir, &mut runtime.settings).unwrap();
        let retry = pending_credentials(&runtime.data_dir, &mut runtime.settings).unwrap();
        assert_ne!(first.0, original_id);
        assert_eq!(first, retry);
        assert_eq!(load_pending_auth(&root), Some(first.1));
        clear_pending_auth(&root);
        assert!(load_pending_auth(&root).is_none());
        fs::remove_file(root.join("settings.json")).unwrap();
        fs::remove_dir(root).unwrap();
    }

    #[test]
    fn config_has_distinct_rule_and_global_paths() {
        assert_eq!(
            parse_server_endpoint("[2001:db8::1]:17729-17749").unwrap(),
            ("2001:db8::1".into(), "17729:17749".into())
        );
        assert!(parse_server_endpoint("node.example:0").is_err());
        let session = test_session("secret");
        let config = make_config(
            &session,
            "rule",
            19090,
            19091,
            "api-secret",
            Path::new("geosite-cn.srs"),
            Path::new("geoip-cn.srs"),
        )
        .unwrap();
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
                json!(["168.93.198.4/32"])
            );
        }
        #[cfg(target_os = "macos")]
        assert!(text.contains("mixed-in") && text.contains("19091"));
        assert!(text.contains("clash_mode") && text.contains("geosite-cn"));
        assert_eq!(config["outbounds"][0]["domain_resolver"], "cn-dns");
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
            )
            .unwrap()["experimental"]["clash_api"]["default_mode"],
            "Global"
        );
    }

    #[cfg(target_os = "windows")]
    #[test]
    fn hostname_node_is_excluded_from_the_tun_route() {
        let mut session = test_session("secret");
        session.connection.server = "localhost:17729-17749".into();
        let config = make_config(
            &session,
            "rule",
            19090,
            19091,
            "api-secret",
            Path::new("geosite-cn.srs"),
            Path::new("geoip-cn.srs"),
        )
        .unwrap();
        assert!(!config["inbounds"][0]["route_exclude_address"]
            .as_array()
            .unwrap()
            .is_empty());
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
        let session = test_session("config-check-only");
        #[cfg(target_os = "windows")]
        let proxy_port = 0;
        #[cfg(target_os = "macos")]
        let proxy_port = 19091;
        for mode in ["rule", "global", "strict"] {
            let path = std::env::temp_dir().join(format!("sam-hysteria2-{mode}-check.json"));
            fs::write(
                &path,
                serde_json::to_vec(
                    &make_config(
                        &session,
                        mode,
                        19090,
                        proxy_port,
                        "config-check-secret",
                        &geosite,
                        &geoip,
                    )
                    .unwrap(),
                )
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
    fn macos_switch_reloads_same_process_and_port_without_system_proxy_changes() {
        let binary = Path::new(env!("CARGO_MANIFEST_DIR")).join("resources/binaries/sing-box");
        let api_listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let proxy_listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let api_port = api_listener.local_addr().unwrap().port();
        let proxy_port = proxy_listener.local_addr().unwrap().port();
        let path =
            std::env::temp_dir().join(format!("sam-reload-{}.json", random_hex(12).unwrap()));
        let mut config = json!({
            "inbounds": [{"type": "mixed", "listen": "127.0.0.1", "listen_port": proxy_port}],
            "outbounds": [{"type": "direct", "tag": "node-0"}],
            "experimental": {"clash_api": {"external_controller": format!("127.0.0.1:{api_port}"), "secret": "initial"}}
        });
        write_private_file(&path, &serde_json::to_vec(&config).unwrap()).unwrap();
        drop((api_listener, proxy_listener));
        let mut core = spawn_core(&binary, &path).unwrap();
        let pid = core.child.id();
        let client = Client::builder()
            .no_proxy()
            .timeout(Duration::from_millis(250))
            .build()
            .unwrap();
        let deadline = Instant::now() + Duration::from_secs(8);
        while !local_api_ready(&client, api_port, "initial") {
            assert!(Instant::now() < deadline, "initial core did not start");
            thread::sleep(Duration::from_millis(100));
        }
        for index in 1..=10 {
            let secret = format!("reload-{index}");
            let tag = format!("node-{index}");
            config["outbounds"][0]["tag"] = json!(tag);
            config["experimental"]["clash_api"]["secret"] = json!(secret);
            reload_core(&mut core, &binary, &config, api_port, &secret).unwrap();
            assert_eq!(core.child.id(), pid);
            assert!(
                core.proxy.is_none(),
                "reload must not acquire system proxy permissions"
            );
            assert!(std::net::TcpStream::connect(("127.0.0.1", proxy_port)).is_ok());
            let proxies: Value = client
                .get(format!("http://127.0.0.1:{api_port}/proxies"))
                .bearer_auth(&secret)
                .send()
                .unwrap()
                .json()
                .unwrap();
            assert!(
                proxies["proxies"].get(&tag).is_some(),
                "old listener must not count as reloaded"
            );
        }
        let mut invalid = config.clone();
        invalid["outbounds"][0]["type"] = json!("invalid-test-outbound");
        assert!(reload_core(&mut core, &binary, &invalid, api_port, "invalid").is_err());
        assert!(
            local_api_ready(&client, api_port, "reload-10"),
            "invalid config must leave old core running"
        );
        config["experimental"]["clash_api"]["secret"] = json!("rollback");
        reload_core(&mut core, &binary, &config, api_port, "rollback").unwrap();
        assert_eq!(core.child.id(), pid);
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
