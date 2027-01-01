MOD MANAGER REMASTERED 1.1.1
A mod manager for The Witcher 3 Remastered (game version 5.x) on Windows 10 and 11.
It also handles the Next-Gen (4.x) edition.


START

  1. Unzip the whole folder somewhere of your own, for example
     C:\Games\ModManagerRemastered. Not inside the game folder and not in
     Program Files.
  2. Double-click "Mod Manager.bat".
     The first time, Windows may show "Windows protected your PC" because the
     file came from the internet: choose More info, then Run anyway. To avoid
     the question, right-click the zip before unzipping, open Properties and
     tick Unblock.
  3. The manager looks for the game in the usual Steam, GOG and Epic places.
     If it does not find it, paste the game folder (the one that holds the
     bin, content and dlc folders) or use Browse.

  Nothing needs installing. Settings > "Put a shortcut on the desktop" makes
  a shortcut with the manager's icon.

  Updating from 1.0.x or 1.1.0: close the manager, unzip 1.1.1 into a new
  folder (not over the old one, so no old files are left mixed in), start
  it from there and delete the old folder. Your list, pictures and settings
  are kept: they live in %LOCALAPPDATA%\ModManagerRemastered.


WHAT YOU SEE

  Mods        Every mod as a picture card (grid) or a row (list). Press V to
              switch. Tick the box to enable or disable a mod. Click a mod for
              its details, load position, files and anything wrong with it.
              "Open Script Merger", next to Install, starts Script Merger.
              The first time it asks where the program is, unless it finds
              it in or next to the game folder, in Documents, Downloads or
              on the Desktop.
  Load order  Which mod wins when two change the same game file. Drag rows or
              use the arrows, then Apply.
  Health      What would keep mods from loading or working together on this
              version of the game. Every entry says what its solution does
              and has a Solve button (see SOLVE below).
  Crashes     What the game's crashes left behind, what changed since the
              game last worked, and a search that finds the mod behind a
              crash (see WHEN THE GAME CRASHES below).
  Settings    Game folder, scanning, mod pages, picture size, trash.

  Keys: arrows move, Space enables or disables, Del removes, Ins installs,
  F5 scans, Ctrl+F searches, V switches grid and list, 1 to 5 switch pages,
  Esc closes.


INSTALLING MODS

  Press Install (or Ins) and choose a download, or drop .zip, .7z and .rar
  files anywhere on the window. The manager looks inside first and shows what
  it would put where (mod folder, DLC folder, settings page, key bindings),
  with optional parts unticked. Nothing changes until you confirm, and a
  failed install is rolled back.

  For very large downloads use Install > Choose a download instead of
  dropping the file: a dropped file is copied once before it is read.

  Mods you copy into the game's Mods or dlc folder by hand are picked up on
  their own a few seconds later and marked NEW. F5 scans at once. Folders
  that the game would not load (one folder too deep, missing the "mod"
  prefix, still zipped) are listed on the Health page with a solution.

  Mods added through the game's own Mods menu are shown with an IN-GAME tag.
  The game manages those itself, so they are switched on, off and removed
  there.


THE GAME'S VERSION, AND THE CHECK BEFORE IT STARTS

  The manager reads the version from witcher3.exe at every scan and shows it
  next to the game folder (5.02, for example). It does not need to be told
  about a new patch: it compares your mods with the scripts and files of the
  game as it is installed now.

  When the version has changed since the last time, a bar says so and the
  mods are checked against the new version at once. The manager also keeps a
  copy of the game's own version of every script your mods replace, one per
  game version, so that an outdated mod script can be brought up to date
  later (the help package holds them).

  What is checked, among other things:
    - a mod's copy of a game script that lacks what the game's current
      script declares (made for an older patch)
    - a mod that hooks a function or class the game no longer has
    - two mods that change the same script, or add the same function
    - a mod the game itself has switched off (5.02 and later do that to a
      mod whose scripts no longer build, and write it into mods.settings)
    - a bundle that is cut short, and a mod whose file index
      (metadata.store) does not match its bundle: both crash the game
      without naming a mod
    - load order, missing requirements, missing settings pages and keys

  "Launch game" runs this check first. If something would stop the game, or
  make it switch mods off, the game is not started: you see the list, each
  entry with its solution, and choose "Solve and start", "Start anyway" or
  "Show in Health". Settings has a switch to turn the check off.


