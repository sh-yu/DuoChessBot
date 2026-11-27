import itertools
import queue
import unittest
from unittest.mock import Mock,patch

import chess
from PIL import Image

from chess_sync import App
from round_automation import OscarGameUI
from en_croissant_setup import SetupError
from test_chess_sync import app_for_test,variable


def item(name,kind='Text'):
    result=Mock();result.window_text.return_value=name
    result.is_visible.return_value=True;result.is_enabled.return_value=True
    result.element_info.control_type=kind
    return result


def ui_for_offer(texts,labels,modal=False):
    controls=[item(name,'Button') for name in labels]
    text_controls=[item(name) for name in texts]
    def content(kind):
        return text_controls if kind=='Text' else controls if kind=='Button' else []
    dialog=item('','Window');dialog.descendants.side_effect=lambda control_type:content(control_type)
    doc=item('듀오링고 - 세계에서 가장 인기 있는 학습 방법','Document')
    doc.descendants.side_effect=lambda control_type:([dialog] if modal else []) if control_type=='Window' else content(control_type)
    ui=OscarGameUI.__new__(OscarGameUI);ui.window=Mock()
    ui.window.descendants.side_effect=lambda control_type:[doc] if control_type=='Document' else []
    ui.cancelled=lambda:False;ui.report=Mock()
    return ui,controls


