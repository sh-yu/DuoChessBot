import json
import time
import queue
import itertools
import unittest
from pathlib import Path
from unittest.mock import Mock,patch,call

import chess
from PIL import Image,ImageChops

from chess_sync import App,game_end_state,tile_for,rotate_board_cells
from chess_vision import ASSETS,learn_pieces,promotion_panel,board_translation
from round_automation import restart_round,OscarGameUI
from en_croissant_setup import SetupError
from test_chess_sync import app_for_test,variable
from test_enpassant_orientation import StateVar

FIXTURES=Path(__file__).with_name('test_fixtures')/'oct27'


class October27Tests(unittest.TestCase):
    def test_real_promotion_popup_selects_queen_once_and_preserves_pending(self):
        folder=FIXTURES/'20261027-172937'
        image=Image.open(folder/'game-after.png').convert('RGB')
        self.assertEqual(promotion_panel(image)[chess.QUEEN],(280,151))
        app=app_for_test();app.regions=[[2137,425,514],[2987,125,280]]
        app.focus_target=Mock();app.promotion_wait=None
        app.pending=(0,chess.Move.from_uci('a2a1q'),time.monotonic(),image)
        with patch('chess_sync.pyautogui') as mouse:
            self.assertTrue(App.handle_promotions(app,[image,Image.new('RGB',(512,512))]))
            self.assertTrue(App.handle_promotions(app,[image,Image.new('RGB',(512,512))]))
        mouse.click.assert_called_once_with(2418,577)
        self.assertEqual(app.pending[1],chess.Move.from_uci('a2a1q'))
        app.pause.assert_not_called()

    def test_popup_title_tracks_shift_and_scale(self):
        image=Image.open(FIXTURES/'20261027-172937'/'game-after.png').convert('RGB')
        shifted=ImageChops.offset(image,-20,25)
        self.assertEqual(promotion_panel(shifted)[chess.QUEEN],(260,176))
        smaller=image.resize((435,435))
        canvas=Image.new('RGB',(512,512));canvas.paste(smaller,(30,20))
        point=promotion_panel(canvas)[chess.QUEEN]
        self.assertLess(abs(point[0]-(30+280*.85)),3)
        self.assertLess(abs(point[1]-(20+151*.85)),3)

    def test_all_promoted_piece_types_colors_themes_and_directions(self):
        for source,name in enumerate(['game','analysis']):
            initial=Image.open(ASSETS/(name+'-initial.png')).convert('RGB')
            templates=learn_pieces(initial,False,tile_for)
            for color in [True,False]:
                origin=chess.A7 if color else chess.A2;dest=chess.A8 if color else chess.A1
                home_rank=0 if color else 7;pawn_rank=1 if color else 6
                for piece,file in [(chess.QUEEN,3),(chess.ROOK,0),(chess.BISHOP,2),(chess.KNIGHT,1)]:
                    def box(sq):
                        col=chess.square_file(sq);row=7-chess.square_rank(sq)
                        return col*64,row*64,col*64+64,row*64+64
                    before=initial.copy();before.paste(initial.crop(box(chess.square(0,pawn_rank))),box(origin)[:2])
                    after=before.copy();after.paste(initial.crop(box(chess.square(file,home_rank))),box(dest)[:2])
                    for flip in [False,True]:
                        with self.subTest(theme=name,color=color,piece=piece,flipped=flip):
                            a,b=[rotate_board_cells(im) if flip else im for im in [before,after]]
                            app=app_for_test();app.flips=[StateVar(flip),StateVar(flip)]
                            app.baselines=[a,a];app.piece_templates=[templates,templates];app.shadow_board=None
                            result=App.resolve_promotion(app,source,chess.Move(origin,dest),[b,b])
                            self.assertEqual(result.promotion,piece)

    def test_en_croissant_promotion_order_in_both_directions_and_colors(self):
        initial=Image.open(ASSETS/'analysis-initial.png').convert('RGB')
        templates=learn_pieces(initial,False,tile_for)
        for color in [True,False]:
            for flip in [False,True]:
                for selected in [chess.QUEEN,chess.KNIGHT,chess.ROOK,chess.BISHOP]:
                    with self.subTest(color=color,flipped=flip,piece=selected):
                        move=chess.Move(chess.A7 if color else chess.A2,chess.A8 if color else chess.A1,promotion=selected)
                        col=7 if flip else 0;row=0 if color!=flip else 7;direction=1 if row==0 else -1
                        image=Image.new('RGB',(512,512),'#dddddd')
                        order=[chess.QUEEN,chess.KNIGHT,chess.ROOK,chess.BISHOP]
                        for n,(piece,file) in enumerate([(chess.QUEEN,3),(chess.KNIGHT,1),(chess.ROOK,0),(chess.BISHOP,2)]):
                            tile=tile_for(initial,chess.square(file,0 if color else 7),False)
                            image.paste(tile,(col*64+10,(row+direction*n)*64+10))
                        app=app_for_test();app.promotion_wait=None;app.piece_templates=[{},templates]
                        app.flips=[StateVar(flip),StateVar(flip)];app.pending=(1,move,time.monotonic(),image)
                        app.regions=[[0,0,512],[600,0,512]];app.focus_target=Mock()
                        with patch('chess_sync.pyautogui') as mouse:
                            self.assertTrue(App.handle_promotions(app,[Image.new('RGB',(512,512)),image]))
                        mouse.click.assert_called_once_with(600+col*64+32,(row+direction*order.index(selected))*64+32)

    def test_real_oscar_home_is_end_state_and_schedules_one_rematch(self):
        image=Image.open(FIXTURES/'20261027-173841'/'game-after.png').convert('RGB')
        self.assertEqual(game_end_state(image),'오스카 대결 대기')
        app=app_for_test();app.game_end_vote=None;app.auto_rematch=StateVar(True)
        app.start_rematch=Mock();app.running=True
        with patch('chess_sync.time.monotonic',return_value=100):App.handle_game_end(app,[image,image])
        app.start_rematch.assert_not_called()
        with patch('chess_sync.time.monotonic',return_value=101):App.handle_game_end(app,[image,image])
        app.start_rematch.assert_called_once();self.assertFalse(app.running)

    def test_animation_grace_then_persistent_popup_still_stops(self):
        folder=Path(__file__).with_name('test_fixtures')/'diagnostics'/'20261022-203006'
        before=[Image.open(folder/(name+'-before.png')).convert('RGB') for name in ['game','analysis']]
        after=[Image.open(folder/(name+'-after.png')).convert('RGB') for name in ['game','analysis']]
        app=app_for_test();app.baselines=before;app.transient_since=None
        app.pending=(0,chess.Move.from_uci('e2e4'),10,after[1]);app.pending_squares={chess.E2,chess.E4}
        app.stable_changes=Mock(side_effect=[set(range(20)),set()]*2);app.save_diagnostic=Mock()
        with patch('chess_sync.time.monotonic',return_value=100):App.process(app,after)
        app.pause.assert_not_called();app.transmit.assert_not_called()
        with patch('chess_sync.time.monotonic',return_value=102):App.process(app,after)
        app.pause.assert_called_once();app.save_diagnostic.assert_called_once()

    def test_global_shake_identified_without_treating_it_as_move(self):
        image=Image.open(ASSETS/'game-initial.png').convert('RGB')
        self.assertTrue(board_translation(image,ImageChops.offset(image,5,-3)))
        self.assertFalse(board_translation(image,image))

    def test_restart_order_and_cancellation(self):
        analysis=Mock();game=Mock();all_calls=Mock()
        all_calls.attach_mock(analysis,'analysis');all_calls.attach_mock(game,'game')
        restart_round(analysis,game)
        self.assertEqual(all_calls.mock_calls,[call.analysis.new_game(),call.game.start_oscar()])
        analysis.reset_mock();game.reset_mock()
        with self.assertRaises(SetupError):restart_round(analysis,game,cancelled=lambda:True)
        analysis.new_game.assert_not_called();game.start_oscar.assert_not_called()

    def test_start_from_home_requests_restart_once_then_waits_for_new_board(self):
        image=Image.open(FIXTURES/'20261027-173841'/'game-after.png').convert('RGB')
        app=app_for_test();app.setup_settle_until=0;app.start_rematch=Mock()
        app.awaiting_rematch_board=False
        App.try_detect_player(app,image)
        app.start_rematch.assert_called_once()
        app.awaiting_rematch_board=True
        App.try_detect_player(app,image)
        app.start_rematch.assert_called_once()

    def test_fen_mode_resolves_four_promotion_choices_from_actual_piece(self):
        initial=Image.open(ASSETS/'game-initial.png').convert('RGB')
        before=initial.copy();after=initial.copy()
        before.paste(initial.crop((0,384,64,448)),(0,64))
        after.paste(initial.crop((64,448,128,512)),(0,0))
        app=app_for_test('7k/P7/8/8/8/8/8/7K w - - 0 1')
        app.baselines=[before,before];app.piece_templates=[learn_pieces(initial,False,tile_for)]*2
        app.shadow_board=app.board.copy()
        app.stable_changes=Mock(side_effect=[{chess.A7,chess.A8},set()])
        App.process(app,[after,before])
        app.transmit.assert_called_once_with(0,chess.Move.from_uci('a7a8n'),[after,before])

    def test_analysis_finished_event_also_starts_rematch(self):
        app=app_for_test();app.setup_id=1;app.setup_events=queue.Queue();app.running=True
        app.setup_events.put((1,'analysis_probe',True));app.analysis_probe_busy=True
        app.latest_images=[Image.new('RGB',(512,512))]*2
        app.auto_rematch=StateVar(True);app.start_rematch=Mock();app.save_diagnostic=Mock()
        App.poll_setup_events(app)
        self.assertFalse(app.running);self.assertFalse(app.analysis_probe_busy)
        app.start_rematch.assert_called_once()
        app.save_diagnostic.assert_called_once_with(app.latest_images,'analysis_game_finished')

    def test_finished_analysis_can_exit_real_game_then_select_oscar(self):
        ui=OscarGameUI.__new__(OscarGameUI);ui.cancelled=lambda:False
        ui.dismiss_super_offer=Mock(return_value=False)
        controls=[]
        for name in ['설정','나가기','계속','오스카와 대결하기 +30 XP']:
            button=Mock();button.window_text.return_value=name;controls.append(button)
        ui.buttons=Mock(side_effect=[[controls[0]],[controls[1]],[controls[2]],[controls[3]],[]])
        with patch('round_automation.time.monotonic',side_effect=itertools.count(0,1.3)),patch('round_automation.time.sleep'):
            ui.start_oscar()
        for control in controls:control.click_input.assert_called_once()


if __name__=='__main__':unittest.main()
