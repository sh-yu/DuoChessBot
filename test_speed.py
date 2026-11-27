import unittest
from unittest.mock import Mock,patch

import chess
from PIL import Image,ImageDraw

from chess_sync import App,DEFAULT_SETTLE,changed
from test_chess_sync import app_for_test,variable


class SpeedTests(unittest.TestCase):
    def test_capture_both_regions_once_with_negative_coordinates(self):
        app=app_for_test();app.regions=[[-200,30,100],[50,-20,60]]
        frame=Image.new('RGB',(310,150),'black');draw=ImageDraw.Draw(frame)
        draw.rectangle((0,50,99,149),fill='red')
        draw.rectangle((250,0,309,59),fill='blue')
        with patch('chess_sync.ImageGrab.grab',return_value=frame) as capture:
            images=App.grab_pair(app)
        capture.assert_called_once_with(bbox=(-200,-20,110,130),all_screens=True)
        self.assertEqual(images[0].getpixel((256,256)),(255,0,0))
        self.assertEqual(images[1].getpixel((256,256)),(0,0,255))
        self.assertEqual([image.size for image in images],[(512,512)]*2)

    def test_fast_detection_still_waits_for_an_animation_to_settle(self):
        app=app_for_test();app.delay=variable(DEFAULT_SETTLE)
        before=Image.new('RGB',(512,512),'#888888')
        ImageDraw.Draw(before).ellipse((272,400,300,435),fill='white')
        after=Image.new('RGB',(512,512),'#888888')
        ImageDraw.Draw(after).ellipse((272,272,300,307),fill='white')
        animation=after.copy();ImageDraw.Draw(animation).ellipse((275,275,306,310),fill='black')
        app.baselines=[before,before]
        for now,frame in [(10,animation),(10.08,after),(10.16,after)]:
            with patch('chess_sync.time.monotonic',return_value=now):
                self.assertIsNone(App.stable_changes(app,0,frame))
        with patch('chess_sync.time.monotonic',return_value=10.25):
            self.assertEqual(App.stable_changes(app,0,after),changed(before,after,14,False))

    def test_clicks_keep_a_press_release_and_retain_emergency_stop(self):
        app=app_for_test();app.square_point=Mock(return_value=(20,30))
        with patch('chess_sync.pyautogui') as mouse,patch('chess_sync.time.sleep') as sleep:
            App.click_square(app,0,chess.E2)
        mouse.moveTo.assert_called_once_with(20,30,duration=0)
        mouse.mouseDown.assert_called_once();mouse.mouseUp.assert_called_once()
        sleep.assert_called_once_with(.035)
        app.baselines=[Image.new('RGB',(512,512))]*2
        app.focus_target=Mock();app.click_square=Mock();app.input_mode=variable('클릭')
        with patch('chess_sync.ctypes.windll.user32.GetAsyncKeyState',return_value=0x8000),patch('chess_sync.time.sleep'):
            with self.assertRaisesRegex(RuntimeError,'F8'):
                App.transmit(app,0,chess.Move.from_uci('e2e4'),app.baselines)
        self.assertEqual(app.click_square.call_count,1)


if __name__=='__main__':unittest.main()
