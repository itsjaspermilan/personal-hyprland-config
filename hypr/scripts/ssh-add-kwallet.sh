#!/bin/sh
# Load the SSH key into ssh-agent at login; ksshaskpass reads the passphrase from KWallet.
export SSH_AUTH_SOCK="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/ssh-agent.socket"
ssh-add -l >/dev/null 2>&1 && exit 0
SSH_ASKPASS=/usr/bin/ksshaskpass SSH_ASKPASS_REQUIRE=force exec ssh-add "$HOME/.ssh/id_ed25519" </dev/null
