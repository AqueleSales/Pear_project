"""Prepare a local, pinned Minecraft 26.3 Paper/Fabric staging bundle.

This script downloads artifacts and verifies their published SHA-256/SHA-512
checksums. It does not start Paper, accept the Minecraft EULA, or contact OCI.
Run with --refresh only when intentionally selecting newer compatible builds.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

import requests


ROOT = Path(__file__).resolve().parents[1]
GAME_VERSION = "26.3"
FABRIC_LOADER_VERSION = "0.20.1"
STAGING_WORLD = "world_retry"
STAGING = ROOT / "staging" / GAME_VERSION
LOCK_PATH = STAGING / "manifest.lock.json"
USER_AGENT = "PearLauncher/7.0 (+https://github.com/AqueleSales/Pear_project)"
HEADERS = {"User-Agent": USER_AGENT, "Accept": "application/json"}
HTTP = requests.Session()
HTTP.headers.update(HEADERS)
MODRINTH_API = "https://api.modrinth.com/v2"

CLIENT_MODS = (
    ("fabric-api", ("release",)),
    ("iris", ("release",)),
    ("sodium", ("release",)),
    ("lithium", ("release",)),
    ("litematica", ("release",)),
    ("malilib", ("release",)),
    ("appleskin", ("release",)),
    ("simple-voice-chat", ("beta", "release")),
)

SERVER_PLUGINS = (
    ("geyser", ("beta", "release")),
    ("bluemap", ("release",)),
    ("chunky", ("release",)),
    ("gsit", ("release",)),
    ("tab-was-taken", ("release",)),
    ("imageframe", ("release",)),
    ("skinsrestorer", ("release",)),
    ("viaversion", ("release",)),
    ("simple-voice-chat", ("beta", "release")),
)


def get_json(url: str, params: dict[str, str] | None = None) -> dict[str, Any] | list[Any]:
    last_error: Exception | None = None
    for attempt in range(5):
        try:
            response = HTTP.get(url, params=params, timeout=(15, 45))
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            if attempt < 4:
                time.sleep(min(2 ** (attempt + 1), 30))
    raise RuntimeError(f"Falha ao consultar {url}: {last_error}")


def resolve_modrinth(slug: str, loader: str, channels: tuple[str, ...]) -> dict[str, Any]:
    versions = get_json(
        f"{MODRINTH_API}/project/{slug}/version",
        params={"game_versions": json.dumps([GAME_VERSION]),
                "loaders": json.dumps([loader])},
    )
    if not isinstance(versions, list):
        raise RuntimeError(f"Resposta inválida do Modrinth para {slug}.")

    for channel in channels:
        for version in versions:
            if version.get("version_type") != channel:
                continue
            if GAME_VERSION not in version.get("game_versions", []):
                continue
            if loader not in version.get("loaders", []):
                continue
            files = sorted(version.get("files", []),
                           key=lambda item: not item.get("primary", False))
            for file in files:
                filename = file.get("filename", "")
                digest = file.get("hashes", {}).get("sha512", "").lower()
                url = file.get("url", "")
                if (filename.lower().endswith(".jar")
                        and re.fullmatch(r"[a-f0-9]{128}", digest)
                        and url.startswith("https://")):
                    return {
                        "project_id": slug,
                        "version_id": version["id"],
                        "version": version["version_number"],
                        "channel": channel,
                        "filename": filename,
                        "url": url,
                        "hash_algorithm": "sha512",
                        "hash": digest,
                    }
    raise RuntimeError(
        f"Não achei JAR compatível de {slug} para Minecraft {GAME_VERSION} ({loader}; "
        f"canais: {', '.join(channels)})."
    )


def resolve_paper() -> dict[str, Any]:
    data = get_json(f"https://fill.papermc.io/v3/projects/paper/versions/{GAME_VERSION}/builds/latest")
    if not isinstance(data, dict) or data.get("channel") != "STABLE":
        raise RuntimeError("A versão retornada do Paper não é um build estável.")
    artifact = data.get("downloads", {}).get("server:default", {})
    digest = artifact.get("checksums", {}).get("sha256", "").lower()
    url = artifact.get("url", "")
    if not re.fullmatch(r"[a-f0-9]{64}", digest) or not url.startswith("https://"):
        raise RuntimeError("A API do Paper não retornou um JAR e SHA-256 válidos.")
    return {
        "version": GAME_VERSION,
        "build": data["id"],
        "channel": data["channel"],
        "filename": artifact["name"],
        "url": url,
        "hash_algorithm": "sha256",
        "hash": digest,
    }


def resolve_fabric_loader() -> dict[str, Any]:
    data = get_json(f"https://meta.fabricmc.net/v2/versions/loader/{GAME_VERSION}")
    if not isinstance(data, list):
        raise RuntimeError("A API do Fabric não retornou a lista de loaders.")
    for entry in data:
        loader = entry.get("loader", {})
        if loader.get("version") == FABRIC_LOADER_VERSION and loader.get("stable") is True:
            return {"version": FABRIC_LOADER_VERSION, "stable": True}
    raise RuntimeError(
        f"Fabric Loader {FABRIC_LOADER_VERSION} não está marcado como estável para {GAME_VERSION}."
    )


def download_artifact(item: dict[str, Any], target: Path) -> None:
    expected = item["hash"].lower()
    algorithm = item["hash_algorithm"]
    if target.is_file():
        current = hashlib.new(algorithm, target.read_bytes()).hexdigest().lower()
        if current == expected:
            return

    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.new(algorithm)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
                prefix=f".{target.stem}-", suffix=".part",
                dir=target.parent, delete=False) as output:
            temporary = Path(output.name)

        curl = shutil.which("curl.exe") or shutil.which("curl")
        if curl:
            result = subprocess.run(
                [curl, "--fail", "--location", "--silent", "--show-error",
                 "--retry", "5", "--retry-all-errors", "--retry-delay", "2",
                 "--continue-at", "-", "--connect-timeout", "20", "--max-time", "900",
                 "--header", f"User-Agent: {USER_AGENT}", "--output", str(temporary),
                 item["url"]],
                capture_output=True, text=True, timeout=930,
            )
            if result.returncode:
                raise RuntimeError(
                    f"curl falhou ao baixar {target.name}: {result.stderr.strip()}"
                )
            with temporary.open("rb") as downloaded:
                for chunk in iter(lambda: downloaded.read(1024 * 256), b""):
                    digest.update(chunk)
        else:
            with HTTP.get(item["url"], timeout=(15, 90), stream=True) as response:
                response.raise_for_status()
                with temporary.open("wb") as output:
                    for chunk in response.iter_content(1024 * 256):
                        if chunk:
                            digest.update(chunk)
                            output.write(chunk)
        if digest.hexdigest().lower() != expected:
            raise RuntimeError(f"Hash {algorithm} não confere para {target.name}.")
        if temporary.stat().st_size < 1024:
            raise RuntimeError(f"O download de {target.name} é pequeno demais para ser um JAR.")
        with zipfile.ZipFile(temporary) as archive:
            bad_file = archive.testzip()
            if bad_file:
                raise RuntimeError(f"JAR corrompido: {target.name} ({bad_file}).")
        temporary.replace(target)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


def voice_chat_core(version: str) -> str | None:
    match = re.search(r"\d+\.\d+\.\d+", version)
    return match.group(0) if match else None


def write_if_missing(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(content, encoding="utf-8")


def write_staging_files(lock: dict[str, Any]) -> None:
    server = STAGING / "server"
    (STAGING / "client" / "mods").mkdir(parents=True, exist_ok=True)
    (server / "plugins").mkdir(parents=True, exist_ok=True)

    download_artifact(lock["paper"], server / "paper.jar")
    for item in lock["client_mods"]:
        download_artifact(item, STAGING / "client" / "mods" / f"pear-{item['project_id']}.jar")
    for item in lock["server_plugins"]:
        if item["project_id"] == "simple-voice-chat":
            target = server / "plugins" / "VoiceChat-Plugin.jar"
        else:
            names = {
                "geyser": "Geyser-Spigot.jar",
                "bluemap": "BlueMap.jar",
                "chunky": "Chunky.jar",
                "gsit": "GSit.jar",
                "tab-was-taken": "TAB.jar",
                "imageframe": "ImageFrame.jar",
                "skinsrestorer": "SkinsRestorer.jar",
                "viaversion": "ViaVersion.jar",
            }
            target = server / "plugins" / names[item["project_id"]]
        download_artifact(item, target)

    write_if_missing(
        server / "eula.txt",
        "# Leia e aceite a EULA manualmente antes de iniciar o servidor.\neula=false\n",
    )
    properties = {
        "motd": "Pear Staging - Minecraft 26.3",
        "server-ip": "127.0.0.1",
        "server-port": "25565",
        "online-mode": "true",
        "enforce-secure-profile": "true",
        "enable-query": "false",
        "enable-rcon": "false",
        "white-list": "false",
        "max-players": "8",
        "view-distance": "8",
        "simulation-distance": "6",
        "level-name": STAGING_WORLD,
    }
    write_if_missing(
        server / "server.properties",
        "# Staging local; limitado a conexoes desta maquina.\n"
        + "".join(f"{key}={value}\n" for key, value in properties.items()),
    )
    anti_xray = """# Paper Anti-Xray, engine-mode 2, based on the PaperMC guide.
