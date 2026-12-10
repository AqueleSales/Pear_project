"""
NOMAD SERVER - API DE ROTEAMENTO V0.2
Integração automática de rede com Oracle Cloud via SSH.
Centralizada: Evita Race Conditions no Velocity
"""

from fastapi import FastAPI, HTTPException, Security, Depends
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field, field_validator
from datetime import datetime
import aiosqlite
import hashlib
import hmac
import ipaddress
import os
import asyncio
import logging
import subprocess
import re
import shlex
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

# ============================================================================
# SETUP & CONFIG
# ============================================================================

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(title="Nomad Server API", version="2.0.0")

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = os.getenv("NOMAD_DB_PATH", str(BASE_DIR / "nomad_state.db"))
API_KEY = os.getenv("NOMAD_API_KEY")
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=True)

# Configurações da Nuvem Oracle
ORACLE_IP = os.getenv("NOMAD_ORACLE_HOST", "163.176.54.0")
SSH_KEY_PATH = os.getenv("NOMAD_SSH_KEY_PATH")
SSH_KNOWN_HOSTS_PATH = os.getenv("NOMAD_SSH_KNOWN_HOSTS")

# ============================================================================
# MODELS
# ============================================================================

class HostRegisterReq(BaseModel):
    player_uuid: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")
    player_name: str = Field(min_length=3, max_length=16, pattern=r"^[A-Za-z0-9_]+$")
    hardware_tier: str
    version: str = "26.1.2"

class TunnelUpdateReq(BaseModel):
    player_uuid: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")
    public_ip: str
    tunnel_port: int = Field(default=25565, ge=1, le=65535)

    @field_validator("public_ip")
    @classmethod
    def validate_public_host(cls, value):
        value = value.strip()
        try:
            ipaddress.ip_address(value)
            return value
        except ValueError:
            if len(value) <= 253 and re.fullmatch(r"(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(?:\.(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?))*", value):
                return value
            raise ValueError("public_ip must be an IP address or DNS hostname")

class HeartbeatReq(BaseModel):
    player_uuid: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")
    players_online: int = 0
    tps: float = 20.0

class ShutdownReq(BaseModel):
    player_uuid: str
    save_file_hash: str
    save_file_url: str

# ============================================================================
# DATABASE ASYNC CORE
# ============================================================================

async def get_db():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        yield db

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("PRAGMA synchronous=NORMAL;")

        await db.execute('''CREATE TABLE IF NOT EXISTS hosts (
            id INTEGER PRIMARY KEY, player_uuid TEXT UNIQUE, player_name TEXT,
            public_ip TEXT, tunnel_port TEXT, full_address TEXT, hardware_tier TEXT,
            last_heartbeat TIMESTAMP, started_at TIMESTAMP, status TEXT, version TEXT
        )''')

        async with db.execute("PRAGMA table_info(hosts)") as cursor:
            host_columns = {row[1] for row in await cursor.fetchall()}
        if "started_at" not in host_columns:
            await db.execute("ALTER TABLE hosts ADD COLUMN started_at TIMESTAMP")

        await db.execute('''CREATE TABLE IF NOT EXISTS world_state (
            id INTEGER PRIMARY KEY, current_host_uuid TEXT, last_save_time TIMESTAMP,
            save_file_hash TEXT, save_file_url TEXT, total_players_online INTEGER, world_seed TEXT
        )''')

        await db.execute('''CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY, timestamp TIMESTAMP, action TEXT, player_uuid TEXT, details TEXT
        )''')

        async with db.execute("SELECT COUNT(*) FROM world_state") as cursor:
            if (await cursor.fetchone())[0] == 0:
                await db.execute("INSERT INTO world_state (total_players_online) VALUES (0)")
        await db.commit()

async def verify_api_key(api_key: str = Security(api_key_header)):
    if not API_KEY or not hmac.compare_digest(api_key, API_KEY):
        raise HTTPException(status_code=401, detail="Invalid API Key")
    return api_key

def hash_uuid(uuid: str) -> str:
    return hashlib.sha256(uuid.encode()).hexdigest()[:16]

async def log_audit(db: aiosqlite.Connection, action: str, player_uuid: str, details: str):
    await db.execute("INSERT INTO audit_log (timestamp, action, player_uuid, details) VALUES (datetime('now'), ?, ?, ?)", (action, player_uuid, details))

