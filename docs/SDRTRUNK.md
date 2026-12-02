# SDRTrunk configuration

SDRTrunk **pushes** finished calls to Open-P25. It uses SDRTrunk's built-in *Rdio Scanner* streaming output, and Open-P25 accepts that
exact upload format. SDRTrunk has no API that Open-P25 could poll by host and port, so the connection always goes from SDRTrunk to Open-P25.

## 1. In Open-P25

Under **Admin → Integrations → SDRTrunk**:

* Turn ingest on.
* Set an **API key**. An empty key accepts any key, which is fine on an isolated LAN.
* Optionally, restrict **Allowed IPs** to the SDRTrunk machine.
* Copy the **upload URL**: `http(s)://<open-p25-host>/api/call-upload`

## 2. In SDRTrunk

1. **View → User Preferences → Audio Record:** recording format MP3 is recommended, because files are much smaller than WAV.
2. **Playlist Editor → Streaming → New → Rdio Scanner**:
   * Name: `Open-P25`
   * Rdio Scanner URL: the upload URL from above
   * API Key: the key from above
   * System ID: any number. It identifies the system in Open-P25 (for example `1`)
   * Click **Test**. Open-P25 answers the connection test exactly as Rdio Scanner does, so the test should pass.
   * Save and enable the stream.
3. **Aliases:** for each alias (talkgroup) you want to send, add the action/option **Stream → Open-P25**. A common setup
   adds a talkgroup range alias (for example `0–65535`) with the stream option, so that every call is sent.
4. Make sure the decoder channels use that alias list.

## What is sent

Each call includes the system ID and label, talkgroup and talkgroup label/group, source radio ID, talker alias, frequency,
timestamp, patched talkgroups and the audio file. Talkgroups and radios are added to the directory the first time they are heard.
After that you can rename and categorize them under **Admin → Directory**.

## HTTP/2 upgrade requests (why older builds rejected real calls)

SDRTrunk's recording uploader uses Java's `HttpClient` with HTTP/2 preferred. On a plain `http://` URL
Java offers an HTTP/2 upgrade on every upload (`Connection: Upgrade, HTTP2-Settings`, `Upgrade: h2c`).
The connection test uses a separate HTTP/1.1 client, so it never sends that offer.

Open-P25 0.1.0 ran uvicorn's default HTTP parser. That parser drops the request body after such an offer, so the test
passed while every real call failed with `incomplete call data: no talkgroup`. You also saw `Unsupported upgrade request` and
`Invalid HTTP request received` in the log. Since 0.2.0 the container starts with `python -m app`, which uses
uvicorn's h11 parser. That parser declines the upgrade, reads the whole call and answers over HTTP/1.1, and Java accepts that.
The automated tests include a real Java `HttpClient` run, and the image was checked with SDRTrunk's own upload code.

**A proxy in front is no longer required.** If you added an Nginx proxy to work around this, keep it until direct
uploads are confirmed:

1. Add a **second** Rdio Scanner stream in SDRTrunk that points directly at `http://<server>:8000/api/call-upload`,
   and assign it to one busy talkgroup alias.
2. Under **Admin → Integrations → SDRTrunk**, check that **calls stored** increases and no "Upload rejected" events appear.
3. Then point the main stream directly at Open-P25, remove the test stream, and retire the proxy.

## Reliability: what SDRTrunk does when an upload fails

This section is based on SDRTrunk's `RdioScannerBroadcaster` source (master branch, December 2026). Check your version's release notes
if you run an older build.

* **An upload that gets an error answer, or no answer, is not resent.** SDRTrunk logs it as failed, increments the stream's
  error count and drops that call. Open-P25 never answers an error for a call it stored.
* After a failure, SDRTrunk marks the stream as having a temporary error and re-runs its **connection test**. While the test fails,
  new calls wait **in memory** and are sent once the test passes. Calls older than the stream's **maximum recording age**
  are dropped, and the in-memory queue is lost if SDRTrunk restarts.
* Open-P25 makes the connection test **fail on purpose** when it cannot store calls: ingest is switched off, the
  recordings folder is not writable, or free space is below **Storage → Minimum free space**. Calls then wait
  in SDRTrunk instead of being refused one at a time.
* Duplicates are detected by system, talkgroup, radio, timestamp and an audio hash. They are acknowledged with
  `duplicate call rejected`, which SDRTrunk treats as done.
* A passing connection test does **not** prove that calls arrive. The SDRTrunk page and Diagnostics show
  **calls stored**, **connection tests** and the **last rejection** separately. Rejected uploads are listed with the
  fields that arrived, the body size and any upgrade header. The API key and audio are never logged.
* The dashboard marks SDRTrunk as *stale* when no call has arrived for **Warn after no calls for (minutes)**, and as
  *failing* when uploads keep arriving without call data.

## Talkgroup and radio names

The first time a talkgroup is heard, it is added to the directory. It shows SDRTrunk's alias label (for example "Fire Dispatch")
until an administrator gives it a name. Names set in Open-P25 are never overwritten by SDRTrunk. The latest SDRTrunk label
stays visible next to the name under **Admin → Systems & Talkgroups**. Radios work the same way: they show SDRTrunk's talker alias until an
alias is set in Open-P25.

New talkgroups are checked for two-tone pages automatically. You can change this under **Admin → Two-Tone Paging → Detection &
association**, which also has "turn on for all".
