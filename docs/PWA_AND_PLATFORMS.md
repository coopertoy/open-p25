# PWA, notifications and platform limitations

Open-P25 is a Progressive Web App. Browsers allow these features only on **HTTPS** (or `localhost`), so use
Cloudflare Tunnel or another TLS reverse proxy for anything beyond a quick LAN test.

## Installing

* **Android / Chrome / Edge (desktop):** use the browser's *Install app* menu entry or the install prompt.
* **iOS / iPadOS (Safari):** use Share → **Add to Home Screen**.

## Notifications

Users turn on notifications under **Account → Notifications**, choosing per device which paging events and talkgroups they want.
The server sends Web Push messages signed with VAPID keys, which are generated automatically on first start.

* **iOS:** Web Push works **only** for an app added to the Home Screen, on iOS/iPadOS **16.4 or later**. Open Open-P25 from the
  Home Screen icon and turn on notifications there. A Safari tab cannot receive push.
* **Android:** Chrome may delay notifications under battery optimization. Exempt the browser if pages arrive late.
* **Desktop:** the OS notification settings for the browser must allow notifications.
* Notifications respect each user's talkgroup permissions. A user is never notified about traffic they cannot access.

## Audio autoplay

Browsers block audio until the user has interacted with the page. The Scanner shows a *Tap to start* overlay when this happens.
After one tap, queued calls play automatically for the rest of the session.

* **iOS:** audio stops when the screen locks or Safari goes to the background. Keep the app in the foreground for live scanning.
* **Background playback** on mobile is not guaranteed on any platform. Use a dedicated device account for continuous listening.

## Kiosk / dedicated devices

Create a **device account** (Admin → Users → Devices) for wall displays or dispatch consoles:

* A device account can hold one session at a time. A second login attempt is refused until an admin releases the device.
* The session never expires, so the device stays signed in across reboots.
* The Scanner asks for a **screen Wake Lock** so the display stays on (supported in Chrome, Edge, and Safari 16.4+).
* For full-screen kiosks, use Chrome with `--kiosk --autoplay-policy=no-user-gesture-required` so that no tap is needed.