# ============================================================================
# ENDPOINTS
# ============================================================================

@app.post("/api/host/register", status_code=201)
async def register_host(req: HostRegisterReq, db: aiosqlite.Connection = Depends(get_db), _: str = Depends(verify_api_key)):
    await db.execute("""INSERT OR REPLACE INTO hosts (player_uuid, player_name, hardware_tier, status, version, last_heartbeat, started_at)
                        VALUES (?, ?, ?, 'pending', ?, datetime('now'), NULL)""",
                     (req.player_uuid, req.player_name, req.hardware_tier, req.version))
    await log_audit(db, "REGISTER_HOST", req.player_uuid, f"tier={req.hardware_tier}")
    await db.commit()
    logger.info(f"Host registrado: {req.player_name}")
    return {"status": "registered"}

@app.post("/api/host/update-tunnel")
async def update_tunnel(req: TunnelUpdateReq, db: aiosqlite.Connection = Depends(get_db), _: str = Depends(verify_api_key)):
    address_host = f"[{req.public_ip}]" if ":" in req.public_ip else req.public_ip
    full_address = f"{address_host}:{req.tunnel_port}"
    try:
        # Só hosts registrados podem assumir o roteamento.
        async with db.execute("SELECT player_name FROM hosts WHERE player_uuid = ?", (req.player_uuid,)) as cursor:
            row = await cursor.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Host is not registered")
        player_name = row[0]

        logger.info(f"Sincronizando configurações na Oracle para: {full_address}")

        # O nome já é validado como nickname do Minecraft e ainda é escapado no shell.
        host_line = shlex.quote(f"{player_name}|{full_address}")
        remote_command = f"""
        set -e
        cd ~/velocity
        
        # Injeta IP e configurações vitais no TOML
        sed -i -E 's/^(nomad-backend\\s*=\\s*).*$/\\1"{full_address}"/' velocity.toml
        sed -i -E 's/^(online-mode\\s*=\\s*).*$/\\1false/' velocity.toml
        sed -i -E 's/^(force-key-authentication\\s*=\\s*).*$/\\1false/' velocity.toml
        sed -i -E 's/^(player-info-forwarding-mode\\s*=\\s*).*$/\\1"modern"/' velocity.toml
        
        # Atualiza quem é o Host atual para o painel
        printf '%s\\n' {host_line} > current_host.txt
        
        # Reinicia o Velocity de forma limpa (desconectando dos processos filhos)
        pkill -9 -f velocity.jar || true
        rm -f velocity.log
        sleep 1
        nohup java -jar velocity.jar > velocity.log 2>&1 </dev/null &
        """

        # Executa sincronamente aguardando conclusão/erro (timeout de 15s)
        if not SSH_KEY_PATH or not Path(SSH_KEY_PATH).is_file():
            raise HTTPException(status_code=503, detail="NOMAD_SSH_KEY_PATH is not configured")
        if not SSH_KNOWN_HOSTS_PATH or not Path(SSH_KNOWN_HOSTS_PATH).is_file():
            raise HTTPException(status_code=503, detail="NOMAD_SSH_KNOWN_HOSTS is not configured")
        try:
            await asyncio.to_thread(subprocess.run, [
                "ssh", "-i", SSH_KEY_PATH,
                "-o", "IdentitiesOnly=yes",
                "-o", "BatchMode=yes",
                "-o", "ConnectTimeout=10",
                "-o", f"UserKnownHostsFile={SSH_KNOWN_HOSTS_PATH}",
                "-o", "StrictHostKeyChecking=yes",
                f"ubuntu@{ORACLE_IP}", remote_command
            ], check=True, timeout=15, capture_output=True)

            logger.info("Sincronização com Oracle concluída e Proxy reiniciado.")

        except subprocess.CalledProcessError as ssh_err:
            logger.error(f"Falha na comunicação SSH com a Nuvem: {ssh_err.stderr.decode('utf-8')}")
            raise Exception("Falha de comunicação SSH com a Oracle.")

        await db.execute("""UPDATE hosts SET public_ip = ?, tunnel_port = ?, full_address = ?, status = 'active', last_heartbeat = datetime('now'), started_at = COALESCE(started_at, datetime('now')) WHERE player_uuid = ?""",
                         (req.public_ip, str(req.tunnel_port), full_address, req.player_uuid))
        await db.execute("UPDATE world_state SET current_host_uuid = ?", (req.player_uuid,))
        await log_audit(db, "TUNNEL_UPDATE", req.player_uuid, f"endpoint={full_address}")
        await db.commit()
        return {"status": "updated", "server_endpoint": full_address, "cloud_sync": True}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Erro no túnel: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/state/active-host")
