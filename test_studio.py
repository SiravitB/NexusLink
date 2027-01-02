import unittest
from unittest.mock import patch
import io
import main, studio

class StudioTests(unittest.TestCase):
    def test_level(self):
        self.assertEqual(studio.db(0),-60)
        self.assertAlmostEqual(studio.db(16384),-6.02,2)
    def test_updates(self):
        with patch('urllib.request.urlopen',return_value=io.BytesIO(b'{"tag_name":"v1.10.0"}')):
            self.assertGreater(studio.latest(),studio.version('1.8.0'))
        with self.assertRaises(ValueError):studio.version('1.9.0-beta')
    def test_controller(self):
        s=main.Session()
        s.enabled=True
        from unittest.mock import Mock
        s.xbox=Mock()
        s.update('WASD JKLEQRTUV|255,100,-32000,0,0,20')
        self.assertEqual(s.pad_state,(0xf3ff,255,100,-32000,0,0,20))
        s.update('')
        self.assertEqual(s.pad_state,(0,)*7)
        self.assertEqual(s.tested.bit_count(),14)
