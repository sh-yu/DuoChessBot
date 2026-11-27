"""Compact, resizable Tk interface for the board synchronizer."""
import tkinter as tk
from tkinter import ttk
from mobile_app import show_mobile


def build_ui(app):
    style=ttk.Style(app.root)
    style.theme_use('clam')
    style.configure('.',font=('맑은 고딕',10),background='#f3f5f8',foreground='#243248')
    style.configure('Title.TLabel',font=('맑은 고딕',20,'bold'))
    style.configure('Muted.TLabel',foreground='#69778b')
    style.configure('Card.TFrame',background='white',borderwidth=1,relief='solid')
    style.configure('Card.TLabel',background='white')
    style.configure('CardTitle.TLabel',background='white',font=('맑은 고딕',12,'bold'))
    style.configure('TButton',padding=(12,9),borderwidth=0)
    style.configure('Primary.TButton',background='#3067df',foreground='white')
    style.map('Primary.TButton',background=[('active','#2457c0')])
    style.configure('Stop.TButton',foreground='#b83c4a')
    app.root.configure(background='#f3f5f8')
    outer=ttk.Frame(app.root,padding=18)
    outer.grid(sticky='nsew')
    app.root.columnconfigure(0,weight=1);app.root.rowconfigure(0,weight=1)
    outer.columnconfigure(0,weight=1);outer.rowconfigure(5,weight=1)
    heading=ttk.Frame(outer);heading.grid(row=0,column=0,sticky='ew',pady=(0,14))
    heading.columnconfigure(0,weight=1)
    ttk.Label(heading,text='체스 동기화',style='Title.TLabel').grid(row=0,column=0,sticky='w')
    own=ttk.Frame(heading);own.grid(row=0,column=1,sticky='e')
    ttk.Label(own,text='내 색 · ',style='Muted.TLabel').pack(side='left')
    ttk.Label(own,textvariable=app.side).pack(side='left')
    toolbar=ttk.Frame(outer);toolbar.grid(row=1,column=0,sticky='ew',pady=(0,14))
    for col in range(3):toolbar.columnconfigure(col,weight=1,uniform='actions')
    for col,(text,command,button_style) in enumerate([
        ('새 대국 시작',app.start_new_game,'Primary.TButton'),
        ('현재 판 연결',app.start,'TButton'),
        ('일시정지 · F8',app.pause,'Stop.TButton')]):
        ttk.Button(toolbar,text=text,command=command,style=button_style).grid(row=0,column=col,sticky='ew',padx=(0,8 if col<2 else 0))
    boards=ttk.Frame(outer);boards.grid(row=2,column=0,sticky='ew')
    app.region_labels=[];app.previews=[];app.board_cards=[]
    for index,title in enumerate(['대국 창','분석 창 · En Croissant']):
        card=ttk.Frame(boards,style='Card.TFrame',padding=12)
        info=ttk.Frame(card,style='Card.TFrame',borderwidth=0)
        ttk.Label(info,text=title,style='CardTitle.TLabel').pack(anchor='w')
        label=ttk.Label(info,text='영역 미지정',style='Card.TLabel')
        label.pack(anchor='w',pady=(4,8));app.region_labels.append(label)
        ttk.Button(info,text='캡처 영역 조절',command=lambda i=index:app.select(i)).pack(anchor='w')
        preview=ttk.Label(card,style='Card.TLabel',anchor='center')
        app.previews.append(preview);app.board_cards.append((card,info,preview))
    status=ttk.Frame(outer);status.grid(row=3,column=0,sticky='ew',pady=(12,6))
    status.columnconfigure(0,weight=1)
    status_label=ttk.Label(status,textvariable=app.status,wraplength=800)
    status_label.grid(row=0,column=0,sticky='ew')
    detail=ttk.Label(status,textvariable=app.detail,style='Muted.TLabel',wraplength=800)
    detail.grid(row=1,column=0,sticky='ew',pady=(4,0))
    log_header=ttk.Frame(outer);log_header.grid(row=4,column=0,sticky='ew',pady=(6,6))
    log_header.columnconfigure(0,weight=1)
    ttk.Label(log_header,text='진행 로그',font=('맑은 고딕',11,'bold')).grid(row=0,column=0,sticky='w')
    ttk.Button(log_header,text='고급 설정',command=lambda:show_advanced(app)).grid(row=0,column=1,sticky='e')
    ttk.Button(log_header,text='휴대폰 알림',command=lambda:show_mobile(app)).grid(row=0,column=2,sticky='e',padx=(8,0))
    logframe=ttk.Frame(outer);logframe.grid(row=5,column=0,sticky='nsew')
    logframe.columnconfigure(0,weight=1);logframe.rowconfigure(0,weight=1)
    app.logbox=tk.Text(logframe,height=6,wrap='word',state='disabled',font=('맑은 고딕',9),
                       background='#fff',foreground='#3c4b60',relief='flat',padx=12,pady=10,
                       highlightthickness=1,highlightbackground='#dce2ec')
    app.logbox.grid(row=0,column=0,sticky='nsew')
    scrollbar=ttk.Scrollbar(logframe,command=app.logbox.yview)
    scrollbar.grid(row=0,column=1,sticky='ns');app.logbox.configure(yscrollcommand=scrollbar.set)
    ttk.Label(outer,text='F8 일시정지  ·  캡처 영역은 8×8 판만 포함하세요.',style='Muted.TLabel').grid(row=6,column=0,sticky='w',pady=(10,0))
    app.preview_size=180
    app.layout_job=None
    def layout():
        app.layout_job=None
        width=app.root.winfo_width();height=app.root.winfo_height()
        wide=width>=720
        app.preview_size=max(80,min(220 if wide else 125,(height-(540 if wide else 450))//(1 if wide else 2),(width-110)//2))
        for col in range(2):boards.columnconfigure(col,weight=1 if wide or col==0 else 0,uniform='cards' if wide else '')
        for index,(card,info,preview) in enumerate(app.board_cards):
            card.grid(row=0 if wide else index,column=index if wide else 0,sticky='nsew',
                      padx=(0,10) if wide and index==0 else 0,pady=(0,8) if not wide and index==0 else 0)
            info.grid_forget();preview.grid_forget()
            card.columnconfigure(0,weight=1 if wide else 0);card.columnconfigure(1,weight=0 if wide else 1)
            info.grid(row=0,column=0 if wide else 1,sticky='nw',padx=0 if wide else (14,0))
            preview.grid(row=1 if wide else 0,column=0,sticky='n',pady=(10,0) if wide else 0)
        status_label.configure(wraplength=max(300,width-50));detail.configure(wraplength=max(300,width-50))
    def resize(event):
        if event.widget is app.root:
            if app.layout_job:app.root.after_cancel(app.layout_job)
            app.layout_job=app.root.after(80,layout)
    app.root.bind('<Configure>',resize,add='+');app.root.after_idle(layout)


def show_advanced(app):
    if getattr(app,'advanced_window',None) and app.advanced_window.winfo_exists():
        app.advanced_window.lift();return
    dialog=tk.Toplevel(app.root);app.advanced_window=dialog
    dialog.title('동기화 고급 설정');dialog.geometry('560x600');dialog.minsize(450,560)
    frame=ttk.Frame(dialog,padding=20);frame.pack(fill='both',expand=True)
    frame.columnconfigure(1,weight=1)
    ttk.Label(frame,text='고급 설정',style='Title.TLabel').grid(row=0,column=0,columnspan=2,sticky='w',pady=(0,18))
    for row,(label,var,values) in enumerate([
        ('동기화 방향',app.sync_mode,['양방향','대국 → 분석','분석 → 대국']),
        ('입력 방식',app.input_mode,['클릭','드래그'])],1):
        ttk.Label(frame,text=label).grid(row=row,column=0,sticky='w',padx=(0,15),pady=6)
        box=ttk.Combobox(frame,textvariable=var,values=values,state='readonly',width=18)
        box.grid(row=row,column=1,sticky='ew');box.bind('<<ComboboxSelected>>',lambda e:app.pause())
    for row,label,var,limits in [(3,'변화 임계값',app.threshold,(3,60,1)),(4,'안정 대기(초)',app.delay,(.08,3,.04))]:
        ttk.Label(frame,text=label).grid(row=row,column=0,sticky='w',pady=6)
        ttk.Spinbox(frame,textvariable=var,from_=limits[0],to=limits[1],increment=limits[2],width=8).grid(row=row,column=1,sticky='w')
    ttk.Checkbutton(frame,text='시험 모드 · 클릭하지 않고 감지만 확인',variable=app.dry,command=app.pause).grid(row=5,column=0,columnspan=2,sticky='w',pady=8)
    ttk.Checkbutton(frame,text='판 방향 자동 인식',variable=app.auto_direction,command=app.pause).grid(row=6,column=0,columnspan=2,sticky='w')
    directions=ttk.Frame(frame);directions.grid(row=7,column=0,columnspan=2,sticky='ew',pady=6)
    for i,label in enumerate(['대국 흑 아래','분석 흑 아래']):
        ttk.Checkbutton(directions,text=label,variable=app.flips[i],command=app.manual_orientation).pack(side='left',padx=(0,15))
    ttk.Checkbutton(frame,text='FEN으로 합법 수 검증',variable=app.validate_fen,command=app.pause).grid(row=8,column=0,columnspan=2,sticky='w',pady=(10,6))
    ttk.Entry(frame,textvariable=app.fen).grid(row=9,column=0,columnspan=2,sticky='ew')
    ttk.Label(frame,text='중간 판을 연결할 때만 현재 FEN을 입력하세요.',style='Muted.TLabel').grid(row=10,column=0,columnspan=2,sticky='w',pady=6)
    ttk.Checkbutton(frame,text='종료 후 오스카 자동 재대결',variable=app.auto_rematch).grid(row=11,column=0,columnspan=2,sticky='w',pady=6)
    ttk.Checkbutton(frame,text='오류 자동 복구 · 복원 불가 시 오스카 새 대국',variable=app.auto_recover,
                    command=app.recovery_option_changed).grid(row=12,column=0,columnspan=2,sticky='w',pady=6)
    ttk.Button(frame,text='저장 후 닫기',command=lambda:(app.save(),dialog.destroy()),style='Primary.TButton').grid(row=13,column=0,columnspan=2,sticky='e',pady=(12,0))
