#!/usr/bin/env python3
"""Package the final stock AmigaVision ECS release as a Workbench data disk."""

import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from artifact_checksums import write_checksums
from avs_image_update import minimum_partitions
from package_distros import require_file, run_command

RUNTIME = Path(__file__).with_name("portable")
RELEASE = "2026.11.29"
SOURCE_NAME = f"AmigaVision-Amiga-ECS-{RELEASE}.img"
CYLINDER_BYTES = 16 * 63 * 512
RDB_CYLINDERS = 2
PARTITION = "AVP0"
VOLUME_NAME = "AmigaVision Portable"
CUSTOM_FILES = ("Launch AmigaVision", "Launch AmigaVision.info", "ReadMe.txt")
ADDITIONS = {*CUSTOM_FILES, "Runtime"}
KICKSTARTS = {
    name + suffix
    for name in ("kick31034.A1000", "kick31340.A1000", "kick33180.A500", "kick34005.A500",
                 "kick40063.A600", "kick40068.A1200", "kick40068.A4000")
    for suffix in ("", ".RTB")
}
HELPERS = {
    "C": ("S/avs-cd", "S/avs-notify", "S/setvmode",
          "C/avs-vadjust", "C/pickfile", "C/setpal", "C/setntsc"),
    "Fonts": ("Fonts/AmigaVision.font",),
    "Fonts/AmigaVision": ("Fonts/AmigaVision/7", "Fonts/AmigaVision/14"),
    "Libs": ("Libs/ptreplay.library", "Libs/ptreplay.readme"),
    "S": ("S/WHDLoad.prefs",),
}


def inventory(hst, path, recursive=True):
    command = [hst, "fs", "dir", path, "--format", "Json"]
    if recursive:
        command.append("--recursive")
    result = subprocess.run(command, check=True, capture_output=True)
    entries = {}
    for entry in json.loads(result.stdout)["entries"]:
        name = tuple(entry["relativePathComponents"])
        if name in entries:
            raise ValueError(f"Duplicate filesystem entry: {path}/{'/'.join(name)}")
        if entry["type"] not in (0, 1):
            raise ValueError(f"Unsupported entry type: {path}/{'/'.join(name)}")
        entries[name] = (entry["type"], entry["size"], entry["date"], entry["properties"])
    return entries


def stage_runtime(work):
    layout = work / "layout"
    runtime = layout / "Runtime"
    (runtime / "Devs/Kickstarts").mkdir(parents=True)
    for drawer in HELPERS:
        (runtime / drawer).mkdir(parents=True, exist_ok=True)
    for name in CUSTOM_FILES:
        shutil.copyfile(RUNTIME / name, layout / name)
    return layout


def partition_cylinders(content, helpers, layout):
    entries = {
        f"{PARTITION}/{'/'.join(name)}": {
            "type": "file" if info[0] == 1 else "dir", "size": info[1],
        }
        for name, info in (content | helpers).items()
    }
    for path in layout.rglob("*"):
        entries[f"{PARTITION}/{path.relative_to(layout).as_posix()}"] = {
            "type": "dir" if path.is_dir() else "file", "size": path.stat().st_size,
        }
    return minimum_partitions(entries, [(PARTITION, 0)])[0][1]


def check_inventory(expected, actual, label, allow_directory_dates=False):
    changed_dates = 0
    for name in sorted(expected.keys() | actual.keys()):
        source = expected.get(name)
        destination = actual.get(name)
        if source == destination:
            continue
        if (allow_directory_dates and source and destination and
                source[0] == destination[0] == 0 and
                source[:2] == destination[:2] and source[3] == destination[3]):
            changed_dates += 1
            continue
        raise ValueError(f"{label} differs at {'/'.join(name)}: "
                         f"source {source}, destination {destination}")
    return changed_dates


def verify_additions(actual, layout, stock_runtime):
    directories = {"Runtime", "Runtime/Devs", "Runtime/Devs/Kickstarts"}
    directories.update(f"Runtime/{drawer}" for drawer in HELPERS)
    staged = {Path(name).parts: layout / name for name in directories | set(CUSTOM_FILES)}
    added = {name for name in actual if name[0] in ADDITIONS}
    difference = added ^ (staged.keys() | stock_runtime.keys())
    if difference:
        raise ValueError(f"Portable inventory differs at {'/'.join(min(difference))}")
    check_inventory(stock_runtime, {name: actual[name] for name in stock_runtime}, "Stock DH0 runtime")
    for name, path in staged.items():
        kind, size, _, properties = actual[name]
        bits = 64 if name == ("Launch AmigaVision",) else 0
        is_file = len(name) == 1 and name[0] in CUSTOM_FILES
        if (kind != int(is_file) or size != (path.stat().st_size if is_file else 0)
                or int(properties["$ProtectionBits"]) != bits or properties["Comment"]):
            raise ValueError(f"Unexpected generated entry metadata: {'/'.join(name)}")


