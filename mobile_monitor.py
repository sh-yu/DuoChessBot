"""Persistent round accounting and a private Telegram mobile controller.

Network workers only exchange immutable snapshots and queued requests with Tk.
"""
import base64
import copy
import ctypes
import datetime as dt
import json
import queue
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

ROOT=Path(__file__).resolve().parent


def atomic_json(path,data):
    temporary=path.with_suffix(path.suffix+'.tmp')
    temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    temporary.replace(path)


def protect_secret(value,decode=False):
    """Windows DPAPI binds the bot token to this Windows user account."""
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]
    raw=base64.b64decode(value) if decode else value.encode('utf-8')
    buffer=ctypes.create_string_buffer(raw)
    source=Blob(len(raw),ctypes.cast(buffer,ctypes.POINTER(ctypes.c_ubyte)));target=Blob()
    function=ctypes.windll.crypt32.CryptUnprotectData if decode else ctypes.windll.crypt32.CryptProtectData
    if not function(ctypes.byref(source),None,None,None,None,1,ctypes.byref(target)):
        raise OSError('Telegram 토큰을 Windows 계정으로 보호/복원하지 못했습니다.')
    try:result=ctypes.string_at(target.data,target.size)
    finally:ctypes.windll.kernel32.LocalFree(target.data)
    return result.decode('utf-8') if decode else base64.b64encode(result).decode('ascii')


class RoundLedger:
    def __init__(self,path=None):
        self.path=Path(path) if path else ROOT/'mobile_stats.json'
        self.data={'since':time.time(),'started':0,'completed':0,'interrupted':0,
                   'current':None,'errors':0,'last_error':None,'history':[], 'recoveries':0,'recovery_restarts':0}
        self.storage_error=None
        try:
            if self.path.exists():
                saved=json.loads(self.path.read_text(encoding='utf-8'))
                if not isinstance(saved,dict):raise ValueError('Invalid statistics')
                self.data.update(saved)
        except (OSError,ValueError):self.storage_error='대국 통계 파일을 읽지 못했습니다. 이전 기록을 확인하세요.'

    def save(self):
        try:atomic_json(self.path,self.data)
        except OSError:self.storage_error='대국 통계 저장 실패'

    def begin(self,color,replace=False):
        if self.data['current'] and not replace:return
        if self.data['current']:
            self.data['interrupted']+=1
            self._archive('재시작으로 중단')
        self.data['started']+=1
        self.data['current']={'number':self.data['started'],'color':color,'started_at':time.time(),
                              'plies':0,'last_move':None,'last_confirmed':None}
        self.save()

    def _archive(self,result):
        item=dict(self.data['current']);item.update(result=result,ended_at=time.time())
        self.data['history']=(self.data['history']+[item])[-100:]
        self.data['current']=None

    def finish(self,result):
        if not self.data['current']:return False
        self.data['completed']+=1;self._archive(result);self.save();return True

    def confirm(self,move):
        if self.data['current']:
            self.data['current']['plies']+=1
            self.data['current']['last_move']=move
            self.data['current']['last_confirmed']=time.time();self.save()

    def error(self,text):
        self.data['errors']+=1;self.data['last_error']={'text':text,'at':time.time()};self.save()

    def recovered(self,restarted=False):
        self.data['recoveries']+=1
        if restarted:self.data['recovery_restarts']+=1
        self.save()

    def snapshot(self):return copy.deepcopy(self.data)


