import json
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch

import chess
from PIL import Image,ImageDraw

from chess_sync import App,game_end_state
from en_croissant_setup import EnCroissantUI,SetupError
from test_chess_sync import app_for_test


FIXTURES=Path(__file__).with_name('test_fixtures')


class RecentErrorTests(unittest.TestCase):
    def test_recent_mate_and_result_screens_finish_without_timeout_or_retry(self):
        for name,state in [('20261024-113012','체크메이트'),('20261024-112618','대국 완료'),('20261024-080010','체크메이트')]:
            with self.subTest(capture=name):
                folder=FIXTURES/'recent_errors'/name
                details=json.loads((folder/'details.json').read_text(encoding='utf-8'))
                before=[Image.open(folder/(label+'-before.png')).convert('RGB') for label in ['game','analysis']]
                after=[Image.open(folder/(label+'-after.png')).convert('RGB') for label in ['game','analysis']]
                self.assertIsNone(game_end_state(before[0]))
                self.assertEqual(game_end_state(after[0]),state)
                app=app_for_test();app.handle_game_end=lambda images:App.handle_game_end(app,images)
                app.running=True;app.baselines=before;app.game_end_vote=None
                app.pending=(0,chess.Move.from_uci(details['move']),time.monotonic()-20,after[1])
                app.pending_squares=set(map(chess.parse_square,details['expected']))
                app.stable_changes=Mock()
                with patch('chess_sync.time.monotonic',return_value=100):App.process(app,after)
                self.assertTrue(app.running)
                with patch('chess_sync.time.monotonic',return_value=101):App.process(app,after)
                self.assertFalse(app.running);self.assertIsNone(app.pending)
                app.stable_changes.assert_not_called()
                app.transmit.assert_not_called();app.pause.assert_not_called()
                self.assertIn(state,app.log.call_args.args[0])

    def test_normal_boards_and_old_error_popups_do_not_look_like_finished_games(self):
        for folder in [FIXTURES/'diagnostics',FIXTURES/'startup_failures']:
            for path in folder.glob('*/game-*.png'):
                with self.subTest(image=path):
                    self.assertIsNone(game_end_state(Image.open(path).convert('RGB')))
        # A uniform empty panel with no result text is also insufficient.
        self.assertIsNone(game_end_state(Image.new('RGB',(512,512),'#203038')))

    def test_transient_end_overlay_cancels_its_confirmation_when_board_returns(self):
        folder=FIXTURES/'recent_errors'/'20261024-113012'
        before=Image.open(folder/'game-before.png').convert('RGB')
        after=Image.open(folder/'game-after.png').convert('RGB')
        app=app_for_test();app.running=True;app.game_end_vote=None
        with patch('chess_sync.time.monotonic',return_value=100):
            self.assertTrue(App.handle_game_end(app,[after,after]))
        self.assertFalse(App.handle_game_end(app,[before,before]))
        with patch('chess_sync.time.monotonic',return_value=110):
            self.assertTrue(App.handle_game_end(app,[after,after]))
        self.assertTrue(app.running);app.log.assert_not_called()

    def test_role_selection_requeries_after_webview_rerenders(self):
        def button(name,selected):
            result=Mock();result.window_text.return_value=name
            result.iface_selection_item=SimpleNamespace(CurrentIsSelected=selected)
            return result
        old=[button('Human',True),button('Engine',False),button('Human',False),button('Engine',True)]
        delayed=[button('Human',True),button('Engine',False),button('Human',False),button('Engine',True)]
        current=[button('Human',True),button('Engine',False),button('Human',True),button('Engine',False)]
        ui=EnCroissantUI.__new__(EnCroissantUI);ui.window=Mock();ui.cancelled=lambda:False
        ui.window.descendants.side_effect=[old,delayed,current]
        with patch('en_croissant_setup.time.sleep'):
            ui.set_role('black','Human')
        old[2].select.assert_called_once();current[2].select.assert_not_called()

    def test_role_selection_wait_can_be_cancelled(self):
        buttons=[]
        for name in ['Human','Engine','Human','Engine']:
            button=Mock();button.window_text.return_value=name
            button.iface_selection_item=SimpleNamespace(CurrentIsSelected=False);buttons.append(button)
        ui=EnCroissantUI.__new__(EnCroissantUI);ui.window=Mock();ui.cancelled=lambda:True
        ui.window.descendants.return_value=buttons
        with self.assertRaises(SetupError):ui.set_role('black','Human')


if __name__=='__main__':unittest.main()
