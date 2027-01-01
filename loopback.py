"""Compare live PCM against CABLE Output. No audio is written to disk."""
from collections import deque
import time
import numpy as np
import sounddevice as sd


def measure(sent, returned, rate):
    if len(sent)<2 or len(returned)<2:
        return None
    n=rate//10
    x=np.frombuffer(b''.join(p for _,p in sent),'<i2').astype(float)
    y=np.frombuffer(b''.join(p for _,p in returned),'<i2')[::2].astype(float)
    if len(x)<n*3 or len(y)<n*2:
        return None
    # Take a recent voiced segment. Reject silence and ambiguous periodic matches.
    start=max(0,len(y)-rate//2)
    start=max(range(start,len(y)-n+1,n//2),key=lambda i:np.std(y[i:i+n]))
    ref=y[start:start+n].copy()
    ref-=ref.mean()
    if ref.std()<24:
        return None
    size=1<<(len(x)+n-1).bit_length()
    dot=np.fft.irfft(np.fft.rfft(x,size)*np.fft.rfft(ref[::-1],size),size)[n-1:len(x)]
    def rolling(z):
        v=np.cumsum(np.r_[0.,z])
        return v[n:]-v[:-n]
    energy=rolling(x*x)-rolling(x)**2/n
    score=dot/np.sqrt(np.maximum(energy,1)*np.sum(ref*ref))
    best=int(score.argmax())
    confidence=score[best]
    score[max(0,best-rate//200):best+rate//200+1]=0
    if confidence<.55 or score.max()>confidence*.94:
        return None
    def arrival(chunks,index,width):
        for stamp,data in chunks:
            index-=len(data)//width
            if index<0:
                return stamp
    delta=1000*(arrival(returned,start+n//2,4)-arrival(sent,best+n//2,2))
    return round(delta,1) if 0<delta<600 else None


class Loopback:
    def __init__(self,rate):
        self.rate=rate
        self.sent=deque(maxlen=1024)
        self.returned=deque(maxlen=512)
        self.reader=None
        self.failed=False
        self.headphones=None
        self.preview=bytearray()
        self.ready=False

    def listen(self,enable):
        if self.headphones is not None:
            self.headphones.close()
            self.headphones=None
        self.preview.clear()
        self.ready=False
        if not enable:return
        default=sd.query_devices(kind='output')
        name=default['name'].lower()
        if any(key in name for key in ('cable','vb-audio','voicemeeter','streaming microphone')):
            raise ValueError('เลือกหูฟังจริงเป็นเอาต์พุตหลักของ Windows แล้วเปิดโปรแกรมใหม่')
        device=next((d for d in sd.query_devices() if d['max_output_channels']>=2
                     and d['name'].lower().startswith(name)
                     and sd.query_hostapis(d['hostapi'])['name']=='Windows WASAPI'
                     and d['default_samplerate']==self.rate),default)
        self.headphones=sd.RawOutputStream(device=device['index'],channels=2,
            samplerate=self.rate,dtype='int16',latency='low',callback=self.play)
        self.headphones.start()
        return device['name']

    def play(self,out,frames,t,status):
        n=frames*4
        if not self.ready and len(self.preview)<max(n,int(self.rate*.08)):
            out[:]=bytes(n)
            return
        self.ready=len(self.preview)>=n
        block=bytes(self.preview[:n])
        del self.preview[:n]
        out[:]=block.ljust(n,b'\0')

    def feed(self,pcm):
        if self.failed:return
        if self.reader is None:
            try:
                dev=next(d for d in sd.query_devices()
                         if d['name'].lower().startswith('cable output (vb-audio virtual cable)')
                         and d['max_input_channels']>=2
                         and sd.query_hostapis(d['hostapi'])['name']=='Windows WASAPI')
                self.reader=sd.RawInputStream(device=dev['index'],channels=2,dtype='int16',
                      samplerate=self.rate,latency='low',callback=self.capture)
                self.reader.start()
            except (sd.PortAudioError,ValueError,StopIteration):
                self.close()
                self.failed=True
                return
        self.sent.append((time.perf_counter(),pcm))

    def capture(self,data,frames,t,status):
        self.returned.append((time.perf_counter(),bytes(data)))
        if self.headphones is not None:
            self.preview.extend((np.frombuffer(data,'<i2')//2).tobytes())
            del self.preview[:-4*int(self.rate*.06)]

    def snapshot(self):
        now=time.perf_counter()
        return ([(t,b) for t,b in self.sent.copy() if now-t<1.2],
                [(t,b) for t,b in self.returned.copy() if now-t<.6],self.rate)

    def close(self):
        if self.reader is not None:
            self.reader.close()
            self.reader=None
        self.sent.clear()
        self.returned.clear()
        self.preview.clear()
        self.ready=False
        self.failed=False
