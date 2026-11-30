#!/usr/bin/env bash
# One-time preparation of a fresh Ubuntu 22.04 / 24.04 server for PitchFund
# (AWS EC2 or Lightsail, Azure VM, Hostinger VPS, DigitalOcean, ...).
#
#   bash deploy/server-setup.sh
#
# What it does:
#   1. installs Docker Engine and the Docker Compose plugin from Docker's official repository
#   2. adds 2 GB of swap when the server has less than 4 GB of memory (the first image build
#      needs it on small servers)
#   3. lets your user run docker without sudo (log out and back in afterwards)
# It is safe to run twice. It does not touch the firewall: open ports 22, 80 and 443 in your
# cloud provider's firewall (AWS security group, Azure network security group, Hostinger firewall).
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then SUDO=""; else SUDO="sudo"; fi
. /etc/os-release
if [ "${ID:-}" != "ubuntu" ]; then
  echo "This script is written for Ubuntu (found: ${PRETTY_NAME:-unknown}). Install Docker by hand instead:"
  echo "https://docs.docker.com/engine/install/"
  exit 1
fi

echo "==> Installing base packages"
$SUDO apt-get update -y
$SUDO apt-get install -y ca-certificates curl git openssl

if ! command -v docker >/dev/null 2>&1; then
  echo "==> Installing Docker Engine and Docker Compose"
  $SUDO install -m 0755 -d /etc/apt/keyrings
  $SUDO curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  $SUDO chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${UBUNTU_CODENAME:-$VERSION_CODENAME} stable" \
    | $SUDO tee /etc/apt/sources.list.d/docker.list >/dev/null
  $SUDO apt-get update -y
  $SUDO apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
else
  echo "==> Docker is already installed: $(docker --version)"
fi
$SUDO systemctl enable --now docker

# Rotate container logs so they can never fill the disk.
if [ ! -f /etc/docker/daemon.json ]; then
  echo '{"log-driver": "local", "log-opts": {"max-size": "10m", "max-file": "3"}}' | $SUDO tee /etc/docker/daemon.json >/dev/null
  $SUDO systemctl restart docker
fi

memory_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
if [ "$memory_mb" -lt 3800 ] && ! swapon --show | grep -q .; then
  echo "==> Adding 2 GB of swap (this server has ${memory_mb} MB of memory)"
  $SUDO fallocate -l 2G /swapfile || $SUDO dd if=/dev/zero of=/swapfile bs=1M count=2048
  $SUDO chmod 600 /swapfile
  $SUDO mkswap /swapfile
  $SUDO swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' | $SUDO tee -a /etc/fstab >/dev/null
fi

# $USER is not set when the script runs from cloud-init / user data, so ask the system instead.
me=$(id -un)
if [ -n "$SUDO" ] && ! id -nG "$me" | grep -qw docker; then
  $SUDO usermod -aG docker "$me"
  echo
  echo "==> Added $me to the docker group. Log out and log in again before the next step."
fi

echo
echo "Done. Next:  bash deploy/configure.sh   (creates the .env file)"
