#!/usr/bin/env python3
"""Create a conventional-host Installer LhA from declared upstream providers."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from av_base_tree import stage_directory
from package_portable import (
    BUILD, REPO, amiga_metadata, digest, image_lock, make_script,
    native_job_lease, native_path, publish, runtime_files,
)
from artifact_checksums import write_checksums
from avs_util import clone_tree

INSTALLER = BUILD / "installer"
DEFAULT_MASK = "----rwed"
SCRIPT_MASK = "-s--rwed"
SHARED = {
    "C/avs-cd": "Files/C/avs-cd",
    "C/avs-notify": "Files/C/avs-notify",
    "C/avs-uname": "Files/C/avs-uname",
    "C/avs-vadjust": "Files/C/avs-vadjust",
    "C/killaga": "Files/C/killaga",
    "C/pickfile": "Files/C/pickfile",
    "C/setntsc": "Files/C/setntsc",
    "C/setpal": "Files/C/setpal",
    "C/setvmode": "Files/C/setvmode",
    "C/wbrun": "Files/C/wbrun",
    "Fonts/AmigaVision.font": "Files/Fonts/AmigaVision.font",
    "Fonts/AmigaVision/7": "Files/Fonts/AmigaVision/7",
    "Fonts/AmigaVision/14": "Files/Fonts/AmigaVision/14",
    "Libs/parm.library": "Files/LIBS/parm.library",
    "Libs/ptreplay.library": "Files/LIBS/ptreplay.library",
    "Libs/ptreplay.readme": "Installed/ptreplay.readme",
    "Prefs/Presets/AmigaVision/vadjust-disabled.dat": "Files/Presets/vadjust-disabled.dat",
    "S/WHDLoad.prefs": "Files/S/WHDLoad.prefs",
    "WHDLoad/WHDLoad": "Files/WHDLoad/WHDLoad",
}


def project_icon(default_tool, tooltypes):
    """Reuse the tracked artwork and set the Workbench Project's launch fields."""
    artwork = BUILD / "portable/AmigaVision Portable.info"
    raw = artwork.read_bytes()
    old_tool = b"\0\0\0\x08C:IconX\0"
    if raw.count(old_tool) != 1 or raw[:4] != b"\xe3\x10\0\x01":
        raise ValueError(f"Unrecognised stock project icon structure: {artwork}")

    def field(value):
        value = value.encode("ascii") + b"\0"
        return struct.pack(">I", len(value)) + value

    header = raw[:raw.index(old_tool)]
    return (header + field(default_tool) + struct.pack(">I", 4 * (1 + len(tooltypes)))
            + b"".join(field(value) for value in tooltypes))


def stage_members(stock, root, args):
    rows = []

    def add(source, name, metadata=DEFAULT_MASK, *, data=None, version=None):
        destination = root / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        if data is None:
            shutil.copyfile(source, destination)
        else:
            destination.write_bytes(data)
        if " " not in metadata:
            metadata += " 2020-02-02 22:22:22.00"
        destination.with_name(destination.name + ".uaem").write_text(metadata)
        protection, comment = amiga_metadata(destination)
        origin = source
        if args.base and (stock / "DH0") in source.parents:
            relative = source.relative_to(stock / "DH0").as_posix()
            layers = ("ECS", "Base") if args.edition == "ECS" else ("Base",)
            roots = [REPO / "configs/Layers" / layer / "DH0" for layer in layers]
            origin = next((candidate for base in [*roots, args.base]
                           if (candidate := native_path(base, relative)) is not None), source)
        rows.append(dict(path=name, source=str(origin), sha256=digest(destination),
                         protection=protection.lower(), comment=comment,
                         **({"version": version} if version else {})))

    shared = set()
    for source, name, metadata, version in runtime_files(stock, include_kickstart_roms=False):
        if not name.startswith("Runtime/"):
            continue
        relative = name.removeprefix("Runtime/")
        destination = SHARED.get(relative)
        if relative.startswith("Devs/Kickstarts/"):
            destination = "Files/RTB/" + source.name
        elif destination:
            shared.add(relative)
        if destination:
            add(source, destination, metadata, version=version)
    if shared != set(SHARED):
        raise ValueError(f"Unresolved Installer providers: {sorted(set(SHARED) - shared)}")
    for name in ("AmigaVision", "AV-Startup", "AV-Assigns", "ReadMe.txt", "AmigaVision.guide"):
        add(INSTALLER / name, "Installed/" + name,
            SCRIPT_MASK if name.startswith("AV-") or name == "AmigaVision" else DEFAULT_MASK)
    add(INSTALLER / "ReadMe.txt", "ReadMe.txt")
    add(INSTALLER / "Install", "Install AmigaVision")
    add(INSTALLER / "clear", "Files/C/clear", SCRIPT_MASK)
    add(REPO / "configs/Layers/Base/DH0/Prefs/Env-Archive/AVSVMode", "Files/Defaults/AVSVMode")
    add(INSTALLER / "disable_vadjust", "Files/Defaults/disable_vadjust")
    if args.edition == "ECS":
        ecs_preferences = REPO / "configs/Layers/ECS/DH0/Prefs/Env-Archive/AVS"
        add(ecs_preferences / "mod_play_disabled", "Files/Defaults/mod_play_disabled")
    artwork = BUILD / "portable/AmigaVision Portable.info"
    add(artwork, "Install AmigaVision.info",
        data=project_icon("C:Installer", ("APPNAME=AmigaVision", "MINUSER=AVERAGE", "DEFUSER=AVERAGE")))
    add(artwork, "Installed/AmigaVision.info", data=project_icon("C:IconX", ("WINDOW=CON:0/50//140/AmigaVision/AUTO/CLOSE",
                                     "STACK=16384")))
    add(BUILD / "portable/AV-Portable.guide.info", "Installed/AmigaVision.guide.info")
    return rows


