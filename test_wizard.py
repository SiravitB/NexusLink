import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import wizard as w

class WizardTests(unittest.TestCase):
    def test_modes(self):
        for mode,want in [('mic',(True,False)),('pad',(False,True)),
                          ('both',(True,True)),('keys',(False,False))]:
            self.assertEqual(tuple(w.needs(mode,key) for key in ['mic','pad']),want)

    def test_devices(self):
        a=dict(name='CABLE Input (VB-Audio Virtual Cable)',max_output_channels=2)
        b=dict(name='CABLE Output (VB-Audio Virtual Cable)',max_input_channels=2)
        self.assertEqual(w.cable_devices([a,b]),(a,b))
        self.assertEqual(w.cable_devices([dict(name='CABLE In 16ch')]),(None,None))
        self.assertEqual(w.cable_devices([a]),(a,None))

    def test_copy(self):
        with TemporaryDirectory() as tmp:
            src=Path(tmp)/'setup.exe'
            dest=Path(tmp)/'folder'/'test.exe'
            src.write_bytes(b'test')
            w.copy_app(src,dest)
            w.copy_app(src,dest)
            src.write_bytes(b'other')
            with self.assertRaises(FileExistsError):w.copy_app(src,dest)
            self.assertEqual(dest.read_bytes(),b'test')

    def test_local_driver_hash(self):
        with TemporaryDirectory() as tmp,patch.object(w,'APP',Path(tmp)/'NexusLink.exe'):
            for feature,(name,*_) in w.DRIVERS.items():
                self.assertIsNone(w.driver_file(feature))
                folder=Path(tmp)/'Drivers'
                folder.mkdir(exist_ok=True)
                (folder/name).write_bytes(b'changed')
                with self.assertRaises(ValueError):w.driver_file(feature)

if __name__=='__main__':unittest.main()
