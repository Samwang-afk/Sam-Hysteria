//! Privileged lifecycle for the bundled core, with a fixed strict policy.
use super::strict::Parameters;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    fs, io,
    os::unix::{fs::DirBuilderExt, process::ExitStatusExt},
    path::PathBuf,
    process::{Child, Command, ExitStatus, Stdio},
    thread,
    time::{Duration, Instant},
};

#[derive(Serialize, Deserialize)]
#[serde(tag = "action", rename_all = "snake_case", deny_unknown_fields)]
pub(super) enum Request {
    Start { parameters: Parameters },
    Reload { pid: u32, parameters: Parameters },
    Poll { pid: u32 },
    Stop { pid: u32 },
}

pub(super) enum MacChild {
    Local(Child),
    Tunnel(u32),
}
impl MacChild {
    pub fn id(&self) -> u32 {
        match self {
            Self::Local(c) => c.id(),
            Self::Tunnel(pid) => *pid,
        }
    }
    pub fn try_wait(&mut self) -> io::Result<Option<ExitStatus>> {
        match self {
            Self::Local(child) => child.try_wait(),
            Self::Tunnel(pid) => {
                let result = super::proxy_helper::tunnel(Request::Poll { pid: *pid })
                    .map_err(io::Error::other)?;
                Ok(result.as_i64().map(|raw| ExitStatus::from_raw(raw as i32)))
            }
        }
    }
    pub fn stop(&mut self) -> Result<(), String> {
        match self {
            Self::Local(child) => super::terminate_child(child),
            Self::Tunnel(pid) if *pid == 0 => Ok(()),
            Self::Tunnel(pid) => {
                super::proxy_helper::tunnel(Request::Stop { pid: *pid })?;
                *pid = 0;
                Ok(())
            }
        }
    }
}

pub(super) fn start(config: &Value) -> Result<MacChild, String> {
    let value = super::proxy_helper::tunnel(Request::Start {
        parameters: Parameters::from_config(config)?,
    })?;
    let pid = value
        .as_u64()
        .and_then(|n| u32::try_from(n).ok())
        .filter(|pid| *pid > 0)
        .ok_or("Invalid tunnel process")?;
    Ok(MacChild::Tunnel(pid))
}

pub(super) struct Tunnel {
    child: Child,
    directory: PathBuf,
    binary: PathBuf,
}
impl Tunnel {
    pub fn start(parameters: &Parameters) -> Result<Self, String> {
        let config = parameters.config()?;
        let executable = std::env::current_exe().map_err(|e| e.to_string())?;
        let contents = executable
            .parent()
            .and_then(|p| p.parent())
            .ok_or("Invalid application bundle")?;
        let binary = contents.join("Resources/binaries/sing-box");
        #[cfg(debug_assertions)]
        let binary = if binary.is_file() {
            binary
        } else {
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("resources/binaries/sing-box")
        };
        super::verify_core(&binary)?;
        let directory = PathBuf::from(format!("/tmp/sam-tunnel-{}", super::random_hex(16)?));
        fs::DirBuilder::new()
            .mode(0o700)
            .create(&directory)
            .map_err(|e| e.to_string())?;
        let path = directory.join("config.json");
        let launched = (|| {
            super::write_private_file(
                &path,
                &serde_json::to_vec(&config).map_err(|e| e.to_string())?,
            )?;
            super::check_core_config(&binary, &path)?;
            Command::new(&binary)
                .args(["run", "-c"])
                .arg(&path)
                .env_clear()
                .env("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .spawn()
                .map_err(|e| e.to_string())
        })();
        match launched {
            Ok(child) => Ok(Self {
                child,
                directory,
                binary,
            }),
            Err(error) => {
                let _ = fs::remove_file(path);
                let _ = fs::remove_dir(directory);
                Err(error)
            }
        }
    }
    pub fn id(&self) -> u32 {
        self.child.id()
    }
    pub fn request(&mut self, request: Request) -> Result<Value, String> {
        let pid = match &request {
            Request::Reload { pid, .. } | Request::Poll { pid } | Request::Stop { pid } => *pid,
            _ => return Err("Tunnel already running".into()),
        };
        if pid != self.id() {
            return Err("Tunnel process mismatch".into());
        }
        match request {
            Request::Poll { .. } => Ok(self
                .child
                .try_wait()
                .map_err(|e| e.to_string())?
                .map(|s| json!(s.into_raw()))
                .unwrap_or(Value::Null)),
            Request::Stop { .. } => {
                self.stop()?;
                Ok(Value::Null)
            }
            Request::Reload { parameters, .. } => {
                let config = parameters.config()?;
                if self.child.try_wait().map_err(|e| e.to_string())?.is_some() {
                    return Err("Tunnel exited".into());
                }
                let path = self.directory.join("config.json");
                super::write_private_file(
                    &path,
                    &serde_json::to_vec(&config).map_err(|e| e.to_string())?,
                )?;
                super::check_core_config(&self.binary, &path)?;
                if unsafe { libc::kill(self.id() as i32, libc::SIGHUP) } != 0 {
                    return Err(io::Error::last_os_error().to_string());
                }
                Ok(Value::Null)
            }
            Request::Start { .. } => unreachable!(),
        }
    }
    fn stop(&mut self) -> Result<(), String> {
        if self.child.try_wait().map_err(|e| e.to_string())?.is_some() {
            return Ok(());
        }
        if unsafe { libc::kill(self.id() as i32, libc::SIGTERM) } != 0 {
            return Err(io::Error::last_os_error().to_string());
        }
        let deadline = Instant::now() + Duration::from_secs(5);
        while Instant::now() < deadline {
            if self.child.try_wait().map_err(|e| e.to_string())?.is_some() {
                return Ok(());
            }
            thread::sleep(Duration::from_millis(50));
        }
        super::terminate_child(&mut self.child)
    }
}
impl Drop for Tunnel {
    fn drop(&mut self) {
        let _ = self.stop();
        let _ = fs::remove_file(self.directory.join("config.json"));
        let _ = fs::remove_dir(&self.directory);
    }
}
