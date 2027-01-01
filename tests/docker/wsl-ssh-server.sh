#!/bin/bash
# SSH test server in WSL, for the SSH tests on Windows (see tests/README.md).
# Same user as in ssh-rsync.Dockerfile. Run as root with the public key as argument.
set -euo pipefail
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends openssh-server < /dev/null
useradd -m -s /bin/bash oeleo
echo 'oeleo:oeleo' | chpasswd
install -d -o oeleo -g oeleo -m 700 /home/oeleo/.ssh
echo "$1" > /home/oeleo/.ssh/authorized_keys
chown oeleo:oeleo /home/oeleo/.ssh/authorized_keys
chmod 600 /home/oeleo/.ssh/authorized_keys
sed -i 's/^#\?PasswordAuthentication .*/PasswordAuthentication yes/' /etc/ssh/sshd_config
rm -f /etc/ssh/sshd_config.d/*.conf
mkdir -p /run/sshd
# PowerShell adds "\r\n" to what it pipes in; stop before bash reads that.
exit 0
