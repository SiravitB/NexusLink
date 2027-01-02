import asyncio
import json
import math
import re
import time
import tkinter as tk
import urllib.request
import webbrowser

VERSION = '1.8.0'
REPO = 'SiravitB/NexusLink'
BG, CARD, LINE, WHITE, GREY, GREEN, PURPLE = (
    '#080f19','#111d2c','#263950','#eaf2ff','#a6bbd2','#76f1c8','#b59aff')

def version(tag):
    if not re.fullmatch(r'v?[0-9]+\.[0-9]+\.[0-9]+',tag):
        raise ValueError(tag)
    return tuple(map(int,tag.lstrip('v').split('.')))

def latest():
    request=urllib.request.Request('https://api.github.com/repos/'+REPO+'/releases/latest',
        headers={'User-Agent':'NexusLink-Studio/'+VERSION,'Accept':'application/vnd.github+json'})
    with urllib.request.urlopen(request,timeout=6) as response:
        data=json.load(response)
    if data.get('draft') or data.get('prerelease'):
        raise ValueError()
    return version(data['tag_name'])

def updates(parent):
    button=tk.Button(parent,bg=LINE,fg=WHITE,relief='flat',cursor='hand2',
                     font=('Segoe UI',9),disabledforeground=GREY,padx=12)
    button.pack(side='left',padx=22)
    async def check():
        try:
            remote=await asyncio.to_thread(latest)
        except Exception:
            button.config(text='เช็ก GitHub ไม่สำเร็จ  •  ลองใหม่',state='normal')
            return
        name='.'.join(map(str,remote))
        if remote>version(VERSION):
            button.config(text='อัปเดตเป็น '+name+'  ↗',fg=GREEN,state='normal',
                          command=lambda:webbrowser.open('https://github.com/'+REPO+'/releases/latest'))
        else:
            button.config(text='GitHub  '+name+'   •   ไม่มีรุ่นใหม่กว่า   ↻',state='normal')
    def start():
        button.config(state='disabled',text='กำลังตรวจอัปเดต…')
        asyncio.create_task(check())
    button.config(command=start)
    start()

def db(peak):
    return max(-60,20*math.log10(max(1,peak)/32768))

class Studio:
    def __init__(self,parent):
        frame=tk.Frame(parent,bg=BG)
        frame.pack(side='left',fill='y',padx=(14,0))
        self.next=0
        self.old={}
        self.bars=[]
        self.buttons={}
        self.sticks=[]
        self.triggers=[]
        self.seen=0
        self.held={}
        def card(height):
            c=tk.Canvas(frame,bg=CARD,width=370,height=height,highlightthickness=0)
            c.pack(fill='both',expand=True)
            return c
        def title(c,x,y,text,color=WHITE,size=10,anchor='w'):
            return c.create_text(x,y,text=text,fill=color,anchor=anchor,font=('Segoe UI',size,'bold'))
        c=self.mic=card(170)
        title(c,18,24,'Mic test',WHITE,15)
        title(c,350,24,'PEAK   /   dBFS',GREEN,9,'e')
        for y,label,color in [(60,'ไมค์มือถือ',GREEN),(116,'VB-CABLE  •  Output',PURPLE)]:
            title(c,18,y,label,GREY)
            value=title(c,350,y,'—',color,11,'e')
            bars=[c.create_rectangle(19+i*10,y+17,26+i*10,y+31,width=0,fill=LINE) for i in range(33)]
            self.bars.append((value,bars,color))
        tk.Frame(frame,bg=BG,height=14).pack()
        c=self.pad=card(318)
        title(c,18,26,'Gamepad test',WHITE,15)
        self.count=title(c,350,26,'',PURPLE,10,'e')
        for x,key in [(25,'LT'),(247,'RT')]:
            title(c,x,64,key,GREY)
            c.create_rectangle(x+26,60,x+98,68,width=0,fill=LINE)
            self.triggers.append((x+26,c.create_rectangle(x+26,60,x+26,68,width=0,fill=PURPLE)))
        c.create_polygon(28,110,65,95,142,115,228,115,305,95,342,110,365,277,318,289,
                         266,238,104,238,52,289,5,277,smooth=True,fill='#192a40',outline='#314965',width=2)
        def key(x,y,b,label,color=GREEN,w=15,h=15):
            shape=(c.create_rectangle if w!=h else c.create_oval)(x-w,y-h,x+w,y+h,fill=BG,outline=color)
            self.buttons[b]=(shape,title(c,x,y,label,color,10,'center'),color)
        key(74,98,256,'LB',PURPLE,46,12)
        key(296,98,512,'RB',PURPLE,46,12)
        key(162,146,32,'▣',GREY)
        key(208,146,16,'☰',GREY)
        for x,y,b,label,color in [(295,130,32768,'Y','#ffdb70'),(326,161,8192,'B','#ff8597'),
            (264,161,16384,'X','#75baff'),(295,192,4096,'A',GREEN)]:
            key(x,y,b,label,color)
        for x,y,b,label in [(124,192,1,'↑'),(124,244,2,'↓'),(98,218,4,'←'),(150,218,8,'→')]:
            key(x,y,b,label,GREY,12,12)
        for x,y,b,name in [(74,155,64,'L3'),(221,217,128,'R3')]:
            c.create_oval(x-32,y-32,x+32,y+32,outline=LINE,fill=BG,width=3)
            key(x,y,b,name,PURPLE,16,16)
            self.sticks.append((x,y,b))
        self.note=title(c,185,299,'',GREY,10,'center')

    def draw(self,s):
        now=time.perf_counter()
        if now<self.next:return
        self.next=now+.033
        returned=s.monitor.returned if s.monitor else None
        peak=0
        if returned:
            stamp,data=returned[-1]
            if now-stamp<.2:peak=max(map(abs,memoryview(data).cast('h')),default=0)
        for i,(value,bars,color) in enumerate(self.bars):
            level=db((s.peak,peak)[i])
            n=round((level+60)*33/60)
            old=self.old.get(i,0)
            for k in range(min(n,old),max(n,old)):
                self.mic.itemconfig(bars[k],fill=(color if k<30 else '#ffbe71') if k<n else LINE)
            self.old[i]=n
            self.mic.itemconfig(value,text=f'{level:.1f}' if level>-60 else '—')
        mask,lt,rt,*axes=s.pad_state
        mask|=s.flashes
        s.flashes=0
        if not s.active:
            mask=0
            self.seen=0
            self.held.clear()
        self.seen|=s.tested
        c=self.pad
        c.itemconfig(self.count,text=f'{self.seen.bit_count()} / 14  ปุ่ม')
        c.itemconfig(self.note,text='เปิดโหมดจอยเพื่อทดสอบ' if not s.enabled else
                     ('ลองกดปุ่มและหมุนก้านจอย' if s.active else 'รอเชื่อมต่อมือถือ'))
        for b,(shape,label,color) in self.buttons.items():
            if mask&b:self.held[b]=now+.09
            on=self.held.get(b,0)>now
            if self.old.get(('key',b))!=on:
                c.itemconfig(shape,fill=color if on else BG)
                c.itemconfig(label,fill=BG if on else color)
                self.old[('key',b)]=on
        for (x,item),v in zip(self.triggers,(lt,rt)):
            c.coords(item,x,60,x+72*v/255,68)
        for (x,y,b),dx,dy in zip(self.sticks,axes[::2],axes[1::2]):
            scale=16/max(32767,math.hypot(dx,dy))
            x+=dx*scale
            y-=dy*scale
            shape,label,_=self.buttons[b]
            c.coords(shape,x-16,y-16,x+16,y+16)
            c.coords(label,x,y)
