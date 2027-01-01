# Mod Manager Remastered

A mod manager for **The Witcher 3: Wild Hunt, Remastered (5.x)**, styled after the game's own menus.

It reads your Mods and DLC folders as they are, installs downloads with a preview of what goes
where, keeps your load order, explains in plain words anything that would stop your mods from
loading together, and helps you find the mod behind a crash.

The main page, with screenshots and the full description, is on Nexus Mods:
https://www.nexusmods.com/witcher3/mods/16037

## Download

Get **ModManagerRemastered-1.1.1.zip** from [Releases](../../releases). It is the same file as on
the Nexus Mods page, byte for byte:

```
SHA-256  3629b64530c4831d334d4188dda93859dbab04ffc832cd754eec072b3a68c4a2
```

To check your copy, run this in PowerShell in your Downloads folder and compare the result:

```
Get-FileHash .\ModManagerRemastered-1.1.1.zip
```

VirusTotal report for that file:
https://www.virustotal.com/gui/file/3629b64530c4831d334d4188dda93859dbab04ffc832cd754eec072b3a68c4a2

## Install

1. Unzip it to a folder of your own, for example `C:\Games\ModManagerRemastered`. Not inside the
   game folder and not in Program Files.
2. Double-click **Mod Manager.bat**. The first time, Windows may say "Windows protected your PC"
   because the file came from the internet: choose More info, then Run anyway.
3. It looks for the game in the usual Steam, GOG and Epic places, or asks for the game folder.

Windows 10 or 11, 64-bit. Nothing else to install.

## Mod updates

Once a day, and whenever you press **Check for updates**, the manager asks Nexus Mods for newer
files on your mods' pages. A mod with one is marked **Update** and shows both versions side by side
(`5.01 → 5.02`); the **Updates** filter lists only those. It looks for a newer upload of the same file
you installed, so pages with several editions don't confuse it, and **Skip this version** silences one
you don't want.

Nothing is downloaded or installed by itself: get the new file from the mod's page and install it as
usual. Mods from the game's own Mods menu are not checked. Settings has a switch for the daily check.

## What is in this repository

This repository holds the program exactly as it is in the release zip: `app\` (Python, HTML, CSS
and JavaScript, all plain text), `Mod Manager.bat`, `README.txt` and the licences. Two folders of
the zip are not here because they are other people's published programs, used unchanged:

- `runtime\`: the official Python 3.13.17 embeddable package for Windows (64-bit) from python.org.
  Its standard library, which the package keeps in a zip, is unpacked into `runtime\Lib`, and
  the first line of `runtime\python313._pth` names that folder.
- `tools\7zip\`: `7z.exe` and `7z.dll` from 7-Zip 26.06 (7-zip.org), to unpack .7z and .rar
  downloads.

`Mod Manager.bat` is the only script. It starts `runtime\pythonw.exe` with `app\main.py`.

## What it changes and what it sends

It changes only the game's Mods and dlc folders, the settings files in
`Documents\The Witcher 3` (with a dated backup first) and its own data in
`%LOCALAPPDATA%\ModManagerRemastered`. It doesn't ask for administrator rights, writes nothing to
the registry and adds nothing that runs when Windows starts.

To show mod names and pictures it looks mods up on Nexus Mods (folder names, file names and
sizes, download checksums, and mod page numbers when it checks for updates; no account, no API key,
no telemetry). Settings > "Look mods up on Nexus Mods" turns that off. The full list is in
`README.txt`.

## Licence and credits

The manager's own code: all rights reserved; please ask before re-uploading or redistributing it.
Python (Python Software Foundation License), 7-Zip (GNU LGPL with the unRAR restriction), Mozilla's
certificate list from certifi (MPL 2.0) and the Barlow fonts (SIL OFL 1.1) keep their own
licences; the texts are in `licenses\`.

Built with Claude, an AI model made by Anthropic, under the author's direction.

A fan-made tool. Not made, endorsed or supported by CD PROJEKT RED, Nexus Mods or mod.io.
The Witcher is a trademark of CD PROJEKT S.A.
