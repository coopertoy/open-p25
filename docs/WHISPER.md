# Whisper transcription

Open-P25 does not run a speech model itself. It sends a copy of each stored recording to a Whisper service you already run,
and the original audio is never changed. Configure it under **Admin → Integrations → Whisper transcription**.

| Service type | Typical software | Address format |
|---|---|---|
| Wyoming protocol | `wyoming-faster-whisper` (the Home Assistant Whisper container, usually port **10300**) | `tcp://192.168.1.50:10300` |
| OpenAI-compatible | faster-whisper-server / Speaches, LocalAI, whisper.cpp server | `http://192.168.1.50:8000` |
| whisper-asr-webservice | `onerahmet/openai-whisper-asr-webservice` | `http://192.168.1.50:9000` |

Use **Test connection** before enabling. For Wyoming it sends a `describe` request and lists the models the service offers. For
OpenAI-compatible services it lists `/v1/models`. The test also says which of your settings the chosen service type ignores.

## What each service type actually uses

| Setting | OpenAI-compatible | whisper-asr-webservice | Wyoming |
|---|---|---|---|
| Model | sent | not sent (chosen when the service starts) | sent as the model name. wyoming-faster-whisper uses the model it was started with |
| Language | sent | sent | sent |
| Translate to English | yes | yes | **no** |
| Initial prompt / vocabulary | sent | sent | **no** (the protocol has no prompt field) |
| Temperature | sent | no | no |
| Additional options (JSON) | passed through | passed through | no |
| API key | Bearer header | Bearer header | no |

The admin page shows a notice whenever a configured setting is not sent for the selected type.

## Wyoming details

Open-P25 decodes the recording with ffmpeg into 16 kHz mono 16-bit PCM in memory. It sends `transcribe` (with the
language), then `audio-start`, one-second `audio-chunk` events and `audio-stop`, and reads the `transcript` reply. The Open-P25 container
must reach the Wyoming port over the network. If both containers run on the same Unraid host, use the host's LAN IP and the published
port, for example `tcp://192.168.1.50:10300`.

## Queue, outages and retries

* **Recording never waits for Whisper.** Calls are stored first, and the transcription job is queued afterwards.
* **Outage** (connection refused, timeout, HTTP 5xx/429): the job keeps its place and **does not use up an attempt**.
  The whole queue pauses, and Open-P25 re-tests the service with one job at a time, waiting a little longer between tries
  (*First retry after* doubles up to *Maximum retry interval*). When the service answers, the queue resumes on its own.
  Saving the Whisper settings or pressing **Retry queued now** ends the pause right away.
* **Recording-specific failure** (the service rejects that file, or the audio cannot be decoded) uses one attempt.
  After **Give up after attempts** (default 5; 0 = never) the job is marked failed, and **Requeue failed** puts it back.
* Jobs that were running when the container stopped go back to the queue on start-up.
* The Queue panel shows queued, running, completed and failed counts, the oldest waiting job, any outage pause, and recent errors.

Only stored recordings are transcribed, and recordings shorter than *Skip recordings shorter than* are skipped. Transcripts are searchable
in Recall (all words must match; use `"quotes"` for a phrase and `OR` for alternatives). Only administrators can correct a transcript,
and the original Whisper text is kept.
