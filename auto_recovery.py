"""Bounded, cancellable recovery using complete piece maps and legal history."""
import threading
import time
from collections import deque

import chess
from PIL import ImageOps,ImageStat
from chess_vision import classify


def position_key(board):
    return tuple(sorted((square,piece.symbol()) for square,piece in board.piece_map().items()))


def observe_position(image,flipped,templates,tile_for,edge_density):
    """Reject uncertain pieces; equal occupancy alone cannot prove equal boards."""
    result={}
    for square in chess.SQUARES:
        tile=tile_for(image,square,flipped)
        if edge_density(tile)<=.045:continue
        tone=ImageStat.Stat(ImageOps.grayscale(tile).crop((18,14,26,30))).median[0]
        color=tone>160
        kind=classify(tile,templates,color,list(range(1,7)))
        if kind is None:return None
        result[square]=chess.Piece(kind,color).symbol()
    if list(result.values()).count('K')!=1 or list(result.values()).count('k')!=1:return None
    if len(result)>32:return None
    return tuple(sorted(result.items()))


def legal_recovery_plan(board,observed):
    """Find a unique common legal prefix and at most one missing move.

    The snapshots can be at the saved position or at most two plies ahead.
    Divergent positions, unclassified pieces and ambiguous paths are rejected.
    """
    if board is None or not board.is_valid() or any(value is None for value in observed):return None
    targets=set(observed);matches={key:[] for key in targets}
    def visit(position,path):
        key=position_key(position)
        if key in matches:matches[key].append((path,position.copy(stack=False)))
        if len(path)>=2:return
        for move in list(position.legal_moves):
            following=position.copy(stack=False);following.push(move);visit(following,path+(move,))
    visit(board,())
    pairs=[]
    for first,p0 in matches[observed[0]]:
        for second,p1 in matches[observed[1]]:
            if first==second:pairs.append((first,p0,None,None))
            elif len(first)==len(second)+1 and first[:-1]==second:pairs.append((second,p1,0,first[-1]))
            elif len(second)==len(first)+1 and second[:-1]==first:pairs.append((first,p0,1,second[-1]))
    if len(pairs)!=1:return None
    path,position,source,move=pairs[0]
    return {'confirmed':path,'position':position,'source':source,'move':move}


