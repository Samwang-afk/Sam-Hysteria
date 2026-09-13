//! One authorized, proxy-only worker for the lifetime of the macOS app.
use super::{networksetup, proxy_commands, push_set_proxy, read_proxy, ProxySetting};
use std::{
    collections::BTreeMap,
    fs,
    io::{self, BufRead, BufReader, Read, Write},
    os::unix::{
        fs::DirBuilderExt,
        io::AsRawFd,
        net::{UnixListener, UnixStream},
    },
    path::PathBuf,
    process::{Child, Command, Stdio},
    sync::Mutex,
    thread,
    time::{Duration, Instant},
};

const MAX_MESSAGE: u64 = 64 * 1024;
static WORKER: Mutex<Option<Worker>> = Mutex::new(None);

#[derive(serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    #[serde(default)]
    commands: Vec<Vec<String>>,
    restore_port: Option<u16>,
    #[serde(default)]
    tunnel: Option<super::mac_tunnel::Request>,
}

fn peer_uid(stream: &UnixStream) -> io::Result<u32> {
    let (mut uid, mut gid) = (0, 0);
    if unsafe { libc::getpeereid(stream.as_raw_fd(), &mut uid, &mut gid) } != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(uid)
}

fn receive<T: serde::de::DeserializeOwned>(reader: &mut impl BufRead) -> Result<T, String> {
    let mut bytes = Vec::new();
    reader
        .take(MAX_MESSAGE + 1)
        .read_until(b'\n', &mut bytes)
        .map_err(|e| e.to_string())?;
    if bytes.len() as u64 > MAX_MESSAGE || bytes.last() != Some(&b'\n') {
        return Err("Proxy helper connection closed or message too large".into());
    }
    serde_json::from_slice(&bytes).map_err(|_| "Invalid proxy helper message".into())
}

fn send<T: serde::Serialize>(stream: &mut UnixStream, value: &T) -> Result<(), String> {
    let mut bytes = serde_json::to_vec(value).map_err(|e| e.to_string())?;
    if bytes.len() as u64 >= MAX_MESSAGE {
        return Err("Proxy helper message too large".into());
    }
    bytes.push(b'\n');
    stream.write_all(&bytes).map_err(|e| e.to_string())
}

struct Worker {
    stream: BufReader<UnixStream>,
    launcher: Option<Child>,
}

impl Drop for Worker {
    fn drop(&mut self) {
        // EOF makes the root worker restore its own remaining proxies and exit.
        let _ = self.stream.get_ref().shutdown(std::net::Shutdown::Both);
        if let Some(mut launcher) = self.launcher.take() {
            thread::spawn(move || {
                let _ = launcher.wait();
            });
        }
    }
}

struct SocketDirectory(PathBuf);
impl Drop for SocketDirectory {
    fn drop(&mut self) {
        let _ = fs::remove_file(self.0.join("socket"));
        let _ = fs::remove_dir(&self.0);
    }
}

impl Worker {
    fn start() -> Result<Self, String> {
        let directory = SocketDirectory(PathBuf::from(format!(
            "/tmp/sam-proxy-{}",
            super::random_hex(16)?
        )));
        fs::DirBuilder::new()
            .mode(0o700)
            .create(&directory.0)
            .map_err(|e| e.to_string())?;
        let socket = directory.0.join("socket");
        let listener = UnixListener::bind(&socket).map_err(|e| e.to_string())?;
        listener.set_nonblocking(true).map_err(|e| e.to_string())?;
        let executable = std::env::current_exe().map_err(|e| e.to_string())?;
        let uid = unsafe { libc::getuid() };
        if uid == 0 {
            return Err("Open the client as your regular macOS user".into());
        }
        let shell = format!("exec /usr/bin/env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin LC_ALL=C {} --proxy-helper {} {uid}",
            super::shell_quote(&executable.to_string_lossy()), super::shell_quote(&socket.to_string_lossy()));
        let script = format!(
            "do shell script \"{}\" with administrator privileges",
            shell.replace('\\', "\\\\").replace('"', "\\\"")
        );
        let mut launcher = Command::new("/usr/bin/osascript")
            .args(["-e", &script])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| e.to_string())?;
        let deadline = Instant::now() + Duration::from_secs(120);
        let connected = loop {
            match listener.accept() {
                Ok((stream, _)) => match peer_uid(&stream) {
                    Ok(0) => break Ok(stream),
                    _ => continue,
                },
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => {}
                Err(e) => break Err(e.to_string()),
            }
            match launcher.try_wait() {
                Ok(Some(_)) => break Err("Proxy authorization was cancelled or the helper could not start. Try connecting again.".into()),
                Err(e) => break Err(e.to_string()),
                Ok(None) => {}
            }
            if Instant::now() >= deadline {
                break Err("Proxy authorization timed out. Try connecting again.".into());
            }
            thread::sleep(Duration::from_millis(50));
        };
        let stream = match connected {
            Ok(stream) => stream,
            Err(error) => {
                let _ = launcher.kill();
                let _ = launcher.wait();
                return Err(error);
            }
        };
        let mut worker = Self {
            stream: BufReader::new(stream),
            launcher: Some(launcher),
        };
        worker
            .stream
            .get_ref()
            .set_read_timeout(Some(Duration::from_secs(30)))
            .map_err(|e| e.to_string())?;
        worker
            .stream
            .get_ref()
            .set_write_timeout(Some(Duration::from_secs(30)))
            .map_err(|e| e.to_string())?;
        let ready: String = receive(&mut worker.stream)?;
        if ready != "sam-proxy-helper-v1" {
            return Err("Proxy helper handshake failed".into());
        }
        Ok(worker)
    }
}

