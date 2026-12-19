"""Install and launch the fixed Pear Minecraft profile.

The module owns only files listed in the Pear manifest. Player-added mods are
left untouched. Minecraft assets and libraries are installed by the launcher
library; mod JARs are resolved from Modrinth and verified before replacement.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Mapping

import minecraft_launcher_lib
import requests
from minecraft_launcher_lib.exceptions import ExternalProgramError, InvalidChecksum


MODRINTH_API = "https://api.modrinth.com/v2"
USER_AGENT = "PearLauncher/7.0 (+https://github.com/AqueleSales/Pear_project)"
FABRIC_INSTALLER_NAME = "fabric-installer-1.1.2.jar"
FABRIC_INSTALLER_SHA1 = "74685b5a0178c4dabd4be741a276d35c59b5ec96"
Progress = Callable[[str], None]
_REQUEST_TIMEOUT_LOCK = threading.RLock()


def _is_allowed_artifact_url(url: str) -> bool:
    return bool(
        isinstance(url, str)
        and (
            url.startswith("https://cdn.modrinth.com/")
            or re.fullmatch(
                r"https://www\.curseforge\.com/api/v1/mods/\d+/files/\d+/download",
                url,
            )
            or re.fullmatch(
                r"https://github\.com/AqueleSales/Pear_project/releases/download/"
                r"v\d+\.\d+\.\d+/pear-lobby-rules-\d+\.\d+\.\d+-mc26\.3\.jar",
                url,
            )
        )
    )


def find_packaged_artifact(relative_path: str | None) -> Path | None:
    """Find a mod file in the Drive package beside the launcher or source tree."""
    if not isinstance(relative_path, str) or not relative_path.strip():
        return None
    relative = Path(relative_path)
    if relative.is_absolute() or any(part in {".", ".."} for part in relative.parts):
        return None
    parts = list(relative.parts)
    if parts and parts[0].lower() == "pacote-drive":
        parts = parts[1:]
    if not parts:
        return None

    roots: list[Path] = []
    try:
        roots.append(Path(__file__).resolve().parents[1] / "Pacote-Drive")
    except (OSError, IndexError):
        pass
    executable_dir = Path(sys.executable).resolve().parent
    for parent in (executable_dir, *executable_dir.parents):
        if parent.name.lower() == "pacote-drive":
            roots.append(parent)
        roots.extend((
            parent / "Pacote-Drive",
            parent / "Pear_project" / "Pacote-Drive",
        ))
    try:
        roots.append(Path.cwd() / "Pacote-Drive")
    except OSError:
        pass

    seen: set[Path] = set()
    for root in roots:
        try:
            root = root.resolve()
            candidate = (root.joinpath(*parts)).resolve()
        except OSError:
            continue
        if root in seen:
            continue
        seen.add(root)
        if root in candidate.parents and candidate.is_file():
            return candidate
    return None


@contextmanager
def _bounded_http_timeouts(timeout=(15, 90)):
    """Give minecraft-launcher-lib's downloads finite connect/read timeouts."""
    with _REQUEST_TIMEOUT_LOCK:
        original_request = requests.sessions.Session.request

        def request_with_timeout(session, method, url, *args, **kwargs):
            kwargs.setdefault("timeout", timeout)
            return original_request(session, method, url, *args, **kwargs)

        requests.sessions.Session.request = request_with_timeout
        try:
            yield
        finally:
            requests.sessions.Session.request = original_request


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
                 progress: Progress | None = None,
                 manifest_lock_path: Path | None = None,
                 resource_packs_lock_path: Path | None = None) -> None:
        self.manifest_path = manifest_path or Path(__file__).with_name("profile.json")
        self.manifest_lock_path = (
            manifest_lock_path or Path(__file__).with_name("client_mods.lock.json")
        )
        self.resource_packs_lock_path = resource_packs_lock_path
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
            source = mod.get("source", "modrinth")
            if source not in {"modrinth", "curseforge"}:
                raise RuntimeError("O manifesto contém uma origem de mod inválida.")
            if (source == "modrinth" and mod.get("version_id")
                    and not re.fullmatch(r"[A-Za-z0-9]{8}", mod["version_id"])):
                raise RuntimeError("O manifesto contém um ID de versão Modrinth inválido.")
            if source == "curseforge":
                curseforge_project_id = str(mod.get("curseforge_project_id", ""))
                curseforge_version_id = str(mod.get("version_id", ""))
                match = re.fullmatch(
                    r"https://www\.curseforge\.com/api/v1/mods/(\d+)/files/(\d+)/download",
                    str(mod.get("url", "")),
                )
                if (not curseforge_project_id.isdigit()
                        or not curseforge_version_id.isdigit()
                        or not match
                        or match.group(1) != curseforge_project_id
                        or match.group(2) != curseforge_version_id
                        or not _is_allowed_artifact_url(mod.get("url", ""))):
                    raise RuntimeError("A origem CurseForge do mod tem IDs ou URL inválidos.")
        return data

    def install(self, java: str | os.PathLike | None = None) -> str:
        """Prepare the pinned game, Fabric and mandatory mods before Play."""
        self.game_directory.mkdir(parents=True, exist_ok=True)
        version = self.manifest["minecraft_version"]
        self.progress(f"Preparando Minecraft {version}…")
        self._with_network_retries(
            f"Minecraft {version}",
            lambda: minecraft_launcher_lib.install.install_minecraft_version(
                version, str(self.game_directory)
            ),
        )
        self.progress("Instalando Fabric…")
        fabric_profile = self._with_network_retries(
            "Fabric",
            lambda: self._install_fabric(version, java),
        )
        self._with_network_retries(
            "mods do perfil Pear",
            self._install_mods,
        )
        if self.resource_packs_lock_path is not None:
            self._with_network_retries(
                "resource packs do perfil Pear",
                self._install_resource_packs,
            )
        return fabric_profile

    def _install_fabric(self, minecraft_version: str, java: str | os.PathLike | None) -> str:
        installer_candidates = [
            Path(__file__).with_name(FABRIC_INSTALLER_NAME),
            self.manifest_path.parent.parent
            / "Pacote-Drive" / "Versões" / "Fabric-0.20.1" / FABRIC_INSTALLER_NAME,
        ]
        installer_source = next(
            (candidate for candidate in installer_candidates if candidate.is_file()),
            None,
        )
        if installer_source is None:
            raise RuntimeError(
                "O instalador Fabric incluído no Pear não foi encontrado. Reinstale o pacote do launcher."
            )

        installer_hash = hashlib.sha1(installer_source.read_bytes()).hexdigest().lower()
        if installer_hash != FABRIC_INSTALLER_SHA1:
            raise RuntimeError("A verificação do instalador Fabric incluído no Pear falhou.")

        loader_version = self.manifest["fabric_loader_version"]
        fabric_profile = f"fabric-loader-{loader_version}-{minecraft_version}"
        with tempfile.TemporaryDirectory(prefix="pear-fabric-install-") as tempdir:
            installer_path = Path(tempdir) / FABRIC_INSTALLER_NAME
            shutil.copy2(installer_source, installer_path)
            command = [
                str(java or "java"), "-jar", str(installer_path), "client",
                "-dir", str(self.game_directory), "-mcversion", minecraft_version,
                "-loader", loader_version, "-noprofile", "-snapshot",
            ]
            self.progress("Instalando Fabric com o instalador incluído no Pear…")
            try:
                result = subprocess.run(
                    command,
                    cwd=tempdir,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=180,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("O instalador Fabric excedeu o limite de 3 minutos.") from exc

            installer_output = "\n".join(
                value for value in (result.stdout, result.stderr) if value
            ).strip()
            if installer_output:
                self.progress(installer_output[-6000:])
            if result.returncode:
                raise ExternalProgramError(
                    command,
                    (result.stdout or "").encode("utf-8", errors="replace"),
                    (result.stderr or "").encode("utf-8", errors="replace"),
                )

        profile_json = self.game_directory / "versions" / fabric_profile / f"{fabric_profile}.json"
        if not profile_json.is_file():
            raise RuntimeError(
                f"O instalador Fabric terminou sem criar o perfil {fabric_profile}."
            )
        try:
            profile_data = json.loads(profile_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"O perfil Fabric {fabric_profile} está inválido: {exc}") from exc
        if (profile_data.get("id") != fabric_profile
                or profile_data.get("inheritsFrom") != minecraft_version):
            raise RuntimeError(
                f"O perfil Fabric não corresponde ao Minecraft {minecraft_version}."
            )

        # Minecraft 26.3's client JAR is kept under the vanilla version ID.
        # Fabric Installer 1.1.2 omits `jar` from its generated profile, while
        # minecraft-launcher-lib otherwise assumes a missing Fabric-named JAR.
        if profile_data.get("jar") != minecraft_version:
            profile_data["jar"] = minecraft_version
            temporary_profile = profile_json.with_suffix(".json.tmp")
            temporary_profile.write_text(
                json.dumps(profile_data, indent=2) + "\n", encoding="utf-8"
            )
            os.replace(temporary_profile, profile_json)
        return fabric_profile

    def _with_network_retries(self, label: str, operation):
        max_attempts = 5
        for attempt in range(1, max_attempts + 1):
            try:
                with _bounded_http_timeouts():
                    return operation()
            except Exception as exc:
                if not self._is_retryable_download_error(exc):
                    raise
                if attempt == max_attempts:
                    raise RuntimeError(
                        f"A conexão falhou ao baixar {label} após {max_attempts} tentativas: {exc}"
                    ) from exc
                delay_seconds = min(2 ** attempt, 20)
                self.progress(
                    f"A conexão caiu ao baixar {label}. Tentativa {attempt + 1}/{max_attempts} "
                    f"em {delay_seconds}s; os arquivos já baixados serão reaproveitados."
                )
                time.sleep(delay_seconds)

    @staticmethod
    def _is_retryable_download_error(exc: Exception) -> bool:
        if isinstance(
            exc,
            (requests.RequestException, TimeoutError, ConnectionError, InvalidChecksum),
        ):
            return True
        details = [str(exc)]
        for attribute in ("stdout", "stderr"):
            output = getattr(exc, attribute, b"")
            if isinstance(output, bytes):
                details.append(output.decode("utf-8", errors="replace"))
            elif output:
                details.append(str(output))
        message = " ".join(details).lower()
        network_markers = (
            "connection reset", "connection aborted", "remote host terminated",
            "timed out", "timeout", "network is unreachable", "name or service not known",
            "unknownhostexception", "10054", "10051", "10060",
        )
        return isinstance(exc, ExternalProgramError) and any(
            marker in message for marker in network_markers
        )

    def _resolve_mod(self, project_id: str, allow_beta: bool = False,
                     version_id: str | None = None) -> tuple[str, str, str]:
        option = next(
            (item for item in self.manifest.get("client_mods", [])
             if item.get("project_id") == project_id),
            {},
        )
        if option.get("source") == "curseforge":
            url = option.get("url", "")
            digest = str(option.get("sha512", "")).lower()
            resolved_version_id = option.get("version_id")
            if (not _is_allowed_artifact_url(url)
                    or not re.fullmatch(r"[a-f0-9]{128}", digest)
                    or not isinstance(resolved_version_id, str)):
                raise RuntimeError(f"A origem CurseForge de {project_id} está inválida.")
            return url, digest, resolved_version_id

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
        cached_resolved = lock.get("mods", {}) if isinstance(lock, dict) else {}
        resolved = cached_resolved
        bundled = self._load_bundled_mods(mod_options)
        lock_is_current = (
            isinstance(lock, dict)
            and lock.get("pack_revision") == self.manifest.get("pack_revision")
            and isinstance(resolved, dict)
            and set(resolved) == project_ids
            and all(isinstance(item, dict)
                    and _is_allowed_artifact_url(item.get("url", ""))
                    and re.fullmatch(r"[a-f0-9]{128}", item.get("sha512", ""))
                    and item.get("version_id") == mod_options[project_id].get("version_id")
                    for project_id, item in resolved.items())
        )
        if bundled is not None:
            lock_is_current = (
                lock_is_current
                and all(
                    cached_resolved[project_id].get("sha512") == bundled[project_id]["sha512"]
                    and cached_resolved[project_id].get("version_id") == bundled[project_id]["version_id"]
                    for project_id in project_ids
                )
            )
            resolved = bundled
        if not lock_is_current:
            if bundled is not None:
                resolved = bundled
            else:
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
            mod_entry = resolved[project_id]
            url = mod_entry["url"]
            expected_sha512 = mod_entry["sha512"]
            target_name = f"pear-{project_id}.jar"
            target = self.mods_directory / target_name
            if target.is_file() and self._sha512(target) == expected_sha512:
                current_managed[project_id] = target_name
                continue
            bundled_file = mod_entry.get("bundled_file")
            if bundled_file:
                self._install_bundled_mod(project_id, bundled_file, expected_sha512, target)
                current_managed[project_id] = target_name
                continue

            package_file = find_packaged_artifact(mod_entry.get("package_file"))
            if package_file:
                if self._sha512(package_file) == expected_sha512:
                    temporary = target.with_suffix(target.suffix + ".part")
                    try:
                        shutil.copy2(package_file, temporary)
                        os.replace(temporary, target)
                    finally:
                        temporary.unlink(missing_ok=True)
                    self.progress(f"Mod do pacote local verificado: {project_id}")
                    current_managed[project_id] = target_name
                    continue
                self.progress(
                    f"O arquivo local de {project_id} não corresponde ao hash; vou baixar a cópia oficial."
                )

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

    def _load_bundled_mods(self, mod_options: dict) -> dict | None:
        lock_path = self.manifest_lock_path
        try:
            bundle = json.loads(lock_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

        if not isinstance(bundle, dict):
            raise RuntimeError("O manifesto dos mods locais está inválido.")
        mods = bundle.get("mods")
        project_ids = set(mod_options)
        if (bundle.get("schema_version") != 1
                or bundle.get("minecraft_version") != self.manifest["minecraft_version"]
                or bundle.get("pack_revision") != self.manifest.get("pack_revision")
                or not isinstance(mods, dict)
                or set(mods) != project_ids):
            raise RuntimeError("O pacote local de mods não corresponde ao perfil Pear instalado.")

        # Mods can be embedded in the EXE or kept in the adjacent Drive package.
        # The latter keeps the launcher small and supports both Fabric profiles.
        if any(not isinstance(mods.get(project_id), dict)
               or not (mods[project_id].get("bundled_file")
                       or mods[project_id].get("package_file"))
               for project_id in project_ids):
            return None

        resolved = {}
        for project_id, option in mod_options.items():
            entry = mods.get(project_id)
            if (not isinstance(entry, dict)
                    or entry.get("version_id") != option.get("version_id")
                    or not (entry.get("bundled_file") == f"bundled_mods/pear-{project_id}.jar"
                            or isinstance(entry.get("package_file"), str))
                    or not isinstance(entry.get("url"), str)
                    or not _is_allowed_artifact_url(entry["url"])
                    or not re.fullmatch(r"[a-f0-9]{128}", entry.get("sha512", ""))):
                raise RuntimeError(f"O pacote local do mod {project_id} está inválido.")
            resolved[project_id] = entry
        return resolved

    def _install_bundled_mod(self, project_id: str, relative_path: str,
                             expected_sha512: str, target: Path) -> None:
        source = (Path(__file__).parent / relative_path).resolve()
        bundled_root = (Path(__file__).parent / "bundled_mods").resolve()
        if source.parent != bundled_root or not source.is_file():
            raise RuntimeError(f"O arquivo local do mod {project_id} está ausente no Pear.")
        if self._sha512(source) != expected_sha512:
            raise RuntimeError(f"A verificação SHA-512 do mod local {project_id} falhou.")

        temporary = target.with_suffix(target.suffix + ".part")
        try:
            shutil.copy2(source, temporary)
            if self._sha512(temporary) != expected_sha512:
                raise RuntimeError(f"A cópia local de {project_id} não passou na verificação SHA-512.")
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        self.progress(f"Mod local verificado: {project_id}")

    @staticmethod
    def _sha512(path: Path) -> str:
        hasher = hashlib.sha512()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 128), b""):
                hasher.update(chunk)
        return hasher.hexdigest()

    def _install_resource_packs(self) -> None:
        lock_path = self.resource_packs_lock_path
        if lock_path is None:
            return
        try:
            bundle = json.loads(lock_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Não consegui ler os resource packs do Pear: {exc}") from exc
        packs = bundle.get("packs") if isinstance(bundle, dict) else None
        if (not isinstance(bundle, dict) or bundle.get("schema_version") != 1
                or bundle.get("minecraft_version") != self.manifest["minecraft_version"]
                or bundle.get("pack_revision") != self.manifest.get("pack_revision")
                or not isinstance(packs, dict)):
            raise RuntimeError("O pacote de resource packs não corresponde ao perfil Pear instalado.")

        resourcepacks_directory = self.game_directory / "resourcepacks"
        resourcepacks_directory.mkdir(parents=True, exist_ok=True)
        for slug, item in packs.items():
            filename = item.get("installed_filename") if isinstance(item, dict) else None
            digest = str(item.get("sha512", "")).lower() if isinstance(item, dict) else ""
            url = item.get("url", "") if isinstance(item, dict) else ""
            version_id = item.get("version_id") if isinstance(item, dict) else None
            if (not re.fullmatch(r"[a-z0-9-]+", str(slug))
                    or not isinstance(filename, str)
                    or Path(filename).name != filename
                    or Path(filename).suffix.lower() != ".zip"
                    or not isinstance(version_id, str)
                    or not re.fullmatch(r"[A-Za-z0-9]{8}", version_id)
                    or not _is_allowed_artifact_url(url)
                    or not re.fullmatch(r"[a-f0-9]{128}", digest)):
                raise RuntimeError(f"O resource pack {slug} tem dados inválidos.")

            target = resourcepacks_directory / filename
            if not target.is_file() or self._sha512(target) != digest:
                package_file = find_packaged_artifact(item.get("package_file"))
                if package_file and self._sha512(package_file) == digest:
                    source_path = package_file
                    self.progress(f"Resource pack Pear verificado no pacote: {slug}")
                else:
                    source_path = None

                temporary = target.with_suffix(target.suffix + ".part")
                try:
                    if source_path is not None:
                        shutil.copy2(source_path, temporary)
                    else:
                        hasher = hashlib.sha512()
                        with requests.get(url, headers={"User-Agent": USER_AGENT},
                                          timeout=(10, 60), stream=True) as response:
                            response.raise_for_status()
                            with temporary.open("wb") as output:
                                for chunk in response.iter_content(1024 * 128):
                                    if chunk:
                                        output.write(chunk)
                                        hasher.update(chunk)
                        if hasher.hexdigest().lower() != digest:
                            raise RuntimeError(f"A verificação SHA-512 do resource pack {slug} falhou.")
                        self.progress(f"Resource pack baixado e verificado: {slug}")
                    if self._sha512(temporary) != digest:
                        raise RuntimeError(f"A cópia local do resource pack {slug} falhou na verificação.")
                    os.replace(temporary, target)
                finally:
                    temporary.unlink(missing_ok=True)
            self._enable_resource_pack(filename)

    def _enable_resource_pack(self, filename: str) -> None:
        options_path = self.game_directory / "options.txt"
        try:
            lines = options_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        pack_id = f"file/{filename}"
        found = False
        updated = []
        for line in lines:
            key, separator, value = line.partition(":")
            if separator and key == "resourcePacks":
                found = True
                try:
                    resources = json.loads(value)
                except json.JSONDecodeError:
                    resources = ["vanilla"]
                if not isinstance(resources, list):
                    resources = ["vanilla"]
                if pack_id not in resources:
                    resources.append(pack_id)
                line = "resourcePacks:" + json.dumps(resources, ensure_ascii=False)
            updated.append(line)
        if not found:
            updated.append("resourcePacks:" + json.dumps(["vanilla", pack_id]))
        temporary_options = options_path.with_suffix(".tmp")
        temporary_options.write_text("\n".join(updated) + "\n", encoding="utf-8")
        os.replace(temporary_options, options_path)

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
