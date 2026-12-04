#!/usr/bin/env python3
"""Package stock DH1 content and its matching Portable runtime overlay."""
import argparse
import csv
from contextlib import contextmanager, ExitStack
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

import avs_util  # Load before avs_fs, which shares its utility module.
from artifact_checksums import write_checksums
from av_base_tree import ignored_name
from avs_fs import build_pfs, calculate_pfs_partitions
from avs_image_update import amiga_component, digest, image_lock, make_script, metadata as amiga_metadata
from package_distros import compress_xz, timed_stage

BUILD = Path(__file__).resolve().parent
REPO = BUILD.parent
FILENAME_SIZE = 107
# The bundled PFS3 handler reserves one byte in the configured filename size.
MAX_FILENAME_BYTES = FILENAME_SIZE - 1
PROFILES = ('AVS', 'AVS-MedRes')
WHDLOAD = re.compile(rb'\$VER: WHDLoad \d+\.\d+[^\x00\r\n]*')


def native_path(root, relative):
    for name in relative.split('/'):
        if not root.is_dir():
            return None
        matches = [path for path in root.iterdir() if path.name.casefold() == name.casefold()]
        if len(matches) > 1:
            raise ValueError(f'Ambiguous runtime source: {root / name}')
        if not matches:
            return None
        root = matches[0]
    return root if root.is_file() else None


def is_overlay_member(destination):
    return (not destination.startswith('Runtime/Devs/Kickstarts/')
            or destination.endswith('.RTB'))


def runtime_files(workspace, *, include_kickstart_roms=True):
    with (BUILD / 'portable-runtime.tsv').open(newline='') as manifest:
        for row in csv.DictReader(manifest, delimiter='\t'):
            spec = row['source']
            destination = row['destination']
            if not include_kickstart_roms and not is_overlay_member(destination):
                continue
            source = None
            version = None
            if spec.startswith('portable/'):
                source = BUILD / spec
            elif spec.startswith('repo/'):
                source = REPO / spec.removeprefix('repo/')
            else:
                for candidate in spec.removeprefix('DH0/').split('|'):
                    source = native_path(workspace / 'DH0', candidate)
                    if source is None:
                        continue
                    if destination == 'Runtime/WHDLoad/WHDLoad':
                        match = WHDLOAD.search(source.read_bytes())
                        if not match:
                            source = None
                            continue
                        version = match[0].decode('ascii', errors='replace')
                    break
            if source is None or not source.is_file():
                raise ValueError(f'Missing required provider for {destination}: {spec}')
            sidecar = source.with_name(source.name + '.uaem')
            metadata = sidecar.read_text(encoding='utf-8') if sidecar.is_file() else None
            if metadata and metadata.split(maxsplit=1)[0].lower() != row['protection']:
                raise ValueError(f'Unexpected Amiga protection bits: {source}')
            if not metadata and spec.startswith('DH0/') and row['protection'] != '----rwed':
                raise ValueError(f'Missing required Amiga metadata: {source}')
            yield source, destination, metadata or f"{row['protection']} 2020-02-02 22:22:22.00", version


def validate_names(content):
    count = 0
    for directory, drawers, files in os.walk(content):
        drawers[:] = [name for name in drawers if not ignored_name(name)]
        seen = set()
        for name in drawers + [name for name in files if not ignored_name(name) and not name.endswith('.uaem')]:
            decoded = amiga_component(name)
            if (any(ord(char) > 255 or char in "/:\0" for char in decoded)
                    or len(decoded) > MAX_FILENAME_BYTES or decoded.casefold() in seen):
                raise ValueError(f'Unsupported or colliding Amiga name: {Path(directory) / name}')
            seen.add(decoded.casefold())
            count += 1
    return count


