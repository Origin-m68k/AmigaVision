AmigaVision Portable - AGA and ECS
=================================

Run the existing AmigaVision catalogue and application from your own
AmigaOS installation. If you do not already have a suitably configured
host, use a prebuilt bootable AmigaVision image instead.

Requirements
------------
- Intended minimum is a normally initialised AmigaOS 3.0 installation
  (Kickstart V39 or later). See the User Guide for tested configurations.
  Kickstart 2.04/2.05 (V37) or V38 may be tried with a warning; these
  configurations are unsupported and compatibility is not established.
- C:IconX for Workbench launch; lowlevel.library and diskfont.library.
- Safe access to the whole content volume and long filename support.
- Installed AND active NTSC monitor modes (DEVS:Monitors/NTSC).
- Free assign names: Data:, AVS:, AGS: and WHD0:.
- Matching High and Medium launcher profiles, WHD and Runtime drawers.

Getting started
---------------
1. Mount the content volume. For an overlay, extract the matching
   AmigaVision Portable files into the root of the existing content
   or its installation drawer, preserving Amiga protection bits.
2. Open the installation drawer in Workbench and double-click
   AmigaVision Portable. Use Icons > Leave Out for desktop access.
3. Choose Exit to Workbench in AmigaVision to end the session.

IMPORTANT: Saved games and favourites
-------------------------------------
Back up saves and favourites BEFORE replacing your content volume.
Bundled WHDLoad uses matching stock preferences when no host preferences
exist (SavePath=WHDSaves:). Existing host preferences are left unchanged;
check their SavePath setting, including when using a host WHDLoad.
Saves may still reside on the content volume or in title drawers.
Full Favourites support requires a writable long-name destination.
Portable checks it during launch and warns if it is unsuitable or
unverified. It keeps your selected destination and volume settings.
See the User Guide for destination choices and deliberate PFS3 maintenance.

Display integration
-------------------
Portable enables automatic per-game adjustment only for a detected
MiSTer with a configured, usable share and no host disable preference.
See the User Guide for explicit settings. For Copperline and Amiberry,
use the emulator's own scaling controls.

Help and recovery
-----------------
Open AV-Portable.guide in MultiView for the full User Guide.
On hosts without a guide viewer, read the guide in a text editor.
For problems, use the AV-Portable (Debug) icon and copy
RAM:AmigaVision-Portable.log plus any console errors before rebooting.
If cleanup is incomplete or a session is interrupted, confirm that
AmigaVision has stopped and reboot before relaunching. Do not remove
mounted media or change assigns during a session.

https://amiga.vision
