# Cloudflare Tunnel

Open-P25 works behind a Cloudflare Tunnel (`cloudflared`). You do not need to open any ports on your router.

The recommended layout looks like this:

```
Phones / browsers ──HTTPS──> Cloudflare ──[Access login]──> tunnel ──> open-p25:8000
SDRTrunk (same LAN) ─────────────────── http://192.168.1.10:8000/api/call-upload
```

People reach the web UI only through Cloudflare, and only after they pass a Cloudflare Access login.
SDRTrunk uploads directly over the LAN, so it never needs to get through Access.

## 1. Create the tunnel

1. In the Cloudflare dashboard, open **Zero Trust → Networks → Tunnels → Create a tunnel**. Choose **Cloudflared** and give it a name.
2. Copy the tunnel **token** from the install command. It is the long `eyJ...` string.
3. Run `cloudflared` on the same Docker network as Open-P25. Use one of these options:
   * **Docker Compose:** put `CLOUDFLARE_TUNNEL_TOKEN=eyJ...` in a `.env` file next to the compose files, edit the LAN IP in
     `docker-compose.cloudflare.yml`, then run:
     ```bash
     docker compose -f docker-compose.yml -f docker-compose.cloudflare.yml up -d
     ```
   * **Unraid:** install the *Cloudflared* container from Community Applications and paste the token. Put it on the same
     custom Docker network as Open-P25 so it can reach `open-p25` by name. If it runs on `br0` with its own IP, use
     `http://<unraid-ip>:8000` below and read the note about `OPEN_P25_TRUSTED_PROXIES` at the end of this page.
4. In the tunnel, open **Public Hostname → Add a public hostname**:
   * Subdomain / domain: `scanner.example.com`
   * Service: `HTTP` → `open-p25:8000`
5. Open `https://scanner.example.com`. The Open-P25 sign-in page should appear. **Do not share the address until you finish step 2.**

## 2. Only let your people in (Cloudflare Access)

A tunnel alone makes Open-P25 reachable by anyone on the internet. Open-P25 still requires its own login, but bots
and scanners can still reach the login page and the API. Cloudflare Access blocks them **at Cloudflare's edge**, so
requests from strangers never reach your server.

1. **Zero Trust → Access → Applications → Add an application → Self-hosted.**
   * Application domain: `scanner.example.com` with the path left empty, so the whole site is covered.
   * Session duration: something long, such as `1 month`, so phones are not asked to log in all the time.
2. Add a policy:
   * Action: **Allow**
   * Include: **Emails** → list each person's email address. You can also use **Emails ending in** `@yourdomain.com`.
   * Optional, to make it stricter: **Require → Country** → your country.
3. Login method: **One-time PIN** works with no setup. Cloudflare emails a code to an address on the list.
   Addresses that are not on the list never receive a code. Google or Microsoft login is also supported if you prefer it.

Now everyone first sees a Cloudflare login, then the normal Open-P25 sign-in. Cloudflare Access is free for up to 50 users.

### Paths that cannot do a browser login

| Path | Who uses it | What to do |
|---|---|---|
| `/api/call-upload`, `/api/sdrtrunk/call-upload` | SDRTrunk | **Recommended:** send SDRTrunk to the LAN address (`http://192.168.1.10:8000/api/call-upload`) and leave it out of the tunnel completely. Access then covers it automatically, so internet clients cannot reach it at all. |
| `/mcp`, `/api/token/*` | AI clients using MCP | Only needed if you use MCP from outside your LAN. Create a **Service Token** (Access → Service Auth) and add a policy with Action **Service Auth** that includes it. The client then sends `CF-Access-Client-Id` and `CF-Access-Client-Secret` headers in addition to its Open-P25 bearer token. |

If SDRTrunk *must* upload over the internet (for example, from a remote site), add a second Access application for
`scanner.example.com/api/call-upload` with a **Bypass** policy that includes **only that site's public IP**. Then also set the
SDRTrunk API key in Open-P25. Do not create a Bypass policy for **Everyone**.

### Extra hardening (optional)

* **WAF rule** (your domain → Security → WAF → Custom rules): block requests where the *Country* is not your country, and requests where
  *Hostname* equals `scanner.example.com` and *Known bots* is on. These rules run before Access.
* **Remove the published port.** If SDRTrunk uploads through the tunnel or runs in Docker on the same host, you can delete
  `ports:` from the Open-P25 service. The only way in is then through Cloudflare. Otherwise, bind the port to one LAN IP, as
  `docker-compose.cloudflare.yml` does, rather than to `0.0.0.0`.
* **Open-P25 accounts:** give every user their own account, with a profile that grants only the talkgroups they need.

## Things to know

* **HTTPS matters.** Service workers, push notifications, install-to-home-screen and Wake Lock need a secure context.
  Over the tunnel the browser sees HTTPS, and Open-P25 marks its session cookie `Secure` based on `X-Forwarded-Proto`.
* **PWA + Access:** the app's manifest is requested with credentials, so installing to the home screen works behind Access.
  If an installed app shows the Cloudflare login page, sign in there once; the Access cookie lasts for the session duration you set.
* **WebSockets** are on by default. Check that **Network → WebSockets** is enabled for the zone, because live scanning depends on it.
  Access applies to the WebSocket too, using the same cookie.
* **Do not let Cloudflare cache** `/api/*`. The default rules leave non-static responses uncached. Do not add "Cache Everything" rules.
* **Upload size:** Cloudflare limits request bodies to 100 MB on most plans. Individual calls are far smaller.
* Cloudflare closes idle WebSockets after about 100 s. The server pings every 20 s and the client every 25 s, which keeps
  connections open. The client reconnects automatically if a connection drops anyway.
* **Client IPs.** The real client IP (used for login throttling, audit entries and the SDRTrunk IP allowlist) comes from
  `X-Forwarded-For`, which `cloudflared` sets. Open-P25 trusts that header only from `OPEN_P25_TRUSTED_PROXIES` (default:
  loopback and Docker bridge networks). If cloudflared runs with its own LAN IP (for example on Unraid's `br0`), add that
  IP to the variable. Without that setting, every tunnel user appears to have cloudflared's IP, so one person's failed logins would throttle everyone.
