AmigaVision - conventional host installation
============================================

Requirements
------------
* Normally initialised AmigaOS 3.0 (V39) or later, with Installer 43.3
  or compatible available as C:Installer. Use 43.3 on a 68000.
* The IconX command supplied with Workbench, available as C:IconX.
* Your own Workbench libraries, including diskfont.library and
  lowlevel.library, and active NTSC monitor modes from your OS.
* Matching mounted ECS or AGA content with AVS, AVS-MedRes and WHD.
  The host must be able to mount and read the content filesystem.
* Writable persistent Favourites storage with soft links and filename
  components of at least 37 bytes for current Favourite assets. Older
  FFS lacks the full filename range. Modern long-filename FFS variants
  and suitably configured PFS3 can meet these requirements.
* Data:, WHD0:, AVS: and AGS: available for the new setup.
* S:Startup-Sequence already executes S:User-Startup on boot.

Extract the matching LhA with native LhA. Open Install AmigaVision in
Workbench and select Intermediate. Select the small setup drawer
(default SYS:AmigaVision), then select the existing content root
and a persistent Favourites drawer if WHDSaves: is not already mapped.
You can choose Pretend in the native Installer. Keep the transcript.
WHDLoad still uses its effective SavePath and SaveDir, including
title-specific settings. Installer leaves filesystem settings alone.

Installer adds missing conventional host components and preserves
existing shared files, working WHDLoad wrappers and preferences.
It offers the matched upstream standalone WHDLoad when needed. If
Which WHDLoad shows one on your command path outside C:, choose Keep.
An incomplete existing AmigaVision font family must be resolved as
a set before setup. Keep the existing host components if in doubt.

For AVSVMode and AVS/mod_play_disabled, the archived setting takes
precedence. Installer preserves an active-only value across reboot.

After installation, reboot with the setup, content and save volumes
mounted. Open AmigaVision in the selected setup drawer to start the
stock launcher. Use
Workbench Icons > Leave Out if you want this icon on the desktop.
Use Exit to Workbench for a normal exit. See AmigaVision.guide for
save routing, video settings, reruns and manual backout.
