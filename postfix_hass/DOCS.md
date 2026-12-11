# Home Assistant Add-on: Postfix

Full-featured [Postfix](https://www.postfix.org/) SMTP server for Home Assistant.

Typical use cases:

- a local SMTP relay so that Home Assistant, cameras, printers or a NAS can send
  e-mail through your provider (Gmail, Fastmail, your ISP, …);
- a small mail server for your own domain with TLS and virtual aliases.

## Installation

1. Add the repository `https://github.com/pessom/hass-addons` in
   **Settings → Add-ons → Add-on Store → ⋮ → Repositories**.
2. Install the **Postfix** add-on.
3. Adjust the configuration (see below) and start the add-on.
4. Check the **Log** tab — Postfix logs every delivery attempt there.

## Example: relay through Gmail

```yaml
general:
  hostname: homeassistant.local
network:
  inet_interfaces: all
  inet_protocols: ipv4
  mynetworks:
    - 127.0.0.0/8
    - 172.30.32.0/23
    - 192.168.1.0/24
  relayhost: "[smtp.gmail.com]:587"
sasl:
  smtp_enabled: true
  smtp_username: you@gmail.com
  smtp_password: your-app-password
  smtpd_enabled: false
tls:
  smtp_level: encrypt
```

`172.30.32.0/23` is the internal Home Assistant network, so the
[SMTP integration](https://www.home-assistant.io/integrations/smtp/) can use the
add-on as its server:

```yaml
notify:
  - name: email
    platform: smtp
    server: <hostname of the add-on, shown on the add-on page>
    port: 25
    encryption: none
    sender: homeassistant@example.com
    recipient: you@example.com
```

## Configuration

All options are also described in the configuration UI of the add-on.

### `general`

| Option | Postfix parameter | Description |
|---|---|---|
| `hostname` | `myhostname` | Fully qualified host name of the server. |
| `domain` | `mydomain` | Local internet domain name. |
| `origin` | `myorigin` | Domain appended to locally posted mail. |
| `mydestination` | `mydestination` | Domains delivered locally (default `localhost`). |

### `network`

| Option | Postfix parameter | Description |
|---|---|---|
| `inet_interfaces` | `inet_interfaces` | Interfaces to listen on, usually `all`. |
| `inet_protocols` | `inet_protocols` | `ipv4`, `ipv6` or `all`. |
| `mynetworks` | `mynetworks` | Networks allowed to relay without authentication. |
| `relayhost` | `relayhost` | Upstream SMTP server, e.g. `[smtp.example.com]:587`. |
| `relay_domains` | `relay_domains` | Domains this server relays mail for. |

### `ports`

| Option | Description |
|---|---|
| `submission_enabled` | Enables port 587 (STARTTLS + SASL authentication required). |
| `smtps_enabled` | Enables port 465 (implicit TLS + SASL authentication required). |

Also map the corresponding port in the **Network** section of the add-on page.

### `sasl`

| Option | Description |
|---|---|
| `smtp_enabled` | Authenticate against `relayhost`. |
| `smtp_username` / `smtp_password` | Credentials for the relay host. They are stored in `/share/postfix/sasl_passwd` (readable by root only). |
| `smtp_security_options` | Value for `smtp_sasl_security_options` (default `noanonymous`). |
| `smtpd_enabled` | SASL authentication for incoming connections. It expects a Dovecot auth socket at `/data/postfix/private/auth`, which this add-on does not provide. Leave it disabled unless you know what you are doing. |

### `tls`

The certificates default to the shared Home Assistant certificates in `/ssl`
(`fullchain.pem` and `privkey.pem`), e.g. from the Let's Encrypt or DuckDNS add-on.

| Option | Postfix parameter |
|---|---|
| `smtp_level` | `smtp_tls_security_level` (`none`, `may`, `encrypt`) |
| `smtp_cert_file` / `smtp_key_file` | `smtp_tls_cert_file` / `smtp_tls_key_file` |
| `smtpd_level` | `smtpd_tls_security_level` (`none`, `may`, `encrypt`) |
| `smtpd_cert_file` / `smtpd_key_file` | `smtpd_tls_cert_file` / `smtpd_tls_key_file` |

### `limits`

| Option | Postfix parameter |
|---|---|
| `message_size_limit` | `message_size_limit` (bytes) |
| `mailbox_size_limit` | `mailbox_size_limit` (bytes) |
| `process_limit` | `default_process_limit` |
| `connection_count_limit` | `smtpd_client_connection_count_limit` |

### `virtual` and `restrictions`

Lists that are joined with `, ` and passed to `virtual_alias_domains`,
`virtual_alias_maps`, `virtual_mailbox_domains`, `virtual_mailbox_maps`,
`smtpd_relay_restrictions`, `smtpd_recipient_restrictions` and
`smtpd_client_restrictions`.

Put your lookup tables into `/config/postfix/` (editable with the File Editor
add-on) and reference them as `lmdb:/config/postfix/<file>`. The add-on
rebuilds the indexed `.lmdb` file on every start, so editing the source file and
restarting the add-on is enough.

> **Note:** since version `3.11.8-ha1` Postfix is built without Berkeley DB.
> `hash:` and `btree:` tables are rewritten to `lmdb:` automatically and a
> warning is logged. Please update your options to `lmdb:` (or `texthash:`,
> `pcre:`, `regexp:`).

## Mail aliases

On the first start the default aliases file is copied to
`/config/postfix/aliases`. Edit it with the File Editor add-on and restart the
add-on to apply the changes.

## Data

| Path | Content |
|---|---|
| `/data/postfix` | Mail queue, survives restarts and updates. |
| `/config/postfix` | User-editable files (aliases, lookup tables). |
| `/share/postfix` | Generated SASL credentials for the relay host. |

## Watchdog

The add-on has a health check that expects the SMTP greeting on port 25. If
Postfix stops answering, the add-on becomes unhealthy and Home Assistant
restarts it automatically when **Watchdog** is enabled on the add-on page.

## Support

Found a bug or have an idea? Please open an issue at
<https://github.com/pessom/hass-addons/issues>.
