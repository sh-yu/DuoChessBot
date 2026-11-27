"""Two visible chess boards, legal-move based bidirectional synchronization."""
import ctypes
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass
import json
import time
import sys
import statistics
import threading
import queue
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox
import chess
import pyautogui
from PIL import Image, ImageGrab, ImageChops, ImageStat, ImageTk, ImageFilter, ImageOps
from en_croissant_setup import EnCroissantUI,prepare_game,SetupError
from chess_sync_ui import build_ui
from chess_vision import ASSETS,promotion_panel,oscar_home,mate_animation,board_translation,learn_pieces,classify,find_board_geometry,normalize_board
from round_automation import OscarGameUI,restart_round
from mobile_app import MobileAppMixin,show_mobile
from auto_recovery import AutoRecoveryMixin

CONFIG = Path(__file__).with_name('settings.json')
LOG = Path(__file__).with_name('sync.log')
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.01
FAST_POLL_MS = 70
DEFAULT_SETTLE = 0.16

def shape_change(before, after):
    # Check/last-move backgrounds change color but preserve piece contours.
    def contours(tile):
        return ImageOps.grayscale(tile).filter(ImageFilter.FIND_EDGES).crop(
            (2, 2, tile.width-2, tile.height-2)
        ).point(lambda p: 255 if p > 24 else 0)
    return ImageStat.Stat(ImageChops.difference(contours(before), contours(after))).mean[0]/255

def background_change(diff):
    w,h=diff.size
    corners=[(0,0,4,4),(w-4,0,w,4),(0,h-4,4,h),(w-4,h-4,w,h)]
    return sum(sum(ImageStat.Stat(diff.crop(box)).mean)/3 for box in corners)/4

def piece_color_change(diff):
    """A same-shape capture changes the piece center, not the tile background."""
    def mean(box):
        return sum(ImageStat.Stat(diff.crop(box)).mean)/3
    w,h=diff.size
    background=background_change(diff)
    return mean((12,10,w-12,h-10))-background

def changed(before, after, threshold, flipped):
    result = set()
    for row in range(8):
        for col in range(8):
            # Ignore borders, coordinates and most selection outlines.
            box = (col*64+10, row*64+10, col*64+54, row*64+54)
            before_tile, after_tile = before.crop(box), after.crop(box)
            diff = ImageChops.difference(before_tile, after_tile)
            score = sum(ImageStat.Stat(diff).mean)/3
            if score <= threshold:
                # A partially captured sliding piece can leave less color
                # difference than the threshold but still clearly vacate a
                # cell. Require strong occupancy evidence in both directions.
                if score>threshold*.5:
                    old_density,new_density=edge_density(before_tile),edge_density(after_tile)
                    if ((old_density>.08 and new_density<.015) or (new_density>.08 and old_density<.015)):
                        f,r=(7-col,row) if flipped else (col,7-row)
                        result.add(chess.square(f,r))
                continue
            # Last-move/check tint changes edge contrast around an unmoved
            # piece. If the background changed, require occupancy or piece
            # color evidence instead of accepting that edge noise as a move.
            piece_changed = piece_color_change(diff) > threshold
            structural = not piece_changed and background_change(diff) <= threshold and shape_change(before_tile, after_tile) > 0.015
            movement = not (piece_changed or structural) and (vacated_tile(before_tile, after_tile) or arrived_tile(before_tile, after_tile))
            if movement or structural or piece_changed:
                f, r = (7-col, row) if flipped else (col, 7-row)
                result.add(chess.square(f, r))
    return result

def move_squares(board, move):
    squares = {move.from_square, move.to_square}
    if board.is_castling(move):
        rank = chess.square_rank(move.from_square)
        kingside = chess.square_file(move.to_square) > 4
        squares |= {chess.square(7 if kingside else 0, rank),
                    chess.square(5 if kingside else 3, rank)}
    if board.is_en_passant(move):
        squares.add(chess.square(chess.square_file(move.to_square),
                                 chess.square_rank(move.from_square)))
    return squares

def candidates(board, squares):
    return [m for m in board.legal_moves if move_squares(board, m) == squares]

def tile_for(image, square, flipped):
    f, r = chess.square_file(square), chess.square_rank(square)
    col, row = (7-f, r) if flipped else (f, 7-r)
    return image.crop((col*64+10, row*64+10, col*64+54, row*64+54))


def frame_moving(before,after):
    # Include the full cells: a sprite may be crossing the gap outside the
    # 44px recognition crop. This only affects settling, not move identity.
    difference=ImageChops.difference(before,after).convert('L').resize((8,8),Image.Resampling.BOX)
    return max(difference.tobytes())>=2


def merge_confirmed_cells(before,after,squares,flipped):
    result=before.copy()
    for square in squares:
        f,r=chess.square_file(square),chess.square_rank(square)
        col,row=(7-f,r) if flipped else (f,7-r)
        box=(col*64,row*64,(col+1)*64,(row+1)*64)
        result.paste(after.crop(box),box)
    return result

def edge_density(tile):
    edges = ImageOps.grayscale(tile).filter(ImageFilter.FIND_EDGES).crop((2, 2, tile.width-2, tile.height-2))
    return ImageStat.Stat(edges.point(lambda p: 255 if p > 24 else 0)).mean[0]/255

def vacated_tile(before, after):
    old, new = edge_density(before), edge_density(after)
    return old > 0.02 and new < max(0.025, old*0.35)

def arrived_tile(before, after):
    return vacated_tile(after, before)

def castle_squares(move):
    king_file=chess.square_file(move.from_square)
    destination=chess.square_file(move.to_square)
    if (king_file in (3,4)
            and destination in ((1,5) if king_file == 3 else (2,6))
            and chess.square_rank(move.from_square) == chess.square_rank(move.to_square)
            and chess.square_rank(move.from_square) in (0, 7)):
        rank = chess.square_rank(move.from_square)
        right = destination > king_file
        rook_file = 7 if right else 0
        rook_end = destination-1 if right else destination+1
        return {move.from_square, move.to_square,chess.square(rook_file,rank),chess.square(rook_end,rank)}
    return None

def en_passant_square(move):
    if (abs(chess.square_file(move.from_square)-chess.square_file(move.to_square))==1
            and abs(chess.square_rank(move.from_square)-chess.square_rank(move.to_square))==1
            and chess.square_rank(move.from_square) in (3,4)):
        return chess.square(chess.square_file(move.to_square),chess.square_rank(move.from_square))
    return None