def status_text(state,now=None):
    now=time.time() if now is None else now
    stats=state.get('stats',{});current=stats.get('current')
    age=now-state.get('heartbeat',0)
    if age>20:health='응답 지연 · PC 프로그램 상태 확인 필요'
    elif state.get('recovery'):health='자동 복구 중 · '+state['recovery']
    elif state.get('error_active'):health='오류로 정지 · 확인 필요'
    elif state.get('preparing'):health='새 대국/광고 처리 중'
    elif state.get('dry'):health='시험 모드 · 실제 입력 없음'
    elif not state.get('running'):health='일시정지'
    elif current and now-(current.get('last_confirmed') or current['started_at'])>90:
        health='수 진행 대기 90초 이상 · 정상 진행 여부 확인 필요'
    else:health='동기화 동작 중'
    lines=['♟ 체스 동기화',health,
           f"기록 시작 후 누적 {stats.get('started',0)}판 · 완료 {stats.get('completed',0)}판 · 재시작 중단 {stats.get('interrupted',0)}판"]
    if current:
        lines.append(f"현재 {current['number']}번째 판 · 내 색 {current['color']} · 확인된 반수 {current['plies']}")
        if current.get('last_confirmed'):
            lines.append(f"마지막 반영 {current['last_move']} · {max(0,int(now-current['last_confirmed']))}초 전")
    if state.get('pending'):lines.append('입력 확인 중: '+state['pending'])
    lines.append('자동 재대결: '+('켜짐' if state.get('auto_rematch') else '꺼짐'))
    lines.append('오류 자동 복구: '+('켜짐' if state.get('auto_recover') else '꺼짐')+
                 f" · 복구 {stats.get('recoveries',0)}회 (새 판 {stats.get('recovery_restarts',0)}회)")
    if state.get('status'):lines.append('상태: '+state['status'][:450])
    if stats.get('last_error'):
        error=stats['last_error'];stamp=dt.datetime.fromtimestamp(error['at']).strftime('%m/%d %H:%M')
        lines.append(f"최근 오류 ({stamp}): {error['text'][:350]}")
    if state.get('storage_error'):lines.append(state['storage_error'])
    return '\n'.join(lines)


class TelegramAPI:
    def __init__(self,token):
        if not re.fullmatch(r'\d+:[A-Za-z0-9_-]{20,}',token):raise ValueError('봇 토큰 형식을 확인하세요.')
        self.token=token

    def call(self,method,**data):
        request=urllib.request.Request('https://api.telegram.org/bot'+self.token+'/'+method,
                    data=json.dumps(data).encode(),headers={'Content-Type':'application/json'})
        try:
            with urllib.request.urlopen(request,timeout=30) as response:body=json.load(response)
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f'Telegram API 오류 {exc.code} · 토큰/네트워크/중복 실행을 확인하세요.') from None
        except (OSError,ValueError):raise RuntimeError('Telegram 연결 실패 · 인터넷 연결을 확인하세요.') from None
        if not body.get('ok'):raise RuntimeError('Telegram 요청 거부 · 봇 설정을 확인하세요.')
        return body.get('result')

    def photo(self,chat_id,png):
        boundary='chess'+secrets.token_hex(12)
        data=(f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat_id}\r\n'
              f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="boards.png"\r\n'
              'Content-Type: image/png\r\n\r\n').encode()+png+f'\r\n--{boundary}--\r\n'.encode()
        request=urllib.request.Request('https://api.telegram.org/bot'+self.token+'/sendPhoto',data=data,
                    headers={'Content-Type':'multipart/form-data; boundary='+boundary})
        try:
            with urllib.request.urlopen(request,timeout=30) as response:body=json.load(response)
        except (OSError,ValueError):raise RuntimeError('체스판 이미지 전송 실패') from None
        if not body.get('ok'):raise RuntimeError('체스판 이미지 전송 거부')


