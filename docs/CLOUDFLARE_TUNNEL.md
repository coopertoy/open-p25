# Cloudflare Tunnel

Open-P25 works behind a Cloudflare Tunnel (`cloudflared`) without exposing any ports.

## Setup

1. Run `cloudflared`. You can use the Unraid *Cloudflared* container or the `cloudflare/cloudflared` image on the same Docker network.
2. In the Zero Trust dashboard, go to **Networks → Tunnels → your tunnel → Public Hostname** and add:
   * Hostname: `scanner.example.com`
   * Service: `http://open-p25:8000` (or `http://<unraid-ip>:8000`)
3. WebSockets are enabled by default for Cloudflare zones. Check that **Network → WebSockets** is on for the zone,
   because live scanning depends on it.

## Things to know

* **HTTPS matters.** Service workers, push notifications, install-to-home-screen and Wake Lock need a secure context.
  Over the tunnel, the browser sees HTTPS, and Open-P25 marks its session cookie `Secure` based on `X-Forwarded-Proto`.
* **Cloudflare Access is optional.** If you add an Access policy, SDRTrunk cannot pass it. In that case, either expose the upload endpoint
  (`/api/call-upload`) on a LAN address only (recommended: SDRTrunk usually runs on the same network), or add an Access bypass
  rule for that path and protect it with the SDRTrunk API key plus an IP allowlist. MCP clients also need a bypass or a service token for `/mcp`.
* **Do not let Cloudflare cache** `/api/*`. The default rules leave non-static responses uncached. Do not add "Cache Everything" rules.
* **Upload size:** Cloudflare limits request bodies to 100 MB on most plans. Individual calls are far smaller, but this limit
  matters if you upload a large file through `/api/call-upload` for testing.
* Idle WebSockets are closed after about 100 s by Cloudflare. The server pings every 20 s and the client every 25 s, which
  keeps connections open. The client reconnects automatically if a connection drops anyway.
* The real client IP (used for login throttling, audit entries and the SDRTrunk IP allowlist) comes from `X-Forwarded-For`, which
  `cloudflared` sets. Open-P25 trusts that header only from `OPEN_P25_TRUSTED_PROXIES` (default: loopback and Docker bridge
  networks). If cloudflared runs with its own LAN IP (for example on Unraid's `br0`), add that IP to the variable. Traffic that arrives through the tunnel appears to come from the `cloudflared` container. For that reason, an SDRTrunk IP allowlist works best when SDRTrunk uploads directly over the LAN.