SOLVE

  Every problem and warning has a recommended solution that cannot break the
  game, described in one sentence before you press anything:
    - a repair where one exists (load order, key bindings, a folder name,
      the game's "mods on" switch, a leftover file)
    - otherwise the mod is switched off. Nothing is deleted; switch it back
      on from the Mods page once it is updated or sorted out.
    - where a mod would still load, the recommendation is to keep it, and
      switching it off is offered as a second button
    - a few need you: opening Script Merger for a script conflict, or the
      install dialog for a download that was never unpacked. Those say
      "Solution, with a step for you".
  Solving an entry removes it from the list and takes the badge off the mod.
  "Solve all" applies every solution that needs no choice from you, repairs
  first and switching off last, and tells you what is left. Notes have a
  "Got it" button instead. Files that are removed go to the trash, and the
  settings files are copied before each change.


WHEN THE GAME CRASHES

  The Crashes page reads two things, both on this PC:
    - the report W3CrashFix writes next to witcher3.exe, if you use that mod
    - Windows' own crash records for witcher3.exe (the Application event
      log, read with wevtutil, the event-log tool built into Windows)
  It says in plain sentences what the record shows: where the crash was,
  what kind, how long after the start, whether the graphics card or its
  memory was involved. A crash inside the game's own program does not name
  a mod, and the page says so instead of guessing.

  Where the record holds the numbers, the manager looks for the file behind
  the crash: a mod's file index keeps each file's position and stored size
  side by side, and a game that misreads them ends up at an address made of
  exactly those two numbers. If one file of one installed mod has that
  position and size, the page names the file and the mod.

  "Since it last worked" lists what was added, changed or switched on since
  the newest save game was written, or since the last run of at least five
  minutes that ended without a crash. "Look at these first" ranks mods and
  add-on files by that and by what Health found. It is a ranking, not a
  verdict.

  "Find it for certain" is the method that always works, with the manager
  doing the switching and the counting:
    1. Start the search. Everything is switched off for the first test,
       which shows whether the mods are the cause at all.
    2. Start the game, do what makes it crash, close it, and press "It
       crashed" or "It did not crash".
    3. The manager switches half back on, then half of the guilty half, and
       so on. For 80 mods that is about ten starts of the game.
    4. At the end everything is back the way it was and only the culprit
       stays off. A last test with everything on except the culprit guards
       against a wrong result.
  Mods that need each other are tested together. Add-on files next to
  witcher3.exe (ASI plug-ins, ReShade and its add-ons, stand-in DLLs such as
  dinput8.dll or dxgi.dll) can be part of the search: while off, such a file
  is renamed to end in .disabled, and gets its name back at the end. The
  game's own files are left alone. The search survives closing the manager.
  "Stop and put everything back" ends it at any point.
  While half of the mods are off the game may warn about missing or outdated
  mods. That is expected: only a crash counts.

  "Report for Claude" writes everything the manager knows as one ready
  request: the crash, what changed, every mod with its version and dates,
  the add-on files, what Health found. Copy it into a chat with Claude (or
  any assistant, or a forum post). "Make a help package" saves a zip with
  that report plus the crash logs, your three settings files, the manager's
  log and every script your mods replace next to the game's own version.
  Your Windows user name is taken out of the report and the logs. The
  manager sends nothing anywhere: you decide what to do with the text and
  the zip.


NEWER VERSIONS OF YOUR MODS

  Once a day, and whenever you press "Check for updates" on the Mods page,
  the manager asks Nexus Mods which files are on the pages of your mods. A
  mod with a newer file is marked UPDATE, and the Updates filter shows only
  those. Your version and the new one are shown side by side (5.01 -> 5.02).
  Click the mod to open the download. Installing the new download replaces
  the old one (which goes to the trash).

  The manager looks for the file you installed in the page's list and then
  for a newer upload of that same file, so a page with several editions
  does not confuse it. When the file cannot be told, the version numbers
  are compared, and those are typed in by hand: "Skip this version" silences
  a wrong or unwanted one. A mod without a linked page, or one whose version
  is not known, cannot be compared. Mods from the game's own Mods menu are
  updated by the game.
  Settings has a switch for the daily check.


