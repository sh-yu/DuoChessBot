import json
import queue
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

from mobile_monitor import MobileController,RoundLedger,status_text,protect_secret,TelegramAPI
from chess_sync import App
from test_chess_sync import app_for_test,variable


class MobileTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name);self.now=10000
        self.api=Mock();self.controller=MobileController(self.path/'config.json',clock=lambda:self.now)
        self.controller.api=self.api
        self.controller.config.update(enabled=True,chat_id=11,owner_id=11)
        self.controller.state={'heartbeat':self.now,'stats':{},'status':'테스트'}

    def message(self,text,who=11,private=True,age=0):
        return {'message':{'date':self.now-age,'text':text,'chat':{'id':who,'type':'private' if private else 'group'},'from':{'id':who}}}

    def button(self,action,who=11,nonce=None):
        return {'callback_query':{'id':'callback','from':{'id':who},'data':(nonce or self.controller.nonce)+':'+action,
                                 'message':{'chat':{'id':who,'type':'private'}}}}

    def test_rounds_persist_resume_does_not_increment_and_end_is_idempotent(self):
        ledger=RoundLedger(self.path/'stats.json')
        ledger.begin('흑');ledger.confirm('e2e4');ledger.begin('흑')
        ledger=RoundLedger(self.path/'stats.json')
        self.assertEqual(ledger.data['started'],1);self.assertEqual(ledger.data['current']['plies'],1)
        self.assertTrue(ledger.finish('체크메이트'));self.assertFalse(ledger.finish('중복 종료'))
        self.assertEqual(ledger.data['completed'],1);self.assertIsNone(ledger.data['current'])

    def test_restart_counts_interrupted_separately_from_completed(self):
        ledger=RoundLedger(self.path/'stats.json');ledger.begin('백');ledger.begin('흑',replace=True)
        self.assertEqual((ledger.data['started'],ledger.data['completed'],ledger.data['interrupted']),(2,0,1))
        self.assertEqual(ledger.data['current']['number'],2)

    def test_storage_errors_are_visible(self):
        ledger=RoundLedger(self.path/'missing'/'stats.json');ledger.begin('백')
        self.assertIn('저장 실패',ledger.storage_error)

    def test_unregistered_account_and_groups_cannot_control(self):
        for update in [self.message('/pause',22),self.message('/pause',11,False),self.button('pause',22)]:
            self.controller.handle_update(update)
        self.assertTrue(self.controller.commands.empty());self.api.call.assert_not_called()

    def test_pair_requires_local_unexpired_code_and_matching_private_identity(self):
        self.controller.config.update(owner_id=None,chat_id=None)
        with patch.object(self.controller,'save'):
            code=self.controller.begin_pairing()
            self.controller.handle_update(self.message('/pair WRONG',22))
            self.assertIsNone(self.controller.config['owner_id'])
            self.controller.handle_update(self.message('/pair '+code,22,False))
            self.assertIsNone(self.controller.config['owner_id'])
            self.now+=301;self.controller.handle_update(self.message('/pair '+code,22))
            self.assertIsNone(self.controller.config['owner_id'])
            code=self.controller.begin_pairing();self.controller.handle_update(self.message('/pair '+code,22))
            self.assertEqual(self.controller.config['owner_id'],22);self.assertIsNone(self.controller.pair_code)

    def test_old_text_and_previous_process_buttons_do_not_execute(self):
        self.controller.handle_update(self.message('/pause',age=121))
        self.controller.handle_update(self.button('pause',nonce='old-process'))
        self.assertTrue(self.controller.commands.empty())

    def test_pause_is_queued_and_callbacks_acknowledged(self):
        self.controller.handle_update(self.button('pause'))
        self.assertEqual(self.controller.commands.get_nowait(),('pause',self.now))
        self.api.call.assert_any_call('answerCallbackQuery',callback_query_id='callback')

    def test_new_round_requires_one_time_expiring_confirmation(self):
        self.controller.handle_update(self.button('oscar'))
        self.assertTrue(self.controller.commands.empty())
        code=self.controller.confirmation[0]
        self.controller.handle_update(self.button('confirm_'+code))
        self.assertEqual(self.controller.commands.get_nowait()[0],'oscar')
        self.controller.handle_update(self.button('confirm_'+code))
        self.assertTrue(self.controller.commands.empty())
        self.controller.handle_update(self.button('connect'));code=self.controller.confirmation[0]
        self.now+=61;self.controller.handle_update(self.button('confirm_'+code))
        self.assertTrue(self.controller.commands.empty())

    def test_unsupported_actions_are_ignored(self):
        self.controller.handle_update(self.button('shell:delete'))
        self.assertTrue(self.controller.commands.empty())

    def test_summary_every_ten_minutes_with_no_catchup_burst(self):
        self.now+=599;self.controller.state['heartbeat']=self.now
        self.controller.send_once();self.api.call.assert_not_called()
        self.now+=1;self.controller.state['heartbeat']=self.now;self.controller.send_once()
        messages=[call for call in self.api.call.call_args_list if call.args[0]=='sendMessage']
        self.assertEqual(len(messages),1);self.assertIn('10분 진행 요약',messages[0].kwargs['text'])
        self.api.reset_mock();self.controller.send_once();self.api.call.assert_not_called()

    def test_failed_send_is_retried_without_exposing_token(self):
        self.controller.notify('오류 즉시 알림');self.api.call.side_effect=RuntimeError('네트워크 연결 실패')
        with self.assertRaises(RuntimeError):self.controller.send_once()
        self.assertEqual(self.controller.outgoing.qsize(),1)
        self.api.call.side_effect=None;self.controller.send_once()
        self.assertTrue(self.controller.outgoing.empty())

    def test_watchdog_alert_once_while_tk_thread_stalls(self):
        self.now+=21;self.controller.send_once();self.controller.send_once()
        notices=[call for call in self.api.call.call_args_list if call.args[0]=='sendMessage']
        self.assertEqual(len(notices),1);self.assertIn('응답이 20초',notices[0].kwargs['text'])

    def test_health_distinguishes_unknown_progress_pause_and_error(self):
        state={'heartbeat':self.now,'running':True,'stats':{'current':{'number':1,'color':'흑','plies':3,'started_at':self.now-100}}}
        self.assertIn('정상 진행 여부 확인 필요',status_text(state,self.now))
        state['running']=False;self.assertIn('일시정지',status_text(state,self.now))
        state['error_active']=True;self.assertIn('오류로 정지',status_text(state,self.now))
        self.assertIn('응답 지연',status_text(state,self.now+21))

    def test_dpapi_roundtrip_and_settings_do_not_store_plaintext_token(self):
        secret='12345:'+'A'*32
        protected=protect_secret(secret)
        self.assertNotIn(secret,protected);self.assertEqual(protect_secret(protected,True),secret)
        self.controller.token=secret;self.controller.save()
        saved=self.controller.path.read_text(encoding='utf-8');self.assertNotIn(secret,saved)
        restored=MobileController(self.controller.path)
        self.assertEqual(restored.token,secret);self.assertEqual(restored.config['owner_id'],11)

    def test_malformed_local_config_does_not_crash_app(self):
        self.controller.path.write_text('[]',encoding='utf-8')
        restored=MobileController(self.controller.path)
        self.assertFalse(restored.config['enabled']);self.assertIn('복원 실패',restored.connection)

    def test_http_errors_are_redacted(self):
        import urllib.error
        secret='12345:'+'A'*32;api=TelegramAPI(secret)
        with patch('mobile_monitor.urllib.request.urlopen',side_effect=urllib.error.HTTPError('https://api.telegram.org/bot'+secret,401,'Unauthorized',{},None)):
            with self.assertRaises(RuntimeError) as error:api.call('getUpdates')
        self.assertNotIn(secret,str(error.exception));self.assertIn('401',str(error.exception))

    def test_integration_counts_confirmed_moves_and_error_incidents_once(self):
        app=app_for_test();app.mobile=self.controller;app.mobile_ledger=RoundLedger(self.path/'stats.json')
        app.mobile_error_active=False;app.mobile_new_round=False
        app.running=True;app.setup_busy=False;app.setup_waiting=False;app.setup_detecting=False
        app.auto_rematch=variable(True);app.status.get.return_value='진행 중'
        app.mobile_begin();App.record_shadow(app,__import__('chess').Move.from_uci('e2e4'))
        app.mobile_error('승격 인식 실패');app.mobile_error('동일 오류 캡처')
        self.assertEqual(app.mobile_ledger.data['current']['plies'],1)
        self.assertEqual(app.mobile_ledger.data['errors'],1);self.assertEqual(self.controller.outgoing.qsize(),1)
        app.mobile_begin();app.mobile_error('다음 오류')
        self.assertEqual(app.mobile_ledger.data['errors'],2);self.assertEqual(self.controller.outgoing.qsize(),2)

    def test_tk_dispatch_pause_cancels_delayed_start_and_stale_commands_expire(self):
        app=app_for_test();app.mobile=self.controller;app.mobile_publish_at=float('inf');app.root=Mock()
        app.start_after='scheduled';app.mobile_snapshot=Mock(return_value={})
        self.controller.commands.put(('pause',time.time()-30));self.controller.commands.put(('pause',time.time()))
        app.poll_mobile();app.pause.assert_called_once();app.root.after_cancel.assert_called_once_with('scheduled')
        self.assertIsNone(app.start_after)

    def test_disabled_connection_discards_queued_controls(self):
        app=app_for_test();app.mobile=self.controller;app.mobile_publish_at=float('inf')
        self.controller.config['enabled']=False;self.controller.commands.put(('pause',time.time()))
        app.poll_mobile();app.pause.assert_not_called()

    def test_stop_during_poll_does_not_dispatch_commands(self):
        update={'update_id':7,**self.message('/pause')}
        def receive(*args,**kwargs):
            self.controller.stop_event.set();return [update]
        self.api.call.side_effect=receive
        self.controller.stop_event.clear()
        # A stop during getUpdates must not dispatch an action during shutdown.
        self.controller.poll_loop();self.assertTrue(self.controller.commands.empty())

    def test_poll_durable_offset_is_advanced_before_dispatch(self):
        update={'update_id':7,**self.message('/pause')}
        self.api.call.return_value=[update]
        def dispatch(value):
            persisted=json.loads(self.controller.path.read_text(encoding='utf-8'))
            self.assertEqual(persisted['offset'],8)
            self.controller.stop_event.set()
        with patch.object(self.controller,'handle_update',side_effect=dispatch) as handle:
            self.controller.poll_loop();handle.assert_called_once_with(update)


if __name__=='__main__':unittest.main()
