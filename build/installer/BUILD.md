# Build the native Installer

Run from the source checkout with the normal build Python environment and
Amiberry cloner. Use the same declared AV-Base and local Kickstart inputs
as the stock build. Select the intended ECS or AGA provider set.

```sh
pipenv run python build/package_installer.py \
  --edition ECS --base "${AVSBASE:-../AV-Base}" \
  --amiberry "$AMIBERRYBIN" --kickstart "$KICKSTART_ROM" \
  --output "${AVSDEST:-../AV-Output}/installer" --version 2026.12.04-dev
```

Repeat with `--edition AGA` and its matching AV-Base. As an alternative
to `--base`, use `--workspace` with a retained normal preparation for
that exact edition. The packager stages only DH0 providers. It creates
and tests a native level-2 LhA with Amiberry and publishes it together
with SHA-256, MD5 and a resolved member inventory. Use a fresh version
for another candidate. Set `AV_HARNESS_LOCK_DIR` to the shared native-job
lease directory when using a shared emulator test environment.

A missing provider diagnostic identifies the expected stock path.
Use a complete declared AV-Base and its tracked layer. The workbench
Installer 43.3 binary and the user's AmigaOS components and Kickstart
ROMs are runtime prerequisites supplied separately.

## Conventional destinations

| Provider | Destination | Behaviour |
| --- | --- | --- |
| Matching shared commands | C: | Preserve present providers. The script-protected stock avs-cd, avs-notify and setvmode keep their protection. |
| clear | C: | Installer-only AmigaDOS equivalent of the stock Startup-Sequence console alias. Eurochart 26 and 40 title scripts use it. |
| parm.library and ptreplay.library | LIBS: | Preserve present libraries. The owned drawer carries the ptreplay notice. |
| AmigaVision font and sizes 7 and 14 | FONTS: | Install the whole missing font family. An incomplete existing family requires manual resolution. |
| Verified standalone WHDLoad and edition prefs | C: and S: | Keep existing effective providers and preferences. The resolver supports a matched standalone C/WHDLoad.ori behind the existing upstream AGA wrapper. |
| Matching RTBs | DEVS:Kickstarts | Add missing RTBs. The host supplies title-required ROMs. |
| Stock vadjust-disabled.dat | SYS:Prefs/Presets/AmigaVision | Stock Options uses this absolute path. |
| Settings and defaults | ENVARC: | Preserve existing archived AVSVMode and AVS/mod_play_disabled, then prefer any active-only file over a packaged default. Only ECS supplies a music default. The AVS settings drawer and initial MiSTer overscale policy are retained. |
| Host NTSC monitor | DEVS:Monitors | On request, copy from this host's Storage and activate at reboot. |
| Startup scripts, installation record, documentation and project icon | Selected setup drawer, default SYS:AmigaVision | Own this drawer's setup files and the named User-Startup block. The block checks the setup volume before opening any path on it. IconX starts AVS:AVS from the stock Shell context. |

Random Game and Random Demo use pickfile and the stock RunQuiet scripts.
The separate stock avs-launch script serves the MiSTer boot queue, which
the conventional installation does not initialise. AmigaOS supplies
lowlevel.library, diskfont.library, native Shell commands and its
startup environment. The installer does not change filesystem settings.

The Workbench entry sets the Shell stack and current AVS: drawer before
starting stock AVS. This uses the same context as stock Startup-Sequence
and supports the stock launcher's in-session profile change.
