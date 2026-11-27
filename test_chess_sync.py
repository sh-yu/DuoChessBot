import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import chess
from PIL import Image, ImageDraw, ImageFont
from chess_sync import App, candidates, move_squares, changed, visual_candidates, fast_reply, castle_squares


def variable(value):
    result = Mock()
    result.get.return_value = value
    return result


def app_for_test(fen=chess.STARTING_FEN):
    app = App.__new__(App)
    app.board = chess.Board(fen)
    app.running=False
    app.side = variable('백')
    app.sync_mode = variable('양방향')
    app.dry = variable(False)
    app.detail = Mock()
    app.status = Mock()
    app.flips = [variable(False), variable(False)]
    app.fen = Mock()
    app.threshold = variable(14)
    app.pending = None
    app.pending_squares = None
    app.pending_retried = False
    app.validate_fen = variable(True)
    app.stable = [None, None]
    app.last_diagnostic = None
    app.log = Mock()
    app.pause = Mock()
    app.transmit = Mock()
    app.save_diagnostic = Mock()
    app.probe_analysis_end = Mock()
    # Routing-only unit cases use symbolic image names. End-screen recognition
    # is exercised separately against real screenshots in test_recent_errors.
    app.handle_game_end = Mock(return_value=False)
    return app


class SynchronizationTests(unittest.TestCase):
    def test_capture_with_identical_outline_still_marks_destination(self):
        a=Image.new('RGB',(512,512),'#888888'); b=a.copy()
        ImageDraw.Draw(a).ellipse((272,144,302,179),fill='#222222')
        ImageDraw.Draw(b).ellipse((272,144,302,179),fill='#eeeeee')
        self.assertEqual(changed(a,b,14,False),{chess.E6})

    def test_actual_en_croissant_white_and_black_castling_captures(self):
        folder = Path(__file__).with_name('test_fixtures')
        for a,b,uci in [('white_castle_before','white_castle_after','e1c1'),('white_castle_after','black_castle_after','e8g8')]:
            for flipped in [False,True]:
                with self.subTest(move=uci,flipped=flipped):
                    images = [Image.open(folder/(name+'.png')).convert('RGB') for name in [a,b]]
                    if flipped:
                        images = [im.transpose(Image.Transpose.ROTATE_180) for im in images]
                    squares = changed(*images,14,flipped)
                    self.assertEqual(squares,castle_squares(chess.Move.from_uci(uci)))
                    self.assertEqual(visual_candidates(*images,squares,flipped),[chess.Move.from_uci(uci)])

    @staticmethod
    def render_position(board, flipped=False):
        image = Image.new('RGB', (512, 512))
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype('C:/Windows/Fonts/seguisym.ttf', 53)
        for square in chess.SQUARES:
            f, r = chess.square_file(square), chess.square_rank(square)
            col, row = (7-f, r) if flipped else (f, 7-r)
            draw.rectangle((col*64,row*64,col*64+63,row*64+63), fill='#b4b4b4' if (f+r)%2 else '#eeeeee')
            piece = board.piece_at(square)
            if piece:
                draw.text((col*64+32,row*64+32),piece.unicode_symbol(),font=font,fill='#252525',anchor='mm')
        return image

    def test_all_castles_with_real_piece_glyphs_both_orientations(self):
        for uci in ['e1g1','e1c1','e8g8','e8c8']:
            for flipped in [False, True]:
                with self.subTest(move=uci, flipped=flipped):
                    board = chess.Board('r3k2r/8/8/8/8/8/8/R3K2R '+('b' if uci.startswith('e8') else 'w')+' KQkq - 0 1')
                    before = self.render_position(board, flipped)
                    move = chess.Move.from_uci(uci)
                    board.push(move)
                    after = self.render_position(board, flipped)
                    squares = changed(before,after,14,flipped)
                    self.assertEqual(squares, castle_squares(move))
                    self.assertEqual(visual_candidates(before,after,squares,flipped),[move])

    def test_fast_castle_reply_all_four_castles(self):
        for uci in ['e1g1','e1c1','e8g8','e8c8']:
            for flipped in [False, True]:
                with self.subTest(move=uci, flipped=flipped):
                    color = 'w' if uci.startswith('e8') else 'b'
                    board = chess.Board('r3k2r/1p6/8/8/8/8/1P6/R3K2R '+color+' KQkq - 0 1')
                    original = chess.Move.from_uci('b2b3' if color=='w' else 'b7b6')
                    before = self.render_position(board,flipped)
                    expected = move_squares(board,original)
                    board.push(original)
                    reply = chess.Move.from_uci(uci)
                    board.push(reply)
                    after = self.render_position(board,flipped)
                    squares = changed(before,after,14,flipped)
                    self.assertEqual(fast_reply(before,after,original,expected,squares,flipped),reply)

    def test_fast_castle_reply_waits_for_all_four_squares(self):
        import time
        board=chess.Board('r3k2r/1p6/8/8/8/8/1P6/R3K2R b KQkq - 0 1')
        before=self.render_position(board)
        original=chess.Move.from_uci('b7b6'); board.push(original)
        moved=self.render_position(board)
        reply=chess.Move.from_uci('e1c1'); board.push(reply)
        replied=self.render_position(board)
        app=app_for_test(); app.validate_fen=variable(False)
        app.baselines=[before,before]
        app.pending=(0,original,time.monotonic(),moved)
        app.pending_squares={chess.B7,chess.B6}
        app.stable_changes=Mock(side_effect=[app.pending_squares|castle_squares(reply),app.pending_squares])
        app.process([replied,moved])
        app.transmit.assert_called_once_with(0,reply,[replied,moved],expected_squares=castle_squares(reply))

    def test_manual_castle_confirmation_requires_rook_and_king(self):
        app=app_for_test(); app.input_mode=variable('클릭')
        app.focus_target=Mock(); app.click_square=Mock()
        image=Image.new('RGB',(512,512),'gray'); app.baselines=[image,image]
        move=chess.Move.from_uci('e8g8')
        with patch('chess_sync.time.sleep'),patch('chess_sync.ctypes.windll.user32.GetAsyncKeyState',return_value=0):
            App.transmit(app,0,move,[image,image])
        self.assertEqual(app.pending_squares,castle_squares(move))

    def test_recapture_with_unchanged_destination_silhouette(self):
        before,moved,replied = self.fast_response_images()
        # Destination color/shape change was missed; two origins still emptied.
        self.assertEqual(fast_reply(before,replied,chess.Move.from_uci('e6e8'),{chess.E6,chess.E8},{chess.A8,chess.E6},False),chess.Move.from_uci('a8e8'))

    def test_unchanged_target_retries_only_once(self):
        import time
        app=app_for_test(); app.validate_fen=variable(False)
        image=Image.new('RGB',(512,512),'gray')
        app.baselines=[image,image]
        app.pending=(0,chess.Move.from_uci('e2e4'),time.monotonic()-4,image)
        app.pending_squares={chess.E2,chess.E4}
        app.stable_changes=Mock(return_value=set())
        app.focus_target=Mock(); app.square_point=Mock(return_value=(100,100))
        with patch('chess_sync.pyautogui') as mouse:
            app.process([image,image])
            self.assertTrue(app.pending_retried)
            app.process([image,image])
            mouse.dragTo.assert_called_once()

    def fast_response_images(self):
        before = Image.new('RGB', (512, 512), '#888888')
        ImageDraw.Draw(before).ellipse((16, 16, 46, 51), fill='black')
        ImageDraw.Draw(before).rectangle((272, 144, 302, 179), fill='white')
        moved = Image.new('RGB', (512, 512), '#888888')
        ImageDraw.Draw(moved).ellipse((16, 16, 46, 51), fill='black')
        ImageDraw.Draw(moved).rectangle((272, 16, 302, 51), fill='white')
        replied = Image.new('RGB', (512, 512), '#888888')
        ImageDraw.Draw(replied).ellipse((272, 16, 302, 51), fill='black')
        return before, moved, replied

    def test_fast_capture_reply_detected_without_intermediate_frame(self):
        before, moved, replied = self.fast_response_images()
        original = chess.Move.from_uci('e6e8')
        self.assertEqual(fast_reply(before, replied, original, {chess.E6, chess.E8}, {chess.A8, chess.E6, chess.E8}, False), chess.Move.from_uci('a8e8'))

    def test_fast_response_is_forwarded_to_analysis(self):
        import time
        before, moved, replied = self.fast_response_images()
        app = app_for_test()
        app.validate_fen = variable(False)
        app.baselines = [before, before]
        app.pending = (0, chess.Move.from_uci('e6e8'), time.monotonic(), moved)
        app.pending_squares = {chess.E6, chess.E8}
        app.stable_changes = Mock(side_effect=[{chess.A8, chess.E6, chess.E8}, {chess.E6, chess.E8}])
        app.process([replied, moved])
        app.transmit.assert_called_once_with(0, chess.Move.from_uci('a8e8'), [replied, moved], expected_squares={chess.A8, chess.E8})

    def test_no_fast_reply_when_target_did_not_move(self):
        before, moved, replied = self.fast_response_images()
        self.assertIsNone(fast_reply(before, before, chess.Move.from_uci('e6e8'), {chess.E6,chess.E8}, set(), False))

    def test_visual_game_move_ignores_stale_fen(self):
        app = app_for_test()
        app.validate_fen = variable(False)
        before = Image.new('RGB', (512, 512), '#888888')
        after = before.copy()
        ImageDraw.Draw(before).rectangle((272, 144, 302, 179), fill='white')
        ImageDraw.Draw(after).rectangle((272, 16, 302, 51), fill='white')
        app.baselines = [before, before]
        app.stable_changes = Mock(side_effect=[{chess.E6, chess.E8}, set()])
        app.process([after, before])
        app.transmit.assert_called_once_with(0, chess.Move.from_uci('e6e8'), [after, before])

    def test_visual_capture_identifies_emptied_origin(self):
        before = Image.new('RGB', (512, 512), '#888888')
        ImageDraw.Draw(before).rectangle((272, 144, 302, 179), fill='white')
        ImageDraw.Draw(before).ellipse((272, 16, 302, 51), fill='black')
        after = Image.new('RGB', (512, 512), '#888888')
        ImageDraw.Draw(after).rectangle((272, 16, 302, 51), fill='white')
        self.assertEqual(visual_candidates(before, after, {chess.E6, chess.E8}, False), [chess.Move.from_uci('e6e8')])
    def test_check_highlight_is_not_a_piece_move(self):
        before = Image.new('RGB', (512, 512), '#888888')
        after = before.copy()
        # Same king contour on gray and red a8 tiles.
        ImageDraw.Draw(before).ellipse((17, 14, 46, 52), fill='black')
        painter = ImageDraw.Draw(after)
        painter.rectangle((0, 0, 63, 63), fill='#ff3333')
        painter.ellipse((17, 14, 46, 52), fill='black')
        self.assertEqual(changed(before, after, 14, False), set())

    def test_piece_movement_detected_despite_check_highlight(self):
        before = Image.new('RGB', (512, 512), '#888888')
        painter = ImageDraw.Draw(before)
        painter.ellipse((17, 14, 46, 52), fill='black')
        painter.rectangle((145, 80, 175, 116), fill='white')
        after = Image.new('RGB', (512, 512), '#888888')
        painter = ImageDraw.Draw(after)
        painter.rectangle((0, 0, 63, 63), fill='#ff3333')
        painter.ellipse((17, 14, 46, 52), fill='black')
        painter.rectangle((145, 16, 175, 52), fill='white')
        self.assertEqual(changed(before, after, 14, False), {chess.C7, chess.C8})

    def test_white_analysis_move_routes_to_game(self):
        app = app_for_test()
        app.stable_changes = Mock(side_effect=[set(), {chess.E2, chess.E4}])
        app.process(['game', 'analysis'])
        app.transmit.assert_called_once_with(1, chess.Move.from_uci('e2e4'), ['game', 'analysis'])

    def test_own_white_move_in_game_also_routes_to_analysis(self):
        app = app_for_test()
        app.stable_changes = Mock(side_effect=[{chess.E2, chess.E4}, set()])
        app.process(['game', 'analysis'])
        app.transmit.assert_called_once_with(0, chess.Move.from_uci('e2e4'), ['game', 'analysis'])

    def test_black_analysis_move_also_routes_to_game(self):
        board = chess.Board()
        board.push_uci('e2e4')
        app = app_for_test(board.fen())
        app.stable_changes = Mock(side_effect=[set(), {chess.E7, chess.E5}])
        app.process(['game', 'analysis'])
        app.transmit.assert_called_once_with(1, chess.Move.from_uci('e7e5'), ['game', 'analysis'])

    def test_game_only_mode_does_not_send_analysis_moves(self):
        app = app_for_test()
        app.sync_mode = variable('대국 → 분석')
        app.stable_changes = Mock(side_effect=[set(), {chess.E2, chess.E4}])
        app.process(['game', 'analysis'])
        app.transmit.assert_not_called()

    def test_same_move_in_both_windows_does_not_replay(self):
        app = app_for_test()
        image=Image.new('RGB',(512,512));app.baselines=[image,image]
        app.stable_changes = Mock(side_effect=[{chess.E2, chess.E4}, {chess.E2, chess.E4}])
        app.process([image,image])
        self.assertEqual(app.board.peek(), chess.Move.from_uci('e2e4'))
        app.transmit.assert_not_called()

    def test_conflicting_changes_pause(self):
        app = app_for_test()
        app.stable_changes = Mock(side_effect=[{chess.E2, chess.E4}, {chess.D2, chess.D4}])
        app.process(['game', 'analysis'])
        app.transmit.assert_not_called()
        app.pause.assert_called_once()

    def test_unstable_target_delays_transfer(self):
        app = app_for_test()
        app.stable_changes = Mock(side_effect=[{chess.E2, chess.E4}, None])
        app.process(['game', 'analysis'])
        app.transmit.assert_not_called()

    def test_black_game_move_routes_to_analysis(self):
        board = chess.Board()
        board.push_uci('e2e4')
        app = app_for_test(board.fen())
        app.stable_changes = Mock(side_effect=[{chess.E7, chess.E5}, set()])
        app.process(['game', 'analysis'])
        app.transmit.assert_called_once_with(0, chess.Move.from_uci('e7e5'), ['game', 'analysis'])

    def test_current_puzzle_needs_actual_fen(self):
        squares = {chess.C7, chess.G3}
        self.assertEqual(candidates(chess.Board(), squares), [])
        board = chess.Board('k6r/ppQ3p1/5p2/P7/4P1p1/1P2P2q/3r3P/2R2RK1 w - - 0 1')
        self.assertEqual(candidates(board, squares), [chess.Move.from_uci('c7g3')])

    def test_wrong_fen_reports_reason_without_click(self):
        app = app_for_test()
        app.stable_changes = Mock(side_effect=[set(), {chess.C7, chess.G3}])
        app.process(['game', 'analysis'])
        app.transmit.assert_not_called()
        self.assertIn('FEN', app.status.set.call_args.args[0])

    def test_acknowledgment_advances_position_without_echo(self):
        app = app_for_test()
        image = Image.new('RGB', (512, 512))
        app.baselines=[image,image]
        move = chess.Move.from_uci('e2e4')
        import time
        app.pending = (0, move, time.monotonic(), image)
        app.stable_changes = Mock(side_effect=[{chess.E2, chess.E4}, {chess.E2, chess.E4}])
        app.process([image, image])
        self.assertIsNone(app.pending)
        self.assertEqual(app.board.peek(), move)
        app.transmit.assert_not_called()

    def test_click_sequence_and_drag_mode(self):
        for mode in ['클릭', '드래그']:
            with self.subTest(mode=mode):
                app = app_for_test()
                app.input_mode = variable(mode)
                app.focus_target = Mock()
                app.click_square = Mock()
                app.square_point = Mock(side_effect=[(100, 100), (100, 200)])
                app.baselines = [Image.new('RGB', (512, 512))]*2
                with patch('chess_sync.pyautogui') as mouse, patch('chess_sync.time.sleep'), patch('chess_sync.ctypes.windll.user32.GetAsyncKeyState', return_value=0):
                    App.transmit(app, 1, chess.Move.from_uci('e2e4'), app.baselines)
                    app.focus_target.assert_called_once_with(0)
                    if mode == '클릭':
                        self.assertEqual(app.click_square.call_count, 2)
                    else:
                        mouse.dragTo.assert_called_once_with(100, 200, duration=0.22)

    def test_special_move_squares(self):
        board = chess.Board('r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1')
        self.assertEqual(move_squares(board, chess.Move.from_uci('e1g1')), {chess.E1, chess.F1, chess.G1, chess.H1})
        board = chess.Board('4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1')
        self.assertEqual(move_squares(board, chess.Move.from_uci('e5d6')), {chess.E5, chess.D5, chess.D6})


if __name__ == '__main__':
    unittest.main()
