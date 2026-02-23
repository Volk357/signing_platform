#!/bin/bash
# =============================================================================
# Развёртывание «Подписание» на сервере Ubuntu с nginx
# =============================================================================
#
# Использование:
#   1. Скопируйте папку sign-web на сервер:
#      scp -r sign-web/ root@ваш-сервер:/opt/sign-web
#
#   2. Зайдите на сервер:
#      ssh root@ваш-сервер
#
#   3. Запустите этот скрипт:
#      cd /opt/sign-web
#
#      # Вариант A — SQLite (по умолчанию, просто):
#      bash deploy.sh ВАШ-ДОМЕН.ru
#
#      # Вариант B — PostgreSQL (рекомендуется для production):
#      bash deploy.sh ВАШ-ДОМЕН.ru --postgres
#
# =============================================================================

set -e

DOMAIN="${1:?Использование: bash deploy.sh ваш-домен.ru [--postgres]}"
USE_POSTGRES=0
if [ "$2" = "--postgres" ]; then
    USE_POSTGRES=1
fi

APP_DIR="/opt/sign-web"
APP_USER="signweb"
VENV_DIR="$APP_DIR/venv"

echo ""
echo "============================================"
echo "  Развёртывание: Подписание"
echo "  Домен: $DOMAIN"
if [ $USE_POSTGRES -eq 1 ]; then
    echo "  БД: PostgreSQL"
else
    echo "  БД: SQLite"
fi
echo "============================================"
echo ""

# --- 1. Пакеты ---
echo "[1/8] Установка пакетов..."
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip nginx certbot python3-certbot-nginx
if [ $USE_POSTGRES -eq 1 ]; then
    apt-get install -y -qq postgresql postgresql-contrib libpq-dev
fi

# --- 2. Пользователь ---
echo "[2/8] Создание пользователя..."
id -u $APP_USER &>/dev/null || useradd --system --no-create-home --shell /bin/false $APP_USER

# --- 3. PostgreSQL (если выбран) ---
DATABASE_URL=""
if [ $USE_POSTGRES -eq 1 ]; then
    echo "[3/8] Настройка PostgreSQL..."
    systemctl enable postgresql
    systemctl start postgresql

    DB_NAME="signweb"
    DB_USER="signweb"
    DB_PASS=$(python3 -c "import uuid; print(uuid.uuid4().hex[:16])")

    sudo -u postgres psql -tc "SELECT 1 FROM pg_roles WHERE rolname='$DB_USER'" | grep -q 1 || \
        sudo -u postgres psql -c "CREATE USER $DB_USER WITH PASSWORD '$DB_PASS';"
    sudo -u postgres psql -tc "SELECT 1 FROM pg_database WHERE datname='$DB_NAME'" | grep -q 1 || \
        sudo -u postgres psql -c "CREATE DATABASE $DB_NAME OWNER $DB_USER;"
    sudo -u postgres psql -c "GRANT ALL PRIVILEGES ON DATABASE $DB_NAME TO $DB_USER;"

    DATABASE_URL="postgresql://$DB_USER:$DB_PASS@localhost:5432/$DB_NAME"
    echo "  PostgreSQL: $DB_NAME (пользователь: $DB_USER)"
else
    echo "[3/8] SQLite — пропуск настройки СУБД..."
fi

# --- 4. Python venv ---
echo "[4/8] Виртуальное окружение Python..."
python3 -m venv "$VENV_DIR"
"$VENV_DIR/bin/pip" install --upgrade pip -q
"$VENV_DIR/bin/pip" install -r "$APP_DIR/requirements.txt" -q

# --- 5. Права ---
echo "[5/8] Настройка прав..."
mkdir -p "$APP_DIR/uploads"
chown -R $APP_USER:$APP_USER "$APP_DIR"

# --- 6. Генерируем секреты ---
SECRET_KEY=$(python3 -c "import uuid; print(uuid.uuid4().hex)")
ADMIN_PASSWORD=$(python3 -c "import uuid; print(uuid.uuid4().hex[:12])")

# --- 7. Инициализация БД ---
echo "[6/8] Инициализация базы данных..."
cd "$APP_DIR"
if [ -n "$DATABASE_URL" ]; then
    SECRET_KEY="$SECRET_KEY" ADMIN_PASSWORD="$ADMIN_PASSWORD" DATABASE_URL="$DATABASE_URL" \
        "$VENV_DIR/bin/python" -c "
import sys; sys.path.insert(0, '.')
from database import init_db; init_db()
"
else
    SECRET_KEY="$SECRET_KEY" ADMIN_PASSWORD="$ADMIN_PASSWORD" \
        "$VENV_DIR/bin/python" -c "
import sys; sys.path.insert(0, '.')
from database import init_db; init_db()
"
    chown $APP_USER:$APP_USER "$APP_DIR/database.db"
fi

# --- 7. Systemd ---
echo "[7/8] Настройка systemd..."

cat > /etc/systemd/system/sign-web.service << EOF
[Unit]
Description=Подписание — Веб-приложение для коллективной УКЭП
After=network.target
$([ $USE_POSTGRES -eq 1 ] && echo "After=postgresql.service")

[Service]
User=$APP_USER
Group=$APP_USER
WorkingDirectory=$APP_DIR
Environment="PATH=$VENV_DIR/bin"
Environment="SECRET_KEY=$SECRET_KEY"
Environment="ADMIN_LOGIN=admin"
Environment="ADMIN_PASSWORD=$ADMIN_PASSWORD"
Environment="LINK_EXPIRY_DAYS=14"
$([ -n "$DATABASE_URL" ] && echo "Environment=\"DATABASE_URL=$DATABASE_URL\"")
ExecStart=$VENV_DIR/bin/gunicorn --bind 127.0.0.1:5000 --workers 2 --timeout 120 app:app
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable sign-web
systemctl restart sign-web
echo "  Сервис запущен"

# --- 8. Nginx ---
echo "[8/8] Настройка nginx..."

cat > /etc/nginx/sites-available/sign-web << EOF
server {
    listen 80;
    server_name $DOMAIN;

    client_max_body_size 50M;

    location / {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 120s;
    }
}
EOF

ln -sf /etc/nginx/sites-available/sign-web /etc/nginx/sites-enabled/
rm -f /etc/nginx/sites-enabled/default 2>/dev/null || true
nginx -t && systemctl reload nginx

echo ""
echo "============================================"
echo "  ГОТОВО!"
echo "============================================"
echo ""
echo "  Сайт доступен: http://$DOMAIN"
if [ $USE_POSTGRES -eq 1 ]; then
echo "  БД: PostgreSQL ($DB_NAME)"
else
echo "  БД: SQLite ($APP_DIR/database.db)"
fi
echo ""
echo "  Следующий шаг — HTTPS (обязательно!):"
echo "  certbot --nginx -d $DOMAIN"
echo ""
echo "  ┌──────────────────────────────────────┐"
echo "  │  Логин:   admin                      │"
echo "  │  Пароль:  $ADMIN_PASSWORD                  │"
echo "  │                                      │"
echo "  │  СМЕНИТЕ ПАРОЛЬ СРАЗУ ПОСЛЕ ВХОДА!   │"
echo "  └──────────────────────────────────────┘"
echo ""
echo "  Настройки: /etc/systemd/system/sign-web.service"
echo "  Логи:      journalctl -u sign-web -f"
echo ""
