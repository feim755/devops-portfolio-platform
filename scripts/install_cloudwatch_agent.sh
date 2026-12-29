#!/usr/bin/env bash
# Installs the CloudWatch agent on the AWS server and starts it with our config.
# Runs ON THE SERVER, as root. From your Mac use:  make cw-agent-install
#
# The package is checked against Amazon's published signing key before it is installed.
# The expected key fingerprint is the one in the AWS documentation ("Verifying the
# signature of the CloudWatch agent package"); if it ever differs, the script stops.
set -euo pipefail

config="${1:?usage: install_cloudwatch_agent.sh <agent config json>}"
expected_fingerprint="937616F3450B7D806CBD9725D58167303B789C72"
base="https://amazoncloudwatch-agent.s3.amazonaws.com"

echo "memory before:"; free -m

workdir="$(mktemp -d)"
trap 'rm -rf "$workdir"' EXIT
cd "$workdir"

wget -q "$base/ubuntu/arm64/latest/amazon-cloudwatch-agent.deb" \
        "$base/ubuntu/arm64/latest/amazon-cloudwatch-agent.deb.sig" \
        "$base/assets/amazon-cloudwatch-agent.gpg"

# A throw-away keyring, so nothing is added to the server's own keys.
export GNUPGHOME="$workdir/gnupg"
mkdir -m 700 "$GNUPGHOME"
gpg --batch --quiet --import amazon-cloudwatch-agent.gpg
if ! gpg --batch --with-colons --fingerprint | grep -q "^fpr:::::::::${expected_fingerprint}:"; then
  echo "The signing key does not have the expected fingerprint. Not installing." >&2
  exit 1
fi
gpg --batch --verify amazon-cloudwatch-agent.deb.sig amazon-cloudwatch-agent.deb

dpkg -i -E ./amazon-cloudwatch-agent.deb

id cwagent > /dev/null || { echo "The user 'cwagent' does not exist; see run_as_user in the config." >&2; exit 1; }

target=/opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.json
install -m 0644 "$config" "$target"
/opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl -a fetch-config -m ec2 -c "file:$target" -s

echo; /opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl -a status
echo "memory after:"; free -m
