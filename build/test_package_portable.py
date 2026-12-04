import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import avs_util
import avs_fs
from avs_image_update import image_lock, make_script
from avs_imager import extract_entry
from package_portable import assemble, build, publish, runtime_files, validate_names, verify_rdb


class PortableBuildTests(unittest.TestCase):
    def test_stock_and_portable_clone_scripts(self):
        stock = make_script([('DH0', 1), ('DH1', 1)], [], ['DH0', 'DH1'], True, 'stock')
        self.assertIn('drive DH0: name "Amiga" quick noicons filenamesize=96', stock)
        self.assertIn('Copy >tmp:image-update-command.log tmp:DH1/#? DH1: ALL CLONE', stock)
        portable = make_script([('AVPECS', 1)], [], ['AVPECS'], True, 'portable',
                               volume_names={'AVPECS': 'AmigaVision ECS'},
                               source_volumes={'AVPECS': 'DH1'}, filename_size=107)
        self.assertIn('drive AVPECS: name "AmigaVision ECS" quick noicons filenamesize=107', portable)
        self.assertIn('Copy >tmp:image-update-command.log tmp:DH1/#? AVPECS: ALL CLONE', portable)
        self.assertLess(portable.index('image-update-wait'), portable.index('OK portable'))

    def test_content_only_sizing_beyond_32_bit_range(self):
        with TemporaryDirectory() as root:
            (Path(root) / 'DH0').mkdir()
            (Path(root) / 'DH1').mkdir()
            with patch.object(avs_util, 'get_dir_size', return_value=16_000_000_000) as size:
                parts = avs_fs.calculate_pfs_partitions(str(root), content_device='AVPAGA')
            size.assert_called_once_with(str(Path(root) / 'DH1'), 512)
            self.assertEqual(parts, [('AVPAGA', 32638)])

    def test_rdb_validation_uses_stored_geometry_over_raw_geometry_guess(self):
        with TemporaryDirectory() as root:
            image = Path(root) / 'layout.hdf'
            cylinders = 3732
            with image.open('wb') as stream:
                stream.truncate((cylinders + 2) * 16 * 63 * 512)
            raw = {
                'blkdev': {'block_bytes': 512, 'cylinders': 933, 'heads': 64, 'sectors': 63},
                'rdb': {
                    'physical_drive': {'cyls': cylinders + 2, 'heads': 16, 'secs': 63},
                    'partitions': [{'name': 'AVPECS', 'bootable': False, 'automount': True,
                                    'dos_env': {'dos_type_str': 'PDS3', 'low_cyl': 1,
                                                'high_cyl': cylinders}}],
                    'filesystems': [{'dostype_str': 'PDS3', 'version': '19.2'}],
                },
            }
            with patch('package_portable.subprocess.check_output', return_value=json.dumps(raw)):
                self.assertEqual(verify_rdb(image, 'AVPECS', cylinders)['geometry']['heads'], 16)
                raw['rdb']['physical_drive']['heads'] = 64
                with patch('package_portable.subprocess.check_output', return_value=json.dumps(raw)):
                    with self.assertRaisesRegex(ValueError, 'Unexpected Portable RDB layout'):
                        verify_rdb(image, 'AVPECS', cylinders)

    def test_name_preflight_distinguishes_encoded_names_and_rejects_overflow(self):
        with TemporaryDirectory() as root:
            content = Path(root)
            (content / 'Encoded%3fName').touch()
            (content / 'Encoded%253fName').touch()
            (content / ('a' * 105 + '1')).touch()
            (content / ('a' * 105 + '2')).touch()
            self.assertEqual(validate_names(content), 4)
            (content / ('a' * 105 + '1X')).touch()
            with self.assertRaisesRegex(ValueError, 'Unsupported or colliding Amiga name'):
                validate_names(content)

    def test_missing_profile_and_dependency(self):
        with TemporaryDirectory() as root:
            workspace = Path(root)
            content = workspace / 'DH1'
            content.mkdir()
            with self.assertRaisesRegex(ValueError, 'Missing stock launcher profile'):
                with assemble(workspace, content, workspace / 'members'):
                    self.fail('Missing profile accepted')
            with self.assertRaisesRegex(ValueError, 'Missing required provider'):
                list(runtime_files(workspace))

    def test_existing_output_refused_before_assembly(self):
        with TemporaryDirectory() as root:
            output = Path(root)
            rom = output / 'test.rom'
            rom.write_bytes(b'fixture')
            image = output / 'AmigaVision-Portable-ECS-test.hdf'
            image.write_bytes(b'previous image')
            args = SimpleNamespace(kickstart=rom, output=output, variant='ECS', version='test', xz=False)
            with self.assertRaisesRegex(FileExistsError, 'Output already exists'):
                build(args)
            self.assertEqual(image.read_bytes(), b'previous image')

    def test_archive_collision_refused_before_assembly(self):
        with TemporaryDirectory() as root:
            output = Path(root)
            rom = output / 'test.rom'
            rom.write_bytes(b'fixture')
            overlay = output / 'AmigaVision-Portable-AGA-test.lha'
            overlay.write_bytes(b'previous archive')
            args = SimpleNamespace(kickstart=rom, output=output, variant='AGA', version='test', xz=False)
            with self.assertRaisesRegex(FileExistsError, 'Output already exists'):
                build(args)
            self.assertEqual(overlay.read_bytes(), b'previous archive')

    def test_overlay_shares_resolved_metadata_and_excludes_raw_rom(self):
        with TemporaryDirectory() as root:
            workspace = Path(root)
            content, overlay = workspace / 'DH1', workspace / 'members'
            for profile in ('AVS', 'AVS-MedRes'):
                (content / profile).mkdir(parents=True)
                (content / profile / 'AVSMenu').touch()
            provider = workspace / 'provider'
            provider.write_bytes(b'fixture')
            rom = 'Runtime/Devs/Kickstarts/example'
            attributes = '----rwed 2020-02-02 22:22:22.00 Source comment'
            files = [(provider, name, attributes, None) for name in (rom, rom + '.RTB')]
            with patch('package_portable.runtime_files', return_value=iter(files)) as resolve:
                with assemble(workspace, content, overlay) as records:
                    self.assertEqual([entry['path'] for entry in records], [rom, rom + '.RTB'])
                    self.assertEqual(records[1]['comment'], 'Source comment')
                    self.assertTrue((content / rom).is_file())
                    self.assertFalse((overlay / rom).exists())
                    self.assertEqual((overlay / (rom + '.RTB')).read_bytes(), provider.read_bytes())
                    self.assertEqual((overlay / (rom + '.RTB.uaem')).read_text(), attributes)
                resolve.assert_called_once_with(workspace)
            self.assertFalse((content / 'Runtime').exists())

    def test_independent_copy_fallback_keeps_source_and_amiga_metadata(self):
        with TemporaryDirectory() as root:
            source, staged = Path(root) / 'source', Path(root) / 'staged'
            source.mkdir()
            sidecar = '.backdrop.uaem'
            (source / '.backdrop').write_text('Original')
            (source / sidecar).write_text('-s--rwed 2020-02-02 22:22:22.00 Comment')
            with patch.object(avs_util, 'clonefile_tree', return_value=False):
                avs_util.clone_tree(str(source), str(staged), independent=True)
            (staged / '.backdrop').write_text('Modified')
            self.assertEqual((source / '.backdrop').read_text(), 'Original')
            self.assertEqual((staged / sidecar).read_bytes(), (source / sidecar).read_bytes())

    def test_uncached_archive_fallback_preserves_other_archives_in_same_drawer(self):
        with TemporaryDirectory() as root:
            workspace = Path(root)
            dest = workspace / 'DH1/WHD/M/E'
            dest.mkdir(parents=True)
            (dest / 'existing').write_bytes(b'other archive')

            def extract_with_fallback(_archive, scratch):
                avs_util.rm_path(scratch)
                Path(scratch).mkdir()
                (Path(scratch) / 'new').write_bytes(b'native result')

            with (patch('avs_imager.get_archive_path', return_value='magazine.lha'),
                  patch('avs_imager.get_whd_dir', return_value=str(dest)),
                  patch('avs_imager.entry_is_notwhdl', return_value=True),
                  patch.object(avs_util, 'lha_extract', side_effect=extract_with_fallback)):
                extract_entry(workspace, {}, use_cache=False)
            self.assertEqual((dest / 'existing').read_bytes(), b'other archive')
            self.assertEqual((dest / 'new').read_bytes(), b'native result')
            self.assertFalse(list(workspace.glob('.archive-*')))

    def test_output_lock_refuses_second_packager(self):
        with TemporaryDirectory() as root:
            image = Path(root) / 'fixture.hdf'
            directory = Path(root) / '.locks' / image.name
            with image_lock(image, directory=directory):
                with self.assertRaisesRegex(ValueError, 'Another build'):
                    with image_lock(image, directory=directory):
                        self.fail('Concurrent packaging accepted')

    def test_publish_rolls_back_when_final_name_races(self):
        with TemporaryDirectory() as root:
            candidate, output = Path(root) / 'candidate', Path(root) / 'output'
            candidate.mkdir()
            output.mkdir()
            names = ['fixture.sha256', 'fixture.hdf']
            for name in names:
                (candidate / name).write_bytes(b'candidate')
            (output / 'fixture.hdf').write_bytes(b'existing')
            with self.assertRaises(FileExistsError):
                publish(candidate, output, names)
            self.assertEqual((output / 'fixture.hdf').read_bytes(), b'existing')
            self.assertFalse((output / 'fixture.sha256').exists())


if __name__ == '__main__':
    unittest.main()
