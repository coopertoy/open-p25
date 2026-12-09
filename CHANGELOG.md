# Changelog

## 0.3.0

**Recall playback**
* Continuous playback now always runs **oldest to newest**, like the traffic was heard on the radio, whatever order the
  list is sorted in. “Play results continuously” starts at the oldest matching call across all pages.
* New **Play from here** (▶▶ on each row, and in the call details) plays that call and then every newer call in order.
* Playback fetches calls in time order on its own, so it crosses result pages, keeps going into calls that arrive while it
  plays, and the list follows along to the page of the call that is playing.
* New **Newest first / Oldest first** sort switch above the results (remembered per browser, default newest first).
* The search API takes `after_id` (a keyset cursor) and `count: false`.

**Exports**
* New export type **Combined MP3** (`combined_mp3`): every matching call joined into one MP3, oldest first, with a
  1-second pause after each call. Calls that overlapped are played one after the other, never mixed. The ZIP contains:
  * `radio-traffic.mp3` (mono, 16 kHz, 32 kbps, about 14 MB per hour of traffic) with an ID3 **chapter per call**
    (date/time · talkgroup · radio);
  * `call-index.txt` and `call-index.csv`, listing where each call starts in the MP3 (e.g. `00:03:15`) with its real date/time,
    talkgroup, radio and transcript.
* The **bundle** now also contains the combined MP3 and its index in `combined/`.
* The original recordings are never changed: the combined MP3 is a new, re-encoded file. The export checks free disk
  space first and fails with a clear message if there is not enough, or if no matching call has playable audio.
* The MCP `create_export` tool accepts `combined_mp3`.

## 0.2.0

**SDRTrunk**
* Fixed: real SDRTrunk calls were rejected with `incomplete call data: no talkgroup` while the connection test passed.
  SDRTrunk's Java client offers an HTTP/2 (h2c) upgrade on every upload, and uvicorn's default parser then dropped the body.
  The container now starts with `python -m app`, which uses the h11 parser. A separate proxy is no longer needed.
  The fix was checked with a real Java `HttpClient` and SDRTrunk's own upload code against the built image.
* The connection test now fails while Open-P25 cannot store calls (ingest off, recordings folder unwritable, below minimum
  free space), so SDRTrunk holds calls in its own queue instead of having them refused.
* The minimum free space setting is now the threshold that is actually enforced (previously a fixed 50 MB).
* Rejected uploads are logged with the fields received, body size and upgrade header (never the key or audio). Connection tests,
  stored calls and rejections are counted separately on the dashboard, SDRTrunk page and Diagnostics.
* Talkgroups and radios show SDRTrunk's labels / talker aliases until an administrator names them. Admin names are never overwritten.
* Docs corrected: SDRTrunk does **not** resend an upload that got an error answer (verified from its source).
* `X-Forwarded-For` is now trusted only from `OPEN_P25_TRUSTED_PROXIES` (default loopback + Docker bridge networks)
  instead of from any address.

**Whisper**
* New: Wyoming protocol support (`wyoming-faster-whisper`, the Home Assistant Whisper container), with a connection test that lists models.
* Fixed retry accounting: service outages no longer use up a recording's attempts. The queue pauses with back-off and
  probes with one job at a time, then resumes on its own. Only recording-specific failures count (default limit 5).
* The admin page shows which settings the selected service type ignores.

**Paging**
* Newly heard talkgroups are checked for two-tone pages by default (configurable). The Paging page shows how many talkgroups
  are monitored, warns when none are, and can turn monitoring on for all talkgroups.

**Interface**
* Phone layout: collapsible talkgroup list on the Scanner, transcripts in the scanner history, Recall results as cards,
  foldable Recall filters, sideways-scrolling admin tables, larger touch targets, full-screen dialogs.
* Recall: `OR` in transcript search (`fire OR smoke`), clickable case-number badges that show the whole traffic group, and
  "Show all calls" in the call details.

## 0.1.0 – initial release

* SDRTrunk ingest (Rdio Scanner upload format) with deduplication, API key and IP allowlist.
* Live multi-talkgroup scanner with per-user queue and 25-call history.
* Recall with combined filters, full-text transcript search, continuous playback, traffic groups, protection and exports
  (PDF, XLSX, audio ZIP, bundle).
* Whisper transcription (OpenAI-compatible and whisper-asr-webservice) with retry queue and admin corrections.
* Two-tone paging detection with radio ID group association and Web Push notifications.
* Administration: users, single-device accounts, profiles, directory, categories, storage, retention, backups, audit log,
  diagnostics and dashboard.
* Built-in MCP server with scoped, audited bearer tokens.
* PWA with light/dark themes. Docker image for Unraid. Cloudflare Tunnel compatible.
