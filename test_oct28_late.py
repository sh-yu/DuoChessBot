"""Replay the user's 01:44 / 02:04 / 02:15 / 02:20 failures."""
import itertools
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

import chess
from PIL import Image,ImageChops,ImageDraw

from chess_sync import App,changed,tile_for,visual_candidates,frame_moving,merge_confirmed_cells,rotate_board_cells,castle_squares
from chess_vision import find_board_geometry,normalize_board
from round_automation import OscarGameUI
from test_chess_sync import app_for_test,variable
from test_enpassant_orientation import StateVar

FIXTURES=Path(__file__).with_name('test_fixtures')/'oct28_late'


def load(case,name,calibrate=False):
    image=Image.open(FIXTURES/case/(name+'.png')).convert('RGB')
    # Repair old images recorded with two different transforms. The running
    # program now holds one transform, instead of recalibrating moving frames.
    geometry=find_board_geometry(image) if calibrate else None
    return normalize_board(image,geometry) if geometry else image


class LateOctober28Tests(unittest.TestCase):
    def test_actual_missed_rook_origin_is_recognized_in_both_orientations(self):
        for flipped in [False,True]:
            before=load('20261028-014449','analysis-before');after=load('20261028-014449','analysis-after')
            if flipped:before,after=rotate_board_cells(before),rotate_board_cells(after)
            squares=changed(before,after,14,flipped)
            self.assertEqual(squares,{chess.A8,chess.G8})
            self.assertEqual(visual_candidates(before,after,squares,flipped),[chess.Move.from_uci('a8g8')])

    def test_actual_rook_move_routes_to_game_without_a_twelve_second_stop(self):
        case='20261028-014449'
        before=[load(case,name+'-before') for name in ['game','analysis']]
        after=[load(case,name+'-after') for name in ['game','analysis']]
        app=app_for_test();app.validate_fen=variable(False);app.baselines=before
        app.stable_changes=Mock(side_effect=[changed(before[i],after[i],14,False) for i in range(2)])
        App.process(app,after)
        app.transmit.assert_called_once_with(1,chess.Move.from_uci('a8g8'),after)
        app.pause.assert_not_called();app.save_diagnostic.assert_not_called()

    def test_actual_pawn_failure_after_a_shared_transform_has_no_spurious_rook(self):
        case='20261028-021517'
        before=[load(case,name+'-before',True) for name in ['game','analysis']]
        after=[load(case,name+'-after',True) for name in ['game','analysis']]
        delta=[changed(before[i],after[i],14,False) for i in range(2)]
        self.assertEqual(delta,[{chess.D7,chess.D6},set()])
        app=app_for_test();app.validate_fen=variable(False);app.baselines=before
        app.stable_changes=Mock(side_effect=delta);App.process(app,after)
        app.transmit.assert_called_once_with(0,chess.Move.from_uci('d7d6'),after)
        app.pause.assert_not_called()

    def test_actual_castle_with_fast_reply_does_not_stop_on_unchanged_a1(self):
        case='20261028-022009'
        before=[load(case,name+'-before',True) for name in ['game','analysis']]
        after=[load(case,name+'-after',True) for name in ['game','analysis']]
        app=app_for_test();app.validate_fen=variable(False);app.baselines=before
        app.pending=(1,chess.Move.from_uci('e8g8'),time.monotonic(),load(case,'source-at-send',True))
        app.pending_squares=castle_squares(app.pending[1])
        app.stable_changes=Mock(side_effect=[changed(before[i],after[i],14,False) for i in range(2)])
        App.process(app,after)
        app.transmit.assert_called_once_with(1,chess.Move.from_uci('a2a4'),after,expected_squares={chess.A2,chess.A4})
        app.pause.assert_not_called();app.save_diagnostic.assert_not_called()

    def test_actual_d6_confirmation_keeps_fast_d4_reply(self):
        case='20261028-020434'
        before=[load(case,name+'-before',True) for name in ['game','analysis']]
        after=[load(case,name+'-after',True) for name in ['game','analysis']]
        app=app_for_test();app.validate_fen=variable(False);app.baselines=before
        app.pending=(1,chess.Move.from_uci('d7d6'),time.monotonic(),load(case,'source-at-send',True))
        app.pending_squares={chess.D7,chess.D6}
        app.stable_changes=Mock(side_effect=[changed(before[i],after[i],14,False) for i in range(2)])
        App.process(app,after)
        app.transmit.assert_called_once_with(1,chess.Move.from_uci('d2d4'),after,expected_squares={chess.D2,chess.D4})
        app.pause.assert_not_called()

    def test_calibration_is_frozen_for_game_and_setup_but_repositioned_when_idle(self):
        frame=load('20261028-021517','game-before')
        for state in ['running','setup_busy','setup_waiting']:
            with self.subTest(state=state):
                app=app_for_test();app.auto_calibrate=True;app.board_boxes=[None,None]
                app.regions=[[0,0,512],None];setattr(app,state,True)
                with patch('chess_sync.find_board_geometry',side_effect=[(61,61,512),(60,60,513.28),(68,68,512)]):
                    first=app.capture_board(frame,0,(0,0),True)
                    second=app.capture_board(frame,0,(0,0),True)
                    third=app.capture_board(frame,0,(0,0),True)
                self.assertIsNone(ImageChops.difference(first,second).getbbox())
                self.assertIsNone(ImageChops.difference(first,third).getbbox())
                self.assertEqual(app.board_boxes[0],(0,0,512))
        app.running=False;app.setup_busy=False;app.setup_waiting=False
        with patch('chess_sync.find_board_geometry',return_value=(68,68,512)):
            app.capture_board(frame,0,(0,0),True)
        self.assertEqual(app.board_boxes[0],(7,7,512))

    def test_commit_does_not_save_an_unrelated_half_sliding_rook(self):
        partial=load('20261028-014449','analysis-before')
        settled=load('20261028-014449','analysis-after')
        before=partial.copy();before.paste(settled.crop((384,0,448,64)),(0,0))
        for flipped in [False,True]:
            a,b,c=before,partial,settled
            if flipped:a,b,c=map(rotate_board_cells,(a,b,c))
            committed=merge_confirmed_cells(a,b,{chess.C7,chess.D7},flipped)
            self.assertEqual(tile_for(committed,chess.A8,flipped).tobytes(),tile_for(a,chess.A8,flipped).tobytes())
            self.assertEqual(changed(committed,c,14,flipped),{chess.A8,chess.G8})

    def test_full_cell_motion_resets_settling_outside_the_recognition_crop(self):
        baseline=Image.new('RGB',(512,512),'#888888');first=baseline.copy();second=baseline.copy()
        ImageDraw.Draw(first).rectangle((54,10,61,50),fill='white')
        ImageDraw.Draw(second).rectangle((55,10,62,50),fill='white')
        self.assertEqual(changed(first,second,7,False),set());self.assertTrue(frame_moving(first,second))
        app=app_for_test();app.baselines=[baseline,baseline];app.delay=variable(.16)
        for now,image in [(10,first),(10.17,second)]:
            with patch('chess_sync.time.monotonic',return_value=now):self.assertIsNone(app.stable_changes(0,image))
        with patch('chess_sync.time.monotonic',return_value=10.34):self.assertEqual(app.stable_changes(0,second),set())

    def test_background_noise_does_not_become_a_low_contrast_move(self):
        first=Image.new('RGB',(512,512),'#303030');second=Image.new('RGB',(512,512),'#393939')
        self.assertEqual(changed(first,second,14,False),set())

    def test_match_exit_is_scoped_to_the_chess_document(self):
        ui=OscarGameUI.__new__(OscarGameUI);ui.window=Mock();doc=Mock();doc.window_text.return_value='듀오링고'
        text=Mock();text.window_text.return_value='체스 게임하기';text.is_visible.return_value=True
        def button(name,left,top):
            item=Mock();item.window_text.return_value=name;item.is_visible.return_value=True;item.is_enabled.return_value=True
            box=item.rectangle.return_value;box.left=left;box.right=left+24;box.top=top;box.bottom=top+24
            box.width.return_value=24;box.height.return_value=24;return item
        exit_button=button('',40,180);tab_close=button('닫기',900,20);unknown=button('',800,800)
        bounds=doc.rectangle.return_value;bounds.left=0;bounds.top=120
        doc.descendants.side_effect=lambda control_type:[text] if control_type=='Text' else [exit_button,unknown]
        ui.window.descendants.return_value=[doc]
        self.assertIs(ui.match_exit_button(),exit_button)
        doc.descendants.side_effect=lambda control_type:[text] if control_type=='Text' else [exit_button,button('',80,180)]
        self.assertIsNone(ui.match_exit_button())
        text.window_text.return_value='다른 학습';self.assertIsNone(ui.match_exit_button())
        tab_close.click_input.assert_not_called()

    def test_rematch_from_existing_practice_match_exits_before_oscar(self):
        ui=OscarGameUI.__new__(OscarGameUI);ui.cancelled=lambda:False;ui.dismiss_super_offer=Mock(return_value=False)
        exit_button=Mock();ui.match_exit_button=Mock(return_value=exit_button)
        leave=Mock();leave.window_text.return_value='나가기'
        oscar=Mock();oscar.window_text.return_value='오스카와 대결하기 +30 XP'
        ui.buttons=Mock(side_effect=[[],[leave],[oscar],[]])
        with patch('round_automation.time.monotonic',side_effect=itertools.count(0,1.3)),patch('round_automation.time.sleep'):
            ui.start_oscar()
        for item in [exit_button,leave,oscar]:item.click_input.assert_called_once()

    def test_exit_confirmation_does_not_choose_continue_playing(self):
        ui=OscarGameUI.__new__(OscarGameUI);ui.cancelled=lambda:False;ui.dismiss_super_offer=Mock(return_value=False)
        exit_button=Mock();ui.match_exit_button=Mock(return_value=exit_button)
        leave=Mock();leave.window_text.return_value='나가기'
        keep_playing=Mock();keep_playing.window_text.return_value='계속하기'
        oscar=Mock();oscar.window_text.return_value='오스카와 대결하기 +30 XP'
        ui.buttons=Mock(side_effect=[[],[leave,keep_playing],[oscar],[]])
        with patch('round_automation.time.monotonic',side_effect=itertools.count(0,1.3)),patch('round_automation.time.sleep'):
            ui.start_oscar()
        keep_playing.click_input.assert_not_called()
        for item in [exit_button,leave,oscar]:item.click_input.assert_called_once()

    def test_actual_korean_resign_prompt_can_finish_a_rematch(self):
        ui=OscarGameUI.__new__(OscarGameUI);ui.cancelled=lambda:False;ui.dismiss_super_offer=Mock(return_value=False)
        resign=Mock();resign.window_text.return_value='기권하기'
        keep_playing=Mock();keep_playing.window_text.return_value='계속 플레이하기'
        oscar=Mock();oscar.window_text.return_value='오스카와 대결하기 +30 XP'
        ui.buttons=Mock(side_effect=[[keep_playing,resign],[oscar],[]])
        with patch('round_automation.time.monotonic',side_effect=itertools.count(0,1.3)),patch('round_automation.time.sleep'):
            ui.start_oscar()
        keep_playing.click_input.assert_not_called();resign.click_input.assert_called_once();oscar.click_input.assert_called_once()


if __name__=='__main__':unittest.main()
