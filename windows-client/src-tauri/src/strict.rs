//! Fixed full-tunnel policy. The privileged worker never accepts arbitrary core JSON.
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::net::IpAddr;

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Parameters {
    pub server: IpAddr,
    pub ports: String,
    pub password: String,
    pub sni: String,
    pub api_port: u16,
    pub secret: String,
}

impl Parameters {
    pub fn config(&self) -> Result<Value, String> {
        if self.server.is_unspecified()
            || self.server.is_multicast()
            || self.server.is_loopback()
            || self.api_port == 0
            || self.secret.len() < 16
            || self.secret.len() > 256
            || self.password.is_empty()
            || self.password.len() > 4096
            || self.sni.is_empty()
            || self.sni.len() > 253
            || self
                .sni
                .chars()
                .any(|c| c.is_control() || c.is_whitespace())
        {
            return Err("Invalid strict tunnel parameters".into());
        }
        let endpoint = format!(
            "{}:{}",
            if self.server.is_ipv6() {
                format!("[{}]", self.server)
            } else {
                self.server.to_string()
            },
            self.ports.replace(':', "-")
        );
        super::parse_server_endpoint(&endpoint)?;
        let ports = if self.ports.contains(':') {
            self.ports.clone()
        } else {
            format!("{}:{}", self.ports, self.ports)
        };
        let mut inbound = json!({
            "type": "tun", "tag": "tun-in", "address": ["172.19.0.1/30", "fdfe:dcba:9876::1/126"],
            "mtu": 1400, "auto_route": true, "strict_route": true, "stack": "system"
        });
        #[cfg(target_os = "windows")]
        {
            inbound["interface_name"] = json!("SamHysteria");
        }
        #[cfg(target_os = "macos")]
        {
            inbound["interface_name"] = json!("utun99");
        }
        Ok(json!({
            "log": {"level": "warn"},
            "dns": {
                "servers": [{"type":"tls", "tag":"remote-dns", "server":"1.1.1.1", "server_port":853,
                    "tls":{"enabled":true,"server_name":"cloudflare-dns.com"}, "detour":"proxy"}],
                "final":"remote-dns"
            },
            "inbounds": [inbound],
            "outbounds": [{"type":"hysteria2", "tag":"proxy", "server":self.server,
                "server_ports":[ports], "hop_interval":"30s", "password":self.password,
                "tls":{"enabled":true,"server_name":self.sni}}],
            "route": {"auto_detect_interface":true, "final":"proxy", "default_domain_resolver":"remote-dns",
                "rules":[{"action":"sniff"}, {"protocol":"dns","action":"hijack-dns"},
                    {"ip_is_private":true,"action":"reject"}]},
            "experimental":{"clash_api":{"external_controller":format!("127.0.0.1:{}",self.api_port),
                "secret":self.secret,"default_mode":"Global"}}
        }))
    }

    #[cfg(target_os = "macos")]
    pub fn from_config(config: &Value) -> Result<Self, String> {
        let outbound = &config["outbounds"][0];
        let api = &config["experimental"]["clash_api"];
        let text = |v: &Value| {
            v.as_str()
                .map(str::to_owned)
                .ok_or("Invalid strict configuration".to_string())
        };
        let parameters = Self {
            server: text(&outbound["server"])?
                .parse()
                .map_err(|_| "Invalid node IP")?,
            ports: text(&outbound["server_ports"][0])?,
            password: text(&outbound["password"])?,
            sni: text(&outbound["tls"]["server_name"])?,
            api_port: text(&api["external_controller"])?
                .strip_prefix("127.0.0.1:")
                .ok_or("Invalid controller address")?
                .parse()
                .map_err(|_| "Invalid controller port")?,
            secret: text(&api["secret"])?,
        };
        if parameters.config()? != *config {
            return Err("Strict policy cannot be overridden".into());
        }
        Ok(parameters)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn strict_policy_has_no_direct_dns_or_outbound_and_captures_both_families() {
        let mut p = Parameters {
            server: "192.0.2.1".parse().unwrap(),
            ports: "443".into(),
            password: "test".into(),
            sni: "node.example".into(),
            api_port: 19090,
            secret: "0123456789abcdef".into(),
        };
        let config = p.config().unwrap();
        assert_eq!(config["outbounds"].as_array().unwrap().len(), 1);
        assert_eq!(config["dns"]["servers"][0]["detour"], "proxy");
        assert_eq!(
            config["inbounds"][0]["address"].as_array().unwrap().len(),
            2
        );
        assert!(config["inbounds"][0].get("route_exclude_address").is_none());
        assert!(!config.to_string().contains("geosite-cn"));
        assert!(!config.to_string().contains("\"direct\""));
        let mut injected = serde_json::to_value(&p).unwrap();
        injected["log_file"] = json!("/tmp/arbitrary");
        assert!(serde_json::from_value::<Parameters>(injected).is_err());
        #[cfg(target_os = "macos")]
        {
            let mut overridden = config.clone();
            overridden["log"]["output"] = json!("/tmp/arbitrary");
            assert!(Parameters::from_config(&overridden).is_err());
        }
        p.ports = "443;id".into();
        assert!(p.config().is_err());
    }
}