@contextmanager
def assemble(workspace, content, archive_members):
    for name in PROFILES:
        if not (content / name / 'AVSMenu').is_file():
            raise ValueError(f'Missing stock launcher profile: {name}')
    files = list(runtime_files(workspace))
    added_roots = {name.split('/')[0].casefold() for _, name, _, _ in files}
    for path in content.iterdir():
        if amiga_component(path.name.removesuffix('.uaem')).casefold() in added_roots:
            raise ValueError(f'Portable payload would overwrite stock entry: {path}')

    # Move only the small overlay into the prepared tree for sizing and copying.
    # Restore it to scratch afterwards so the stock stage can be reused.
    with TemporaryDirectory(prefix='.portable-runtime-', dir=workspace) as temp:
        image_members = Path(temp)
        resolved = []
        for source, name, metadata, version in files:
            destination = image_members / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            sidecar = destination.with_name(destination.name + '.uaem')
            sidecar.write_text(metadata, encoding='utf-8')
            protection, comment = amiga_metadata(destination)
            if is_overlay_member(name):
                member = archive_members / name
                member.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(destination, member)
                shutil.copy2(sidecar, member.with_name(member.name + '.uaem'))
            resolved.append({
                'path': name, 'source': str(source), 'sha256': digest(source),
                'bytes': source.stat().st_size, 'protection': protection.lower(), 'comment': comment,
                **({'version': version} if version else {}),
            })
        moved = []
        try:
            for root in list(image_members.iterdir()):
                root.rename(content / root.name)
                moved.append(root)
            yield resolved
        finally:
            for root in moved:
                (content / root.name).rename(root)


@contextmanager
def native_job_lease():
    directory = os.environ.get('AV_HARNESS_LOCK_DIR')
    if not directory:
        yield
        return
    lock = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield
    finally:
        os.close(lock)


def clone(workspace, image, device, volume, emulator, kickstart, *, archive_members=None):
    cloner = REPO / 'data/cloner'
    shutil.copyfile(cloner / 'boot.adf', workspace / 'boot.adf')
    config = (cloner / 'template.uae').read_text()
    config = config.replace('$AVSTEMP', str(workspace)).replace('$KICKSTART_ROM', str(kickstart))
    config = config.replace('$AVSCONTENT', os.environ.get('AVSCONTENT', '').strip('"'))
    (workspace / 'cfg.uae').write_text(config)
    (workspace / 'cloner-temp').mkdir(exist_ok=True)
    wait_command = native_path(workspace / 'DH0', 'C/Wait')
    if not wait_command:
        raise ValueError('Staged DH0:C/Wait is required to flush PFS writes')
    shutil.copyfile(wait_command, workspace / 'image-update-wait')
    archive_commands = []
    if archive_members is not None:
        lha = native_path(workspace / 'DH0', 'C/lha')
        if lha is None:
            raise ValueError('Staged DH0:C/lha is required to create the Portable overlay')
        lha_command = archive_members.parent / 'lha'
        shutil.copyfile(lha, lha_command)
        native_lha = 'tmp:' + lha_command.relative_to(workspace).as_posix()
        native_members = 'tmp:' + archive_members.relative_to(workspace).as_posix()
        native_archive = native_lha.rsplit('/', 1)[0] + '/overlay.lha'
        # The minimal cloner boot has no ENV: assign. LhA uses it for defaults.
        archive_commands = [
            'Assign ENV: RAM:',
            f'{native_lha} -a -z -H2 -r a {native_archive} {native_members}/',
            f'{native_lha} t {native_archive}',
        ]
    token = uuid4().hex
    script = make_script([(device, 0)], [], [device], True, token,
                         volume_names={device: volume}, source_volumes={device: 'DH1'},
                         filename_size=FILENAME_SIZE, before_format=archive_commands)
    (workspace / 'clone').write_text(script, encoding='latin-1')
    (workspace / 'clone.uaem').write_text('-s--rwed 2020-02-02 22:22:22.00')
    status = workspace / 'image-update.status'
    status.unlink(missing_ok=True)
    log = workspace / 'amiberry-portable.log'
    (workspace / 'target.hdf').symlink_to(image)
    try:
        with native_job_lease(), log.open('w') as output:
            result = subprocess.run([emulator, '-f', str(workspace / 'cfg.uae')],
                                    stdout=output, stderr=subprocess.STDOUT)
        if result.returncode or not status.is_file() or status.read_text().strip() != 'OK ' + token:
            raise ValueError(f'Amiberry did not confirm Portable clone; see {log} and image-update-command.log')
    finally:
        (workspace / 'target.hdf').unlink()


