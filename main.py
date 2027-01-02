import asyncio, socket, ipaddress, ssl, secrets, tempfile, datetime, ctypes, sys,time
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox
from aiohttp import web, WSMsgType
import sounddevice as sd
import wizard, studio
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
        self.primed=False
        self.active=False
        self.last_press=0
        self.last_voice=0
        self.enabled=False
        self.xbox=None
        self.rate=48000
        self.channels=2
        self.output_ms=None
        self.monitor=None
        self.queue_ms=None
        self.marker=None
        self.pad_state=(0,)*7
        self.flashes=0
        self.tested=0
        self.peak=0
        self.limit_ms=160
    def update(self,state):
        self.pad_state=decode(state) if self.enabled else (0,)*7
        self.flashes|=self.pad_state[0]
        self.tested|=self.pad_state[0]
        new=set(state.partition('|')[0])&set(KEYS) if self.enabled else set()
        if self.enabled and (new or (self.xbox and any(decode(state)))):
            self.last_press=time.monotonic()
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
        if not self.primed and len(self.buf)<max(n,int(self.rate*.08)):
            out[:]=bytes(n*self.channels)
            return
        self.primed=len(self.buf)>=n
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
            self.limit_ms=160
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
                        self.primed=False
                        self.queue_ms=None
                        self.marker=None
                        continue
                    if release_timer: release_timer.cancel()
                    self.update(msg.data)
                    # Release stale inputs even while microphone packets continue.
                    release_timer=asyncio.get_running_loop().call_later(.65,self.update,'')
                elif msg.type==WSMsgType.BINARY:
                    if msg.data and len(msg.data)%2==0:
                        if self.monitor:self.monitor.feed(msg.data)
                        now=loop.time()
                        last_audio=now
                        self.peak=max(self.peak,max(map(abs,memoryview(msg.data).cast('h'))))
                        if self.peak>180:self.last_voice=time.monotonic()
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
            self.primed=False
            self.tested=0
            self.active=False
            self.status('Ready to scan')
        return ws

def open_output(s,d):
    options=dict(device=d['index'],channels=s.channels,dtype='int16',
                 samplerate=s.rate,callback=s.render)
    normal=sd.RawOutputStream(**options,latency='low')
    normal.start()
    return normal,'Shared'

