import unittest
import time
import json
from pathlib import Path
from unittest.mock import Mock,patch

import chess
from PIL import Image,ImageChops

from en_croissant_setup import prepare_game,SetupError
from chess_sync import App,opening_move,rotate_board_cells,changed,detect_player_color
from test_chess_sync import app_for_test,variable
from test_enpassant_orientation import StateVar


class SetupTests(unittest.TestCase):
    def image(self,name):
        return Image.open(Path(__file__).with_name('test_fixtures')/'startup'/(name+'-initial.png')).convert('RGB')

    @staticmethod
    def move_sprite(image,move):
        result=image.copy()
        def box(square):
            col=chess.square_file(square);row=7-chess.square_rank(square)
            return col*64,row*64,col*64+64,row*64+64
        origin,destination=box(move.from_square),box(move.to_square)
        result.paste(image.crop(destination),origin[:2])
        result.paste(image.crop(origin),destination[:2])
        return result

    def test_role_start_flip_sequence_for_each_own_color(self):
        for color,opponent in [('white','black'),('black','white')]:
            with self.subTest(my_color=color):
                adapter=Mock();snapshot=Mock()
                recorder=Mock();recorder.attach_mock(adapter,'ui');recorder.attach_mock(snapshot,'snapshot')
                prepare_game(adapter,color,snapshot)
                from unittest.mock import call
                self.assertEqual(recorder.mock_calls,[call.ui.require_setup_screen(),call.ui.set_role(opponent,'Human'),call.ui.set_role(color,'Engine'),call.snapshot(),call.ui.start_game(),call.ui.flip_board()])

    def test_cancel_does_not_start_or_flip(self):
        adapter=Mock();state={'cancelled':False}
        def snapshot():state['cancelled']=True
        with self.assertRaises(SetupError):prepare_game(adapter,'black',snapshot,cancelled=lambda:state['cancelled'])
        adapter.start_game.assert_not_called();adapter.flip_board.assert_not_called()

    def test_all_20_white_openings_recognized_in_both_real_themes_and_directions(self):
        for name in ['game','analysis']:
            image=self.image(name)
            self.assertIsNone(opening_move(image,False))
            for move in chess.Board().legal_moves:
                after=self.move_sprite(image,move)
                for flipped in [False,True]:
                    with self.subTest(theme=name,move=move.uci(),flipped=flipped):
                        frame=rotate_board_cells(after) if flipped else after
                        self.assertEqual(opening_move(frame,flipped),move)

    def ready_app(self,color):
        app=app_for_test();app.validate_fen=variable(False)
        app.flips=[StateVar(False),StateVar(False)]
        app.setup_my_color=color;app.setup_reference=self.image('analysis');app.setup_reference_flip=False
        app.setup_waiting=True;app.running=False;app.save=Mock()
        return app

    def test_opponent_white_first_move_already_on_game_is_entered_into_human(self):
        move=chess.Move.from_uci('e2e4');game=self.move_sprite(self.image('game'),move)
        images=[game,self.image('analysis')];app=self.ready_app('black')
        App.activate_prepared_game(app,images,[False,False],move,None)
        app.transmit.assert_called_once_with(0,move,images,expected_squares={chess.E2,chess.E4})
        self.assertTrue(app.running)

    def test_white_engine_first_move_is_not_swallowed_by_start_baseline(self):
        move=chess.Move.from_uci('e2e4');images=[self.image('game'),self.move_sprite(self.image('analysis'),move)]
        app=self.ready_app('white')
        App.activate_prepared_game(app,images,[False,False],None,move)
        self.assertEqual(app.baselines,images)
        app.transmit.assert_called_once_with(1,move,images,expected_squares={chess.E2,chess.E4})

    def test_first_move_already_in_both_boards_is_not_replayed(self):
        move=chess.Move.from_uci('g1f3')
        images=[self.move_sprite(self.image(name),move) for name in ['game','analysis']]
        app=self.ready_app('black')
        App.activate_prepared_game(app,images,[False,False],move,move)
        app.transmit.assert_not_called();self.assertEqual(app.baselines,images)

    def test_detect_my_color_from_bottom_for_both_colors_and_every_white_opening(self):
        for name in ['game','analysis']:
            initial=self.image(name)
            for first in [None,*chess.Board().legal_moves]:
                image=self.move_sprite(initial,first) if first else initial
                for flipped,color in [(False,'white'),(True,'black')]:
                    with self.subTest(theme=name,first=first,color=color):
                        frame=rotate_board_cells(image) if flipped else image
                        self.assertEqual(detect_player_color(frame),(color,first))

    def test_popup_or_missing_board_does_not_select_a_color(self):
        for color in ['#ededed','#282828']:
            with self.assertRaises(SetupError):
                detect_player_color(Image.new('RGB',(512,512),color))

    def test_auto_detection_waits_for_stability_then_configures_detected_color(self):
        app=self.ready_app('white')
        app.side=StateVar('백')  # Stored value must not choose engine roles.
        app.setup_detecting=True;app.setup_settle_until=0;app.setup_match=None
        app.launch_setup_worker=Mock()
        frame=rotate_board_cells(self.image('game'))
        with patch('chess_sync.time.monotonic',return_value=10):
            App.try_detect_player(app,frame)
        app.launch_setup_worker.assert_not_called()
        with patch('chess_sync.time.monotonic',return_value=11):
            App.try_detect_player(app,frame)
        self.assertEqual(app.setup_my_color,'black')
        self.assertEqual(app.side.get(),'흑')
        self.assertTrue(app.flips[0].get())
        self.assertFalse(app.setup_detecting)
        app.launch_setup_worker.assert_called_once()

    def test_latest_real_first_move_failures_relay_black_engine_reply(self):
        for name in ['20261023-002642','20261023-002709']:
            with self.subTest(capture=name):
                folder=Path(__file__).with_name('test_fixtures')/'startup_failures'/name
                details=json.loads((folder/'details.json').read_text(encoding='utf-8'))
                game=Image.open(folder/'game-before.png').convert('RGB')
                stale=Image.open(folder/'analysis-before.png').convert('RGB')
                after=Image.open(folder/'analysis-after.png').convert('RGB')
                # Undo the two real pawn moves to replay the post-Flip initial
                # frame using its actual raster alignment, rather than the
                # pre-Flip reference that caused the reported false alarm.
                canonical=rotate_board_cells(after)
                initial=self.move_sprite(self.move_sprite(canonical,chess.Move.from_uci('e4e2')),chess.Move.from_uci('e5e7'))
                initial=rotate_board_cells(initial)
                self.assertGreater(len(changed(stale,after,14,True)),12)
                self.assertIsNone(opening_move(initial,True))
                self.assertEqual(detect_player_color(game)[0],'black')
                app=self.ready_app('black');app.flips=[StateVar(True),StateVar(True)]
                app.setup_reference=stale;app.setup_reference_flip=True
                first=chess.Move.from_uci('e2e4');reply=chess.Move.from_uci('e7e5')
                images=[game,initial]
                App.activate_prepared_game(app,images,[True,True],first,None)
                app.transmit.assert_called_once_with(0,first,images,expected_squares={chess.E2,chess.E4})
                self.assertEqual(app.baselines,images)
                app.transmit.reset_mock()
                app.pending=(1,first,time.monotonic(),game);app.pending_squares={chess.E2,chess.E4}
                current=[game,after]
                app.stable_changes=Mock(side_effect=[changed(images[i],current[i],14,True) for i in range(2)])
                App.process(app,current)
                app.transmit.assert_called_once_with(1,reply,current,expected_squares={chess.E7,chess.E5})
                app.pause.assert_not_called()

    def test_no_move_at_start_uses_current_frames_for_later_first_move(self):
        for color in ['white','black']:
            app=self.ready_app(color)
            initial=[self.image('game'),self.image('analysis')]
            app.setup_reference=Image.new('RGB',(512,512),'red')
            App.activate_prepared_game(app,initial,[False,False],None,None)
            self.assertEqual(app.baselines,initial)
            move=chess.Move.from_uci('g1f3');source=1 if color=='white' else 0
            images=list(initial);images[source]=self.move_sprite(initial[source],move)
            app.stable_changes=Mock(side_effect=[changed(initial[i],images[i],14,False) for i in range(2)])
            App.process(app,images)
            app.transmit.assert_called_once_with(source,move,images)


if __name__=='__main__':unittest.main()
