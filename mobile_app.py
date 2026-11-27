"""Tk-thread integration for mobile monitoring; network code never touches Tk."""
import io
import queue
import time
import threading
import tkinter as tk
from tkinter import ttk,messagebox
from PIL import Image,ImageDraw
from pathlib import Path
from mobile_monitor import MobileController,RoundLedger,status_text


class MobileAppMixin:
    def init_mobile(self):
        self.mobile_ledger=RoundLedger();self.mobile=MobileController()
        self.mobile_error_active=False;self.mobile_publish_at=0
        self.mobile_new_round=False
        try:
            for line in Path(__file__).with_name('sync.log').read_text(encoding='utf-8').splitlines()[-30:]:
                self.mobile.observe_log(line)
        except OSError:pass
        self.mobile.update(self.mobile_snapshot())
        try:self.mobile.start()
        except Exception:self.mobile.connection='Telegram 설정을 확인하세요.'

    def mobile_snapshot(self):
        return {'heartbeat':time.time(),'running':self.running,
                'dry':self.dry.get(),
                'preparing':bool(self.setup_busy or self.setup_waiting or self.setup_detecting),
                'stats':self.mobile_ledger.snapshot(),'pending':self.pending[1].uci() if self.pending else None,
                'auto_recover':self.auto_recover.get() if hasattr(self,'auto_recover') else False,
                'recovery':{'inspect':'양쪽 판 확인','confirming':'누락/첫 수 반영 확인','restarting':'새 대국 준비'}.get(self.recovery['phase']) if getattr(self,'recovery',None) else None,
                'status':self.status.get(),'auto_rematch':self.auto_rematch.get(),
                'error_active':self.mobile_error_active,'storage_error':self.mobile_ledger.storage_error}

    def mobile_error(self,text):
        if not hasattr(self,'mobile'):return
        if not self.mobile_error_active:
            self.mobile_ledger.error(text);self.mobile_error_active=True
            self.mobile.update(self.mobile_snapshot())
            self.mobile.notify('🚨 체스 동기화 오류\n'+text+'\n'+status_text(self.mobile.snapshot()))

    def mobile_log(self,text):
        if not hasattr(self,'mobile'):return
        self.mobile.observe_log(time.strftime('%H:%M:%S ')+text)
        if (text.startswith(('중지:','자동 준비 중지:','광고 자동 닫기 중지:','직접 전송 실패:')) or
                any(word in text for word in ('확인 시간 초과','수 판별 대기 12초 초과','두 판이 서로 다르게 변경',
                      '두 창의 첫 수가 다릅니다','수를 하나로 확정할 수 없습니다','빠른 응수가 현재 FEN에서 합법'))):
            self.mobile_error(text)

    def mobile_begin(self,new=False):
        if not hasattr(self,'mobile'):return
        if self.dry.get():return
        self.mobile_ledger.begin(self.side.get(),replace=new or self.mobile_new_round)
        self.mobile_new_round=False;self.mobile_error_active=False

    def mobile_finish(self,result):
        if not hasattr(self,'mobile'):return
        if self.mobile_ledger.finish(result):
            self.mobile.update(self.mobile_snapshot())
            self.mobile.notify('🏁 대국 종료 · '+result+'\n'+status_text(self.mobile.snapshot()))

    def poll_mobile(self):
        if not hasattr(self,'mobile'):return
        for _ in range(5):
            try:action,requested=self.mobile.commands.get_nowait()
            except queue.Empty:break
            if not self.mobile.config.get('enabled'):continue
            if time.time()-requested>20:
                self.mobile.notify('제어 요청이 만료됐습니다. PC 상태를 확인하고 다시 요청하세요.');continue
            try:
                if action=='pause':
                    if getattr(self,'start_after',None):
                        self.root.after_cancel(self.start_after);self.start_after=None
                    self.pause()
                elif action in ('auto_on','auto_off'):
                    self.auto_rematch.set(action=='auto_on');self.save()
                elif action in ('recover_on','recover_off'):
                    self.auto_recover.set(action=='recover_on');self.recovery_option_changed()
                elif action=='boards':
                    images=getattr(self,'latest_images',None)
                    if not images or not all(images):raise ValueError('아직 양쪽 판 캡처가 없습니다.')
                    picture=Image.new('RGB',(1024,548),'#edf1f6')
                    for index,image in enumerate(images):picture.paste(image.resize((512,512)),(index*512,36))
                    draw=ImageDraw.Draw(picture);draw.text((12,10),'GAME',fill='black');draw.text((524,10),'ANALYSIS',fill='black')
                    output=io.BytesIO();picture.save(output,format='PNG')
                    self.mobile.outgoing.put_nowait(('photo',output.getvalue()))
                elif action in ('connect','oscar'):
                    if self.setup_busy or self.setup_waiting or self.setup_detecting:raise ValueError('준비 중입니다. 먼저 일시정지하세요.')
                    if not all(self.regions):raise ValueError('PC에서 두 판 영역을 지정하세요.')
                    if self.dry.get():raise ValueError('시험 모드입니다. PC에서 실제 입력 모드로 바꾸세요.')
                    if action=='connect':self.start()
                    else:
                        self.pause();self.mobile_new_round=True;self.start_rematch()
                elif action=='ad':
                    if self.setup_busy or self.setup_waiting or self.setup_detecting or getattr(self,'recovery',None):raise ValueError('이미 준비/광고 처리/자동 복구 중입니다.')
                    self.launch_offer_dismiss()
                self.mobile.update(self.mobile_snapshot())
                self.mobile.notify('제어 요청 처리: '+{'pause':'일시정지','connect':'현재 판 연결 요청','oscar':'오스카 새 대국 요청',
                     'auto_on':'자동 재대결 켜짐','auto_off':'자동 재대결 꺼짐','recover_on':'오류 자동 복구 켜짐',
                     'recover_off':'오류 자동 복구 꺼짐','ad':'광고 닫기 확인 요청','boards':'체스판 전송'}.get(action,action))
                self.log('휴대폰 제어: '+action)
            except Exception as exc:self.mobile.notify('휴대폰 제어 실패: '+str(exc))
        if time.monotonic()>=self.mobile_publish_at:
            self.mobile_publish_at=time.monotonic()+1
            self.mobile.update(self.mobile_snapshot())


