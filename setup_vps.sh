#!/bin/bash
# NOMAD SERVER - VPS SETUP SCRIPT
# Instala e configura API + Velocity na nuvem

set -e

echo "=================================================="
echo "NOMAD SERVER - VPS SETUP"
echo "=================================================="

# ============================================================================
# VERIFICAÇÕES
# ============================================================================

if [ "$EUID" -ne 0 ]; then 
    echo "Este script deve ser rodado como root"
    exit 1
fi

if ! command -v python3 &> /dev/null; then
    echo "Python 3 não encontrado. Instalando..."
    apt update && apt install -y python3 python3-pip
fi

java_major=0
if command -v java &> /dev/null; then
    java_major=$(java -version 2>&1 | sed -n '1s/.*version "\([0-9]*\).*/\1/p')
fi
if [ "${java_major:-0}" -lt 25 ]; then
    echo "Instalando Java 25 (necessário para Minecraft 26.1+ e Velocity)..."
    apt install -y wget gnupg
    wget -qO- https://apt.corretto.aws/corretto.key | gpg --dearmor -o /usr/share/keyrings/corretto-keyring.gpg
    echo "deb [signed-by=/usr/share/keyrings/corretto-keyring.gpg] https://apt.corretto.aws stable main" > /etc/apt/sources.list.d/corretto.list
    apt update
    apt install -y java-25-amazon-corretto-jdk
    update-alternatives --auto java
fi
java_major=$(java -version 2>&1 | sed -n '1s/.*version "\([0-9]*\).*/\1/p')
if [ "${java_major:-0}" -lt 25 ]; then
    echo "Java 25 não ficou ativo. Confira as alternativas Java desta VM."
    exit 1
fi

# ============================================================================
# DIRETÓRIOS
# ============================================================================

NOMAD_HOME="/opt/nomad"
NOMAD_API="$NOMAD_HOME/api"
NOMAD_DATA="$NOMAD_HOME/data"
NOMAD_LOGS="$NOMAD_HOME/logs"
NOMAD_USER="nomad"
NOMAD_SECRETS="$NOMAD_HOME/secrets"
NOMAD_SSH_KEY_PATH="$NOMAD_SECRETS/oracle_ssh_key"
NOMAD_SSH_KNOWN_HOSTS_PATH="$NOMAD_SECRETS/known_hosts"
ORACLE_IP="${NOMAD_ORACLE_HOST:-163.176.54.0}"
NOMAD_FRP_HOME="$NOMAD_HOME/frp"
NOMAD_FRP_TOKEN_PATH="$NOMAD_SECRETS/frp_token"
FRP_VERSION="0.72.0"

mkdir -p "$NOMAD_HOME" "$NOMAD_API" "$NOMAD_DATA" "$NOMAD_LOGS" "$NOMAD_FRP_HOME"

# ============================================================================
# USUÁRIO NOMAD
# ============================================================================

if ! id "$NOMAD_USER" &>/dev/null; then
    echo "Criando usuário $NOMAD_USER..."
    useradd -r -s /bin/bash -d "$NOMAD_HOME" "$NOMAD_USER"
fi

chown -R "$NOMAD_USER:$NOMAD_USER" "$NOMAD_HOME"

mkdir -p "$NOMAD_SECRETS"
chown "$NOMAD_USER:$NOMAD_USER" "$NOMAD_SECRETS"
chmod 700 "$NOMAD_SECRETS"
if [ ! -f "$NOMAD_SSH_KEY_PATH" ]; then
    ssh-keygen -q -t ed25519 -N "" -f "$NOMAD_SSH_KEY_PATH"
fi
chown "$NOMAD_USER:$NOMAD_USER" "$NOMAD_SSH_KEY_PATH" "$NOMAD_SSH_KEY_PATH.pub"
chmod 600 "$NOMAD_SSH_KEY_PATH"
chmod 644 "$NOMAD_SSH_KEY_PATH.pub"

# This SSH key is generated on this host for its own API automation as ubuntu.
# The desktop launcher must use a separate private key kept on each player's PC.
read -r host_key_type host_key_data _ < /etc/ssh/ssh_host_ed25519_key.pub
printf '%s %s %s\n' "$ORACLE_IP" "$host_key_type" "$host_key_data" > "$NOMAD_SSH_KNOWN_HOSTS_PATH"
chown "$NOMAD_USER:$NOMAD_USER" "$NOMAD_SSH_KNOWN_HOSTS_PATH"
chmod 600 "$NOMAD_SSH_KNOWN_HOSTS_PATH"

