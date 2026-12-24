#!/bin/sh
# Let PAM's ksecretd claim Secret Service before ksshaskpass triggers D-Bus activation.
if [ -S "${PAM_KWALLET5_LOGIN:-}" ] && [ -x /usr/lib/pam_kwallet_init ]; then
    /usr/lib/pam_kwallet_init && gdbus wait --session --timeout 5 org.freedesktop.secrets
fi

# Load the SSH key into ssh-agent at login; ksshaskpass reads the passphrase from KWallet.
export SSH_AUTH_SOCK="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/ssh-agent.socket"
ssh-add -l >/dev/null 2>&1 && exit 0
SSH_ASKPASS=/usr/bin/ksshaskpass SSH_ASKPASS_REQUIRE=force exec ssh-add "$HOME/.ssh/id_ed25519" </dev/null
