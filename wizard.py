"""NexusLink first-run and device setup. Does not install third-party drivers."""
import ctypes
import hashlib
import ipaddress
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser
import sounddevice as sd

BG, PANEL, TILE = '#09111e', '#111e2e', '#1b2b40'
TEXT, SOFT, MINT, AMBER = '#f2f6ff', '#b0c5dd', '#7df0c7', '#ffce88'
MODES = {
    'mic': ('ไมค์มือถือ', 'คุยใน Discord หรือ Steam', 1),
    'pad': ('จอย Xbox', 'เล่นเกมแทนจอยจริง', 0),
    'both': ('ไมค์ + จอย', 'คุยกับเพื่อนไปด้วย เล่นไปด้วย', 0),
    'keys': ('ลองปุ่มก่อน', 'ใช้แทนคีย์บอร์ด ไม่ต้องลงไดรเวอร์', 2),
}
DRIVERS = {
    'mic': ('VBCABLE_Driver_Pack46.zip',
            'bc44e8974191a5a2427d6c979e2dab08dbb09925f3f435dfa2f0ba3e45b6eb90',
            'https://vb-audio.com/Cable/'),
    'pad': ('ViGEmBus_1.22.0_x64_x86_arm64.exe',
            '89220a7865076b342892f98865f3499fb7c4cfd673159e89d352c360fd014c6a',
            'https://github.com/nefarius/ViGEmBus/releases/tag/v1.22.0'),
}
FROZEN = getattr(sys,'frozen',False)
APP = Path(sys.executable if FROZEN else __file__).resolve()
INSTALL = Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'Programs' / 'NexusLink' / 'NexusLink-1.8.exe'

def needs(mode,feature):
    return mode==feature or mode=='both'