def verify_rdb(image, device, cylinders):
    raw = subprocess.check_output(['rdbtool', '-r', str(image), 'json'], text=True)
    disk = json.loads(raw)
    rdb = disk['rdb']
    parts, drivers = rdb['partitions'], rdb['filesystems']
    if len(parts) != 1 or len(drivers) != 1:
        raise ValueError('Portable image must contain one partition and one filesystem driver')
    part, driver = parts[0], drivers[0]
    env, physical = part['dos_env'], rdb['physical_drive']
    # rdbtool can guess a different raw CHS factorization for larger files.
    # The stored RDB geometry controls how AmigaOS addresses this partition.
    geometry = {'block_bytes': disk['blkdev']['block_bytes'], 'cylinders': physical['cyls'],
                'heads': physical['heads'], 'sectors': physical['secs']}
    expected_bytes = (cylinders + 2) * 16 * 63 * 512
    if (part['name'] != device or part['bootable'] or not part['automount']
            or env['dos_type_str'] != 'PDS3' or driver['dostype_str'] != 'PDS3'
            or geometry != {'block_bytes': 512, 'cylinders': cylinders + 2, 'heads': 16, 'sectors': 63}
            or env['low_cyl'] != 1 or env['high_cyl'] != cylinders
            or image.stat().st_size != expected_bytes):
        raise ValueError(f'Unexpected Portable RDB layout: {image}')
    return {'geometry': geometry, 'partition': part, 'driver_version': driver['version']}


def artifact_names(name, compress):
    artifacts = [name, Path(name).with_suffix('.lha').name]
    if compress:
        artifacts.append(name + '.xz')
    return [name + '.build.json', *(artifact + suffix for artifact in artifacts
            for suffix in ('.sha256.txt', '.md5.txt')), *artifacts]


def publish(candidate, output, names):
    published = []
    try:
        for name in names:
            source, destination = candidate / name, output / name
            with source.open('rb') as stream:
                os.fsync(stream.fileno())
            os.link(source, destination)
            published.append(destination)
    except OSError:
        for destination in published:
            destination.unlink()
        raise


def build(args):
    if not args.kickstart.is_file() or args.kickstart.stat().st_size == 0:
        raise ValueError(f'Missing build Kickstart: {args.kickstart}')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', args.version):
        raise ValueError(f'Invalid release version: {args.version!r}')
    name = f'AmigaVision-Portable-{args.variant}-{args.version}.hdf'
    device, volume = f'AVP{args.variant}', f'AmigaVision {args.variant}'
    with image_lock(args.output / name, directory=args.output / '.locks' / name):
        package_image(args, name, device, volume)


