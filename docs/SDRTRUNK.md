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

## Reliability

* SDRTrunk retries any call that does not get HTTP 200. If Open-P25 is down, calls queue in SDRTrunk and arrive later.
* Duplicates are detected by system, talkgroup, radio, timestamp and an audio hash. They are acknowledged with
  `duplicate call rejected`, so SDRTrunk stops retrying them.
* If the disk is below **Storage → Minimum free space**, uploads are refused with an error, so that SDRTrunk keeps the calls queued.
  The dashboard shows a warning when this happens.
* The dashboard marks SDRTrunk as *stale* when no call has arrived for **Stale after (minutes)**.