def addresses():
    nets=[ipaddress.ip_network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')]
    try:
        ips=list(dict.fromkeys(x for x in socket.gethostbyname_ex(socket.gethostname())[2]
                            if any(ipaddress.ip_address(x) in n for n in nets)))
    except OSError:
        ips=[]
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as route:
            route.connect(('192.0.2.1',9))
            ip=route.getsockname()[0]
            if any(ipaddress.ip_address(ip) in n for n in nets):
                ips=[ip]+[x for x in ips if x!=ip]
    except OSError:
        pass
    return ips

def free_port(ip):
    try:
        with socket.socket() as test:
            test.bind((ip,8765))
        return True
    except OSError:
        return False

def bus_ready():
    try:
        dll=ctypes.CDLL(str(Path(__file__).with_name('ViGEmClient.dll')))
        dll.vigem_alloc.restype=ctypes.c_void_p
        handle=ctypes.c_void_p(dll.vigem_alloc())
        if not handle:return False
        try:
            if dll.vigem_connect(handle)!=0x20000000:return False
            dll.vigem_disconnect(handle)
            return True
        finally:
            dll.vigem_free(handle)
    except (OSError,AttributeError):
        return False

def cable_devices(devices):
    send=next((d for d in devices if d['name'].lower().startswith('cable input (vb-audio')
               and d['max_output_channels']>=2),None)
    receive=next((d for d in devices if d['name'].lower().startswith('cable output (vb-audio')
                  and d['max_input_channels']>=2),None)
    return send,receive

def check_audio():
    try:
        devices=[d for d in sd.query_devices() if sd.query_hostapis(d['hostapi'])['name']=='Windows WASAPI']
        a,b=cable_devices(devices)
        if not a or not b:return 'missing'
        if a['default_samplerate']!=b['default_samplerate']:return 'rate'
        sd.check_output_settings(device=a['index'],channels=2,dtype='int16',samplerate=a['default_samplerate'])
        sd.check_input_settings(device=b['index'],channels=2,dtype='int16',samplerate=a['default_samplerate'])
        return 'ready'
    except (ValueError,sd.PortAudioError):return 'busy'

def default_is_cable():
    try:return 'vb-audio' in sd.query_devices(kind='output')['name'].lower()
    except (ValueError,sd.PortAudioError):return False

def driver_file(feature):
    name,digest,_=DRIVERS[feature]
    path=APP.parent/'Drivers'/name
    if not path.is_file():return None
    if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
        raise ValueError('ไฟล์ไดรเวอร์ไม่ตรงกับชุดต้นฉบับ กรุณาดาวน์โหลดใหม่จากเว็บไซต์ผู้พัฒนา')
    return path

def copy_app(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    if dst.exists():
        if hashlib.sha256(src.read_bytes()).digest()!=hashlib.sha256(dst.read_bytes()).digest():
            raise FileExistsError('มีไฟล์ชื่อเดียวกันในโฟลเดอร์ติดตั้งแล้ว ใช้แบบพกพาโดยเอาเครื่องหมายถูกออก')
        return
    with src.open('rb') as inp,dst.open('xb') as out:
        shutil.copyfileobj(inp,out)

def desktop_link(target,folder=None):
    # WScript.Shell is built into Windows. Paths are data, never script text.
    command="""$ErrorActionPreference='Stop'
    $desktop=[Environment]::GetFolderPath('DesktopDirectory')
    if($env:NX_LINK_FOLDER){$desktop=$env:NX_LINK_FOLDER}
    $link=Join-Path $desktop 'NexusLink 1.8.lnk'
    $shell=New-Object -ComObject WScript.Shell
    $item=$shell.CreateShortcut($link)
    if((Test-Path -LiteralPath $link) -and ($item.TargetPath -ne $env:NX_TARGET -or $item.Arguments)){exit 3}
    $item.TargetPath=$env:NX_TARGET
    $item.WorkingDirectory=Split-Path $env:NX_TARGET
    $item.Save()
    if($shell.CreateShortcut($link).TargetPath -ne $env:NX_TARGET){exit 4}"""
    ps=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    subprocess.run([str(ps),'-NoProfile','-NonInteractive','-Command',command],
        creationflags=subprocess.CREATE_NO_WINDOW,check=True,timeout=15,capture_output=True,
        env=dict(os.environ,NX_TARGET=str(target),NX_LINK_FOLDER=str(folder or '')))

def setup():
    root=tk.Tk()
    root.title('NexusLink Setup Wizard  •  1.8')
    root.configure(bg=BG,padx=24,pady=20)
    root.resizable(False,False)
    root.minsize(650,560)
    state={'mode':'mic','result':None}
    install=tk.BooleanVar(value=False)
    selected_ip=tk.StringVar()
    font='Segoe UI'
    def frame(parent,color=BG,**kw):
        return tk.Frame(parent,bg=color,**kw)
    def text(parent,value,size=11,fg=TEXT,bold=False,**opts):
        return tk.Label(parent,text=value,bg=parent['bg'],fg=fg,justify='left',
                font=(font,size,'bold' if bold else 'normal'),**opts)
    def button(parent,title,fn,primary=False):
        return tk.Button(parent,text=title,command=fn,relief='flat',cursor='hand2',
             padx=14,pady=6,font=(font,11,'bold'),bg=MINT if primary else TILE,
             fg=BG if primary else TEXT,activebackground='#a4ffe0',activeforeground=BG)
    head=frame(root)
    head.pack(fill='x')
    text(head,' N ',17,BG,True).pack(side='left')
    head.winfo_children()[0].config(bg=MINT)
    text(head,'  NexusLink',18,TEXT,True).pack(side='left')
    text(head,'SETUP    /    1.8',10,MINT,True).pack(side='right')
    steps=frame(root)
    steps.pack(fill='x',pady=(18,14))
    content=frame(root,PANEL,padx=22,pady=16)
    content.pack(fill='both',expand=True)
    footer=frame(root)
    footer.pack(fill='x',pady=(16,0))
    def page(index,title,subtitle):
        for box in (steps,content,footer):
            for child in box.winfo_children():child.destroy()
        for i,caption in enumerate(['เลือกวิธีใช้','ตรวจอุปกรณ์','เริ่มจับคู่']):
            text(steps,f'0{i+1}   {caption}',11,MINT if i<=index else SOFT,True,
                width=20,anchor='w').pack(side='left',expand=True,fill='x')
        text(content,title,17,TEXT,True).pack(anchor='w')
        text(content,subtitle,10,SOFT,wraplength=560).pack(anchor='w',pady=(2,12))
    def choose():
        page(0,'อยากใช้มือถือทำอะไร?','เปิดได้ทันที ไม่ต้องลง Python หรือแอปบนมือถือ')
        cards=frame(content,PANEL)
        cards.pack(fill='x')
        items={}
        def select(key):
            state['mode']=key
            for k,b in items.items():
                title,desc,_=MODES[k]
                b.config(bg='#133b39' if k==key else TILE,fg=MINT if k==key else TEXT,
                    text=('●  ' if k==key else '○  ')+title+'\n    '+desc)
        for i,(k,(title,desc,_)) in enumerate(MODES.items()):
            b=tk.Button(cards,justify='left',anchor='w',cursor='hand2',relief='flat',
                font=(font,11,'bold'),padx=12,pady=16,activebackground='#245054',
                activeforeground=MINT,command=lambda key=k:select(key))
            b.grid(row=i//2,column=i%2,sticky='nsew',padx=4,pady=4)
            cards.columnconfigure(i%2,weight=1,uniform='card')
            items[k]=b
        select(state['mode'])
        if FROZEN and APP!=INSTALL:
            tk.Checkbutton(content,text='เก็บโปรแกรมไว้ในเครื่องและสร้างทางลัดบน Desktop',variable=install,
                bg=PANEL,fg=TEXT,selectcolor=BG,activebackground=PANEL,activeforeground=MINT,
                font=(font,10)).pack(anchor='w',pady=(12,0))
            text(content,'ถ้าไม่เลือก จะเปิดใช้จากไฟล์นี้ได้เลย',10,SOFT).pack(anchor='w')
        else:text(content,'ใช้ Wi-Fi บ้านเดียวกับมือถือ คอมต่อสาย LAN ได้',10,SOFT).pack(anchor='w',pady=(10,0))
        button(footer,'ออก',root.destroy).pack(side='left')
        button(footer,'ตรวจอุปกรณ์   →',check,True).pack(side='right')
    def show_driver(feature):
        try:
            local=driver_file(feature)
            if local:
                subprocess.Popen(['explorer.exe','/select,',str(local)])
            else:webbrowser.open(DRIVERS[feature][2])
        except (OSError,ValueError) as ex:messagebox.showerror('NexusLink',str(ex),parent=root)
    def check():
        mode=state['mode']
        page(1,'ตรวจอุปกรณ์  ·  '+MODES[mode][0],'ตรวจเฉพาะสิ่งที่ต้องใช้ในโหมดนี้')
        ips=addresses()
        problems=[]
        def line(ok,msg):
            text(content,('✓   ' if ok else '●   ')+msg,11,MINT if ok else AMBER,True,
                 wraplength=565).pack(anchor='w',pady=(5,2))
        def note(msg):
            text(content,msg,10,SOFT,wraplength=560).pack(anchor='w',pady=2)
        if ips:
            if selected_ip.get() not in ips:selected_ip.set(ips[0])
            line(True,'เครือข่ายคอม  ·  เลือกให้แล้ว เปลี่ยนได้ถ้าสแกนไม่ติด')
            ttk.Combobox(content,values=ips,textvariable=selected_ip,state='readonly',
                         font=(font,11)).pack(fill='x',pady=4)
        else:
            line(False,'ยังไม่พบเครือข่ายบ้าน เชื่อมต่อ Wi-Fi หรือสาย LAN แล้วตรวจอีกครั้ง')
            problems.append('network')
        for key in ('mic','pad'):
            if not needs(mode,key):continue
            if key=='mic':
                sound=check_audio()
                if sound=='ready':
                    line(True,'VB-CABLE พร้อมใช้  ·  เลือก CABLE Input ให้อัตโนมัติ')
                    if default_is_cable():
                        line(False,'เสียงคอมกำลังเข้าสายเสมือน เลือกหูฟังจริงเป็นเสียงออกก่อน')
                        button(content,'เปิดการตั้งค่าเสียง Windows',lambda:os.startfile('ms-settings:sound')).pack(anchor='w')
                        problems.append('speaker')
                    continue
                if sound in ('rate','busy'):
                    line(False,'ตรวจ CABLE Input และ CABLE Output ให้เป็น 48,000 Hz ทั้งคู่')
                    note('ปิดแอปที่ใช้สายเสมือนอยู่ แล้วเปิด NexusLink ใหม่')
                    button(content,'เปิดการตั้งค่าเสียง Windows',lambda:os.startfile('ms-settings:sound')).pack(anchor='w')
                    problems.append(key)
                    continue
                line(False,'ยังไม่พบ VB-CABLE สำหรับส่งเสียงเข้า Discord หรือ Steam')
                note('แตก ZIP ของ VB-CABLE → คลิกขวา VBCABLE_Setup_x64.exe → Run as administrator → Install Driver แล้วรีสตาร์ตคอม')
            else:
                if bus_ready():
                    line(True,'ViGEmBus พร้อมใช้  ·  จอย Xbox 360')
                    continue
                line(False,'ยังไม่พบ ViGEmBus สำหรับจำลองจอย Xbox')
                note('เปิด ViGEmBus_1.22.0_x64_x86_arm64.exe แล้วทำตามหน้าจอ ไดรเวอร์นี้ยุติการดูแลแล้ว ถ้าไม่ต้องการติดตั้ง เลือก “ลองปุ่มก่อน”')
            problems.append(key)
            local=(APP.parent/'Drivers'/DRIVERS[key][0]).is_file()
            caption=('แสดงไฟล์ในโฟลเดอร์' if local else 'เปิดเว็บผู้พัฒนา')+('  •  VB-CABLE' if key=='mic' else '  •  ViGEmBus')
            button(content,caption,lambda feature=key:show_driver(feature)).pack(anchor='w',pady=3)
        if mode=='keys':line(True,'โหมดคีย์บอร์ดพร้อมใช้ ไม่ต้องลงไดรเวอร์')
        if problems:
            note('หลังติดตั้ง กดตรวจอีกครั้ง หรือย้อนกลับแล้วเลือก “ลองปุ่มก่อน” เพื่อใช้โดยไม่ลงไดรเวอร์')
        button(footer,'←  ย้อนกลับ',choose).pack(side='left')
        button(footer,'ตรวจอีกครั้ง' if problems else 'ถัดไป   →',refresh if problems else confirm,True).pack(side='right')
    def refresh():
        # PortAudio caches devices. Refresh only before opening any audio streams.
        try:
            sd._terminate()
            sd._initialize()
        except sd.PortAudioError:
            messagebox.showwarning('NexusLink','โปรดปิดแล้วเปิดโปรแกรมใหม่เพื่อตรวจอุปกรณ์')
            return
        check()
    def confirm():
        mode=state['mode']
        page(2,'พร้อมเชื่อมต่อแล้ว','โหมด'+MODES[mode][0]+'   •   '+selected_ip.get())
        for number,msg in enumerate([
            'ต่อมือถือกับ Wi-Fi บ้านเดียวกับคอม แล้วกด “แสดง QR”',
            'ใช้กล้องมือถือสแกน เปิดใน Safari หรือ Chrome แล้วรอคำว่า Online',
            'แตะ “เปิดไมค์” แล้วพูด ดูแถบเสียงบนคอม เลือก CABLE Output เป็นไมค์ในแอปแชต' if needs(mode,'mic') else
            'เปิด Notepad แล้วลองกดทิศทางบนมือถือ จะเห็น W A S D' if mode=='keys' else
            'เปิดเกมที่รองรับจอย แล้วลองกด A บนมือถือ'],1):
            text(content,f'{number}   {msg}',11,TEXT,True,wraplength=550).pack(anchor='w',pady=7)
        text(content,'เก็บ QR เป็นส่วนตัว ถ้ามีคำเตือนใบรับรอง ให้เทียบ IP และ SHA-256 กับใต้ QR หากตรวจไม่ได้หรือไม่ตรง ให้หยุด',
            10,AMBER,wraplength=550).pack(anchor='w',pady=10)
        if mode=='keys':text(content,'ปุ่มจากมือถือจะส่งไปยังหน้าต่างที่เปิดอยู่',10,AMBER).pack(anchor='w')
        if install.get():text(content,'จะคัดลอกไฟล์ไปที่ %LOCALAPPDATA%\\Programs\\NexusLink',10,SOFT).pack(anchor='w')
        button(footer,'←  ย้อนกลับ',check).pack(side='left')
        button(footer,'แสดง QR   →',start,True).pack(side='right')
    def start():
        ip=selected_ip.get()
        if not free_port(ip):
            messagebox.showwarning('NexusLink','ใช้เครือข่ายนี้ไม่ได้ ลองปิด NexusLink หน้าต่างอื่น หรือย้อนกลับไปเลือก IP ใหม่',parent=root)
            return
        if install.get():
            try:
                copy_app(APP,INSTALL)
                desktop_link(INSTALL)
            except (OSError,subprocess.SubprocessError) as ex:
                if not messagebox.askyesno('NexusLink','สร้างทางลัดไม่สำเร็จ ต้องการเปิดจากไฟล์เดิมต่อเลยไหม?',parent=root):return
        state['result']=(state['mode'],ip)
        root.destroy()
    choose()
    root.mainloop()
    return state['result']