def package_image(args, name, device, volume):
    names = artifact_names(name, args.xz)
    for filename in names:
        path = args.output / filename
        if path.exists() or path.is_symlink():
            raise FileExistsError(f'Output already exists: {path}')
    content = args.workspace / 'DH1'
    state_path = args.workspace / '.workspace-state.json'
    state = json.loads(state_path.read_text()) if state_path.is_file() else {}
    profile = 'ecs' if args.variant == 'ECS' else 'any'
    if state.get('prepared_profile') != profile:
        raise ValueError(f'Missing matching stock preparation for {args.variant}: {args.workspace}')
    with TemporaryDirectory(prefix='.portable-', dir=args.output) as temp:
        candidate = Path(temp)
        image = candidate / name
        archive = image.with_suffix('.lha')
        with ExitStack() as assembly:
            overlay = Path(assembly.enter_context(
                TemporaryDirectory(prefix='portable-overlay-', dir=args.workspace)))
            members = overlay / 'members'
            with timed_stage('Portable runtime assembly and sizing'):
                runtime = assembly.enter_context(assemble(args.workspace, content, members))
                count = validate_names(content)
                partitions = calculate_pfs_partitions(str(args.workspace), content_device=device)
            with timed_stage('Portable RDB creation'):
                build_pfs(str(image), str(args.workspace), True, list(partitions), first_bootable=False)
            disk = image.stat()
            if disk.st_size - disk.st_blocks * 512 > shutil.disk_usage(candidate).free:
                raise ValueError(f'Insufficient space for {disk.st_size:,}-byte image in {args.output}')
            with timed_stage('Portable guest format, clone and overlay'):
                clone(args.workspace, image, device, volume, args.amiberry, args.kickstart,
                      archive_members=members)
                shutil.copyfile(overlay / 'overlay.lha', archive)
                lha_sha256 = digest(overlay / 'lha')
            with timed_stage('Portable RDB validation'):
                rdb = verify_rdb(image, device, partitions[0][1])
        with timed_stage('Portable image checksums'):
            checksums = write_checksums(image)
        overlay_checksums = write_checksums(archive)
        compressed_checksums = None
        if args.xz:
            compressed = candidate / (name + '.xz')
            compress_xz(image, compressed, 'xz', preset=args.xz_preset)
            compressed_checksums = write_checksums(compressed)
        provenance = {
            'revision': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=REPO, text=True).strip(),
            'variant': args.variant, 'version': args.version, 'workspace': str(args.workspace),
            'content_source': os.environ.get('AVSCONTENT'),
            'base_source': state.get('base_hdf'),
            'base_fingerprint': state.get('base_hdf_cache_dir'),
            'preparation_arguments': state['preparation_arguments'],
            'selected_catalogue_entries': len(state.get('archive_entries', {})),
            'selected_archive_state': state.get('archive_tree_cache_key'),
            'amiberry': args.amiberry,
            'device': device, 'volume': volume, 'filename_size': FILENAME_SIZE,
            'max_filename_bytes': MAX_FILENAME_BYTES,
            'partition_cylinders': partitions[0][1], 'image_bytes': image.stat().st_size,
            'payload_entries': count, 'profiles': {p: digest(content / p / 'AVSMenu') for p in PROFILES},
            'catalogue_sha256': digest(REPO / 'data/db/titles.csv'),
            'filesystem_sha256': digest(REPO / 'data/pfs3/pfs3.bin'),
            'rdb': rdb, 'runtime': runtime, 'checksums': checksums,
            'overlay': {
                'file': archive.name, 'bytes': archive.stat().st_size,
                'lha_sha256': lha_sha256, 'checksums': overlay_checksums,
                'members': [entry['path'] for entry in runtime if is_overlay_member(entry['path'])],
                'excluded_raw_rom_paths': [entry['path'] for entry in runtime
                                           if not is_overlay_member(entry['path'])],
            },
            **({'xz_checksums': compressed_checksums} if compressed_checksums is not None else {}),
        }
        (candidate / (name + '.build.json')).write_text(json.dumps(provenance, indent=2) + '\n')
        with timed_stage('Portable output publication'):
            publish(candidate, args.output, names)
    print(args.output / name, flush=True)
    print(args.output / Path(name).with_suffix('.lha').name, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', required=True, choices=('ECS', 'AGA'))
    parser.add_argument('--workspace', required=True, type=lambda value: Path(value).resolve())
    parser.add_argument('--output', required=True, type=lambda value: Path(value).resolve())
    parser.add_argument('--version', required=True)
    parser.add_argument('--amiberry', required=True)
    parser.add_argument('--kickstart', required=True, type=lambda value: Path(value).resolve())
    parser.add_argument('--xz', action='store_true')
    parser.add_argument('--xz-preset', type=int, choices=range(10), default=1)
    args = parser.parse_args()
    try:
        build(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Portable build failed: {error}\n')


if __name__ == '__main__':
    main()