# Instala FRP a partir do release oficial e valida o SHA-256 antes de usar.
case "$(uname -m)" in
    x86_64) FRP_ARCH="amd64"; FRP_SHA256="daf719b32ca2778770bb92955e231a07414d754378b9af328aa2642862479804" ;;
    aarch64|arm64) FRP_ARCH="arm64"; FRP_SHA256="02180b857480302fd934e9ddbd50fe2f73229f99062f88756abc6de9df5e95cf" ;;
    *) echo "Arquitetura não suportada pelo FRP: $(uname -m)"; exit 1 ;;
esac
apt install -y curl ca-certificates
FRP_ARCHIVE="$NOMAD_FRP_HOME/frp_${FRP_VERSION}_linux_${FRP_ARCH}.tar.gz"
FRP_URL="https://github.com/fatedier/frp/releases/download/v${FRP_VERSION}/frp_${FRP_VERSION}_linux_${FRP_ARCH}.tar.gz"
curl --fail --location --retry 3 "$FRP_URL" --output "$FRP_ARCHIVE"
echo "$FRP_SHA256  $FRP_ARCHIVE" | sha256sum --check --status || { rm -f "$FRP_ARCHIVE"; echo "A verificação do FRP falhou."; exit 1; }
FRP_EXTRACT="$NOMAD_FRP_HOME/extract"
rm -rf "$FRP_EXTRACT"
mkdir -p "$FRP_EXTRACT"
tar -xzf "$FRP_ARCHIVE" --strip-components=1 -C "$FRP_EXTRACT"
install -m 0755 "$FRP_EXTRACT/frps" /usr/local/bin/frps
rm -rf "$FRP_EXTRACT" "$FRP_ARCHIVE"

openssl rand -hex 32 > "$NOMAD_FRP_TOKEN_PATH"
chown "$NOMAD_USER:$NOMAD_USER" "$NOMAD_FRP_TOKEN_PATH"
chmod 600 "$NOMAD_FRP_TOKEN_PATH"
cat > "$NOMAD_FRP_HOME/frps.toml" <<EOF
bindAddr = "0.0.0.0"
bindPort = 7000
proxyBindAddr = "0.0.0.0"
auth.method = "token"
auth.tokenSource.type = "file"
auth.tokenSource.file.path = "$NOMAD_FRP_TOKEN_PATH"
EOF
chown "$NOMAD_USER:$NOMAD_USER" "$NOMAD_FRP_HOME/frps.toml"
chmod 600 "$NOMAD_FRP_HOME/frps.toml"
cat > /etc/systemd/system/pear-frps.service <<EOF
[Unit]
Description=Pear FRP server
After=network-online.target
Wants=network-online.target

[Service]
User=$NOMAD_USER
Group=$NOMAD_USER
ExecStart=/usr/local/bin/frps -c $NOMAD_FRP_HOME/frps.toml
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadOnlyPaths=$NOMAD_FRP_HOME $NOMAD_FRP_TOKEN_PATH

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now pear-frps.service

# ============================================================================
# PYTHON DEPENDENCIES
# ============================================================================

echo "Instalando dependências Python..."
apt install -y openssh-client
pip3 install fastapi "uvicorn[standard]" pydantic aiosqlite python-dotenv requests psutil boto3 google-auth google-auth-oauthlib google-auth-httplib2 google-api-python-client

# ============================================================================
# COPIAR ARQUIVOS
# ============================================================================

echo "Copiando arquivos da API..."
cp nomad_api.py "$NOMAD_API/"
cp world_manager.py "$NOMAD_API/"

# ============================================================================
# CONFIGURAÇÃO
# ============================================================================

cat > "$NOMAD_HOME/.env" <<EOF
NOMAD_API_KEY=$(openssl rand -hex 32)
NOMAD_API_URL=http://localhost:5000
NOMAD_ORACLE_HOST=$ORACLE_IP
NOMAD_SSH_KEY_PATH=$NOMAD_SSH_KEY_PATH
NOMAD_SSH_KEY_FILE=$NOMAD_SSH_KEY_PATH
NOMAD_SSH_KNOWN_HOSTS=$NOMAD_SSH_KNOWN_HOSTS_PATH
NOMAD_SSH_KNOWN_HOSTS_FILE=$NOMAD_SSH_KNOWN_HOSTS_PATH
NOMAD_DB_PATH=$NOMAD_DATA/nomad_state.db
NOMAD_STORAGE_BACKEND=local
NOMAD_STORAGE_PATH=$NOMAD_DATA/storage