anticheat:
  anti-xray:
    enabled: true
    engine-mode: 2
    hidden-blocks:
      - copper_ore
      - deepslate_copper_ore
      - raw_copper_block
      - diamond_ore
      - deepslate_diamond_ore
      - emerald_ore
      - deepslate_emerald_ore
      - gold_ore
      - deepslate_gold_ore
      - iron_ore
      - deepslate_iron_ore
      - raw_iron_block
      - lapis_ore
      - deepslate_lapis_ore
      - redstone_ore
      - deepslate_redstone_ore
    lava-obscures: false
    max-block-height: 64
    replacement-blocks:
      - chest
      - amethyst_block
      - andesite
      - budding_amethyst
      - calcite
      - coal_ore
      - deepslate_coal_ore
      - deepslate
      - diorite
      - dirt
      - emerald_ore
      - deepslate_emerald_ore
      - granite
      - gravel
      - oak_planks
      - smooth_basalt
      - stone
      - tuff
    update-radius: 2
    use-permission: false
"""
    config_dir = server / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    write_if_missing(config_dir / "paper-world-defaults.yml", anti_xray)

    voicechat = server / "plugins" / "voicechat"
    write_if_missing(
        voicechat / "voicechat-server.properties",
        "# Voice chat address for this local-only staging server.\n"
        "port=24454\nbind_address=127.0.0.1\nvoice_host=127.0.0.1\n",
    )
    bluemap_config = server / "plugins" / "BlueMap" / "webserver.conf"
    write_if_missing(
        bluemap_config,
        '# Staging local: keep BlueMap available only on this PC.\nip: "127.0.0.1"\n',
    )
    geyser_config = server / "plugins" / "Geyser-Spigot" / "config.yml"
    geyser_config.parent.mkdir(parents=True, exist_ok=True)
    write_if_missing(
        geyser_config,
        "bedrock:\n"
        "  address: 127.0.0.1\n"
        "  port: 19132\n"
        "  clone-remote-port: false\n"
        "remote:\n"
        "  address: auto\n"
        "  port: 25565\n"
        "  auth-type: online\n",
    )
    nether_config = (
        server / STAGING_WORLD / "dimensions" / "minecraft" / "the_nether" / "paper-world.yml"
    )
    write_if_missing(
        nether_config,
        "anticheat:\n"
        "  anti-xray:\n"
        "    enabled: true\n"
        "    engine-mode: 2\n"
        "    hidden-blocks:\n"
        "      - bone_block\n"
        "      - glowstone\n"
        "      - magma_block\n"
        "      - nether_bricks\n"
        "      - ancient_debris\n"
        "      - nether_gold_ore\n"
        "      - nether_quartz_ore\n"
        "      - polished_blackstone_bricks\n"
        "    lava-obscures: false\n"
        "    max-block-height: 128\n"
        "    replacement-blocks:\n"
        "      - basalt\n"
        "      - blackstone\n"
        "      - gravel\n"
        "      - netherrack\n"
        "      - soul_sand\n"
        "      - soul_soil\n"
        "    update-radius: 2\n"
        "    use-permission: false\n",
    )
    end_config = (
        server / STAGING_WORLD / "dimensions" / "minecraft" / "the_end" / "paper-world.yml"
    )
    write_if_missing(
        end_config,
        "anticheat:\n"
        "  anti-xray:\n"
        "    enabled: false\n",
    )
    start_script = """@echo off
