# How to test oeleo

## Unit tests

Run the default unit test suite:

```bash
uv run pytest
```


## Upgrade from 0.7.0

These tests make a database with the real oeleo 0.7.0 from PyPI and open it with
this version. They are skipped unless `OELEO_070_PYTHON` is the interpreter of an
environment with 0.7.0, which needs Python 3.12 or older:

```bash
uv venv --python 3.12 /tmp/oeleo-070
uv pip install --python /tmp/oeleo-070/bin/python oeleo==0.7.0
OELEO_070_PYTHON=/tmp/oeleo-070/bin/python uv run pytest tests/test_upgrade_from_070.py
```

On Windows the interpreter is `Scripts\python.exe` in that folder.

## SSH integration tests

These tests are skipped by default. They require a real SSH server.

### Quick start with Docker (recommended)

1) Start a disposable SSH server:

Option A: use the helper script (Git Bash):

```bash
./start-ssh-container.sh
```

Option B: run the container manually:

```bash
docker run -d --name oeleo-ssh -p 2222:2222 \
  -e USER_NAME=oeleo \
  -e USER_PASSWORD=oeleo \
  -e PASSWORD_ACCESS=true \
  linuxserver/openssh-server:latest
```

Or with docker compose:

```bash
docker compose up -d
```

2) Set env vars (PowerShell):

```powershell
$env:OELEO_SSH_TESTS="1"
$env:OELEO_USERNAME="oeleo"
$env:OELEO_EXTERNAL_HOST="localhost:2222"
$env:OELEO_PASSWORD="oeleo"
```

Git Bash (bash):

```bash
export OELEO_SSH_TESTS=1
export OELEO_USERNAME=oeleo
export OELEO_EXTERNAL_HOST=localhost:2222
export OELEO_PASSWORD=oeleo
```

If you prefer a script, use the repo-root `set-ssh-env.sh` and source it
so the variables persist in your shell:

```bash
source ../set-ssh-env.sh
uv run pytest -m ssh
```

From the repo root, you can also do:

```bash
source ./set-ssh-env.sh
uv run pytest -m ssh
```

3) Run only SSH tests:

```bash
uv run pytest -m ssh
```

### Notes

- The tests use password auth and assume a POSIX shell on the server.
- Key-based SSH (`use_password=False`) does not require `OELEO_PASSWORD`; set
  `OELEO_KEY_FILENAME` instead. Password auth still needs `OELEO_PASSWORD`.
- If your Fabric setup does not accept `host:port`, map the container to port 22
  or configure an SSH host entry in `~/.ssh/config`.

### rsync and key-based tests (v0.8)

Two SSH tests need key-based login, and one of them also needs rsync on the
server. They skip with the setup above. To run them all, as CI does, use the
image in `tests/docker/ssh-rsync.Dockerfile`:

```bash
docker build -t oeleo-ssh-rsync -f tests/docker/ssh-rsync.Dockerfile tests/docker
docker run -d --name oeleo-ssh -p 2222:2222 oeleo-ssh-rsync
ssh-keygen -t ed25519 -N "" -f /tmp/oeleo_key
docker exec oeleo-ssh bash -c "echo '$(cat /tmp/oeleo_key.pub)' > /home/oeleo/.ssh/authorized_keys \
  && chown oeleo /home/oeleo/.ssh/authorized_keys && chmod 600 /home/oeleo/.ssh/authorized_keys"
ssh-keyscan -p 2222 localhost >> ~/.ssh/known_hosts  # rsync needs a known host key
export OELEO_SSH_TESTS=1 OELEO_USERNAME=oeleo OELEO_EXTERNAL_HOST=localhost:2222 \
       OELEO_PASSWORD=oeleo OELEO_KEY_FILENAME=/tmp/oeleo_key
uv run pytest -m ssh
```

You also need `rsync` and `ssh` installed locally.

### From Windows

CI also runs the SSH tests on Windows, against an SSH server in WSL
(`tests/docker/wsl-ssh-server.sh`, see the `ssh-windows` job). The rsync test is
left out there, because Windows has no rsync of its own.

### To a Windows server

`tests/test_ssh_windows_server.py` needs a server that runs Windows, and is skipped
unless `OELEO_WINDOWS_SSH_DIR` is a folder there. The `ssh-windows-server` job in CI
starts one on the runner with `tests/windows-ssh-server.ps1`. Do not run that script
on your own PC: it makes a user and replaces the settings of the OpenSSH server.

### Useful Docker commands

```bash
# Tail container logs
docker logs -f oeleo-ssh

# List containers
docker ps
docker ps -a

# SSH into the container (password: oeleo)
ssh -p 2222 oeleo@localhost

# Stop/start the container
docker stop oeleo-ssh
docker start oeleo-ssh

# Remove the container
docker rm -f oeleo-ssh

# Stop and remove via compose
docker compose down
```

## Tray icon tests

`tests/test_tray_windows.py` shows the real icon on Windows, and clicks in its menu
with the mouse. Do not touch the mouse while it runs:

```bash
uv run --extra tray pytest tests/test_tray_windows.py
```