# S3 (opcional)
# AWS_S3_BUCKET=nomad-backups
# AWS_REGION=us-east-1
# AWS_ACCESS_KEY=
# AWS_SECRET_KEY=

# Google Drive (opcional)
# GDRIVE_FOLDER_ID=
# GDRIVE_SERVICE_ACCOUNT=

# Velocity
VELOCITY_RCON_HOST=127.0.0.1
VELOCITY_RCON_PORT=25575
VELOCITY_RCON_PASSWORD=$(openssl rand -hex 16)
EOF

chown "$NOMAD_USER:$NOMAD_USER" "$NOMAD_HOME/.env"
chmod 600 "$NOMAD_HOME/.env"

echo "Arquivo .env criado em $NOMAD_HOME/.env"
echo "NOMAD_API_KEY guardada no arquivo .env com permissões 600."

# ============================================================================
# SUPERVISORD (mantém API rodando)
# ============================================================================

echo "Configurando supervisord..."
apt install -y supervisor

cat > /etc/supervisor/conf.d/nomad-api.conf <<EOF
[program:nomad-api]
directory=$NOMAD_API
command=/bin/bash -lc 'set -a; source $NOMAD_HOME/.env; set +a; exec uvicorn nomad_api:app --host 127.0.0.1 --port 5000'
user=$NOMAD_USER
autostart=true
autorestart=true
stderr_logfile=$NOMAD_LOGS/api.err.log
stdout_logfile=$NOMAD_LOGS/api.out.log
environment=PATH="/usr/local/bin:/usr/bin:/bin:$NOMAD_HOME/bin"
EOF

systemctl restart supervisor
supervisorctl update

echo "API iniciada via supervisord"

# ============================================================================
# NGINX (reverse proxy + SSL)
# ============================================================================

echo "Configurando nginx..."
apt install -y nginx certbot python3-certbot-nginx

cat > /etc/nginx/sites-available/nomad <<EOF
upstream nomad_api {
    server 127.0.0.1:5000;
}

server {
    listen 127.0.0.1:80;
    server_name _;

    location / {
        proxy_pass http://nomad_api;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }
}
EOF

ln -sf /etc/nginx/sites-available/nomad /etc/nginx/sites-enabled/
nginx -t && systemctl restart nginx

echo "Nginx configurado (HTTP apenas, configure SSL depois)"

# ============================================================================
# FIREWALL
# ============================================================================

echo "Configurando firewall..."
ufw --force enable
ufw default deny incoming
ufw default allow outgoing
ufw allow ssh
ufw allow 7000/tcp   # FRP client connections
ufw allow 25565/tcp  # Velocity public entry
ufw allow 24454/udp  # Voice chat relay
ufw deny 25577/tcp   # FRP backend port must not be public

# ============================================================================
# MONITORAMENTO
# ============================================================================

mkdir -p "$NOMAD_DATA/backups"

# Cron job para backups diários do banco de dados
cat >> /etc/crontab <<EOF
0 2 * * * $NOMAD_USER cp $NOMAD_DATA/nomad_state.db $NOMAD_DATA/backups/nomad_state_\$(date +\%Y\%m\%d).db.backup
0 3 * * 0 $NOMAD_USER find $NOMAD_DATA/backups -mtime +30 -delete
EOF

# ============================================================================
# SUMMARY
# ============================================================================

echo ""
echo "=================================================="
echo "SETUP COMPLETO!"
echo "=================================================="
echo ""
echo "Informações importantes:"
echo "  Fingerprint SSH do host (copie para o launcher):"
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub -E sha256 | awk '{print "    " $2}'
echo "  Diretório: $NOMAD_HOME"
echo "  Logs: $NOMAD_LOGS"
echo "  API URL: http://localhost:5000"
echo ""
echo "Próximos passos:"
echo "  1. Configure SSL com: certbot --nginx -d seu-dominio.com"
echo "  2. Baixe Velocity: https://velocitypowered.com/"
echo "  3. Adicione esta chave pública ao authorized_keys do servidor Oracle:"
echo "     $NOMAD_SSH_KEY_PATH.pub"
cat "$NOMAD_SSH_KEY_PATH.pub"
echo "     (Essa chave é só para a API no servidor. No launcher, selecione uma chave privada própria do seu PC.)"
echo "  4. Compile o plugin Velocity e coloque em plugins/"
echo "  5. Configure velocity.toml com backend dummy"
echo "  6. Inicie Velocity com: java -jar velocity.jar"
echo ""
echo "Teste a API:"
echo "  Configure the X-API-Key header from the protected .env file."
echo ""