class MobileController:
    def __init__(self,config_path=None,api_factory=TelegramAPI,clock=time.time):
        self.path=Path(config_path) if config_path else ROOT/'mobile_settings.json'
        self.api_factory=api_factory;self.clock=clock
        self.lock=threading.Lock();self.state={};self.logs=deque(maxlen=30)
        self.commands=queue.Queue(maxsize=32);self.outgoing=queue.Queue(maxsize=100)
        self.events=queue.Queue();self.stop_event=threading.Event();self.threads=[]
        self.config={'enabled':False,'interval_minutes':10,'chat_id':None,'owner_id':None,'offset':0}
        self.token='';self.api=None;self.nonce=secrets.token_hex(4);self.confirmation=None
        self.pair_code=None;self.pair_until=0;self.last_notice={};self.connection='미연결'
        self.next_summary=clock()+600;self.error_active=False;self.last_watchdog=False
        self.load()

    def load(self):
        try:
            if not self.path.exists():return
            saved=json.loads(self.path.read_text(encoding='utf-8'))
            self.config.update({k:v for k,v in saved.items() if k!='protected_token'})
            if saved.get('protected_token'):self.token=protect_secret(saved['protected_token'],True)
        except (OSError,ValueError,TypeError,AttributeError):self.connection='설정 복원 실패 · PC에서 다시 연결하세요.';self.config['enabled']=False

    def save(self):
        with self.lock:
            saved=dict(self.config)
            if self.token:saved['protected_token']=protect_secret(self.token)
            atomic_json(self.path,saved)

    def configure(self,token,enabled=True):
        self.config['enabled']=False
        if self.threads and not self.stop(timeout=31):raise RuntimeError('이전 연결 종료를 기다린 뒤 다시 시도하세요.')
        for pending in (self.commands,self.outgoing):
            while True:
                try:pending.get_nowait()
                except queue.Empty:break
        token=token.strip();api=self.api_factory(token) if enabled else None
        if token!=self.token:
            self.config.update(chat_id=None,owner_id=None,offset=0)
        self.token=token;self.api=api;self.config['enabled']=enabled
        self.save();self.start()

    def start(self):
        if not self.config.get('enabled') or not self.token:return
        self.api=self.api or self.api_factory(self.token)
        self.stop_event=threading.Event();self.nonce=secrets.token_hex(4)
        self.next_summary=self.clock()+600
        self.threads=[threading.Thread(target=target,daemon=True,name=name) for target,name in
                      [(self.poll_loop,'telegram-controls'),(self.send_loop,'telegram-notifications')]]
        for thread in self.threads:thread.start()

    def stop(self,timeout=.05):
        self.stop_event.set()
        for thread in self.threads:thread.join(timeout=timeout)
        alive=any(thread.is_alive() for thread in self.threads)
        if not alive:self.threads=[]
        return not alive

    def begin_pairing(self):
        if not self.config.get('enabled'):raise ValueError('봇 토큰을 저장하고 연결을 켜세요.')
        self.pair_code=secrets.token_hex(4).upper();self.pair_until=self.clock()+300
        return self.pair_code

    def update(self,state):
        with self.lock:self.state=copy.deepcopy(state)

    def snapshot(self):
        with self.lock:return copy.deepcopy(self.state)

    def observe_log(self,text):
        with self.lock:self.logs.append(text)

    def notify(self,text,key=None):
        if not self.config.get('enabled') or not self.config.get('chat_id'):return
        now=self.clock()
        if key and now-self.last_notice.get(key,0)<60:return
        if key:self.last_notice[key]=now
        stamp=dt.datetime.fromtimestamp(now).strftime('%m/%d %H:%M:%S')
        try:self.outgoing.put_nowait(('text',(stamp+'\n'+text)[:3900]))
        except queue.Full:self.connection='알림 대기열이 가득 찼습니다.'

    def keyboard(self):
        rows=[[('상태','status'),('양쪽 판 보기','boards')],[('일시정지','pause'),('최근 로그','logs')],
              [('현재 판 연결','connect'),('오스카 새 대국','oscar')],
              [('자동 재대결 켜기','auto_on'),('자동 재대결 끄기','auto_off')],
              [('오류 복구 켜기','recover_on'),('오류 복구 끄기','recover_off')],
              [('슈퍼 광고 닫기','ad')]]
        return {'inline_keyboard':[[{'text':text,'callback_data':self.nonce+':'+action} for text,action in row] for row in rows]}

    def message(self,text,keyboard=None):
        return self.api.call('sendMessage',chat_id=self.config['chat_id'],text=text[:3900],
                             reply_markup=keyboard or self.keyboard())

    def handle_update(self,update):
        callback=update.get('callback_query');message=callback.get('message',{}) if callback else update.get('message',{})
        sender=callback.get('from',{}) if callback else message.get('from',{})
        chat=message.get('chat',{});text=message.get('text','').strip()
        if chat.get('type')!='private' or sender.get('is_bot') or chat.get('id')!=sender.get('id'):return
        # Old queued text commands must not start a round after PC reconnection.
        if not callback and abs(self.clock()-message.get('date',0))>120:return
        if text.startswith('/pair '):
            if (self.pair_code and self.clock()<self.pair_until and
                    secrets.compare_digest(text[6:].strip(),self.pair_code)):
                self.config.update(chat_id=chat['id'],owner_id=sender['id'])
                self.next_summary=self.clock()+600
                self.pair_code=None;self.save();self.events.put('휴대폰 계정 연결 완료')
                self.message('휴대폰 연결 완료. 10분 요약·오류 즉시 알림을 보냅니다.\n'+status_text(self.snapshot(),self.clock()))
            return
        if chat.get('id')!=self.config.get('chat_id') or sender.get('id')!=self.config.get('owner_id'):return
        if callback:
            self.api.call('answerCallbackQuery',callback_query_id=callback['id'])
            value=callback.get('data','')
            if not value.startswith(self.nonce+':'):
                self.message('이전 실행의 버튼입니다. 새 버튼을 이용하세요.');return
            action=value.split(':',1)[1]
        else:action={'/start':'status','/status':'status','/logs':'logs','/pause':'pause'}.get(text.split('@')[0])
        if action=='status':self.message(status_text(self.snapshot(),self.clock()));return
        if action=='logs':
            with self.lock:lines=list(self.logs)
            self.message('최근 로그\n'+'\n'.join(lines[-18:]));return
        if action in ('oscar','connect'):
            code=secrets.token_hex(4);self.confirmation=(code,action,self.clock()+60)
            description=('진행 중인 판을 종료하고 오스카 새 대국을 시작합니다.' if action=='oscar' else
                         '양쪽 판이 같은 위치인지 ‘양쪽 판 보기’로 확인한 뒤 연결하세요. 현재 비교 기준을 다시 설정합니다.')
            self.message(description,{'inline_keyboard':[[{'text':'확인 후 실행','callback_data':self.nonce+':confirm_'+code}]]});return
        if action and action.startswith('confirm_'):
            saved=self.confirmation;self.confirmation=None
            if not saved or self.clock()>saved[2] or not secrets.compare_digest(action[8:],saved[0]):
                self.message('확인이 만료됐습니다. 다시 요청하세요.');return
            action=saved[1]
        if action in ('pause','connect','oscar','auto_on','auto_off','recover_on','recover_off','ad','boards'):
            try:self.commands.put_nowait((action,self.clock()))
            except queue.Full:self.message('제어 요청이 많습니다. 잠시 후 다시 시도하세요.')

    def poll_loop(self):
        while not self.stop_event.is_set():
            try:
                updates=self.api.call('getUpdates',offset=self.config['offset'],timeout=15,
                                      allowed_updates=['message','callback_query'])
                for update in updates:
                    if self.stop_event.is_set():break
                    if update['update_id']<self.config['offset']:continue
                    # Persist before dispatch: never replay game actions after a crash.
                    self.config['offset']=update['update_id']+1;self.save()
                    self.handle_update(update)
                self.connection='연결됨' if self.config.get('chat_id') else '봇 연결됨 · 휴대폰 등록 대기'
            except Exception as exc:
                self.connection=str(exc)[:160];self.stop_event.wait(5)

    def send_once(self):
        state=self.snapshot();now=self.clock()
        stalled=bool(state and now-state.get('heartbeat',now)>20)
        if stalled and not self.last_watchdog:self.notify('⚠ PC 프로그램 응답이 20초 이상 없습니다.\n'+status_text(state,now),'watchdog')
        self.last_watchdog=stalled
        if now>=self.next_summary:
            self.notify('10분 진행 요약\n'+status_text(state,now));self.next_summary=now+600
        try:kind,value=self.outgoing.get_nowait()
        except queue.Empty:return
        try:
            if kind=='photo':self.api.photo(self.config['chat_id'],value)
            else:self.message(value)
            self.connection='연결됨'
        except Exception as exc:
            self.connection=str(exc)[:160]
            # Retry with a bounded queue; do not silently drop error notifications.
            try:self.outgoing.put_nowait((kind,value))
            except queue.Full:pass
            raise

    def send_loop(self):
        while not self.stop_event.is_set():
            try:self.send_once();self.stop_event.wait(.5)
            except Exception:self.stop_event.wait(5)
