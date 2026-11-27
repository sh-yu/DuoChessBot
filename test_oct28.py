import itertools
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

import chess
from PIL import Image

from chess_sync import App,opening_move,resolve_orientations,tile_for,changed
from chess_vision import ASSETS,find_board_geometry,normalize_board,learn_pieces,classify
from en_croissant_setup import SetupError
from round_automation import OscarGameUI
from test_chess_sync import app_for_test,variable
from test_enpassant_orientation import StateVar

FIXTURES=Path(__file__).with_name('test_fixtures')/'oct28'


def frame(case,name):
    return Image.open(FIXTURES/case/(name+'.png')).convert('RGB')


def calibrated(image):
    geometry=find_board_geometry(image)
    if geometry is None:raise AssertionError('No checker grid')
    return normalize_board(image,geometry)


class October28Tests(unittest.TestCase):
    def test_actual_black_start_failure_recognizes_both_boards_and_first_move(self):
        images=[frame('20261028-001957',name+'-after') for name in ['game','analysis']]
        with self.assertRaises(SetupError):opening_move(images[1],True)
        images=[calibrated(image) for image in images]
        self.assertEqual(resolve_orientations(images,[True,False]),[True,True])
        self.assertEqual(opening_move(images[0],True),chess.Move.from_uci('e2e4'))
        self.assertIsNone(opening_move(images[1],True))
        app=app_for_test();app.flips=[StateVar(True),StateVar(False)]
        app.setup_my_color='black';app.setup_settle_until=0;app.setup_match=None;app.save=Mock()
        for now in [10,11]:
            with patch('chess_sync.time.monotonic',return_value=now):App.try_activate_prepared_game(app,images)
        app.transmit.assert_called_once_with(0,chess.Move.from_uci('e2e4'),images,expected_squares={chess.E2,chess.E4})
        self.assertTrue(app.running);self.assertTrue(app.flips[1].get())

    def test_actual_analysis_queen_promotion_is_identified_and_transmitted(self):
        before=[calibrated(frame('20261028-000010',name+'-before')) for name in ['game','analysis']]
        after=[calibrated(frame('20261028-000010',name+'-after')) for name in ['game','analysis']]
        templates=learn_pieces(calibrated(frame('20261028-001957','analysis-after')),True,tile_for)
        self.assertEqual(classify(tile_for(after[1],chess.B8,False),templates,True,[2,3,4,5]),chess.QUEEN)
        app=app_for_test();app.validate_fen=variable(False);app.flips=[StateVar(False),StateVar(False)]
        app.baselines=before;app.piece_templates=[{},templates]
        app.shadow_board=chess.Board('8/1PkN1p2/K2p2p1/3P2P1/2n1p3/8/8/8 w - - 0 1')
        changes=[changed(before[i],after[i],14,False) for i in range(2)]
        self.assertEqual(changes,[set(),{chess.B7,chess.B8}])
        app.stable_changes=Mock(side_effect=changes);app.focus_target=Mock();app.click_square=Mock()
        app.input_mode=variable('클릭')
        app.transmit=lambda source,move,images:App.transmit(app,source,move,images)
        with patch('chess_sync.ctypes.windll.user32.GetAsyncKeyState',return_value=0),patch('chess_sync.time.sleep'):
            App.process(app,after)
        self.assertEqual(app.pending[0],0)
        self.assertEqual(app.pending[1],chess.Move.from_uci('b7b8q'))
        self.assertEqual(app.pending_squares,{chess.B7,chess.B8});app.pause.assert_not_called()

    def test_geometry_corrects_shifted_undersized_roi_and_click_coordinates(self):
        board=Image.open(ASSETS/'analysis-initial.png').convert('RGB')
        canvas=Image.new('RGB',(650,650),'#111111');canvas.paste(board,(41,53))
        app=app_for_test();app.auto_calibrate=True;app.board_boxes=[None,None]
        app.regions=[[147,257,500],None];app.flips=[StateVar(False),StateVar(False)]
        normalized=App.capture_board(app,canvas,0,(100,200),True)
        self.assertIsNone(opening_move(normalized,False))
        x,y,size=app.effective_region(0)
        self.assertLess(abs(x-141),2);self.assertLess(abs(y-253),2);self.assertLess(abs(size-512),2)
        px,py=app.square_point(0,chess.A1)
        self.assertLess(abs(px-173),2);self.assertLess(abs(py-733),2)

    def test_non_board_panel_does_not_replace_grid_calibration(self):
        for image in [Image.new('RGB',(600,600),'#233244'),frame('20261028-000243','game-after')]:
            self.assertIsNone(find_board_geometry(image))

    def test_normalized_promotions_still_distinguish_all_piece_types(self):
        image=calibrated(frame('20261028-001957','analysis-after'))
        templates=learn_pieces(image,True,tile_for)
        for color in [True,False]:
            rank=0 if color else 7
            for kind,file in [(chess.QUEEN,3),(chess.ROOK,0),(chess.BISHOP,2),(chess.KNIGHT,1)]:
                with self.subTest(color=color,kind=kind):
                    self.assertEqual(classify(tile_for(image,chess.square(file,rank),True),templates,color,[2,3,4,5]),kind)

    def test_actual_streak_acknowledgement_is_passed_before_oscar(self):
        ui=OscarGameUI.__new__(OscarGameUI);ui.cancelled=lambda:False;ui.dismiss_super_offer=Mock(return_value=False)
        ui.window=Mock();streak=Mock();streak.window_text.return_value='200일 연속 학습!';streak.is_visible.return_value=True
        ui.window.descendants.return_value=[streak]
        acknowledge=Mock();acknowledge.window_text.return_value='할 수 있어요!'
        oscar=Mock();oscar.window_text.return_value='오스카와 대결하기 +30 XP'
        ui.buttons=Mock(side_effect=[[acknowledge],[oscar],[]])
        with patch('round_automation.time.monotonic',side_effect=itertools.count(0,1.3)),patch('round_automation.time.sleep'):
            ui.start_oscar()
        acknowledge.click_input.assert_called_once();oscar.click_input.assert_called_once()


if __name__=='__main__':unittest.main()
