"""
PEAR PROJECT - PEAR LAUNCHER V1.0 (PySide6)
Launcher PySide6, provisionamento do perfil Fabric e gestão remota Oracle por SSH.
"""
import os
import json
import requests
import psutil
from dotenv import load_dotenv
import sys
import time
import socket
import threading
import logging
import stat
import subprocess
import queue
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
from pear_launcher.server_profile import FabricServerProfile
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTextEdit, QMessageBox, QTabWidget, QFileDialog, QDialog,
                               QSystemTrayIcon, QMenu, QCheckBox, QSlider, QProgressBar,
                               QScrollArea, QFrame, QGridLayout)
from PySide6.QtCore import Qt, QRectF, QPointF, QThread, Signal, QTimer, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import QFont, QPixmap, QImage, QIcon, QAction, QPainter, QColor, QPen, QPolygonF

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

CURRENT_VERSION = "1.3.0"
GITHUB_RELEASES_API = "https://api.github.com/repos/AqueleSales/Pear_project/releases/latest"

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
EXECUTABLE_STEM = Path(sys.argv[0]).stem.lower()
ADMIN_MODE = (
    os.getenv("PEAR_ADMIN_MODE", "").strip().lower() in {"1", "true", "yes", "on"}
    or "admin" in EXECUTABLE_STEM
)
LOCAL_TEST_MODE = (
    os.getenv("PEAR_LOCAL_TEST_MODE", "").strip().lower() in {"1", "true", "yes", "on"}
    or "localtest" in EXECUTABLE_STEM
    or EXECUTABLE_STEM == "pearlauncher-v1.0"
)
LOCAL_FABRIC_MODE = LOCAL_TEST_MODE or ADMIN_MODE
PLAYER_MODE = (
    not ADMIN_MODE and (
        LOCAL_TEST_MODE
        or os.getenv("PEAR_PLAYER_MODE", "").strip().lower() in {"1", "true", "yes", "on"}
        or "player" in EXECUTABLE_STEM
    )
)
UPDATE_CHANNEL = (
    "admin" if ADMIN_MODE else
    "test" if ("teste" in EXECUTABLE_STEM or "test-v" in EXECUTABLE_STEM) else
    "legacy"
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
FABRIC_LOADER_VERSION = "0.20.1"
FABRIC_SERVER_JAR_NAME = "fabric-server-mc.26.3-loader.0.20.1-launcher.1.1.2.jar"
FABRIC_SERVER_JAR_URL = "https://meta.fabricmc.net/v2/versions/loader/26.3/0.20.1/1.1.2/server/jar"
FABRIC_SERVER_JAR_SHA256 = "70446947655b4f8f286aba896aa4c19a255e8ca8a730636ef2a6017ae4415d95"
TEMURIN_JRE_SHA256 = "3260a1b9899f30ac80d737daafc053042c525249f52d066101fbf81d78d73f25"
PROXY_SERVER_NAME = "nomad-backend"
WORLD_BACKUP_INTERVAL_MINUTES = 10

MOD_HELP = {
    "3dskinlayers": "Mostra camadas do visual do jogador em 3D; não cria NPCs.",
    "advanced-mobility": "Adiciona rastejar e escalar; os atalhos ficam em Configurações > Controles.",
    "advanced-netherite": "Adiciona equipamentos e melhorias de netherita.",
    "appleskin": "Mostra informações de fome e saturação dos alimentos.",
    "arsenal-rpg-series": "Adiciona armas e conteúdo de RPG.",
    "assorted-lib": "Biblioteca necessária para os mods Assorted.",
    "assorted-mobs": "Adiciona criaturas e encontros ao mundo.",
    "attributes": "Biblioteca de atributos usada pelo sistema de skills.",
    "balm": "Biblioteca de compatibilidade usada por outros mods.",
    "bclib": "Biblioteca usada por BetterEnd e BetterNether.",
    "better-combat": "Muda o combate corpo a corpo e anima os golpes.",
    "betterend": "Adiciona biomas, recursos e conteúdo ao End.",
    "betternether": "Adiciona biomas e conteúdo ao Nether.",
    "cloth-config": "Tela e biblioteca de configuração para outros mods.",
    "command-aliases": "Permite criar atalhos de comandos como /lobby e /wild.",
    "cristellib": "Biblioteca necessária para alguns mods de conteúdo.",
    "elytra--slot": "Cria um único espaço extra para qualquer elytra.",
    "elytra-trims": "Permite personalizar visualmente a elytra com acabamentos.",
    "enchantments-ex": "Adiciona encantamentos novos.",
    "entityculling": "Otimiza o desenho de entidades fora da visão.",
    "explorers-compass": "Ajuda a localizar estruturas pelo mundo.",
    "fabric-api": "Base técnica exigida pelos mods Fabric.",
    "fabric-language-kotlin": "Base técnica usada por mods feitos em Kotlin.",
    "ferrite-core": "Reduz o uso de memória do Minecraft.",
    "ffexhaustion": "Adiciona a barra de cansaço/stamina; não é a barra de fome.",
    "forge-config-api-port": "Compatibilidade para configurações de mods.",
    "friends-and-foes": "Adiciona criaturas inspiradas em votos antigos do Minecraft.",
    "hang-glider": "Adiciona um planador para descer e viajar pelo ar.",
    "heart-containers": "Adiciona peças e recipientes para aumentar os corações máximos.",
    "immediatelyfast": "Otimiza a interface e a renderização.",
    "immersive-melodies": "Permite tocar e compartilhar músicas com instrumentos.",
    "instrumentum": "Adiciona instrumentos e itens musicais.",
    "inventory-overlay": "Mostra informações de inventário e recipientes na interface.",
    "iris": "Carrega shaders gráficos compatíveis com Sodium.",
    "journeymap": "Mapa do mundo, minimapa e marcações.",
    "lambdynamiclights": "Faz itens luminosos iluminarem o ambiente na mão.",
    "litematica": "Permite carregar esquemas/blueprints para construir.",
    "lithium": "Otimiza o processamento do mundo e entidades.",
    "malilib": "Biblioteca de configuração usada pelo Litematica.",
    "naturalist": "Adiciona animais ao mundo.",
    "natures-compass": "Ajuda a encontrar biomas específicos.",
    "not-enough-animations": "Adiciona animações em terceira pessoa.",
    "npc-maker": "Cria NPCs, diálogos e modelos personalizados; exige permissão de administrador.",
    "pear-lobby-rules": "Bloqueia a colocação de blocos e mantém a stamina em zero dentro do lobby.",
    "player-animation-library": "Biblioteca de animações usada por outros mods.",
    "player-emotes": "Adiciona emotes e gestos para jogadores.",
    "promenade": "Adiciona biomas e paisagens novas.",
    "punchy-fpa": "Adiciona conteúdo de Punchy! ao pacote.",
    "punchystudio": "Ferramentas e conteúdo do Punchy! Studio.",
    "puzzles-lib": "Biblioteca necessária para outros mods.",
    "ranged-weapon-api": "Biblioteca de armas de longa distância.",
    "shogi": "Adiciona shogi como atividade dentro do jogo.",
    "simple-voice-chat": "Chat de voz por proximidade; requer configuração de rede para amigos remotos.",
    "skills": "Adiciona árvore de habilidades; atalho Pear: F6.",
    "sodium": "Otimiza a renderização e pode melhorar o FPS.",
    "spell-engine": "Base para magias e habilidades mágicas.",
    "spell-power": "Atributos de poder usados pelo sistema de magias.",
    "stronger-skill-tree-for-pufferfishs-skills": "Expande a árvore de habilidades.",
    "structory-towers": "Adiciona torres e estruturas para explorar.",
    "towns-and-towers": "Adiciona vilas e torres ao mundo.",
    "trek": "Adiciona conteúdo de exploração e aventura.",
    "tooltrims": "Permite decorar ferramentas, armas e escudos com moldes de ferraria vanilla.",
    "server-advancements": "No servidor, cria zonas de descoberta com anúncios, recompensas e histórico por jogador; comandos de administração começam com /oasisadv.",
    "trinkets-updated": "Fornece espaços de acessórios como anéis, capa e outros itens.",
    "unruled-api": "Biblioteca usada por mods de geração de mundo.",
    "variablesprint": "Adiciona controle de corrida/sprint.",
    "veinminer": "Quebra veios de minérios em sequência conforme a configuração.",
    "villager-names-serilum": "Dá nomes aos aldeões.",
    "waystones": "Adiciona pedras para teletransporte entre locais descobertos.",
    "worldweaver": "Biblioteca e ferramentas de geração de mundo.",
    "yacl": "Biblioteca de telas de configuração.",
    "yori3os-grappling-hooks": "Adiciona ganchos para se puxar e atravessar o terreno.",
    "life-steal": "Perder para outro jogador reduz corações; é diferente do Hardcore vanilla.",
    "essential-commands": "Comandos de /spawn, /rtp e casas do servidor.",
    "ec-core": "Biblioteca necessária ao Essential Commands.",
    "collective": "Biblioteca usada por mods do Serilum.",
    "nature-compass": "Localiza biomas no servidor.",
    "oasisspawn": "Protege o lobby contra PvP, dano de monstros, explosões e entrada de hostis.",
}


def get_game_server_address():
    if LOCAL_FABRIC_MODE:
        return "127.0.0.1:25565"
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
    if LOCAL_FABRIC_MODE:
        return True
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


def find_project_root():
    bases = [Path.cwd(), Path(sys.argv[0]).resolve().parent, Path(__file__).resolve().parent]
    seen = set()
    fallback_root = None
    for base in bases:
        for parent in (base, *base.parents):
            for candidate in (parent, parent / "Pear_project"):
                try:
                    candidate = candidate.resolve()
                except OSError:
                    continue
                if candidate in seen:
                    continue
                seen.add(candidate)
                staging_paper = candidate / "staging" / MC_VERSION / "server" / "paper.jar"
                packaged_paper = candidate / "Pacote-Drive" / "Versões" / f"Paper-{MC_VERSION}" / f"paper-{MC_VERSION}-277.jar"
                direct_packaged_paper = candidate / "Versões" / f"Paper-{MC_VERSION}" / f"paper-{MC_VERSION}-277.jar"
                packaged_modpack = candidate / "Pacote-Drive" / "Mods" / "Fabric" / f"manifest-{MC_VERSION}.json"
                direct_modpack = candidate / "Mods" / "Fabric" / f"manifest-{MC_VERSION}.json"
                if (staging_paper.is_file() or packaged_paper.is_file()
                        or packaged_modpack.is_file()):
                    if (candidate / ".git").exists():
                        return candidate
                    if fallback_root is None:
                        fallback_root = candidate
                elif (direct_packaged_paper.is_file() or direct_modpack.is_file()) and fallback_root is None:
                    fallback_root = candidate.parent if candidate.name.lower() == "pacote-drive" else candidate
    return fallback_root


def find_java_25():
    candidates = []
    configured_home = os.getenv("PEAR_JAVA_HOME", "").strip()
    if configured_home:
        java_home = Path(os.path.expandvars(os.path.expanduser(configured_home)))
        candidates.extend((java_home / "bin" / "java.exe", java_home / "java.exe"))
        if java_home.name.lower() == "java.exe":
            candidates.insert(0, java_home)

    local_app_data = os.getenv("LOCALAPPDATA")
    if local_app_data:
        runtime_root = Path(local_app_data) / "PearLauncher" / "runtimes"
        if runtime_root.is_dir():
            for runtime in runtime_root.glob("temurin-25*"):
                candidates.extend(runtime.glob("**/bin/java.exe"))

    path_java = shutil.which("java")
    if path_java:
        candidates.append(Path(path_java))

    seen = set()
    for java_exe in candidates:
        try:
            java_exe = java_exe.resolve()
            if java_exe in seen or not java_exe.is_file():
                continue
            seen.add(java_exe)
            result = subprocess.run(
                [str(java_exe), "-version"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            version_text = (result.stdout or "") + (result.stderr or "")
            if result.returncode == 0 and re.search(r'\b25(?:\.|\s|$)', version_text):
                return java_exe
        except (OSError, subprocess.SubprocessError):
            continue

    project_root = find_project_root()
    if project_root is not None:
        archive_path = (
            project_root / "Pacote-Drive" / "Versões" / "Java-25"
            / "OpenJDK25U-jre_x64_windows_hotspot_25.0.5.1_2.zip"
        )
        if archive_path.is_file():
            runtime_root = Path(get_app_data_dir()) / "runtimes" / "temurin-25.0.5.1"
            try:
                hasher = hashlib.sha256()
                with archive_path.open("rb") as archive_file:
                    for chunk in iter(lambda: archive_file.read(1024 * 1024), b""):
                        hasher.update(chunk)
                if hasher.hexdigest().lower() != TEMURIN_JRE_SHA256:
                    return None
                runtime_root.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(archive_path) as archive:
                    total_uncompressed = sum(info.file_size for info in archive.infolist())
                    if total_uncompressed > 1024 * 1024 * 1024:
                        return None
                    for info in archive.infolist():
                        member = Path(info.filename)
                        if member.is_absolute() or ".." in member.parts or ":" in info.filename:
                            return None
                    archive.extractall(runtime_root)
                for java_exe in runtime_root.glob("**/bin/java.exe"):
                    result = subprocess.run(
                        [str(java_exe), "-version"], capture_output=True,
                        text=True, errors="replace", timeout=8,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    output = (result.stdout or "") + (result.stderr or "")
                    if result.returncode == 0 and re.search(r'\b25(?:\.|\s|$)', output):
                        return java_exe.resolve()
            except (OSError, zipfile.BadZipFile, subprocess.SubprocessError):
                return None
    return None


def _copy_missing_tree(source_dir, target_dir):
    if not source_dir.is_dir():
        return
    for source_path in source_dir.rglob("*"):
        relative = source_path.relative_to(source_dir)
        target_path = target_dir / relative
        if source_path.is_dir():
            target_path.mkdir(parents=True, exist_ok=True)
        elif not target_path.exists():
            target_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, target_path)


def _sync_managed_tree(source_dir, target_dir):
    """Refresh launcher-managed files without deleting player-created files."""
    if not source_dir.is_dir():
        return
    for source_path in source_dir.rglob("*"):
        relative = source_path.relative_to(source_dir)
        target_path = target_dir / relative
        if source_path.is_dir():
            target_path.mkdir(parents=True, exist_ok=True)
        else:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, target_path)


def _sync_managed_properties(source_path, target_path):
    """Update Pear-owned Java properties while preserving unrelated settings."""
    source_path = Path(source_path)
    target_path = Path(target_path)
    source_lines = source_path.read_text(encoding="utf-8", errors="replace").splitlines()
    try:
        current_lines = target_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        current_lines = []

    managed = {}
    for line in source_lines:
        key, separator, value = line.partition("=")
        key = key.strip()
        if separator and key and not key.startswith(("#", "!")):
            managed[key] = value.strip()

    seen = set()
    result = []
    for line in current_lines:
        key, separator, _value = line.partition("=")
        key = key.strip()
        if separator and key in managed:
            result.append(f"{key}={managed[key]}")
            seen.add(key)
        else:
            result.append(line)
    result.extend(f"{key}={value}" for key, value in managed.items() if key not in seen)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text("\n".join(result) + "\n", encoding="utf-8")


def apply_pear_mod_keybinds(game_dir):
    """Keep the modpack's known overlapping default binds out of the way."""
    options_path = Path(game_dir) / "options.txt"
    try:
        lines = options_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    rebind = {
        "key_key.journeymap.fullscreen_create_waypoint": "key.keyboard.unknown",
        "key_key.journeymap.fullscreen_chat_position": "key.keyboard.unknown",
        "key_key.journeymap.fullscreen_follow_player": "key.keyboard.unknown",
        "key_key.journeymap.fullscreen_options": "key.keyboard.unknown",
        "key_key.journeymap.toggle_entity_names": "key.keyboard.unknown",
        "key_key.journeymap.hold_entity_names": "key.keyboard.unknown",
        "key_key.journeymap.fullscreen_waypoints": "key.keyboard.f7",
        "key_key.playeremotes.wheel": "key.keyboard.f9",
        "key_key.mobilitymodifications.crawl": "key.keyboard.left.alt",
        "key_key.mobilitymodifications.climb": "key.keyboard.z",
        "key_keybindings.spell_engine.bypass_spell_hotbar": "key.keyboard.unknown",
        "key_iris.keybind.reload": "key.keyboard.unknown",
        "key_iris.keybind.toggleShaders": "key.keyboard.unknown",
        "key_iris.keybind.shaderPackSelection": "key.keyboard.unknown",
        "key_key.punchy.inspect": "key.keyboard.f10",
        "key_key.punchy_studio.open": "key.keyboard.f12",
        "key_key.yo_hooks.jump": "key.keyboard.unknown",
        "key_key.punchy.triggerable.punchy_sword_inspect_old": "key.keyboard.unknown",
        "key_key.punchy.triggerable.punchy_sword_inspect_rework": "key.keyboard.unknown",
        # /back shipped on S and replaced vanilla backward movement.
        "key_key.back": "key.keyboard.f8",
        # NPC Maker's admin screens shared J/K with other mod actions; use commands instead.
        "key_key.npcmaker.factions": "key.keyboard.unknown",
        "key_key.npcmaker.quests": "key.keyboard.unknown",
        # Keep the skill tree available without colliding with NPC Maker's default K binding.
        "key_key.puffish_skills.open": "key.keyboard.f6",
    }
    output = []
    found = set()
    for line in lines:
        if line.startswith("key_key.punchy_moves."):
            continue
        key, separator, _value = line.partition(":")
        if separator and key in rebind:
            output.append(f"{key}:{rebind[key]}")
            found.add(key)
        else:
            output.append(line)
    output.extend(f"{key}:{value}" for key, value in rebind.items() if key not in found)
    options_path.parent.mkdir(parents=True, exist_ok=True)
    options_path.write_text("\n".join(output) + "\n", encoding="utf-8")


def _force_key_value_file(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    found = set()
    updated = []
    for line in lines:
        key, separator, _value = line.partition("=")
        if separator and key.strip() in values:
            key = key.strip()
            updated.append(f"{key}={values[key]}")
            found.add(key)
        else:
            updated.append(line)
    for key, value in values.items():
        if key not in found:
            updated.append(f"{key}={value}")
    path.write_text("\n".join(updated) + "\n", encoding="utf-8")


def _force_yaml_section(path, section, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []

    section_index = next(
        (index for index, line in enumerate(lines)
         if line.strip() == f"{section}:" and not line[:1].isspace()),
        None,
    )
    if section_index is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"{section}:")
        section_index = len(lines) - 1

    section_end = len(lines)
    for index in range(section_index + 1, len(lines)):
        line = lines[index]
        if line.strip() and not line[:1].isspace() and not line.lstrip().startswith("#"):
            section_end = index
            break

    found = set()
    for index in range(section_index + 1, section_end):
        line = lines[index]
        match = re.match(r"^(\s*)([A-Za-z0-9_-]+)\s*:", line)
        if match and match.group(2) in values:
            key = match.group(2)
            lines[index] = f"  {key}: {values[key]}"
            found.add(key)
    insert_at = section_end
    additions = []
    for key, value in values.items():
        if key not in found:
            additions.append(f"  {key}: {value}")
    lines[insert_at:insert_at] = additions
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def prepare_local_test_server():
    project_root = find_project_root()
    if project_root is None:
        raise RuntimeError(
            "Não encontrei os arquivos Paper e plugins. Mantenha o launcher junto à pasta Pear_project ou ao pacote do Pear."
        )

    source_server = project_root / "staging" / MC_VERSION / "server"
    source_paper = source_server / "paper.jar"
    source_plugins = source_server / "plugins"
    source_config = source_server / "config"
    source_properties = source_server / "server.properties"

    if not source_paper.is_file():
        package_root = project_root / "Pacote-Drive"
        source_paper = package_root / "Versões" / f"Paper-{MC_VERSION}" / f"paper-{MC_VERSION}-277.jar"
        source_plugins = package_root / "Plugins" / "Paper"
        source_config = package_root / "Server" / "config"
        source_properties = package_root / "Server" / "server.properties"
    if not source_paper.is_file():
        raise RuntimeError(f"Não encontrei o Paper {MC_VERSION} junto ao launcher.")

    server_dir = Path(get_app_data_dir()) / "local-server" / MC_VERSION
    server_dir.mkdir(parents=True, exist_ok=True)
    paper_target = server_dir / "paper.jar"
    if not paper_target.is_file():
        shutil.copy2(source_paper, paper_target)

    _copy_missing_tree(source_plugins, server_dir / "plugins")
    _copy_missing_tree(source_config, server_dir / "config")

    _force_key_value_file(
        server_dir / "plugins" / "voicechat" / "voicechat-server.properties",
        {"port": "24454", "bind_address": "127.0.0.1", "voice_host": "127.0.0.1"},
    )
    bluemap_webserver = server_dir / "plugins" / "BlueMap" / "webserver.conf"
    bluemap_webserver.parent.mkdir(parents=True, exist_ok=True)
    try:
        bluemap_text = bluemap_webserver.read_text(encoding="utf-8", errors="replace")
    except OSError:
        bluemap_text = ""
    if re.search(r"(?m)^\s*ip\s*:", bluemap_text):
        bluemap_text = re.sub(r'(?m)^\s*ip\s*:.*$', 'ip: "127.0.0.1"', bluemap_text)
    else:
        bluemap_text = bluemap_text.rstrip() + '\nip: "127.0.0.1"\n'
    bluemap_webserver.write_text(bluemap_text, encoding="utf-8")

    geyser_config = server_dir / "plugins" / "Geyser-Spigot" / "config.yml"
    if not geyser_config.exists():
        geyser_config.write_text(
            "bedrock:\n  address: 127.0.0.1\n  port: 19132\n"
            "  clone-remote-port: false\n"
            "remote:\n  address: auto\n  port: 25565\n  auth-type: online\n",
            encoding="utf-8",
        )
    _force_yaml_section(
        geyser_config,
        "bedrock",
        {"address": "127.0.0.1", "port": "19132", "clone-remote-port": "false"},
    )

    properties_path = server_dir / "server.properties"
    if not properties_path.exists() and source_properties.is_file():
        shutil.copy2(source_properties, properties_path)
    if not properties_path.exists():
        properties_path.write_text(
            "server-ip=127.0.0.1\nserver-port=25565\nonline-mode=false\n"
            "enforce-secure-profile=false\nlevel-name=world\n",
            encoding="utf-8",
        )

    eula_path = server_dir / "eula.txt"
    if not eula_path.exists():
        eula_path.write_text("# Leia e aceite a EULA antes de iniciar.\neula=false\n", encoding="utf-8")

    properties = properties_path.read_text(encoding="utf-8", errors="replace").splitlines()
    forced_properties = {
        "server-ip": "127.0.0.1",
        "server-port": "25565",
        "online-mode": "false",
        "enforce-secure-profile": "false",
    }
    found = set()
    updated = []
    for line in properties:
        key, separator, _value = line.partition("=")
        if separator and key in forced_properties:
            updated.append(f"{key}={forced_properties[key]}")
            found.add(key)
        else:
            updated.append(line)
    for key, value in forced_properties.items():
        if key not in found:
            updated.append(f"{key}={value}")
    properties_path.write_text("\n".join(updated) + "\n", encoding="utf-8")

    source_properties_text = properties_path.read_text(encoding="utf-8", errors="replace")
    world_match = re.search(r"(?m)^level-name=(.+)$", source_properties_text)
    world_name = world_match.group(1).strip() if world_match else "world"
    source_world = project_root / "staging" / MC_VERSION / "server" / world_name
    target_world = server_dir / world_name
    if (source_world / "level.dat").is_file() and not (target_world / "level.dat").exists():
        shutil.copytree(source_world, target_world, dirs_exist_ok=True)

    return server_dir, eula_path, properties_path


def prepare_local_fabric_server():
    project_root = find_project_root()
    package_root = project_root / "Pacote-Drive" if project_root else None
    packaged_jar = (
        package_root / "Versões" / f"Fabric-{MC_VERSION}" / FABRIC_SERVER_JAR_NAME
        if package_root else None
    )
    bundled_jar = Path(__file__).resolve().parent / "pear_launcher" / FABRIC_SERVER_JAR_NAME
    source_jar = next(
        (candidate for candidate in (packaged_jar, bundled_jar)
         if candidate is not None and candidate.is_file()),
        None,
    )

    server_dir = Path(get_app_data_dir()) / "local-fabric-server" / MC_VERSION
    server_dir.mkdir(parents=True, exist_ok=True)
    jar_target = server_dir / "fabric-server.jar"
    if source_jar:
        digest = hashlib.sha256(source_jar.read_bytes()).hexdigest()
        if digest != FABRIC_SERVER_JAR_SHA256:
            raise RuntimeError("A verificação do launcher oficial do servidor Fabric falhou.")
        if not jar_target.is_file() or hashlib.sha256(jar_target.read_bytes()).hexdigest() != FABRIC_SERVER_JAR_SHA256:
            temporary_jar = jar_target.with_suffix(".jar.tmp")
            shutil.copy2(source_jar, temporary_jar)
            os.replace(temporary_jar, jar_target)
    elif not jar_target.is_file() or hashlib.sha256(jar_target.read_bytes()).hexdigest() != FABRIC_SERVER_JAR_SHA256:
        temporary_jar = jar_target.with_suffix(".jar.part")
        try:
            with requests.get(FABRIC_SERVER_JAR_URL, timeout=(15, 90), stream=True) as response:
                response.raise_for_status()
                hasher = hashlib.sha256()
                with temporary_jar.open("wb") as output:
                    for chunk in response.iter_content(128 * 1024):
                        if chunk:
                            output.write(chunk)
                            hasher.update(chunk)
            if hasher.hexdigest().lower() != FABRIC_SERVER_JAR_SHA256:
                raise RuntimeError("O download do launcher oficial do servidor Fabric não passou no SHA-256.")
            os.replace(temporary_jar, jar_target)
        finally:
            temporary_jar.unlink(missing_ok=True)

    old_server_dir = Path(get_app_data_dir()) / "local-server" / MC_VERSION
    old_server_properties = old_server_dir / "server.properties"
    staged_server_properties = (
        project_root / "staging" / MC_VERSION / "server" / "server.properties"
        if project_root else None
    )
    properties_path = server_dir / "server.properties"
    world_name = None
    packaged_world = None
    world_info = None
    if project_root:
        manifest_candidates = (
            (project_root / "Pacote-Drive" / "manifest.json", project_root / "Pacote-Drive"),
            (project_root / "manifest.json", project_root),
        )
        for manifest_path, package_root in manifest_candidates:
            try:
                package_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            candidate_info = package_manifest.get("world") if isinstance(package_manifest, dict) else None
            relative_path = candidate_info.get("path") if isinstance(candidate_info, dict) else None
            candidate_name = candidate_info.get("world_folder_name") if isinstance(candidate_info, dict) else None
            if (not isinstance(relative_path, str) or not relative_path.strip()
                    or not isinstance(candidate_name, str)
                    or not candidate_name or Path(candidate_name).name != candidate_name):
                continue
            relative_world = Path(relative_path)
            if (relative_world.is_absolute()
                    or any(part in {"", ".", ".."} for part in relative_world.parts)):
                continue
            candidate_world = package_root / relative_world
            world_name = candidate_name
            world_info = candidate_info
            if (candidate_world / "level.dat").is_file():
                packaged_world = candidate_world
            break

    if not world_name:
        for candidate in (properties_path, old_server_properties, staged_server_properties):
            if candidate is None or not candidate.is_file():
                continue
            existing = candidate.read_text(encoding="utf-8", errors="replace")
            match = re.search(r"(?m)^level-name=(.+)$", existing)
            if match and match.group(1).strip():
                world_name = match.group(1).strip()
                break
    if not world_name:
        world_name = "world"
    online_mode = "true" if ADMIN_MODE else "false"
    secure_profile = "true" if ADMIN_MODE else "false"
    if not properties_path.exists():
        properties_path.write_text(
            f"server-ip=127.0.0.1\nserver-port=25565\nonline-mode={online_mode}\n"
            f"enforce-secure-profile={secure_profile}\nwhite-list=false\nenforce-whitelist=false\n"
            f"level-name={world_name}\nview-distance=10\n"
            "simulation-distance=8\n",
            encoding="utf-8",
        )
    properties = properties_path.read_text(encoding="utf-8", errors="replace").splitlines()
    forced = {
        "server-ip": "127.0.0.1",
        "server-port": "25565",
        "online-mode": online_mode,
        "enforce-secure-profile": secure_profile,
        "white-list": "false",
        "enforce-whitelist": "false",
        "level-name": world_name,
        # OasisSpawn protects the circular lobby. Vanilla's square spawn
        # protection would otherwise cover much of the surrounding wilderness.
        "spawn-protection": "0",
    }
    seen = set()
    updated = []
    for line in properties:
        key, separator, _value = line.partition("=")
        if separator and key in forced:
            updated.append(f"{key}={forced[key]}")
            seen.add(key)
        else:
            updated.append(line)
    updated.extend(f"{key}={value}" for key, value in forced.items() if key not in seen)
    properties_path.write_text("\n".join(updated) + "\n", encoding="utf-8")

    target_world = server_dir / world_name
    if target_world.exists() and (target_world / "level.dat").is_file() and world_info:
        marker = target_world / ".pear-world-source.json"
        if not marker.is_file():
            expected_level_hash = str(world_info.get("level_dat_sha256", "")).lower()
            current_level_hash = hashlib.sha256((target_world / "level.dat").read_bytes()).hexdigest().lower()
            if expected_level_hash and current_level_hash == expected_level_hash:
                marker.write_text(json.dumps({
                    "source": "CurseForge",
                    "file_id": 3599046,
                    "base_level_dat_sha256": expected_level_hash,
                }, indent=2) + "\n", encoding="utf-8")
            else:
                backup_dir = server_dir / "world-backups"
                backup_dir.mkdir(parents=True, exist_ok=True)
                backup_target = backup_dir / f"{world_name}-before-GreekCity-{time.strftime('%Y%m%d-%H%M%S')}"
                os.replace(target_world, backup_target)
    if not (target_world / "level.dat").is_file():
        old_server_world = old_server_dir / world_name
        staged_world = project_root / "staging" / MC_VERSION / "server" / world_name if project_root else None
        source_world = next(
            (candidate for candidate in (packaged_world, old_server_world, staged_world)
             if candidate is not None and (candidate / "level.dat").is_file()),
            None,
        )
        if source_world:
            expected_level_hash = str(world_info.get("level_dat_sha256", "")).lower() if world_info else ""
            if expected_level_hash and hashlib.sha256((source_world / "level.dat").read_bytes()).hexdigest().lower() != expected_level_hash:
                raise RuntimeError("O mundo Greek City do pacote não passou na verificação SHA-256.")
            try:
                with socket.create_connection(("127.0.0.1", 25565), timeout=0.25):
                    raise RuntimeError(
                        "A porta local 25565 está ocupada. Feche o servidor Paper antigo antes de copiar o mundo."
                    )
            except (OSError, TimeoutError):
                shutil.copytree(source_world, target_world, dirs_exist_ok=True)
            if expected_level_hash:
                (target_world / ".pear-world-source.json").write_text(json.dumps({
                    "source": "CurseForge",
                    "file_id": 3599046,
                    "base_level_dat_sha256": expected_level_hash,
                }, indent=2) + "\n", encoding="utf-8")
        elif world_info:
            _download_world_from_manifest(world_info, target_world, server_dir)

    if package_root:
        source_config_candidates = (
            package_root / "Server" / "config",
            project_root / "Server" / "config" if project_root else None,
        )
        for source_config in source_config_candidates:
            if source_config and source_config.is_dir():
                _copy_missing_tree(source_config, server_dir / "config")
        source_oasis = package_root / "Server" / "config" / "oasisspawn.json"
        target_oasis = server_dir / "config" / "oasisspawn.json"
        if source_oasis.is_file():
            try:
                managed_oasis = json.loads(source_oasis.read_text(encoding="utf-8"))
                current_oasis = json.loads(target_oasis.read_text(encoding="utf-8"))
                if isinstance(managed_oasis, dict) and isinstance(current_oasis, dict):
                    current_oasis.update(managed_oasis)
                    target_oasis.write_text(
                        json.dumps(current_oasis, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8",
                    )
            except (OSError, json.JSONDecodeError):
                shutil.copy2(source_oasis, target_oasis)
        source_ec = package_root / "Server" / "config" / "EssentialCommands.properties"
        target_ec = server_dir / "config" / "EssentialCommands.properties"
        if source_ec.is_file():
            _sync_managed_properties(source_ec, target_ec)
        source_lobby_pack = package_root / "Server" / "datapacks" / "pear-lobby"
        if source_lobby_pack.is_dir() and (target_world / "level.dat").is_file():
            _sync_managed_tree(source_lobby_pack, target_world / "datapacks" / "pear-lobby")

    eula_path = server_dir / "eula.txt"
    if not eula_path.exists():
        eula_path.write_text("# Leia e aceite a EULA antes de iniciar.\neula=false\n", encoding="utf-8")
    return server_dir, eula_path, properties_path


def _download_world_from_manifest(world_info, target_world, server_dir):
    """Download and safely unpack a map from its official CurseForge file URL."""
    if not isinstance(world_info, dict):
        raise RuntimeError("O manifesto do mundo Pear está inválido.")
    world_name = world_info.get("world_folder_name")
    url = world_info.get("download_url")
    expected_sha512 = str(world_info.get("archive_sha512", "")).lower()
    expected_level_sha256 = str(world_info.get("level_dat_sha256", "")).lower()
    if (not isinstance(world_name, str) or Path(world_name).name != world_name
            or not re.fullmatch(r"https://www\.curseforge\.com/api/v1/mods/\d+/files/\d+/download", str(url))
            or not re.fullmatch(r"[a-f0-9]{128}", expected_sha512)
            or not re.fullmatch(r"[a-f0-9]{64}", expected_level_sha256)):
        raise RuntimeError("A origem ou a verificação do mapa Greek City está inválida.")

    cache_dir = Path(get_app_data_dir()) / "world-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    archive_path = cache_dir / f"{world_name}-{expected_sha512[:16]}.zip"
    if not archive_path.is_file() or _sha512_file(archive_path) != expected_sha512:
        temporary_archive = archive_path.with_suffix(".zip.part")
        try:
            digest = hashlib.sha512()
            with requests.get(url, timeout=(20, 120), stream=True) as response:
                response.raise_for_status()
                with temporary_archive.open("wb") as output:
                    for chunk in response.iter_content(128 * 1024):
                        if chunk:
                            output.write(chunk)
                            digest.update(chunk)
            if digest.hexdigest().lower() != expected_sha512:
                raise RuntimeError("O download do mapa não passou na verificação SHA-512.")
            os.replace(temporary_archive, archive_path)
        finally:
            temporary_archive.unlink(missing_ok=True)

    extraction_root = Path(server_dir) / ".pear-world-import"
    if extraction_root.exists():
        shutil.rmtree(extraction_root)
    extraction_root.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(archive_path) as archive:
            entries = archive.infolist()
            if not entries:
                raise RuntimeError("O arquivo oficial do mapa está vazio.")
            for entry in entries:
                name = entry.filename.replace("\\", "/")
                relative = Path(name)
                mode = (entry.external_attr >> 16) & 0o170000
                if (relative.is_absolute() or ".." in relative.parts
                        or any(part in {"", "."} for part in relative.parts)
                        or (relative.parts and relative.parts[0] != "world")
                        or stat.S_ISLNK(mode)):
                    raise RuntimeError("O arquivo do mapa contém um caminho inseguro.")
            archive.extractall(extraction_root)
        source_world = extraction_root / "world"
        level_dat = source_world / "level.dat"
        if not level_dat.is_file() or hashlib.sha256(level_dat.read_bytes()).hexdigest().lower() != expected_level_sha256:
            raise RuntimeError("O arquivo do mapa não corresponde ao mundo esperado.")
        if Path(target_world).exists() and any(Path(target_world).iterdir()):
            raise RuntimeError(
                f"A pasta {Path(target_world).name} já contém dados, mas não é o mapa Greek City. "
                "Ela foi preservada; mova-a para um backup antes de importar o mapa."
            )
        shutil.copytree(source_world, target_world, dirs_exist_ok=True)
        (Path(target_world) / ".pear-world-source.json").write_text(json.dumps({
            "source": "CurseForge",
            "file_id": 3599046,
            "base_level_dat_sha256": expected_level_sha256,
        }, indent=2) + "\n", encoding="utf-8")
    finally:
        shutil.rmtree(extraction_root, ignore_errors=True)


def _sha512_file(path):
    digest = hashlib.sha512()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(128 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().lower()


def accept_minecraft_eula(parent, eula_path):
    try:
        content = eula_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise RuntimeError(f"Não consegui ler o arquivo da EULA: {exc}") from exc
    if re.search(r"(?m)^\s*eula\s*=\s*true\s*$", content, re.IGNORECASE):
        return True

    message = QMessageBox(parent)
    message.setWindowTitle("EULA do Minecraft")
    message.setIcon(QMessageBox.Information)
    message.setTextFormat(Qt.RichText)
    message.setText(
        "<b>Leia a EULA antes de iniciar o servidor.</b><br><br>"
        "Abra <a href='https://www.minecraft.net/eula'>minecraft.net/eula</a>. "
        "Ao escolher <b>Li e aceito</b>, você confirma que leu e aceita os termos."
    )
    message.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
    message.button(QMessageBox.Yes).setText("Li e aceito")
    message.button(QMessageBox.No).setText("Agora não")
    if message.exec() != QMessageBox.Yes:
        return False

    eula_path.write_text(
        "# Aceite confirmado pelo usuário no Pear Launcher.\neula=true\n",
        encoding="utf-8",
    )
    return True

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
    result = Signal(bool, str, str, str)

    def __init__(self, channel):
        super().__init__()
        self.channel = channel

    def run(self):
        try:
            response = requests.get(
                GITHUB_RELEASES_API,
                headers={"Accept": "application/vnd.github+json", "User-Agent": "PearLauncher"},
                timeout=(5, 10),
            )
            response.raise_for_status()
            release = response.json()
            if release.get("draft") or release.get("prerelease"):
                self.result.emit(False, "", "", "")
                return
            assets = {item.get("name"): item for item in release.get("assets", [])}
            manifest_asset = assets.get("launcher-updates.json")
            if not manifest_asset:
                self.result.emit(False, "", "", "")
                return
            manifest_response = requests.get(manifest_asset["browser_download_url"], timeout=(5, 10))
            manifest_response.raise_for_status()
            manifest = manifest_response.json()
            version = str(manifest.get("version", "")).lstrip("v")
            channel_data = manifest.get("channels", {}).get(self.channel, {})
            asset = assets.get(channel_data.get("asset"))
            digest = str(channel_data.get("sha256", "")).lower()
            try:
                remote_version = tuple(int(part) for part in version.split("."))
                local_version = tuple(int(part) for part in CURRENT_VERSION.split("."))
            except ValueError:
                remote_version = local_version = ()
            if (not asset or not re.fullmatch(r"[a-f0-9]{64}", digest)
                    or not remote_version or remote_version <= local_version):
                self.result.emit(False, "", "", "")
                return
            self.result.emit(True, version, asset["browser_download_url"], digest)
        except Exception as exc:
            logger.info("Verificação de atualização ignorada: %s", exc)
            self.result.emit(False, "", "", "")

class UpdateDownloadWorker(QThread):
    progress = Signal(int)
    finished = Signal()
    error = Signal(str)

    def __init__(self, url, expected_sha256):
        super().__init__()
        self.url = url
        self.expected_sha256 = expected_sha256

    def run(self):
        temporary_path = None
        try:
            executable_dir = Path(sys.executable if getattr(sys, "frozen", False) else sys.argv[0]).resolve().parent
            temporary_path = executable_dir / "PearLauncher_new.exe.part"
            target_path = executable_dir / "PearLauncher_new.exe"
            resp = requests.get(self.url, stream=True, timeout=(10, 60))
            resp.raise_for_status()
            total_size = int(resp.headers.get('content-length', 0))
            block_size = 8192
            downloaded = 0
            digest = hashlib.sha256()

            with temporary_path.open("wb") as f:
                for data in resp.iter_content(block_size):
                    if data:
                        f.write(data)
                        digest.update(data)
                        downloaded += len(data)
                    if total_size > 0:
                        self.progress.emit(int((downloaded / total_size) * 100))
            if not hmac.compare_digest(digest.hexdigest().lower(), self.expected_sha256):
                raise RuntimeError("A verificação SHA-256 falhou. O executável não foi substituído.")
            os.replace(temporary_path, target_path)
            self.target_path = target_path
            self.finished.emit()
        except Exception as e:
            if temporary_path:
                temporary_path.unlink(missing_ok=True)
            self.error.emit(str(e))

class SplashUpdateWindow(QDialog):
    def __init__(self, channel):
        super().__init__()
        self.channel = channel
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
        self.check_worker = UpdateCheckWorker(channel)
        self.check_worker.result.connect(self.on_check_result)
        self.check_worker.start()

    def on_check_result(self, has_update, version, url, expected_sha256):
        if has_update and url:
            self.download_url = url
            self.expected_sha256 = expected_sha256
            self.lbl_status.setText(f"Nova versão {version}. Baixando e verificando automaticamente…")
            self.start_download()
        else:
            self.accept()

    def start_download(self):
        self.btn_update.hide()
        self.btn_skip.hide()
        self.lbl_status.setText("Baixando atualização... Por favor, não feche.")
        self.progress_bar.show()

        self.dl_worker = UpdateDownloadWorker(self.download_url, self.expected_sha256)
        self.dl_worker.progress.connect(self.progress_bar.setValue)
        self.dl_worker.finished.connect(self.apply_update)
        self.dl_worker.error.connect(self.on_download_error)
        self.dl_worker.start()

    def on_download_error(self, err):
        QMessageBox.warning(self, "Erro na Atualização", f"Falha ao baixar:\n{err}")
        self.accept()

    def apply_update(self):
        self.lbl_status.setText("Atualização concluída! Reiniciando...")
        current_exe = Path(sys.executable).resolve()
        new_exe = current_exe.with_name("PearLauncher_new.exe")
        batch_path = current_exe.with_name("pear-launcher-update.bat")

        bat_script = f"""@echo off
setlocal
timeout /t 2 /nobreak > NUL
del /f /q "{current_exe}" >NUL 2>&1
move /y "{new_exe}" "{current_exe}" >NUL
start "" "{current_exe}"
del "%~f0"
"""
        with batch_path.open("w", encoding="utf-8") as f:
            f.write(bat_script)

        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        subprocess.Popen(["cmd.exe", "/c", str(batch_path)], cwd=str(current_exe.parent), creationflags=flags)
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
            if response.status_code == 403 and url == "https://api.minecraftservices.com/authentication/login_with_xbox":
                raise RuntimeError(
                    "A API do Minecraft recusou este AppID (HTTP 403). O Pear precisa da aprovação "
                    "da Mojang para acessar os serviços Java. Se o app já foi aprovado, confirme "
                    "que esta conta Microsoft possui Minecraft: Java Edition."
                )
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
        login_title = QLabel("Modo de teste local" if LOCAL_TEST_MODE else "Bem-vindo de volta")
        login_title.setObjectName("login_heading")
        panel_layout.addWidget(login_title)
        login_copy = QLabel(
            "Use um apelido temporário para abrir e testar o launcher."
            if LOCAL_TEST_MODE else "Entre com uma conta Microsoft que possui Minecraft: Java Edition."
        )
        login_copy.setObjectName("hero_subtitle")
        panel_layout.addWidget(login_copy)
        panel_layout.addSpacing(2)

        self.btn_microsoft = QPushButton("Entrar com Microsoft")
        self.btn_microsoft.setObjectName("btn_primary")
        self.btn_microsoft.setMinimumHeight(48)
        self.btn_microsoft.clicked.connect(self.do_microsoft_login)
        panel_layout.addWidget(self.btn_microsoft)

        self.check_remember = QCheckBox("Lembrar esta conta neste PC")
        panel_layout.addWidget(self.check_remember)

        if LOCAL_TEST_MODE:
            self.btn_microsoft.hide()
            self.check_remember.hide()
            self.local_test_user = QLineEdit()
            self.local_test_user.setPlaceholderText("Apelido (3 a 16 letras, números ou _)")
            self.local_test_user.setText("PearTester")
            self.local_test_user.returnPressed.connect(self.do_local_test_login)
            panel_layout.addWidget(self.local_test_user)

            self.btn_local_test = QPushButton("Entrar no teste local")
            self.btn_local_test.setObjectName("btn_primary")
            self.btn_local_test.setMinimumHeight(48)
            self.btn_local_test.clicked.connect(self.do_local_test_login)
            panel_layout.addWidget(self.btn_local_test)

            self.local_hint = QLabel(
                "Sem login Microsoft. O endereço de jogo fica fixo em 127.0.0.1:25565."
            )
            self.local_hint.setWordWrap(True)
            self.local_hint.setAlignment(Qt.AlignCenter)
            panel_layout.addWidget(self.local_hint)
        elif is_local_staging_mode():
            if re.fullmatch(MICROSOFT_CLIENT_ID_PATTERN, MICROSOFT_CLIENT_ID):
                hint = "Staging local: entre com uma conta Microsoft que possui Minecraft: Java Edition."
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

        changed = False
        for key in ("saved_pass", "ms_token", "saved_user"):
            if key in data:
                data.pop(key, None)
                changed = True
        if data.get("is_microsoft"):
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

    def do_local_test_login(self):
        username = self.local_test_user.text().strip()
        if not re.fullmatch(r"[A-Za-z0-9_]{3,16}", username):
            QMessageBox.warning(
                self,
                "Apelido inválido",
                "Use de 3 a 16 letras, números ou _. ",
            )
            return
        self.logged_user = username
        self.logged_skin = ""
        self.logged_uuid = offline_player_uuid(username)
        self.logged_token = ""
        self.logged_premium = False
        self.emit_success_and_accept()

    def save_credentials(self, is_microsoft=False, remember=True):
        data = {}
        try:
            with open("launcher_settings.json", "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            pass
        data.pop("saved_pass", None)
        data.pop("ms_token", None)
        data.pop("saved_user", None)
        data["is_microsoft"] = bool(is_microsoft and remember)
        if is_microsoft and remember:
            data.update({
                "ms_username": self.logged_user,
                "ms_uuid": self.logged_uuid,
                "ms_skin": self.logged_skin,
            })
        else:
            data.update({"ms_username": "", "ms_uuid": "", "ms_skin": ""})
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


class SkinDropLabel(QLabel):
    skin_dropped = Signal(str)
    def __init__(self):
        super().__init__()
        self.skin_image = QImage()
        self.setAcceptDrops(True)
        self.setMinimumSize(320, 350)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Clique ou arraste uma skin PNG para ver o boneco em 3D")

    def set_skin(self, file_path):
        image = QImage(file_path)
        if image.isNull() or image.width() < 64 or image.height() < 32:
            return False
        self.skin_image = image
        self.update()
        return True

    def _crop(self, rect):
        if self.skin_image.isNull():
            return QImage()
        x, y, width, height = rect
        if x + width > self.skin_image.width() or y + height > self.skin_image.height():
            return QImage()
        return self.skin_image.copy(x, y, width, height)

    def _average_color(self, image):
        if image.isNull():
            return QColor("#64748b")
        red = green = blue = alpha = samples = 0
        for y in range(image.height()):
            for x in range(image.width()):
                color = image.pixelColor(x, y)
                if color.alpha() < 16:
                    continue
                red += color.red()
                green += color.green()
                blue += color.blue()
                alpha += color.alpha()
                samples += 1
        if not samples:
            return QColor("#64748b")
        return QColor(red // samples, green // samples, blue // samples, alpha // samples)

    def _draw_part(self, painter, texture_rect, x, y, width, height, outer_rect=None):
        texture = self._crop(texture_rect)
        if texture.isNull():
            return
        front = QRectF(x, y, width, height)
        depth = min(12.0, max(5.0, width * 0.17))
        rise = depth * 0.48
        base_color = self._average_color(texture)
        top_color = base_color.lighter(128)
        side_color = base_color.darker(145)
        outline = QColor("#111a14")

        painter.setPen(QPen(outline, 1.2))
        painter.setBrush(side_color)
        painter.drawPolygon(QPolygonF([
            front.topRight(),
            front.topRight() + QPointF(depth, -rise),
            front.bottomRight() + QPointF(depth, -rise),
            front.bottomRight(),
        ]))
        painter.setBrush(top_color)
        painter.drawPolygon(QPolygonF([
            front.topLeft(),
            front.topLeft() + QPointF(depth, -rise),
            front.topRight() + QPointF(depth, -rise),
            front.topRight(),
        ]))
        painter.setBrush(QColor("#0b120e"))
        painter.drawRect(front)
        painter.drawImage(front, texture)

        if outer_rect:
            outer = self._crop(outer_rect)
            if not outer.isNull():
                painter.drawImage(front, outer)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(outline, 1.2))
        painter.drawRect(front)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, False)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#0c1510"))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 16, 16)
        painter.setBrush(QColor("#23372a"))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 16, 16)
        painter.setBrush(QColor("#0c1510"))
        painter.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 15, 15)

        scale = min((self.width() - 24) / 320.0, (self.height() - 24) / 360.0)
        if scale <= 0:
            return
        painter.save()
        painter.translate((self.width() - 320 * scale) / 2, (self.height() - 360 * scale) / 2)
        painter.scale(scale, scale)
        painter.setPen(QPen(QColor("#314b39"), 1.5))
        painter.setBrush(QColor("#132019"))
        painter.drawEllipse(QRectF(76, 316, 170, 22))

        if self.skin_image.isNull():
            painter.setPen(QColor("#a5c59a"))
            painter.setFont(QFont("Segoe UI", 12, QFont.DemiBold))
            painter.drawText(QRectF(22, 145, 276, 30), Qt.AlignCenter, "Prévia 3D da sua skin")
            painter.setPen(QColor("#7f9684"))
            painter.setFont(QFont("Segoe UI", 9))
            painter.drawText(QRectF(28, 176, 264, 48), Qt.AlignCenter | Qt.TextWordWrap,
                             "Clique aqui ou arraste um arquivo PNG para carregar a skin.")
            painter.restore()
            return

        # The texture is drawn on the front faces, with shaded top and side faces
        # so the preview reads as a blocky three-dimensional player model.
        modern = self.skin_image.height() >= 64
        left_arm = (36, 52, 4, 12) if modern else (44, 20, 4, 12)
        left_leg = (20, 52, 4, 12) if modern else (4, 20, 4, 12)
        left_arm_outer = (52, 52, 4, 12) if modern else None
        right_arm_outer = (44, 36, 4, 12) if modern else None
        left_leg_outer = (4, 52, 4, 12) if modern else None
        right_leg_outer = (4, 36, 4, 12) if modern else None
        head_outer = (40, 8, 8, 8) if modern else None
        body_outer = (20, 36, 8, 12) if modern else None

        self._draw_part(painter, left_leg, 126, 225, 34, 92, left_leg_outer)
        self._draw_part(painter, (4, 20, 4, 12), 160, 225, 34, 92, right_leg_outer)
        self._draw_part(painter, left_arm, 91, 116, 30, 105, left_arm_outer)
        self._draw_part(painter, (44, 20, 4, 12), 195, 116, 30, 105, right_arm_outer)
        self._draw_part(painter, (20, 20, 8, 12), 119, 112, 77, 114, body_outer)
        self._draw_part(painter, (8, 8, 8, 8), 127, 34, 68, 68, head_outer)
        painter.restore()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls(): e.acceptProposedAction()
    def dropEvent(self, e):
        for url in e.mimeData().urls():
            fp = url.toLocalFile()
            if fp.endswith('.png'):
                self.skin_dropped.emit(fp)
                break
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            fp, _ = QFileDialog.getOpenFileName(self, "Selecionar Skin", "", "Imagens PNG (*.png)")
            if fp: self.skin_dropped.emit(fp)

class MinecraftClientThread(QThread):
    log_signal = Signal(str)
    state_signal = Signal(str)
    def __init__(self, player_name, is_premium, mc_uuid="", mc_token="", ram_gb=4):
        super().__init__()
        self.player_name, self.is_premium, self.mc_uuid, self.mc_token, self.ram_gb = player_name, is_premium, mc_uuid, mc_token, ram_gb
        self.version = MC_VERSION
        self.process = None
        self.online_players = 0
        self.stop_requested = threading.Event()
        client_directory_name = (
            "pear_minecraft_client_modpack" if LOCAL_FABRIC_MODE else "pear_minecraft_client"
        )
        self.mc_dir = (
            os.path.join(get_app_data_dir(), client_directory_name)
            if PLAYER_MODE or LOCAL_FABRIC_MODE else os.path.abspath(f"./{client_directory_name}")
        )

    def run(self):
        self.state_signal.emit("loading")
        if not self.is_premium and not LOCAL_TEST_MODE:
            self.log_signal.emit(
                "É necessária uma conta Microsoft com Minecraft: Java Edition para iniciar o jogo."
            )
            self.state_signal.emit("closed")
            return
        self.log_signal.emit(f"Preparando Cliente Fabric ({self.ram_gb}GB RAM) para: {self.player_name}")
        try:
            java_exe = find_java_25()
            if not java_exe:
                raise RuntimeError("Não encontrei Java 25 para preparar e iniciar Minecraft 26.3.")
            self.inject_client_mods(java_exe)
            apply_pear_mod_keybinds(self.mc_dir)

            fabric_version = self.fabric_version

            options = {
                "username": self.player_name,
                "uuid": self.mc_uuid if self.is_premium and self.mc_uuid else offline_player_uuid(self.player_name),
                "token": self.mc_token if self.is_premium else "",
                "executablePath": str(java_exe),
                "defaultExecutablePath": str(java_exe),
                "jvmArguments": [f"-Xmx{self.ram_gb}G", f"-Xms{self.ram_gb}G"]
            }

            self.log_signal.emit(f"Iniciando o jogo com mods ({fabric_version})...")
            cmd = minecraft_launcher_lib.command.get_minecraft_command(fabric_version, self.mc_dir, options)
            cmd.extend(["--quickPlayMultiplayer", get_game_server_address()])
            if self.stop_requested.is_set():
                self.log_signal.emit("A abertura do Minecraft foi cancelada antes de iniciar.")
                return

            flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            self.process = subprocess.Popen(cmd, cwd=self.mc_dir, creationflags=flags)
            self.state_signal.emit("playing")
            while self.process.poll() is None:
                if self.stop_requested.wait(0.25):
                    self._terminate_process()
                    break
            self.process.wait()
        except Exception as e:
            self.log_signal.emit(f"Erro ao abrir o Minecraft: {e}")
        finally:
            self.state_signal.emit("stopped" if self.stop_requested.is_set() else "closed")

    def stop(self):
        self.stop_requested.set()
        process = self.process
        if process and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

    def _terminate_process(self):
        process = self.process
        if not process or process.poll() is not None:
            return
        try:
            process.terminate()
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        except OSError:
            pass

    def inject_client_mods(self, java_exe=None):
        profile_directory = Path(__file__).resolve().parent / "pear_launcher"
        manifest_path = profile_directory / (
            "profile.json" if LOCAL_FABRIC_MODE else "profile-paper.json"
        )
        manifest_lock_path = profile_directory / (
            "client_mods.lock.json"
            if LOCAL_FABRIC_MODE else "client_mods.paper.lock.json"
        )
        resource_packs_lock_path = (
            profile_directory / "client_resource_packs.lock.json"
            if LOCAL_FABRIC_MODE else None
        )
        profile = ClientProfile(
            manifest_path=manifest_path,
            game_directory=Path(self.mc_dir),
            progress=self.log_signal.emit,
            manifest_lock_path=manifest_lock_path,
            resource_packs_lock_path=resource_packs_lock_path,
        )
        self.fabric_version = profile.install(java=java_exe or find_java_25())


class LocalFabricServerThread(QThread):
    log_signal = Signal(str)
    startup_signal = Signal(bool, str)
    players_signal = Signal(int)

    def __init__(self, server_dir, java_exe, ram_gb=4):
        super().__init__()
        self.server_dir = Path(server_dir)
        self.java_exe = Path(java_exe)
        self.ram_gb = max(2, min(8, int(ram_gb)))
        self.process = None
        self.online_players = 0
        self.stop_requested = threading.Event()
        self._startup_reported = False
        self._stop_sent = False
        self._stdin_lock = threading.Lock()
        self._snapshot_lock = threading.Lock()
        self._snapshot_pending = False
        self._snapshot_working = False
        self._snapshot_thread = None
        self.next_snapshot_at = None

    def stop(self):
        self.stop_requested.set()
        if (not self._snapshot_pending
                and not (self._snapshot_thread and self._snapshot_thread.is_alive())):
            self._send_stop_command()

    def _send_stop_command(self):
        with self._stdin_lock:
            if self._stop_sent or not self.process or self.process.poll() is not None:
                return
            try:
                self.process.stdin.write("stop\n")
                self.process.stdin.flush()
                self._stop_sent = True
                self.log_signal.emit("Salvando o mundo e encerrando o servidor Fabric...")
            except (OSError, AttributeError, BrokenPipeError):
                pass

    def send_command(self, command):
        if (not isinstance(command, str) or not command.strip() or len(command) > 200
                or "\n" in command or "\r" in command):
            raise ValueError("Comando inválido.")
        with self._stdin_lock:
            if not self.process or self.process.poll() is not None:
                raise RuntimeError("O servidor local não está rodando.")
            self.process.stdin.write(command + "\n")
            self.process.stdin.flush()

    def _report_startup(self, ready, message=""):
        if not self._startup_reported:
            self._startup_reported = True
            self.startup_signal.emit(ready, message)

    def _start_world_snapshot(self):
        with self._snapshot_lock:
            if self._snapshot_working:
                return
            self._snapshot_working = True
            self._snapshot_pending = False

        def write_snapshot():
            try:
                properties_path = self.server_dir / "server.properties"
                properties = properties_path.read_text(encoding="utf-8", errors="replace") if properties_path.is_file() else ""
                match = re.search(r"(?m)^level-name=(.+)$", properties)
                world_name = match.group(1).strip() if match else "world"
                world_dir = self.server_dir / world_name
                if Path(world_name).name != world_name or not (world_dir / "level.dat").is_file():
                    raise RuntimeError("Não encontrei level.dat; o save existente foi mantido.")

                snapshots_dir = Path(get_app_data_dir()) / "snapshots" / MC_VERSION
                snapshots_dir.mkdir(parents=True, exist_ok=True)
                stamp = time.strftime("%Y%m%d-%H%M%S")
                target = snapshots_dir / f"pear-{stamp}.zip"
                temporary = target.with_suffix(".zip.part")
                try:
                    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_STORED) as archive:
                        for root, directories, files in os.walk(world_dir):
                            directories.sort()
                            for filename in sorted(files):
                                if filename == "session.lock":
                                    continue
                                source = Path(root) / filename
                                archive.write(source, source.relative_to(self.server_dir).as_posix())
                    if temporary.stat().st_size <= 22:
                        raise RuntimeError("O snapshot ficou vazio; o backup anterior foi preservado.")
                    os.replace(temporary, target)
                finally:
                    temporary.unlink(missing_ok=True)

                backups = sorted(snapshots_dir.glob("pear-*.zip"), key=lambda path: path.stat().st_mtime, reverse=True)
                for obsolete in backups[2:]:
                    obsolete.unlink(missing_ok=True)
                self.log_signal.emit(f"Snapshot local salvo: {target.name} (mantidos os 2 mais recentes).")
            except Exception as exc:
                self.log_signal.emit(f"Snapshot local não criado; o mundo ativo foi preservado: {exc}")
            finally:
                try:
                    self.send_command("save-on")
                except (RuntimeError, ValueError, OSError):
                    pass
                with self._snapshot_lock:
                    self._snapshot_working = False

        self._snapshot_thread = threading.Thread(target=write_snapshot, name="PearLocalWorldSnapshot", daemon=True)
        self._snapshot_thread.start()

    def run(self):
        try:
            FabricServerProfile(progress=self.log_signal.emit).install(self.server_dir)
        except Exception as exc:
            message = f"Não consegui preparar os mods ou o mundo do servidor Fabric: {exc}"
            self.log_signal.emit(message)
            self._report_startup(False, message)
            return
        if self.stop_requested.is_set():
            self._report_startup(False, "A inicialização do servidor Fabric foi cancelada.")
            return

        command = [
            str(self.java_exe), "-Xms1G", f"-Xmx{self.ram_gb}G", "-jar", "fabric-server.jar", "nogui"
        ]
        try:
            self.log_signal.emit("Iniciando o servidor Fabric local; a primeira abertura do mundo pode levar alguns minutos.")
            self.process = subprocess.Popen(
                command,
                cwd=str(self.server_dir),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            self.log_signal.emit(f"Não consegui iniciar o servidor Fabric: {exc}")
            self._report_startup(False, str(exc))
            return

        output_queue = queue.Queue()

        def collect_output():
            try:
                for output_line in self.process.stdout:
                    output_queue.put(output_line)
            finally:
                output_queue.put(None)

        threading.Thread(target=collect_output, name="pear-fabric-output", daemon=True).start()
        started_at = time.monotonic()
        self.next_snapshot_at = started_at + WORLD_BACKUP_INTERVAL_MINUTES * 60
        output_closed = False
        online_players = set()

        while True:
            if self.stop_requested.is_set() and self.process.poll() is None:
                if (not self._snapshot_pending
                        and not (self._snapshot_thread and self._snapshot_thread.is_alive())):
                    self._send_stop_command()

            now = time.monotonic()
            if (not self.stop_requested.is_set() and self.next_snapshot_at is not None
                    and now >= self.next_snapshot_at and not self._snapshot_working):
                try:
                    self.send_command("save-off")
                    self.send_command("save-all flush")
                    self._snapshot_pending = True
                    self._snapshot_due_at = now + 30
                    self.next_snapshot_at = now + WORLD_BACKUP_INTERVAL_MINUTES * 60
                    self.log_signal.emit("Salvamento agendado; preparando snapshot local do mundo.")
                except (RuntimeError, ValueError, OSError) as exc:
                    self.log_signal.emit(f"Não consegui agendar o snapshot local: {exc}")
                    self.next_snapshot_at = now + 60

            try:
                output_line = output_queue.get(timeout=0.25)
                has_output = True
            except queue.Empty:
                output_line = None
                has_output = False

            if has_output:
                if output_line is None:
                    output_closed = True
                else:
                    message = output_line.rstrip()
                    if message:
                        self.log_signal.emit(message)
                    if self._snapshot_pending and "Saved the game" in message:
                        self._start_world_snapshot()
                    joined = re.search(r"\b([A-Za-z0-9_]{3,16}) joined the game\b", message)
                    left = re.search(r"\b([A-Za-z0-9_]{3,16}) left the game\b", message)
                    if joined:
                        online_players.add(joined.group(1).lower())
                        self.online_players = len(online_players)
                        self.players_signal.emit(len(online_players))
                    elif left:
                        online_players.discard(left.group(1).lower())
                        self.online_players = len(online_players)
                        self.players_signal.emit(len(online_players))
                    if not self._startup_reported and "Done (" in message:
                        try:
                            self.send_command("datapack enable file/pear-lobby")
                        except (RuntimeError, ValueError, OSError) as exc:
                            self.log_signal.emit(f"Não consegui ativar as regras da zona segura: {exc}")
                        self._report_startup(True)

            if (not self._startup_reported and not self.stop_requested.is_set()
                    and time.monotonic() - started_at > 300):
                self._report_startup(False, "O servidor Fabric não ficou pronto em 5 minutos. Veja a aba Atividade para detalhes.")
                self.stop_requested.set()

            if self.process.poll() is not None and (output_closed or output_queue.empty()):
                break

            if (self._snapshot_pending and not self._snapshot_working
                    and time.monotonic() >= getattr(self, "_snapshot_due_at", float("inf"))):
                self._start_world_snapshot()

        exit_code = self.process.poll()
        if not self._startup_reported and not self.stop_requested.is_set():
            self._report_startup(
                False,
                f"O servidor Fabric encerrou durante a inicialização (código {exit_code}). Veja a aba Atividade.",
            )

        if self.process.poll() is None:
            if self._snapshot_thread and self._snapshot_thread.is_alive():
                self._snapshot_thread.join(timeout=60)
            self._send_stop_command()
            try:
                self.process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()


class ServerRunnerThread(QThread):
    log_signal = Signal(str)
    status_signal = Signal(bool)
    skin_injection_signal = Signal(str)

    def __init__(self, player_name, skin_url, ram_gb=4, profile_folder="vanilla"):
        super().__init__()
        self.player_name, self.skin_url, self.ram_gb = player_name, skin_url, ram_gb
        self.is_running = True
        self.server_process = self.tunnel_process = self.oracle = None
        self.snapshot_stop_event = threading.Event()
        self.snapshot_lock = threading.Lock()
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

    def create_world_snapshot(self, upload_message="Backup automático enviado para a nuvem."):
        """Create a flushed world snapshot and atomically publish it to the cloud."""
        if not self.server_process or self.server_process.poll() is not None:
            return False

        local_zip = os.path.join(self.profile_dir, "cloud_save.zip")
        temp_zip = local_zip + ".part"
        save_paused = False
        try:
            self.server_process.stdin.write("save-off\n")
            self.server_process.stdin.flush()
            save_paused = True
            self.server_process.stdin.write("save-all flush\n")
            self.server_process.stdin.flush()
            time.sleep(2)

            if not os.path.isfile(os.path.join(self.profile_dir, "world", "level.dat")):
                raise RuntimeError("O servidor ainda não criou um mundo completo.")

            with zipfile.ZipFile(temp_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as zipf:
                for folder in ("world", "world_nether", "world_the_end"):
                    folder_path = os.path.join(self.profile_dir, folder)
                    if not os.path.isdir(folder_path):
                        continue
                    for root, dirs, files in os.walk(folder_path):
                        dirs[:] = [name for name in dirs if name != "session.lock"]
                        for name in files:
                            if name == "session.lock":
                                continue
                            path = os.path.join(root, name)
                            zipf.write(path, os.path.relpath(path, self.profile_dir))

            if not os.path.getsize(temp_zip):
                raise RuntimeError("O snapshot ficou vazio; o backup anterior foi mantido.")
            os.replace(temp_zip, local_zip)

            cloud = OracleManager(self.log_signal)
            try:
                cloud.connect()
                cloud.upload_world(local_zip)
            finally:
                cloud.close()
            self.log_signal.emit(upload_message)
            return True
        except Exception as exc:
            self.log_signal.emit(f"Não foi possível enviar o snapshot; o backup anterior foi preservado: {exc}")
            return False
        finally:
            if save_paused and self.server_process and self.server_process.poll() is None:
                try:
                    self.server_process.stdin.write("save-on\n")
                    self.server_process.stdin.flush()
                except (OSError, BrokenPipeError):
                    pass
            try:
                if os.path.exists(temp_zip):
                    os.remove(temp_zip)
            except OSError:
                pass

    def periodic_world_snapshots(self):
        try:
            interval_minutes = int(os.getenv("PEAR_WORLD_BACKUP_INTERVAL_MINUTES", WORLD_BACKUP_INTERVAL_MINUTES))
        except ValueError:
            interval_minutes = WORLD_BACKUP_INTERVAL_MINUTES
        interval_seconds = max(5, interval_minutes) * 60
        self.log_signal.emit(f"Backup automático ativado: a cada {interval_seconds // 60} minutos.")

        while not self.snapshot_stop_event.wait(interval_seconds):
            if not self.server_process or self.server_process.poll() is not None:
                return
            with self.snapshot_lock:
                if self.snapshot_stop_event.is_set():
                    return
                self.log_signal.emit("Criando ponto de restauração do mundo...")
                self.create_world_snapshot()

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
            self.snapshot_thread = threading.Thread(
                target=self.periodic_world_snapshots,
                name="PearWorldSnapshots",
                daemon=True,
            )
            self.snapshot_thread.start()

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
        self.snapshot_stop_event.set()
        with self.snapshot_lock:
            pass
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
                temp_zip = local_zip + ".part"
                with zipfile.ZipFile(temp_zip, 'w', zipfile.ZIP_DEFLATED, compresslevel=3) as zipf:
                    for folder in ['world', 'world_nether', 'world_the_end']:
                        folder_path = os.path.join(self.profile_dir, folder)
                        if os.path.isdir(folder_path):
                            for root, dirs, files in os.walk(folder_path):
                                dirs[:] = [name for name in dirs if name not in ("session.lock",)]
                                for file in files:
                                    path = os.path.join(root, file)
                                    zipf.write(path, os.path.relpath(path, self.profile_dir))
                os.replace(temp_zip, local_zip)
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
        self.admin_mode = ADMIN_MODE
        self.ram_auto = bool(_LOCAL_SETTINGS.get("ram_auto", True))
        self.launch_state = "idle"
        self._cancel_startup = False
        self.username, self.skin_url, self.is_premium = username, skin_url, is_premium
        self.ghost_mode = ghost_mode and not self.player_mode
        self.allow_hosting = allow_hosting and (not self.player_mode or LOCAL_FABRIC_MODE)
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

        mode_title = "ADM" if self.admin_mode else ("Teste" if LOCAL_TEST_MODE else "Pear")
        main_layout.addWidget(CustomTitleBar(self, f"Pear Launcher v{CURRENT_VERSION} - {mode_title} - {self.username}"))

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(20, 20, 20, 20)

        self.tabs = QTabWidget()
        self.tab_launcher = QWidget()
        self.tab_lore = QWidget()
        self.tab_perfil = QWidget()
        self.tab_addons = QWidget()
        self.tab_config = QWidget()
        self.tab_about = QWidget()

        self.tabs.addTab(self.tab_launcher, "Jogar")
        self.tabs.addTab(self.tab_lore, "Lore")
        self.tabs.addTab(self.tab_addons, "Mods e plugins")
        self.tabs.addTab(self.tab_perfil, "Perfil")
        self.tabs.addTab(self.tab_config, "Configurações")
        self.tabs.addTab(self.tab_about, "Sobre")
        content_layout.addWidget(self.tabs)

        main_layout.addWidget(content)
        self.setCentralWidget(main_widget)

        self.build_launcher_tab()
        self.build_lore_tab()
        self.build_addons_tab()
        self.build_perfil_tab()
        self.build_config_tab()
        self.build_about_tab()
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
        self.detail_timer = QTimer(self)
        self.detail_timer.timeout.connect(self.refresh_activity_detail)
        self.detail_timer.start(15000)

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
        server_running = (
            hasattr(self, "server_thread") and self.server_thread.isRunning()
        ) or (
            hasattr(self, "local_server_thread") and self.local_server_thread.isRunning()
        )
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
        if hasattr(self, "local_server_thread") and self.local_server_thread.isRunning():
            self.local_server_thread.finished.connect(self.finish_quit)
            self.local_server_thread.stop()
            return
        if hasattr(self, "server_thread") and self.server_thread.isRunning():
            self.server_thread.finished.connect(self.finish_quit)
            self.server_thread.stop()
            return
        self.finish_quit()

    def finish_quit(self):
        if hasattr(self, "local_server_thread") and self.local_server_thread.isRunning():
            return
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
            if (hasattr(self, "local_server_thread")
                    and self.local_server_thread.isRunning()
                    and not getattr(self.local_server_thread, "_startup_reported", False)):
                self.update_status("starting_local")
                return
            try:
                host, port = get_game_server_address().rsplit(":", 1)
                started = time.perf_counter()
                with socket.create_connection((host.strip("[]"), int(port)), timeout=0.3):
                    latency_ms = int((time.perf_counter() - started) * 1000)
                    self.last_tcp_latency_ms = latency_ms
                    count = getattr(getattr(self, "local_server_thread", None), "online_players", 0)
                    self.update_status("local", count, self.username)
                    self.activity_detail.setText(
                        f"Salvamento automático do Minecraft ativo • Conexão TCP: {latency_ms} ms"
                    )
            except (OSError, ValueError):
                self.update_status("offline", 0)
            return

        if self.player_mode:
            try:
                host, port = get_game_server_address().rsplit(":", 1)
                started = time.perf_counter()
                with socket.create_connection((host.strip("[]"), int(port)), timeout=0.4):
                    self.update_status("guest", 0)
                    latency_ms = int((time.perf_counter() - started) * 1000)
                    self.last_tcp_latency_ms = latency_ms
                    self.activity_detail.setText(f"Conexão TCP: {latency_ms} ms • Ping real do jogo não disponível aqui")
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
            self.update_status("host" if host_name == self.username else "guest", players, host_name)
        else:
            self.update_status("offline", 0)

    def update_status(self, status_type, players=0, host_name=None):
        if status_type == "setup":
            primary = "<span style='color:#a6d779'>●</span> Configuração pendente"
            secondary = "Configure o servidor para jogar"
            people = ""
        elif status_type == "error":
            primary = "<span style='color:#ef4444'>●</span> Conexão indisponível"
            secondary = "Não consegui confirmar o servidor"
            people = ""
        elif status_type in {"host", "guest", "local"}:
            primary = "<span style='color:#10b981'>●</span> Servidor: Online"
            local_host = status_type == "local" or status_type == "host"
            actual_host = host_name or (self.username if local_host else "Host Pear")
            tint = "#91c85b" if local_host else "#60a5fa"
            role = "Host" if local_host else "Anfitrião"
            secondary = f"<span style='color:{tint}'>●</span> {role}: {actual_host}"
            people = f"⌁  {max(0, int(players))} jogador(es) online"
        elif status_type == "starting_local":
            primary = "<span style='color:#a6d779'>●</span> Iniciando mundo local…"
            secondary = "Preparando Fabric e os mods"
            people = ""
        elif status_type == "stopping":
            primary = "<span style='color:#f59e0b'>●</span> Encerrando…"
            secondary = "Salvando e fechando o Minecraft"
            people = ""
        else:
            primary = "<span style='color:#64748b'>●</span> Servidor: Offline"
            secondary = "Ninguém online"
            people = ""

        self.server_status_indicator.setText(primary)
        self.role_indicator.setText(secondary)
        self.players_indicator.setText(people)
        self.players_indicator.setVisible(bool(people))
        self.server_status_indicator.show()
        self.role_indicator.show()
        if hasattr(self, "activity_detail"):
            if LOCAL_FABRIC_MODE:
                self.refresh_activity_detail()
            else:
                self.activity_detail.setText(
                    f"Snapshots: a cada {WORLD_BACKUP_INTERVAL_MINUTES} min • Ping detalhado: indisponível"
                )

    def refresh_activity_detail(self):
        if not hasattr(self, "activity_detail"):
            return
        if LOCAL_FABRIC_MODE:
            thread = getattr(self, "local_server_thread", None)
            deadline = getattr(thread, "next_snapshot_at", None) if thread else None
            if thread and thread.isRunning() and deadline:
                minutes = max(0, int((deadline - time.monotonic() + 59) // 60))
                count = getattr(thread, "online_players", 0)
                self.activity_detail.setText(
                    f"Próximo snapshot local: ~{minutes} min • últimos 2 saves mantidos • {count} jogador(es) online"
                )
            elif thread and thread.isRunning():
                self.activity_detail.setText("Servidor local iniciando • snapshots automáticos a cada 10 min")
            else:
                self.activity_detail.setText("O Minecraft salva durante o jogo • snapshots locais quando o servidor está ativo")

    def build_launcher_tab(self):
        layout = QVBoxLayout(self.tab_launcher)
        layout.setContentsMargins(26, 24, 26, 24)
        layout.setSpacing(16)

        info_layout = QHBoxLayout()
        welcome = QVBoxLayout()
        info = QLabel(f"Olá, {self.username}")
        info.setObjectName("hero_title")
        if LOCAL_TEST_MODE:
            subtitle_text = "O mundo Fabric com mods será criado na primeira inicialização do servidor."
        elif self.player_mode:
            subtitle_text = "Entre no servidor Pear com sua conta Microsoft."
        else:
            subtitle_text = "Seu mundo está a um clique de distância."
        subtitle = QLabel(subtitle_text)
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

        play_text = "Juntar" if self.player_mode and not self.local_staging_mode else "Jogar"
        self.play_button_text = play_text
        self.btn_jogar = QPushButton(self.play_button_text)
        self.btn_jogar.setObjectName("btn_primary")
        self.btn_jogar.setMinimumHeight(58)
        self.btn_jogar.clicked.connect(self.on_btn_jogar_clicked)
        layout.addWidget(self.btn_jogar)

        self.btn_parar = QPushButton("Parar")
        self.btn_parar.setObjectName("btn_danger")
        self.btn_parar.setMinimumHeight(42)
        self.btn_parar.clicked.connect(self.stop_startup_or_game)
        self.btn_parar.hide()
        layout.addWidget(self.btn_parar)

        self.activity_detail = QLabel("Salvamento: automático do Minecraft • Latência: ainda não medida")
        self.activity_detail.setObjectName("muted_text")
        layout.addWidget(self.activity_detail)

        log_heading = QLabel("Atividade")
        log_heading.setObjectName("section_title")
        layout.addWidget(log_heading)
        self.console = QTextEdit()
        self.console.setReadOnly(True)
        self.console.setPlaceholderText("O progresso e o estado do launcher aparecem aqui.")
        layout.addWidget(self.console)
        self.btn_player_logout = QPushButton("Sair da conta")
        self.btn_player_logout.setObjectName("btn_secondary")
        self.btn_player_logout.clicked.connect(self.do_logout)
        layout.addWidget(self.btn_player_logout)

    def refresh_setup_state(self):
        ready = self.player_mode or self.local_staging_mode or has_server_setup()
        if hasattr(self, "setup_notice"):
            self.setup_notice.setVisible(not ready)
        if hasattr(self, "btn_jogar"):
            if self.launch_state == "idle":
                self.btn_jogar.setEnabled(ready)
            if not ready and self.launch_state == "idle":
                self.btn_jogar.setText("Configure a conexão para jogar")
                self.update_status("setup")
            elif self.launch_state == "idle":
                self.btn_jogar.setText(self.play_button_text)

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

        intro = QLabel("Pacote Pear para Minecraft 26.3 com Fabric. A lista mostra as versões fixadas pelo perfil e os arquivos encontrados neste PC.")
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

        def add_guide_card(title, body):
            card = QFrame()
            card.setObjectName("addon_card")
            card_layout = QVBoxLayout(card)
            heading = QLabel(title)
            heading.setObjectName("addon_title")
            card_layout.addWidget(heading)
            detail = QLabel(body)
            detail.setObjectName("addon_desc")
            detail.setWordWrap(True)
            card_layout.addWidget(detail)
            cards.addWidget(card)

        add_guide_card(
            "Acessórios e elytra",
            "O livro abre o livro de receitas do Minecraft. Os espaços extras de anéis, capa, "
            "cabeça e outros acessórios são do Trinkets Updated e só aceitam o tipo de item "
            "indicado pelo espaço. O Elytra Slot é um espaço único para qualquer elytra; ele "
            "não fornece uma elytra. Encontre uma nos barcos de cidades do End. Heart Containers "
            "é separado: as peças e corações desse painel aumentam a vida máxima.",
        )
        add_guide_card(
            "Teclas e comandos",
            "WASD e Espaço continuam sendo movimento e pulo. O Pear move /back para F8 e a "
            "árvore de skills para F6; F7 abre as marcações do JourneyMap, F9 abre emotes e "
            "Alt esquerdo ativa rastejar. A tela de NPC Maker usa comandos para evitar atalhos "
            "duplicados. No servidor: /lobby volta ao spawn, /wild usa teleporte aleatório, "
            "/sethome grava sua casa e /home tp home volta para ela. O /wild busca áreas "
            "entre 1.000 e 10.000 blocos do spawn.",
        )
        add_guide_card(
            "Vida e stamina",
            "Você começa com os 10 corações normais. No LifeSteal, matar outro jogador rouba "
            "1 coração; morrer para jogador perde 1. Ao chegar ao mínimo de 1 coração, o mod "
            "elimina o jogador do servidor. Isso é o modo LifeSteal, não o Hardcore vanilla. "
            "Heart Containers é outro sistema: peças coletáveis aumentam o máximo de vida. "
            "FFExhaustion é stamina, separada da fome; ela fica zerada no lobby e funciona no "
            "mundo selvagem.",
        )
        add_guide_card(
            "Lobby seguro",
            "A zona segura é um círculo de 240 blocos em volta do beacon. A borda verde é só "
            "visual: você pode atravessar e sair para o mundo selvagem. Dentro dela, PvP e "
            "quebrar/colocar blocos ficam bloqueados, a fome é mantida cheia e todo dano é bloqueado "
            "e a stamina fica zerada. Fora do círculo, o mundo funciona normalmente.",
        )
        add_guide_card(
            "Criar NPCs",
            "Com permissão de administrador, use /npcmaker create guia as townsfolk Guia do Vale "
            "e depois /npcmaker spawn guia. Agache e clique com o botão direito no NPC, ou use "
            "I para editar. O NPC Maker pode usar modelos personalizados; 3D Skin Layers só "
            "renderiza partes da skin do jogador em 3D.",
        )

        data_root = Path(__file__).resolve().parent / "pear_launcher"
        package_root = find_project_root()
        if LOCAL_FABRIC_MODE:
            game_root = Path(get_app_data_dir()) / "pear_minecraft_client_modpack"
            server_root = Path(get_app_data_dir()) / "local-fabric-server" / MC_VERSION
            client_lock = data_root / "client_mods.lock.json"
        else:
            game_root = Path(get_app_data_dir()) / "pear_minecraft_client"
            server_root = Path("perfis") / "vanilla"
            client_lock = data_root / "client_mods.paper.lock.json"
        server_lock = data_root / "server_mods.lock.json"

        def titles_from_lock(path):
            try:
                locked = json.loads(path.read_text(encoding="utf-8"))
                return [
                    f"{item.get('title') or slug} — {MOD_HELP.get(slug, 'Biblioteca ou componente usado pelo pacote.')}"
                    for slug, item in locked.get("mods", {}).items()
                ]
            except (OSError, json.JSONDecodeError, AttributeError):
                return []

        sections = [
            ("Mods do cliente", game_root / "mods", client_lock, "mods"),
            ("Mods do servidor Fabric", server_root / "mods", server_lock, "mods"),
        ]
        for title, directory, lock_path, _kind in sections:
            card = QFrame()
            card.setObjectName("addon_card")
            card_layout = QVBoxLayout(card)
            heading = QLabel(title)
            heading.setObjectName("addon_title")
            card_layout.addWidget(heading)
            try:
                names = sorted(name for name in os.listdir(directory) if name.lower().endswith(".jar"))
            except OSError:
                names = []
            fixed_titles = titles_from_lock(lock_path)
            detail_text = "\n".join(fixed_titles) if fixed_titles else "Perfil não encontrado."
            if names:
                detail_text += f"\n\nEncontrados neste PC: {len(names)} arquivo(s) JAR."
            else:
                detail_text += "\n\nArquivos instalados ao iniciar o jogo pela primeira vez."
            detail = QLabel(detail_text)
            detail.setObjectName("addon_desc")
            detail.setWordWrap(True)
            card_layout.addWidget(detail)
            cards.addWidget(card)

        plugin_dir = Path("perfis") / "vanilla" / "plugins"
        plugin_title = "Plugins Paper"
        if LOCAL_FABRIC_MODE:
            plugin_text = "Este mundo usa Fabric: os recursos do servidor vêm dos mods acima. Plugins Paper não são carregados nesse servidor."
        else:
            try:
                plugin_names = sorted(path.name for path in plugin_dir.glob("*.jar"))
            except OSError:
                plugin_names = []
            plugin_text = "\n".join(plugin_names) if plugin_names else "Nenhum JAR de plugin sincronizado neste perfil."
        plugin_card = QFrame()
        plugin_card.setObjectName("addon_card")
        plugin_layout = QVBoxLayout(plugin_card)
        plugin_heading = QLabel(plugin_title)
        plugin_heading.setObjectName("addon_title")
        plugin_layout.addWidget(plugin_heading)
        plugin_detail = QLabel(plugin_text)
        plugin_detail.setObjectName("addon_desc")
        plugin_detail.setWordWrap(True)
        plugin_layout.addWidget(plugin_detail)
        cards.addWidget(plugin_card)

        cards.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll)

    def build_lore_tab(self):
        layout = QVBoxLayout(self.tab_lore)
        layout.setContentsMargins(30, 28, 30, 28)
        title = QLabel("A lenda do vale")
        title.setObjectName("hero_title")
        layout.addWidget(title)
        story = QLabel(
            "Entre colinas cobertas de oliveiras e estradas de pedra, duas antigas cidades "
            "guardam a passagem para as terras selvagens. O farol do lobby marca o ponto "
            "de encontro: dali partem viajantes, construtores e aventureiros.\n\n"
            "As arenas ficam fora do abrigo da cidade. Quem atravessa seus portões aceita "
            "o desafio; quem prefere explorar pode seguir os caminhos, encontrar vilas e "
            "erguer sua própria casa nas terras abertas.\n\n"
            "Esta é a primeira versão da lore. Os nomes, personagens e capítulos do servidor "
            "podem ser atualizados aqui quando a história oficial estiver definida."
        )
        story.setWordWrap(True)
        story.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        story.setObjectName("hero_subtitle")
        layout.addWidget(story, 1)

    def build_about_tab(self):
        layout = QVBoxLayout(self.tab_about)
        layout.setContentsMargins(30, 28, 30, 28)
        title = QLabel(f"Pear Launcher {CURRENT_VERSION}")
        title.setObjectName("hero_title")
        layout.addWidget(title)
        about = QLabel(
            "O Pear organiza o perfil Fabric, os mods e o acesso ao mundo compartilhado.\n\n"
            f"Minecraft Java {MC_VERSION} • Fabric Loader {FABRIC_LOADER_VERSION} • Java {MIN_SERVER_JAVA}\n\n"
            "Jogar inicia o perfil e conecta ao servidor configurado. No launcher de teste, "
            "o mundo Fabric roda apenas neste computador. O launcher ADM inclui atalhos "
            "locais de console para o administrador do servidor.\n\n"
            "A conexão entre computadores, troca automática de anfitrião e telemetria de "
            "banda ainda não estão ligados nesta versão. O perfil mostra uma prévia 3D da "
            "skin carregada, mas não edita o arquivo da skin. "
            "As atualizações do aplicativo são distribuídas pelas releases do GitHub."
        )
        about.setWordWrap(True)
        about.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        about.setObjectName("hero_subtitle")
        layout.addWidget(about, 1)

    def build_perfil_tab(self):
        layout = QVBoxLayout(self.tab_perfil)
        layout.setContentsMargins(30, 30, 30, 30)
        account = QLabel(
            f"Conta: {self.username} • Minecraft {'Microsoft' if self.is_premium else 'perfil de teste'}"
        )
        account.setObjectName("section_title")
        layout.addWidget(account)
        if self.mc_uuid:
            identity = QLabel(f"UUID: {self.mc_uuid}")
            identity.setObjectName("muted_text")
            layout.addWidget(identity)
        note = QLabel("Prévia 3D do boneco a partir de uma skin PNG (64×32 ou 64×64). O launcher mostra o arquivo; para mudar a skin da conta Microsoft, use as configurações oficiais da conta.")
        note.setObjectName("muted_text")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.skin_drop = SkinDropLabel()
        self.skin_drop.skin_dropped.connect(self.load_skin_preview)
        layout.addWidget(self.skin_drop)
        layout.addSpacing(15)
        self.btn_upload = QPushButton("Salvar Skin na Nuvem")
        self.btn_upload.setObjectName("btn_primary")
        self.btn_upload.setEnabled(False)
        self.btn_upload.clicked.connect(self.upload_skin)
        self.btn_upload.setVisible(not LOCAL_FABRIC_MODE and has_server_setup())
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

        if not LOCAL_FABRIC_MODE and not self.player_mode:
            remote_box = QFrame()
            remote_box.setObjectName("addon_card")
            remote_layout = QVBoxLayout(remote_box)
            remote_layout.addWidget(QLabel("Acesso ao host (configuração avançada)"))
            remote_layout.addWidget(QLabel("Oracle: IP ou domínio"))
            self.config_oracle_host = QLineEdit(ORACLE_IP)
            self.config_oracle_host.setPlaceholderText("IP ou domínio")
            remote_layout.addWidget(self.config_oracle_host)
            remote_layout.addWidget(QLabel("Fingerprint SSH SHA256 do console Oracle"))
            self.config_host_fingerprint = QLineEdit(get_ssh_host_fingerprint())
            self.config_host_fingerprint.setPlaceholderText("SHA256:...")
            remote_layout.addWidget(self.config_host_fingerprint)
            remote_layout.addWidget(QLabel("Chave privada de acesso (permanece neste PC)"))
            key_layout = QHBoxLayout()
            self.config_key = QLineEdit()
            self.config_key.setReadOnly(True)
            self.config_key.setText(get_ssh_key_path() or "")
            self.btn_browse_config = QPushButton("Procurar")
            self.btn_browse_config.setObjectName("btn_secondary")
            self.btn_browse_config.setFixedSize(100, 48)
            self.btn_browse_config.clicked.connect(lambda: self.config_key.setText(QFileDialog.getOpenFileName(self, "Chave SSH", "", "Todos os arquivos (*)")[0] or self.config_key.text()))
            key_layout.addWidget(self.config_key)
            key_layout.addWidget(self.btn_browse_config)
            remote_layout.addLayout(key_layout)
            remote_layout.addWidget(QLabel("Token FRP (guardado no Gerenciador de Credenciais)"))
            self.config_frp_token = QLineEdit()
            self.config_frp_token.setEchoMode(QLineEdit.Password)
            self.config_frp_token.setPlaceholderText("Deixe vazio para manter o token salvo")
            remote_layout.addWidget(self.config_frp_token)
            layout.addWidget(remote_box)

        layout.addWidget(QLabel("Memória máxima por processo (cliente e servidor):"))
        self.config_ram_auto = QCheckBox("Ajustar automaticamente conforme a RAM livre")
        self.config_ram_auto.setChecked(self.ram_auto)
        layout.addWidget(self.config_ram_auto)
        ram_layout = QHBoxLayout()
        self.ram_slider = QSlider(Qt.Horizontal)
        self.ram_slider.setMinimum(2)
        self.ram_slider.setMaximum(8)
        self.ram_slider.setTickPosition(QSlider.TicksBelow)
        self.ram_slider.setTickInterval(2)
        self.ram_slider.setValue(self.ram_gb)

        self.ram_label = QLabel(f"<b>{self.ram_gb} GB</b>")
        self.ram_slider.valueChanged.connect(lambda v: self.ram_label.setText(f"<b>{v} GB</b>"))
        self.ram_slider.setEnabled(not self.ram_auto)
        self.config_ram_auto.toggled.connect(lambda checked: self.ram_slider.setEnabled(not checked))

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

        startup_checked = bool(_LOCAL_SETTINGS.get(f"startup_{UPDATE_CHANNEL}", _LOCAL_SETTINGS.get("startup", False)))
        self.config_startup = ToggleSwitch()
        self.config_startup.setChecked(startup_checked)
        self.startup_registry_name = "PearLauncher-Admin" if self.admin_mode else "PearLauncher-Teste" if LOCAL_TEST_MODE else "PearLauncher"
        row3 = QHBoxLayout(); row3.addWidget(self.config_startup); row3.addWidget(QLabel("Iniciar junto com o Windows")); row3.addStretch()
        layout.addLayout(row3)

        self.admin_console_box = QFrame()
        self.admin_console_box.setObjectName("addon_card")
        admin_layout = QVBoxLayout(self.admin_console_box)
        admin_title = QLabel("Ferramentas ADM — servidor local")
        admin_title.setObjectName("addon_title")
        admin_layout.addWidget(admin_title)
        admin_hint = QLabel("Esses comandos só são enviados ao servidor iniciado por este launcher.")
        admin_hint.setObjectName("muted_text")
        admin_hint.setWordWrap(True)
        admin_layout.addWidget(admin_hint)
        admin_buttons = QHBoxLayout()
        self.btn_admin_op = QPushButton("Dar OP para mim")
        self.btn_admin_op.setObjectName("btn_secondary")
        self.btn_admin_op.clicked.connect(lambda: self.send_admin_command(f"op {self.username}"))
        self.btn_admin_creative = QPushButton("Criativo / voo")
        self.btn_admin_creative.setObjectName("btn_secondary")
        self.btn_admin_creative.clicked.connect(lambda: self.send_admin_command(f"gamemode creative {self.username}"))
        self.btn_admin_survival = QPushButton("Sobrevivência")
        self.btn_admin_survival.setObjectName("btn_secondary")
        self.btn_admin_survival.clicked.connect(lambda: self.send_admin_command(f"gamemode survival {self.username}"))
        admin_buttons.addWidget(self.btn_admin_op)
        admin_buttons.addWidget(self.btn_admin_creative)
        admin_buttons.addWidget(self.btn_admin_survival)
        admin_layout.addLayout(admin_buttons)
        command_row = QHBoxLayout()
        self.admin_command_input = QLineEdit()
        self.admin_command_input.setPlaceholderText("Comando de console, sem /")
        self.admin_command_input.returnPressed.connect(self.execute_admin_command)
        self.btn_admin_command = QPushButton("Executar")
        self.btn_admin_command.clicked.connect(self.execute_admin_command)
        command_row.addWidget(self.admin_command_input, 1)
        command_row.addWidget(self.btn_admin_command)
        admin_layout.addLayout(command_row)
        self.btn_admin_stop_server = QPushButton("Parar servidor local")
        self.btn_admin_stop_server.setObjectName("btn_danger")
        self.btn_admin_stop_server.clicked.connect(self.stop_server)
        admin_layout.addWidget(self.btn_admin_stop_server)
        admin_layout.addWidget(QLabel("Creative permite voar; gamemode não fica ativo fora deste mundo."))
        admin_layout.addWidget(QLabel("Os comandos não concedem OP remotamente nem alteram servidores de terceiros."))
        self.admin_console_box.setVisible(self.admin_mode)
        layout.addWidget(self.admin_console_box)

        self.btn_reset_cloud = QPushButton("Resetar estado da nuvem")
        self.btn_reset_cloud.setObjectName("btn_warning")
        self.btn_reset_cloud.clicked.connect(self.reset_cloud_state)
        self.btn_reset_cloud.setVisible(not LOCAL_FABRIC_MODE and not self.player_mode)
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
        if not self.is_premium and not LOCAL_TEST_MODE:
            QMessageBox.information(
                self,
                "Conta Minecraft necessária",
                "Entre com uma conta Microsoft que possui Minecraft: Java Edition para jogar.",
            )
            return
        if self.player_mode and not self.local_staging_mode:
            try:
                host, port = get_game_server_address().rsplit(":", 1)
                with socket.create_connection((host.strip("[]"), int(port)), timeout=1.0):
                    pass
            except ValueError as exc:
                QMessageBox.warning(self, "Servidor Pear", str(exc))
                return
            except OSError:
                self.update_status("offline", 0)
                QMessageBox.information(self, "Servidor offline", "Ninguém está hospedando o mundo agora.")
                return
            self._cancel_startup = False
            self.set_launch_state("loading")
            self.launch_game()
            return

        if not self.local_staging_mode and not has_server_setup():
            self.refresh_setup_state()
            return
        if self.local_staging_mode:
            if LOCAL_FABRIC_MODE:
                if self.admin_mode and not self.is_premium:
                    QMessageBox.information(
                        self, "Conta Microsoft necessária",
                        "O servidor local ADM usa autenticação Microsoft. Entre com sua conta Microsoft para usar o console e os comandos de administrador.",
                    )
                    return
                if not getattr(self, "local_server_ready", False):
                    self.start_local_test_server()
                    return
                try:
                    host, port = get_game_server_address().rsplit(":", 1)
                    with socket.create_connection((host.strip("[]"), int(port)), timeout=0.5):
                        pass
                except (OSError, ValueError):
                    self.local_server_ready = False
                    self.start_local_test_server()
                    return
                self.update_status("local")
                self._cancel_startup = False
                self.set_launch_state("loading")
                self.launch_game()
                return

            try:
                address = get_game_server_address()
                host, port = address.rsplit(":", 1)
                with socket.create_connection((host.strip("[]"), int(port)), timeout=0.5):
                    pass
            except (OSError, ValueError):
                if LOCAL_FABRIC_MODE:
                    self.start_local_test_server()
                    return
                self.update_status("offline", 0)
                QMessageBox.warning(
                    self,
                    "Staging local indisponível",
                    f"Não encontrei um servidor em {os.getenv('PEAR_SERVER_ADDRESS', '127.0.0.1:25565')}.\n"
                    "Inicie o servidor local antes de entrar.",
                )
                return
            self.update_status("local")
            self._cancel_startup = False
            self.set_launch_state("loading")
            self.launch_game()
            return

        self._cancel_startup = False
        self.set_launch_state("loading")
        self.check_thread = CheckOracleThread()
        self.check_thread.result.connect(self.handle_jogar_oracle_check)
        self.check_thread.start()

    def handle_jogar_oracle_check(self, has_host, host_name, players):
        if self._cancel_startup:
            self.set_launch_state("idle")
            return
        if host_name.startswith("!ERROR:"):
            self.update_status("error")
            self.log(f"Não consegui consultar o host: {host_name[7:]}")
            QMessageBox.warning(self, "Servidor indisponível", "Não consegui confirmar se já existe um host. Não vou iniciar outro servidor agora.")
            self.set_launch_state("idle")
            return
        if has_host:
            self.update_status("host" if host_name == self.username else "guest", players, host_name)
            self.set_launch_state("loading")
            self.launch_game()
        else:
            if self.allow_hosting:
                self.update_status("host", 0)
                self.set_launch_state("loading")
                self.start_server()
            else:
                self.set_launch_state("idle")

    def launch_game(self):
        if self._cancel_startup:
            self.set_launch_state("idle")
            return
        self.mc_thread = MinecraftClientThread(self.username, self.is_premium, self.mc_uuid, self.mc_token, self.effective_ram_gb())
        self.mc_thread.log_signal.connect(self.log)
        self.mc_thread.state_signal.connect(self.on_client_state)
        self.mc_thread.finished.connect(self.on_game_closed)
        self.set_launch_state("loading")
        self.mc_thread.start()

    def set_launch_state(self, state):
        self.launch_state = state
        labels = {
            "idle": self.play_button_text,
            "loading": "Carregando…",
            "connecting": "Conectando…",
            "playing": "Jogando…",
            "stopping": "Parando…",
        }
        self.btn_jogar.setText(labels.get(state, "Carregando…"))
        ready = self.player_mode or self.local_staging_mode or has_server_setup()
        self.btn_jogar.setEnabled(state == "idle" and ready)
        self.btn_parar.setVisible(state != "idle")
        self.btn_parar.setEnabled(state != "stopping")

    def on_client_state(self, state):
        if self._cancel_startup and state != "stopped":
            return
        if state == "loading":
            self.set_launch_state("loading")
        elif state == "playing":
            self.set_launch_state("playing")
        elif state == "stopped":
            self.set_launch_state("stopping")

    def start_local_test_server(self):
        if hasattr(self, "local_server_thread") and self.local_server_thread.isRunning():
            if getattr(self, "local_server_ready", False):
                self.log("O servidor Fabric já está rodando. Reconectando ao mundo local…")
                self.update_status("local")
                self.set_launch_state("loading")
                self.launch_game()
            else:
                self.log("O servidor local ainda está iniciando. Aguarde a mensagem de pronto.")
            return

        try:
            with socket.create_connection(("127.0.0.1", 25565), timeout=0.25):
                QMessageBox.warning(
                    self,
                    "Porta local ocupada",
                    "A porta 25565 já está em uso. Se o mundo Fabric estiver rodando em outra "
                    "janela do Pear, volte à janela que iniciou o servidor. Caso contrário, "
                    "feche o servidor que está usando essa porta e tente novamente.",
                )
                return
        except (OSError, TimeoutError):
            pass

        java_exe = find_java_25()
        if not java_exe:
            QMessageBox.warning(
                self,
                "Java 25 necessário",
                "Não encontrei Java 25 para iniciar o servidor Fabric. Instale o Java 25 ou configure PEAR_JAVA_HOME e tente novamente.",
            )
            return

        try:
            server_dir, eula_path, _properties_path = prepare_local_fabric_server()
        except (OSError, RuntimeError, shutil.Error) as exc:
            QMessageBox.critical(self, "Servidor local", str(exc))
            return

        try:
            eula_accepted = accept_minecraft_eula(self, eula_path)
        except (OSError, RuntimeError) as exc:
            QMessageBox.critical(self, "EULA do Minecraft", str(exc))
            return
        if not eula_accepted:
            self.log("Inicialização cancelada; a EULA não foi aceita.")
            return

        self.update_status("starting_local")
        self._cancel_startup = False
        self.set_launch_state("loading")
        self.log(f"Servidor de teste local: {server_dir}")
        self.log("O servidor Fabric local usa este PC e aceita conexões locais neste teste.")
        self.local_server_thread = LocalFabricServerThread(server_dir, java_exe, self.effective_ram_gb())
        self.local_server_thread.log_signal.connect(self.log)
        self.local_server_thread.startup_signal.connect(self.on_local_server_startup)
        self.local_server_thread.players_signal.connect(self.on_local_players_changed)
        self.local_server_thread.finished.connect(self.on_local_server_thread_finished)
        self.local_server_thread.start()

    def on_local_server_startup(self, ready, error_message):
        if not ready:
            self.local_server_ready = False
            self.update_status("offline", 0)
            if self._cancel_startup:
                self.log("Inicialização local cancelada.")
                self.set_launch_state("idle")
                return
            self.set_launch_state("idle")
            self.log(error_message)
            QMessageBox.warning(self, "Servidor local", error_message)
            return

        self.local_server_ready = True
        if self._cancel_startup:
            self.local_server_thread.stop()
            self.set_launch_state("stopping")
            return
        self.update_status("local", 0, self.username)
        self.log("Servidor Fabric pronto. Abrindo o Minecraft conectado ao mundo local com mods.")
        if self.admin_mode:
            self.log("Launcher ADM: o console local está disponível na aba Configurações.")
        self.set_launch_state("loading")
        self.launch_game()

    def on_local_server_thread_finished(self):
        self.local_server_ready = False
        if self._cancel_startup and self.launch_state == "stopping":
            self.set_launch_state("idle")
            self.update_status("offline", 0)

    def on_local_players_changed(self, count):
        if hasattr(self, "local_server_thread"):
            self.local_server_thread.online_players = count
        self.update_status("local", count, self.username)

    def effective_ram_gb(self):
        if not getattr(self, "config_ram_auto", None) or self.config_ram_auto.isChecked():
            try:
                available_gb = psutil.virtual_memory().available / (1024 ** 3)
                per_process = int(max(2, (available_gb - 2) / 2))
                self.ram_gb = max(2, min(8, per_process))
            except (AttributeError, OSError, ValueError):
                self.ram_gb = max(2, min(4, self.ram_gb))
        else:
            self.ram_gb = self.ram_slider.value()
        self.log(f"RAM máxima por processo: {self.ram_gb} GB.")
        return self.ram_gb

    def stop_startup_or_game(self):
        if self.launch_state in {"idle", "stopping"}:
            return
        self._cancel_startup = True
        self.set_launch_state("stopping")
        self.update_status("stopping")
        client_running = hasattr(self, "mc_thread") and self.mc_thread.isRunning()
        if client_running:
            self.mc_thread.stop()
            return
        local_server_running = (
            hasattr(self, "local_server_thread") and self.local_server_thread.isRunning()
        )
        if local_server_running and not getattr(self, "local_server_ready", False):
            self.local_server_thread.stop()
            return
        cloud_check_running = hasattr(self, "check_thread") and self.check_thread.isRunning()
        if cloud_check_running:
            QTimer.singleShot(250, self.finish_cancelled_start)
            return
        if hasattr(self, "server_thread") and self.server_thread.isRunning():
            self.stop_server()
            QTimer.singleShot(250, self.finish_cancelled_start)
            return
        self.set_launch_state("idle")

    def finish_cancelled_start(self):
        if hasattr(self, "check_thread") and self.check_thread.isRunning():
            QTimer.singleShot(250, self.finish_cancelled_start)
            return
        if hasattr(self, "server_thread") and self.server_thread.isRunning():
            QTimer.singleShot(250, self.finish_cancelled_start)
            return
        if not (hasattr(self, "mc_thread") and self.mc_thread.isRunning()):
            self.set_launch_state("idle")

    def on_game_closed(self):
        local_host_running = (
            hasattr(self, "local_server_thread") and self.local_server_thread.isRunning()
        )
        managed_host_running = (
            hasattr(self, "server_thread") and self.server_thread.isRunning()
        )
        if local_host_running or managed_host_running:
            self._cancel_startup = True
            self.set_launch_state("stopping")
            self.update_status("stopping")
            self.log("Minecraft foi fechado. Salvando o mundo e encerrando o servidor hospedado neste PC.")
            self.stop_server()
            return

        self.set_launch_state("idle")
        self._cancel_startup = False
        if self.local_staging_mode:
            try:
                host, port = get_game_server_address().rsplit(":", 1)
                with socket.create_connection((host.strip("[]"), int(port)), timeout=0.3):
                    self.update_status("local", getattr(self.local_server_thread, "online_players", 0), self.username)
            except (OSError, ValueError):
                self.update_status("offline")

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
            if self._cancel_startup:
                self.stop_server()
                self.set_launch_state("stopping")
                QTimer.singleShot(250, self.finish_cancelled_start)
                return
            self.set_launch_state("loading")
            self.launch_game()
        else:
            self.update_status("offline", 0)
            self.set_launch_state("idle")

    def stop_server(self):
        if hasattr(self, 'smart_monitor') and self.smart_monitor: self.smart_monitor.stop()
        if hasattr(self, "local_server_thread") and self.local_server_thread.isRunning():
            self.local_server_thread.stop()
        if hasattr(self, 'server_thread') and self.server_thread.isRunning(): self.server_thread.stop()

    def save_configs(self):
        settings = {}
        try:
            settings = _read_launcher_settings()
        except (OSError, json.JSONDecodeError):
            settings = {}
        settings["ghost_mode"] = self.config_ghost.isChecked()
        settings[f"startup_{UPDATE_CHANNEL}"] = self.config_startup.isChecked()
        settings["startup"] = self.config_startup.isChecked()
        settings["allow_hosting"] = self.config_allow_host.isChecked()
        settings["ram_auto"] = self.config_ram_auto.isChecked()
        settings["ram_gb"] = self.ram_slider.value()

        remote_configured = all(hasattr(self, name) for name in (
            "config_oracle_host", "config_host_fingerprint", "config_key"
        ))
        if remote_configured:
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
            settings.update({
                "ssh_key_path": ssh_key_path,
                "oracle_host": oracle_host,
                "ssh_host_fingerprint": fingerprint,
            })
            global ORACLE_IP
            ORACLE_IP = oracle_host
        global _LOCAL_SETTINGS
        _LOCAL_SETTINGS = settings
        token = self.config_frp_token.text().strip() if hasattr(self, "config_frp_token") else ""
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
            subprocess.run(['reg', 'add', 'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run', '/v', self.startup_registry_name, '/t', 'REG_SZ', '/d', f'"{os.path.abspath(sys.argv[0])}" --startup', '/f'], creationflags=subprocess.CREATE_NO_WINDOW)
        elif not self.config_startup.isChecked() and sys.platform == "win32":
            subprocess.run(['reg', 'delete', 'HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run', '/v', self.startup_registry_name, '/f'], creationflags=subprocess.CREATE_NO_WINDOW)


        self.ghost_mode = self.config_ghost.isChecked()
        self.allow_hosting = self.config_allow_host.isChecked() and (not self.player_mode or LOCAL_FABRIC_MODE)
        self.ram_auto = self.config_ram_auto.isChecked()
        self.ram_gb = self.ram_slider.value()
        self.refresh_setup_state()
        if not self.allow_hosting and hasattr(self, 'server_thread') and self.server_thread.isRunning():
            self.stop_server()
            self.update_status("offline", 0)

    def send_admin_command(self, command):
        if not self.admin_mode:
            return
        thread = getattr(self, "local_server_thread", None)
        if not thread or not thread.isRunning() or not getattr(self, "local_server_ready", False):
            QMessageBox.information(self, "Servidor local", "Inicie o mundo pelo launcher ADM antes de usar os comandos.")
            return
        try:
            thread.send_command(command)
            self.log(f"> {command}")
        except (RuntimeError, ValueError, OSError) as exc:
            QMessageBox.warning(self, "Console ADM", str(exc))

    def execute_admin_command(self):
        if not self.admin_mode:
            return
        command = self.admin_command_input.text().strip().lstrip("/")
        if not command or len(command) > 200 or "\n" in command or "\r" in command:
            QMessageBox.warning(self, "Console ADM", "O comando precisa ter de 1 a 200 caracteres em uma linha.")
            return
        self.send_admin_command(command)
        self.admin_command_input.clear()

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
        if not self.skin_drop.set_skin(file_path):
            QMessageBox.warning(
                self,
                "Skin inválida",
                "Escolha um arquivo PNG de skin com pelo menos 64 × 32 pixels.",
            )
            return
        self.current_skin_path = file_path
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

    # The local Fabric release has its own profile and must not be offered
    # downloads from the unrelated production launcher update channel.
    if UPDATE_CHANNEL in {"test", "admin"}:
        update_splash = SplashUpdateWindow(UPDATE_CHANNEL)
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