pub(super) fn apply(commands: &[Vec<String>]) -> Result<(), String> {
    request(commands, None)
}

pub(super) fn restore(commands: &[Vec<String>], port: u16) -> Result<(), String> {
    request(commands, Some(port))
}

fn request(commands: &[Vec<String>], restore_port: Option<u16>) -> Result<(), String> {
    if commands.is_empty() {
        return Ok(());
    }
    validate(commands)?;
    exchange(&Request {
        commands: commands.to_vec(),
        restore_port,
        tunnel: None,
    })
    .map(|_| ())
}

pub(super) fn tunnel(request: super::mac_tunnel::Request) -> Result<serde_json::Value, String> {
    exchange(&Request {
        commands: Vec::new(),
        restore_port: None,
        tunnel: Some(request),
    })
}

fn exchange(request: &Request) -> Result<serde_json::Value, String> {
    let mut slot = WORKER.lock().map_err(|_| "Proxy helper lock failed")?;
    if slot.is_none() {
        if request
            .tunnel
            .as_ref()
            .is_some_and(|operation| !matches!(operation, super::mac_tunnel::Request::Start { .. }))
        {
            return Err("Tunnel helper disconnected; reconnect to authorize again".into());
        }
        *slot = Some(Worker::start()?);
    }
    let worker = slot.as_mut().unwrap();
    let reply = send(worker.stream.get_mut(), request)
        .and_then(|()| receive::<Result<serde_json::Value, String>>(&mut worker.stream));
    match reply {
        Ok(result) => result,
        Err(error) => {
            *slot = None;
            Err(error)
        }
    }
}

pub(super) fn shutdown() {
    if let Ok(mut worker) = WORKER.lock() {
        *worker = None;
    }
}

fn command_kind(command: &str) -> Option<(&'static str, bool)> {
    for kind in ["web", "secure", "socks"] {
        let (_, set, state) = proxy_commands(kind)?;
        if command == set {
            return Some((kind, true));
        }
        if command == state {
            return Some((kind, false));
        }
    }
    None
}

fn validate(commands: &[Vec<String>]) -> Result<(), String> {
    if commands.is_empty() || commands.len() > 256 {
        return Err("Invalid proxy batch size".into());
    }
    for (index, args) in commands.iter().enumerate() {
        let (_, set) = args
            .first()
            .and_then(|c| command_kind(c))
            .ok_or("Unsupported proxy operation")?;
        if args.len() != if set { 4 } else { 3 }
            || args[1].is_empty()
            || args[1].len() > 255
            || args[1].starts_with('-')
            || args.iter().any(|arg| arg.chars().any(char::is_control))
        {
            return Err("Invalid proxy arguments".into());
        }
        if set {
            if args[2].is_empty()
                || args[2].len() > 255
                || args[2].starts_with('-')
                || args[3]
                    .parse::<u16>()
                    .ok()
                    .filter(|port| *port > 0)
                    .is_none()
            {
                return Err("Invalid proxy endpoint".into());
            }
            let (kind, _) = command_kind(&args[0]).unwrap();
            let state = proxy_commands(kind).unwrap().2;
            let next = commands
                .get(index + 1)
                .ok_or("Proxy endpoint needs an explicit state")?;
            if next.len() != 3
                || next[0] != state
                || next[1] != args[1]
                || (args[2] != "127.0.0.1" && next[2] != "off")
            {
                return Err("Restored endpoints must remain disabled".into());
            }
        } else if !matches!(args[2].as_str(), "on" | "off") {
            return Err("Invalid proxy state".into());
        }
    }
    Ok(())
}

