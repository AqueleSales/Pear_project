"""Install the pinned Fabric server mods for Pear's local world."""

from __future__ import annotations

import hashlib
import gzip
import json
import os
import re
import shutil
import tempfile
import time
import zlib
from pathlib import Path
from typing import Callable

import requests

from .client_profile import _is_allowed_artifact_url, find_packaged_artifact


Progress = Callable[[str], None]


class FabricServerProfile:
    def __init__(self, manifest_path: Path | None = None,
                 progress: Progress | None = None) -> None:
        self.manifest_path = manifest_path or Path(__file__).with_name("server_mods.lock.json")
        self.datapacks_manifest_path = Path(__file__).with_name("server_datapacks.lock.json")
        self.progress = progress or (lambda _message: None)
        self.manifest = self._read_manifest()

    def _read_manifest(self) -> dict:
        try:
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Não consegui ler os mods do servidor Fabric: {exc}") from exc
        if not isinstance(data, dict):
            raise RuntimeError("O manifesto de mods do servidor Fabric está inválido.")
        mods = data.get("mods")
        if (data.get("schema_version") != 1
                or data.get("minecraft_version") != "26.3"
                or data.get("fabric_loader_version") != "0.20.1"
                or not isinstance(mods, dict)):
            raise RuntimeError("O manifesto do servidor Fabric não corresponde ao Pear 26.3.")
        for slug, item in mods.items():
            source = item.get("source", "modrinth") if isinstance(item, dict) else ""
            project_id = str(item.get("project_id", "")) if isinstance(item, dict) else ""
            version_id = str(item.get("version_id", "")) if isinstance(item, dict) else ""
            if source == "modrinth":
                valid_version_id = bool(re.fullmatch(r"[A-Za-z0-9]{8}", version_id))
            elif source == "curseforge":
                valid_version_id = project_id.isdigit() and version_id.isdigit()
            else:
                valid_version_id = (
                    source == "github"
                    and slug == "pear-lobby-rules"
                    and project_id == "AqueleSales/Pear_project"
                    and version_id == "1.2.0-mc26.3"
                )
            if (not re.fullmatch(r"[a-z0-9-]+", str(slug))
                    or not isinstance(item, dict)
                    or not valid_version_id
                    or source not in {"modrinth", "curseforge", "github"}
                    or not _is_allowed_artifact_url(item.get("url", ""))
                    or not re.fullmatch(r"[a-f0-9]{128}", str(item.get("sha512", "")).lower())):
                raise RuntimeError(f"O mod do servidor {slug} tem dados inválidos.")
        return data

    def install(self, server_dir: Path) -> None:
        mods_dir = server_dir / "mods"
        mods_dir.mkdir(parents=True, exist_ok=True)
        managed_path = server_dir / ".pear-managed-server-mods.json"
        try:
            previously_managed = json.loads(managed_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            previously_managed = {}
        if not isinstance(previously_managed, dict):
            previously_managed = {}

        current_managed: dict[str, str] = {}
        for slug, item in self.manifest["mods"].items():
            expected_hash = item["sha512"].lower()
            target_name = f"pear-{slug}.jar"
            target = mods_dir / target_name
            if target.is_file() and self._sha512(target) == expected_hash:
                current_managed[slug] = target_name
                continue

            package_file = find_packaged_artifact(item.get("package_file"))
            if package_file and self._sha512(package_file) == expected_hash:
                self._copy_verified(package_file, target, slug)
            else:
                if package_file:
                    self.progress(
                        f"O arquivo local de {slug} não corresponde ao hash; baixando a versão oficial."
                    )
                self._download_verified(item["url"], expected_hash, target, slug)
            current_managed[slug] = target_name

        for slug, old_entry in previously_managed.items():
            old_name = old_entry.get("file") if isinstance(old_entry, dict) else old_entry
            if slug not in current_managed and isinstance(old_name, str):
                old_path = mods_dir / old_name
                if (old_path.parent == mods_dir and old_path.name.startswith("pear-")
                        and old_path.suffix.lower() == ".jar"):
                    old_path.unlink(missing_ok=True)

        temporary_manifest = managed_path.with_suffix(".tmp")
        temporary_manifest.write_text(json.dumps(current_managed, indent=2), encoding="utf-8")
        os.replace(temporary_manifest, managed_path)
        self._install_datapacks(server_dir)

    def _install_datapacks(self, server_dir: Path) -> None:
        if not self.datapacks_manifest_path.is_file():
            return
        try:
            bundle = json.loads(self.datapacks_manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Não consegui ler os datapacks do Pear: {exc}") from exc
        datapacks = bundle.get("datapacks") if isinstance(bundle, dict) else None
        if (not isinstance(bundle, dict) or bundle.get("schema_version") != 1
                or bundle.get("minecraft_version") != self.manifest["minecraft_version"]
                or bundle.get("pack_revision") != self.manifest.get("pack_revision")
                or not isinstance(datapacks, dict)):
            raise RuntimeError("O pacote de datapacks não corresponde ao perfil Pear instalado.")

        properties_path = server_dir / "server.properties"
        try:
            properties_text = properties_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            properties_text = ""
        world_match = re.search(r"(?m)^level-name=(.+)$", properties_text)
        world_name = world_match.group(1).strip() if world_match else "world"
        if (not world_name or Path(world_name).name != world_name
                or world_name in {".", ".."}):
            raise RuntimeError("O nome do mundo no server.properties é inválido.")
        self._restore_world_gen_settings(server_dir / world_name)
        target_directory = server_dir / world_name / "datapacks"
        target_directory.mkdir(parents=True, exist_ok=True)

        for slug, item in datapacks.items():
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
                raise RuntimeError(f"O datapack {slug} tem dados inválidos.")

            target = target_directory / filename
            if target.is_file():
                if self._sha512(target) != digest:
                    raise RuntimeError(
                        f"O arquivo {filename} no mundo foi alterado. Faça uma cópia de segurança "
                        "antes de substituí-lo pelo datapack do Pear."
                    )
                self.progress(f"Datapack já instalado e verificado: {slug}")
                continue

            package_file = find_packaged_artifact(item.get("package_file"))
            if package_file and self._sha512(package_file) == digest:
                self._copy_verified(package_file, target, slug)
            else:
                self._download_verified(url, digest, target, f"datapack {slug}")

    def _restore_world_gen_settings(self, world_dir: Path) -> None:
        """Copy Paper 26.3's saved generator settings to Fabric's world root."""
        target = world_dir / "data" / "minecraft" / "world_gen_settings.dat"
        if target.is_file():
            return

        source = (world_dir / "dimensions" / "minecraft" / "overworld" / "data"
                  / "minecraft" / "world_gen_settings.dat")
        if not source.is_file():
            return

        try:
            contents = source.read_bytes()
            nbt = gzip.decompress(contents)
        except (OSError, EOFError, gzip.BadGzipFile, zlib.error) as exc:
            raise RuntimeError(
                "O arquivo de geração do mundo salvo pelo Paper está inválido; "
                "preserve o mundo e envie o log completo."
            ) from exc
        if b"dimensions" not in nbt or b"minecraft:overworld" not in nbt:
            raise RuntimeError(
                "O arquivo salvo pelo Paper não contém as dimensões do mundo esperadas; "
                "preserve o mundo e envie o log completo."
            )

        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(target.suffix + ".pear-tmp")
        try:
            temporary.write_bytes(contents)
            if self._sha512(temporary) != self._sha512(source):
                raise RuntimeError("A cópia das configurações de geração do mundo falhou.")
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        self.progress(
            "Configuração de geração do mundo Paper 26.3 copiada para o local esperado pelo Fabric."
        )

    def _download_verified(self, url: str, expected_hash: str,
                           target: Path, slug: str) -> None:
        last_error = None
        for attempt in range(1, 6):
            temporary_name = None
            try:
                self.progress(f"Baixando arquivo do servidor: {slug}…")
                fd, temporary_name = tempfile.mkstemp(
                    prefix=f".{slug}-", suffix=".part", dir=target.parent
                )
                hasher = hashlib.sha512()
                with os.fdopen(fd, "wb") as output:
                    with requests.get(url, timeout=(15, 90), stream=True) as response:
                        response.raise_for_status()
                        for chunk in response.iter_content(1024 * 128):
                            if chunk:
                                output.write(chunk)
                                hasher.update(chunk)
                if hasher.hexdigest().lower() != expected_hash:
                    raise RuntimeError(f"A verificação SHA-512 do arquivo de servidor {slug} falhou.")
                os.replace(temporary_name, target)
                self.progress(f"Arquivo de servidor verificado: {slug}")
                return
            except Exception as exc:
                last_error = exc
                if attempt < 5:
                    delay = min(2 ** attempt, 20)
                    self.progress(
                        f"A conexão caiu ao baixar {slug}; nova tentativa em {delay}s "
                        f"({attempt + 1}/5)."
                    )
                    time.sleep(delay)
            finally:
                if temporary_name:
                    Path(temporary_name).unlink(missing_ok=True)
        raise RuntimeError(f"Não consegui baixar o arquivo de servidor {slug}: {last_error}") from last_error

    def _copy_verified(self, source: Path, target: Path, slug: str) -> None:
        temporary = target.with_suffix(target.suffix + ".part")
        try:
            shutil.copy2(source, temporary)
            if self._sha512(temporary) != self._sha512(source):
                raise RuntimeError(f"A cópia do mod de servidor {slug} falhou na verificação.")
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        self.progress(f"Mod do pacote local verificado: {slug}")

    @staticmethod
    def _sha512(path: Path) -> str:
        hasher = hashlib.sha512()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 128), b""):
                hasher.update(chunk)
        return hasher.hexdigest().lower()
