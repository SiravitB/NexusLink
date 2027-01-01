import asyncio, socket, ipaddress, ssl, secrets, tempfile, datetime, ctypes, sys,time
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox
from aiohttp import web, WSMsgType
import sounddevice as sd
from loopback import Loopback,measure
import qrcode
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

def tls(ip):
    key=ec.generate_private_key(ec.SECP256R1())
    name=x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,'NexusLink')])
    now=datetime.datetime.now(datetime.timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name)
          .public_key(key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now-datetime.timedelta(minutes=5)).not_valid_after(now+datetime.timedelta(days=1))
          .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]),False)
          .sign(key,hashes.SHA256()))
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with tempfile.TemporaryDirectory() as d:
        f=Path(d)/'pair.pem'
        f.write_bytes(cert.public_bytes(serialization.Encoding.PEM)+key.private_bytes(
            serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        ctx.load_cert_chain(str(f))
    return ctx,cert.fingerprint(hashes.SHA256()).hex(' ').upper()

KEYS='WASD JKLEQRT'
def mask(state):
    return sum(bit for k,bit in zip(KEYS+'UV',[1,4,2,8,4096,8192,16384,32768,16,32,256,512,64,128]) if k in state)

class Report(ctypes.Structure):
    _fields_=[('buttons',ctypes.c_uint16),('lt',ctypes.c_uint8),('rt',ctypes.c_uint8)]+[(n,ctypes.c_int16) for n in ('lx','ly','rx','ry')]

def decode(state):
    keys,sep,data=state.partition('|')
    axes=[0]*6
    if sep:
        try: axes=list(map(int,data.split(',')))
        except ValueError: return (0,)*7
        if len(axes)!=6 or any(not 0<=a<=255 for a in axes[:2]) or any(abs(a)>32767 for a in axes[2:]):
            return (0,)*7
    return (mask(keys),*axes)

class Xbox:
    def __init__(self):
        self.dll=ctypes.CDLL(str(Path(__file__).with_name('ViGEmClient.dll')))
        p=ctypes.c_void_p
        for name,args in [('alloc',[]),('connect',[p]),('target_x360_alloc',[]),
                          ('target_add',[p,p]),('target_x360_update',[p,p,Report]),
                          ('target_remove',[p,p]),('target_free',[p]),('disconnect',[p]),('free',[p])]:
            fn=getattr(self.dll,'vigem_'+name)
            fn.argtypes=args
            fn.restype=ctypes.c_uint32 if args else p
            setattr(self,name,fn)
        self.c=self.alloc()
        if not self.c or self.connect(self.c)!=0x20000000:
            raise RuntimeError('ViGEmBus unavailable. Install the driver or select Mic only.')
        self.t=self.target_x360_alloc()
        if not self.t or self.target_add(self.c,self.t)!=0x20000000:
            raise RuntimeError('Cannot attach Xbox controller')
    def send(self,state):
        if self.target_x360_update(self.c,self.t,Report(*decode(state)))!=0x20000000:
            raise RuntimeError('Xbox controller disconnected')
    def close(self):
        self.target_remove(self.c,self.t)
        self.target_free(self.t)
        self.disconnect(self.c)
        self.free(self.c)
def press(k,up):
    code=ord(k)
    ctypes.windll.user32.keybd_event(code,ctypes.windll.user32.MapVirtualKeyW(code,0),2 if up else 0,0)

class Session:
    def __init__(self):
        self.keys=set()
        self.buf=bytearray()
        self.active=False
        self.enabled=False
        self.xbox=None
        self.rate=48000
        self.channels=2
        self.output_ms=None
        self.monitor=None
        self.queue_ms=None
        self.marker=None
        self.peak=0
        self.limit_ms=15
    def update(self,state):
        new=set(state.partition('|')[0])&set(KEYS) if self.enabled else set()
        if self.xbox:
            new=state if self.enabled else ''
            if new!=self.keys: self.xbox.send(new)
            self.keys=new
            return
        for k in self.keys-new: press(k,True)
        for k in new-self.keys: press(k,False)
        self.keys=new
    def render(self,out,frames,t,status):
        n=frames*2
        data=self.buf[:n]
        del self.buf[:n]
        if self.marker:
            offset,stamp=self.marker
            if offset<len(data):
                wait=(time.perf_counter()-stamp)*1000+offset*500/self.rate
                self.queue_ms=wait if self.queue_ms is None else .8*self.queue_ms+.2*wait
                self.marker=None
            else: self.marker=(offset-len(data),stamp)
        data.extend(bytes(n-len(data)))
        if self.channels==1: out[:]=bytes(data)
        else:
            stereo=bytearray(n*2)
            stereo[0::4]=stereo[2::4]=data[::2]
            stereo[1::4]=stereo[3::4]=data[1::2]
            out[:]=bytes(stereo)
    async def connect(self,req):
        if req.headers.get('Origin')!=self.origin or self.active: raise web.HTTPForbidden()
        ws=web.WebSocketResponse(max_msg_size=16384,compress=False)
        self.active=True
        release_timer=None
        try:
            await ws.prepare(req)
            if not secrets.compare_digest((await ws.receive_str(timeout=5)).encode(),self.token.encode()):
                return ws
            await ws.send_str(str(self.rate))
            self.status('Connected  •  '+req.remote)
            loop=asyncio.get_running_loop()
            last_audio=0
            last_tune=0
            last_arrival=None
            jitter=0
            self.limit_ms=15
            self.queue_ms=None
            self.marker=None
            pending=None
            sampled=0
            while True:
                try: msg=await ws.receive(timeout=60)
                except asyncio.TimeoutError: break
                if msg.type==WSMsgType.TEXT:
                    if msg.data.startswith('ping:'):
                        tag=msg.data[5:24]
                        if tag.isdecimal():
                            delay=-1
                            if self.output_ms is not None and self.queue_ms is not None and loop.time()-last_audio<.5:
                                delay=round(self.queue_ms+self.output_ms,2)
                            cable=-1
                            if self.monitor and loop.time()-last_audio<.5:
                                if pending and pending.done() and loop.time()-sampled<1.8:
                                    cable=pending.result() or -1
                                if loop.time()-sampled>.75 and (pending is None or pending.done()):
                                    sampled=loop.time()
                                    pending=loop.run_in_executor(None,measure,*self.monitor.snapshot())
                            await ws.send_str(f'pong:{tag}:{delay}:{cable}')
                        continue
                    if msg.data=='mic:off':
                        if self.monitor:self.monitor.close()
                        pending=None
                        self.buf.clear()
                        self.queue_ms=None
                        self.marker=None
                        last_arrival=None
                        continue
                    if release_timer: release_timer.cancel()
                    self.update(msg.data)
                    # Release stale inputs even while microphone packets continue.
                    release_timer=asyncio.get_running_loop().call_later(.65,self.update,'')
                elif msg.type==WSMsgType.BINARY:
                    if msg.data and len(msg.data)%2==0:
                        if self.monitor:self.monitor.feed(msg.data)
                        now=loop.time()
                        if last_arrival is not None:
                            gap=abs(1000*(now-last_arrival)-500*len(msg.data)/self.rate)
                            jitter+=.08*(min(40,gap)-jitter)
                        last_audio=last_arrival=now
                        if now-last_tune>.25:
                            self.limit_ms=min(36,10+1.1*jitter)
                            last_tune=now
                        self.peak=max(self.peak,max(map(abs,memoryview(msg.data).cast('h'))))
                        cap=max(len(msg.data),2*int(self.rate*self.limit_ms/1000))
                        self.buf.extend(msg.data)
                        if len(self.buf)>cap: self.marker=None
                        del self.buf[:-cap]
                        if not self.marker:
                            self.marker=(max(0,len(self.buf)-len(msg.data)),time.perf_counter())
                else: break
        finally:
            if release_timer: release_timer.cancel()
            if self.monitor:self.monitor.close()
            self.update('')
            self.buf.clear()
            self.active=False
            self.status('Ready to scan')
        return ws

def open_output(s,d):
    options=dict(device=d['index'],channels=s.channels,dtype='int16',
                 samplerate=s.rate,callback=s.render)
    fast=(d['name'].lower().startswith('cable input') and
          sd.query_hostapis(d['hostapi'])['name']=='Windows WASAPI')
    if fast:
        candidate=None
        try:
            candidate=sd.RawOutputStream(**options,blocksize=128,latency=.001,
                    extra_settings=sd.WasapiSettings(exclusive=True))
            candidate.start()
            return candidate,'WASAPI • 128'
        except (sd.PortAudioError,ValueError):
            if candidate is not None: candidate.close()
    normal=sd.RawOutputStream(**options,latency='low')
    normal.start()
    return normal,'Shared'

async def main():
    root=tk.Tk()
    root.title('NexusLink  /  1.5 beta')
    bg='#0c1425'
    root.configure(bg=bg,padx=24,pady=14)
    def label(s,size=11,color='#b0c3df'):
        w=tk.Label(root,text=s,font=('Segoe UI',size),bg=bg,fg=color)
        w.pack(pady=3)
        return w
    label('NexusLink',23,'#67f6cc')
    ips=list(dict.fromkeys(i for i in socket.gethostbyname_ex(socket.gethostname())[2]
        if ipaddress.ip_address(i).is_private and not i.startswith(('127.','169.254.'))))
    if not ips: raise RuntimeError('Connect to a private Wi-Fi network first.')
    # UDP connect selects the default route without sending any packets.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            route.connect(('192.0.2.1', 9))
            preferred=route.getsockname()[0]
            ips.sort(key=lambda address: address!=preferred)
    except OSError:
        pass
    auto=len(sys.argv)>=3 and sys.argv[1]=='--pair' and sys.argv[2] in ips
    def combo(items):
        c=ttk.Combobox(root,values=items,width=52,state='readonly')
        c.current(0)
        c.pack(pady=4)
        return c
    label('PC address  /  เลือก IP วงเดียวกับมือถือ')
    addr=combo(ips)
    if auto: addr.set(sys.argv[2])
    devices=[d for d in sd.query_devices() if d['max_output_channels'] and
        sd.query_hostapis(d['hostapi'])['name'] in ('Windows WASAPI','MME')]
    label('Audio destination  /  เลือก CABLE Input')
    audio=combo(['Meter only • ไม่ส่งเสียงออก']+[str(d['index'])+'  '+d['name'] for d in devices])
    for i,d in enumerate(devices):
        if d['name'].lower().startswith('cable input'):
            audio.current(i+1)
            if sd.query_hostapis(d['hostapi'])['name']=='Windows WASAPI': break
    s=Session()
    status=label('Select network and start',12,'#67f6cc')
    s.status=lambda v:status.configure(text=v)
    pad=combo(['Xbox 360  •  Steam / ViGEmBus','Mic only','Keyboard  •  WASD / Space / J K L E Q R T'])
    canvas=tk.Canvas(root,width=245,height=245,bg='white',highlightthickness=0)
    canvas.pack(pady=9)
    info=label('',9)
    meter=ttk.Progressbar(root,length=300,maximum=100)
    meter.pack(pady=6)
    listening=tk.BooleanVar(value=False)
    def set_preview():
        if not s.monitor:return
        try:
            name=s.monitor.listen(listening.get())
            preview.config(text='ฟังเสียงตัวเอง • '+name[:29] if name else 'ฟังเสียงตัวเองผ่านหูฟัง')
        except Exception as error:
            listening.set(False)
            s.monitor.listen(False)
            messagebox.showerror('Headphones',str(error))
    preview=ttk.Checkbutton(root,text='ฟังเสียงตัวเองผ่านหูฟัง',variable=listening,
                            command=set_preview,state='disabled')
    preview.pack(pady=2)
    runner=stream=None
    alive=True
    def quit_app():
        nonlocal alive
        alive=False
    root.protocol('WM_DELETE_WINDOW',quit_app)
    async def page(req):
        return web.FileResponse(Path(__file__).with_name('phone.html'),headers={'Cache-Control':'no-store'})
    async def toggle():
        nonlocal runner,stream
        button.config(state='disabled')
        try:
            if runner:
                quit_app()
                return
            ip=addr.get()
            if pad.current()==0: s.xbox=Xbox()
            s.enabled=pad.current()!=1
            pad.config(state='disabled')
            ctx,fp=tls(ip)
            s.token=secrets.token_urlsafe(24)
            s.origin='https://'+ip+':8765'
            if audio.current():
                d=devices[audio.current()-1]
                s.rate=int(d['default_samplerate'])
                s.channels=min(2,d['max_output_channels'])
                if d['name'].lower().startswith('cable input'):
                    s.monitor=Loopback(s.rate)
                stream,backend=open_output(s,d)
                s.status=lambda v:status.configure(text=v+'  /  '+backend)
                s.output_ms=1000*stream.latency
            app=web.Application()
            app.router.add_get('/',page)
            app.router.add_get('/link',s.connect)
            runner=web.AppRunner(app,shutdown_timeout=.2)
            await runner.setup()
            await web.TCPSite(runner,ip,8765,ssl_context=ctx).start()
            qr=qrcode.QRCode()
            qr.add_data(s.origin+'/#'+s.token)
            matrix=qr.get_matrix()
            b=245//len(matrix)
            off=(245-b*len(matrix))//2
            for y,row in enumerate(matrix):
                for x,on in enumerate(row):
                    if on: canvas.create_rectangle(off+x*b,off+y*b,off+x*b+b,off+y*b+b,fill=bg,width=0)
            info.config(text=s.origin+'   •   SHA-256\n'+fp[:47]+'\n'+fp[48:])
            s.status('Ready to scan')
            if s.monitor:
                preview.config(state='normal')
                if auto and '--listen' in sys.argv[3:]:
                    listening.set(True)
                    set_preview()
            addr.config(state='disabled')
            audio.config(state='disabled')
            button.config(text='Stop & exit')
        except Exception as e:
            messagebox.showerror('NexusLink',str(e))
            quit_app()
        finally: button.config(state='normal')
    button=tk.Button(root,text='Start pairing',command=lambda:asyncio.create_task(toggle()),
        bg='#67f6cc',fg=bg,font=('Segoe UI',12,'bold'),width=25)
    button.pack(pady=6)
    if auto: root.after(250,button.invoke)
    try:
        while alive:
            root.update()
            meter['value']=s.peak/327
            s.peak*=.88
            if not stream: s.buf.clear()
            await asyncio.sleep(.012)
    finally:
        s.enabled=False
        s.update('')
        if s.xbox: s.xbox.close()
        if stream: stream.close()
        if s.monitor:
            s.monitor.close()
            s.monitor.listen(False)
        if runner: await runner.cleanup()
        root.destroy()

if __name__=='__main__':
    try: asyncio.run(main())
    except Exception as e: messagebox.showerror('NexusLink',str(e))


