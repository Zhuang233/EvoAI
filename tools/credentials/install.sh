#!/bin/sh
# 由团队使用的 Linux 账号运行，沿用本机已有的 sudo 权限。
set -eu
cd "$(dirname "$0")"
uid=$(id -u)
if [ "$uid" = 0 ]; then
    echo '请用团队的普通 Linux 账号执行安装脚本。' >&2
    exit 1
fi
for cmd in python3 systemd-creds systemctl systemd-analyze ssh-agent ssh-add ssh-keygen ssh git; do
    test -x "/usr/bin/$cmd" || { echo "缺少 $cmd" >&2; exit 1; }
done
sudo -kn true
tmp=$(mktemp -d)
trap 'rm -f "$tmp/evoai-ssh@.service" "$tmp/evoai-ssh-add@.service"; rmdir "$tmp"' EXIT
for unit in evoai-ssh@.service evoai-ssh-add@.service; do
    sed "s/@UID@/$uid/g" "$unit" > "$tmp/$unit"
done
sudo -n systemd-analyze verify "$tmp"/*.service
sudo -n systemd-creds setup
sudo -n install -d -o root -g root -m 0700 /etc/credstore.encrypted/evoai
sudo -n install -o root -g root -m 0755 evoai-cred /usr/local/bin/evoai-cred
sudo -n install -o root -g root -m 0644 "$tmp"/*.service /etc/systemd/system/
sudo -n systemctl daemon-reload