class SuperOfferTests(unittest.TestCase):
    def test_current_homepage_promotion_is_not_a_popup(self):
        ui,buttons=ui_for_offer(['슈퍼 무료 체험하기','슈퍼 듀오링고로 모두를 위한 교육을 지원하고 광고 없이 학습하세요.'],
                               ['한 달 무료로 시작하기','오스카와 대결하기 +30 XP'])
        self.assertFalse(ui.dismiss_super_offer())
        for button in buttons:button.click_input.assert_not_called()

    def test_full_page_offer_uses_not_now_and_never_trial_cta(self):
        ui,buttons=ui_for_offer(['슈퍼 듀오링고 무료 체험'],['무료 체험 시작','나중에'])
        self.assertTrue(ui.dismiss_super_offer())
        buttons[0].click_input.assert_not_called();buttons[1].click_input.assert_called_once()

    def test_actual_trial_reminder_with_inaccessible_super_logo_is_declined(self):
        ui,buttons=ui_for_offer(['무료 체험 종료 알림','을 언제 보내드릴까요?','2일 전','3일 전',
                                 '위약금이나 수수료 없이 쉽게 취소할 수 있습니다'],
                                ['계속하기','닫기','아니요, 괜찮아요'])
        self.assertTrue(ui.dismiss_super_offer())
        buttons[2].click_input.assert_called_once()
        buttons[0].click_input.assert_not_called();buttons[1].click_input.assert_not_called()

    def test_reminder_does_not_select_trial_start_or_reminder_date(self):
        ui,buttons=ui_for_offer(['무료 체험 종료 알림을 언제 보내드릴까요?','2일 전','3일 전'],
                               ['한 달 무료로 시작하기','2일 전','3일 전','아니요, 괜찮아요'])
        ui.dismiss_super_offer()
        buttons[3].click_input.assert_called_once()
        for button in buttons[:3]:button.click_input.assert_not_called()

    def test_english_trial_reminder_is_declined_without_brand_text(self):
        ui,buttons=ui_for_offer(['When should we remind you before your free trial ends?'],['No thanks'])
        self.assertTrue(ui.dismiss_super_offer());buttons[0].click_input.assert_called_once()

    def test_generic_notification_settings_do_not_qualify_as_trial_reminder(self):
        ui,buttons=ui_for_offer(['학습 알림을 언제 보내드릴까요?','2일 전'],['닫기','아니요, 괜찮아요'])
        self.assertFalse(ui.dismiss_super_offer())
        for button in buttons:button.click_input.assert_not_called()

    def test_changed_offer_stage_has_its_own_bounded_click_count(self):
        ui,buttons=ui_for_offer(['슈퍼 무료 체험'],['나중에'])
        first=ui.find_super_offer();second=dict(first,signature=('무료 체험 종료 알림을 언제 보내드릴까요?',))
        ui.find_super_offer=Mock(side_effect=[first,first,second,second,second])
        with patch('round_automation.time.monotonic',side_effect=[100,101,102,103,104]):
            for _ in range(4):self.assertTrue(ui.dismiss_super_offer())
            with self.assertRaises(SetupError):ui.dismiss_super_offer()
        self.assertEqual(buttons[0].click_input.call_count,4)

    def test_modal_close_is_scoped_inside_page_not_browser_close(self):
        ui,buttons=ui_for_offer(['Super Duolingo free trial'],['Start free trial','Close'],modal=True)
        browser_close=item('닫기','Button')
        original=ui.window.descendants.side_effect
        ui.window.descendants.side_effect=lambda control_type:[browser_close] if control_type=='Button' else original(control_type)
        self.assertTrue(ui.dismiss_super_offer())
        buttons[1].click_input.assert_called_once();buttons[0].click_input.assert_not_called()
        browser_close.click_input.assert_not_called()

    def test_modal_without_named_decline_tries_escape_once_with_throttle(self):
        ui,buttons=ui_for_offer(['슈퍼 무료 체험하기'],['무료 체험 시작'],modal=True)
        with patch('round_automation.time.monotonic',side_effect=[100,100.2]):
            self.assertTrue(ui.dismiss_super_offer());self.assertTrue(ui.dismiss_super_offer())
        ui.window.type_keys.assert_called_once_with('{ESC}')
        buttons[0].click_input.assert_not_called()

    def test_unknown_modal_and_browser_controls_are_left_alone(self):
        ui,buttons=ui_for_offer(['레슨 설정'],['닫기'],modal=True)
        self.assertFalse(ui.dismiss_super_offer())
        buttons[0].click_input.assert_not_called();ui.window.type_keys.assert_not_called()

    def test_trial_only_page_stops_instead_of_starting_subscription(self):
        ui,buttons=ui_for_offer(['Super Duolingo free trial'],['Start'])
        with self.assertRaises(SetupError):ui.dismiss_super_offer()
        buttons[0].click_input.assert_not_called();ui.window.type_keys.assert_not_called()

    def test_decline_is_preferred_to_secondary_close(self):
        ui,buttons=ui_for_offer(['슈퍼 무료 체험'],['닫기','나중에','무료 체험 시작'],modal=True)
        ui.dismiss_super_offer()
        buttons[1].click_input.assert_called_once()
        buttons[0].click_input.assert_not_called();buttons[2].click_input.assert_not_called()

    def test_unchanged_offer_does_not_get_repeated_clicks_forever(self):
        ui,buttons=ui_for_offer(['슈퍼 무료 체험'],['나중에'])
        with patch('round_automation.time.monotonic',side_effect=[100,101,102]):
            ui.dismiss_super_offer();ui.dismiss_super_offer()
            with self.assertRaises(SetupError):ui.dismiss_super_offer()
        self.assertEqual(buttons[0].click_input.call_count,2)

    def test_cancellation_prevents_offer_input(self):
        ui,buttons=ui_for_offer(['슈퍼 무료 체험'],['나중에'])
        ui.cancelled=lambda:True
        with self.assertRaises(SetupError):ui.dismiss_super_offer()
        buttons[0].click_input.assert_not_called()

    def test_start_oscar_dismisses_offer_before_choosing_opponent(self):
        ui=OscarGameUI.__new__(OscarGameUI);ui.cancelled=lambda:False
        ui.dismiss_super_offer=Mock(side_effect=[True,False,False])
        oscar=item('오스카와 대결하기 +30 XP','Button')
        ui.buttons=Mock(side_effect=[[oscar],[]])
        with patch('round_automation.time.monotonic',side_effect=itertools.count(0,1.3)),patch('round_automation.time.sleep'):
            ui.start_oscar()
        oscar.click_input.assert_called_once()
        self.assertEqual(ui.dismiss_super_offer.call_count,3)

    def test_resume_keeps_board_baselines_and_pending_source(self):
        app=app_for_test();app.setup_id=4;app.setup_events=queue.Queue()
        app.setup_events.put((4,'offer_closed',None));app.offer_resume=(True,False,False,False)
        original=[Image.new('RGB',(512,512),'green')]*2
        app.baselines=original;app.latest_images=[Image.new('RGB',(512,512),'purple')]*2
        source=original[1];app.pending=(0,chess.Move.from_uci('e2e4'),10,source)
        app.pending_retried=True
        with patch('chess_sync.time.monotonic',return_value=100):App.poll_setup_events(app)
        self.assertIs(app.baselines,original);self.assertIs(app.pending[3],source)
        self.assertEqual(app.pending[2],100);self.assertFalse(app.pending_retried)
        self.assertTrue(app.running);self.assertFalse(app.setup_busy)

    def test_setup_color_detection_resumes_after_offer(self):
        app=app_for_test();app.setup_id=4;app.setup_events=queue.Queue()
        app.setup_events.put((4,'offer_closed',None));app.offer_resume=(False,True,False,True)
        App.poll_setup_events(app)
        self.assertFalse(app.running);self.assertTrue(app.setup_detecting);self.assertTrue(app.setup_busy)

    def test_stale_offer_result_cannot_restart_after_f8(self):
        app=app_for_test();app.setup_id=5;app.setup_events=queue.Queue();app.running=False
        app.setup_events.put((4,'offer_closed',None))
        App.poll_setup_events(app)
        self.assertFalse(app.running);app.transmit.assert_not_called()

    def test_dry_run_does_not_launch_offer_automation(self):
        app=app_for_test();app.dry=variable(True)
        with patch('chess_sync.OscarGameUI') as ui:
            App.launch_offer_dismiss(app)
        ui.assert_not_called();app.pause.assert_called_once()


if __name__=='__main__':unittest.main()