def show_mobile(app):
    if getattr(app,'mobile_window',None) and app.mobile_window.winfo_exists():
        app.mobile_window.lift();return
    dialog=tk.Toplevel(app.root);app.mobile_window=dialog
    dialog.title('휴대폰 알림 · Telegram 제어');dialog.geometry('590x680');dialog.minsize(470,600)
    frame=ttk.Frame(dialog,padding=20);frame.pack(fill='both',expand=True);frame.columnconfigure(0,weight=1)
    ttk.Label(frame,text='휴대폰 알림 · 제어',font=('맑은 고딕',17,'bold')).grid(sticky='w',pady=(0,10))
    description=('1. 휴대폰 Telegram에서 공식 @BotFather → /newbot으로 봇을 만드세요.\n'
                 '2. 받은 토큰을 아래에 붙여넣고 연결을 저장하세요.\n'
                 '3. 연결 코드 표시 → 만든 봇 채팅에 /pair 코드 를 보내세요.\n'
                 '4. 봇 채팅 알림을 켜 두세요. PC는 켜져 있어야 합니다.')
    ttk.Label(frame,text=description,wraplength=530,justify='left').grid(sticky='ew',pady=(0,14))
    ttk.Label(frame,text='봇 토큰 · 이 PC의 Windows 계정으로 암호화해 저장').grid(sticky='w')
    token=tk.StringVar(value=app.mobile.token);enabled=tk.BooleanVar(value=app.mobile.config.get('enabled',False))
    ttk.Entry(frame,textvariable=token,show='●').grid(sticky='ew',pady=(5,8))
    ttk.Checkbutton(frame,text='10분 요약 · 오류 즉시 알림 · 휴대폰 제어 켜기',variable=enabled).grid(sticky='w')
    connection=tk.StringVar();pairing=tk.StringVar(value='연결 코드는 5분 동안만 유효합니다.')
    def save():
        value,active=token.get(),enabled.get()
        save_button.configure(state='disabled');pairing.set('연결을 갱신하고 있습니다…')
        def worker():
            try:
                app.mobile.configure(value,active)
                app.mobile.events.put('저장됨. 연결 코드를 표시해 휴대폰을 등록하세요.' if active else '휴대폰 연결을 껐습니다.')
            except Exception as exc:app.mobile.events.put('연결 설정 실패: '+str(exc))
            app.mobile.events.put('save_finished')
        threading.Thread(target=worker,daemon=True,name='telegram-config').start()
    def pair():
        try:pairing.set('봇 채팅에 보내세요: /pair '+app.mobile.begin_pairing())
        except Exception as exc:messagebox.showerror('휴대폰 연결',str(exc),parent=dialog)
    actions=ttk.Frame(frame);actions.grid(sticky='ew',pady=12)
    save_button=ttk.Button(actions,text='연결 저장',command=save);save_button.pack(side='left')
    ttk.Button(actions,text='연결 코드 표시',command=pair).pack(side='left',padx=8)
    ttk.Button(actions,text='알림 시험',command=lambda:app.mobile.notify('📱 알림 시험\n'+status_text(app.mobile.snapshot()))).pack(side='left')
    ttk.Entry(frame,textvariable=pairing,state='readonly').grid(sticky='ew',pady=(0,10))
    ttk.Label(frame,textvariable=connection,wraplength=530).grid(sticky='ew',pady=(0,10))
    summary=tk.StringVar()
    ttk.Label(frame,textvariable=summary,wraplength=530,justify='left').grid(sticky='ew')
    ttk.Label(frame,text='누적 판 수는 이 기능 추가 이후부터 기록합니다. 완료와 재시작 중단을 구분합니다.\n'
              '인터넷·Telegram 알림 설정·PC 절전 상태에 따라 수신이 지연될 수 있습니다.',
              wraplength=530,style='Muted.TLabel').grid(sticky='ew',pady=14)
    def refresh():
        if not dialog.winfo_exists():return
        while True:
            try:event=app.mobile.events.get_nowait()
            except queue.Empty:break
            if event=='save_finished':save_button.configure(state='normal')
            else:pairing.set(event)
        connection.set('연결 상태: '+app.mobile.connection+' · 등록 계정: '+('있음' if app.mobile.config.get('owner_id') else '없음'))
        summary.set(status_text(app.mobile.snapshot()))
        dialog.after(1000,refresh)
    refresh()
