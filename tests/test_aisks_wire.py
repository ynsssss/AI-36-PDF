"""Offline HTTPS server: exercise actual urllib TLS and cookie session plumbing."""
import json
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from ai36_pdf.aisks import AISClient, AISError


@unittest.skipUnless(shutil.which('openssl'), 'openssl is needed for the local HTTPS fixture')
class WireTests(unittest.TestCase):
    def test_real_cookie_session_verified_ca_and_explicit_insecure_mode(self):
        import pymupdf
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root/'openssl.cnf'
            config.write_text('[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n[dn]\nCN=localhost\n[ext]\nsubjectAltName=DNS:localhost\nbasicConstraints=critical,CA:TRUE\nkeyUsage=critical,digitalSignature,keyEncipherment,keyCertSign\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n')
            certificate, key = root/'cert.pem', root/'key.pem'
            subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                            '-config',str(config),'-keyout',str(key),'-out',str(certificate)],
                           check=True, capture_output=True)
            with pymupdf.open() as document:
                document.new_page()
                pdf = document.tobytes()
            calls = []
            class Handler(BaseHTTPRequestHandler):
                def log_message(self, *args):
                    pass
                def respond(self, status, body, kind='application/json', cookie=False):
                    self.send_response(status)
                    self.send_header('Content-Type',kind)
                    self.send_header('Content-Length',str(len(body)))
                    if cookie:
                        self.send_header('Set-Cookie','ais_session=offline-only; Path=/; Secure; HttpOnly')
                    self.end_headers()
                    self.wfile.write(body)
                def do_POST(self):
                    payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                    if self.path != '/api/account/login' or set(payload) != {'login','password','fingerprint'}:
                        self.respond(400,b'{}')
                        return
                    calls.append('login')
                    self.respond(200,b'{"refresh":"offline-only"}',cookie=True)
                def do_GET(self):
                    if self.headers.get('Cookie') != 'ais_session=offline-only':
                        self.respond(401,b'{}')
                        return
                    parsed=urlsplit(self.path)
                    if parsed.path == '/api/account/user':
                        calls.append('verified-user')
                        self.respond(200,b'{"id":1}')
                    elif parsed.path == '/api/document/file' and parse_qs(parsed.query)=={'id':['20'],'type':['main']}:
                        calls.append('pdf')
                        self.respond(200,pdf,'application/pdf')
                    else:
                        self.respond(404,b'{}')
            server=ThreadingHTTPServer(('localhost',0),Handler)
            context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(certificate,key)
            server.socket=context.wrap_socket(server.socket,server_side=True)
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                base=f'https://localhost:{server.server_port}'
                for mode, kwargs in [('verified',{'ca_file':str(certificate)}), ('insecure',{'insecure':True})]:
                    with self.subTest(mode=mode):
                        client=AISClient(base_url=base,**kwargs)
                        client.login('offline-user','offline-password')
                        path=root/f'{mode}.pdf'
                        client.download_main('20',path)
                        self.assertEqual(path.read_bytes(),pdf)
                self.assertEqual(calls,['login','verified-user','pdf']*2)
                # Default TLS must NOT trust this test-only CA implicitly.
                with self.assertRaises(AISError):
                    AISClient(base_url=base).login('offline-user','offline-password')
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


if __name__=='__main__':
    unittest.main()