setlocal
cd /d "%~dp0"
title Pear staging - Minecraft 26.3 / Paper

set "JAVA_EXE="
if defined PEAR_JAVA_HOME if exist "%PEAR_JAVA_HOME%\\bin\\java.exe" set "JAVA_EXE=%PEAR_JAVA_HOME%\\bin\\java.exe"

if not defined JAVA_EXE (
    for /d %%R in ("%LOCALAPPDATA%\\PearLauncher\\runtimes\\temurin-25*") do (
        for /d %%V in ("%%~fR\\*") do if exist "%%~fV\\bin\\java.exe" set "JAVA_EXE=%%~fV\\bin\\java.exe"
    )
)

if not defined JAVA_EXE set "JAVA_EXE=java"

"%JAVA_EXE%" -version 2>&1 | findstr /C:"25." >nul
if errorlevel 1 (
    echo Java 25 was not found. Install Java 25 or set PEAR_JAVA_HOME to its JDK/JRE folder.
    echo Example: set PEAR_JAVA_HOME=C:\\path\\to\\jdk-25
    goto :finish
)

if not exist "paper.jar" (
    echo paper.jar is missing. Run: python scripts/prepare_staging.py
    goto :finish
)

findstr /I /R /C:"^eula=true$" "eula.txt" >nul 2>nul
if errorlevel 1 (
    echo Read the Minecraft EULA and set eula=true in eula.txt only if you accept it.
    goto :finish
)

