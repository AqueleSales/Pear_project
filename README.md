# Pear Launcher

Pear is a Windows launcher for the Minecraft Java 26.3 Fabric modpack. The current local builds are **Teste** and **Admin**; both provide Jogar, Lore, Mods e plugins, Perfil, Configurações and Sobre.

## Current builds

- `PearLauncher-Teste-v1.2.1.exe` starts the modded Fabric server and Minecraft on this PC with a temporary nickname and offline authentication for testing. The server listens only on loopback.
- `PearLauncher-Admin-v1.2.1.exe` requires a Microsoft account and has local server console commands, creative/survival controls, and a server stop button.
- Both show current launcher and server status, expose modpack details, allow skin PNG preview, and support automatic/manual RAM limits.
- The Minecraft **Parar** button cancels loading or closes the Minecraft process. Closing the Admin launcher or using its server control saves and stops its local server.
- The local Fabric server creates a world snapshot every 10 minutes, keeps the two latest snapshots, and stores them under `%LOCALAPPDATA%\PearLauncher\snapshots\26.3`.

The Teste launcher is limited to `127.0.0.1` and offline authentication. The Minecraft chat may show an unverified-message warning in this mode. Do not expose this test server to the internet. It does not accept connections from friends over the internet. Host migration, cloud storage/snapshots, bandwidth telemetry and a 3D skin editor are not implemented. The displayed connection measurement is a TCP connection time, not the in-game ping.

The Admin console only sends commands to the Fabric server process started by that launcher. It does not grant remote operator access and the Admin executable is not a security boundary for a publicly accessible server.

## Modpack and map

The launcher fixes Minecraft 26.3, Fabric Loader 0.20.1, Java 25 and mod versions by hash. Mods and world data are downloaded from their official project sources at first launch. The Greek City map is downloaded directly from CurseForge; its project page marks it All Rights Reserved. The map, downloaded mod JARs, plugins, generated worlds and executables are excluded from Git.

Fabric mods run in the Fabric server and clients. Paper plugins belong to the separate legacy Paper profile and do not load on this Fabric world. The existing package includes Essential Commands, command aliases, NPC Maker beta and the current Fabric mod profile. The spawn protection radius is 96 blocks; arena rules, no-damage/no-hunger safezone behavior and an outer world barrier are not configured yet.

## GitHub updates

The launchers query the latest release in `AqueleSales/Pear_project`, select the matching Teste/Admin asset, verify its SHA-256 from `launcher-updates.json`, then replace the running executable. `.github/workflows/release-launchers.yml` builds both files and the manifest when a `vX.Y.Z` tag is pushed.

To build locally:

```powershell
python -m pip install -r requirements-launcher.txt
$env:PEAR_VERSION = "1.2.1"
$env:PEAR_BUILD_CHANNEL = "Teste" # use "Admin" for the ADM build
python -m PyInstaller --noconfirm --distpath dist --workpath build/release PearLauncher.spec
```

For a release, bump the source version, commit the change, create and push a matching `vX.Y.Z` tag. The workflow publishes the two executable assets and their SHA-256 manifest.

## Legacy Oracle hosting code

The repository still contains the earlier Paper/Velocity/Oracle path, which uses SSH, FRP and periodic cloud snapshots. It is separate from these local v1.2 launchers and is not a working cross-PC host migration service. Keep private SSH keys, FRP tokens and `launcher_settings.json` off GitHub; `.gitignore` excludes them. Any previously shared Oracle key or token should be rotated on that server.