def fast_en_passant(original,reply):
    return (chess.square_file(original.from_square)==chess.square_file(original.to_square)
            and abs(chess.square_rank(original.from_square)-chess.square_rank(original.to_square))==2
            and en_passant_square(reply)==original.to_square
            and chess.square_rank(reply.to_square)==(chess.square_rank(original.from_square)+chess.square_rank(original.to_square))//2)

def visual_candidates(before, after, squares, flipped):
    """Infer a move from a vacated square and an occupied arrival, without FEN."""
    empty = [s for s in squares if vacated_tile(tile_for(before, s, flipped), tile_for(after, s, flipped))]
    filled = [s for s in squares if edge_density(tile_for(after, s, flipped)) > 0.02 and s not in empty]
    # Treat king and rook as one transaction, in either color/orientation.
    if len(squares) == 4:
        for rank in [0, 7]:
            # Also handle a visually reversed board when its orientation box
            # was left unchecked: king appears on file d rather than e.
            for king_file,layouts in [(4,[(6,7,5),(2,0,3)]),(3,[(1,0,2),(5,7,4)])]:
                king=chess.square(king_file,rank)
                for dest,rook,arrival in layouts:
                    end,rook_from,rook_to=chess.square(dest,rank),chess.square(rook,rank),chess.square(arrival,rank)
                    if (squares == {king,end,rook_from,rook_to}
                            and king in empty and rook_from in empty
                            and arrived_tile(tile_for(before,end,flipped),tile_for(after,end,flipped))
                            and arrived_tile(tile_for(before,rook_to,flipped),tile_for(after,rook_to,flipped))):
                        return [chess.Move(king,end)]
    if len(squares) == 2 and len(empty) == len(filled) == 1:
        return [chess.Move(empty[0], filled[0])]
    if len(squares) == 3 and len(empty) == 2 and len(filled) == 1:
        dest = filled[0]
        origins = [s for s in empty if abs(chess.square_file(s)-chess.square_file(dest)) == 1
                   and abs(chess.square_rank(s)-chess.square_rank(dest)) == 1]
        if len(origins) == 1:
            move=chess.Move(origins[0],dest)
            if en_passant_square(move) in empty:
                return [move]
    return []

def fast_reply(before, after, original, expected, squares, flipped):
    """Find an opponent reply when the intermediate frame was never captured."""
    # A capture/re-capture can leave a nearly identical silhouette on the
    # original destination, so its color-only change may be below threshold.
    if not squares or not (expected - {original.to_square}).issubset(squares):
        return None
    extra = squares - expected
    def occupied(square):
        return edge_density(tile_for(after, square, flipped)) > 0.02
    def vacated(square):
        return vacated_tile(tile_for(before, square, flipped), tile_for(after, square, flipped))
    # The double-step landing square is empty again after en passant. The
    # intermediate position may never appear in a capture.
    if len(extra)==2 and not occupied(original.to_square):
        for origin in extra:
            for destination in extra-{origin}:
                reply=chess.Move(origin,destination)
                if (fast_en_passant(original,reply) and vacated(original.from_square)
                        and vacated(origin) and arrived_tile(tile_for(before,destination,flipped),tile_for(after,destination,flipped))):
                    return reply
    if len(extra) == 1:
        origin = next(iter(extra))
        # A reply captured the piece that we just moved (or landed on its origin).
        if vacated(origin) and occupied(original.to_square):
            vacant_after_original={original.from_square}
            ep=en_passant_square(original)
            castle=castle_squares(original)
            castle_rook_end=None
            if ep is not None and expected=={original.from_square,original.to_square,ep}:
                vacant_after_original.add(ep)
            elif castle is not None and expected==castle:
                rank=chess.square_rank(original.from_square)
                right=chess.square_file(original.to_square)>chess.square_file(original.from_square)
                rook_from=chess.square(7 if right else 0,rank)
                castle_rook_end=next(iter(castle-{original.from_square,original.to_square,rook_from}))
                vacant_after_original.add(rook_from)
            now_occupied=[square for square in vacant_after_original if occupied(square)]
            if len(now_occupied)>1:
                return None
            destination=now_occupied[0] if now_occupied else (castle_rook_end or original.to_square)
            return chess.Move(origin, destination)
    if len(extra) in (2, 3, 4) and not occupied(original.from_square) and occupied(original.to_square):
        moves = visual_candidates(before, after, extra, flipped)
        if len(moves) == 1:
            return moves[0]
    return None

def rotate_board_cells(image):
    """Turn board coordinates 180 degrees while keeping piece sprites upright."""
    result=Image.new('RGB',(512,512))
    for row in range(8):
        for col in range(8):
            result.paste(image.crop((col*64,row*64,col*64+64,row*64+64)),((7-col)*64,(7-row)*64))
    return result

def board_tokens(image):
    tokens={}
    for square in chess.SQUARES:
        tile=tile_for(image,square,False)
        if edge_density(tile)>.045:
            tone=ImageStat.Stat(ImageOps.grayscale(tile).crop((18,14,26,30))).median[0]
            tokens[square]=tone
    return tokens

def infer_orientation(image):
    tokens=board_tokens(image)
    top=[tone for sq,tone in tokens.items() if chess.square_rank(sq)>=6]
    bottom=[tone for sq,tone in tokens.items() if chess.square_rank(sq)<=1]
    if len(top)>=3 and len(bottom)>=3:
        contrast=statistics.median(top)-statistics.median(bottom)
        if abs(contrast)>=55:
            return contrast>0  # Light/white pieces at the top: black at bottom.
    return None

def relative_orientation(first,second):
    a,b=board_tokens(first),board_tokens(second)
    if min(len(a),len(b))<2:
        return None
    def score(rotated):
        other={63-sq if rotated else sq:tone for sq,tone in b.items()}
        total=0
        for square in set(a)|set(other):
            if square in a and square in other:
                total+=2 if (a[square]>160)==(other[square]>160) else -2
            else:
                total-=1
        return total
    normal,turned=score(False),score(True)
    if abs(normal-turned)>=(4 if min(len(a),len(b))==2 else 6):
        return turned>normal
    return None

def resolve_orientations(images,current):
    estimates=[infer_orientation(im) for im in images]
    relative=relative_orientation(*images)
    if relative is not None:
        if estimates[0] is not None:
            estimates[1]=estimates[0]^relative
        elif estimates[1] is not None and estimates[0] is None:
            estimates[0]=estimates[1]^relative
        elif estimates==[None,None]:
            estimates=[current[0],current[0]^relative]
    return [current[i] if estimate is None else estimate for i,estimate in enumerate(estimates)]

def opening_move(image,flipped):
    """Recognize the initial position or one legal white opening move."""
    observed={63-square if flipped else square:tone>160 for square,tone in board_tokens(image).items()}
    board=chess.Board()
    positions=[(None,board.copy())]
    for move in list(board.legal_moves):
        after=board.copy();after.push(move);positions.append((move,after))
    ranked=[]
    for move,position in positions:
        expected={sq:piece.color for sq,piece in position.piece_map().items()}
        errors=sum(observed.get(sq)!=expected.get(sq) for sq in set(observed)|set(expected))
        ranked.append((errors,move))
    ranked.sort(key=lambda item:item[0])
    if ranked[0][0]>1 or ranked[1][0]-ranked[0][0]<2:
        raise SetupError('대국 시작 위치 또는 백의 첫 수를 확정하지 못했습니다.')
    return ranked[0][1]


def detect_player_color(image):
    """The real game's bottom home ranks belong to the user at game start."""
    bottom=[tone for square,tone in board_tokens(image).items()
            if chess.square_rank(square)<=1]
    if len(bottom)<8:
        raise SetupError('대국 하단의 시작 말을 기다립니다.')
    light=sum(tone>160 for tone in bottom)
    if max(light,len(bottom)-light)<len(bottom)*.8:
        raise SetupError('대국 하단의 말 색을 확정하지 못했습니다.')
    color='white' if light>len(bottom)/2 else 'black'
    # Reject results, popups and midgame boards before configuring the engine.
    first=opening_move(image,color=='black')
    return color,first


def game_end_state(image):
    """Recognize Duolingo's end banner/results, before interpreting moves.

    A board has alternating tile colors across each row; the end overlay
    replaces those rows with a uniform panel and adds green result text.
    Require both cues so an empty rank or a green move highlight is insufficient.
    """
    if oscar_home(image):return '오스카 대결 대기'
    if mate_animation(image):return '체크메이트'
    uniform=0
    for y in (416,432,448,496):
        counts=image.crop((0,y,512,y+1)).getcolors(512)
        uniform+=max(count for count,color in counts)>=512*.85
    if uniform<3:
        return None
    green=sum(g>110 and g>r*1.2 and b<g*.8
              for r,g,b in image.crop((0,430,512,512)).getdata())
    if green>=50:
        return '체크메이트'
    yellow=sum(r>180 and g>130 and b<80
               for r,g,b in image.crop((90,170,425,240)).getdata())
    teal=sum(r<50 and g>120 and b>70
             for r,g,b in image.crop((180,250,335,350)).getdata())
    lime=sum(r>80 and g>140 and b<100
             for r,g,b in image.crop((340,250,510,350)).getdata())
    if yellow>500 and teal>500 and lime>500:
        return '대국 완료'
    return None

class Selector(tk.Toplevel):
    def __init__(self, app, index):
        super().__init__(app.root)
        self.app, self.index, self.start = app, index, None
        self.overrideredirect(True)
        self.attributes('-topmost', True)
        self.attributes('-alpha', 0.35)
        x = ctypes.windll.user32.GetSystemMetrics(76)
        y = ctypes.windll.user32.GetSystemMetrics(77)
        w = ctypes.windll.user32.GetSystemMetrics(78)
        h = ctypes.windll.user32.GetSystemMetrics(79)
        self.geometry(f'{w}x{h}{x:+d}{y:+d}')
        self.canvas = tk.Canvas(self, bg='black', cursor='crosshair', highlightthickness=0)
        self.canvas.pack(fill='both', expand=True)
        self.canvas.create_text(w//2, 50, text='체스판 왼쪽 위에서 오른쪽 아래로 드래그 · 정사각형 자동 유지 · Esc 취소', fill='white', font=('', 18))
        self.rect = None
        self.bind('<ButtonPress-1>', self.down)
        self.bind('<B1-Motion>', self.drag)
        self.bind('<ButtonRelease-1>', self.up)
        self.bind('<Escape>', lambda e: self.destroy())
        self.focus_force()

    def down(self, e):
        self.start = (e.x, e.y)

    def drag(self, e):
        if not self.start:
            return
        x, y = self.start
        side = max(0, min(e.x-x, e.y-y))
        if self.rect:
            self.canvas.delete(self.rect)
        self.rect = self.canvas.create_rectangle(x, y, x+side, y+side, outline='#00ffab', width=4)

    def up(self, e):
        if not self.start:
            return
        x, y = self.start
        side = min(e.x-x, e.y-y)
        if side >= 160:
            self.app.regions[self.index] = [self.winfo_rootx()+x, self.winfo_rooty()+y, side]
            self.app.board_boxes[self.index]=None
            self.app.next_geometry_check=0
            self.app.update_regions()
            self.destroy()

class App(MobileAppMixin,AutoRecoveryMixin):
    def __init__(self):
        self.root = tk.Tk()
        self.root.title('체스 양방향 보드 동기화')
        self.root.geometry('920x800')
        self.root.minsize(520,640)
        self.regions = [None, None]
        self.auto_calibrate=True
        self.board_boxes=[None,None]
        self.next_geometry_check=0
        self.running = False
        self.baselines = None
        self.pending = None
        self.stable = [None, None]
        self.photos = [None, None]
        self.flips = [tk.BooleanVar(), tk.BooleanVar()]
        self.auto_direction=tk.BooleanVar(value=True)
        self.orientation_votes=[0,0]
        self.threshold = tk.DoubleVar(value=14)
        self.delay = tk.DoubleVar(value=DEFAULT_SETTLE)
        self.fen = tk.StringVar(value=chess.STARTING_FEN)
        self.status = tk.StringVar(value='두 창을 나란히 띄우고 체스판 영역을 지정하세요.')
        self.dry = tk.BooleanVar(value=False)
        self.side = tk.StringVar(value='인식 대기')
        self.sync_mode = tk.StringVar(value='양방향')
        self.manual_direction = tk.StringVar(value='대국 → 분석')
        self.manual = tk.StringVar()
        self.input_mode = tk.StringVar(value='클릭')
        self.detail = tk.StringVar(value='정지 상태')
        self.last_diagnostic = None
        self.validate_fen = tk.BooleanVar(value=False)
        self.pending_squares = None
        self.pending_retried = False
        self.auto_rematch=tk.BooleanVar(value=True)
        self.auto_recover=tk.BooleanVar(value=True)
        self.init_recovery()
        self.piece_templates=[learn_pieces(Image.open(ASSETS/(name+'-initial.png')).convert('RGB'),False,tile_for) for name in ['game','analysis']]
        self.shadow_board=None
        self.promotion_wait=None
        self.transient_since=None
        self.analysis_probe_busy=False
        self.next_analysis_probe=0
        self.setup_events=queue.Queue()
        self.setup_id=0
        self.setup_busy=False
        self.setup_waiting=False
        self.setup_detecting=False
        self.setup_cancel=threading.Event()
        self.setup_snapshot_ready=threading.Event()
        self.setup_match=None
        build_ui(self)
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.load()
        try:
            recent=LOG.read_text(encoding='utf-8').splitlines()[-60:]
            self.logbox.configure(state='normal')
            self.logbox.insert('end','\n'.join(recent)+'\n' if recent else '')
            self.logbox.see('end');self.logbox.configure(state='disabled')
        except OSError:
            pass
        self.init_mobile()
        self.root.after(250, self.tick)
        if '--recover' in sys.argv:
            def recover_previous():
                self.recovery_armed=True
                self.request_recovery('이전 대국 오류 · 현재 화면에서 복구')
            self.root.after(700,recover_previous)
        elif '--rematch' in sys.argv:
            self.root.after(500,lambda:(self.root.iconify(),self.start_rematch()))
        elif '--new-game' in sys.argv:
            self.root.after(500, self.start_new_game)
        elif '--start' in sys.argv:
            self.root.after(500, self.start)
        if '--mobile' in sys.argv:
            self.root.after(700,lambda:show_mobile(self))

    def log(self, text):
        self.mobile_log(text)
        self.status.set(text)
        self.logbox.configure(state='normal')
        self.logbox.insert('end', time.strftime('%H:%M:%S ') + text + '\n')
        if int(self.logbox.index('end-1c').split('.')[0])>2000:
            self.logbox.delete('1.0','201.0')
        self.logbox.see('end')
        self.logbox.configure(state='disabled')
        try:
            with LOG.open('a', encoding='utf-8') as stream:
                stream.write(time.strftime('%Y-%m-%d %H:%M:%S ') + text + '\n')
        except OSError:
            pass

    def select(self, i):
        self.pause()
        Selector(self, i)

    def update_regions(self):
        for i, r in enumerate(self.regions):
            self.region_labels[i].configure(text=f'x={r[0]} y={r[1]} 한 변={r[2]}px' if r else '영역 미지정')

    def grab(self, i):
        x, y, s = self.regions[i]
        margin=round(s*.12) if getattr(self,'auto_calibrate',False) else 0
        frame=ImageGrab.grab(bbox=(x-margin,y-margin,x+s+margin,y+s+margin),all_screens=True).convert('RGB')
        return self.capture_board(frame,i,(x-margin,y-margin),True)

    def effective_region(self,i):
        boxes=getattr(self,'board_boxes',None)
        return boxes[i] if boxes and boxes[i] is not None else self.regions[i]

    def capture_board(self,frame,i,origin,calibrate):
        x,y,size=self.regions[i];left,top=origin
        if getattr(self,'auto_calibrate',False) and calibrate:
            margin=round(size*.12)
            patch=frame.crop((x-left-margin,y-top-margin,x-left+size+margin,y-top+size+margin))
            found=find_board_geometry(patch,(margin,margin,size))
            if found:
                fx,fy,side=found
                region=(x-margin+fx,y-margin+fy,side)
                previous=self.board_boxes[i]
                # Checker gradients fluctuate with highlights/animations.
                # Never change the coordinate transform within a game: that
                # makes stationary pieces differ from their saved baselines.
                active=self.running or getattr(self,'setup_busy',False) or getattr(self,'setup_waiting',False)
                if previous is None or (not active and max(abs(a-b) for a,b in zip(previous,region))>3):
                    self.board_boxes[i]=region
                    if max(abs(a-b) for a,b in zip(self.regions[i],region))>1:
                        self.log(('대국' if i==0 else '분석')+' 판 경계 자동 보정 · 한 변 '+str(round(side,1))+'px')
        x,y,size=self.effective_region(i)
        return normalize_board(frame,(x-left,y-top,size))

    def grab_pair(self):
        # Pillow captures the desktop for every grab, even with a small bbox.
        # Capture once so both regions share a timestamp and avoid duplicate work.
        margins=[round(r[2]*.12) if getattr(self,'auto_calibrate',False) else 0 for r in self.regions]
        left=min(r[0]-m for r,m in zip(self.regions,margins));top=min(r[1]-m for r,m in zip(self.regions,margins))
        right=max(r[0]+r[2]+m for r,m in zip(self.regions,margins));bottom=max(r[1]+r[2]+m for r,m in zip(self.regions,margins))
        frame=ImageGrab.grab(bbox=(left,top,right,bottom),all_screens=True).convert('RGB')
        now=time.monotonic();calibrate=now>=getattr(self,'next_geometry_check',0)
        if calibrate:self.next_geometry_check=now+1
        return [self.capture_board(frame,i,(left,top),calibrate) for i in range(2)]

    def manual_orientation(self):
        self.auto_direction.set(False)
        self.pause()

    def orient_start(self,images):
        self.orientation_votes=[0,0]
        if self.auto_direction.get():
            current=[v.get() for v in self.flips]
            resolved=resolve_orientations(images,current)
            for variable,value in zip(self.flips,resolved):
                variable.set(value)
            uncertain=all(infer_orientation(im) is None for im in images) and relative_orientation(*images) is None
            self.log(('방향 판별 신뢰도 부족 · 현재 방향 유지' if uncertain else '방향 자동 설정')+' · 대국: '+('흑 아래' if resolved[0] else '백 아래')+' · 분석: '+('흑 아래' if resolved[1] else '백 아래'))

    def align_live_boards(self,images):
        if not self.auto_direction.get():
            return True
        ready=True
        for i in range(2):
            before=self.baselines[i]
            direct=changed(before,images[i],self.threshold.get(),self.flips[i].get())
            candidate=False
            if len(direct)>=2:
                corrected=rotate_board_cells(images[i])
                after_turn=changed(before,corrected,self.threshold.get(),self.flips[i].get())
                candidate=(len(board_tokens(before))>=2 and
                           ((len(direct)>=6 and len(after_turn)<=min(6,len(direct)-3))
                            or (len(direct)>=2 and not after_turn)))
            if not candidate:
                self.orientation_votes[i]=0
                continue
            self.orientation_votes[i]+=1
            if self.orientation_votes[i]<2:
                ready=False
                continue
            self.orientation_votes[i]=0
            self.flips[i].set(not self.flips[i].get())
            self.baselines[i]=rotate_board_cells(before)
            self.stable[i]=None
            if self.pending and 1-self.pending[0]==i:
                target,move,started,source_image=self.pending
                self.pending=(target,move,started,rotate_board_cells(source_image))
            self.log(('대국' if i==0 else '분석')+' 창 뒤집힘 감지 · 방향만 갱신, 기존 수 추적 유지')
        return ready

    def start(self):
        self.cancel_recovery()
        if self.setup_busy or self.setup_waiting:
            self.pause()
        self.running = False
        self.root.iconify()
        self.start_after = self.root.after(600, self.begin_capture)

    def begin_capture(self):
        self.start_after = None
        try:
            if not all(self.regions):
                raise ValueError('두 캡처 영역을 모두 지정하세요.')
            a, b = self.regions
            if max(a[0], b[0]) < min(a[0]+a[2], b[0]+b[2]) and max(a[1], b[1]) < min(a[1]+a[2], b[1]+b[2]):
                raise ValueError('두 캡처 영역은 겹칠 수 없습니다.')
            self.board = chess.Board(self.fen.get()) if self.validate_fen.get() else chess.Board()
            if self.validate_fen.get() and not self.board.is_valid():
                raise ValueError('유효하지 않은 FEN입니다.')
            if self.threshold.get() <= 0 or self.delay.get() < 0.08:
                raise ValueError('임계값과 대기 시간을 확인하세요.')
            if getattr(self,'auto_calibrate',False):self.board_boxes=[None,None]
            self.baselines = [self.grab(0), self.grab(1)]
            self.orient_start(self.baselines)
            self.stable = [None, None]
            self.pending = None
            self.running = True
            self.recovery_armed=True
            self.mobile_begin()
            self.game_end_vote=None
            self.transient_since=None
            self.shadow_board=self.board.copy() if self.validate_fen.get() else None
            self.last_activity=time.monotonic();self.analysis_probe_busy=False
            self.last_diagnostic = None
            self.save()
            self.log('동기화 시작' + (' (시험 모드)' if self.dry.get() else ' (실제 클릭 전송)'))
        except Exception as exc:
            self.mobile_error('현재 판 연결 실패: '+str(exc))
            messagebox.showerror('시작할 수 없음', str(exc))

    def pause(self,manual=True):
        if manual:self.cancel_recovery()
        if self.setup_busy or self.setup_waiting:
            self.setup_cancel.set()
            self.setup_snapshot_ready.set()
            self.setup_id+=1
            self.setup_busy=False
            self.setup_waiting=False
            self.setup_detecting=False
            self.log('새 대국 자동 준비/첫 수 대기 취소')
        if self.running:
            self.log('일시정지. 재시작 전 두 판을 같은 위치로 맞추세요.' + (' FEN도 갱신하세요.' if self.validate_fen.get() else ''))
        self.running = False
        self.promotion_wait=None
        self.awaiting_rematch_board=False
        self.detail.set('정지 상태 · 시작할 때 두 판과 FEN이 같은 위치여야 합니다.')

    def start_new_game(self,automatic=False):
        self.pause(manual=not automatic)
        if not all(self.regions):
            messagebox.showerror('영역 필요','대국 창과 En Croissant 체스판 영역을 먼저 지정하세요.')
            return
        if self.dry.get():
            messagebox.showinfo('시험 모드','새 대국 자동 설정은 실제 앱을 조작합니다. 시험 모드를 해제한 뒤 실행하세요.')
            return
        self.setup_id+=1
        self.recovery_armed=True
        self.mobile_new_round=True
        self.setup_busy=True
        self.setup_waiting=False
        self.setup_detecting=True
        self.setup_cancel=threading.Event()
        self.setup_snapshot_ready=threading.Event()
        self.setup_snapshot_error=None
        self.setup_match=None
        self.setup_my_color=None
        if getattr(self,'auto_calibrate',False):self.board_boxes=[None,None]
        self.next_geometry_check=0
        self.setup_deadline=time.monotonic()+60
        self.side.set('인식 중')
        self.setup_settle_until=time.monotonic()+.6
        self.save()
        self.root.iconify()
        self.log('대국 하단에서 내 색 자동 인식 대기 · 초기판/백의 첫 수가 보이면 자동 준비합니다. F8 취소')

    def try_detect_player(self,image):
        if time.monotonic()<self.setup_settle_until:
            return
        if game_end_state(image):
            if not getattr(self,'awaiting_rematch_board',False):
                self.start_rematch()
            return
        try:
            signature=detect_player_color(image)
        except SetupError:
            self.setup_match=None
            return
        now=time.monotonic()
        if self.setup_match is None or self.setup_match[0]!=signature:
            self.setup_match=(signature,now)
            return
        if now-self.setup_match[1]<.6:
            return
        self.setup_my_color=signature[0]
        self.side.set('백' if self.setup_my_color=='white' else '흑')
        self.flips[0].set(self.setup_my_color=='black')
        self.setup_detecting=False
        self.setup_match=None
        self.log('대국 하단에서 내 색 '+self.side.get()+' 자동 인식 · 상대 Human → 내 쪽 Engine → Start game → Flip board')
        self.save()
        self.launch_setup_worker()

    def launch_setup_worker(self):
        if not self.setup_busy or self.setup_cancel.is_set():
            return
        generation=self.setup_id
        cancelled=self.setup_cancel
        ready=self.setup_snapshot_ready
        color=self.setup_my_color
        def worker():
            initialized=False
            try:
                import pythoncom
                pythoncom.CoInitialize();initialized=True
                def report(message):
                    self.setup_events.put((generation,'log',message))
                def snapshot():
                    self.setup_events.put((generation,'snapshot',None))
                    until=time.monotonic()+12
                    while not ready.wait(.1):
                        if cancelled.is_set() or time.monotonic()>until:
                            raise SetupError('시작 위치 캡처 대기가 취소되거나 초과되었습니다.')
                    if self.setup_snapshot_error:
                        raise SetupError(self.setup_snapshot_error)
                ui=EnCroissantUI(cancelled.is_set)
                if not ui.controls('Button','Start game'):
                    ui.new_game()
                    report('새 대국 요청 · En Croissant 시작 위치 초기화 완료')
                prepare_game(ui,color,snapshot,report,cancelled.is_set)
                self.setup_events.put((generation,'done',None))
            except Exception as exc:
                self.setup_events.put((generation,'error',str(exc)))
            finally:
                if initialized:
                    pythoncom.CoUninitialize()
        threading.Thread(target=worker,daemon=True,name='en-croissant-setup').start()

    def poll_setup_events(self):
        while True:
            try:
                generation,event,value=self.setup_events.get_nowait()
            except queue.Empty:
                return
            if generation!=self.setup_id:
                continue
            if event=='log':
                self.log(value)
            elif event=='snapshot':
                try:
                    self.setup_reference=self.grab(1)
                    orientation=infer_orientation(self.setup_reference)
                    self.setup_reference_flip=self.flips[1].get() if orientation is None else orientation
                    if opening_move(self.setup_reference,self.setup_reference_flip) is not None:
                        raise SetupError('En Croissant는 새 대국의 초기 위치여야 합니다.')
                except Exception as exc:
                    self.setup_snapshot_error=str(exc)
                finally:
                    self.setup_snapshot_ready.set()
            elif event=='done':
                self.setup_busy=False
                self.setup_waiting=True
                self.setup_settle_until=time.monotonic()+.6
                self.log('En Croissant 준비 완료 · 대국 초기판 또는 백의 첫 수를 기다립니다. F8 취소')
            elif event=='error':
                self.setup_busy=False
                self.setup_waiting=False
                self.setup_detecting=False
                self.log('자동 준비 중지: '+value)
                if getattr(self,'latest_images',None) and self.baselines:
                    self.save_diagnostic(self.latest_images,'automatic_setup_failed')
                self.root.deiconify()
                self.request_recovery('automatic_setup_failed')
            elif event=='restart_done':
                self.setup_busy=False
                self.start_new_game(automatic=True)
                self.awaiting_rematch_board=True
            elif event=='analysis_probe':
                self.analysis_probe_busy=False
                if value and self.running:
                    self.running=False
                    self.mobile_finish(value if isinstance(value,str) else '분석 창 대국 종료')
                    self.save_diagnostic(self.latest_images,'analysis_game_finished')
                    self.log(('대국 종료 확인: '+value if isinstance(value,str) else 'En Croissant 대국 종료 확인')+' · 다음 대결을 준비합니다.')
                    if self.auto_rematch.get() and not self.dry.get():self.start_rematch()
            elif event=='super_offer':
                self.analysis_probe_busy=False
                if self.running or self.setup_detecting or self.setup_waiting:
                    self.launch_offer_dismiss()
            elif event=='recovery_probe':
                self.recovery_probe_result(value)
            elif event=='offer_closed':
                running,detecting,waiting,busy=self.offer_resume
                self.setup_busy=busy;self.setup_detecting=detecting;self.setup_waiting=waiting
                self.running=running;self.setup_match=None;self.stable=[None,None]
                now=time.monotonic();self.last_activity=now;self.next_analysis_probe=now+3
                self.setup_settle_until=now+.4;self.setup_deadline=now+60
                if self.pending:
                    target,move,started,source=self.pending
                    self.pending=(target,move,now,source);self.pending_retried=False
                self.log(('슈퍼 광고 닫힘 확인' if value else '현재 인식되는 슈퍼 광고 없음')+' · 기존 대국/설정 흐름을 이어갑니다.')
            elif event=='offer_failed':
                self.setup_busy=False;self.setup_detecting=False;self.setup_waiting=False;self.running=False
                self.log('광고 자동 닫기 중지: '+value)
                if getattr(self,'latest_images',None) and self.baselines:
                    self.save_diagnostic(self.latest_images,'super_offer_failed')
                self.root.deiconify()
                self.request_recovery('super_offer_failed')

    def try_activate_prepared_game(self,images):
        if time.monotonic()<self.setup_settle_until:
            return
        try:
            flips=resolve_orientations(images,[v.get() for v in self.flips])
            game_first=opening_move(images[0],flips[0])
            analysis_first=opening_move(images[1],flips[1])
        except SetupError:
            self.setup_match=None
            return
        signature=(game_first,analysis_first,tuple(flips))
        now=time.monotonic()
        if self.setup_match is None or self.setup_match[0]!=signature:
            self.setup_match=(signature,now)
            return
        if now-self.setup_match[1]<.6:
            return
        self.activate_prepared_game(images,flips,game_first,analysis_first)

    def activate_prepared_game(self,images,flips,game_first,analysis_first):
        self.setup_waiting=False
        for variable,value in zip(self.flips,flips):
            variable.set(value)
        # Start/Flip can change sprite alignment within each tile. Never use a
        # cell-reordered pre-start screenshot as the post-start pixel baseline.
        self.baselines=list(images)
        self.pending=None;self.pending_squares=None
        self.stable=[None,None];self.orientation_votes=[0,0]
        self.board=chess.Board();self.fen.set(chess.STARTING_FEN)
        self.shadow_board=chess.Board()
        self.piece_templates=[]
        for i,first in enumerate([game_first,analysis_first]):
            position=chess.Board()
            if first:position.push(first)
            self.piece_templates.append(learn_pieces(images[i],flips[i],tile_for,position))
        self.running=True
        self.recovery_armed=True
        self.mobile_begin(new=True)
        self.last_activity=time.monotonic();self.analysis_probe_busy=False
        self.game_end_vote=None
        self.last_diagnostic=None
        if game_first is not None or analysis_first is not None:
            if game_first==analysis_first:
                self.record_shadow(game_first)
                if self.validate_fen.get():
                    self.board.push(game_first);self.fen.set(self.board.fen())
                self.log('첫 수 '+game_first.uci()+'가 양쪽에 이미 반영됨 · 중복 전송하지 않습니다.')
            elif self.setup_my_color=='black' and analysis_first is None:
                self.log('상대 백의 첫 수 '+game_first.uci()+' 인식 · En Croissant Human 쪽에 자동 입력')
                self.transmit(0,game_first,images,expected_squares={game_first.from_square,game_first.to_square})
            elif self.setup_my_color=='white' and game_first is None:
                self.log('내 백 엔진의 첫 수 '+analysis_first.uci()+' 인식 · 대국 창에 자동 입력')
                self.transmit(1,analysis_first,images,expected_squares={analysis_first.from_square,analysis_first.to_square})
            else:
                self.pause(manual=False)
                self.log('두 창의 첫 수가 다릅니다. 새 대국 위치를 확인하세요.')
                self.save_diagnostic(images,'opening_conflict')
                return
        else:
            self.log('자동 동기화 시작 · '+('대국 창의 상대 백 첫 수 대기' if self.setup_my_color=='black' else 'En Croissant 백 엔진의 첫 수 자동 전달 대기'))
        self.save()
        if getattr(self,'recovery',None) and self.pending:
            self.recovery['phase']='confirming'
        else:self.recovery_success('새 오스카 대국 시작 · 양쪽 초기 위치/엔진 준비 완료')

    def save_diagnostic(self, images, reason):
        recover=reason not in ('round_finished','analysis_game_finished','unrecognized_move')
        if recover:
            self.mobile_error('판 동기화 확인 실패: '+reason)
        try:
            folder = Path(__file__).with_name('diagnostics') / time.strftime('%Y%m%d-%H%M%S')
            if folder.exists():folder=folder.with_name(folder.name+'-'+str(time.time_ns())[-6:])
            folder.mkdir(parents=True, exist_ok=True)
            for i, name in enumerate(['game', 'analysis']):
                self.baselines[i].save(folder / f'{name}-before.png')
                images[i].save(folder / f'{name}-after.png')
            if self.pending:
                self.pending[3].save(folder/'source-at-send.png')
            details = {'reason': reason, 'regions': self.regions,
                       'effective_regions': [self.effective_region(i) for i in range(2)],
                       'flips': [v.get() for v in self.flips],
                       'auto_direction': self.auto_direction.get(),
                       'shadow_fen': self.shadow_board.fen() if getattr(self,'shadow_board',None) is not None else None,
                       'move': self.pending[1].uci() if self.pending else None,
                       'expected': sorted(chess.square_name(s) for s in (self.pending_squares or set())),
                       'changes': [sorted(chess.square_name(s) for s in changed(self.baselines[i], images[i], self.threshold.get(), self.flips[i].get())) for i in range(2)]}
            (folder / 'details.json').write_text(json.dumps(details,ensure_ascii=False,indent=2),encoding='utf-8')
            label='대국 종료 캡처 저장' if reason in ('round_finished','analysis_game_finished') else '오류 당시 체스판 캡처 저장'
            self.log(f'{label}: {folder.name}')
        except OSError:
            pass
        finally:
            if recover:self.request_recovery(reason)

    def square_point(self, i, square):
        f, r = chess.square_file(square), chess.square_rank(square)
        col, row = (7-f, r) if self.flips[i].get() else (f, 7-r)
        x, y, side = self.effective_region(i)
        return (round(x+(col+0.5)*side/8), round(y+(row+0.5)*side/8))

    def focus_target(self, i):
        # Activate without consuming the first piece-selection click.
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.WindowFromPoint.argtypes = [wintypes.POINT]
        user32.WindowFromPoint.restype = wintypes.HWND
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        x, y, side = self.effective_region(i)
        hwnd = user32.WindowFromPoint(wintypes.POINT(round(x+side/2),round(y+side/2)))
        top = user32.GetAncestor(hwnd, 2)
        if top == self.root.winfo_id() or user32.GetAncestor(self.root.winfo_id(), 2) == top:
            raise RuntimeError('동기화 프로그램이 대상 판을 가리고 있습니다. 창을 옮기세요.')
        if top:
            user32.SetForegroundWindow(top)
            time.sleep(0.06)

    def click_square(self, i, square):
        pyautogui.moveTo(*self.square_point(i, square), duration=0)
        pyautogui.mouseDown()
        time.sleep(0.035)
        pyautogui.mouseUp()

    def test_click(self, i):
        self.pause()
        if not self.regions[i]:
            messagebox.showerror('영역 필요', '먼저 대국 창의 캡처 영역을 지정하세요.')
            return
        self.log('3초 뒤 대국 창 e2 칸을 한 번 클릭합니다. 대상 창이 가려지지 않게 하세요. F8로 취소.')
        self.test_after = self.root.after(3000, lambda: self.perform_test(i))

    def perform_test(self, i):
        self.test_after = None
        try:
            self.focus_target(i)
            self.click_square(i, chess.E2)
            self.log(f'클릭 시험 완료: e2 좌표 {self.square_point(i, chess.E2)}. 감지와 무관한 단일 클릭입니다.')
        except Exception as exc:
            self.log(f'클릭 시험 실패: {exc}')

    def send_manual(self):
        self.pause()
        self.root.iconify()
        self.start_after = self.root.after(600, self.send_manual_ready)

    def send_manual_ready(self):
        self.start_after = None
        try:
            if not all(self.regions):
                raise ValueError('두 영역을 먼저 지정하세요.')
            self.board = chess.Board(self.fen.get()) if self.validate_fen.get() else chess.Board()
            move = chess.Move.from_uci(self.manual.get().strip().lower())
            if not move or move.from_square == move.to_square:
                raise ValueError('출발 칸과 도착 칸을 e2e4 형식으로 입력하세요.')
            if self.validate_fen.get() and (not self.board.is_valid() or move not in self.board.legal_moves):
                raise ValueError('입력한 FEN에서 가능한 수가 아닙니다. FEN은 이 수를 두기 전 위치여야 합니다.')
            source = 0 if self.manual_direction.get() == '대국 → 분석' else 1
            self.baselines = [self.grab(0), self.grab(1)]
            self.orient_start(self.baselines)
            self.stable = [None, None]
            self.running = True
            self.transmit(source, move, self.baselines)
        except Exception as exc:
            self.pause()
            self.log(f'직접 전송 실패: {exc}')

    def transmit(self, source, move, images, expected_squares=None):
        target = 1-source
        label = '대국 → 분석' if source == 0 else '분석 → 대국'
        move=self.resolve_promotion(source,move,images)
        if self.dry.get():
            self.pause()
            self.log(f'[시험] {label}: {move.uci()} 감지. 실제 클릭하지 않았습니다.')
            return
        self.pending = (target, move, time.monotonic(), images[source])
        self.last_diagnostic=None;self.uncertain_since=None
        observed = changed(self.baselines[source], images[source], self.threshold.get(), self.flips[source].get())
        self.pending_squares = expected_squares or observed or {move.from_square, move.to_square}
        # Manual relay and fast-reply relay must also wait for BOTH pieces.
        if castle_squares(move) and (self.pending_squares == castle_squares(move) or (not observed and expected_squares is None and chess.square_file(move.from_square)==4)):
            self.pending_squares = castle_squares(move)
        self.pending_retried = False
        self.transient_since=None
        self.last_activity=time.monotonic()
        self.focus_target(target)
        if self.input_mode.get() == '드래그':
            pyautogui.moveTo(*self.square_point(target, move.from_square), duration=0)
            pyautogui.dragTo(*self.square_point(target, move.to_square), duration=0.22)
        else:
            self.click_square(target, move.from_square)
            time.sleep(0.06)
            if ctypes.windll.user32.GetAsyncKeyState(0x77) & 0x8001:
                raise RuntimeError('F8 중지')
            self.click_square(target, move.to_square)
        self.stable = [None, None]
        self.pending = (target, move, time.monotonic(), images[source])
        self.log(f'{label}: {move.uci()} 전송, 반영 확인 중')

    def tick(self):
        tick_started=time.monotonic()
        try:
            self.poll_mobile()
            if ctypes.windll.user32.GetAsyncKeyState(0x77) & 0x8001:
                if getattr(self, 'start_after', None):
                    self.root.after_cancel(self.start_after)
                    self.start_after = None
                if getattr(self, 'test_after', None):
                    self.root.after_cancel(self.test_after)
                    self.test_after = None
                    self.log('클릭 시험 취소')
                self.pause()
            self.poll_setup_events()
            if (self.setup_busy or self.setup_waiting) and time.monotonic()>getattr(self,'setup_deadline',float('inf')):
                self.root.deiconify()
                raise RuntimeError('자동 준비/재대결 60초 대기 초과 · 화면을 확인하세요.')
            images = self.grab_pair() if all(self.regions) else [self.grab(i) if self.regions[i] else None for i in range(2)]
            self.latest_images=images
            preview_due=(time.monotonic()-getattr(self,'preview_updated',0)>=.3 and self.root.state()!='iconic')
            if preview_due:
                self.preview_updated=time.monotonic()
            for i, im in enumerate(images):
                if im and preview_due:
                    self.photos[i] = ImageTk.PhotoImage(im.resize((self.preview_size, self.preview_size)))
                    self.previews[i].configure(image=self.photos[i])
            recovering=self.poll_recovery(images)
            if not recovering and self.setup_detecting and images[0] is not None:
                self.try_detect_player(images[0])
            if not recovering and self.setup_waiting and all(image is not None for image in images):
                self.try_activate_prepared_game(images)
            if not recovering and (self.setup_detecting or self.setup_waiting):
                self.probe_analysis_end()
            if not recovering and self.running:
                if game_end_state(images[0]):
                    self.process(images)
                elif self.handle_promotions(images):
                    pass
                elif self.align_live_boards(images):
                    self.process(images)
                if self.running and time.monotonic()-getattr(self,'last_activity',time.monotonic())>3:
                    self.probe_analysis_end()
                self.check_progress_stall(images)
        except Exception as exc:
            safety=isinstance(exc,pyautogui.FailSafeException) or 'F8 중지' in str(exc)
            self.pause(manual=safety)
            self.log(f'중지: {exc}')
            if getattr(self,'latest_images',None) and all(self.latest_images) and self.baselines:
                self.save_diagnostic(self.latest_images,'runtime_error')
            if not safety:self.request_recovery('runtime_error: '+str(exc))
            state=getattr(self,'recovery',None)
            if state and state['phase']=='inspect' and time.monotonic()>=state['deadline']:
                self.recovery_restart()
        period=FAST_POLL_MS if self.running or self.setup_busy or self.setup_waiting else 300
        elapsed_ms=int((time.monotonic()-tick_started)*1000)
        self.root.after(max(15,period-elapsed_ms), self.tick)

    def stable_changes(self, i, image):
        squares = changed(self.baselines[i], image, self.threshold.get(), self.flips[i].get())
        now = time.monotonic()
        old = self.stable[i]
        if old is None or squares != old[0] or frame_moving(old[2],image):
            self.stable[i] = (squares, now, image)
            return None
        return squares if now-old[1] >= self.delay.get() else None

    def commit_boards(self,images,squares):
        # The engine can start its next animation as we confirm the previous
        # move. Only commit that move's cells; keep the last settled pieces
        # elsewhere so the next move retains its complete origin sprite.
        self.baselines=[merge_confirmed_cells(self.baselines[i],images[i],squares,self.flips[i].get()) for i in range(2)]

    def handle_game_end(self,images):
        state=game_end_state(images[0])
        if state is None:
            self.game_end_vote=None
            return False
        now=time.monotonic()
        previous=getattr(self,'game_end_vote',None)
        if previous is None:
            self.game_end_vote=now
        elif now-previous>=.5:
            # An end effect may hide the king and several ranks. It is not a
            # failed move, and must not trigger another click or drag retry.
            if getattr(self,'regions',None):self.save_diagnostic(images,'round_finished')
            self.running=False
            self.mobile_finish(state)
            self.pending=None;self.pending_squares=None
            self.stable=[None,None];self.baselines=list(images)
            self.detail.set('대국 종료 · 새 대국을 준비할 수 있습니다.')
            self.log(state+' 화면 확인 · 자동 입력을 종료했습니다.')
            if getattr(self,'auto_rematch',None) is not None and self.auto_rematch.get() and not self.dry.get():
                self.start_rematch()
        return True

    def start_rematch(self):
        self.running=False
        self.recovery_armed=True
        self.shadow_board=None
        self.setup_id+=1;generation=self.setup_id
        self.setup_busy=True;self.setup_detecting=False;self.setup_waiting=False
        self.setup_deadline=time.monotonic()+60
        self.setup_cancel=threading.Event();cancelled=self.setup_cancel
        self.log('자동 재대결 준비 · En Croissant New game → 오스카 대결')
        def worker():
            initialized=False;analysis=None;game=None
            try:
                import pythoncom
                pythoncom.CoInitialize();initialized=True
                analysis=EnCroissantUI(cancelled.is_set)
                game=OscarGameUI(cancelled.is_set,report=lambda message:self.setup_events.put((generation,'log',message)))
                restart_round(analysis,game,lambda message:self.setup_events.put((generation,'log',message)),cancelled.is_set)
                self.setup_events.put((generation,'restart_done',None))
            except Exception as exc:
                folder=Path(__file__).with_name('diagnostics')/time.strftime('%Y%m%d-%H%M%S-restart')
                folder.mkdir(parents=True,exist_ok=True)
                (folder/'error.txt').write_text(str(exc),encoding='utf-8')
                for name,adapter in [('analysis',analysis),('game',game)]:
                    if adapter:
                        try:adapter.window.capture_as_image().save(folder/(name+'-window.png'))
                        except Exception:pass
                self.setup_events.put((generation,'error',str(exc)))
            finally:
                if initialized:pythoncom.CoUninitialize()
        threading.Thread(target=worker,daemon=True,name='oscar-rematch').start()

    def probe_analysis_end(self):
        now=time.monotonic()
        if self.analysis_probe_busy or now<self.next_analysis_probe:return
        self.analysis_probe_busy=True;self.next_analysis_probe=now+5;generation=self.setup_id
        def worker():
            ended=False;initialized=False
            try:
                import pythoncom
                pythoncom.CoInitialize();initialized=True
                try:
                    game=OscarGameUI()
                    if game.find_super_offer() is not None:
                        self.setup_events.put((generation,'super_offer',None));return
                    ended=game.finished_status() or False
                except Exception:pass
                if not ended:ended=EnCroissantUI().game_over_status()
            except Exception as exc:
                self.setup_events.put((generation,'log','종료 상태 확인 실패: '+str(exc)))
            finally:
                if initialized:pythoncom.CoUninitialize()
                self.setup_events.put((generation,'analysis_probe',ended))
        threading.Thread(target=worker,daemon=True,name='analysis-end-probe').start()

    def launch_offer_dismiss(self):
        if self.dry.get():
            self.pause();self.log('[시험] 슈퍼 광고 감지 · 닫기 버튼을 누르지 않습니다.');return
        self.offer_resume=(self.running,self.setup_detecting,self.setup_waiting,self.setup_busy)
        self.running=False;self.setup_detecting=False;self.setup_waiting=False;self.setup_busy=True
        self.setup_id+=1;generation=self.setup_id
        self.setup_cancel=threading.Event();cancelled=self.setup_cancel
        self.analysis_probe_busy=False;self.setup_deadline=time.monotonic()+25
        self.log('슈퍼 체험 광고 감지 · 수 전송을 잠시 멈추고 광고만 닫습니다.')
        def worker():
            initialized=False;ui=None
            try:
                import pythoncom
                pythoncom.CoInitialize();initialized=True
                ui=OscarGameUI(cancelled.is_set,report=lambda message:self.setup_events.put((generation,'log',message)))
                end=time.monotonic()+18
                seen=False
                while time.monotonic()<end:
                    if cancelled.is_set():raise SetupError('광고 닫기 취소')
                    if not ui.dismiss_super_offer():
                        self.setup_events.put((generation,'offer_closed',seen));return
                    seen=True
                    time.sleep(.25)
                raise SetupError('광고가 닫혔는지 확인하지 못했습니다.')
            except Exception as exc:
                folder=Path(__file__).with_name('diagnostics')/time.strftime('%Y%m%d-%H%M%S-super')
                folder.mkdir(parents=True,exist_ok=True)
                (folder/'error.txt').write_text(str(exc),encoding='utf-8')
                if ui:
                    try:ui.window.capture_as_image().save(folder/'game-window.png')
                    except Exception:pass
                self.setup_events.put((generation,'offer_failed',str(exc)+' · '+folder.name))
            finally:
                if initialized:pythoncom.CoUninitialize()
        threading.Thread(target=worker,daemon=True,name='super-offer-dismiss').start()

    def record_shadow(self,move):
        if hasattr(self,'mobile_ledger'):self.mobile_ledger.confirm(move.uci())
        board=getattr(self,'shadow_board',None)
        if board is not None:
            if move in board.legal_moves:board.push(move)
            else:self.shadow_board=None
        self.recovery_move_confirmed()

    def resolve_promotion(self,source,move,images):
        if move.promotion:return move
        origin_rank=chess.square_rank(move.from_square);end_rank=chess.square_rank(move.to_square)
        if (origin_rank,end_rank) not in [(6,7),(1,0)] or abs(chess.square_file(move.from_square)-chess.square_file(move.to_square))>1:return move
        color=end_rank==7;board=getattr(self,'shadow_board',None)
        piece=board.piece_at(move.from_square) if board is not None else None
        templates=getattr(self,'piece_templates',[{},{}])[source]
        before=tile_for(self.baselines[source],move.from_square,self.flips[source].get())
        pawn=(piece is not None and piece.piece_type==chess.PAWN and piece.color==color)
        if not pawn:
            pawn=classify(before,templates,color,[chess.PAWN,chess.ROOK,chess.BISHOP,chess.KNIGHT,chess.QUEEN,chess.KING])==chess.PAWN
        if not pawn:return move
        kind=classify(tile_for(images[source],move.to_square,self.flips[source].get()),templates,color,[chess.QUEEN,chess.ROOK,chess.BISHOP,chess.KNIGHT])
        if kind is None:
            self.save_diagnostic(images,'promotion_piece_uncertain')
            raise RuntimeError('승격된 말 종류를 확정하지 못했습니다. 캡처를 저장했습니다.')
        self.log('승격 인식: '+move.uci()+chess.piece_symbol(kind))
        return chess.Move(move.from_square,move.to_square,promotion=kind)

    def handle_promotions(self,images):
        for i,image in enumerate(images):
            points=promotion_panel(image)
            if points is None and i==1 and self.pending and self.pending[0]==i and self.pending[1].promotion:
                move=self.pending[1];flip=self.flips[i].get()
                col=(7-chess.square_file(move.to_square)) if flip else chess.square_file(move.to_square)
                row=chess.square_rank(move.to_square) if flip else 7-chess.square_rank(move.to_square)
                direction=1 if row==0 else -1
                # En Croissant PromotionModal order inward from the last rank.
                choices=[chess.QUEEN,chess.KNIGHT,chess.ROOK,chess.BISHOP]
                templates=getattr(self,'piece_templates',[{},{}])[i]
                if all(classify(image.crop((col*64+10,(row+direction*n)*64+10,col*64+54,(row+direction*n)*64+54)),templates,chess.square_rank(move.to_square)==7,choices)==kind for n,kind in enumerate(choices)):
                    points={kind:(col*64+32,(row+direction*n)*64+32) for n,kind in enumerate(choices)}
            if points is None:continue
            now=time.monotonic();wait=getattr(self,'promotion_wait',None)
            if wait is not None:
                if now-wait[1]>3:
                    self.pause(manual=False);self.save_diagnostic(images,'promotion_selection_timeout')
                    self.log('승격 선택 반영 실패 · 재클릭 없이 정지')
                return True
            if self.dry.get():
                self.pause();self.log('[시험] 승격 선택창 감지 · 클릭하지 않음');return True
            kind=chess.QUEEN
            if self.pending and self.pending[0]==i:
                target,move,started,source_image=self.pending
                kind=move.promotion or chess.QUEEN
                if not move.promotion:self.pending=(target,chess.Move(move.from_square,move.to_square,promotion=kind),started,source_image)
            x,y=points[kind];left,top,size=self.effective_region(i)
            self.focus_target(i)
            pyautogui.click(round(left+x*size/512),round(top+y*size/512))
            self.promotion_wait=(i,now)
            self.log(('대국' if i==0 else '분석')+' 승격 선택: '+chess.piece_name(kind))
            return True
        if getattr(self,'promotion_wait',None):
            self.promotion_wait=None;self.stable=[None,None]
            if self.pending:
                target,move,started,source_image=self.pending
                self.pending=(target,move,time.monotonic(),source_image)
        return False

    def process(self, images):
        if self.handle_game_end(images):
            return
        changes = [self.stable_changes(i, images[i]) for i in range(2)]
        if self.pending:
            target, move, started, source_image = self.pending
            source = 1-target
            source_delta=changed(source_image, images[source], self.threshold.get(), self.flips[source].get())
            if len(source_delta)==1 and changes[target]==self.pending_squares:
                source_delta=set()  # A settled single-cell glow is not a second move.
            transient=(source_delta or (changes[target] and len(changes[target])>12))
            if transient and board_translation(self.baselines[target],images[target]):
                self.stable[target]=None
            if transient:
                now=time.monotonic()
                if getattr(self,'transient_since',None) is None:
                    self.transient_since=now
                    self.probe_analysis_end()
                grace=6 if getattr(self,'analysis_probe_busy',False) else 1.8
                if now-self.transient_since<grace:return
            else:self.transient_since=None
            if source_delta:
                self.pause(manual=False)
                self.log('원본 체스판이 팝업에 가려졌거나 화면이 전환되었습니다. 화면을 복구하고 시작하세요.' if len(source_delta)>12 else '확인 중 원본 판이 다시 변경되었습니다. 두 판을 맞춘 뒤 재시작하세요.')
                self.save_diagnostic(images,'source_obscured' if len(source_delta)>12 else 'source_changed')
                return
            if changes[target] is not None and len(changes[target])>12:
                self.pause(manual=False)
                self.log('대상 체스판의 12칸 넘게 함께 바뀌었습니다. 팝업·화면 전환·캡처 영역을 확인하세요. 재클릭하지 않고 정지합니다.')
                self.save_diagnostic(images,'target_obscured')
                return
            expected = self.pending_squares or move_squares(self.board, move)
            reply = fast_reply(self.baselines[target], images[target], move, expected, changes[target], self.flips[target].get()) if changes[target] and changes[target] != expected else None
            if reply:
                # Keep the pre-reply origin sprite until promotion identity
                # has been resolved; baselines below already include the reply.
                reply=self.resolve_promotion(target,reply,images)
                self.record_shadow(move)
                self.log(f'{move.uci()} 입력 직후 빠른 응수 {reply.uci()} 감지 · 반대 창에 이어서 반영')
                if self.validate_fen.get():
                    self.board.push(move)
                    if reply not in self.board.legal_moves:
                        self.pause(manual=False)
                        self.log('빠른 응수가 현재 FEN에서 합법 수가 아닙니다. 위치를 확인하세요.')
                        self.save_diagnostic(images,'illegal_fast_reply')
                        return
                    self.fen.set(self.board.fen())
                self.pending = None
                self.pending_squares = None
                self.stable = [None, None]
                castle = castle_squares(reply)
                reply_squares = castle if castle and castle.issubset(changes[target]) else {reply.from_square, reply.to_square}
                if fast_en_passant(move,reply) and edge_density(tile_for(images[target],move.to_square,self.flips[target].get()))<.02:
                    reply_squares.add(move.to_square)
                self.commit_boards(images,expected|reply_squares)
                self.transmit(target, reply, images, expected_squares=reply_squares)
                return
            if changes[target] == expected:
                self.record_shadow(move)
                if self.validate_fen.get():
                    self.board.push(move)
                    self.fen.set(self.board.fen())
                self.commit_boards(images,expected)
                self.pending = None
                self.pending_squares = None
                self.stable = [None, None]
                self.log(f'{move.uci()} 대상 창 반영 확인 완료')
            elif (changes[target] == set() and time.monotonic()-started > 3
                    and not self.pending_retried):
                self.pending_retried = True
                self.focus_target(target)
                pyautogui.moveTo(*self.square_point(target, move.from_square), duration=0.2)
                pyautogui.dragTo(*self.square_point(target, move.to_square), duration=0.7)
                self.pending = (target, move, time.monotonic(), source_image)
                self.stable[target] = None
                self.log(f'{move.uci()} 대상 판 변화 없음 · 드래그로 한 번 재시도')
            elif time.monotonic()-started > 10:
                self.pause(manual=False)
                found = ', '.join(sorted(chess.square_name(s) for s in (changes[target] or set()))) or '없음/화면 변화 중'
                wanted = ', '.join(sorted(chess.square_name(s) for s in expected))
                self.log(f'{move.uci()} 확인 시간 초과 · 예상 변화: {wanted} · 실제 변화: {found}. 포커스·영역 또는 추가 응수를 확인하세요.')
                self.save_diagnostic(images, 'confirmation_timeout')
            return
        # Color determines legality, never which window is allowed to move.
        mode = self.sync_mode.get()
        method = ('백' if self.board.turn else '흑') + ' 차례 · FEN 검증' if self.validate_fen.get() else '화면 인식 · FEN 미사용'
        self.detail.set(f'{"시험 모드 (클릭 안 함)" if self.dry.get() else "실제 클릭 모드"} · {method} · {mode} 감시 중')
        sources = [0, 1] if mode == '양방향' else [0 if mode == '대국 → 분석' else 1]
        active = [i for i in sources if changes[i]]
        if not active:
            if changes==[set(),set()]:
                self.last_diagnostic=None;self.uncertain_since=None
            return
        if changes[0] and changes[1]:
            matches = [candidates(self.board, squares) if self.validate_fen.get() else visual_candidates(self.baselines[i], images[i], squares, self.flips[i].get()) for i, squares in enumerate(changes)]
            if len(matches[0]) == len(matches[1]) == 1 and matches[0][0] == matches[1][0]:
                move = matches[0][0]
                self.record_shadow(move)
                if self.validate_fen.get():
                    self.board.push(move)
                    self.fen.set(self.board.fen())
                self.commit_boards(images,changes[0]|changes[1])
                self.stable = [None, None]
                self.log(f'{move.uci()} 이미 양쪽에 반영됨 · 추가 클릭 없이 동기화')
            else:
                self.pause(manual=False)
                self.log('두 판이 서로 다르게 변경되었습니다. 위치를 맞춘 뒤 재시작하세요.')
                self.save_diagnostic(images,'boards_conflict')
            return
        source = active[0]
        # Wait for the other capture to settle before injecting anything.
        if changes[1-source] is None:
            return
        squares = changes[source]
        possible = candidates(self.board, squares) if self.validate_fen.get() else visual_candidates(self.baselines[source], images[source], squares, self.flips[source].get())
        if len(possible)>1 and all(move.promotion for move in possible):
            first=possible[0]
            resolved=self.resolve_promotion(source,chess.Move(first.from_square,first.to_square),images)
            possible=[move for move in possible if move==resolved]
        if len(possible) == 1:
            move = possible[0]
            self.transmit(source, move, images)
        elif len(possible) > 1:
            self.pause(manual=False)
            self.log('수를 하나로 확정할 수 없습니다. 승격 또는 현재 FEN을 확인하세요.')
            self.save_diagnostic(images,'ambiguous_move')
        else:
            diagnostic = ', '.join(sorted(chess.square_name(s) for s in squares))
            reason = '현재 FEN의 합법 수와 일치하지 않습니다' if self.validate_fen.get() else '비워진 출발 칸과 도착 칸을 확정하지 못했습니다. 새 퍼즐이면 두 판을 맞추고 시작하세요'
            self.status.set(f'클릭 보류: {diagnostic} · {reason}')
            if diagnostic != self.last_diagnostic:
                self.log(self.status.get())
                self.last_diagnostic = diagnostic
                self.uncertain_since=time.monotonic()
                self.save_diagnostic(images,'unrecognized_move')
            elif time.monotonic()-getattr(self,'uncertain_since',time.monotonic())>12:
                self.pause(manual=False)
                self.log('수 판별 대기 12초 초과 · 반복 입력 없이 정지하고 캡처를 저장했습니다.')
                self.save_diagnostic(images,'unrecognized_move_timeout')

    def load(self):
        try:
            data = json.loads(CONFIG.read_text(encoding='utf-8'))
            self.regions = data['regions']
            for v, value in zip(self.flips, data['flips']):
                v.set(value)
            self.fen.set(data.get('fen', chess.STARTING_FEN))
            self.dry.set(data.get('dry', False))
            self.input_mode.set(data.get('input_mode', '클릭'))
            self.manual.set(data.get('manual', ''))
            self.sync_mode.set(data.get('sync_mode', '양방향'))
            self.manual_direction.set(data.get('manual_direction', '대국 → 분석'))
            self.validate_fen.set(data.get('validate_fen', False))
            self.threshold.set(data.get('threshold',14))
            self.delay.set(data.get('delay',DEFAULT_SETTLE) if data.get('speed_version')==1 else DEFAULT_SETTLE)
            self.auto_direction.set(data.get('auto_direction',True))
            self.auto_rematch.set(data.get('auto_rematch',True))
            self.auto_recover.set(data.get('auto_recover',True))
            self.update_regions()
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def save(self):
        CONFIG.write_text(json.dumps({'regions': self.regions, 'flips': [v.get() for v in self.flips], 'side': self.side.get(), 'fen': self.fen.get(), 'dry': self.dry.get(), 'input_mode': self.input_mode.get(), 'manual': self.manual.get(), 'sync_mode': self.sync_mode.get(), 'manual_direction': self.manual_direction.get(), 'validate_fen': self.validate_fen.get(), 'threshold': self.threshold.get(), 'delay': self.delay.get(),'auto_direction':self.auto_direction.get(),'speed_version':1,'auto_rematch':self.auto_rematch.get(),'auto_recover':self.auto_recover.get()}, ensure_ascii=False, indent=2), encoding='utf-8')

    def close(self):
        self.cancel_recovery()
        self.setup_cancel.set()
        self.setup_snapshot_ready.set()
        self.running = False
        if hasattr(self,'mobile'):self.mobile.stop()
        self.save()
        self.root.destroy()

if __name__ == '__main__':
    App().root.mainloop()