class AutoRecoveryMixin:
    def init_recovery(self):
        self.recovery=None;self.recovery_armed=False;self.recovery_cancel=threading.Event()
        self.recovery_restarts=deque();self.recovery_serial=0

    def cancel_recovery(self):
        if not hasattr(self,'recovery'):return
        was_active=self.recovery is not None
        self.recovery_cancel.set();self.recovery=None;self.recovery_armed=False
        if was_active:self.log('자동 복구 취소 · 수동 일시정지 유지')

    def recovery_option_changed(self):
        if not self.auto_recover.get() and getattr(self,'recovery',None):self.pause()
        elif self.auto_recover.get() and (self.running or self.setup_busy or self.setup_waiting):self.recovery_armed=True
        self.save()

    def request_recovery(self,reason):
        if (not hasattr(self,'auto_recover') or not self.auto_recover.get() or self.dry.get()
                or not getattr(self,'recovery_armed',False) or not all(self.regions)):return False
        current=getattr(self,'recovery',None)
        if current and current['phase'] not in ('restarting','confirming'):return True
        now=time.monotonic()
        self.recovery_cancel.set();self.recovery_cancel=threading.Event()
        self.recovery_serial+=1
        self.recovery={'id':self.recovery_serial,'phase':'inspect','reason':reason,'due':now+2,
                       'deadline':now+15,'stable':None,'probe_started':False,'probe_done':False,
                       'next_scan':now+2,'restarted':bool(current and current['restarted']),
                       'local_tries':current.get('local_tries',0) if current else 0}
        self.running=False;self.stable=[None,None]
        self.board_boxes=[None,None];self.next_geometry_check=0
        self.root.iconify()
        self.log('자동 복구 대기 · '+reason+' · 2초 후 광고/양쪽 말 배치 확인')
        if hasattr(self,'mobile'):
            self.mobile.notify('🛠 자동 복구 시작 · '+reason+'\n양쪽 판을 확인하고, 복원 불가 시 오스카 새 대국으로 전환합니다.')
        return True

    def launch_recovery_probe(self):
        from round_automation import OscarGameUI
        state=self.recovery;state['probe_started']=True
        serial=state['id'];generation=self.setup_id;cancelled=self.recovery_cancel
        def worker():
            initialized=False;message=None
            try:
                import pythoncom
                pythoncom.CoInitialize();initialized=True
                ui=OscarGameUI(cancelled.is_set,report=lambda text:self.setup_events.put((generation,'log',text)))
                deadline=time.monotonic()+10
                while not cancelled.is_set() and time.monotonic()<deadline:
                    if not ui.dismiss_super_offer():break
                    time.sleep(.3)
            except Exception as exc:message=str(exc)
            finally:
                if initialized:pythoncom.CoUninitialize()
                self.setup_events.put((generation,'recovery_probe',(serial,message)))
        threading.Thread(target=worker,daemon=True,name='recovery-offer-probe').start()

    def recovery_probe_result(self,value):
        serial,message=value
        if not self.recovery or self.recovery['id']!=serial:return
        self.recovery['probe_done']=True
        if message:self.log('자동 복구 화면 확인: '+message)

    def recovery_success(self,description):
        state=getattr(self,'recovery',None)
        if not state:return
        self.recovery_cancel.set();self.recovery=None;self.recovery_armed=True
        if hasattr(self,'mobile'):
            self.mobile_error_active=False
            self.mobile_ledger.recovered(state['restarted'])
            self.mobile.update(self.mobile_snapshot())
            self.mobile.notify('✅ 자동 복구 완료 · '+description)
        self.log('자동 복구 완료 · '+description)

    def recovery_restart(self):
        now=time.monotonic()
        while self.recovery_restarts and now-self.recovery_restarts[0]>=600:self.recovery_restarts.popleft()
        if len(self.recovery_restarts)>=3:
            self.recovery_cancel.set();self.recovery=None;self.recovery_armed=False
            self.log('자동 복구 한도 도달 · 10분 안에 새 대국 복구 3회 · 수동 확인 대기')
            if hasattr(self,'mobile'):self.mobile.notify('🚨 자동 복구 한도 도달 · 반복 재시작을 중지했습니다. PC의 창/엔진/영역을 확인하세요.')
            return
        self.recovery_cancel.set();self.recovery_restarts.append(now)
        if hasattr(self,'setup_cancel'):self.setup_cancel.set()
        if hasattr(self,'setup_snapshot_ready'):self.setup_snapshot_ready.set()
        self.recovery['phase']='restarting';self.recovery['restarted']=True
        self.log('자동 복구 · 현재 위치 복원 불가 · 오스카 새 대국으로 전환')
        if hasattr(self,'mobile'):self.mobile.notify('♟ 현재 판 복원 불가 · 오스카 새 대국으로 자동 복구합니다.')
        self.pending=None;self.pending_squares=None
        self.start_rematch()

    def poll_recovery(self,images):
        state=getattr(self,'recovery',None)
        if not state:return False
        if not self.auto_recover.get():self.pause();return True
        if state['phase'] in ('restarting','confirming'):return False  # Existing setup/move confirmation owns these phases.
        now=time.monotonic()
        if now<state['due']:return True
        if now>=state['deadline']:
            self.recovery_restart();return True
        if not state['probe_started']:self.launch_recovery_probe()
        if not state['probe_done'] or not all(images):return True
        from chess_sync import frame_moving,tile_for,edge_density,move_squares,game_end_state,resolve_orientations
        if game_end_state(images[0]):self.recovery_restart();return True
        previous=state['stable']
        if previous is None or any(frame_moving(a,b) for a,b in zip(previous[1],images)):
            state['stable']=(now,[image.copy() for image in images]);return True
        if now-previous[0]<.6 or now<state['next_scan']:return True
        state['next_scan']=now+2
        base=getattr(self,'shadow_board',None)
        if base is None:
            self.recovery_restart();return True
        flips=resolve_orientations(images,[value.get() for value in self.flips]) if self.auto_direction.get() else [value.get() for value in self.flips]
        observed=[observe_position(images[i],flips[i],self.piece_templates[i],tile_for,edge_density) for i in range(2)]
        plan=legal_recovery_plan(base,observed)
        if plan is None:return True
        import ctypes
        if self.recovery_cancel.is_set() or ctypes.windll.user32.GetAsyncKeyState(0x77)&0x8001:
            self.pause();return True
        if plan['move'] is not None and state['local_tries']>=2:
            self.recovery_restart();return True
        if state['reason']=='progress_stalled' and plan['move'] is None:
            self.recovery_restart();return True
        for variable,value in zip(self.flips,flips):variable.set(value)
        for move in plan['confirmed']:self.record_shadow(move)
        if self.validate_fen.get():self.board=plan['position'].copy();self.fen.set(self.board.fen())
        self.baselines=list(images);self.pending=None;self.pending_squares=None;self.stable=[None,None]
        self.last_diagnostic=None;self.uncertain_since=None;self.transient_since=None
        self.promotion_wait=None;self.last_activity=now;self.analysis_probe_busy=False
        self.running=True
        if plan['move'] is not None:
            # Keep recovery active until the retried relay is actually acknowledged.
            state['phase']='confirming';state['deadline']=now+15
            state['local_tries']+=1
            move=plan['move'];self.transmit(plan['source'],move,images,expected_squares=move_squares(plan['position'],move))
            self.log('자동 복구 · 누락 수 '+move.uci()+' 전달 · 반영 확인 대기')
        else:self.recovery_success('양쪽 합법 위치 일치 · 현재 대국 계속')
        return True

    def recovery_move_confirmed(self):
        if getattr(self,'recovery',None) and self.recovery['phase']=='confirming':
            self.recovery_success('새 오스카 대국 첫 수 반영 확인' if self.recovery['restarted'] else '누락 수 반영 확인 · 현재 대국 계속')

    def check_progress_stall(self,images):
        if (not getattr(self,'auto_recover',None) or not self.auto_recover.get() or not self.running
                or getattr(self,'recovery',None) or self.pending or self.dry.get()):return
        if time.monotonic()-getattr(self,'last_activity',time.monotonic())<120:return
        self.pause(manual=False)
        self.log('중지: 120초 동안 수 진행 없음 · 자동 복구 확인')
        self.save_diagnostic(images,'progress_stalled')
        self.request_recovery('progress_stalled')