echo Starting Pear staging server - Minecraft 26.3 / Paper
"%JAVA_EXE%" -Xms1G -Xmx3G -jar paper.jar nogui

:finish
pause
endlocal
"""
    (server / "start-staging.bat").write_text(start_script, encoding="ascii", newline="\n")


def build_lock() -> dict[str, Any]:
    client = [resolve_modrinth(slug, "fabric", channels) for slug, channels in CLIENT_MODS]
    plugins = [resolve_modrinth(slug, "paper", channels) for slug, channels in SERVER_PLUGINS]
    client_voice = next(item for item in client if item["project_id"] == "simple-voice-chat")
    server_voice = next(item for item in plugins if item["project_id"] == "simple-voice-chat")
    if voice_chat_core(client_voice["version"]) != voice_chat_core(server_voice["version"]):
        raise RuntimeError(
            "As versões Fabric e Paper do Simple Voice Chat não correspondem: "
            f"{client_voice['version']} versus {server_voice['version']}."
        )

    return {
        "schema_version": 1,
        "minecraft_version": GAME_VERSION,
        "java_major": 25,
        "fabric_loader": resolve_fabric_loader(),
        "paper": resolve_paper(),
        "client_mods": client,
        "server_plugins": plugins,
        "excluded": {
            "lifesteal": "Removido desta configuracao; as regras SMP ainda estao em decisao.",
            "veinminer": "Removido: VeinMiner minera veios; Paper Anti-Xray e a protecao correta.",
            "grimac": "Adiado: os builds que declaram Minecraft 26.3 estao em Alpha.",
            "essentialsx": "Adiado: a release estavel atual so declara suporte ate Minecraft 26.1.2.",
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh", action="store_true",
                        help="Resolve builds compatíveis mais novos e substitui o lock do staging.")
    args = parser.parse_args()
    STAGING.mkdir(parents=True, exist_ok=True)
    if LOCK_PATH.exists() and not args.refresh:
        lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
        if lock.get("minecraft_version") != GAME_VERSION:
            raise RuntimeError("O lock existente não é do Minecraft 26.3.")
    else:
        lock = build_lock()
        LOCK_PATH.write_text(json.dumps(lock, indent=2, ensure_ascii=False) + "\n",
                             encoding="utf-8")

    write_staging_files(lock)
    print(f"Staging {GAME_VERSION} preparado em: {STAGING}")
    print(f"Paper: {lock['paper']['version']} build {lock['paper']['build']}")
    for item in lock["client_mods"]:
        print(f"Cliente: {item['project_id']} {item['version']} [{item['channel']}]")
    for item in lock["server_plugins"]:
        print(f"Servidor: {item['project_id']} {item['version']} [{item['channel']}]")
    print("LifeSteal removido; Anti-Xray nativo do Paper configurado.")
    print("O servidor não foi iniciado e a EULA continua como eula=false.")


if __name__ == "__main__":
    main()
