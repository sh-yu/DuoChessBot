import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

import chess
from PIL import Image
from auto_recovery import position_key,observe_position,legal_recovery_plan
from chess_sync import App,tile_for,edge_density,rotate_board_cells
from chess_vision import ASSETS,learn_pieces
from mobile_monitor import RoundLedger,status_text
from test_chess_sync import app_for_test
from test_enpassant_orientation import StateVar


def key_after(board,*moves):
    after=board.copy()
    for uci in moves:after.push_uci(uci)
    return position_key(after)


def recovery_app():
    app=app_for_test();app.init_recovery();app.auto_recover=StateVar(True);app.auto_direction=StateVar(False)
    app.recovery_armed=True;app.root=Mock();app.regions=[[0,0,512],[600,0,512]]
    app.setup_busy=False;app.setup_waiting=False;app.setup_detecting=False
    app.setup_cancel=threading.Event();app.setup_snapshot_ready=threading.Event()
    app.setup_events=queue.Queue();app.setup_id=1;app.shadow_board=chess.Board()
    app.flips=[StateVar(False),StateVar(False)];app.save=Mock()
    app.launch_recovery_probe=Mock()
    app.piece_templates=[learn_pieces(Image.open(ASSETS/(name+'-initial.png')).convert('RGB'),False,tile_for)
                         for name in ['game','analysis']]
    return app


def images_after_e4():
    images=[]
    for name in ['game','analysis']:
        image=Image.open(ASSETS/(name+'-initial.png')).convert('RGB')
        # e2/e4 have the same checker color, preserving the actual sprites.
        pawn=image.crop((256,384,320,448));empty=image.crop((256,256,320,320))
        image.paste(empty,(256,384));image.paste(pawn,(256,256));images.append(image)
    return images