async def main(selection=None):
    root=tk.Tk()
    root.tk.call('tk','scaling',min(1.35,float(root.tk.call('tk','scaling'))))
    root.title('NexusLink Studio  /  1.8')
    bg,panel,ink,mint,muted='#080f19','#111d2c','#eaf2ff','#76f1c8','#a6bbd2'
    root.configure(bg=bg,padx=24,pady=19)
    root.resizable(False,False)
    style=ttk.Style(root)
    style.theme_use('clam')
    field='#1c2b3f'
    style.configure('TCombobox',padding=8,arrowsize=13,bordercolor='#30425a',
        background=field,arrowcolor=mint,lightcolor=field,darkcolor=field)
    style.map('TCombobox',fieldbackground=[('readonly',field),('disabled',field)],
        foreground=[('disabled',muted),('readonly',ink)],selectbackground=[('readonly',field)],
        selectforeground=[('readonly',ink)])
    style.configure('Horizontal.TProgressbar',troughcolor=field,background=mint,
        lightcolor=mint,darkcolor=mint,bordercolor=field,thickness=7)
    style.configure('TCheckbutton',background=panel,foreground=ink,font=('Segoe UI',10))
    style.map('TCheckbutton',background=[('active',panel)],foreground=[('disabled',muted)])
    top=tk.Frame(root,bg=bg)
    top.pack(fill='x',pady=(0,16))
    tk.Label(top,text=' N ',font=('Segoe UI',17,'bold italic'),fg=bg,bg=mint).pack(side='left')
    tk.Label(top,text='  NexusLink Studio',font=('Segoe UI',18,'bold'),fg=ink,bg=bg).pack(side='left')
    tk.Label(top,text='  1.8',font=('Segoe UI',9,'bold'),fg=muted,bg=bg).pack(side='left')
    status=tk.Label(top,text='●   ยังไม่เชื่อมต่อ',font=('Segoe UI',10,'bold'),fg=mint,bg=bg)
    status.pack(side='right')
    studio.updates(top)
    body=tk.Frame(root,bg=bg)
    body.pack()
    left=tk.Frame(body,bg=panel,padx=22,pady=18)
    left.pack(side='left',fill='y',padx=(0,14))
    right=tk.Frame(body,bg=panel,padx=22,pady=18)
    right.pack(side='left',fill='y')
    live=studio.Studio(body)
    def label(s,size=10,color=muted,parent=left,align='w'):
        w=tk.Label(parent,text=s,font=('Segoe UI',size,'bold'),bg=panel,fg=color)
        w.pack(pady=(6,3),anchor=align)
        return w
    label('01    ตั้งค่าการเชื่อมต่อ',13,ink)
    ips=wizard.addresses()
    if not ips: raise RuntimeError('เชื่อมต่อ Wi-Fi บ้านหรือสาย LAN แล้วเปิดโปรแกรมใหม่')
    auto=len(sys.argv)>=3 and sys.argv[1]=='--pair' and sys.argv[2] in ips
    def combo(items):
        c=ttk.Combobox(left,values=items,width=35,state='readonly',font=('Segoe UI',10))
        c.current(0)
        c.pack(fill='x',pady=(0,4))
        return c
    label('เครือข่ายของคอม  ·  IP address')
    addr=combo(ips)
    if auto: addr.set(sys.argv[2])
    if selection:
        if selection[1] not in ips:raise RuntimeError('เครือข่ายเปลี่ยนแล้ว กรุณาเปิดโปรแกรมอีกครั้ง')
        addr.set(selection[1])
    devices=[d for d in sd.query_devices() if d['max_output_channels'] and
        sd.query_hostapis(d['hostapi'])['name'] in ('Windows WASAPI','MME')]
    label('ส่งเสียงไมค์ไปที่')
    audio=combo(['Meter only • ไม่ส่งเสียงออก']+[str(d['index'])+'  '+d['name'] for d in devices])
    for i,d in enumerate(devices):
        if d['name'].lower().startswith('cable input'):
            audio.current(i+1)
            if sd.query_hostapis(d['hostapi'])['name']=='Windows WASAPI': break
    s=Session()
    s.status=lambda v:status.configure(text='●   '+v.replace('Ready to scan','รอสแกน QR').replace('Connected','เชื่อมต่อแล้ว'))
    label('โหมดควบคุม')
    pad=combo(['Xbox 360  •  Steam / ViGEmBus','Mic only','Keyboard  •  WASD / Space / J K L E Q R T'])
    if selection:
        pad.current(wizard.MODES[selection[0]][2])
        if not wizard.needs(selection[0],'mic'):audio.current(0)
        elif not audio.current():raise RuntimeError('ไม่พบ CABLE Input กรุณาตรวจไดรเวอร์แล้วเปิดใหม่')
    label('02    เชื่อมมือถือ',13,ink,right)
    hint=label('ใช้ Wi-Fi วงเดียวกับคอม',10,muted,right)
    canvas=tk.Canvas(right,width=245,height=245,bg=field,highlightthickness=0)
    canvas.pack(pady=12)
    for x,y in [(42,42),(203,42),(42,203),(203,203)]:
        canvas.create_line(x+(24 if x<100 else -24),y,x,y,x,y+(24 if y<100 else -24),fill=mint,width=3)
    canvas.create_text(122,110,text='QR',fill=ink,font=('Segoe UI',25,'bold'))
    canvas.create_text(122,155,text='กดเริ่มจับคู่เพื่อแสดงโค้ด',fill=muted,font=('Segoe UI',10))
    info=tk.Label(right,text='เก็บ QR นี้ไว้เป็นส่วนตัว',width=49,height=4,bg=panel,
                  fg=muted,font=('Consolas',8))
    info.pack()
    listening=tk.BooleanVar(value=False)
    def set_preview():
        if not s.monitor:return
        try:
            name=s.monitor.listen(listening.get())
            preview.config(text='ฟังเสียงตัวเอง • '+name[:20] if name else 'ฟังเสียงตัวเองผ่านหูฟัง')
        except Exception as error:
            listening.set(False)
            s.monitor.listen(False)
            messagebox.showerror('Headphones',str(error))
    preview=ttk.Checkbutton(left,text='ฟังเสียงตัวเองผ่านหูฟัง',variable=listening,
                            command=set_preview,state='disabled')
    preview.pack(pady=2,anchor='w')
    feedback=label('รอเชื่อมมือถือ',10,muted)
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
            canvas.delete('all')
            canvas.configure(bg='white')
            hint.config(text='เปิดกล้องมือถือแล้วสแกน QR',fg=mint)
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
            button.config(text='หยุดเชื่อมต่อและปิดโปรแกรม',bg='#2c2634',fg='#ffb4b0')
        except Exception as e:
            messagebox.showerror('NexusLink',str(e))
            quit_app()
        finally: button.config(state='normal')
    button=tk.Button(left,text='เริ่มจับคู่    →',command=lambda:asyncio.create_task(toggle()),
        bg=mint,fg=bg,font=('Segoe UI',11,'bold'),relief='flat',cursor='hand2',pady=7)
    button.pack(fill='x',pady=(14,0))
    if auto or selection: root.after(250,button.invoke)
    last_feedback=''
    try:
        while alive:
            root.update()
            live.draw(s)
            now=time.monotonic()
            signals=[]
            if s.monitor:signals.append('✓ รับเสียงแล้ว' if now-s.last_voice<1.5 else 'ลองพูดใส่ไมค์')
            if s.enabled:signals.append('✓ รับปุ่มแล้ว' if now-s.last_press<1.5 else 'ลองกดปุ่มบนมือถือ')
            note='     '.join(signals) if s.active else 'รอเชื่อมมือถือ'
            if note!=last_feedback:
                feedback.config(text=note,fg=mint if '✓' in note else muted)
                last_feedback=note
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
    try:
        if '--pair' in sys.argv or '--advanced' in sys.argv:asyncio.run(main())
        else:
            choice=wizard.setup()
            if choice:asyncio.run(main(choice))
    except Exception as e: messagebox.showerror('NexusLink',str(e))