PICTURES AND MOD PAGES

  Each mod is looked up on Nexus Mods for its name, description and picture.
  A page is only used when it is backed by the mod's own files: the download
  the manager installed it from, or an upload on that page that holds the
  same files at the same sizes. A name alone is never enough, because many
  mods share one. Mods without a match get a drawn title card. A mod's
  details say why its page was linked; "Not the right page?" lets you pick
  the page yourself, paste its link, or remove it. You can also use a
  picture of your own.

  What is sent: the name of each of the mod's folders with the names and
  sizes of up to five files in it, the mod's name, the number in the
  download's file name, and the download's checksum. An update check sends
  the page numbers of your mods. No account is needed.
  Settings has a switch to turn look-ups off. This is the only thing the
  manager uses the internet for.


WHAT THE MANAGER CHANGES ON YOUR PC

  In the game folder
    Mods\                    installs mod folders; a disabled mod's folder gets
                             a ~ in front of its name
    dlc\                     installs DLC folders; a disabled one has its files
                             renamed to end in .disabled
    bin\config\r4game\user_config_matrix\pc\
                             adds a mod's settings page (an .xml file)
    bin\x64_dx12\ (or x64)   only during a crash search: add-on files are
                             renamed to end in .disabled and back
    _ModManager\             the trash: removed and replaced mods wait here
                             until you delete them in Settings
  In Documents\The Witcher 3
    mods.settings            load order, and which mods are switched off
    input.settings           key bindings a mod needs are added at the end;
                             keys you already set are never changed
    dx12user.settings        only the "mods are switched on" lines, and only
                             when you press Turn mods on
    A dated copy of a file is kept before each change (see below).
  In %LOCALAPPDATA%\ModManagerRemastered
    its own list, downloaded pictures, backups of the files above, copies of
    the game's scripts your mods replace (originals\), reports and help
    packages (reports\), a log and the window's own browser profile

  It never touches saves, the game's own files or the mods' contents. It
  starts the game only when you press Launch game or, in a crash search,
  Start the game.


THINGS IT DOES NOT DO

  It does not merge script conflicts itself. It finds them, explains which
  mods collide on which file, and opens Script Merger.
  It does not rewrite a mod's scripts for a new game patch. It finds the
  ones that are outdated, switches them off if they would stop the game, and
  puts the files an update needs into the help package.
  It cannot switch mods that came from the game's own Mods menu. If a crash
  search ends with "Not one of these", those are among what is left.
  It does not download mods for you.


IF SOMETHING GOES WRONG

  Nothing opens       Start "Mod Manager.bat" again. If a message box names
                      a crash log, that file says why.
  It opens as a tab   Microsoft Edge was not found, so the default browser
                      is used. It works the same.
  No pictures         Check Settings > "Look mods up on Nexus Mods" and your
                      connection, then press "Look everything up again".
  .7z or .rar fails   Check that the tools folder still sits next to the app
                      folder. A password-protected download has to be
                      unpacked by hand first; then install the folder.
  Mods are off after  A crash search is still open. Crashes > "Stop and put
  a crash search      everything back" restores every mod and add-on file.
  No crash is shown   Without W3CrashFix the page depends on Windows' crash
                      records; "Look again" reads them once more. A game
                      that freezes or is closed by hand leaves no record.
  A log is kept in %LOCALAPPDATA%\ModManagerRemastered\logs\manager.log
  (Settings > Open the data folder).


REMOVING THE MANAGER

  Stop a crash search first if one is open (Crashes > "Stop and put
  everything back"). Then delete this folder and
  %LOCALAPPDATA%\ModManagerRemastered. Empty the trash in Settings first, or
  delete the _ModManager folder in the game folder. Your mods stay as they
  are.


ABOUT

  A fan-made tool. Not made, endorsed or supported by CD PROJEKT RED or
  Nexus Mods. The Witcher is a trademark of CD PROJEKT S.A.
  W3CrashFix and Script Merger are separate mods by their own authors; the
  manager reads the first one's report and opens the second.
  Bundled software and fonts are listed in the licenses folder.