class RecoveryTests(unittest.TestCase):
    def test_same_legal_position_is_resumed_without_a_move(self):
        board=chess.Board();plan=legal_recovery_plan(board,[position_key(board)]*2)
        self.assertEqual(plan['confirmed'],());self.assertIsNone(plan['move'])

    def test_one_missing_move_and_two_ply_fast_reply_have_unique_directions(self):
        board=chess.Board()
        plan=legal_recovery_plan(board,[position_key(board),key_after(board,'e2e4')])
        self.assertEqual((plan['source'],plan['move'].uci()),(1,'e2e4'))
        plan=legal_recovery_plan(board,[key_after(board,'e2e4'),key_after(board,'e2e4','e7e5')])
        self.assertEqual([m.uci() for m in plan['confirmed']],['e2e4'])
        self.assertEqual((plan['source'],plan['move'].uci()),(1,'e7e5'))

    def test_divergent_and_illegal_boards_are_rejected_even_if_occupancy_matches(self):
        board=chess.Board()
        self.assertIsNone(legal_recovery_plan(board,[key_after(board,'e2e4'),key_after(board,'d2d4')]))
        wrong=dict(position_key(board));wrong[chess.E2]='B';wrong=tuple(sorted(wrong.items()))
        self.assertIsNone(legal_recovery_plan(board,[wrong,wrong]))
        self.assertIsNone(legal_recovery_plan(None,[position_key(board)]*2))
        self.assertIsNone(legal_recovery_plan(board,[None,position_key(board)]))

    def test_castle_en_passant_and_each_promotion_are_legal_repairs(self):
        cases=[('r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1','e1g1'),
               ('4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1','e5d6')]
        cases.extend(('7k/P7/8/8/8/8/8/7K w - - 0 1','a7a8'+piece) for piece in 'qrbn')
        for fen,uci in cases:
            with self.subTest(move=uci):
                board=chess.Board(fen);plan=legal_recovery_plan(board,[key_after(board,uci),position_key(board)])
                self.assertEqual((plan['source'],plan['move'].uci()),(0,uci))

    def test_actual_piece_templates_read_both_themes_and_flips(self):
        for name in ['game','analysis']:
            image=Image.open(ASSETS/(name+'-initial.png')).convert('RGB')
            templates=learn_pieces(image,False,tile_for)
            for flipped in [False,True]:
                current=rotate_board_cells(image) if flipped else image
                self.assertEqual(observe_position(current,flipped,templates,tile_for,edge_density),position_key(chess.Board()))

    def test_actual_e4_images_repair_and_wait_for_confirmation_before_success(self):
        app=recovery_app();after=images_after_e4()
        before=Image.open(ASSETS/'game-initial.png').convert('RGB')
        frames=[before,after[1]]
        with patch('auto_recovery.time.monotonic',return_value=0):self.assertTrue(app.request_recovery('confirmation_timeout'))
        app.recovery.update(probe_started=True,probe_done=True)
        with patch('auto_recovery.time.monotonic',return_value=3):app.poll_recovery(frames)
        with patch('auto_recovery.time.monotonic',return_value=4),patch('ctypes.windll.user32.GetAsyncKeyState',return_value=0):
            app.poll_recovery(frames)
        self.assertEqual(app.recovery['phase'],'confirming')
        app.transmit.assert_called_once_with(1,chess.Move.from_uci('e2e4'),frames,expected_squares={chess.E2,chess.E4})
        self.assertTrue(app.running)
        App.record_shadow(app,chess.Move.from_uci('e2e4'))
        self.assertIsNone(app.recovery);self.assertEqual(app.shadow_board.peek().uci(),'e2e4')

    def test_f8_during_image_analysis_prevents_recovery_clicks(self):
        app=recovery_app();frames=images_after_e4()
        with patch('auto_recovery.time.monotonic',return_value=0):app.request_recovery('fault')
        app.recovery.update(probe_started=True,probe_done=True)
        app.recovery['stable']=(1,frames)
        with patch('auto_recovery.time.monotonic',return_value=4),patch('ctypes.windll.user32.GetAsyncKeyState',return_value=0x8000):
            app.poll_recovery(frames)
        app.pause.assert_called_once();app.transmit.assert_not_called()

    def test_same_position_success_has_no_duplicate_click_or_round_increment(self):
        app=recovery_app();frames=[Image.open(ASSETS/(name+'-initial.png')).convert('RGB') for name in ['game','analysis']]
        with patch('auto_recovery.time.monotonic',return_value=0):app.request_recovery('source_changed')
        app.recovery.update(probe_started=True,probe_done=True,stable=(1,frames))
        with patch('auto_recovery.time.monotonic',return_value=4),patch('ctypes.windll.user32.GetAsyncKeyState',return_value=0):app.poll_recovery(frames)
        app.transmit.assert_not_called();self.assertTrue(app.running);self.assertIsNone(app.recovery)

    def test_manual_pause_cancels_and_stale_probe_result_cannot_restart(self):
        app=recovery_app()
        app.request_recovery('fault');serial=app.recovery['id']
        App.pause(app)
        self.assertIsNone(app.recovery);self.assertFalse(app.recovery_armed);self.assertTrue(app.recovery_cancel.is_set())
        app.recovery_probe_result((serial,None));self.assertIsNone(app.recovery)
        self.assertFalse(app.request_recovery('late_error'))

    def test_disabled_and_dry_modes_never_schedule_recovery(self):
        app=recovery_app();app.auto_recover.set(False)
        self.assertFalse(app.request_recovery('fault'));app.auto_recover.set(True);app.dry=StateVar(True)
        self.assertFalse(app.request_recovery('fault'));app.root.iconify.assert_not_called()

    def test_unknown_position_restarts_and_three_failures_stop_the_loop(self):
        app=recovery_app();app.shadow_board=None;app.start_rematch=Mock()
        for index in range(3):
            with patch('auto_recovery.time.monotonic',return_value=index*20):app.request_recovery('fault')
            with patch('auto_recovery.time.monotonic',return_value=index*20+16):app.poll_recovery([None,None])
            self.assertEqual(app.recovery['phase'],'restarting')
        with patch('auto_recovery.time.monotonic',return_value=66):
            app.request_recovery('fourth fault');app.recovery_restart()
        self.assertEqual(app.start_rematch.call_count,3)
        self.assertIsNone(app.recovery);self.assertFalse(app.recovery_armed)

    def test_rate_budget_expires_after_ten_minutes(self):
        app=recovery_app();app.start_rematch=Mock();app.request_recovery('fault')
        app.recovery_restarts.extend([0,1,2])
        with patch('auto_recovery.time.monotonic',return_value=603):app.recovery_restart()
        app.start_rematch.assert_called_once();self.assertEqual(list(app.recovery_restarts),[603])

    def test_relay_failure_does_not_retry_the_same_move_forever(self):
        app=recovery_app();app.request_recovery('fault')
        app.recovery.update(phase='confirming',local_tries=2)
        app.request_recovery('confirmation_timeout')
        self.assertEqual(app.recovery['local_tries'],2)

    def test_disabling_recovery_does_not_pause_a_healthy_game(self):
        app=recovery_app();app.running=True;app.auto_recover.set(False)
        app.recovery_option_changed();app.pause.assert_not_called();self.assertTrue(app.running)

    def test_two_minute_stall_triggers_recovery_but_not_manual_pause(self):
        app=recovery_app();app.running=True;app.last_activity=0
        with patch('auto_recovery.time.monotonic',return_value=121):app.check_progress_stall([None,None])
        self.assertIsNotNone(app.recovery);self.assertEqual(app.recovery['reason'],'progress_stalled')
        app.save_diagnostic.assert_called_once_with([None,None],'progress_stalled')
        App.pause(app)
        with patch('auto_recovery.time.monotonic',return_value=500):app.check_progress_stall([None,None])
        self.assertIsNone(app.recovery)

    def test_capture_failure_cannot_leave_recovery_waiting_forever(self):
        app=recovery_app();app.start_rematch=Mock();app.poll_setup_events=Mock()
        app.grab_pair=Mock(side_effect=OSError('screen capture unavailable'));app.baselines=None
        with patch('auto_recovery.time.monotonic',return_value=0):app.request_recovery('capture_failed')
        with patch('auto_recovery.time.monotonic',return_value=20),patch('ctypes.windll.user32.GetAsyncKeyState',return_value=0):
            App.tick(app)
        app.start_rematch.assert_called_once();self.assertEqual(app.recovery['phase'],'restarting')

    def test_snapshot_of_latest_divergence_does_not_blindly_acknowledge_a_click(self):
        folder=Path(__file__).with_name('test_fixtures')/'recovery'/'20261029-112916'
        app=recovery_app()
        images=[Image.open(folder/(name+'-after.png')).convert('RGB') for name in ['game','analysis']]
        observed=[observe_position(images[i],False,app.piece_templates[i],tile_for,edge_density) for i in range(2)]
        board=chess.Board('5k2/1q6/1P1p2Q1/3Pp3/8/3B4/5BK1/8 b - - 0 1')
        self.assertTrue(board.is_valid());self.assertIsNone(legal_recovery_plan(board,observed))

    def test_recovery_counts_and_phone_state_survive_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'stats.json';ledger=RoundLedger(path)
            ledger.begin('백');ledger.recovered();ledger.recovered(True)
            loaded=RoundLedger(path)
            self.assertEqual((loaded.data['recoveries'],loaded.data['recovery_restarts']),(2,1))
            text=status_text({'heartbeat':time.time(),'stats':loaded.snapshot(),'recovery':'누락 수 반영 확인','error_active':True})
            self.assertIn('자동 복구 중',text);self.assertIn('복구 2회',text)


if __name__=='__main__':unittest.main()