async def active_host(db: aiosqlite.Connection = Depends(get_db), _: str = Depends(verify_api_key)):
    async with db.execute("""
        SELECT player_name, full_address, hardware_tier,
               MAX(0, (julianday('now') - julianday(started_at)) * 1440) AS uptime_minutes,
               player_uuid
        FROM hosts
        WHERE status = 'active' AND last_heartbeat >= datetime('now', '-60 seconds')
        ORDER BY last_heartbeat DESC LIMIT 1
    """) as cursor:
        row = await cursor.fetchone()
    if not row or not row[1]:
        return {"active": False, "host": None}
    return {
        "active": True,
        "host": {
            "name": row[0],
            "endpoint": row[1],
            "tier": row[2],
            "uptime_minutes": round(float(row[3] or 0), 1),
            "player_uuid": row[4],
        },
    }

@app.get("/api/state/all-hosts")
async def all_hosts(db: aiosqlite.Connection = Depends(get_db), _: str = Depends(verify_api_key)):
    async with db.execute("""
        SELECT player_uuid, player_name, hardware_tier, full_address, status, version, last_heartbeat
        FROM hosts ORDER BY last_heartbeat DESC
    """) as cursor:
        rows = await cursor.fetchall()
    return {
        "total": len(rows),
        "hosts": [dict(row) for row in rows],
    }

@app.get("/api/state/world")
async def world_state(db: aiosqlite.Connection = Depends(get_db), _: str = Depends(verify_api_key)):
    async with db.execute("""
        SELECT current_host_uuid, last_save_time, save_file_hash, save_file_url, total_players_online
        FROM world_state ORDER BY id LIMIT 1
    """) as cursor:
        row = await cursor.fetchone()
    if not row or not any(row[key] for key in ("current_host_uuid", "last_save_time", "save_file_hash", "save_file_url")):
        return {"exists": False}
    return {
        "exists": True,
        "current_host": row["current_host_uuid"],
        "last_save": row["last_save_time"],
        "save_hash": row["save_file_hash"],
        "save_url": row["save_file_url"],
        "players_online": row["total_players_online"] or 0,
    }

@app.get("/api/health")
async def health():
    try:
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("SELECT 1")
        return {"status": "healthy", "timestamp": datetime.utcnow().isoformat() + "Z"}
    except Exception as exc:
        logger.error("Health check failed: %s", exc)
        raise HTTPException(status_code=503, detail="database unavailable")

@app.post("/api/host/heartbeat")
async def heartbeat(req: HeartbeatReq, db: aiosqlite.Connection = Depends(get_db), _: str = Depends(verify_api_key)):
    await db.execute("UPDATE hosts SET last_heartbeat = datetime('now') WHERE player_uuid = ?", (req.player_uuid,))
    await db.execute("UPDATE world_state SET total_players_online = ?", (req.players_online,))
    await db.commit()
    return {"status": "ok"}

@app.post("/api/host/shutdown")
async def shutdown_host(req: ShutdownReq, db: aiosqlite.Connection = Depends(get_db), _: str = Depends(verify_api_key)):
    await db.execute("UPDATE hosts SET status = 'offline', last_heartbeat = datetime('now') WHERE player_uuid = ?", (req.player_uuid,))
    await db.execute("UPDATE world_state SET last_save_time = datetime('now'), save_file_hash = ?, save_file_url = ?", (req.save_file_hash, req.save_file_url))
    await log_audit(db, "HOST_SHUTDOWN", req.player_uuid, f"hash={req.save_file_hash}")
    await db.commit()
    return {"status": "shutdown_confirmed"}

@app.on_event("startup")
async def startup_event():
    await init_db()
