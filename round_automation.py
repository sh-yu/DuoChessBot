"""Program-owned semantic UI automation for an explicitly enabled Oscar loop."""
import re
import time
import unicodedata
from en_croissant_setup import SetupError


def restart_round(analysis,game,report=lambda text:None,cancelled=lambda:False):
    if cancelled():raise SetupError('재대결 취소')
    analysis.new_game()
    report('En Croissant New game 준비 완료')
    if cancelled():raise SetupError('재대결 취소')
    game.start_oscar()
    report('오스카 대결 시작 · 시작 판과 내 색 인식 대기')


class OscarGameUI:
    def __init__(self,cancelled=lambda:False,report=lambda message:None):
        from pywinauto import Desktop
        candidates=[w for w in Desktop(backend='uia').windows()
                    if w.is_visible() and any(name in w.window_text().casefold() for name in ('듀오링고','duolingo'))
                    and 'chrome' in w.window_text().casefold()]
        if len(candidates)!=1:raise SetupError('듀오링고 Chrome 창을 하나로 확정하지 못했습니다.')
        self.window=candidates[0];self.cancelled=cancelled
        self.report=report

    def buttons(self):
        return [c for kind in ['Button','Hyperlink']
                for c in self.window.descendants(control_type=kind)
                if c.is_visible() and c.is_enabled()]

    def match_exit_button(self):
        """Duolingo's match close icon has no accessible name.

        Scope it to the named chess document, heading and in-page toolbar;
        never consider Chrome's window controls or its tab close buttons.
        """
        for doc in self.window.descendants(control_type='Document'):
            if not any(name in doc.window_text().casefold() for name in ('듀오링고','duolingo')):continue
            texts=[c.window_text().strip() for c in doc.descendants(control_type='Text') if c.is_visible()]
            if not any(text in ('체스 게임하기','Play chess') for text in texts):continue
            bounds=doc.rectangle();choices=[]
            for button in doc.descendants(control_type='Button'):
                if button.window_text().strip() or not button.is_visible() or not button.is_enabled():continue
                box=button.rectangle();x=(box.left+box.right)/2;y=(box.top+box.bottom)/2
                if (12<=box.width()<=64 and 12<=box.height()<=64 and
                        bounds.left<=x<=bounds.left+110 and bounds.top<=y<=bounds.top+180):
                    choices.append(button)
            if len(choices)==1:return choices[0]
        return None

    def start_oscar(self):
        end=time.monotonic()+40
        clicked_oscar=False;last_action=0;actions=0;opened_settings=False;left_game=False
        while time.monotonic()<end:
            if self.cancelled():raise SetupError('재대결 취소')
            if self.dismiss_super_offer():
                last_action=time.monotonic()
                time.sleep(.3)
                continue
            buttons=self.buttons()
            matches=[c for c in buttons if re.search(r'(오스카|Oscar).*(대결|플레이|Play|play)',c.window_text())]
            if len(matches)==1:
                if clicked_oscar:
                    time.sleep(.2);continue
                matches[0].click_input();clicked_oscar=True;last_action=time.monotonic();actions+=1
            elif clicked_oscar:
                # A start confirmation may follow the opponent card. Only
                # confirm after positively selecting Oscar, never another bot.
                start=[c for c in buttons if c.window_text().strip() in ('시작','시작하기','대결 시작','Start','Play')]
                if len(start)==1 and time.monotonic()-last_action>.8:
                    start[0].click_input();return
                if time.monotonic()-last_action>2:return
            else:
                # In an exit confirmation, Continue means keep playing.
                # Once we opened that flow, choose its explicit leave action
                # before considering ordinary post-game Continue buttons.
                confirm_leave=[c for c in buttons if c.window_text().strip() in ('포기하기','포기','기권하기','기권','나가기','대국 종료','Resign','Quit','Quit game')]
                if opened_settings and not left_game and len(confirm_leave)==1 and time.monotonic()-last_action>1:
                    confirm_leave[0].click_input();left_game=True;last_action=time.monotonic()
                    time.sleep(.2);continue
                continue_buttons=[c for c in buttons if c.window_text().strip() in ('계속','계속하기','Continue','CONTINUE','다음')]
                if not continue_buttons:
                    streak=[c for c in buttons if c.window_text().strip()=='할 수 있어요!']
                    if len(streak)==1 and any(('연속 학습' in c.window_text() or 'streak' in c.window_text().casefold())
                                             for c in self.window.descendants(control_type='Text') if c.is_visible()):
                        continue_buttons=streak
                if len(continue_buttons)==1 and time.monotonic()-last_action>1 and actions<5:
                    continue_buttons[0].click_input();last_action=time.monotonic();actions+=1
                elif time.monotonic()-last_action>1:
                    # En Croissant can finish first by repetition/draw. The
                    # real game's explicit exit flow is then needed to reach
                    # the Oscar card; never click another opponent or a board.
                    leave=[c for c in buttons if c.window_text().strip() in ('포기하기','포기','기권하기','기권','나가기','대국 종료','Resign','Quit','Quit game')]
                    settings=[c for c in buttons if c.window_text().strip() in ('설정','Settings')]
                    if len(leave)==1 and not left_game:
                        leave[0].click_input();left_game=True;last_action=time.monotonic()
                    elif len(settings)==1 and not opened_settings:
                        settings[0].click_input();opened_settings=True;last_action=time.monotonic()
                    elif not opened_settings:
                        exit_button=self.match_exit_button()
                        if exit_button:
                            exit_button.click_input();opened_settings=True;last_action=time.monotonic()
            time.sleep(.2)
        labels=[c.window_text() for c in self.buttons()]
        raise SetupError('오스카 대결 버튼을 확인하지 못했습니다. 표시된 버튼: '+repr(labels))

    @staticmethod
    def clean_label(text):
        return ' '.join(unicodedata.normalize('NFKC',text).replace('\u200b','').replace('\u2060','').split()).casefold()

    def find_super_offer(self):
        decline={'나중에','나중에 하기','나중에 할게요','나중에 해볼게요','다음에','다음에 할게요','지금은 괜찮아요','괜찮아요',
                 '아니요','건너뛰기','일단 넘어가기','넘어가기','체험 없이 계속하기','슈퍼 없이 계속하기',
                 '무료 체험 건너뛰기','지금은 건너뛰기','아니요, 괜찮아요','슈퍼 듀오링고 없이 계속하기',
                 'no thanks','no, thanks','no thank you','no, thank you','not now','maybe later','skip','skip trial',
                 'continue without super','continue without trial','dismiss'}
        close={'닫기','close','close dialog','×','✕','x'}
        documents=[d for d in self.window.descendants(control_type='Document')
                   if any(name in d.window_text().casefold() for name in ('듀오링고','duolingo'))]
        scopes=[]
        for doc in documents:
            # Native UIA exposes ARIA dialogs as Window/portal groups; it has
            # no control type named "Dialog".
            scopes.extend((dialog,True) for dialog in doc.descendants(control_type='Window') if dialog.is_visible())
            scopes.extend((group,True) for group in doc.descendants(control_type='Group')
                          if group.element_info.automation_id=='overlays')
            scopes.append((doc,False))
        for scope,modal in scopes:
            texts=[self.clean_label(c.window_text()) for kind in ['Text','Image'] for c in scope.descendants(control_type=kind) if c.is_visible()]
            buttons=[c for kind in ['Button','Hyperlink'] for c in scope.descendants(control_type=kind)
                     if c.is_visible() and c.is_enabled()]
            labels=[self.clean_label(c.window_text()) for c in buttons]
            super_context=any(('슈퍼' in text or 'super' in text) for text in texts+labels)
            offer_context=any(any(word in text for word in ('체험','무료','trial','try super','super duolingo')) for text in texts+labels)
            # The trial-reminder page renders the SUPER logo as an unnamed
            # image, so brand text may be absent from the accessibility tree.
            # Recognize this specific trial step, including split heading nodes.
            joined=' '.join(texts+labels);compact=''.join(joined.split())
            reminder_context=('무료체험종료알림' in compact and
                              ('언제' in joined or '2일전' in compact or '3일전' in compact))
            reminder_context=reminder_context or ('trial' in joined and 'remind' in joined and
                                                  any(word in joined for word in ('when','before','ends')))
            if not ((super_context and offer_context) or reminder_context):continue
            # The persistent home-page Super card is not an interstitial.
            if not modal and any(re.search(r'(오스카|oscar).*(대결|플레이|play)',label) for label in labels):continue
            allowed=decline|close if modal else decline
            safe=[button for button,label in zip(buttons,labels) if label in allowed]
            safe.sort(key=lambda button:self.clean_label(button.window_text()) in close)
            trial_cta={'무료 체험 시작','무료 체험하기','무료 체험 시작하기','체험 시작','start free trial',
                       'try super for free','try 2 weeks free','시작하기','start'}
            if safe or modal or any(label in trial_cta for label in labels):
                return {'buttons':safe[:1],'modal':modal,'signature':tuple(sorted(set(texts+labels)))}
        return None

    def dismiss_super_offer(self):
        offer=self.find_super_offer()
        if offer is None:return False
        if self.cancelled():raise SetupError('광고 건너뛰기 취소')
        history=getattr(self,'offer_history',{})
        buttons=offer['buttons']
        key=(offer['modal'],self.clean_label(buttons[0].window_text()) if len(buttons)==1 else 'escape',offer['signature'])
        attempts,last=history.get(key,(0,0))
        now=time.monotonic()
        if now-last<.8:return True
        if attempts>=2:raise SetupError('슈퍼 광고가 닫히지 않았습니다. 체험을 신청하지 않고 정지합니다.')
        if len(buttons)==1:
            button=buttons[0]
            label=button.window_text()
            button.click_input()
            getattr(self,'report',lambda message:None)('슈퍼 광고 건너뛰기: '+label)
        elif not buttons and offer['modal']:
            # Never choose an unnamed button or a browser-window Close button.
            self.window.set_focus();self.window.type_keys('{ESC}')
            getattr(self,'report',lambda message:None)('슈퍼 체험 팝업 닫기: Esc')
        else:raise SetupError('슈퍼 광고의 닫기/거절 버튼을 하나로 확정하지 못했습니다.')
        history[key]=(attempts+1,now);self.offer_history=history
        return True

    def finished_status(self):
        names=[c.window_text().strip() for c in self.buttons()]
        if any(re.search(r'(오스카|Oscar).*(대결|플레이|Play|play)',name) for name in names):
            return '오스카 대결 홈'
        if not any(name in ('계속','계속하기','Continue','CONTINUE') for name in names):return None
        endings={'무승부네요.','무승부','무승부!','체크메이트!','체크메이트','게임을 완료했습니다!',
                 'draw','draw!','stalemate','stalemate!','checkmate','checkmate!'}
        for control in self.window.descendants(control_type='Text'):
            name=control.window_text().strip()
            if name.casefold() in endings and control.is_visible():return name
        return None