def native_archive(work, stock, args):
    cloner = REPO / "data/cloner"
    shutil.copyfile(cloner / "boot.adf", work / "boot.adf")
    config = (cloner / "template.uae").read_text()
    config = "\n".join(line for line in config.splitlines() if not line.startswith("uaehf0="))
    config = config.replace("$AVSTEMP", str(work)).replace("$KICKSTART_ROM", str(args.kickstart))
    config = config.replace("$AVSCONTENT", os.environ.get("AVSCONTENT", "").strip('"'))
    (work / "cfg.uae").write_text(config + "\n")
    (work / "cloner-temp").mkdir()
    for command, target in (("lha", "lha"), ("Wait", "image-update-wait")):
        source = native_path(stock / "DH0", "C/" + command)
        if source is None:
            raise ValueError(f"Missing native packaging command DH0:C/{command}")
        shutil.copyfile(source, work / target)
    token = uuid4().hex
    commands = ("Assign ENV: RAM:",
                "tmp:lha -a -z -H2 -r a tmp:package.lha tmp:members/",
                "tmp:lha t tmp:package.lha")
    (work / "clone").write_text(make_script([], [], [], True, token, before_format=commands))
    (work / "clone.uaem").write_text(SCRIPT_MASK + " 2020-02-02 22:22:22.00")
    with native_job_lease():
        result = subprocess.run([args.amiberry, "-f", str(work / "cfg.uae")], timeout=120)
    status = work / "image-update.status"
    if result.returncode or not status.is_file() or status.read_text().strip() != "OK " + token:
        log = work / "image-update-command.log"
        detail = log.read_text(encoding="latin-1").strip().splitlines() if log.is_file() else []
        suffix = f": {detail[-1]}" if detail else ""
        raise ValueError("Amiberry did not confirm native LhA creation and integrity" + suffix)
    return {
        "amiberry": {"path": str(args.amiberry), "sha256": digest(args.amiberry)},
        "kickstart": {"path": str(args.kickstart), "sha256": digest(args.kickstart)},
        "cloner_boot_sha256": digest(cloner / "boot.adf"),
        "native_lha_sha256": digest(work / "lha"),
    }


def build(args):
    if not args.kickstart.is_file() or not args.kickstart.stat().st_size:
        raise ValueError(f"Missing build Kickstart: {args.kickstart}")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", args.version):
        raise ValueError(f"Invalid release version: {args.version!r}")
    args.output.mkdir(parents=True, exist_ok=True)
    name = f"AmigaVision-Installer-{args.edition}-{args.version}.lha"
    sidecars = [name + suffix for suffix in (".build.json", ".md5.txt", ".sha256.txt")]
    with image_lock(args.output / name, directory=args.output / ".locks" / name):
        if any((args.output / item).exists() for item in [name, *sidecars]):
            raise ValueError(f"Installer output already exists: {args.output / name}")
        with TemporaryDirectory(prefix=".installer-", dir=args.output) as temp:
            work = Path(temp)
            stock = args.workspace or work / "stock"
            if args.base:
                stage_directory(args.base, stock / "DH0")
                layers = ["Base", "ECS"] if args.edition == "ECS" else ["Base"]
                for layer in layers:
                    clone_tree(str(REPO / "configs/Layers" / layer / "DH0"),
                               str(stock / "DH0"), independent=True)
            members = stage_members(stock, work / "members", args)
            tools = native_archive(work, stock, args)
            archive = work / name
            (work / "package.lha").rename(archive)
            result = dict(edition=args.edition, version=args.version, file=name,
                          revision=subprocess.check_output(
                              ["git", "-C", REPO, "rev-parse", "HEAD"], text=True).strip(),
                          base=str(args.base or args.workspace), checksums=write_checksums(archive),
                          tools=tools, members=members)
            (work / sidecars[0]).write_text(json.dumps(result, indent=2) + "\n")
            publish(work, args.output, [*sidecars, name])
    print(args.output / name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--base", type=Path, help="Native upstream AV-Base directory")
    source.add_argument("--workspace", type=Path, help="Matching edition's prepared work directory")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--edition", choices=("ECS", "AGA"), required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--kickstart", type=Path, required=True)
    parser.add_argument("--amiberry", type=Path, required=True)
    try:
        build(parser.parse_args())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Installer build: {error}\n")