def verify_runtime_bytes(hst, partition, runtime_sources, work):
    # Small, unconditional read-back, independent of the full DH1 smoke check.
    def digest(image_path, target):
        hst("fs", "copy", image_path, target, "--quiet", "--skip-attributes", "--uaemetadata", "None")
        with target.open("rb") as file:
            value = hashlib.file_digest(file, "sha256").digest()
        target.unlink()
        return value

    scratch = work / "read-back"
    for name, source in runtime_sources.items():
        if digest(source, scratch) != digest(f"{partition}/{'/'.join(name)}", scratch):
            raise ValueError(f"Stock runtime bytes differ: {'/'.join(name)}")
    for name in CUSTOM_FILES:
        if hashlib.sha256((RUNTIME / name).read_bytes()).digest() != digest(f"{partition}/{name}", scratch):
            raise ValueError(f"Custom file bytes differ: {name}")


def verify_file_bytes(hst, source, destination, content, runtime_sources, layout, scratch):
    files = {name for name, entry in content.items() if entry[0] == 1}
    files.update(runtime_sources)
    staged_files = {path.relative_to(layout).parts: path for path in layout.rglob("*") if path.is_file()}
    files.update(staged_files)

    def extract(image_path, target):
        hst("fs", "copy", image_path, target, "--recursive", "--quiet",
            "--skip-attributes", "--uaemetadata", "None")

    def manifest(extraction, label):
        found = {path.relative_to(extraction).parts for path in extraction.rglob("*") if path.is_file()}
        if files != found:
            first = min(files ^ found)
            raise ValueError(f"{label} byte verification extraction differs at {'/'.join(first)}")
        hashes = {}
        for name in sorted(files):
            with extraction.joinpath(*name).open("rb") as file:
                hashes[name] = hashlib.file_digest(file, "sha256").digest()
        return hashes

    with TemporaryDirectory(prefix="portable-source-", dir=scratch) as temp:
        extraction = Path(temp)
        extract(source, extraction)
        for name, image_path in runtime_sources.items():
            target = extraction.joinpath(*name)
            target.parent.mkdir(parents=True, exist_ok=True)
            hst("fs", "copy", image_path, target, "--quiet", "--skip-attributes",
                "--uaemetadata", "None")
        for name, path in staged_files.items():
            target = extraction.joinpath(*name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        expected = manifest(extraction, "Source")

    with TemporaryDirectory(prefix="portable-destination-", dir=scratch) as temp:
        extraction = Path(temp)
        extract(destination, extraction)
        actual = manifest(extraction, "Destination")

    for name in sorted(files):
        if expected[name] != actual[name]:
            raise ValueError(f"File bytes differ at {'/'.join(name)}")
    print(f"Verified SHA-256 for {len(files):,} packaged files", flush=True)


def report_space(hdf, offset, partition_bytes):
    with hdf.open("rb") as disk:
        disk.seek(offset + 2 * 512)
        root = disk.read(512)
    # PFS3 root block fields. The free count excludes reserved metadata blocks.
    if root[:4] != b"PFS\x01" or struct.unpack_from(">I", root, 0x54)[0] * 512 != partition_bytes:
        raise ValueError("Unexpected Portable PFS root block or partition size")
    blocks_free, always_free = struct.unpack_from(">II", root, 0x44)
    free_bytes = (blocks_free - always_free) * 512
    if not 0 <= free_bytes <= partition_bytes:
        raise ValueError("Invalid Portable PFS free block count")
    print(f"HDF: {hdf.stat().st_size:,} bytes")
    print(f"PFS partition: {partition_bytes:,} bytes, "
          f"{partition_bytes - free_bytes:,} used (including metadata), {free_bytes:,} free")


def build(args):
    require_file(args.source, "final Amiga ECS image")
    if args.source.name != SOURCE_NAME:
        raise ValueError(f"Expected the final raw Amiga ECS image {SOURCE_NAME}")
    if args.output.exists():
        raise FileExistsError(f"Output already exists: {args.output}")

    release_sha = subprocess.check_output(
        ["git", "rev-parse", f"{RELEASE}^{{commit}}"], text=True,
        cwd=RUNTIME,
    ).strip()
    print(f"ECS input: {args.source}", flush=True)
    print(f"Upstream {RELEASE}: {release_sha}", flush=True)

    def hst(*command):
        run_command([args.hst_imager, *command])

    boot = f"{args.source}/rdb/DH0"
    content_path = f"{args.source}/rdb/DH1"
    print("Reading the stock DH1 inventory", flush=True)
    content = inventory(args.hst_imager, content_path)
    print(f"Read {len(content):,} stock DH1 entries", flush=True)
    if not {"AVS", "AVS-MedRes", "Music", "WHD"} <= {name[0] for name in content}:
        raise ValueError("Expected the stock ECS DH1 payload")
    if {name.casefold() for name in ADDITIONS} & {name[0].casefold() for name in content}:
        raise ValueError("The stock DH1 already uses a Portable root name")

    stock_runtime = {}
    runtime_sources = {}
    boot_entries = {}
    for drawer, files in HELPERS.items():
        for source_name in files:
            parent, name = source_name.rsplit("/", 1)
            if parent not in boot_entries:
                boot_entries[parent] = inventory(args.hst_imager, f"{boot}/{parent}", recursive=False)
            if (name,) not in boot_entries[parent]:
                raise ValueError(f"Stock runtime file missing: {boot}/{source_name}")
            destination = ("Runtime", *drawer.split("/"), name)
            stock_runtime[destination] = boot_entries[parent][(name,)]
            if stock_runtime[destination][0] != 1:
                raise ValueError(f"Expected stock file: {source_name}")
            if parent == "S":
                expected_bits = 0 if drawer == "S" else 64
                if int(stock_runtime[destination][3]["$ProtectionBits"]) != expected_bits:
                    raise ValueError(f"Unexpected stock file protection: {source_name}")
            runtime_sources[destination] = f"{boot}/{source_name}"
    kickstarts_path = f"{boot}/Devs/Kickstarts"
    kickstarts = inventory(args.hst_imager, kickstarts_path)
    if set(kickstarts) != {(name,) for name in KICKSTARTS}:
        raise ValueError("Unexpected stock Kickstarts inventory")
    for name, entry in kickstarts.items():
        destination = ("Runtime", "Devs", "Kickstarts", *name)
        stock_runtime[destination] = entry
        if entry[0] != 1:
            raise ValueError(f"Expected stock Kickstart file: {name}")
        runtime_sources[destination] = f"{kickstarts_path}/{'/'.join(name)}"

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".portable-ecs-", dir=args.output.parent) as temp:
        work = Path(temp)
        layout = stage_runtime(work)
        partition_bytes = partition_cylinders(content, stock_runtime, layout) * CYLINDER_BYTES
        hdf = work / args.output.name
        cylinders = RDB_CYLINDERS + partition_bytes // CYLINDER_BYTES
        driver = work / "pfs3aio"
        with hdf.open("wb") as disk:
            disk.truncate(cylinders * CYLINDER_BYTES)
        hst("rdb", "init", hdf, "-chs", f"{cylinders},16,63")
        hst("rdb", "fs", "export", args.source, "1", driver)
        hst("rdb", "fs", "add", hdf, driver, "PDS3")
        hst("rdb", "part", "add", hdf, PARTITION, "PDS3", str(partition_bytes),
            "--start-cylinder", str(RDB_CYLINDERS), "-bu", "128", "-mt", "0x1fe00", "-ma", "0x7ffffffe")
        hst("rdb", "part", "format", hdf, "1", VOLUME_NAME)

        partition = f"{hdf}/rdb/{PARTITION}"
        hst("fs", "copy", content_path, partition, "--recursive", "--quiet")
        hst("fs", "copy", layout, partition, "--recursive", "--quiet", "--uaemetadata", "None")
        for drawer, files in HELPERS.items():
            for name in files:
                hst("fs", "copy", f"{boot}/{name}", f"{partition}/Runtime/{drawer}", "--quiet")
        hst("fs", "copy", kickstarts_path, f"{partition}/Runtime/Devs/Kickstarts",
            "--recursive", "--quiet")
        hst("fs", "attrib", f"{partition}/Launch AmigaVision", "+s")

        actual = inventory(args.hst_imager, partition)
        changed_dates = check_inventory(
            content, {name: entry for name, entry in actual.items() if name[0] not in ADDITIONS},
            "Stock DH1", allow_directory_dates=args.smoke_test is not None,
        )
        print(f"Stock DH1 directories with changed dates: {changed_dates:,}", flush=True)
        verify_additions(actual, layout, stock_runtime)
        with TemporaryDirectory(dir=work) as readback:
            verify_runtime_bytes(hst, partition, runtime_sources, Path(readback))
        if args.smoke_test is not None:
            verify_file_bytes(hst, content_path, partition, content, runtime_sources, layout, args.smoke_test)
        report_space(hdf, RDB_CYLINDERS * CYLINDER_BYTES, partition_bytes)

        checksums = write_checksums(hdf)
        os.link(hdf, args.output)
        for name in checksums:
            suffix = f".{name}.txt"
            report = hdf.with_name(hdf.name + suffix)
            report.replace(args.output.with_name(args.output.name + suffix))
        print(f"SHA-256 {checksums['sha256']}  {args.output}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--output", type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--hst-imager", default="hst.imager")
    parser.add_argument("--smoke-test", type=Path, metavar="VERIFICATION_DIR",
                        help="permit directory date differences and verify file bytes in this scratch directory")
    args = parser.parse_args()
    try:
        build(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        if isinstance(error, subprocess.CalledProcessError):
            detail = error.stderr or error.stdout
            if detail:
                print(detail.decode(errors="replace").strip(), file=sys.stderr)
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
