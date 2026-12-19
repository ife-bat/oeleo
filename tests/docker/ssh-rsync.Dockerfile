# SSH test server with rsync and coreutils (sha256sum), for the rsync tests.
#   docker build -t oeleo-ssh-rsync -f tests/docker/ssh-rsync.Dockerfile tests/docker
#   docker run -d --name oeleo-ssh -p 2222:2222 oeleo-ssh-rsync
# Then add your public key to /home/oeleo/.ssh/authorized_keys (see tests/README.md).
FROM ubuntu:24.04
RUN apt-get update \
 && apt-get install -y --no-install-recommends openssh-server rsync \
 && rm -rf /var/lib/apt/lists/* \
 && useradd -m -s /bin/bash oeleo && echo 'oeleo:oeleo' | chpasswd \
 && mkdir -p /run/sshd /home/oeleo/.ssh && chown oeleo /home/oeleo/.ssh && chmod 700 /home/oeleo/.ssh \
 && sed -i 's/^#\?Port .*/Port 2222/; s/^#\?PasswordAuthentication .*/PasswordAuthentication yes/' /etc/ssh/sshd_config
EXPOSE 2222
CMD ["/usr/sbin/sshd", "-D", "-e"]
