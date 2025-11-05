# MySQL Schema Explorer (FastAPI)

A containerized web application for exploring MySQL database schemas and executing SQL queries with an intuitive interface.

## Features

- Stylish web form for MySQL connections with SSL support
- Interactive schema visualization showing tables, columns, keys, and foreign key relationships
- SQL editor with syntax highlighting (CodeMirror)
- Separate error and output display boxes
- Results buffered to 100 lines (10 visible, scrollable)
- CSV/JSON export for full results
- Read-only mode by default with optional write access
- Connection pooling and automatic TTL management
- Docker containerization ready
- Health check endpoint

## Run locally

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

## Run with Docker

```bash
docker-compose up --build
```

## Access the Application

Open your browser to http://localhost:8000

## Environment Variables

- `APP_HOST` - Host to bind to (default: 0.0.0.0)
- `APP_PORT` - Port to bind to (default: 8000)
- `CONN_TTL_MIN` - Connection time-to-live in minutes (default: 30)
- `EXPORT_TTL_MIN` - Export file time-to-live in minutes (default: 60)
- `MAX_EXPORT_MB` - Maximum export file size in MB (default: 1024)
- `EXPORT_DIR` - Directory for export files (default: /tmp/exports)

## Security Notes

- Use least privilege MySQL users (prefer read-only)
- Connections auto-expire after inactivity
- Write operations blocked by default
- Export files auto-expire for safety
- Credentials never logged