#[derive(Default)]
struct OwnedProxies(BTreeMap<(String, String), (ProxySetting, u16)>);

impl OwnedProxies {
    fn apply(&mut self, commands: &[Vec<String>], restore_port: Option<u16>) -> Result<(), String> {
        validate(commands)?;
        if restore_port.is_some()
            && commands
                .iter()
                .any(|args| command_kind(&args[0]).is_some_and(|(_, set)| !set && args[2] != "off"))
        {
            return Err("Recovery may only disable proxies".into());
        }
        // Normal baselines come from the OS. Crash recovery may restore a disabled
        // endpoint only when the current proxy still matches the recorded local port.
        let mut prepared = self.0.clone();
        for args in commands {
            let (kind, set) = command_kind(&args[0]).unwrap();
            let key = (args[1].clone(), kind.to_string());
            if !prepared.contains_key(&key) {
                let mut original = read_proxy(&args[1], kind)?;
                let recovering = restore_port.is_some_and(|port| {
                    port > 0 && original.server == "127.0.0.1" && original.port == port
                });
                if (original.enabled && !recovering) || original.authenticated {
                    return Err("Another proxy is active; its settings were kept".into());
                }
                let owned_port = if recovering { original.port } else { 0 };
                if recovering {
                    original.enabled = false;
                    if set {
                        original.server = args[2].clone();
                        original.port = args[3].parse().unwrap();
                    }
                }
                prepared.insert(key.clone(), (original, owned_port));
            }
            let (original, _) = &prepared[&key];
            if set
                && args[2] != "127.0.0.1"
                && !(args[2] == original.server
                    && args[3].parse::<u16>().ok() == Some(original.port))
            {
                return Err(
                    "The helper only enables the local VPN proxy or restores its original endpoint"
                        .into(),
                );
            }
        }
        self.0 = prepared;
        let mut restoring = None;
        for args in commands {
            let (kind, set) = command_kind(&args[0]).unwrap();
            let key = (args[1].clone(), kind.to_string());
            let (_, owned_port) = self.0.get_mut(&key).unwrap();
            let current = read_proxy(&args[1], kind)?;
            let finishing_restore = !set
                && args[2] == "off"
                && restoring.as_ref() == Some(&(key.clone(), current.server.clone(), current.port));
            if current.enabled
                && !(current.server == "127.0.0.1" && current.port == *owned_port)
                && !finishing_restore
            {
                return Err("System proxy changed outside this app; its settings were kept".into());
            }
            if !set
                && args[2] == "on"
                && !(current.server == "127.0.0.1" && current.port == *owned_port)
            {
                return Err("The helper can only enable its own local proxy".into());
            }
            if set && args[2] == "127.0.0.1" {
                *owned_port = args[3].parse().unwrap();
            }
            networksetup(&args.iter().map(String::as_str).collect::<Vec<_>>())?;
            restoring = if set {
                Some((key, args[2].clone(), args[3].parse::<u16>().unwrap()))
            } else {
                None
            };
        }
        // A successful disconnect releases the baseline so later connections see fresh settings.
        self.0.retain(|(service, kind), _| {
            read_proxy(service, kind).map(|p| p.enabled).unwrap_or(true)
        });
        Ok(())
    }
}

impl Drop for OwnedProxies {
    fn drop(&mut self) {
        for ((service, kind), (original, port)) in &self.0 {
            if !read_proxy(service, kind).is_ok_and(|p| p.server == "127.0.0.1" && p.port == *port)
            {
                continue;
            }
            let mut commands = Vec::new();
            let host = if original.server.is_empty() || original.port == 0 {
                "127.0.0.1"
            } else {
                &original.server
            };
            let restore_port = if original.port == 0 {
                *port
            } else {
                original.port
            };
            if push_set_proxy(&mut commands, service, kind, host, restore_port, false).is_ok() {
                for args in commands {
                    let _ = networksetup(&args.iter().map(String::as_str).collect::<Vec<_>>());
                }
            }
        }
    }
}

