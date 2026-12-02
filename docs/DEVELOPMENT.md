# Development

## Backend

```bash
cd backend
python3.13 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
export OPEN_P25_DATA_DIR=$PWD/../.devdata OPEN_P25_ADMIN_PASSWORD=devpassword1
uvicorn app.main:app --reload --port 8000
pytest -q
```

`ffmpeg` must be on `PATH` (it is used for duration probing, tone detection and audio exports).

New schema changes: edit `app/models.py`, then run `alembic revision --autogenerate -m "..."` and review the generated file.

## Frontend

```bash
cd frontend
npm ci
npm run dev      # Vite on :5173, proxies /api, /mcp and the WebSocket to :8000
npm run build    # outputs dist/. The Docker image copies it to backend/static
```

## Simulating SDRTrunk

```bash
curl -F key=yourkey -F system=1 -F talkgroup=101 -F source=1234 -F dateTime=$(date +%s) \
     -F frequency=851012500 -F talkgroupLabel="Test TG" -F audio=@call.mp3 \
     http://localhost:8000/api/call-upload
```
