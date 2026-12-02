WHAT IS IN THIS DOWNLOAD, AND UNDER WHICH TERMS

app\            Mod Manager Remastered itself. Written for this project;
                use it, change it and share it as you like. No warranty.

runtime\        Python 3.13.17, the official "Windows embeddable package
                (64-bit)" from python.org. It runs the manager, so nothing
                has to be installed. Every file is unchanged, with one
                difference in layout: the standard library, which the package
                keeps in python313.zip, is unpacked into runtime\Lib (the same
                files), and the first line of python313._pth names that
                folder instead of the zip.
                Licence: Python Software Foundation License, see
                Python-LICENSE.txt (also runtime\LICENSE.txt).

tools\7zip\     7z.exe and 7z.dll from 7-Zip 26.06 by Igor Pavlov
                (7-zip.org), unchanged. They unpack .7z and .rar downloads.
                Licence: GNU LGPL, with the unRAR restriction for the RAR
                code in 7z.dll, see 7-Zip-License.txt. 7-Zip's source code is
                at 7-zip.org.

app\certs\      cacert.pem: Mozilla's list of certificate authorities, from
                certifi 2026.11.20 (pypi.org/project/certifi), unchanged.
                Used only when Windows has not yet stored the root
                certificate a site needs, so that site's certificate can
                still be checked. Licence: Mozilla Public License 2.0, see
                certifi-LICENSE.txt.

app\ui\fonts\   Barlow Condensed and Barlow Semi Condensed by Jeremy Tribby.
                Licence: SIL Open Font License 1.1, see Barlow-OFL.txt.

Mod names, descriptions and pictures shown in the manager come from each
mod's page on Nexus Mods or mod.io and belong to their authors.

The folder layout, the "~" way of disabling a mod and the settings files
follow what the game itself and the community's tools (The Witcher 3 Mod
Manager, Script Merger, REDkit) established. No code from them is included.

The Witcher is a trademark of CD PROJEKT S.A. This tool is fan-made and is
not affiliated with CD PROJEKT RED, Nexus Mods, mod.io, Python, 7-Zip or
Mozilla.
