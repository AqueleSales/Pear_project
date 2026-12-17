"""
PEAR PROJECT - SUPER LAUNCHER V6.0 (PySide6)
Launcher PySide6, provisionamento do perfil Fabric e gestão remota Oracle por SSH.
"""
import os
import json
import requests
from dotenv import load_dotenv
import sys
import time
import socket
import threading
import logging
import stat
import subprocess
import uuid
import shlex
import paramiko
import re
import zipfile
import base64
import hashlib
import hmac
import io
import keyring
import shutil
import urllib.request
from pathlib import Path
import minecraft_launcher_lib
from pear_launcher.client_profile import ClientProfile
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTextEdit, QMessageBox, QTabWidget, QFileDialog, QDialog,
                               QSystemTrayIcon, QMenu, QCheckBox, QSlider, QProgressBar,
                               QScrollArea, QFrame, QGridLayout)
from PySide6.QtCore import Qt, QThread, Signal, QTimer, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import QFont, QPixmap, QIcon, QAction, QPainter, QColor, QPen

# Muta TODOS os logs repetitivos do paramiko (Silenciador Total)
logging.getLogger("paramiko").setLevel(logging.CRITICAL)

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


def _read_client_config():
    config_path = Path(__file__).resolve().parent / "pear_launcher" / "client_config.json"
    try:
        with config_path.open("r", encoding="utf-8") as config_file:
            config = json.load(config_file)
        return config if isinstance(config, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


_CLIENT_CONFIG = _read_client_config()
MICROSOFT_CLIENT_ID = (
    os.getenv("PEAR_MICROSOFT_CLIENT_ID", "").strip()
    or str(_CLIENT_CONFIG.get("microsoft_client_id", "")).strip()
)
MICROSOFT_CLIENT_ID_PATTERN = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"

CURRENT_VERSION = "6.0.0"
UPDATE_JSON_URL = "https://gist.githubusercontent.com/AqueleSales/41ebf320b53b9f35396cebfaae8b5613/raw/gistfile1.txt"

def _read_launcher_settings():
    try:
        with open("launcher_settings.json", "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


_LOCAL_SETTINGS = _read_launcher_settings()
ORACLE_IP = os.getenv("NOMAD_ORACLE_HOST") or _LOCAL_SETTINGS.get("oracle_host") or "163.176.54.0"
SSH_USER = "ubuntu"
PLAYER_MODE = (
    os.getenv("PEAR_PLAYER_MODE", "").strip().lower() in {"1", "true", "yes", "on"}
    or "player" in Path(sys.argv[0]).stem.lower()
)
FRP_VERSION = "0.72.0"
FRP_WINDOWS_AMD64_SHA256 = "5197c1b69564089cdc229fc1260a0e25db1e722b1b7db45fe1542c3c43edf9ae"
def get_ssh_host_fingerprint():
    return (os.getenv("NOMAD_SSH_HOSTKEY_SHA256") or _LOCAL_SETTINGS.get("ssh_host_fingerprint", "")).strip()


class PinnedHostKeyPolicy(paramiko.MissingHostKeyPolicy):
    def __init__(self, expected):
        self.expected = expected

    def missing_host_key(self, client, hostname, key):
        actual = "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode("ascii").rstrip("=")
        if not self.expected or not hmac.compare_digest(actual, self.expected):
            raise paramiko.SSHException("A fingerprint SSH não corresponde à informada no console Oracle.")
        client.get_host_keys().add(hostname, key.get_name(), key)


def get_ssh_key_path():
    candidates = [os.getenv("NOMAD_SSH_KEY_PATH", "")]
    try:
        with open("launcher_settings.json", "r", encoding="utf-8") as f:
            candidates.insert(0, json.load(f).get("ssh_key_path", ""))
    except (OSError, json.JSONDecodeError):
        pass
    for candidate in candidates:
        if candidate:
            candidate = os.path.abspath(os.path.expandvars(os.path.expanduser(candidate)))
            if os.path.isfile(candidate):
                return candidate
    return None


def has_server_setup():
    host = (os.getenv("NOMAD_ORACLE_HOST") or _LOCAL_SETTINGS.get("oracle_host") or "").strip()
    fingerprint = get_ssh_host_fingerprint()
    return bool(
        host
        and get_ssh_key_path()
        and re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", fingerprint)
    )

MC_VERSION = "26.3"
MIN_SERVER_JAVA = 25
PROXY_SERVER_NAME = "nomad-backend"


def get_game_server_address():
    address = (
        os.getenv("PEAR_SERVER_ADDRESS", "").strip()
        or str(_CLIENT_CONFIG.get("server_address", "")).strip()
        or f"{ORACLE_IP}:25565"
    )
    match = re.fullmatch(r"([A-Za-z0-9.-]{1,253}):(\d{1,5})", address)
    if not match or not 1 <= int(match.group(2)) <= 65535:
        raise ValueError("Defina PEAR_SERVER_ADDRESS no formato host:porta.")
    return address


def is_local_staging_mode():
    address = os.getenv("PEAR_SERVER_ADDRESS", "").strip()
    host, separator, _port = address.rpartition(":")
    return bool(separator and host.strip("[]").lower() in {"localhost", "127.0.0.1"})


def get_app_data_dir():
    if sys.platform == "win32":
        base = os.getenv("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
    else:
        base = os.getenv("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    path = os.path.join(base, "PearLauncher")
    os.makedirs(path, exist_ok=True)
    return path

def offline_player_uuid(username):
    """Match Java's UUID.nameUUIDFromBytes("OfflinePlayer:<name>") behavior."""
    digest = hashlib.md5(f"OfflinePlayer:{username}".encode("utf-8")).digest()
    return str(uuid.UUID(bytes=digest, version=3))

def extract_world_archive(archive, destination):
    destination = os.path.abspath(destination)
    allowed_roots = {"world", "world_nether", "world_the_end"}
    members = []
    for info in archive.infolist():
        name = info.filename
        parts = name.split("/")
        if (not name or "\\" in name or name.startswith("/") or ":" in parts[0]
                or any(part in ("", ".", "..") for part in parts)
                or parts[0] not in allowed_roots
                or stat.S_ISLNK(info.external_attr >> 16)):
            raise ValueError("O backup contém um caminho inválido.")
        target = os.path.abspath(os.path.join(destination, *parts))
        if os.path.commonpath((destination, target)) != destination:
            raise ValueError("O backup aponta para fora da pasta do mundo.")
        members.append(info)
    archive.extractall(destination, members=members)

def create_pear_icon():
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)

    painter.setPen(QPen(QColor("#78350f"), 4, Qt.SolidLine, Qt.RoundCap))
    painter.drawLine(32, 16, 38, 8)
    painter.setBrush(QColor("#22c55e"))
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(36, 10, 14, 8)
    painter.setBrush(QColor("#84cc16"))
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(22, 20, 20, 20)
    painter.drawEllipse(14, 30, 36, 28)
    painter.end()
    return QIcon(pixmap)

class ToggleSwitch(QWidget):
    toggled = Signal(bool)
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(44, 24)
        self.setCursor(Qt.PointingHandCursor)
        self._checked = False

    def isChecked(self): return self._checked
    def setChecked(self, val):
        self._checked = val
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._checked = not self._checked
            self.toggled.emit(self._checked)
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        bg_color = QColor("#3b82f6") if self._checked else QColor("#334155")
        thumb_pos = self.width() - 22 if self._checked else 2
        painter.setBrush(bg_color)
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(0, 0, self.width(), self.height(), 12, 12)
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(thumb_pos, 2, 20, 20)
        painter.end()

STYLESHEET = """
    QWidget#main_window { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(26, 39, 29, 248), stop:0.48 rgba(14, 21, 17, 246), stop:1 rgba(8, 13, 11, 250)); border: 1px solid rgba(145, 200, 91, 82); border-radius: 18px; }
    QDialog, QMainWindow { background-color: transparent; color: #edf4ef; font-family: 'Segoe UI', Arial; }
    QLabel { font-size: 13px; font-weight: 500; color: #d4ddd7; }
    QLabel#muted_text, QLabel#hero_subtitle { color: #95a39a; font-size: 13px; }
    QLabel#hero_title { color: #f4f7f4; font-size: 25px; font-weight: 700; }
    QLabel#section_title { color: #f4f7f4; font-size: 16px; font-weight: 650; }
    QLineEdit { background-color: rgba(8, 15, 11, 205); border: 1px solid rgba(157, 183, 162, 55); border-radius: 10px; padding: 10px 12px; color: #edf4ef; font-size: 14px; min-height: 22px; selection-background-color: #5f9c31; }
    QLineEdit:focus { border: 1px solid #8ac34a; }
    QPushButton { background-color: rgba(116, 145, 122, 25); border: 1px solid rgba(157, 183, 162, 62); border-radius: 10px; padding: 9px 14px; font-weight: 600; font-size: 13px; color: #edf4ef; min-height: 34px; }
    QPushButton:hover { background-color: rgba(142, 180, 147, 48); border-color: rgba(174, 211, 151, 135); }
    QPushButton:pressed { background-color: #17221c; }
    QPushButton:disabled { background-color: #18211c; color: #65736a; border-color: #26352e; }
    QPushButton#btn_primary { background-color: #91c85b; color: #14200f; border: none; font-size: 15px; font-weight: 700; }
    QPushButton#btn_primary:hover { background-color: #a2d56c; }
    QPushButton#btn_secondary { background-color: #1c2922; color: #d8e6dc; }
    QPushButton#btn_danger { background-color: #8e3d3d; border: none; }
    QPushButton#btn_danger:hover { background-color: #a84a4a; }
    QPushButton#btn_warning { background-color: #74562d; border: none; }
    QPushButton#btn_warning:hover { background-color: #8a6736; }
    QPushButton#btn_link { background-color: transparent; color: #a6d779; border: none; padding: 2px; font-weight: 500; min-height: 24px; }
    QPushButton#btn_link:hover { color: #c3ed9b; }
    QTabWidget::pane { border: 1px solid rgba(145, 170, 149, 50); border-radius: 12px; background: rgba(10, 16, 12, 112); top: -1px; }
    QTabBar::tab { background: transparent; color: #8fa196; padding: 11px 18px; font-weight: 600; border-bottom: 2px solid transparent; }
    QTabBar::tab:selected { color: #b8e28f; border-bottom: 2px solid #91c85b; }
    QTabBar::tab:hover:!selected { color: #e3eee6; background: #17221c; border-radius: 7px; }
    QTextEdit { background-color: #090e0b; border: 1px solid #26352e; border-radius: 10px; color: #b7d2b4; font-family: Consolas; padding: 12px; font-size: 12px; }
    QCheckBox { font-weight: 500; color: #d4e0d8; spacing: 10px; }
    QCheckBox::indicator { width: 19px; height: 19px; border-radius: 5px; border: 1px solid #52645a; background-color: #111a16; }
    QCheckBox::indicator:hover { border: 1px solid #8ac34a; }
    QCheckBox::indicator:checked { background-color: #84b943; border: 1px solid #84b943; }
    QProgressBar { border: 1px solid #33443a; border-radius: 7px; text-align: center; color: #edf4ef; background-color: #111a16; }
    QProgressBar::chunk { background-color: #84b943; border-radius: 6px; }
    QSlider::groove:horizontal { border: 1px solid #26352e; height: 7px; background: #111a16; margin: 2px 0; border-radius: 4px; }
    QSlider::handle:horizontal { background: #9acb62; border: 1px solid #84b943; width: 17px; margin: -5px 0; border-radius: 8px; }
    QFrame#hero_card, QFrame#addon_card, QFrame#setup_notice { background-color: rgba(29, 43, 32, 168); border: 1px solid rgba(157, 183, 162, 48); border-radius: 13px; }
    QFrame#setup_notice { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 rgba(67, 96, 52, 118), stop:1 rgba(23, 38, 29, 180)); border: 1px solid rgba(161, 211, 105, 105); }
    QFrame#login_hero { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 rgba(67, 102, 48, 218), stop:0.52 rgba(28, 53, 37, 225), stop:1 rgba(14, 28, 23, 232)); border: 1px solid rgba(190, 225, 157, 90); border-radius: 15px; }
    QFrame#login_panel { background-color: rgba(6, 12, 9, 118); border: 1px solid rgba(157, 183, 162, 44); border-radius: 15px; }
    QFrame#login_secondary { background-color: rgba(129, 153, 133, 18); border: 1px solid rgba(157, 183, 162, 42); border-radius: 12px; }
    QFrame#status_card { background-color: rgba(19, 26, 21, 150); border: 1px solid rgba(42, 53, 45, 180); border-radius: 10px; }
    QLabel#brand_title { color: #f4f8f2; font-size: 24px; font-weight: 750; letter-spacing: 1px; }
    QLabel#login_hero_title { color: #f4f8f2; font-size: 26px; font-weight: 700; }
    QLabel#login_hero_copy { color: rgba(235, 245, 235, 218); font-size: 14px; }
    QLabel#login_heading { color: #f4f8f2; font-size: 22px; font-weight: 700; }
    QLabel#login_divider { color: #829087; font-size: 11px; font-weight: 600; }
    QFrame#login_rule { background-color: rgba(157, 183, 162, 54); max-height: 1px; }
    QLabel#addon_title { color: #c0e69c; font-size: 14px; font-weight: 650; }
    QLabel#addon_desc { color: #9aaba1; font-size: 12px; font-weight: 400; }
    QScrollArea#package_scroll, QWidget#package_content,
    QScrollArea#settings_scroll, QWidget#settings_content { border: none; background: transparent; }
"""

class CustomTitleBar(QWidget):
    def __init__(self, parent, title_text):
        super().__init__(parent)
        self.parent = parent
        self.setFixedHeight(45)
        self.setStyleSheet("background-color: transparent;")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(15, 0, 15, 0)
        icon_label = QLabel(); icon_label.setPixmap(create_pear_icon().pixmap(24, 24)); layout.addWidget(icon_label)

        title = QLabel(title_text)
        title.setStyleSheet("color: #cbd5e1; font-weight: bold; font-size: 14px; letter-spacing: 1px;")
        layout.addWidget(title)
        layout.addStretch()

        btn_min = QPushButton("−")
        btn_min.setFixedSize(35, 35)
        btn_min.setStyleSheet("QPushButton { background: transparent; color: #cbd5e1; padding: 0; font-weight: bold; font-size: 16px; border-radius: 8px; } QPushButton:hover { background: #1e293b; }")
        btn_min.clicked.connect(self.parent.showMinimized)
        layout.addWidget(btn_min)

        btn_close = QPushButton("×")
        btn_close.setFixedSize(35, 35)
        btn_close.setStyleSheet("QPushButton { background: transparent; color: #cbd5e1; padding: 0; font-weight: bold; font-size: 16px; border-radius: 8px; } QPushButton:hover { background: #ef4444; color: white; }")
        btn_close.clicked.connect(self.close_parent)
        layout.addWidget(btn_close)
        self.drag_start_pos = None

    def close_parent(self): self.parent.close()
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton: self.drag_start_pos = event.globalPosition().toPoint()
    def mouseMoveEvent(self, event):
        if self.drag_start_pos is not None:
            delta = event.globalPosition().toPoint() - self.drag_start_pos
            self.parent.move(self.parent.x() + delta.x(), self.parent.y() + delta.y())
            self.drag_start_pos = event.globalPosition().toPoint()
    def mouseReleaseEvent(self, event): self.drag_start_pos = None

MINESKIN_API = "https://api.mineskin.org/v2/generate"

def generate_mineskin_texture(image_url, variant="classic"):
    headers = {"User-Agent": "NomadServerLauncher/1.0"}
    payload = {"variant": variant, "visibility": "unlisted", "url": image_url}
    resp = requests.post(MINESKIN_API, json=payload, headers=headers, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    texture = (data.get("skin", {}).get("texture") or data.get("data", {}).get("texture") or data.get("texture"))
    if not texture or "value" not in texture: raise Exception(f"Resposta inesperada da MineSkin: {data}")
    return texture["value"], texture["signature"]

class OracleManager:
    def __init__(self, log_signal=None):
        self.client = paramiko.SSHClient()
        self.client.set_missing_host_key_policy(PinnedHostKeyPolicy(get_ssh_host_fingerprint()))
        self.log_signal = log_signal

    def emit_log(self, msg):
        if self.log_signal: self.log_signal.emit(msg)

    def connect(self):
        if not get_ssh_host_fingerprint():
            raise RuntimeError("Informe a fingerprint SHA256 do host obtida no console Oracle.")
        ssh_key_path = get_ssh_key_path()
        if not ssh_key_path:
            raise RuntimeError("Selecione uma chave SSH privada válida nas configurações.")
        self.client.connect(hostname=ORACLE_IP, username=SSH_USER, port=22, key_filename=ssh_key_path, timeout=15)
        self.client.get_transport().set_keepalive(30)

    def download_mods_sftp(self, local_mods_dir):
        sftp = None
        os.makedirs(local_mods_dir, exist_ok=True)
        state_path = os.path.join(local_mods_dir, ".pear-managed-mods.json")
        previous_managed = set()
        try:
            with open(state_path, "r", encoding="utf-8") as f:
                saved = json.load(f)
                if isinstance(saved, dict) and isinstance(saved.get("files"), list):
                    previous_managed = {
                        name for name in saved["files"]
                        if isinstance(name, str) and os.path.basename(name) == name and name.lower().endswith(".jar")
                    }
        except (OSError, json.JSONDecodeError, AttributeError):
            pass

        remote_dir = "/home/ubuntu/velocity/modpack"
        try:
            sftp = self.client.open_sftp()
            attrs = sftp.listdir_attr(remote_dir)
            remote_files = {}
            for attr in attrs:
                name = attr.filename
                if (stat.S_ISREG(attr.st_mode) and name.lower().endswith(".jar")
                        and os.path.basename(name) == name and 0 < attr.st_size <= 250 * 1024 * 1024):
                    remote_files[name] = attr
            for name, attr in remote_files.items():
                local_path = os.path.join(local_mods_dir, name)
                unchanged = False
                try:
                    local_stat = os.stat(local_path)
                    unchanged = local_stat.st_size == attr.st_size and int(local_stat.st_mtime) == int(attr.st_mtime)
                except OSError:
                    pass
                if unchanged:
                    continue
                self.emit_log(f"Sincronizando mod: {name}")
                temp_path = local_path + ".part"
                try:
                    sftp.get(f"{remote_dir}/{name}", temp_path)
                    if os.path.getsize(temp_path) != attr.st_size:
                        raise IOError(f"Tamanho inválido para {name}")
                    os.replace(temp_path, local_path)
                    if attr.st_mtime is not None:
                        os.utime(local_path, (attr.st_mtime, attr.st_mtime))
                finally:
                    try:
                        if os.path.exists(temp_path): os.remove(temp_path)
                    except OSError:
                        pass

            # Remove only JARs previously managed by the launcher; keep optional local mods.
            current_managed = set(remote_files)
            for name in previous_managed - current_managed:
                if os.path.basename(name) == name and name.lower().endswith(".jar"):
                    try: os.remove(os.path.join(local_mods_dir, name))
                    except OSError: pass
            temp_state = state_path + ".part"
            with open(temp_state, "w", encoding="utf-8") as f:
                json.dump({"files": sorted(current_managed)}, f)
            os.replace(temp_state, state_path)
            return True
        except Exception as e:
            self.emit_log(f"Não foi possível sincronizar os mods do servidor: {e}")
            return False
        finally:
            if sftp:
                try: sftp.close()
                except Exception: pass

    def execute_command_with_status(self, command):
        _, stdout, stderr = self.client.exec_command(command)
        exit_status = stdout.channel.recv_exit_status()
        return stdout.read().decode('utf-8', errors='ignore').strip(), stderr.read().decode('utf-8', errors='ignore').strip(), exit_status

    def upload_world(self, local_zip_path):
        sftp = self.client.open_sftp()
        remote_dir = '/home/ubuntu/velocity'
        current_path = remote_dir + '/cloud_save.zip'
        previous_path = remote_dir + '/cloud_save.previous.zip'
        temp_path = current_path + '.part'
        try:
            sftp.put(local_zip_path, temp_path)
            if sftp.stat(temp_path).st_size != os.path.getsize(local_zip_path):
                raise IOError("O backup enviado ficou incompleto.")
            try:
                sftp.remove(previous_path)
            except IOError:
                pass
            try:
                sftp.stat(current_path)
                sftp.rename(current_path, previous_path)
            except IOError:
                pass
            sftp.rename(temp_path, current_path)
        finally:
            try:
                sftp.remove(temp_path)
            except IOError:
                pass
            sftp.close()

    def download_world(self, local_zip_path):
        sftp = self.client.open_sftp()
        remote_path = '/home/ubuntu/velocity/cloud_save.zip'
        temp_path = local_zip_path + '.part'
        try:
            try:
                remote_stat = sftp.stat(remote_path)
            except IOError:
                remote_path = '/home/ubuntu/velocity/cloud_save.previous.zip'
                try:
                    remote_stat = sftp.stat(remote_path)
                except IOError:
                    return False
            sftp.get(remote_path, temp_path)
            if os.path.getsize(temp_path) != remote_stat.st_size:
                raise IOError("O backup baixado ficou incompleto.")
            os.replace(temp_path, local_zip_path)
            return True
        finally:
            try:
                if os.path.exists(temp_path): os.remove(temp_path)
            except OSError:
                pass
            sftp.close()

    def manage_user(self, action, user, param=""):
        db_script = """
import json, sys, os, hashlib, hmac, secrets, re
db_path = os.path.expanduser('~/velocity/users.json')
def hash_pw(pw):
    iterations = 310000
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"
def verify_pw(stored, provided):
    if stored.startswith('pbkdf2_sha256$'):
        try:
            _, iterations, salt_hex, digest_hex = stored.split('$', 3)
            actual = hashlib.pbkdf2_hmac('sha256', provided.encode('utf-8'), bytes.fromhex(salt_hex), int(iterations)).hex()
            return hmac.compare_digest(actual, digest_hex), None
        except (ValueError, TypeError):
            return False, None
    if re.fullmatch(r'[0-9a-fA-F]{64}', stored):
        legacy = hashlib.sha256(provided.encode('utf-8')).hexdigest()
        if hmac.compare_digest(legacy, stored):
            return True, hash_pw(provided)
    return False, None
if not os.path.exists(db_path):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    with open(db_path, 'w') as f: json.dump({}, f)
with open(db_path, 'r') as f: db = json.load(f)

action = sys.argv[1]; user = sys.argv[2]; param = sys.argv[3] if len(sys.argv) > 3 else ""

if action == 'register':
    if user in db: print('EXISTS'); sys.exit(1)
    db[user] = {'password': hash_pw(param), 'skin': ''}
    with open(db_path, 'w') as f: json.dump(db, f)
    print('SUCCESS')
elif action == 'login':
    if user not in db: print('NOT_FOUND'); sys.exit(1)
    valid, upgraded = verify_pw(db[user].get('password', ''), param)
    if not valid: print('WRONG_PASS'); sys.exit(1)
    if upgraded:
        db[user]['password'] = upgraded
        with open(db_path, 'w') as f: json.dump(db, f)
    print('SUCCESS')
elif action == 'set_skin':
    if user not in db: print('NOT_FOUND'); sys.exit(1)
    db[user]['skin'] = param
    with open(db_path, 'w') as f: json.dump(db, f)
    print('SUCCESS')
elif action == 'get_skin':
    if user not in db: print('NONE'); sys.exit(0)
    print(db[user].get('skin', 'NONE') or 'NONE')
"""
        cmd = f"python3 -c {shlex.quote(db_script)} {shlex.quote(action)} {shlex.quote(user)} {shlex.quote(param)}"
        stdout, _, _ = self.execute_command_with_status(cmd)
        return stdout.strip()

    def upload_skin_file(self, skin_name, value, signature):
        script = """
import os, sys
skins_dir = os.path.expanduser('~/velocity/skins')
os.makedirs(skins_dir, exist_ok=True)
name, value, signature = sys.argv[1], sys.argv[2], sys.argv[3]
with open(os.path.join(skins_dir, name + '.skin'), 'w') as f:
    f.write(value + chr(10) + signature)
print('SUCCESS')
"""
        cmd = f"python3 -c {shlex.quote(script)} {shlex.quote(skin_name)} {shlex.quote(value)} {shlex.quote(signature)}"
        stdout, _, status = self.execute_command_with_status(cmd)
        return status == 0 and 'SUCCESS' in stdout

    def download_all_skin_files(self):
        script = """
import os, json
skins_dir = os.path.expanduser('~/velocity/skins')
result = {}
if os.path.isdir(skins_dir):
    for fname in os.listdir(skins_dir):
        if fname.endswith('.skin'):
            with open(os.path.join(skins_dir, fname), 'r') as f:
                result[fname] = f.read()
print(json.dumps(result))
"""
        cmd = f"python3 -c {shlex.quote(script)}"
        stdout, _, _ = self.execute_command_with_status(cmd)
        try: return json.loads(stdout.strip() or '{}')
        except Exception: return {}

    def sync_forwarding_secret(self, local_profile_dir):
        local_secret_path = os.path.join(local_profile_dir, "forwarding.secret")
        if not os.path.exists(local_secret_path):
            with open(local_secret_path, 'w') as f: f.write(uuid.uuid4().hex + uuid.uuid4().hex)
        try:
            with open(local_secret_path, 'r') as f: secret = f.read().strip()
            self.execute_command_with_status(f"echo {shlex.quote(secret)} > ~/velocity/forwarding.secret")
        except Exception: pass

    def prepare_and_update(self):
        _, _, status = self.execute_command_with_status("test -f ~/velocity/velocity.toml")
        if status != 0: return False

        ip_port = "127.0.0.1:25577"

        python_injector = """
import re, sys
try:
    server_name = sys.argv[1]; ip_port = sys.argv[2]
    with open('velocity.toml', 'r', encoding='utf-8') as f: data = f.read()
    pattern = r'(?m)^(\\s*' + re.escape(server_name) + r'\\s*=\\s*)(["\\']).*?(["\\'])'
    if not re.search(pattern, data): print('CHAVE_NAO_ENCONTRADA'); sys.exit(1)
    new_data = re.sub(pattern, r'\\g<1>\\g<2>' + ip_port + r'\\g<3>', data)
    new_data = re.sub(r'(?m)^(\\s*online-mode\\s*=\\s*)(true|false)', r'\\g<1>true', new_data)
    new_data = re.sub(r'(?m)^(\\s*force-key-authentication\\s*=\\s*)(true|false)', r'\\g<1>true', new_data)
    new_data = re.sub(r'(?m)^(\\s*player-info-forwarding-mode\\s*=\\s*)(["\\']).*?(["\\'])', r'\\g<1>\\g<2>modern\\g<3>', new_data)
    with open('velocity.toml', 'w', encoding='utf-8') as f: f.write(new_data)
    print('SUCESSO')
except Exception as e:
    print(f"ERRO_PYTHON: {e}"); sys.exit(2)
"""
        cmd_update = f"cd ~/velocity && python3 -c {shlex.quote(python_injector)} {shlex.quote(PROXY_SERVER_NAME)} {shlex.quote(ip_port)}"
        stdout, _, status = self.execute_command_with_status(cmd_update)
        return status == 0 and stdout.splitlines()[0] == 'SUCESSO'

    def restart_process(self):
        kill_script = """
        cd ~/velocity
        pkill -f velocity.jar 2>/dev/null
        for i in $(seq 1 20); do pgrep -f velocity.jar > /dev/null 2>&1 || break; sleep 1; done
        pkill -9 -f velocity.jar 2>/dev/null
        exit 0
        """
        self.execute_command_with_status(kill_script)
        self.client.exec_command("cd ~/velocity && rm -f velocity.log && nohup java -jar velocity.jar > velocity.log 2>&1 </dev/null &")
        time.sleep(2)
        return True

    def is_velocity_running(self):
        _, _, status = self.execute_command_with_status("pgrep -f velocity.jar > /dev/null 2>&1")
        return status == 0

    def wait_for_velocity(self, timeout=60):
        start_time = time.time()
        while time.time() - start_time < timeout:
            if not self.is_velocity_running(): return False
            log_content, _, _ = self.execute_command_with_status("tail -n 100 ~/velocity/velocity.log 2>/dev/null")
            lower_log = log_content.lower()
            if "address already in use" in lower_log or "forwarding secret invalid" in lower_log or "exception in thread" in lower_log:
                return False
            if "done (" in lower_log or "listening on " in lower_log: return True
            time.sleep(2)
        return False

    def set_host_state(self, is_hosting, username="", num_players=0):
        if is_hosting:
            self.execute_command_with_status(f"echo {shlex.quote(username + '|' + str(num_players))} > ~/velocity/current_host.txt")
        else:
            self.execute_command_with_status(f"rm -f ~/velocity/current_host.txt")

    def get_host_state(self):
        stdout, _, status = self.execute_command_with_status("cat ~/velocity/current_host.txt 2>/dev/null")
        if status == 0 and '|' in stdout:
            parts = stdout.strip().split('|')
            return parts[0], int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        return None, 0

    def close(self):
        if self.client: self.client.close()

class UpdateCheckWorker(QThread):
    result = Signal(bool, str, str)
    def run(self):
        try:
            resp = requests.get(UPDATE_JSON_URL, timeout=5).json()
            remote_version = resp.get("version")
            if remote_version and remote_version != CURRENT_VERSION:
                self.result.emit(True, remote_version, resp.get("download_url"))
            else:
                self.result.emit(False, "", "")
        except:
            self.result.emit(False, "", "")

class UpdateDownloadWorker(QThread):
    progress = Signal(int)
    finished = Signal()
    error = Signal(str)

    def __init__(self, url):
        super().__init__()
        self.url = url

    def run(self):
        try:
            resp = requests.get(self.url, stream=True, timeout=10)
            resp.raise_for_status()
            total_size = int(resp.headers.get('content-length', 0))
            block_size = 8192
            downloaded = 0

            with open("PearLauncher_new.exe", "wb") as f:
                for data in resp.iter_content(block_size):
                    f.write(data)
                    downloaded += len(data)
                    if total_size > 0:
                        self.progress.emit(int((downloaded / total_size) * 100))

            self.finished.emit()
        except Exception as e:
            self.error.emit(str(e))

class SplashUpdateWindow(QDialog):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(400, 200)

        main_widget = QWidget(self)
        main_widget.setObjectName("main_window")
        main_widget.setFixedSize(400, 200)
        main_widget.setStyleSheet(STYLESHEET)
        main_layout = QVBoxLayout(main_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        main_layout.addWidget(CustomTitleBar(self, "Verificando Atualizações"))

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(20, 20, 20, 20)

        self.lbl_status = QLabel("Conectando aos servidores...\nAguarde um momento.")
        self.lbl_status.setAlignment(Qt.AlignCenter)
        content_layout.addWidget(self.lbl_status)

        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        self.progress_bar.hide()
        content_layout.addWidget(self.progress_bar)

        self.btn_layout = QHBoxLayout()
        self.btn_update = QPushButton("Baixar Atualização")
        self.btn_update.setObjectName("btn_primary")
        self.btn_update.hide()
        self.btn_update.clicked.connect(self.start_download)

        self.btn_skip = QPushButton("Pular (Não Recomendado)")
        self.btn_skip.setObjectName("btn_danger")
        self.btn_skip.hide()
        self.btn_skip.clicked.connect(self.accept)

        self.btn_layout.addWidget(self.btn_skip)
        self.btn_layout.addWidget(self.btn_update)
        content_layout.addLayout(self.btn_layout)

        main_layout.addWidget(content)

        self.download_url = ""
        self.check_worker = UpdateCheckWorker()
        self.check_worker.result.connect(self.on_check_result)
        self.check_worker.start()

    def on_check_result(self, has_update, version, url):
        if has_update and url:
            self.download_url = url
            self.lbl_status.setText(f"Uma nova versão ({version}) está disponível!\nÉ recomendado atualizar para não ter erros.")
            self.btn_update.show()
            self.btn_skip.show()
        else:
            self.accept()

    def start_download(self):
        self.btn_update.hide()
        self.btn_skip.hide()
        self.lbl_status.setText("Baixando atualização... Por favor, não feche.")
        self.progress_bar.show()

        self.dl_worker = UpdateDownloadWorker(self.download_url)
        self.dl_worker.progress.connect(self.progress_bar.setValue)
        self.dl_worker.finished.connect(self.apply_update)
        self.dl_worker.error.connect(self.on_download_error)
        self.dl_worker.start()

    def on_download_error(self, err):
        QMessageBox.warning(self, "Erro na Atualização", f"Falha ao baixar:\n{err}")
        self.accept()

    def apply_update(self):
        self.lbl_status.setText("Atualização concluída! Reiniciando...")
        current_exe = os.path.basename(sys.executable)

        bat_script = f"""@echo off
echo Atualizando o Pear Launcher...
timeout /t 2 /nobreak > NUL
del "{current_exe}"
ren "PearLauncher_new.exe" "{current_exe}"
start "" "{current_exe}"
del "%~f0"
"""
        with open("update.bat", "w") as f:
            f.write(bat_script)

        # Roda invisível também
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        subprocess.Popen("update.bat", shell=True, creationflags=flags)
        os._exit(0)

class CheckOracleThread(QThread):
    result = Signal(bool, str, int)

    def run(self):
        oracle = None
        try:
            oracle = OracleManager()
            oracle.connect()
            host_user, num_players = oracle.get_host_state()

            if host_user and "Iniciando" not in host_user:
                self.result.emit(True, host_user, num_players)
            elif host_user and "Iniciando" in host_user:
                self.result.emit(True, host_user, 0)
            else:
                self.result.emit(False, "", 0)
        except Exception as e:
            self.result.emit(False, f"!ERROR:{e}", 0)
        finally:
            if oracle:
                oracle.close()

class MicrosoftAuthWorker(QThread):
    prompt_signal = Signal(str, str)
    success_signal = Signal(str, str, str, str)
    error_signal = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancelled = threading.Event()

    def cancel(self):
        self._cancelled.set()

    def request_json(self, method, url, **kwargs):
        check_status = kwargs.pop("check_status", True)
        if self._cancelled.is_set():
            raise RuntimeError("Login cancelado")
        response = requests.request(method, url, timeout=(10, 20), **kwargs)
        try:
            data = response.json()
        except ValueError as exc:
            response.raise_for_status()
            raise RuntimeError("A Microsoft retornou uma resposta inválida.") from exc
        if not isinstance(data, dict):
            raise RuntimeError("A Microsoft retornou uma resposta inválida.")
        if check_status:
            response.raise_for_status()
        return response, data

    def run(self):
        try:
            client_id = MICROSOFT_CLIENT_ID
            if not re.fullmatch(MICROSOFT_CLIENT_ID_PATTERN, client_id):
                raise RuntimeError(
                    "O Pear ainda não tem um Client ID Microsoft próprio configurado. "
                    "O ID de outro launcher foi removido para não autorizar o app errado."
                )
            response, resp = self.request_json("POST", "https://login.microsoftonline.com/consumers/oauth2/v2.0/devicecode", data={
                "client_id": client_id,
                "scope": "XboxLive.signin offline_access"
            })
            response.raise_for_status()

            if "error" in resp: raise Exception(resp.get('error_description', resp.get('error')))
            url = resp.get('verification_uri') or resp.get('verification_url')
            if not url or not resp.get('user_code') or not resp.get('device_code'):
                raise Exception("Resposta inválida da Microsoft")

            self.prompt_signal.emit(url, resp['user_code'])
            device_code = resp['device_code']
            interval = max(1, int(resp.get('interval', 5)))
            deadline = time.monotonic() + max(1, int(resp.get('expires_in', 900)))
            access_token = None

            while time.monotonic() < deadline:
                if self._cancelled.wait(interval):
                    raise RuntimeError("Login cancelado")
                _, poll_resp = self.request_json("POST", "https://login.microsoftonline.com/consumers/oauth2/v2.0/token", check_status=False, data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                    "client_id": client_id,
                    "device_code": device_code
                })

                if "access_token" in poll_resp:
                    access_token = poll_resp["access_token"]
                    break
                if poll_resp.get("error") == "slow_down":
                    interval += 5
                elif poll_resp.get("error") != "authorization_pending":
                    raise Exception(poll_resp.get("error_description", "Erro na autorização do navegador."))

            if not access_token:
                raise RuntimeError("O código de autorização expirou. Tente novamente.")

            _, xbl_resp = self.request_json("POST", "https://user.auth.xboxlive.com/user/authenticate", json={
                "Properties": {"AuthMethod": "RPS", "SiteName": "user.auth.xboxlive.com", "RpsTicket": f"d={access_token}"},
                "RelyingParty": "http://auth.xboxlive.com",
                "TokenType": "JWT"
            })
            xbl_token = xbl_resp['Token']

            _, xsts_resp = self.request_json("POST", "https://xsts.auth.xboxlive.com/xsts/authorize", json={
                "Properties": {"SandboxId": "RETAIL", "UserTokens": [xbl_token]},
                "RelyingParty": "rp://api.minecraftservices.com/",
                "TokenType": "JWT"
            })
            if "err" in xsts_resp: raise Exception("Conta sem perfil Xbox ou menor de idade.")
            xsts_token = xsts_resp['Token']
            uhs = xsts_resp['DisplayClaims']['xui'][0]['uhs']

            _, mc_resp = self.request_json("POST", "https://api.minecraftservices.com/authentication/login_with_xbox", json={
                "identityToken": f"XBL3.0 x={uhs};{xsts_token}"
            })
            mc_token = mc_resp['access_token']

            _, profile = self.request_json("GET", "https://api.minecraftservices.com/minecraft/profile", headers={
                "Authorization": f"Bearer {mc_token}"
            })
            if "error" in profile: raise Exception("Conta não possui Minecraft Original (Java Edition).")

            username = profile['name']
            uuid_str = profile['id']
            skin_url = profile['skins'][0].get('url', '') if profile.get('skins') else ""

            self.success_signal.emit(username, uuid_str, mc_token, skin_url)
        except Exception as e:
            self.error_signal.emit("Login cancelado" if self._cancelled.is_set() else str(e))

class AuthWorker(QThread):
    result_signal = Signal(str, str)
    def __init__(self, action, username, password=""):
        super().__init__()
        self.action = action
        self.username = username
        self.password = password
    def run(self):
        oracle = None
        try:
            oracle = OracleManager()
            oracle.connect()
            res = oracle.manage_user(self.action, self.username, self.password)
            self.result_signal.emit(self.action, res)
        except Exception as e:
            self.result_signal.emit("ERROR", str(e))
        finally:
            if oracle:
                oracle.close()

class SkinUploadWorker(QThread):
    result_signal = Signal(str, str)
    def __init__(self, file_path, username):
        super().__init__()
        self.file_path = file_path
        self.username = username
    def run(self):
        oracle = None
        try:
            with open(self.file_path, 'rb') as f:
                res_img = requests.post("https://catbox.moe/user/api.php", data={"reqtype": "fileupload"}, files={"fileToUpload": f}, timeout=20)
            if res_img.status_code != 200: return self.result_signal.emit("ERROR", f"Falha HTTP {res_img.status_code}")
            skin_value = res_img.text.strip()
            value, signature = generate_mineskin_texture(skin_value)
            oracle = OracleManager()
            oracle.connect()
            oracle.manage_user('set_skin', self.username, skin_value)
            oracle.upload_skin_file(f"nomad_{self.username.lower()}", value, signature)
            self.result_signal.emit("SUCCESS", skin_value)
        except Exception as e: self.result_signal.emit("ERROR", str(e))
        finally:
            if oracle:
                oracle.close()

class SmartMonitorThread(QThread):
    trigger_shutdown = Signal(str)
    def __init__(self):
        super().__init__()
        self.is_running = True
        self.heavy_games = ["valorant", "valorant-win64-shipping", "cs2", "csgo", "leagueoflegends", "gta5", "r5apex", "fortniteclient"]
    def run(self):
        while self.is_running:
            try:
                if sys.platform == "win32":
                    out = subprocess.check_output('tasklist', creationflags=subprocess.CREATE_NO_WINDOW).decode('utf-8', errors='ignore').lower()
                    for game in self.heavy_games:
                        if f"{game}.exe" in out:
                            self.trigger_shutdown.emit(game.upper())
                            self.is_running = False
                            break
            except: pass
            QThread.sleep(15)
    def stop(self): self.is_running = False

class MicrosoftLoginDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(450, 330)
        self.success = False

        main_widget = QWidget(self)
        main_widget.setObjectName("main_window")
        main_widget.setFixedSize(450, 330)
        main_widget.setStyleSheet(STYLESHEET)
        main_layout = QVBoxLayout(main_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        main_layout.addWidget(CustomTitleBar(self, "Login Microsoft Original"))

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(30, 30, 30, 30)
        content_layout.setSpacing(15)

        self.lbl_info = QLabel("Conectando aos servidores da Microsoft...")
        self.lbl_info.setAlignment(Qt.AlignCenter)
        self.lbl_info.setWordWrap(True)
        content_layout.addWidget(self.lbl_info)

        self.lbl_code = QLabel("")
        self.lbl_code.setFont(QFont("Segoe UI", 24, QFont.Bold))
        self.lbl_code.setAlignment(Qt.AlignCenter)
        self.lbl_code.setStyleSheet("color: #3b82f6;")
        content_layout.addWidget(self.lbl_code)

        self.btn_copy = QPushButton("Copiar Código e Abrir Navegador")
        self.btn_copy.setObjectName("btn_primary")
        self.btn_copy.hide()
        self.btn_copy.clicked.connect(self.open_browser)
        content_layout.addWidget(self.btn_copy)
        self.btn_cancel = QPushButton("Cancelar")
        self.btn_cancel.setObjectName("btn_secondary")
        self.btn_cancel.clicked.connect(self.reject)
        content_layout.addWidget(self.btn_cancel)

        main_layout.addWidget(content)

        self.worker = MicrosoftAuthWorker()
        self.worker.prompt_signal.connect(self.show_prompt)
        self.worker.success_signal.connect(self.on_success)
        self.worker.error_signal.connect(self.on_error)
        self.worker.start()

    def accept(self): pass

    def reject(self):
        if hasattr(self, "worker") and self.worker.isRunning():
            self.btn_cancel.setEnabled(False)
            self.lbl_info.setText("Cancelando a autorização...")
            self.worker.cancel()
            return
        super().reject()

    def force_accept(self): super().accept()
    def force_reject(self): super().reject()

    def show_prompt(self, url, code):
        self.auth_url = url
        self.auth_code = code
        self.lbl_info.setText("1. Copie o código abaixo.\n2. O site abrirá no navegador.\n3. Cole o código e aprove.\nO Launcher continuará sozinho.")
        self.lbl_code.setText(code)
        self.btn_copy.show()

    def open_browser(self):
        QApplication.clipboard().setText(self.auth_code)
        import webbrowser
        webbrowser.open(self.auth_url)
        self.btn_copy.setText("Aguardando aprovação do navegador...")
        self.btn_copy.setEnabled(False)

    def on_success(self, username, uuid_str, token, skin_url):
        self.success = True
        self.username, self.uuid, self.token, self.skin_url = username, uuid_str, token, skin_url
        self.force_accept()

    def on_error(self, err):
        if err != "Login cancelado":
            QMessageBox.warning(self, "Login Microsoft", err)
        self.force_reject()

class LoginWindow(QDialog):
    login_successful = Signal(str, str, bool, str, str)

    def __init__(self):
        super().__init__()
        self.logged_user = self.logged_skin = self.logged_uuid = self.logged_token = ""
        self.logged_premium = False

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(850, 570)

        main_widget = QWidget(self)
        main_widget.setObjectName("main_window")
        main_widget.setFixedSize(850, 570)
        main_widget.setStyleSheet(STYLESHEET)
        main_layout = QVBoxLayout(main_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        main_layout.addWidget(CustomTitleBar(self, f"Pear Launcher v{CURRENT_VERSION} - Login"))

        body = QWidget()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(22, 16, 22, 22)
        body_layout.setSpacing(16)

        hero = QFrame()
        hero.setObjectName("login_hero")
        hero.setMinimumWidth(285)
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(24, 25, 24, 24)
        hero_layout.setSpacing(13)
        brand_row = QHBoxLayout()
        brand_icon = QLabel()
        brand_icon.setPixmap(create_pear_icon().pixmap(38, 38))
        brand_row.addWidget(brand_icon)
        brand = QLabel("PEAR LAUNCHER")
        brand.setObjectName("brand_title")
        brand_row.addWidget(brand)
        brand_row.addStretch()
        hero_layout.addLayout(brand_row)
        hero_layout.addSpacing(45)
        hero_title = QLabel("Seu mundo.\nDo seu jeito.")
        hero_title.setObjectName("login_hero_title")
        hero_title.setWordWrap(True)
        hero_layout.addWidget(hero_title)
        hero_copy = QLabel("Entre para jogar com seu perfil, organizar seus mods e continuar de onde parou.")
        hero_copy.setObjectName("login_hero_copy")
        hero_copy.setWordWrap(True)
        hero_layout.addWidget(hero_copy)
        hero_layout.addStretch()
        hero_foot = QLabel("FABRIC  •  PAPER  •  PEAR")
        hero_foot.setObjectName("muted_text")
        hero_layout.addWidget(hero_foot)
        body_layout.addWidget(hero, 4)

        panel = QFrame()
        panel.setObjectName("login_panel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(24, 20, 24, 18)
        panel_layout.setSpacing(10)
        login_title = QLabel("Bem-vindo de volta")
        login_title.setObjectName("login_heading")
        panel_layout.addWidget(login_title)
        login_copy = QLabel("Entre para abrir seu launcher.")
        login_copy.setObjectName("hero_subtitle")
        panel_layout.addWidget(login_copy)
        panel_layout.addSpacing(2)

        self.btn_microsoft = QPushButton("Entrar com Microsoft")
        self.btn_microsoft.setObjectName("btn_primary")
        self.btn_microsoft.setMinimumHeight(48)
        self.btn_microsoft.clicked.connect(self.do_microsoft_login)
        panel_layout.addWidget(self.btn_microsoft)

        divider = QHBoxLayout()
        left_rule = QFrame(); left_rule.setObjectName("login_rule")
        right_rule = QFrame(); right_rule.setObjectName("login_rule")
        divider.addWidget(left_rule, 1)
        divider_text = QLabel("OU ENTRE COM PERFIL PEAR")
        divider_text.setObjectName("login_divider")
        divider.addWidget(divider_text)
        divider.addWidget(right_rule, 1)
        panel_layout.addLayout(divider)

        pear_login = QFrame()
        pear_login.setObjectName("login_secondary")
        pear_layout = QVBoxLayout(pear_login)
        pear_layout.setContentsMargins(13, 12, 13, 12)
        pear_layout.setSpacing(8)
        self.input_user = QLineEdit()
        self.input_user.setPlaceholderText("Nickname do Perfil Pear")
        self.input_user.returnPressed.connect(self.do_login)
        pear_layout.addWidget(self.input_user)

        self.input_pass = QLineEdit()
        self.input_pass.setPlaceholderText("Senha")
        self.input_pass.setEchoMode(QLineEdit.Password)
        self.input_pass.returnPressed.connect(self.do_login)
        pear_layout.addWidget(self.input_pass)

        self.check_remember = QCheckBox("Lembrar meu perfil (sem salvar a senha)")
        pear_layout.addWidget(self.check_remember)
        self.btn_login = QPushButton("Entrar no Perfil Pear")
        self.btn_login.setObjectName("btn_secondary")
        self.btn_login.clicked.connect(self.do_login)
        pear_layout.addWidget(self.btn_login)
        self.btn_register = QPushButton("Criar um perfil Pear")
        self.btn_register.setObjectName("btn_link")
        self.btn_register.clicked.connect(self.open_register)
        pear_layout.addWidget(self.btn_register)
        panel_layout.addWidget(pear_login)

        if is_local_staging_mode():
            pear_login.hide()
            divider.hide()
            if re.fullmatch(MICROSOFT_CLIENT_ID_PATTERN, MICROSOFT_CLIENT_ID):
                hint = "Staging local: entre com sua conta Microsoft para testar."
            else:
                self.btn_microsoft.setEnabled(False)
                self.btn_microsoft.setText("Login Microsoft pendente")
                hint = (
                    "O Pear precisa de um Client ID Microsoft próprio antes de autenticar. "
                    "O identificador do Prism Launcher foi removido."
                )
            self.local_hint = QLabel(hint)
            self.local_hint.setWordWrap(True)
            self.local_hint.setAlignment(Qt.AlignCenter)
            panel_layout.addWidget(self.local_hint)

        body_layout.addWidget(panel, 5)
        main_layout.addWidget(body)
        self.check_auto_login()

    def accept(self): pass

    def force_accept(self):
        super().accept()

    def check_auto_login(self):
        try:
            with open("launcher_settings.json", "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            return

        # Remove credentials saved by older launcher builds.
        changed = False
        for key in ("saved_pass", "ms_token"):
            if key in data:
                data.pop(key, None)
                changed = True
        if data.get("is_microsoft"):
            self.input_user.setText(data.get("ms_username", ""))
            self.check_remember.setChecked(True)
        elif data.get("saved_user"):
            self.input_user.setText(data.get("saved_user", ""))
            self.check_remember.setChecked(True)
        if changed:
            try:
                with open("launcher_settings.json", "w", encoding="utf-8") as f:
                    json.dump(data, f)
            except OSError:
                pass

    def emit_success_and_accept(self):
        self.login_successful.emit(self.logged_user, self.logged_skin, self.logged_premium, self.logged_uuid, self.logged_token)
        self.force_accept()

    def save_credentials(self, is_microsoft=False, remember=True):
        data = {}
        try:
            with open("launcher_settings.json", "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            pass
        data.pop("saved_pass", None)
        data.pop("ms_token", None)
        data["is_microsoft"] = bool(is_microsoft and remember)
        if is_microsoft and remember:
            data.update({"ms_username": self.logged_user, "ms_uuid": self.logged_uuid,
                         "ms_skin": self.logged_skin, "saved_user": ""})
        else:
            data.update({"saved_user": self.input_user.text().strip() if remember else "",
                         "ms_username": "", "ms_uuid": "", "ms_skin": ""})
        with open("launcher_settings.json", "w", encoding="utf-8") as f:
            json.dump(data, f)

    def do_microsoft_login(self):
        if not re.fullmatch(MICROSOFT_CLIENT_ID_PATTERN, MICROSOFT_CLIENT_ID):
            QMessageBox.warning(
                self,
                "Login Microsoft indisponível",
                "O Pear precisa do ID de um aplicativo Microsoft próprio. Depois do registro, "
                "a Mojang também precisa liberar esse ID para a API Minecraft. Nenhum token foi solicitado.",
            )
            return
        ms_dialog = MicrosoftLoginDialog(self)
        if ms_dialog.exec() == QDialog.Accepted:
            self.logged_user = ms_dialog.username
            self.logged_skin = ms_dialog.skin_url
            self.logged_uuid = ms_dialog.uuid
            self.logged_token = ms_dialog.token
            self.logged_premium = True

            self.save_credentials(is_microsoft=True, remember=self.check_remember.isChecked())
            self.emit_success_and_accept()

    def do_login(self):
        if not self.ensure_server_setup():
            return
        user, pw = self.input_user.text().strip(), self.input_pass.text()
        if not user or not pw:
            return QMessageBox.warning(self, "Aviso", "Preencha o usuário e a senha.")
        if not re.fullmatch(r"[A-Za-z0-9_]{3,16}", user):
            return QMessageBox.warning(self, "Login", "O nickname deve ter de 3 a 16 letras, números ou _. ")
        self.pending_user = user
        self.pending_remember = self.check_remember.isChecked()
        self.btn_login.setText("Entrando...")
        self.btn_login.setEnabled(False)
        self.input_user.setEnabled(False)
        self.input_pass.setEnabled(False)
        self.worker = AuthWorker('login', user, pw)
        self.worker.result_signal.connect(self.handle_auth_result)
        self.worker.start()

    def handle_auth_result(self, action, res):
        if action == 'ERROR':
            QMessageBox.critical(self, "Erro de Rede", f"Falha Oracle:\n{res}")
            self.btn_login.setText("Entrar no Perfil Pear")
            self.btn_login.setEnabled(True)
            self.input_user.setEnabled(True)
            self.input_pass.setEnabled(True)
        elif res == 'NOT_FOUND':
            QMessageBox.warning(self, "Erro", "Usuário não existe. Cadastre-se!")
            self.btn_login.setText("Entrar no Perfil Pear")
            self.btn_login.setEnabled(True)
            self.input_user.setEnabled(True)
            self.input_pass.setEnabled(True)
        elif res == 'WRONG_PASS':
            QMessageBox.warning(self, "Erro", "Senha incorreta!")
            self.btn_login.setText("Entrar no Perfil Pear")
            self.btn_login.setEnabled(True)
            self.input_user.setEnabled(True)
            self.input_pass.setEnabled(True)
        elif res == 'SUCCESS':
            self.btn_login.setText("Carregando perfil...")
            self.skin_worker = AuthWorker('get_skin', self.pending_user)
            self.skin_worker.result_signal.connect(self.handle_skin_result)
            self.skin_worker.start()

    def handle_skin_result(self, action, res):
        self.logged_skin = res if res not in ('NONE', 'ERROR') else ""
        self.logged_user = self.pending_user
        self.logged_uuid = offline_player_uuid(self.logged_user)
        self.logged_premium = False
        self.logged_token = ""
        self.save_credentials(is_microsoft=False, remember=self.pending_remember)
        self.btn_login.setText("Entrar no Perfil Pear")
        self.btn_login.setEnabled(True)
        self.input_user.setEnabled(True)
        self.input_pass.setEnabled(True)
        self.emit_success_and_accept()

    def open_register(self):
        if self.ensure_server_setup():
            RegisterWindow(self).exec()

    def ensure_server_setup(self):
        if has_server_setup():
            return True
        QMessageBox.information(
            self,
            "Conexão ainda não configurada",
            "O Perfil Pear precisa acessar o servidor para validar sua conta. "
            "Entre com Microsoft para abrir o launcher; depois configure a conexão em Configurações.",
        )
        return False

class RegisterWindow(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(400, 400)

        main_widget = QWidget(self)
        main_widget.setObjectName("main_window")
        main_widget.setFixedSize(400, 400)
        main_widget.setStyleSheet(STYLESHEET)
        main_layout = QVBoxLayout(main_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        main_layout.addWidget(CustomTitleBar(self, "Cadastro"))

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(30, 30, 30, 30)
        content_layout.setSpacing(15)

        title = QLabel("CRIAR PERFIL")
        title.setFont(QFont("Segoe UI", 18, QFont.Bold))
        title.setAlignment(Qt.AlignCenter)
        content_layout.addWidget(title)

        self.input_user = QLineEdit(); self.input_user.setPlaceholderText("Escolha seu Nickname")
        self.input_pass = QLineEdit(); self.input_pass.setPlaceholderText("Crie uma Senha"); self.input_pass.setEchoMode(QLineEdit.Password)
        self.input_conf = QLineEdit(); self.input_conf.setPlaceholderText("Confirme a Senha"); self.input_conf.setEchoMode(QLineEdit.Password)

        content_layout.addWidget(self.input_user); content_layout.addWidget(self.input_pass); content_layout.addWidget(self.input_conf)

        self.btn_reg = QPushButton("Registrar")
        self.btn_reg.setObjectName("btn_secondary")
        self.btn_reg.clicked.connect(self.do_register)
        content_layout.addWidget(self.btn_reg)

        main_layout.addWidget(content)

    def accept(self): pass
    def force_accept(self): super().accept()

    def do_register(self):
        user, pw, conf = self.input_user.text().strip(), self.input_pass.text(), self.input_conf.text()
        if not re.fullmatch(r"[A-Za-z0-9_]{3,16}", user):
            return QMessageBox.warning(self, "Cadastro", "Use um nickname de 3 a 16 letras, números ou _. ")
        if len(pw) < 8:
            return QMessageBox.warning(self, "Cadastro", "A senha precisa ter pelo menos 8 caracteres.")
        if pw != conf: return QMessageBox.warning(self, "Aviso", "As senhas não conferem.")

        self.btn_reg.setText("Salvando..."); self.btn_reg.setEnabled(False)
        self.worker = AuthWorker('register', user, pw)
        self.worker.result_signal.connect(self.handle_reg_result)
        self.worker.start()

    def handle_reg_result(self, action, res):
        self.btn_reg.setText("Registrar"); self.btn_reg.setEnabled(True)
        if res == 'SUCCESS': QMessageBox.information(self, "Sucesso", "Criado! Faça o login."); self.force_accept()
        else: QMessageBox.warning(self, "Erro", "Nickname já registrado ou falha.")

class SkinDropLabel(QLabel):
    skin_dropped = Signal(str)
    def __init__(self):
        super().__init__()
        self.setText("Arraste o arquivo .png da sua skin aqui\n(Use skins 64x64 baixadas do NameMC)")
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet("QLabel { border: 2px dashed #334155; border-radius: 12px; color: #64748b; background-color: #111827; font-size: 14px; font-weight: 600; } QLabel:hover { background-color: #1e293b; border-color: #3b82f6; color: #94a3b8; }")
        self.setAcceptDrops(True)
        self.setMinimumHeight(180)
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls(): e.acceptProposedAction()
    def dropEvent(self, e):
        for url in e.mimeData().urls():
            fp = url.toLocalFile()
            if fp.endswith('.png'):
                self.skin_dropped.emit(fp)
                break
    def mousePressEvent(self, e):
        fp, _ = QFileDialog.getOpenFileName(self, "Selecionar Skin", "", "Imagens PNG (*.png)")
        if fp: self.skin_dropped.emit(fp)

class MinecraftClientThread(QThread):
    log_signal = Signal(str)
    def __init__(self, player_name, is_premium, mc_uuid="", mc_token="", ram_gb=4):
        super().__init__()
        self.player_name, self.is_premium, self.mc_uuid, self.mc_token, self.ram_gb = player_name, is_premium, mc_uuid, mc_token, ram_gb
        self.version = MC_VERSION
        self.mc_dir = (
            os.path.join(get_app_data_dir(), "pear_minecraft_client")
            if PLAYER_MODE else os.path.abspath("./pear_minecraft_client")
        )

    def run(self):
        self.log_signal.emit(f"Preparando Cliente Fabric ({self.ram_gb}GB RAM) para: {self.player_name}")
        try:
            self.inject_client_mods()

            fabric_version = self.fabric_version

            options = {
                "username": self.player_name,
                "uuid": self.mc_uuid if self.is_premium and self.mc_uuid else offline_player_uuid(self.player_name),
                "token": self.mc_token if self.is_premium else "",
                "jvmArguments": [f"-Xmx{self.ram_gb}G", f"-Xms{self.ram_gb}G"]
            }

            self.log_signal.emit(f"Iniciando o jogo com mods ({fabric_version})...")
            cmd = minecraft_launcher_lib.command.get_minecraft_command(fabric_version, self.mc_dir, options)
            cmd.extend(["--quickPlayMultiplayer", get_game_server_address()])

            flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            process = subprocess.Popen(cmd, creationflags=flags)
            process.wait()
        except Exception as e:
            self.log_signal.emit(f"Erro ao abrir o Minecraft: {e}")

    def inject_client_mods(self):
        profile = ClientProfile(
            game_directory=Path(self.mc_dir),
            progress=self.log_signal.emit,
        )
        self.fabric_version = profile.install()

class ServerRunnerThread(QThread):
    log_signal = Signal(str)
    status_signal = Signal(bool)
    skin_injection_signal = Signal(str)

    def __init__(self, player_name, skin_url, ram_gb=4, profile_folder="vanilla"):
        super().__init__()
        self.player_name, self.skin_url, self.ram_gb = player_name, skin_url, ram_gb
        self.is_running = True
        self.server_process = self.tunnel_process = self.oracle = None
        self.profile_dir = os.path.abspath(os.path.join("perfis", profile_folder))
        os.makedirs(self.profile_dir, exist_ok=True)
        self.skin_injection_signal.connect(self.inject_skin_command)

    def inject_skin_command(self, player_name):
        if self.skin_url and self.skin_url != 'NONE' and self.server_process:
            time.sleep(2)
            self.server_process.stdin.write(f"sr set {player_name} nomad_{player_name.lower()}\n")
            self.server_process.stdin.flush()

    def check_and_download_plugins(self):
        plugins_dir = os.path.join(self.profile_dir, "plugins")
        os.makedirs(plugins_dir, exist_ok=True)

        plugins = {
            "SkinsRestorer.jar": {"source": "modrinth:skinsrestorer", "version_id": "kDI5xf0m"},
            "ViaVersion.jar": {"source": "modrinth:viaversion", "version_id": "pUWEudRB"},
            "Geyser-Spigot.jar": {
                "source": "modrinth:geyser",
                "version_id": "TugZO98K",
                "version_types": {"beta", "release"},
            },
            "Chunky.jar": {"source": "modrinth:chunky", "version_id": "IGu4woND"},
            "VoiceChat-Plugin.jar": {
                "source": "modrinth:simple-voice-chat",
                "version_id": "D1HSyonS",
                "version_types": {"beta", "release"},
            },
            "TAB.jar": {"source": "modrinth:tab-was-taken", "version_id": "HlsRTW5F"},
            "GSit.jar": {"source": "modrinth:gsit", "version_id": "qANr4L2u"},
            "BlueMap.jar": {"source": "modrinth:bluemap", "version_id": "wTJt3v7t"},
            "ImageFrame.jar": {"source": "modrinth:imageframe", "version_id": "dKkWOwRr"},
        }

        headers = {
            "User-Agent": "PearLauncher/6.0 (Windows NT 10.0; Win64; x64)"
        }

        for name, plugin_source in plugins.items():
            p_path = os.path.join(plugins_dir, name)
            allowed_version_types = {"release"}
            version_id = None
            if isinstance(plugin_source, dict):
                source = plugin_source["source"]
                version_id = plugin_source.get("version_id")
                allowed_version_types = plugin_source.get("version_types", allowed_version_types)
            elif isinstance(plugin_source, tuple):
                source, allowed_version_types = plugin_source
            else:
                source = plugin_source
            is_modrinth = source.startswith("modrinth:")
            if not os.path.exists(p_path) or is_modrinth:
                self.log_signal.emit(f"Baixando Plugin Profissional: {name}...")
                try:
                    expected_hash = None
                    expected_algorithm = None
                    if source.startswith("modrinth:"):
                        slug = source.split(":", 1)[1]
                        project_response = requests.get(
                            f"https://api.modrinth.com/v2/project/{slug}",
                            headers=headers, timeout=20
                        )
                        project_response.raise_for_status()
                        canonical_project_id = project_response.json().get("id")
                        if not canonical_project_id:
                            raise RuntimeError(f"Projeto Modrinth inválido: {slug}")
                        if version_id:
                            resp = requests.get(
                                f"https://api.modrinth.com/v2/version/{version_id}",
                                headers=headers, timeout=20
                            )
                        else:
                            resp = requests.get(
                                f"https://api.modrinth.com/v2/project/{slug}/version",
                                params={"game_versions": json.dumps([MC_VERSION]),
                                        "loaders": json.dumps(["paper", "spigot", "bukkit"])},
                                headers=headers, timeout=20
                            )
                        resp.raise_for_status()
                        version_data = resp.json()
                        versions = [version_data] if isinstance(version_data, dict) else version_data
                        selected_file = None
                        for version in versions:
                            if (version.get("project_id") != canonical_project_id
                                    or version.get("version_type") not in allowed_version_types
                                    or MC_VERSION not in version.get("game_versions", [])
                                    or not set(version.get("loaders", [])).intersection(
                                        {"paper", "spigot", "bukkit"})):
                                continue
                            for item in version.get("files", []):
                                filename = item.get("filename", "").lower()
                                if item.get("primary") and filename.endswith(".jar"):
                                    selected_file = item
                                    break
                            if not selected_file:
                                for item in version.get("files", []):
                                    if item.get("filename", "").lower().endswith(".jar"):
                                        selected_file = item
                                        break
                            if selected_file:
                                break
                        if not selected_file:
                            self.log_signal.emit(f"Nenhuma versão compatível de {name} atende Minecraft {MC_VERSION}.")
                            continue
                        source = selected_file["url"]
                        hashes = selected_file.get("hashes", {})
                        if hashes.get("sha512"):
                            expected_hash, expected_algorithm = hashes["sha512"], "sha512"
                        elif hashes.get("sha1"):
                            expected_hash, expected_algorithm = hashes["sha1"], "sha1"

                        if os.path.isfile(p_path) and expected_hash:
                            with open(p_path, "rb") as current_file:
                                current_hash = hashlib.new(
                                    expected_algorithm, current_file.read()
                                ).hexdigest().lower()
                            if current_hash == expected_hash.lower():
                                continue

                    resp = requests.get(source, headers=headers, timeout=30, allow_redirects=True)
                    if resp.status_code == 200 and len(resp.content) > 50000:
                        if expected_hash and hashlib.new(expected_algorithm, resp.content).hexdigest().lower() != expected_hash.lower():
                            self.log_signal.emit(f"O hash de {name} não confere; arquivo descartado.")
                            continue
                        temp_path = p_path + ".part"
                        with open(temp_path, "wb") as f: f.write(resp.content)
                        os.replace(temp_path, p_path)
                    else:
                        self.log_signal.emit(f"Download inválido para {name}; arquivo não instalado.")
                except Exception as e:
                    self.log_signal.emit(f"Falha de rede ao baixar {name}: {e}")

        vc_dir = os.path.join(plugins_dir, "voicechat")
        os.makedirs(vc_dir, exist_ok=True)
        vc_props = os.path.join(vc_dir, "voicechat-server.properties")
        if not os.path.exists(vc_props):
            with open(vc_props, "w", encoding="utf-8") as f:
                f.write("port=24454\n")

    def sync_skins_from_cloud(self):
        try:
            sync_oracle = OracleManager(self.log_signal)
            sync_oracle.connect()
            skin_files = sync_oracle.download_all_skin_files()
            sync_oracle.close()
            if skin_files:
                local_skins_dir = os.path.join(self.profile_dir, "plugins", "SkinsRestorer", "skins")
                os.makedirs(local_skins_dir, exist_ok=True)
                for fname, content in skin_files.items():
                    with open(os.path.join(local_skins_dir, fname), "w") as f: f.write(content)
        except: pass

    def is_local_port_in_use(self, port):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(1)
            return sock.connect_ex(('127.0.0.1', port)) == 0

    def kill_process_on_port(self, port):
        self.log_signal.emit(f"Rastreando processo preso na porta {port}...")
        try:
            if sys.platform == "win32":
                output = subprocess.check_output(f'netstat -ano | findstr :{port}', shell=True).decode(errors='ignore')
                killed = False
                for line in output.splitlines():
                    parts = line.strip().split()
                    if len(parts) >= 5 and "LISTENING" in parts:
                        pid = parts[-1]
                        self.log_signal.emit(f"Exterminando processo fantasma (PID: {pid})...")
                        flags = subprocess.CREATE_NO_WINDOW
                        subprocess.run(['taskkill', '/F', '/PID', str(pid)], creationflags=flags)
                        killed = True
                return killed
            else:
                output = subprocess.check_output(f'lsof -t -i:{port}', shell=True).decode(errors='ignore')
                killed = False
                for pid in output.splitlines():
                    if pid.strip():
                        subprocess.run(['kill', '-9', pid.strip()])
                        killed = True
                return killed
        except Exception:
            pass
        return False

    def wait_for_local_port(self, ip, port, timeout=60):
        start_time = time.time()
        while self.is_running and time.time() - start_time < timeout:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(1)
                if sock.connect_ex((ip, port)) == 0: return True
            time.sleep(1)
        return False

    def start_frpc_tunnel(self):
        token = os.getenv("NOMAD_FRP_TOKEN", "").strip()
        if not token:
            try:
                token = keyring.get_password("PearLauncher", "frp_tunnel") or ""
            except Exception:
                token = ""
        if not re.fullmatch(r"[0-9a-fA-F]{64}", token):
            self.log_signal.emit("Configure o token FRP nas configurações antes de hospedar.")
            return False
        if sys.platform != "win32" or sys.maxsize <= 2**32:
            self.log_signal.emit("O túnel Pear está disponível para Windows 64 bits.")
            return False

        frpc_dir = os.path.join(get_app_data_dir(), "frp", FRP_VERSION)
        os.makedirs(frpc_dir, exist_ok=True)
        frpc_exe = os.path.join(frpc_dir, "frpc.exe")
        if not os.path.isfile(frpc_exe):
            self.log_signal.emit("Baixando o componente de conexão segura...")
            archive_url = f"https://github.com/fatedier/frp/releases/download/v{FRP_VERSION}/frp_{FRP_VERSION}_windows_amd64.zip"
            archive_path = os.path.join(frpc_dir, "frp.zip.part")
            temp_exe = frpc_exe + ".part"
            try:
                response = requests.get(archive_url, timeout=(10, 60))
                response.raise_for_status()
                archive_bytes = response.content
                if hashlib.sha256(archive_bytes).hexdigest() != FRP_WINDOWS_AMD64_SHA256:
                    raise ValueError("A verificação do download falhou.")
                with open(archive_path, "wb") as f:
                    f.write(archive_bytes)
                member_name = f"frp_{FRP_VERSION}_windows_amd64/frpc.exe"
                with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
                    info = archive.getinfo(member_name)
                    if info.file_size <= 0 or info.file_size > 40 * 1024 * 1024:
                        raise ValueError("O arquivo baixado tem um tamanho inesperado.")
                    with archive.open(info) as source, open(temp_exe, "wb") as target:
                        shutil.copyfileobj(source, target)
                os.replace(temp_exe, frpc_exe)
            except Exception as e:
                for temp_path in (archive_path, temp_exe):
                    try:
                        if os.path.exists(temp_path): os.remove(temp_path)
                    except OSError:
                        pass
                self.log_signal.emit(f"Não foi possível preparar a conexão: {e}")
                return False
            finally:
                try:
                    if os.path.exists(archive_path): os.remove(archive_path)
                except OSError:
                    pass

        tunnel_id = uuid.uuid4().hex[:8]
        toml_path = os.path.join(frpc_dir, "frpc.toml")
        token_path = os.path.join(frpc_dir, "frpc.token")
        token_path_toml = token_path.replace("\\", "\\\\")
        with open(token_path, "w", encoding="ascii") as f:
            f.write(token)
        config = f"""serverAddr = "{ORACLE_IP}"
serverPort = 7000
auth.method = "token"
auth.tokenSource.type = "file"
auth.tokenSource.file.path = "{token_path_toml}"

[[proxies]]
name = "pear_tcp_{tunnel_id}"
type = "tcp"
localIP = "127.0.0.1"
localPort = 25565
remotePort = 25577

[[proxies]]
name = "pear_udp_{tunnel_id}"
type = "udp"
localIP = "127.0.0.1"
localPort = 24454
remotePort = 24454
"""
        temp_config = toml_path + ".part"
        with open(temp_config, "w", encoding="utf-8") as f:
            f.write(config)
        os.replace(temp_config, toml_path)

        if self.tunnel_process and self.tunnel_process.poll() is None:
            self.tunnel_process.terminate()
            try:
                self.tunnel_process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.tunnel_process.kill()
        self.tunnel_process = subprocess.Popen(
            [frpc_exe, "-c", toml_path], stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW
        )
        time.sleep(1)
        if self.tunnel_process.poll() is not None:
            self.log_signal.emit("O serviço de túnel encerrou ao iniciar. Confira a configuração do FRP.")
            for temp_path in (toml_path, token_path):
                try: os.remove(temp_path)
                except OSError: pass
            return False
        for temp_path in (toml_path, token_path):
            try: os.remove(temp_path)
            except OSError: pass
        return True

    def run(self):
        try:
            java_check = subprocess.run(["java", "-version"], capture_output=True, text=True, timeout=10)
            java_text = java_check.stderr + java_check.stdout
            java_match = re.search(r'version "(?:1\.)?(\d+)', java_text)
            java_major = int(java_match.group(1)) if java_match else 0
            if java_major < MIN_SERVER_JAVA:
                self.log_signal.emit(f"Este perfil do Minecraft precisa de Java {MIN_SERVER_JAVA} ou superior; encontrado: {java_major or 'desconhecido'}.")
                self.status_signal.emit(False)
                return
        except (OSError, subprocess.TimeoutExpired) as e:
            self.log_signal.emit(f"Não encontrei um Java compatível para iniciar o servidor: {e}")
            self.status_signal.emit(False)
            return

        jar_path = os.path.join(self.profile_dir, "server.jar")
        if not os.path.exists(jar_path):
            self.log_signal.emit("[SISTEMA] Motor do servidor não encontrado localmente.")
            self.log_signal.emit("[SISTEMA] Baixando 'server.jar' direto da sua Nuvem Oracle... (Isso pode levar alguns minutos)")
            try:
                dl_oracle = OracleManager(self.log_signal)
                dl_oracle.connect()
                sftp = dl_oracle.client.open_sftp()
                sftp.get('/home/ubuntu/velocity/server.jar', jar_path)
                sftp.close()
                dl_oracle.close()
                self.log_signal.emit("[SISTEMA] 'server.jar' baixado com sucesso da Nuvem!")
            except Exception as e:
                self.log_signal.emit(f"[ERRO FATAL] Falha ao baixar server.jar da nuvem: {e}")
                self.log_signal.emit("AVISO PRO DONO: Você precisa enviar o 'server.jar' para a pasta '/home/ubuntu/velocity/' na Oracle Cloud via SCP!")
                self.status_signal.emit(False)
                return

        eula_path = os.path.join(self.profile_dir, "eula.txt")
        if not os.path.exists(eula_path):
            with open(eula_path, 'w') as f: f.write("eula=true\n")

        if self.is_local_port_in_use(25565):
            self.log_signal.emit("[SISTEMA] Servidor Fantasma detectado na porta 25565. Iniciando protocolo de eliminação...")
            self.kill_process_on_port(25565)
            time.sleep(2)
            if self.is_local_port_in_use(25565):
                self.log_signal.emit("[ERRO FATAL] O fantasma resistiu! Feche o Java no Gerenciador de Tarefas ou reinicie o PC.")
                self.status_signal.emit(False)
                return
            else:
                self.log_signal.emit("[SISTEMA] Caminho livre! Fantasma eliminado com sucesso. Retomando o boot...")

        server_props = os.path.join(self.profile_dir, "server.properties")
        if os.path.exists(server_props):
            with open(server_props, 'r') as f: data = f.read()
            with open(server_props, 'w') as f: f.write(re.sub(r'(?m)^online-mode=.*', 'online-mode=false', data))

        self.check_and_download_plugins()
        self.sync_skins_from_cloud()

        try:
            secret_path = os.path.join(self.profile_dir, "forwarding.secret")
            if not os.path.exists(secret_path):
                with open(secret_path, 'w') as f: f.write(uuid.uuid4().hex + uuid.uuid4().hex)
            with open(secret_path, 'r') as f: secret = f.read().strip()

            config_dir = os.path.join(self.profile_dir, "config")
            os.makedirs(config_dir, exist_ok=True)
            paper_global = os.path.join(config_dir, "paper-global.yml")

            if not os.path.exists(paper_global):
                with open(paper_global, "w") as f:
                    f.write(f"proxies:\n  velocity-support:\n    enabled: true\n    online-mode: true\n    secret: '{secret}'\n")
            else:
                with open(paper_global, "r") as f: data = f.read()
                if "velocity-support:" in data:
                    data = re.sub(
                        r"^([ \t]*)velocity-support:\s*\n(?:[ \t]+.*\n)*",
                        lambda m: f"{m.group(1)}velocity-support:\n{m.group(1)}  enabled: true\n{m.group(1)}  online-mode: true\n{m.group(1)}  secret: '{secret}'\n",
                        data,
                        flags=re.MULTILINE
                    )
                else:
                    if "proxies:" in data:
                        data = re.sub(
                            r"^([ \t]*)proxies:\s*\n",
                            lambda m: f"{m.group(1)}proxies:\n{m.group(1)}  velocity-support:\n{m.group(1)}    enabled: true\n{m.group(1)}    online-mode: true\n{m.group(1)}    secret: '{secret}'\n",
                            data,
                            flags=re.MULTILINE
                        )
                    else:
                        data += f"\nproxies:\n  velocity-support:\n    enabled: true\n    online-mode: true\n    secret: '{secret}'\n"

                with open(paper_global, "w") as f: f.write(data)

            self.log_signal.emit("Suporte ao Velocity injetado com sucesso no PaperMC.")
        except Exception as e:
            self.log_signal.emit(f"Falha ao configurar Velocity no Paper: {e}")

        self.log_signal.emit("Verificando Save P2P na Nuvem...")
        sync_oracle = None
        try:
            local_zip = os.path.join(self.profile_dir, "cloud_save.zip")
            sync_oracle = OracleManager(self.log_signal)
            sync_oracle.connect()
            sync_oracle.set_host_state(True, self.player_name, 0)
            if sync_oracle.download_world(local_zip):
                with zipfile.ZipFile(local_zip, 'r') as zip_ref:
                    extract_world_archive(zip_ref, self.profile_dir)
                self.log_signal.emit("Backup do mundo restaurado com segurança.")
                os.remove(local_zip)
            else:
                self.log_signal.emit("Nenhum backup anterior foi encontrado; um mundo novo será criado.")
        except Exception as e:
            self.log_signal.emit(f"Falha ao carregar o mundo salvo; o servidor não será iniciado: {e}")
            self.status_signal.emit(False)
            if sync_oracle:
                try:
                    sync_oracle.set_host_state(False)
                except Exception:
                    pass
                sync_oracle.close()
            return
        else:
            if sync_oracle:
                sync_oracle.close()

        ram_flag = f"{self.ram_gb}G"

        aikar_flags = [
            "-XX:+UseG1GC", "-XX:+ParallelRefProcEnabled", "-XX:MaxGCPauseMillis=200",
            "-XX:+UnlockExperimentalVMOptions", "-XX:+DisableExplicitGC",
            "-XX:G1NewSizePercent=30", "-XX:G1MaxNewSizePercent=40", "-XX:G1HeapRegionSize=8M",
            "-XX:G1ReservePercent=20", "-XX:G1HeapWastePercent=5", "-XX:G1MixedGCCountTarget=4",
            "-XX:InitiatingHeapOccupancyPercent=15", "-XX:G1MixedGCLiveThresholdPercent=90",
            "-XX:G1RSetUpdatingPauseTimePercent=5", "-XX:SurvivorRatio=32", "-XX:+PerfDisableSharedMem",
            "-XX:MaxTenuringThreshold=1", "-Dusing.aikars.flags=https://mcflags.emc.gs", "-Daikars.new.flags=true"
        ]

        comando_java = ["java", f"-Xmx{ram_flag}", f"-Xms{ram_flag}"] + aikar_flags + ["-Djline.terminal=jline.UnsupportedTerminal", "-jar", "server.jar", "nogui", "--nojline"]

        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self.server_process = subprocess.Popen(
            comando_java,
            cwd=self.profile_dir,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='replace',
            creationflags=flags
        )

        server_ready_event = threading.Event()
        self.players_online = 0

        def read_paper_logs(process, signal, injection_signal, ready_event):
            try:
                for line in iter(process.stdout.readline, ''):
                    if line:
                        clean_line = line.strip()
                        signal.emit(f"[PAPER] {clean_line}")
                        if "logged in with entity id" in clean_line or "joined the game" in clean_line:
                            self.players_online += 1
                            if self.player_name in clean_line.split(): injection_signal.emit(self.player_name)
                        elif "left the game" in clean_line:
                            self.players_online = max(0, self.players_online - 1)
                        if "Done (" in clean_line or 'For help, type "help"' in clean_line:
                            ready_event.set()
            except Exception as e:
                signal.emit(f"[ERRO_LOGS] {e}")
            finally:
                process.stdout.close()

        log_thread = threading.Thread(target=read_paper_logs,
                                      args=(self.server_process, self.log_signal, self.skin_injection_signal,
                                            server_ready_event), daemon=True)
        log_thread.start()

        self.log_signal.emit("Aguardando o servidor PaperMC subir na porta 25565...")
        if not self.wait_for_local_port("127.0.0.1", 25565, timeout=120):
            self.log_signal.emit("O servidor não iniciou dentro do tempo esperado.")
            self.shutdown_routine()
            return

        try:
            self.log_signal.emit("Estabelecendo conexão VPN direta (FRP)...")
            if not self.start_frpc_tunnel(): raise Exception("Falha ao ligar FRP.")

            self.oracle = OracleManager(self.log_signal)
            self.oracle.connect()
            self.oracle.sync_forwarding_secret(self.profile_dir)

            self.log_signal.emit("Configurando Oracle para rotear túnel interno...")
            if not self.oracle.prepare_and_update(): raise Exception("Falha Velocity TOML")
            if not self.oracle.restart_process(): raise Exception("Falha Boot Velocity")
            if not self.oracle.wait_for_velocity(timeout=60): raise Exception("Falha Logs Velocity")

            self.log_signal.emit("Aguardando o mapa carregar até 100%...")
            server_ready_event.wait(timeout=240)
            if not self.is_running:
                self.shutdown_routine()
                return

            self.log_signal.emit("Servidor e Microfone Online e Roteados!")
            self.status_signal.emit(True)

            while self.is_running and self.server_process.poll() is None:
                try: self.oracle.set_host_state(True, self.player_name, self.players_online)
                except: pass
                QThread.sleep(15)

        except Exception as e:
            self.log_signal.emit(f"Não foi possível iniciar o host: {e}")
            self.shutdown_routine()
            return

        self.shutdown_routine()

    def shutdown_routine(self):
        self.log_signal.emit("Salvando mundo antes de desligar...")
        if self.server_process and self.server_process.poll() is None:
            try:
                self.server_process.stdin.write("save-all\n")
                self.server_process.stdin.flush()
                time.sleep(2)
                self.server_process.stdin.write("stop\n")
                self.server_process.stdin.flush()
                self.server_process.wait(timeout=30)
            except Exception:
                self.server_process.kill()
                try: self.server_process.wait(timeout=5)
                except subprocess.TimeoutExpired: pass

        sync_oracle = None
        try:
            world_path = os.path.join(self.profile_dir, "world")
            has_saved_world = self.server_process is not None and os.path.isfile(os.path.join(world_path, "level.dat"))
            if has_saved_world:
                local_zip = os.path.join(self.profile_dir, "cloud_save.zip")
                with zipfile.ZipFile(local_zip, 'w', zipfile.ZIP_DEFLATED) as zipf:
                    for folder in ['world', 'world_nether', 'world_the_end']:
                        folder_path = os.path.join(self.profile_dir, folder)
                        if os.path.isdir(folder_path):
                            for root, dirs, files in os.walk(folder_path):
                                dirs[:] = [name for name in dirs if name not in ("session.lock",)]
                                for file in files:
                                    path = os.path.join(root, file)
                                    zipf.write(path, os.path.relpath(path, self.profile_dir))
                sync_oracle = OracleManager(self.log_signal)
                sync_oracle.connect()
                sync_oracle.upload_world(local_zip)
                self.log_signal.emit("Backup do mundo enviado; mantidos até dois pontos de restauração.")
            else:
                self.log_signal.emit("Nenhum mundo completo foi gerado; o backup anterior foi preservado.")

            if not sync_oracle:
                sync_oracle = OracleManager(self.log_signal)
                sync_oracle.connect()
            sync_oracle.set_host_state(False)
        except Exception as e:
            self.log_signal.emit(f"Não consegui sincronizar ou liberar o host na nuvem: {e}")
        finally:
            if sync_oracle:
                sync_oracle.close()

        if self.oracle:
            try: self.oracle.close()
            except: pass

        if self.tunnel_process and self.tunnel_process.poll() is None:
            self.tunnel_process.terminate()
            try: self.tunnel_process.wait(timeout=3)
            except subprocess.TimeoutExpired: self.tunnel_process.kill()
        self.status_signal.emit(False)

    def stop(self): self.is_running = False

class PearLauncher(QMainWindow):
    def __init__(self, username, skin_url, is_premium, ghost_mode=False, allow_hosting=True, mc_uuid="", mc_token="", ram_gb=4):
        super().__init__()
        self.player_mode = PLAYER_MODE
        self.username, self.skin_url, self.is_premium = username, skin_url, is_premium
        self.ghost_mode = ghost_mode and not self.player_mode
        self.allow_hosting = allow_hosting and not self.player_mode
        self.mc_uuid, self.mc_token, self.ram_gb = mc_uuid, mc_token, ram_gb
        self.local_staging_mode = is_local_staging_mode()
        self.is_force_quitting = False
        self.is_checking_status = False

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMinimumSize(900, 660)
        self.resize(960, 700)

        icon = create_pear_icon()
        self.setWindowIcon(icon)

        self.tray_icon = QSystemTrayIcon(self)
        self.tray_icon.setIcon(icon)
        self.tray_menu = QMenu()
        show_action = QAction("Abrir Painel", self); show_action.triggered.connect(self.showNormal)
        quit_action = QAction("Sair Totalmente", self); quit_action.triggered.connect(self.force_quit)
        self.tray_menu.addAction(show_action); self.tray_menu.addAction(quit_action)
        self.tray_icon.setContextMenu(self.tray_menu)
        self.tray_icon.activated.connect(self.tray_icon_activated)
        self.tray_icon.show()

        main_widget = QWidget(self)
        main_widget.setObjectName("main_window")
        main_widget.setMinimumSize(900, 660)
        main_widget.setStyleSheet(STYLESHEET)

        main_layout = QVBoxLayout(main_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        main_layout.addWidget(CustomTitleBar(self, f"Pear Launcher v{CURRENT_VERSION} - {self.username}"))

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(20, 20, 20, 20)

        self.tabs = QTabWidget()
        self.tab_launcher = QWidget()
        self.tab_perfil = QWidget()
        self.tab_addons = QWidget()
        self.tab_config = QWidget()

        self.tabs.addTab(self.tab_launcher, "Jogar" if self.player_mode else "Iniciar Servidor / Jogar")
        if not self.player_mode:
            self.tabs.addTab(self.tab_addons, "Mods e plugins")
            self.tabs.addTab(self.tab_perfil, "Skins e Perfil")
            self.tabs.addTab(self.tab_config, "Configurações")
        content_layout.addWidget(self.tabs)

        main_layout.addWidget(content)
        self.setCentralWidget(main_widget)

        self.build_launcher_tab()
        if not self.player_mode:
            self.build_addons_tab()
            self.build_perfil_tab()
            self.build_config_tab()
        self.refresh_setup_state()

        self._tab_fade = None
        self.tabs.currentChanged.connect(self.animate_tab_change)

        if "--startup" in sys.argv and self.ghost_mode and not self.local_staging_mode and not self.player_mode:
            self.hide()
            self.tray_icon.showMessage("Pear Launcher", "Rodando em segundo plano.", QSystemTrayIcon.Information, 3000)
            QTimer.singleShot(1000, self.auto_start_ghost_host)

        self.ping_timer = QTimer(self)
        self.ping_timer.timeout.connect(self.passive_status_check)
        self.ping_timer.start(10000)

    def tray_icon_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.showNormal()
            self.activateWindow()

    def animate_tab_change(self, index):
        page = self.tabs.widget(index)
        if page is None:
            return
        effect = page.graphicsEffect()
        if effect is None:
            from PySide6.QtWidgets import QGraphicsOpacityEffect
            effect = QGraphicsOpacityEffect(page)
            page.setGraphicsEffect(effect)
        effect.setOpacity(0.72)
        self._tab_fade = QPropertyAnimation(effect, b"opacity", self)
        self._tab_fade.setDuration(170)
        self._tab_fade.setStartValue(0.72)
        self._tab_fade.setEndValue(1.0)
        self._tab_fade.setEasingCurve(QEasingCurve.OutCubic)
        self._tab_fade.start()

    def closeEvent(self, event):
        server_running = hasattr(self, "server_thread") and self.server_thread.isRunning()
        if self.is_force_quitting and not server_running:
            event.accept()
        elif self.ghost_mode and not self.is_force_quitting:
            event.ignore()
            self.hide()
            self.tray_icon.showMessage("Pear Launcher", "O launcher continua na bandeja.", QSystemTrayIcon.Information, 3000)
        else:
            event.ignore()
            self.force_quit()

    def force_quit(self):
        if self.is_force_quitting:
            return
        self.is_force_quitting = True
        self.setEnabled(False)
        self.tray_icon.showMessage("Pear Launcher", "Salvando o mundo antes de sair...", QSystemTrayIcon.Information, 5000)
        if hasattr(self, "smart_monitor") and self.smart_monitor:
            self.smart_monitor.stop()
        if hasattr(self, "server_thread") and self.server_thread.isRunning():
            self.server_thread.finished.connect(self.finish_quit)
            self.server_thread.stop()
            return
        self.finish_quit()

    def finish_quit(self):
        if hasattr(self, "server_thread") and self.server_thread.isRunning():
            return
        self.tray_icon.hide()
        self.close()
        QApplication.quit()

    def auto_start_ghost_host(self):
        if self.player_mode or not self.allow_hosting or not has_server_setup(): return
        self.check_thread = CheckOracleThread()
        self.check_thread.result.connect(self.handle_ghost_oracle_check)
        self.check_thread.start()

    def handle_ghost_oracle_check(self, has_host, host_name, players):
        if host_name.startswith("!ERROR:"):
            self.update_status("error")
            self.log(f"Não consegui consultar o host: {host_name[7:]}")
            return
        if not has_host:
            self.update_status("host", players)
            self.start_server()

    def passive_status_check(self):
        if self.local_staging_mode:
            try:
                host, port = get_game_server_address().rsplit(":", 1)
                with socket.create_connection((host.strip("[]"), int(port)), timeout=0.3):
                    self.update_status("local")
            except (OSError, ValueError):
                self.update_status("offline", 0)
            return

        if self.player_mode:
            try:
                host, port = get_game_server_address().rsplit(":", 1)
                with socket.create_connection((host.strip("[]"), int(port)), timeout=0.4):
                    self.update_status("guest", 0)
            except (OSError, ValueError):
                self.update_status("offline", 0)
            return

        if not has_server_setup():
            self.update_status("setup")
            return

        if hasattr(self, 'server_thread') and self.server_thread.isRunning():
            self.update_status("host", getattr(self.server_thread, 'players_online', 0))
            return

        if not self.is_checking_status:
            self.is_checking_status = True
            self.passive_check_thread = CheckOracleThread()
            self.passive_check_thread.result.connect(self.handle_passive_status_result)
            self.passive_check_thread.start()

    def handle_passive_status_result(self, has_host, host_name, players):
        self.is_checking_status = False
        if host_name.startswith("!ERROR:"):
            self.update_status("error")
        elif has_host:
            self.update_status("host" if host_name == self.username else "guest", players)
        else:
            self.update_status("offline", 0)

    def update_status(self, status_type, players=0):
        if status_type == "setup":
            self.server_status_indicator.setText("<span style='color: #a6d779;'>●</span> Configuração pendente")
            self.role_indicator.setText("<span style='color: #95a39a;'>●</span> Configure o servidor para jogar")
            self.players_indicator.hide()
        elif status_type == "error":
            self.server_status_indicator.setText("<span style='color: #ef4444;'>●</span> Conexão indisponível")
            self.role_indicator.setText("<span style='color: #ef4444;'>●</span> Host não confirmado")
            self.players_indicator.hide()
        elif status_type == "host":
            self.server_status_indicator.setText("<span style='color: #10b981; font-size: 14px;'>●</span> Servidor: Online")
            self.role_indicator.setText("<span style='color: #10b981; font-size: 14px;'>●</span> Status: Host")
            self.players_indicator.setText(f"<span style='color: #cbd5e1; font-size: 13px;'>Jogadores Online: {players}</span>")
            self.players_indicator.show()
        elif status_type == "guest":
            self.server_status_indicator.setText("<span style='color: #10b981; font-size: 14px;'>●</span> Servidor: Online")
            self.role_indicator.setText("<span style='color: #3b82f6; font-size: 14px;'>●</span> Status: Convidado")
            self.players_indicator.setText(f"<span style='color: #cbd5e1; font-size: 13px;'>Jogadores Online: {players}</span>")
            self.players_indicator.show()
        elif status_type == "local":
            self.server_status_indicator.setText("<span style='color: #10b981; font-size: 14px;'>●</span> Staging local: Online")
            self.role_indicator.setText("<span style='color: #3b82f6; font-size: 14px;'>●</span> Destino: Este PC")
            self.players_indicator.hide()
        else:
            self.server_status_indicator.setText("<span style='color: #64748b; font-size: 14px;'>●</span> Servidor: Offline")
            self.role_indicator.setText("<span style='color: #64748b; font-size: 14px;'>●</span> Status: Offline")
            self.players_indicator.hide()

        self.server_status_indicator.show()
        self.role_indicator.show()

    def build_launcher_tab(self):
        layout = QVBoxLayout(self.tab_launcher)
        layout.setContentsMargins(26, 24, 26, 24)
        layout.setSpacing(16)

        info_layout = QHBoxLayout()
        welcome = QVBoxLayout()
        info = QLabel(f"Olá, {self.username}")
        info.setObjectName("hero_title")
        subtitle = QLabel(
            "Entre no servidor Pear com sua conta Microsoft."
            if self.player_mode else "Seu mundo está a um clique de distância."
        )
        subtitle.setObjectName("hero_subtitle")
        welcome.addWidget(info)
        welcome.addWidget(subtitle)
        self.server_status_indicator = QLabel()
        self.role_indicator = QLabel()
        self.players_indicator = QLabel()
        info_layout.addLayout(welcome)
        info_layout.addStretch()

        status_box = QVBoxLayout()
        status_box.setSpacing(2)
        status_box.addWidget(self.server_status_indicator, alignment=Qt.AlignRight)
        status_box.addWidget(self.role_indicator, alignment=Qt.AlignRight)
        status_box.addWidget(self.players_indicator, alignment=Qt.AlignRight)

        info_layout.addLayout(status_box)
        hero = QFrame()
        hero.setObjectName("hero_card")
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(22, 18, 22, 18)
        hero_layout.addLayout(info_layout)
        layout.addWidget(hero)

        self.update_status("offline")

        self.setup_notice = QFrame()
        self.setup_notice.setObjectName("setup_notice")
        setup_layout = QHBoxLayout(self.setup_notice)
        setup_layout.setContentsMargins(18, 15, 18, 15)
        setup_copy = QVBoxLayout()
        setup_title = QLabel("Vamos conectar seu servidor")
        setup_title.setObjectName("section_title")
        setup_desc = QLabel("Sua conta está pronta. Falta configurar o acesso seguro à infraestrutura.")
        setup_desc.setObjectName("hero_subtitle")
        setup_desc.setWordWrap(True)
        setup_copy.addWidget(setup_title)
        setup_copy.addWidget(setup_desc)
        setup_layout.addLayout(setup_copy, 1)
        self.btn_setup = QPushButton("Configurar conexão")
        self.btn_setup.setObjectName("btn_primary")
        self.btn_setup.setMinimumHeight(42)
        self.btn_setup.clicked.connect(self.open_server_setup)
        setup_layout.addWidget(self.btn_setup)
        layout.addWidget(self.setup_notice)
        if self.player_mode:
            self.setup_notice.hide()

        play_text = "Entrar no staging local" if self.local_staging_mode else "Jogar no Pear" if self.player_mode else "Jogar"
        self.btn_jogar = QPushButton(play_text)
        self.btn_jogar.setObjectName("btn_primary")
        self.btn_jogar.setMinimumHeight(58)
        self.btn_jogar.clicked.connect(self.on_btn_jogar_clicked)
        layout.addWidget(self.btn_jogar)

        log_heading = QLabel("Atividade")
        log_heading.setObjectName("section_title")
        layout.addWidget(log_heading)
        self.console = QTextEdit()
        self.console.setReadOnly(True)
        self.console.setPlaceholderText("O progresso e o estado do launcher aparecem aqui.")
        layout.addWidget(self.console)
        if self.player_mode:
            self.btn_player_logout = QPushButton("Sair da conta")
            self.btn_player_logout.setObjectName("btn_secondary")
            self.btn_player_logout.clicked.connect(self.do_logout)
            layout.addWidget(self.btn_player_logout)

    def refresh_setup_state(self):
        ready = self.player_mode or self.local_staging_mode or has_server_setup()
        if hasattr(self, "setup_notice"):
            self.setup_notice.setVisible(not ready)
        if hasattr(self, "btn_jogar"):
            self.btn_jogar.setEnabled(ready)
            if not ready:
                self.btn_jogar.setText("Configure a conexão para jogar")
                self.update_status("setup")
            else:
                self.btn_jogar.setText(
                    "Entrar no staging local" if self.local_staging_mode
                    else "Jogar no Pear" if self.player_mode else "Jogar"
                )

    def open_server_setup(self):
        wizard = SetupWizard(self)
        if wizard.exec() == QDialog.Accepted:
            self.refresh_setup_state()
            if not self.local_staging_mode:
                self.update_status("offline")

    def build_addons_tab(self):
        layout = QVBoxLayout(self.tab_addons)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        intro = QLabel("O launcher sincroniza os arquivos do pacote antes de abrir o jogo. Plugins rodam no servidor; mods que o jogo exige também ficam no cliente.")
        intro.setWordWrap(True)
        intro.setObjectName("muted_text")
        layout.addWidget(intro)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setObjectName("package_scroll")
        content = QWidget()
        content.setObjectName("package_content")
        cards = QVBoxLayout(content)
        cards.setSpacing(12)

        sections = [
            ("Plugins do servidor", os.path.abspath(os.path.join("perfis", "vanilla", "plugins")), ".jar"),
            ("Mods instalados no cliente", os.path.join(os.path.abspath("pear_minecraft_client"), "mods"), ".jar"),
        ]
        for title, directory, suffix in sections:
            card = QFrame()
            card.setObjectName("addon_card")
            card_layout = QVBoxLayout(card)
            heading = QLabel(title)
            heading.setObjectName("addon_title")
            card_layout.addWidget(heading)
            try:
                names = sorted(name for name in os.listdir(directory) if name.lower().endswith(suffix))
            except OSError:
                names = []
            detail = QLabel("\n".join(names) if names else "Nenhum arquivo sincronizado ainda.")
            detail.setObjectName("addon_desc")
            detail.setWordWrap(True)
            card_layout.addWidget(detail)
            cards.addWidget(card)

        cards.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll)

    def build_perfil_tab(self):
        layout = QVBoxLayout(self.tab_perfil)
        layout.setContentsMargins(30, 30, 30, 30)
        self.skin_drop = SkinDropLabel()
        self.skin_drop.skin_dropped.connect(self.load_skin_preview)
        layout.addWidget(self.skin_drop)
        layout.addSpacing(15)
        self.btn_upload = QPushButton("Salvar Skin na Nuvem")
        self.btn_upload.setObjectName("btn_primary")
        self.btn_upload.setEnabled(False)
        self.btn_upload.clicked.connect(self.upload_skin)
        layout.addWidget(self.btn_upload)
        layout.addSpacing(10)
        self.txt_skin_url = QLineEdit()
        self.txt_skin_url.setReadOnly(True)
        self.txt_skin_url.setText(f"Skin Ativa: {self.skin_url}" if self.skin_url else "Nenhuma skin salva.")
        layout.addWidget(self.txt_skin_url)
        layout.addStretch()

    def build_config_tab(self):
        tab_layout = QVBoxLayout(self.tab_config)
        tab_layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setObjectName("settings_scroll")
        content = QWidget()
        content.setObjectName("settings_content")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(15)

        layout.addWidget(QLabel("Endereço do servidor Oracle:"))
        self.config_oracle_host = QLineEdit(ORACLE_IP)
        self.config_oracle_host.setPlaceholderText("IP ou domínio")
        layout.addWidget(self.config_oracle_host)
        layout.addWidget(QLabel("Fingerprint SSH SHA256 do console Oracle:"))
        self.config_host_fingerprint = QLineEdit(get_ssh_host_fingerprint())
        self.config_host_fingerprint.setPlaceholderText("SHA256:...")
        layout.addWidget(self.config_host_fingerprint)

        layout.addWidget(QLabel("Chave privada usada para acessar o servidor:"))
        kl = QHBoxLayout()
        self.config_key = QLineEdit()
        self.config_key.setReadOnly(True)
        self.config_key.setText(get_ssh_key_path() or "")
        self.btn_browse_config = QPushButton("Procurar")
        self.btn_browse_config.setObjectName("btn_secondary")
        self.btn_browse_config.setFixedSize(100, 48)
        self.btn_browse_config.clicked.connect(lambda: self.config_key.setText(QFileDialog.getOpenFileName(self, "Chave SSH", "", "Todos os arquivos (*)")[0] or self.config_key.text()))
        kl.addWidget(self.config_key); kl.addWidget(self.btn_browse_config)
        layout.addLayout(kl)

        layout.addWidget(QLabel("Token do túnel FRP (salvo no Gerenciador de Credenciais):"))
        self.config_frp_token = QLineEdit()
        self.config_frp_token.setEchoMode(QLineEdit.Password)
        self.config_frp_token.setPlaceholderText("Deixe vazio para manter o token salvo")
        layout.addWidget(self.config_frp_token)

        layout.addWidget(QLabel("Alocação de Memória RAM para o Jogo/Servidor:"))
        ram_layout = QHBoxLayout()
        self.ram_slider = QSlider(Qt.Horizontal)
        self.ram_slider.setMinimum(2)
        self.ram_slider.setMaximum(12)
        self.ram_slider.setTickPosition(QSlider.TicksBelow)
        self.ram_slider.setTickInterval(2)
        self.ram_slider.setValue(self.ram_gb)

        self.ram_label = QLabel(f"<b>{self.ram_gb} GB</b>")
        self.ram_slider.valueChanged.connect(lambda v: self.ram_label.setText(f"<b>{v} GB</b>"))

        ram_layout.addWidget(self.ram_slider)
        ram_layout.addWidget(self.ram_label)
        layout.addLayout(ram_layout)

        self.config_allow_host = ToggleSwitch()
        self.config_allow_host.setChecked(self.allow_hosting)
        row1 = QHBoxLayout(); row1.addWidget(self.config_allow_host); row1.addWidget(QLabel("Permitir que meu PC seja usado como Servidor")); row1.addStretch()
        layout.addLayout(row1)

        self.config_ghost = ToggleSwitch()
        self.config_ghost.setChecked(self.ghost_mode)
        row2 = QHBoxLayout(); row2.addWidget(self.config_ghost); row2.addWidget(QLabel("Modo Fantasma (Minimizar para o Relógio)")); row2.addStretch()
        layout.addLayout(row2)

        startup_checked = False
        try:
            with open("launcher_settings.json", "r") as f: startup_checked = json.load(f).get("startup", False)
        except: pass
        self.config_startup = ToggleSwitch()
        self.config_startup.setChecked(startup_checked)
        row3 = QHBoxLayout(); row3.addWidget(self.config_startup); row3.addWidget(QLabel("Iniciar junto com o Windows")); row3.addStretch()
        layout.addLayout(row3)

        self.btn_reset_cloud = QPushButton("Resetar Nuvem")
        self.btn_reset_cloud.setObjectName("btn_warning")
        self.btn_reset_cloud.clicked.connect(self.reset_cloud_state)
        layout.addWidget(self.btn_reset_cloud)

        self.btn_save_config = QPushButton("Salvar Configurações")
        self.btn_save_config.setObjectName("btn_primary")
        self.btn_save_config.clicked.connect(self.save_configs)
        layout.addWidget(self.btn_save_config)

        layout.addStretch()
        buttons_layout = QHBoxLayout()
        self.btn_logout = QPushButton("Sair da Conta")
        self.btn_logout.setObjectName("btn_secondary")
        self.btn_logout.clicked.connect(self.do_logout)

        self.btn_shutdown = QPushButton("Desligar Launcher")
        self.btn_shutdown.setObjectName("btn_danger")
        self.btn_shutdown.clicked.connect(self.force_quit)
        buttons_layout.addWidget(self.btn_logout); buttons_layout.addWidget(self.btn_shutdown)
        layout.addLayout(buttons_layout)
        scroll.setWidget(content)
        tab_layout.addWidget(scroll)

    def on_btn_jogar_clicked(self):
        if self.player_mode and not self.local_staging_mode:
            try:
                get_game_server_address()
            except ValueError as exc:
                QMessageBox.warning(self, "Servidor Pear", str(exc))
                return
            self.btn_jogar.setEnabled(False)
            self.btn_jogar.setText("Preparando o Minecraft...")
            self.launch_game()
            return

        if not self.local_staging_mode and not has_server_setup():
            self.refresh_setup_state()
            return
        if self.local_staging_mode:
            try:
                address = get_game_server_address()
                host, port = address.rsplit(":", 1)
                with socket.create_connection((host.strip("[]"), int(port)), timeout=0.5):
                    pass
            except (OSError, ValueError):
                self.update_status("offline", 0)
                QMessageBox.warning(
                    self,
                    "Staging local indisponível",
                    f"Não encontrei um servidor em {os.getenv('PEAR_SERVER_ADDRESS', '127.0.0.1:25565')}.\n"
                    "Inicie o Paper pelo staging antes de entrar.",
                )
                return
            self.update_status("local")
            self.btn_jogar.setEnabled(False)
            self.btn_jogar.setText("Preparando o Minecraft...")
            self.launch_game()
            return

        self.btn_jogar.setEnabled(False)
        self.btn_jogar.setText("Consultando Nuvem...")
        self.check_thread = CheckOracleThread()
        self.check_thread.result.connect(self.handle_jogar_oracle_check)
        self.check_thread.start()

    def handle_jogar_oracle_check(self, has_host, host_name, players):
        if host_name.startswith("!ERROR:"):
            self.update_status("error")
            self.log(f"Não consegui consultar o host: {host_name[7:]}")
            QMessageBox.warning(self, "Servidor indisponível", "Não consegui confirmar se já existe um host. Não vou iniciar outro servidor agora.")
            self.btn_jogar.setText("Jogar")
            self.btn_jogar.setEnabled(True)
            return
        if has_host:
            self.update_status("host" if host_name == self.username else "guest", players)
            self.btn_jogar.setText("Preparando o jogo...")
            self.launch_game()
        else:
            if self.allow_hosting:
                self.update_status("host", 0)
                self.btn_jogar.setText("Iniciando o servidor...")
                self.start_server()
            else:
                self.btn_jogar.setText("Jogar")
                self.btn_jogar.setEnabled(True)

    def launch_game(self):
        self.mc_thread = MinecraftClientThread(self.username, self.is_premium, self.mc_uuid, self.mc_token, self.ram_gb)
        self.mc_thread.log_signal.connect(self.log)
        self.mc_thread.finished.connect(self.on_game_closed)
        self.mc_thread.start()

    def on_game_closed(self):
        self.btn_jogar.setEnabled(True)
        self.btn_jogar.setText("Jogar no Pear" if self.player_mode else "Jogar")

    def start_server(self):
        self.console.clear()
        self.server_thread = ServerRunnerThread(self.username, self.skin_url, self.ram_gb)
        self.server_thread.log_signal.connect(self.log)
        self.server_thread.status_signal.connect(self.on_status)
        self.server_thread.start()

        self.smart_monitor = SmartMonitorThread()
        self.smart_monitor.trigger_shutdown.connect(self.on_heavy_game_detected)
        self.smart_monitor.start()

    def on_heavy_game_detected(self, game_name):
        self.tray_icon.showMessage("Alocação Inteligente", f"Jogo {game_name} detectado! Desligando para não dar Lag.", QSystemTrayIcon.Warning, 5000)
        self.stop_server()
        self.update_status("offline", 0)

    def on_status(self, on):
        if on:
            self.btn_jogar.setText("Abrindo o Minecraft...")
            self.launch_game()
        else:
            self.update_status("offline", 0)
            self.btn_jogar.setText("Jogar")
            self.btn_jogar.setEnabled(True)

    def stop_server(self):
        if hasattr(self, 'smart_monitor') and self.smart_monitor: self.smart_monitor.stop()
        if hasattr(self, 'server_thread'): self.server_thread.stop()

    def save_configs(self):
        oracle_host = self.config_oracle_host.text().strip()
        fingerprint = self.config_host_fingerprint.text().strip()
        if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", oracle_host):
            QMessageBox.warning(self, "Configuração", "Informe um IP ou domínio válido para o servidor.")
            return
        if not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", fingerprint):
            QMessageBox.warning(self, "Configuração", "Informe uma fingerprint SHA256 válida do console Oracle.")
            return
        ssh_key_path = os.path.abspath(os.path.expanduser(self.config_key.text().strip()))
        if not os.path.isfile(ssh_key_path):
            QMessageBox.warning(self, "Configuração", "Selecione uma chave SSH privada existente.")
            return
        settings = {}
        try:
            with open("launcher_settings.json", "r") as f: settings = json.load(f)
        except: pass
        settings["ghost_mode"] = self.config_ghost.isChecked()
        settings["startup"] = self.config_startup.isChecked()
        settings["allow_hosting"] = self.config_allow_host.isChecked()
        settings["ram_gb"] = self.ram_slider.value()
        settings["ssh_key_path"] = ssh_key_path
        settings["oracle_host"] = oracle_host
        settings["ssh_host_fingerprint"] = fingerprint
        global ORACLE_IP, _LOCAL_SETTINGS
        ORACLE_IP = oracle_host
        _LOCAL_SETTINGS = settings
        token = self.config_frp_token.text().strip()
        if token:
            if not re.fullmatch(r"[0-9a-fA-F]{64}", token):
                QMessageBox.warning(self, "Configuração", "O token FRP deve ter 64 caracteres hexadecimais.")
                return
            try:
                keyring.set_password("PearLauncher", "frp_tunnel", token)
            except Exception as e:
                QMessageBox.warning(self, "Configuração", f"Não foi possível guardar o token com segurança: {e}")
                return
        with open("launcher_settings.json", "w", encoding="utf-8") as f: json.dump(settings, f)

        if self.config_startup.isChecked() and sys.platform == "win32":
            subprocess.run(['reg', 'add', 'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run', '/v', 'PearLauncher', '/t', 'REG_SZ', '/d', f'"{os.path.abspath(sys.argv[0])}" --startup', '/f'], creationflags=subprocess.CREATE_NO_WINDOW)
        elif not self.config_startup.isChecked() and sys.platform == "win32":
            subprocess.run(['reg', 'delete', 'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run', '/v', 'PearLauncher', '/f'], creationflags=subprocess.CREATE_NO_WINDOW)


        self.ghost_mode = self.config_ghost.isChecked()
        self.allow_hosting = self.config_allow_host.isChecked()
        self.ram_gb = self.ram_slider.value()
        self.refresh_setup_state()
        if not self.allow_hosting and hasattr(self, 'server_thread') and self.server_thread.isRunning():
            self.stop_server()
            self.update_status("offline", 0)

    def do_logout(self):
        try:
            with open("launcher_settings.json", "r") as f: data = json.load(f)
            for key in ("saved_user", "saved_pass", "ms_token", "ms_username", "ms_uuid", "ms_skin"):
                data.pop(key, None)
            data["is_microsoft"] = False
            with open("launcher_settings.json", "w") as f: json.dump(data, f)
        except (OSError, json.JSONDecodeError):
            pass

        self.stop_server()
        self.force_quit()

    def reset_cloud_state(self):
        try:
            oracle = OracleManager(self.log)
            oracle.connect()
            oracle.set_host_state(False)
            oracle.close()
            self.log("Nuvem resetada com sucesso!")
        except: pass

    def load_skin_preview(self, file_path):
        self.current_skin_path = file_path
        self.skin_drop.setPixmap(QPixmap(file_path).scaled(150, 150, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.btn_upload.setEnabled(True)

    def upload_skin(self):
        if not self.current_skin_path: return
        self.btn_upload.setText("Salvando..."); self.btn_upload.setEnabled(False)
        self.up_worker = SkinUploadWorker(self.current_skin_path, self.username)
        self.up_worker.result_signal.connect(self.handle_upload_result)
        self.up_worker.start()

    def handle_upload_result(self, status, url):
        self.btn_upload.setEnabled(True)
        if status == "SUCCESS":
            self.skin_url = url
            self.btn_upload.setText("Salvar Skin (atualizar)")
            self.txt_skin_url.setText(f"Nova Skin Ativa: {url}")
        else: self.btn_upload.setText("Tentar Novamente")

    def log(self, msg):
        if self.console.document().blockCount() > 1000:
            cursor = self.console.textCursor()
            cursor.movePosition(cursor.Start)
            cursor.select(cursor.BlockUnderCursor)
            cursor.removeSelectedText()
            cursor.deleteChar()

        self.console.append(msg)
        self.console.verticalScrollBar().setValue(self.console.verticalScrollBar().maximum())

class SetupConnectionWorker(QThread):
    result = Signal(bool, str)

    def __init__(self, host, fingerprint, key_path):
        super().__init__()
        self.host, self.fingerprint, self.key_path = host, fingerprint, key_path

    def run(self):
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(PinnedHostKeyPolicy(self.fingerprint))
        try:
            client.connect(self.host, username=SSH_USER, port=22, key_filename=self.key_path,
                           timeout=10, banner_timeout=10, auth_timeout=10,
                           allow_agent=False, look_for_keys=False)
            client.close()
            self.result.emit(True, "Conexão segura confirmada.")
        except Exception as exc:
            self.result.emit(False, str(exc))
            try: client.close()
            except Exception: pass


class SetupWizard(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(610, 555)
        self._tested_values = None

        main_widget = QWidget(self)
        main_widget.setObjectName("main_window")
        main_widget.setFixedSize(610, 555)
        main_widget.setStyleSheet(STYLESHEET)
        main_layout = QVBoxLayout(main_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        main_layout.addWidget(CustomTitleBar(self, "Conexão Pear"))

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(34, 22, 34, 28)
        content_layout.setSpacing(10)
        title = QLabel("Conexão do servidor")
        title.setObjectName("hero_title")
        content_layout.addWidget(title)
        desc = QLabel("Informe os dados de acesso à infraestrutura. O Pear testa a conexão antes de liberar o acesso.")
        desc.setObjectName("hero_subtitle")
        desc.setWordWrap(True)
        content_layout.addWidget(desc)
        content_layout.addSpacing(6)

        content_layout.addWidget(QLabel("Endereço do servidor (IP ou domínio)"))
        self.input_host = QLineEdit(_LOCAL_SETTINGS.get("oracle_host", ORACLE_IP))
        self.input_host.setPlaceholderText("ex.: 203.0.113.10")
        self.input_host.textChanged.connect(self.invalidate_test)
        content_layout.addWidget(self.input_host)
        content_layout.addWidget(QLabel("Fingerprint SSH do servidor"))
        self.input_fingerprint = QLineEdit(get_ssh_host_fingerprint())
        self.input_fingerprint.setPlaceholderText("SHA256:…")
        self.input_fingerprint.textChanged.connect(self.invalidate_test)
        content_layout.addWidget(self.input_fingerprint)
        hint = QLabel("A fingerprint identifica o servidor. Não use uma fingerprint obtida apenas com ssh-keyscan sem conferi-la por uma fonte confiável.")
        hint.setObjectName("muted_text")
        hint.setWordWrap(True)
        content_layout.addWidget(hint)
        content_layout.addWidget(QLabel("Sua chave privada SSH (nunca compartilhe este arquivo)"))
        key_row = QHBoxLayout()
        self.input_key = QLineEdit()
        self.input_key.setReadOnly(True)
        self.input_key.setPlaceholderText("Selecione o arquivo .key/.pem autorizado para esta VM")
        self.input_key.setText(get_ssh_key_path() or "")
        self.btn_b = QPushButton("Selecionar arquivo")
        self.btn_b.setObjectName("btn_secondary")
        self.btn_b.clicked.connect(self.browse_key)
        key_row.addWidget(self.input_key, 1)
        key_row.addWidget(self.btn_b)
        content_layout.addLayout(key_row)

        self.status_label = QLabel("Ainda não testado.")
        self.status_label.setObjectName("muted_text")
        content_layout.addWidget(self.status_label)
        self.btn_test = QPushButton("Testar conexão segura")
        self.btn_test.setObjectName("btn_secondary")
        self.btn_test.clicked.connect(self.test_connection)
        content_layout.addWidget(self.btn_test)
        self.btn_s = QPushButton("Salvar conexão")
        self.btn_s.setObjectName("btn_primary")
        self.btn_s.setEnabled(False)
        self.btn_s.clicked.connect(self.save)
        content_layout.addWidget(self.btn_s)
        main_layout.addWidget(content)

    def invalidate_test(self, *_):
        self._tested_values = None
        self.btn_s.setEnabled(False)
        self.status_label.setText("Dados alterados. Teste a conexão novamente.")

    def browse_key(self):
        path, _ = QFileDialog.getOpenFileName(self, "Selecionar chave SSH privada", "", "Chaves SSH (*.key *.pem);;Todos os arquivos (*)")
        if path:
            self.input_key.setText(path)
            self.invalidate_test()

    def test_connection(self):
        host = self.input_host.text().strip()
        fingerprint = self.input_fingerprint.text().strip()
        key_path = os.path.abspath(os.path.expanduser(self.input_key.text().strip()))
        if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", host):
            QMessageBox.warning(self, "Configuração", "Informe um IP ou domínio válido.")
            return
        if not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", fingerprint):
            QMessageBox.warning(self, "Configuração", "Informe uma fingerprint SSH SHA256 válida e verificada.")
            return
        if not os.path.isfile(key_path):
            QMessageBox.warning(self, "Configuração", "Selecione uma chave privada existente e autorizada nesta VM.")
            return
        self._tested_values = None
        self.btn_s.setEnabled(False)
        self.btn_test.setEnabled(False)
        self.btn_test.setText("Testando…")
        self.status_label.setText("Verificando fingerprint e autenticação SSH…")
        self.worker = SetupConnectionWorker(host, fingerprint, key_path)
        self.worker.result.connect(self.on_test_result)
        self.worker.start()

    def on_test_result(self, ok, message):
        self.btn_test.setEnabled(True)
        self.btn_test.setText("Testar conexão segura")
        if ok:
            self._tested_values = (self.input_host.text().strip(), self.input_fingerprint.text().strip(), os.path.abspath(os.path.expanduser(self.input_key.text().strip())))
            self.status_label.setText(message)
            self.status_label.setStyleSheet("color: #a9d875;")
            self.btn_s.setEnabled(True)
        else:
            self.status_label.setText("Não foi possível validar a conexão: " + message[:160])
            self.status_label.setStyleSheet("color: #e58f8f;")
            self.btn_s.setEnabled(False)

    def save(self):
        host = self.input_host.text().strip()
        fingerprint = self.input_fingerprint.text().strip()
        key_path = os.path.abspath(os.path.expanduser(self.input_key.text().strip()))
        if self._tested_values != (host, fingerprint, key_path):
            self.invalidate_test()
            return
        settings = {}
        try:
            with open("launcher_settings.json", "r", encoding="utf-8") as f:
                settings = json.load(f)
        except (OSError, json.JSONDecodeError):
            pass
        settings.update({"ssh_key_path": key_path, "oracle_host": host, "ssh_host_fingerprint": fingerprint})
        with open("launcher_settings.json", "w", encoding="utf-8") as f:
            json.dump(settings, f)
        global ORACLE_IP, _LOCAL_SETTINGS
        ORACLE_IP = host
        _LOCAL_SETTINGS = settings
        self.accept()

if __name__ == "__main__":
    app = QApplication(sys.argv)

    update_splash = SplashUpdateWindow()
    update_splash.exec()

    ghost_mode = allow_hosting = True
    ram_gb = 4
    try:
        with open("launcher_settings.json", "r") as f:
            settings = json.load(f)
            ghost_mode = settings.get("ghost_mode", False)
            allow_hosting = settings.get("allow_hosting", True)
            ram_gb = settings.get("ram_gb", 4)
    except: pass

    login = LoginWindow()
    if login.exec() == QDialog.Accepted:
        w = PearLauncher(login.logged_user, login.logged_skin, login.logged_premium, ghost_mode, allow_hosting, login.logged_uuid, login.logged_token, ram_gb)
        if PLAYER_MODE or not ("--startup" in sys.argv and ghost_mode):
            w.show()
        sys.exit(app.exec())
    else:
        sys.exit()
