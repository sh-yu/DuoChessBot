import json
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

import chess
from PIL import Image

from chess_sync import (App,changed,visual_candidates,fast_reply,rotate_board_cells,
                        infer_orientation,resolve_orientations)
from test_chess_sync import app_for_test,variable
import test_chess_sync as support


class StateVar:
    def __init__(self,value): self.value=value
    def get(self): return self.value
    def set(self,value): self.value=value


class EnPassantOrientationTests(unittest.TestCase):
    def fixture(self,name):
        folder=Path(__file__).with_name('test_fixtures')/'diagnostics'/name
        details=json.loads((folder/'details.json').read_text(encoding='utf-8'))
        before=[Image.open(folder/(label+'-before.png')).convert('RGB') for label in ['game','analysis']]
        after=[Image.open(folder/(label+'-after.png')).convert('RGB') for label in ['game','analysis']]
        return details,before,after

    def test_two_recorded_fast_en_passant_failures_with_opposite_directions(self):
        for name,uci in [('20261022-215556','d5c6'),('20261022-223252','e5d6')]:
            for turns in [(False,False),(False,True),(True,False),(True,True)]:
                with self.subTest(case=name,directions=turns):
                    details,before,after=self.fixture(name)
                    before=[rotate_board_cells(im) if turns[i] else im for i,im in enumerate(before)]
                    after=[rotate_board_cells(im) if turns[i] else im for i,im in enumerate(after)]
                    flips=resolve_orientations(before,[False,False])
                    self.assertEqual(flips,list(turns))
                    app=app_for_test();app.validate_fen=variable(False)
                    app.flips=[StateVar(flip) for flip in flips]
                    app.baselines=before
                    original=chess.Move.from_uci(details['move'])
                    app.pending=(1,original,time.monotonic(),after[0])
                    app.pending_squares=set(map(chess.parse_square,details['expected']))
                    app.stable_changes=Mock(side_effect=[changed(before[i],after[i],14,flips[i]) for i in range(2)])
                    App.process(app,after)
                    reply=chess.Move.from_uci(uci)
                    app.transmit.assert_called_once_with(1,reply,after,expected_squares={reply.from_square,reply.to_square,original.to_square})
                    app.pause.assert_not_called()

    def test_white_and_black_en_passant_three_cell_changes(self):
        cases=[('4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1','e5d6'),
               ('4k3/8/8/8/3Pp3/8/8/4K3 b - d3 0 1','e4d3')]
        for fen,uci in cases:
            for turned in [False,True]:
                with self.subTest(move=uci,turned=turned):
                    board=chess.Board(fen)
                    a=support.SynchronizationTests.render_position(board)
                    move=chess.Move.from_uci(uci);board.push(move)
                    b=support.SynchronizationTests.render_position(board)
                    if turned: a,b=rotate_board_cells(a),rotate_board_cells(b)
                    squares=changed(a,b,14,turned)
                    self.assertEqual(len(squares),3)
                    self.assertEqual(visual_candidates(a,b,squares,turned),[move])

    def test_black_fast_en_passant(self):
        board=chess.Board('4k3/8/8/8/4p3/8/3P4/4K3 w - - 0 1')
        a=support.SynchronizationTests.render_position(board)
        original=chess.Move.from_uci('d2d4');board.push(original)
        reply=chess.Move.from_uci('e4d3');board.push(reply)
        b=support.SynchronizationTests.render_position(board)
        self.assertEqual(fast_reply(a,b,original,{chess.D2,chess.D4},changed(a,b,14,False),False),reply)

    def test_rejects_capture_if_original_was_not_reflected(self):
        details,before,after=self.fixture('20261022-215652')
        squares=changed(before[1],after[1],14,False)
        self.assertIsNone(fast_reply(before[1],after[1],chess.Move.from_uci(details['move']),set(map(chess.parse_square,details['expected'])),squares,False))

    def test_both_real_themes_auto_detect_white_or_black_at_bottom(self):
        for name,initial in [('20261022-223252',False),('20261022-221154',True)]:
            _,images,_=self.fixture(name)
            for a in [False,True]:
                for b in [False,True]:
                    with self.subTest(case=name,rotations=(a,b)):
                        pair=[rotate_board_cells(im) if rotate else im for im,rotate in zip(images,[a,b])]
                        self.assertEqual(resolve_orientations(pair,[False,False]),[initial^a,initial^b])

    def test_live_flip_preserves_pending_source_image_and_coordinates(self):
        _,before,_=self.fixture('20261022-223252')
        app=app_for_test();app.auto_direction=variable(True)
        app.flips=[StateVar(False),StateVar(False)]
        app.orientation_votes=[0,0];app.baselines=before.copy()
        app.pending=(0,chess.Move.from_uci('e2e4'),time.monotonic(),before[1])
        current=[before[0],rotate_board_cells(before[1])]
        self.assertFalse(App.align_live_boards(app,current))
        self.assertTrue(App.align_live_boards(app,current))
        self.assertTrue(app.flips[1].get())
        self.assertFalse(changed(app.pending[3],current[1],14,True))
        self.assertEqual(app.pending[1],chess.Move.from_uci('e2e4'))
        self.assertTrue(App.align_live_boards(app,current))
        self.assertTrue(app.flips[1].get())

    def test_live_flip_and_en_passant_in_same_frame(self):
        board=chess.Board('4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1')
        before=support.SynchronizationTests.render_position(board)
        board.push_uci('e5d6');after=rotate_board_cells(support.SynchronizationTests.render_position(board))
        app=app_for_test();app.auto_direction=variable(True)
        app.flips=[StateVar(False),StateVar(False)]
        app.orientation_votes=[0,0];app.baselines=[before,before]
        self.assertFalse(App.align_live_boards(app,[before,after]))
        self.assertTrue(App.align_live_boards(app,[before,after]))
        squares=changed(app.baselines[1],after,14,app.flips[1].get())
        self.assertEqual(visual_candidates(app.baselines[1],after,squares,True),[chess.Move.from_uci('e5d6')])

    def test_pending_target_flip_and_fast_en_passant_together(self):
        details,before,after=self.fixture('20261022-223252')
        current=[after[0],rotate_board_cells(after[1])]
        app=app_for_test();app.auto_direction=variable(True);app.validate_fen=variable(False)
        app.flips=[StateVar(False),StateVar(False)];app.orientation_votes=[0,0]
        app.baselines=before.copy()
        app.pending=(1,chess.Move.from_uci('d7d5'),time.monotonic(),after[0])
        app.pending_squares={chess.D7,chess.D5}
        self.assertFalse(App.align_live_boards(app,current))
        self.assertTrue(App.align_live_boards(app,current))
        app.stable_changes=Mock(side_effect=[changed(app.baselines[i],current[i],14,app.flips[i].get()) for i in range(2)])
        App.process(app,current)
        app.transmit.assert_called_once_with(1,chess.Move.from_uci('e5d6'),current,expected_squares={chess.E5,chess.D5,chess.D6})

    def test_reply_can_land_on_square_cleared_by_en_passant(self):
        original=chess.Move.from_uci('e5d6')
        board=chess.Board('4k3/8/8/r2pP3/8/8/8/4K3 w - d6 0 1')
        before=support.SynchronizationTests.render_position(board)
        board.push(original);reply=chess.Move.from_uci('a5d5')
        self.assertIn(reply,board.legal_moves)
        board.push(reply);after=support.SynchronizationTests.render_position(board)
        self.assertEqual(fast_reply(before,after,original,{chess.E5,chess.D5,chess.D6},changed(before,after,14,False),False),reply)

    def test_sparse_board_uses_relative_direction_without_guessing_from_home_ranks(self):
        _,images,_=self.fixture('20261022-223252')
        sparse=[]
        for i,image in enumerate(images):
            canvas=Image.new('RGB',(512,512),'#162327' if i==0 else '#91979d')
            for square in [chess.E8,chess.G1]:
                col=chess.square_file(square);row=7-chess.square_rank(square)
                canvas.paste(image.crop((col*64,row*64,col*64+64,row*64+64)),(col*64,row*64))
            self.assertIsNone(infer_orientation(canvas))
            sparse.append(canvas)
        self.assertEqual(resolve_orientations([sparse[0],rotate_board_cells(sparse[1])],[False,False]),[False,True])


if __name__=='__main__':
    unittest.main()
