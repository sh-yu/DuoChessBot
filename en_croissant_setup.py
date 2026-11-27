"""Semantic Windows UI Automation adapter used by the sync program itself."""
import time


class SetupError(RuntimeError):
    pass


def prepare_game(adapter, my_color, before_start, report=lambda message: None, cancelled=lambda: False):
    """Configure opponent first, configure our engine, start, then flip."""
    if my_color not in ('white','black'):
        raise SetupError('내 색은 백 또는 흑이어야 합니다.')
    opponent='black' if my_color=='white' else 'white'
    def check():
        if cancelled():
            raise SetupError('자동 준비가 취소되었습니다.')
    check()
    adapter.require_setup_screen()
    check()
    adapter.set_role(opponent,'Human')
    report('상대 '+('백' if opponent=='white' else '흑')+' → Human 설정 확인')
    check()
    adapter.set_role(my_color,'Engine')
    report('내 쪽 '+('백' if my_color=='white' else '흑')+' → Engine 설정 확인')
    check()
    before_start()
    check()
    adapter.start_game()
    report('En Croissant Start game 실행 확인')
    check()
    adapter.flip_board()
    report('Start game 이후 Flip board 실행')


class EnCroissantUI:
    def __init__(self, cancelled=lambda: False):
        from pywinauto import Desktop
        self.cancelled=cancelled
        self.window=Desktop(backend='uia').window(title='En Croissant')
        self.window.wait('exists visible',timeout=8)
        self.window=self.window.wrapper_object()

    def controls(self, kind, name=None):
        return [c for c in self.window.descendants(control_type=kind)
                if c.is_visible() and (name is None or c.window_text()==name)]

    def require_setup_screen(self):
        self.window.set_focus()
        if len(self.controls('Button','Start game'))!=1:
            raise SetupError('En Croissant의 새 대국 준비 화면을 열어 주세요. Start game 버튼이 있어야 합니다. 진행 중인 판은 초기화하지 않았습니다.')

    def game_over_status(self):
        # New Game is conditionally rendered only after gameOver. In a narrow
        # window it can be offscreen; IsVisible filtering hid that evidence.
        # Enumerate once rather than repeating an expensive UIA walk per case.
        buttons=self.window.descendants(control_type='Button')
        names=[c.window_text().strip().casefold() for c in buttons]
        return any(name in ('new game','새 게임','새 대국') for name in names)

    def new_game(self):
        self.window.set_focus()
        end=time.monotonic()+12
        last_action=0;attempts=0
        while time.monotonic()<end:
            if self.cancelled():raise SetupError('재대결 취소')
            if self.controls('Button','Start game'):return
            buttons=[c for kind in ['Button','MenuItem'] for c in self.controls(kind)
                     if c.window_text().strip().lower() in ('new game','새 게임','새 대국')]
            if not buttons and attempts==0:
                # Only this end-of-round entry point may finish a still-open
                # analysis game when the real game already ended (e.g. a draw).
                finish=[c for c in self.controls('Button') if c.window_text() in ('Resign','Abort')]
                if len(finish)==1:
                    finish[0].click_input();attempts+=1;last_action=time.monotonic()
            if len(buttons)==1 and time.monotonic()-last_action>1 and attempts<3:
                buttons[0].click_input();attempts+=1;last_action=time.monotonic()
            time.sleep(.15)
        raise SetupError('En Croissant New game → Start game 준비 화면 전환 실패. 표시된 버튼: '+repr([c.window_text() for c in self.controls('Button')]))

    def set_role(self, color, role):
        # WebView radios use hidden native inputs and visible styled labels.
        # SelectionItem still works on those inputs; IsOffscreen filtering
        # would incorrectly remove all four role controls.
        buttons=[c for c in self.window.descendants(control_type='RadioButton') if c.window_text() in ('Human','Engine')]
        if len(buttons)!=4:
            names=[c.window_text() for c in self.window.descendants(control_type='RadioButton')]
            raise SetupError('White/Black의 Human·Engine 설정 네 개를 찾지 못했습니다. 인식: '+repr(names))
        # UIA document order is White Human/Engine, then Black Human/Engine.
        pair=buttons[:2] if color=='white' else buttons[2:]
        matches=[c for c in pair if c.window_text()==role]
        if len(matches)!=1:
            raise SetupError('플레이어 설정 배치를 확인할 수 없습니다.')
        selected=matches[0]
        for attempt in range(2):
            if selected.iface_selection_item.CurrentIsSelected:
                return
            selected.select()
            end=time.monotonic()+2
            while time.monotonic()<end:
                if self.cancelled():
                    raise SetupError('자동 준비가 취소되었습니다.')
                # React/WebView selection state is updated asynchronously.
                # Re-query the control after a render rather than verifying
                # the old wrapper immediately after Select().
                current=[c for c in self.window.descendants(control_type='RadioButton')
                         if c.window_text() in ('Human','Engine')]
                if len(current)==4:
                    pair=current[:2] if color=='white' else current[2:]
                    selected=next(c for c in pair if c.window_text()==role)
                    if selected.iface_selection_item.CurrentIsSelected:
                        return
                time.sleep(.1)
        raise SetupError(f'{color} {role} 설정이 반영되지 않았습니다.')

    def start_game(self):
        buttons=self.controls('Button','Start game')
        if len(buttons)!=1:
            raise SetupError('Start game 버튼을 하나로 확정하지 못했습니다.')
        self.window.set_focus()
        buttons[0].invoke()
        end=time.monotonic()+8
        while time.monotonic()<end:
            if self.cancelled():
                raise SetupError('자동 준비가 취소되었습니다.')
            if not self.controls('Button','Start game'):
                time.sleep(.35)
                return
            time.sleep(.1)
        raise SetupError('Start game 이후 게임 화면으로 바뀌지 않았습니다.')

    def flip_board(self):
        if self.cancelled():
            raise SetupError('자동 준비가 취소되었습니다.')
        self.window.set_focus()
        # En Croissant's observed tooltip: "Flip Board (f)".
        self.window.type_keys('f',set_foreground=True,pause=.1)
