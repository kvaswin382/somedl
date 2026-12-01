from unittest.mock import Mock
from test_desk import Fixture
import test_desk
from server import APIError

class CleanupTests(Fixture):
    def item(self,key='complete',**changes):
        return dict({'hashString':key,'downloadDir':str(self.desk.root),'status':0,
            'percentDone':1,'metadataPercentComplete':1,'totalSize':100,
            'haveValid':100,'leftUntilDone':0,'error':0},**changes)

    def test_only_fully_downloaded_stopped_owned_torrents_are_removed(self):
        rows=[self.item(),self.item('second')]
        rows += [self.item(str(status),status=status) for status in range(1,7)]
        rows += [self.item('incomplete',percentDone=.9),self.item('selected-only',haveValid=50),
            self.item('metadata',metadataPercentComplete=0),self.item('empty',totalSize=0),
            self.item('error',error=3),self.item('remaining',leftUntilDone=1),
            self.item('outside',downloadDir=str(self.base/'outside')),self.item('held')]
        self.desk.set_setting('blocked_torrents',['held'])
        self.desk.torrents=rows.copy()
        self.desk.rpc.call=Mock(side_effect=[{'torrents':rows},{}])
        self.assertEqual(self.desk.remove_completed_torrents({'confirm':True})['removed'],2)
        self.desk.rpc.call.assert_called_with('torrent-remove',{'ids':['complete','second'],'delete-local-data':False})
        self.assertEqual(len(self.desk.torrents),len(rows)-2)
        self.assertEqual(self.desk.get_setting('blocked_torrents'),['held'])

    def test_empty_result_never_sends_empty_ids_to_transmission(self):
        self.desk.torrents=[self.item()] # stale UI must not authorize removal
        self.desk.rpc.call=Mock(return_value={'torrents':[self.item(status=6)]})
        self.assertEqual(self.desk.remove_completed_torrents({'confirm':True})['removed'],0)
        self.assertEqual(self.desk.rpc.call.call_count,1)

    def test_requires_confirmation_and_propagates_rpc_failure(self):
        self.desk.rpc.call=Mock()
        with self.assertRaises(APIError):self.desk.remove_completed_torrents({})
        self.desk.rpc.call.assert_not_called()
        self.desk.rpc.call.side_effect=RuntimeError('Transmission unavailable')
        with self.assertRaisesRegex(RuntimeError,'unavailable'):
            self.desk.remove_completed_torrents({'confirm':True})

class CleanupHTTPTests(Fixture):
    def setUp(self):
        super().setUp()
        self.server=test_desk.Server(('127.0.0.1',0),test_desk.Handler)
        self.server.desk=self.desk
        self.thread=test_desk.threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.cookie=self.csrf=''

    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join()
        super().tearDown()
    request=test_desk.HTTPTests.request
    login=test_desk.HTTPTests.login

    def test_authenticated_confirmed_endpoint(self):
        self.assertEqual(self.request('/api/torrents/remove-completed',{'confirm':True})[0],401)
        self.login()
        self.desk.rpc.call=Mock(return_value={'torrents':[]})
        self.assertEqual(self.request('/api/torrents/remove-completed',{})[0],400)
        self.desk.rpc.call.assert_not_called()
        status,body,_=self.request('/api/torrents/remove-completed',{'confirm':True})
        self.assertEqual(status,200)
        self.assertEqual(body['removed'],0)
