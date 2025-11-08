# MySQL Schema Explorer - Deployment Guide

This guide provides comprehensive instructions for deploying the MySQL Schema Explorer application to a Linux host.

## Table of Contents

- [Prerequisites](#prerequisites)
- [Method 1: Docker Deployment (Recommended)](#method-1-docker-deployment-recommended)
- [Method 2: Systemd Service (Production)](#method-2-systemd-service-production)
- [Method 3: Nginx Reverse Proxy (Production with SSL)](#method-3-nginx-reverse-proxy-production-with-ssl)
- [Method 4: Docker with Nginx Reverse Proxy](#method-4-docker-with-nginx-reverse-proxy)
- [Security Recommendations](#security-recommendations)
- [Monitoring and Maintenance](#monitoring-and-maintenance)
- [Troubleshooting](#troubleshooting)
- [Quick Start Summary](#quick-start-summary)

---

## Prerequisites

On your Linux host, you'll need:
- **Docker and Docker Compose** (recommended) OR
- **Python 3.11+** (for non-Docker deployment)

---

## Method 1: Docker Deployment (Recommended)

### Step 1: Install Docker and Docker Compose

```bash
# Update package index
sudo apt update

# Install Docker
sudo apt install -y docker.io docker-compose

# Start and enable Docker
sudo systemctl start docker
sudo systemctl enable docker

# Add your user to docker group (optional, to run without sudo)
sudo usermod -aG docker $USER
# Log out and back in for this to take effect
```

### Step 2: Clone the Repository

```bash
cd /opt  # or your preferred location
git clone https://github.com/jsherman999/Generic_mysql_querytool.git
cd Generic_mysql_querytool
git checkout claude/linux-container-app-plan-011CUp9GkkkUeHyegHroxNxk
```

### Step 3: Deploy with Docker Compose

```bash
# Build and start the container
docker-compose up -d --build

# Verify it's running
docker-compose ps
docker-compose logs -f
```

### Step 4: Access the Application

Open your browser to: `http://your-server-ip:8000`

### Step 5: Configure Firewall (if needed)

```bash
# Ubuntu/Debian with UFW
sudo ufw allow 8000/tcp
sudo ufw reload

# CentOS/RHEL with firewalld
sudo firewall-cmd --permanent --add-port=8000/tcp
sudo firewall-cmd --reload
```

### Management Commands

```bash
# Stop the application
docker-compose stop

# Start the application
docker-compose start

# Restart the application
docker-compose restart

# View logs
docker-compose logs -f

# Update the application
git pull
docker-compose down
docker-compose up -d --build

# Stop and remove containers
docker-compose down
```

---

## Method 2: Systemd Service (Production)

### Step 1: Create Environment File

```bash
sudo mkdir -p /opt/mysql-explorer
cd /opt/mysql-explorer

# Clone the repository
git clone https://github.com/jsherman999/Generic_mysql_querytool.git .
git checkout claude/linux-container-app-plan-011CUp9GkkkUeHyegHroxNxk

# Create environment file
sudo tee /opt/mysql-explorer/.env <<EOF
APP_HOST=0.0.0.0
APP_PORT=8000
CONN_TTL_MIN=30
EXPORT_TTL_MIN=60
MAX_EXPORT_MB=1024
EXPORT_DIR=/var/lib/mysql-explorer/exports
EOF
```

### Step 2: Set Up Python Virtual Environment

```bash
# Install Python and pip
sudo apt install -y python3 python3-pip python3-venv

# Create virtual environment
python3 -m venv /opt/mysql-explorer/venv

# Install dependencies
/opt/mysql-explorer/venv/bin/pip install -r /opt/mysql-explorer/requirements.txt

# Create exports directory
sudo mkdir -p /var/lib/mysql-explorer/exports
sudo chown -R $USER:$USER /var/lib/mysql-explorer
```

### Step 3: Create Systemd Service

```bash
sudo tee /etc/systemd/system/mysql-explorer.service <<'EOF'
[Unit]
Description=MySQL Schema Explorer
After=network.target

[Service]
Type=simple
User=www-data
Group=www-data
WorkingDirectory=/opt/mysql-explorer
Environment="PATH=/opt/mysql-explorer/venv/bin"
EnvironmentFile=/opt/mysql-explorer/.env
ExecStart=/opt/mysql-explorer/venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
```

### Step 4: Set Permissions

```bash
sudo chown -R www-data:www-data /opt/mysql-explorer
sudo chown -R www-data:www-data /var/lib/mysql-explorer
```

### Step 5: Start the Service

```bash
# Reload systemd
sudo systemctl daemon-reload

# Enable service to start on boot
sudo systemctl enable mysql-explorer

# Start the service
sudo systemctl start mysql-explorer

# Check status
sudo systemctl status mysql-explorer

# View logs
sudo journalctl -u mysql-explorer -f
```

---

## Method 3: Nginx Reverse Proxy (Production with SSL)

### Step 1: Install Nginx

```bash
sudo apt install -y nginx certbot python3-certbot-nginx
```

### Step 2: Configure Nginx

```bash
sudo tee /etc/nginx/sites-available/mysql-explorer <<'EOF'
server {
    listen 80;
    server_name your-domain.com;  # Change this to your domain

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # Increase timeouts for long queries
        proxy_read_timeout 300s;
        proxy_connect_timeout 75s;
    }

    # Limit request size for security
    client_max_body_size 10M;
}
EOF

# Enable the site
sudo ln -s /etc/nginx/sites-available/mysql-explorer /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl restart nginx
```

### Step 3: Add SSL with Let's Encrypt

```bash
sudo certbot --nginx -d your-domain.com
```

### Step 4: Update Application to Bind to Localhost

Edit `/opt/mysql-explorer/.env`:
```bash
APP_HOST=127.0.0.1  # Only accessible via Nginx
APP_PORT=8000
```

Then restart:
```bash
sudo systemctl restart mysql-explorer
```

---

## Method 4: Docker with Nginx Reverse Proxy

### Step 1: Create docker-compose with Nginx

Create `docker-compose.prod.yml`:

```bash
cat > docker-compose.prod.yml <<'EOF'
version: "3.9"
services:
  schema-explorer:
    build: .
    expose:
      - "8000"
    environment:
      - APP_HOST=0.0.0.0
      - APP_PORT=8000
      - CONN_TTL_MIN=30
      - EXPORT_TTL_MIN=60
      - MAX_EXPORT_MB=1024
    restart: unless-stopped
    networks:
      - mysql-explorer-net

  nginx:
    image: nginx:alpine
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - ./nginx.conf:/etc/nginx/conf.d/default.conf
      - ./ssl:/etc/nginx/ssl  # SSL certificates
    depends_on:
      - schema-explorer
    restart: unless-stopped
    networks:
      - mysql-explorer-net

networks:
  mysql-explorer-net:
    driver: bridge
EOF
```

### Step 2: Create Nginx Configuration

```bash
cat > nginx.conf <<'EOF'
server {
    listen 80;
    server_name _;

    location / {
        proxy_pass http://schema-explorer:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 300s;
    }

    client_max_body_size 10M;
}
EOF
```

### Step 3: Deploy

```bash
docker-compose -f docker-compose.prod.yml up -d --build
```

---

## Security Recommendations

### 1. **Restrict Access**

Use firewall rules to limit access:
```bash
# Only allow from specific IP
sudo ufw allow from 192.168.1.0/24 to any port 8000

# Or use Nginx with basic auth
sudo apt install apache2-utils
sudo htpasswd -c /etc/nginx/.htpasswd admin
```

Add to Nginx config:
```nginx
location / {
    auth_basic "Restricted Access";
    auth_basic_user_file /etc/nginx/.htpasswd;
    proxy_pass http://127.0.0.1:8000;
    ...
}
```

### 2. **Environment Variables**

Never commit `.env` files with real credentials. Use secrets management.

### 3. **Network Isolation**

If using Docker, create a dedicated network:
```bash
docker network create mysql-explorer-net
docker run -d --network mysql-explorer-net ...
```

### 4. **Resource Limits**

Add to systemd service:
```ini
[Service]
MemoryLimit=512M
CPUQuota=50%
```

Or for Docker Compose:
```yaml
services:
  schema-explorer:
    deploy:
      resources:
        limits:
          cpus: '0.5'
          memory: 512M
```

### 5. **MySQL User Permissions**

When connecting to MySQL databases:
- Use read-only MySQL users whenever possible
- Grant only necessary privileges (SELECT, SHOW, DESCRIBE)
- Never use root or admin accounts
- Create application-specific users:

```sql
CREATE USER 'schema_viewer'@'%' IDENTIFIED BY 'secure_password';
GRANT SELECT, SHOW VIEW ON database_name.* TO 'schema_viewer'@'%';
FLUSH PRIVILEGES;
```

---

## Monitoring and Maintenance

### Health Check

```bash
# Check application health
curl http://localhost:8000/healthz

# Or add to cron for monitoring
*/5 * * * * curl -f http://localhost:8000/healthz || systemctl restart mysql-explorer
```

### Log Rotation

For systemd service, logs are handled by journald. To limit:
```bash
sudo tee -a /etc/systemd/journald.conf <<EOF
SystemMaxUse=500M
EOF
sudo systemctl restart systemd-journald
```

For Docker, configure log rotation in `docker-compose.yml`:
```yaml
services:
  schema-explorer:
    logging:
      driver: "json-file"
      options:
        max-size: "10m"
        max-file: "3"
```

### Backup Strategy

The application is stateless, but you may want to backup:
- Configuration files (`/opt/mysql-explorer/.env`)
- Systemd service file (`/etc/systemd/system/mysql-explorer.service`)
- Nginx configuration (`/etc/nginx/sites-available/mysql-explorer`)

```bash
# Backup script example
#!/bin/bash
BACKUP_DIR="/backups/mysql-explorer/$(date +%Y%m%d)"
mkdir -p $BACKUP_DIR
cp /opt/mysql-explorer/.env $BACKUP_DIR/
cp /etc/systemd/system/mysql-explorer.service $BACKUP_DIR/
cp /etc/nginx/sites-available/mysql-explorer $BACKUP_DIR/
```

### Monitoring with Prometheus (Optional)

Add monitoring endpoint by installing `prometheus-fastapi-instrumentator`:

```bash
# Add to requirements.txt
prometheus-fastapi-instrumentator==6.1.0
```

Update `app/main.py`:
```python
from prometheus_fastapi_instrumentator import Instrumentator

# After app creation
Instrumentator().instrument(app).expose(app)
```

---

## Troubleshooting

### Check Application Logs

**Docker:**
```bash
docker-compose logs -f
```

**Systemd:**
```bash
sudo journalctl -u mysql-explorer -f
```

### Common Issues

#### Port already in use
```bash
sudo lsof -i :8000
# Kill the process or change APP_PORT
```

#### Permission denied
```bash
sudo chown -R www-data:www-data /opt/mysql-explorer
sudo chmod -R 755 /opt/mysql-explorer
```

#### Container won't start
```bash
docker-compose down
docker-compose up --build
docker-compose logs
```

#### Connection to MySQL fails
- Check MySQL host is accessible: `telnet mysql-host 3306`
- Verify MySQL user credentials
- Check MySQL allows remote connections
- Verify firewall rules on MySQL server

#### Export files not found
```bash
# Check export directory permissions
ls -la /tmp/exports  # or your EXPORT_DIR
sudo chown -R www-data:www-data /tmp/exports
```

#### Application crashes with memory errors
Increase memory limits:
```bash
# For systemd
sudo systemctl edit mysql-explorer
# Add:
[Service]
MemoryLimit=1G
```

### Enable Debug Logging

Set environment variable:
```bash
export LOG_LEVEL=DEBUG
```

Or add to `.env`:
```
LOG_LEVEL=DEBUG
```

---

## Performance Tuning

### For High-Traffic Deployments

1. **Increase worker processes:**

```bash
# In systemd service or docker command
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 4
```

2. **Use Gunicorn with Uvicorn workers:**

Add to `requirements.txt`:
```
gunicorn==21.2.0
```

Update start command:
```bash
gunicorn app.main:app -w 4 -k uvicorn.workers.UvicornWorker -b 0.0.0.0:8000
```

3. **Add Redis for session management** (if needed):

```yaml
# docker-compose.yml
services:
  redis:
    image: redis:alpine
    networks:
      - mysql-explorer-net
```

---

## Quick Start Summary

### Fastest Deployment (Docker)

```bash
# Install Docker
sudo apt update && sudo apt install -y docker.io docker-compose

# Clone and deploy
git clone https://github.com/jsherman999/Generic_mysql_querytool.git
cd Generic_mysql_querytool
git checkout claude/linux-container-app-plan-011CUp9GkkkUeHyegHroxNxk
docker-compose up -d --build

# Check status
docker-compose logs -f
```

Access at: `http://your-server-ip:8000`

### Production Deployment (Systemd + Nginx + SSL)

```bash
# Clone repository
sudo git clone https://github.com/jsherman999/Generic_mysql_querytool.git /opt/mysql-explorer
cd /opt/mysql-explorer
git checkout claude/linux-container-app-plan-011CUp9GkkkUeHyegHroxNxk

# Set up Python
python3 -m venv venv
venv/bin/pip install -r requirements.txt

# Create systemd service (see Method 2)
sudo systemctl enable mysql-explorer
sudo systemctl start mysql-explorer

# Set up Nginx with SSL (see Method 3)
sudo apt install nginx certbot python3-certbot-nginx
# Configure nginx and run certbot
```

Access at: `https://your-domain.com`

---

## Environment Variables Reference

| Variable | Default | Description |
|----------|---------|-------------|
| `APP_HOST` | `0.0.0.0` | Host to bind the application to |
| `APP_PORT` | `8000` | Port to bind the application to |
| `CONN_TTL_MIN` | `30` | Connection time-to-live in minutes |
| `EXPORT_TTL_MIN` | `60` | Export file time-to-live in minutes |
| `MAX_EXPORT_MB` | `1024` | Maximum export file size in MB |
| `EXPORT_DIR` | `/tmp/exports` | Directory for export files |

---

## Support and Updates

For issues, feature requests, or contributions:
- GitHub: https://github.com/jsherman999/Generic_mysql_querytool
- Report issues: Create a GitHub issue with deployment logs

To update to the latest version:
```bash
cd /opt/mysql-explorer  # or your installation directory
git pull origin claude/linux-container-app-plan-011CUp9GkkkUeHyegHroxNxk
docker-compose down && docker-compose up -d --build
# OR
sudo systemctl restart mysql-explorer
```
