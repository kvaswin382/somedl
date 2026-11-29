"""Exercise the real bounded server, including idle keep-alive slot exhaustion."""
import http.client
import socket
import threading
import time
import unittest
from server import Handler,Server


class AvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.server=Server(('127.0.0.1',0),Handler);self.server.desk=object()
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.clients=[]
    def tearDown(self):
        for client in self.clients:client.close()
        self.server.shutdown();self.server.server_close();self.thread.join(2)
    def connect(self):
        client=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=2)
        self.clients.append(client);return client
    def test_completed_requests_do_not_retain_all_slots(self):
        # Previously the 17th request failed, although the first 16 had finished.
        for _ in range(40):
            client=self.connect();client.request('GET','/',headers={'Connection':'keep-alive'})
            response=client.getresponse();self.assertEqual(response.status,200)
            self.assertEqual(response.getheader('Connection'),'close');response.read()
    def test_capacity_returns_retryable_status_and_recovers(self):
        for _ in range(16):self.assertTrue(self.server.slots.acquire(blocking=False))
        try:
            client=self.connect();client.request('GET','/');response=client.getresponse()
            self.assertEqual(response.status,503);self.assertEqual(response.getheader('Retry-After'),'2');response.read()
        finally:
            for _ in range(16):self.server.slots.release()
        client=self.connect();client.request('HEAD','/');response=client.getresponse();self.assertEqual(response.status,200);response.read()
    def test_disconnect_before_request_does_not_leak_slot(self):
        for _ in range(20):
            with socket.create_connection(('127.0.0.1',self.server.server_port),timeout=2):pass
        deadline=time.monotonic()+2
        while time.monotonic()<deadline:
            with self.server.slots._cond:
                if self.server.slots._value==16:break
            time.sleep(.01)
        client=self.connect();client.request('GET','/');response=client.getresponse();self.assertEqual(response.status,200);response.read()
