import unittest
import numpy as np
from loopback import measure

class SignalTest(unittest.TestCase):
    def test_pcm(self):
        rng=np.random.default_rng(471)
        rate=48000
        def chunks(data,ch,offset=0):
            return [(offset+i/rate,np.repeat(data[i:i+480],ch).astype('<i2').tobytes()) for i in range(0,len(data),480)]
        x=rng.normal(0,2000,rate)
        sent=chunks(x,1)
        for ms in (10,46,150,345):
            d=ms/1000
            self.assertAlmostEqual(measure(sent,chunks(x[24000:]*.3,2,.5+d),rate),ms)
        self.assertIsNone(measure(sent,chunks(np.zeros(24000),2,.5),rate))
        self.assertIsNone(measure(sent,chunks(rng.normal(0,2000,24000),2,.5),rate))
        tone=np.sin(np.arange(rate)*2*np.pi*800/rate)*5000
        self.assertIsNone(measure(chunks(tone,1),chunks(tone[24000:],2,.54),rate))


class PreviewTest(unittest.TestCase):
    def test_preview(self):
        from loopback import Loopback
        loop=Loopback(48000)
        block=np.array([2000,-4000,8000,-6000],dtype='<i2').tobytes()
        loop.capture(block,2,None,None)
        self.assertFalse(loop.preview)
        loop.headphones=True
        loop.capture(block,2,None,None)
        out=bytearray(12)
        loop.play(out,3,None,None)
        self.assertEqual(out,bytes(12))
        loop.ready=True
        loop.play(out,3,None,None)
        self.assertEqual(np.frombuffer(out,'<i2').tolist(),[1000,-2000,4000,-3000,0,0])
        self.assertFalse(loop.preview)

if __name__=='__main__': unittest.main()
