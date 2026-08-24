#!/bin/sh
set -eu

DOMAIN=hy2.localhost.gs.cn

if [ "$(id -u)" -ne 0 ]; then
  echo "run as root" >&2
  exit 1
fi

timedatectl set-timezone Asia/Shanghai

if ! swapon --show=NAME --noheadings | grep -q .; then
  if [ ! -e /swapfile ]; then
    fallocate -l 512M /swapfile
    chmod 0600 /swapfile
    mkswap /swapfile >/dev/null
  fi
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || printf '/swapfile none swap sw 0 0\n' >> /etc/fstab
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends ca-certificates certbot nftables openssl python3 wget

cat > /etc/nftables.conf <<'EOF'
#!/usr/sbin/nft -f
flush ruleset

table inet filter {
  chain input {
    type filter hook input priority filter; policy drop;
    ct state established,related accept
    iifname "lo" accept
    ip protocol icmp accept
    ip6 nexthdr ipv6-icmp accept
    tcp dport { 22, 80, 443, 17748 } accept
    udp dport 17729-17749 accept
  }

  chain forward {
    type filter hook forward priority filter; policy drop;
  }

  chain output {
    type filter hook output priority filter; policy accept;
  }
}
EOF
nft -c -f /etc/nftables.conf
systemctl enable nftables
systemctl restart nftables

if [ ! -s "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" ]; then
  certbot certonly --standalone --non-interactive --agree-tos \
    --register-unsafely-without-email --preferred-challenges http -d "$DOMAIN"
fi

test -s "/etc/letsencrypt/live/$DOMAIN/fullchain.pem"
test -s "/etc/letsencrypt/live/$DOMAIN/privkey.pem"
systemctl enable --now certbot.timer

echo "Base system is ready for $DOMAIN"
