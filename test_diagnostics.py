"""Replay user-reported screenshots without sending any real input."""
import json
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

import chess
from PIL import Image

from chess_sync import changed, castle_squares, App
from test_chess_sync import app_for_test, variable


FIXTURES=Path(__file__).with_name('test_fixtures')/'diagnostics'
CASES={
    '20261022-203006': (0,None),  # A lesson popup covers most of the board.
    '20261022-203247': (0,'e7e6'),  # f6 is only an old move highlight.
    '20261022-203625': (1,'d1b1'),  # Reversed-board king and rook castle.
    '20261022-203711': (0,'h8g8'),  # c5 is only a highlight.
    '20261022-203821': (0,'f8h6'),  # a3 is only a highlight.
    '20261022-203945': (0,'a3c5'),  # f4 is only a highlight.
}


class DiagnosticReplayTests(unittest.TestCase):
    def test_each_recorded_failure_and_rotated_board(self):
        for name,(target,reply_uci) in CASES.items():
            for rotate in [False,True]:
                with self.subTest(case=name,rotated=rotate):
                    folder=FIXTURES/name
                    details=json.loads((folder/'details.json').read_text(encoding='utf-8'))
                    before=[];after=[]
                    for label in ['game','analysis']:
                        before.append(Image.open(folder/(label+'-before.png')).convert('RGB'))
                        after.append(Image.open(folder/(label+'-after.png')).convert('RGB'))
                    original=chess.Move.from_uci(details['move'])
                    expected=set(map(chess.parse_square,details['expected']))
                    reply=chess.Move.from_uci(reply_uci) if reply_uci else None
                    if rotate:
                        before=[im.transpose(Image.Transpose.ROTATE_180) for im in before]
                        after=[im.transpose(Image.Transpose.ROTATE_180) for im in after]
                        original=chess.Move(63-original.from_square,63-original.to_square)
                        expected={63-square for square in expected}
                        if reply:
                            reply=chess.Move(63-reply.from_square,63-reply.to_square)
                    deltas=[changed(before[i],after[i],14,False) for i in range(2)]
                    app=app_for_test()
                    app.validate_fen=variable(False)
                    app.baselines=before
                    app.pending=(target,original,time.monotonic(),after[1-target])
                    app.pending_squares=expected
                    app.stable_changes=Mock(side_effect=deltas)
                    app.save_diagnostic=Mock()
                    app.transient_since=0  # This replay represents a persistent popup.
                    App.process(app,after)
                    if reply:
                        reply_squares=castle_squares(reply) or {reply.from_square,reply.to_square}
                        app.transmit.assert_called_once_with(target,reply,after,expected_squares=reply_squares)
                        app.pause.assert_not_called()
                    else:
                        app.transmit.assert_not_called()
                        app.pause.assert_called_once()
                        app.save_diagnostic.assert_called_once_with(after,'target_obscured')


if __name__=='__main__':
    unittest.main()