pub(super) fn run(socket: &str, uid: u32) -> Result<(), String> {
    if unsafe { libc::geteuid() } != 0 || uid == 0 {
        return Err("Proxy helper requires authorization".into());
    }
    let stream = UnixStream::connect(socket).map_err(|e| e.to_string())?;
    if peer_uid(&stream).map_err(|e| e.to_string())? != uid {
        return Err("Proxy helper peer mismatch".into());
    }
    stream
        .set_write_timeout(Some(Duration::from_secs(30)))
        .map_err(|e| e.to_string())?;
    let mut reader = BufReader::new(stream);
    send(reader.get_mut(), &"sam-proxy-helper-v1")?;
    let mut owned = OwnedProxies::default();
    let mut tunnel: Option<super::mac_tunnel::Tunnel> = None;
    while let Ok(request) = receive::<Request>(&mut reader) {
        let result = if let Some(operation) = request.tunnel {
            if !request.commands.is_empty() || request.restore_port.is_some() || !owned.0.is_empty()
            {
                Err("Restore system proxies before starting a strict tunnel".into())
            } else {
                match operation {
                    super::mac_tunnel::Request::Start { parameters } if tunnel.is_none() => {
                        super::mac_tunnel::Tunnel::start(&parameters).map(|process| {
                            let pid = process.id();
                            tunnel = Some(process);
                            serde_json::json!(pid)
                        })
                    }
                    operation => {
                        let stopping = matches!(operation, super::mac_tunnel::Request::Stop { .. });
                        let result = tunnel
                            .as_mut()
                            .ok_or("Tunnel is not running".to_string())
                            .and_then(|process| process.request(operation));
                        if stopping && result.is_ok() {
                            tunnel = None;
                        }
                        result
                    }
                }
            }
        } else if tunnel.is_some() {
            Err("Stop the strict tunnel before changing system proxies".into())
        } else {
            owned
                .apply(&request.commands, request.restore_port)
                .map(|()| serde_json::Value::Null)
        };
        send(reader.get_mut(), &result)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn helper_rejects_non_proxy_commands_and_unbounded_input() {
        for args in [
            vec!["/bin/sh", "-c", "id"],
            vec!["-setdnsservers", "Wi-Fi", "1.1.1.1"],
            vec!["-setwebproxy", "Wi-Fi", "127.0.0.1", "0"],
            vec!["-setwebproxystate", "Wi-Fi", "yes"],
            vec!["-setwebproxy", "Wi-Fi\n", "127.0.0.1", "443"],
            vec!["-setwebproxy", "-help", "127.0.0.1", "443"],
        ] {
            assert!(validate(&[args.into_iter().map(str::to_owned).collect()]).is_err());
        }
        let mut commands = vec![vec![
            "-setwebproxy".into(),
            "Sam's Ethernet".into(),
            "127.0.0.1".into(),
            "1080".into(),
        ]];
        assert!(validate(&commands).is_err());
        commands.push(vec![
            "-setwebproxystate".into(),
            "Sam's Ethernet".into(),
            "on".into(),
        ]);
        assert!(validate(&commands).is_ok());
        commands[0][2] = "198.51.100.42".into();
        assert!(validate(&commands).is_err());
        commands[1][2] = "off".into();
        assert!(validate(&commands).is_ok());
        assert!(receive::<Vec<Vec<String>>>(&mut io::Cursor::new(b"[]")).is_err());
        assert!(receive::<Vec<Vec<String>>>(&mut io::Cursor::new(vec![
            b' ';
            MAX_MESSAGE as usize + 1
        ]))
        .is_err());
        assert!(receive::<Vec<Vec<String>>>(&mut io::Cursor::new(b"[]\n")).is_ok());
    }

    #[test]
    fn socket_credentials_come_from_the_kernel() {
        let (a, b) = UnixStream::pair().unwrap();
        assert_eq!(peer_uid(&a).unwrap(), unsafe { libc::geteuid() });
        drop(b);
        assert!(receive::<String>(&mut BufReader::new(a)).is_err());
    }
}
