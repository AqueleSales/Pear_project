"""Install and launch the fixed Pear Minecraft profile.

The module owns only files listed in the Pear manifest. Player-added mods are
left untouched. Minecraft assets and libraries are installed by the launcher
library; mod JARs are resolved from Modrinth and verified before replacement.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Mapping

import minecraft_launcher_lib
import requests


MODRINTH_API = "https://api.modrinth.com/v2"
USER_AGENT = "PearLauncher/7.0 (+https://github.com/AqueleSales/Pear_project)"
Progress = Callable[[str], None]


def default_game_directory() -> Path:
    """Return a stable per-user path instead of depending on the working dir."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    elif os.name == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    return base / "PearLauncher" / "game"


class ClientProfile:
    def __init__(self, manifest_path: Path | None = None,
                 game_directory: Path | None = None,
                 progress: Progress | None = None) -> None:
        self.manifest_path = manifest_path or Path(__file__).with_name("profile.json")
        self.game_directory = game_directory or default_game_directory()
        self.progress = progress or (lambda _message: None)
        self.manifest = self._read_manifest()
        self.mods_directory = self.game_directory / "mods"
        self.managed_path = self.game_directory / ".pear-managed-mods.json"
        self.lock_path = self.game_directory / ".pear-profile-lock.json"

    def _read_manifest(self) -> dict:
        try:
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Não consegui ler o perfil Pear: {exc}") from exc
        if (data.get("schema_version") != 1 or data.get("loader") != "fabric"
                or not re.fullmatch(r"\d+\.\d+(?:\.\d+)?", str(data.get("minecraft_version", "")))):
            raise RuntimeError("O manifesto Pear tem campos inválidos.")
        if not re.fullmatch(r"\d+\.\d+\.\d+", str(data.get("fabric_loader_version", ""))):
            raise RuntimeError("O manifesto Pear não fixa uma versão válida do Fabric Loader.")
        for mod in data.get("client_mods", []):
            if not re.fullmatch(r"[a-z0-9-]+", str(mod.get("project_id", ""))):
                raise RuntimeError("O manifesto contém um ID de mod inválido.")
            if mod.get("version_id") and not re.fullmatch(r"[A-Za-z0-9]{8}", mod["version_id"]):
                raise RuntimeError("O manifesto contém um ID de versão Modrinth inválido.")
        return data

    def install(self) -> str:
        """Prepare the pinned game, Fabric and mandatory mods before Play."""
        self.game_directory.mkdir(parents=True, exist_ok=True)
        version = self.manifest["minecraft_version"]
        self.progress(f"Preparando Minecraft {version}…")
        minecraft_launcher_lib.install.install_minecraft_version(
            version, str(self.game_directory)
        )
        self.progress("Instalando Fabric…")
        fabric = minecraft_launcher_lib.mod_loader.get_mod_loader("fabric")
        fabric_profile = fabric.install(
            version,
            str(self.game_directory),
            loader_version=self.manifest["fabric_loader_version"],
        )
        self._install_mods()
        return fabric_profile

    def _resolve_mod(self, project_id: str, allow_beta: bool = False,
                     version_id: str | None = None) -> tuple[str, str, str]:
        project_response = requests.get(
            f"{MODRINTH_API}/project/{project_id}",
            headers={"User-Agent": USER_AGENT}, timeout=(10, 30),
        )
        project_response.raise_for_status()
        canonical_project_id = project_response.json().get("id")
        if not isinstance(canonical_project_id, str):
            raise RuntimeError(f"O Modrinth não confirmou o projeto {project_id}.")
        if version_id:
            response = requests.get(
                f"{MODRINTH_API}/version/{version_id}",
                headers={"User-Agent": USER_AGENT}, timeout=(10, 30),
            )
        else:
            response = requests.get(
                f"{MODRINTH_API}/project/{project_id}/version",
                params={"game_versions": json.dumps([self.manifest["minecraft_version"]]),
                        "loaders": json.dumps(["fabric"])},
                headers={"User-Agent": USER_AGENT}, timeout=(10, 30),
            )
        response.raise_for_status()
        data = response.json()
        versions = [data] if isinstance(data, dict) else data
        channels = ("beta", "release") if allow_beta else ("release",)
        for channel in channels:
            for version in versions:
                if (version.get("project_id") != canonical_project_id
                        or version.get("version_type") != channel
                        or self.manifest["minecraft_version"] not in version.get("game_versions", [])
                        or "fabric" not in version.get("loaders", [])):
                    continue
                files = sorted(version.get("files", []), key=lambda f: not f.get("primary", False))
                for item in files:
                    name = item.get("filename", "")
                    digest = item.get("hashes", {}).get("sha512", "").lower()
                    url = item.get("url", "")
                    resolved_version_id = version.get("id")
                    if (name.lower().endswith(".jar")
                            and re.fullmatch(r"[a-f0-9]{128}", digest)
                            and url.startswith("https://cdn.modrinth.com/")
                            and isinstance(resolved_version_id, str)):
                        return url, digest, resolved_version_id
        raise RuntimeError(
            f"Não encontrei uma versão compatível de {project_id} para "
            f"Minecraft {self.manifest['minecraft_version']} e Fabric."
        )

    def _install_mods(self) -> None:
        self.mods_directory.mkdir(parents=True, exist_ok=True)
        try:
            previously_managed = json.loads(self.managed_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            previously_managed = {}
        if not isinstance(previously_managed, dict):
            previously_managed = {}
        mod_options = {mod["project_id"]: mod for mod in self.manifest["client_mods"]}
        project_ids = set(mod_options)
        try:
            lock = json.loads(self.lock_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            lock = {}
        resolved = lock.get("mods", {}) if isinstance(lock, dict) else {}
        lock_is_current = (
            isinstance(lock, dict)
            and lock.get("pack_revision") == self.manifest.get("pack_revision")
            and isinstance(resolved, dict)
            and set(resolved) == project_ids
            and all(isinstance(item, dict)
                    and item.get("url", "").startswith("https://cdn.modrinth.com/")
                    and re.fullmatch(r"[a-f0-9]{128}", item.get("sha512", ""))
                    and item.get("version_id") == mod_options[project_id].get("version_id")
                    for project_id, item in resolved.items())
        )
        if not lock_is_current:
            resolved = {}
            for project_id in project_ids:
                url, digest, resolved_version_id = self._resolve_mod(
                    project_id,
                    allow_beta=bool(mod_options[project_id].get("allow_beta")),
                    version_id=mod_options[project_id].get("version_id"),
                )
                resolved[project_id] = {
                    "url": url,
                    "sha512": digest,
                    "version_id": resolved_version_id,
                }
            temporary_lock = self.lock_path.with_suffix(".tmp")
            temporary_lock.write_text(json.dumps({
                "pack_revision": self.manifest.get("pack_revision"),
                "mods": resolved,
            }, indent=2), encoding="utf-8")
            os.replace(temporary_lock, self.lock_path)
        current_managed: dict[str, str] = {}

        for mod in self.manifest["client_mods"]:
            project_id = mod["project_id"]
            url = resolved[project_id]["url"]
            expected_sha512 = resolved[project_id]["sha512"]
            target_name = f"pear-{project_id}.jar"
            target = self.mods_directory / target_name
            if target.is_file() and self._sha512(target) == expected_sha512:
                current_managed[project_id] = target_name
                continue
            self.progress(f"Baixando {project_id}…")
            hasher = hashlib.sha512()
            fd, temporary_name = tempfile.mkstemp(
                prefix=f".{project_id}-", suffix=".part", dir=self.mods_directory
            )
            try:
                with os.fdopen(fd, "wb") as output:
                    with requests.get(url, headers={"User-Agent": USER_AGENT},
                                      timeout=(10, 60), stream=True) as response:
                        response.raise_for_status()
                        for chunk in response.iter_content(1024 * 128):
                            if chunk:
                                hasher.update(chunk)
                                output.write(chunk)
                if hasher.hexdigest().lower() != expected_sha512:
                    raise RuntimeError(f"A verificação SHA-512 de {project_id} falhou.")
                os.replace(temporary_name, target)
            except Exception:
                try:
                    os.unlink(temporary_name)
                except OSError:
                    pass
                raise
            current_managed[project_id] = target_name

        for project_id, old_entry in previously_managed.items():
            old_name = old_entry.get("file") if isinstance(old_entry, dict) else old_entry
            if project_id not in current_managed and isinstance(old_name, str):
                old_path = self.mods_directory / old_name
                if old_path.parent == self.mods_directory and old_path.name.startswith("pear-"):
                    old_path.unlink(missing_ok=True)
        temp_managed = self.managed_path.with_suffix(".tmp")
        temp_managed.write_text(json.dumps(current_managed, indent=2), encoding="utf-8")
        os.replace(temp_managed, self.managed_path)

    @staticmethod
    def _sha512(path: Path) -> str:
        hasher = hashlib.sha512()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 128), b""):
                hasher.update(chunk)
        return hasher.hexdigest()

    def launch(self, account: Mapping[str, str], server_address: str) -> subprocess.Popen:
        """Launch with a Microsoft-authenticated account and fixed server target."""
        required = ("name", "uuid", "access_token")
        if any(not account.get(key) for key in required):
            raise ValueError("Entre na sua conta Microsoft para jogar no servidor Pear.")
        match = re.fullmatch(r"([A-Za-z0-9.-]{1,253}):(\d{1,5})", server_address)
        if not match or not 1 <= int(match.group(2)) <= 65535:
            raise ValueError("O endereço do servidor Pear não está configurado.")
        installed = minecraft_launcher_lib.utils.get_installed_versions(
            str(self.game_directory)
        )
        game_version = self.manifest["minecraft_version"]
        expected_profile = (
            f"fabric-loader-{self.manifest['fabric_loader_version']}-{game_version}"
        )
        fabric_version = next(
            (item["id"] for item in installed if item.get("id") == expected_profile),
            None,
        )
        if not fabric_version:
            raise RuntimeError("O perfil Fabric não está instalado. Execute a preparação primeiro.")
        options = {
            "username": account["name"],
            "uuid": account["uuid"],
            "token": account["access_token"],
            "jvmArguments": [f"-Xmx{self._memory_gb()}G", "-Xms2G"],
        }
        command = minecraft_launcher_lib.command.get_minecraft_command(
            fabric_version, str(self.game_directory), options
        )
        command.extend(["--quickPlayMultiplayer", server_address])
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.Popen(command, cwd=self.game_directory, creationflags=creation_flags)

    @staticmethod
    def _memory_gb() -> int:
        try:
            import psutil
            available_gb = int(psutil.virtual_memory().total / (1024 ** 3))
            return max(4, min(available_gb // 2, 12))
        except Exception:
            return 4
