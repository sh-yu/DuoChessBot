import json
import queue
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

import chess
from PIL import Image,ImageChops

from chess_sync import App,game_end_state
from en_croissant_setup import EnCroissantUI
from round_automation import OscarGameUI
from test_chess_sync import app_for_test,variable

FIXTURES=Path(__file__).with_name('test_fixtures')/'late_oct27'


def control(name,visible=True):
    item=Mock();item.window_text.return_value=name;item.is_visible.return_value=visible
    return item


class LateOctober27Tests(unittest.TestCase):
    def test_actual_mate_with_banner_outside_roi_does_not_time_out(self):
        folder=FIXTURES/'mate-clipped-banner'
        before=[Image.open(folder/(name+'-before.png')).convert('RGB') for name in ['game','analysis']]
        after=[Image.open(folder/(name+'-after.png')).convert('RGB') for name in ['game','analysis']]
        self.assertIsNone(game_end_state(before[0]))
        for dx,dy in [(0,0),(7,-4),(-8,6)]:
            with self.subTest(shift=(dx,dy)):
                self.assertEqual(game_end_state(ImageChops.offset(after[0],dx,dy)),'체크메이트')
        app=app_for_test();app.running=True;app.game_end_vote=None
        app.handle_game_end=lambda frames:App.handle_game_end(app,frames)
        app.baselines=before;app.pending=(0,chess.Move.from_uci('g1g4'),0,after[1])
        app.stable_changes=Mock()
        for now in [20,21]:
            with patch('chess_sync.time.monotonic',return_value=now):App.process(app,after)
        self.assertFalse(app.running);app.pause.assert_not_called()
        app.stable_changes.assert_not_called();app.transmit.assert_not_called()

    def test_actual_cropped_draw_detected_from_text_and_continue(self):
        fixture=json.loads((FIXTURES/'draw-accessibility.json').read_text(encoding='utf-8'))
        ui=OscarGameUI.__new__(OscarGameUI);ui.window=Mock()
        ui.buttons=Mock(return_value=[control(name) for name in fixture['buttons']])
        ui.window.descendants.return_value=[control(name) for name in fixture['texts']]
        self.assertEqual(ui.finished_status(),'무승부네요.')
        ui.buttons.return_value=[]
        self.assertIsNone(ui.finished_status())  # Text in a lesson alone is not an end screen.

    def test_offscreen_new_game_is_still_evidence_of_game_over(self):
        ui=EnCroissantUI.__new__(EnCroissantUI);ui.window=Mock()
        ui.window.descendants.return_value=[control('New Game',False)]
        self.assertTrue(ui.game_over_status())
        ui.window.descendants.assert_called_once_with(control_type='Button')
        ui.window.descendants.return_value=[control('Resign')]
        self.assertFalse(ui.game_over_status())

    def test_pending_move_does_not_disable_terminal_probe(self):
        app=app_for_test();app.running=True;app.root=Mock();app.root.state.return_value='iconic'
        app.regions=[[0,0,512],[600,0,512]];app.photos=[None,None];app.previews=[Mock(),Mock()]
        frames=[Image.new('RGB',(512,512))]*2
        app.grab_pair=Mock(return_value=frames);app.poll_setup_events=Mock()
        app.setup_busy=False;app.setup_detecting=False;app.setup_waiting=False
        app.pending=(0,chess.Move.from_uci('g1g4'),0,frames[1]);app.last_activity=0
        app.align_live_boards=Mock(return_value=True);app.process=Mock();app.probe_analysis_end=Mock()
        with patch('chess_sync.ctypes.windll.user32.GetAsyncKeyState',return_value=0),patch('chess_sync.game_end_state',return_value=None),patch('chess_sync.time.monotonic',return_value=5):
            App.tick(app)
        app.probe_analysis_end.assert_called_once()

    def test_unrecognized_position_saves_once_then_stops_instead_of_waiting_forever(self):
        app=app_for_test();app.validate_fen=variable(False)
        app.stable_changes=Mock(side_effect=[{chess.A8,chess.D8,chess.E3,chess.F5,chess.F8,chess.G8},set()]*2)
        image=Image.new('RGB',(512,512));app.baselines=[image,image]
        with patch('chess_sync.time.monotonic',return_value=10):App.process(app,[image,image])
        app.pause.assert_not_called()
        app.save_diagnostic.assert_called_once_with([image,image],'unrecognized_move')
        with patch('chess_sync.time.monotonic',return_value=23):App.process(app,[image,image])
        app.pause.assert_called_once()
        self.assertEqual(app.save_diagnostic.call_args.args[1],'unrecognized_move_timeout')

    def test_conflicting_boards_save_the_failed_state(self):
        app=app_for_test();app.stable_changes=Mock(side_effect=[{chess.E2,chess.E4},{chess.D2,chess.D4}])
        App.process(app,['game','analysis'])
        app.pause.assert_called_once()
        app.save_diagnostic.assert_called_once_with(['game','analysis'],'boards_conflict')

    def test_explicit_two_cell_queen_reply_is_not_expanded_as_castle(self):
        app=app_for_test();app.baselines=[Image.new('RGB',(512,512))]*2
        app.focus_target=Mock();app.click_square=Mock();app.input_mode=variable('클릭')
        with patch('chess_sync.ctypes.windll.user32.GetAsyncKeyState',return_value=0),patch('chess_sync.time.sleep'):
            App.transmit(app,1,chess.Move.from_uci('d1b1'),app.baselines,expected_squares={chess.D1,chess.B1})
        self.assertEqual(app.pending_squares,{chess.D1,chess.B1})


if __name__=='__main__':unittest.main()
