"""AIS KS transport contracts; no corporate credentials or network."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from ai36_pdf.aisks import AISClient, AISError


class Response(io.BytesIO):
    def __init__(self, body, content_type="application/json", status=200):
        super().__init__(body)
        self.headers = {"Content-Type": content_type}
        self.status = status
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.close()


class Opener:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []
    def open(self, request, timeout):
        self.calls.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class HTTPTests(unittest.TestCase):
    def test_login_uses_observed_contract_and_checks_user(self):
        opener = Opener(Response(b'{"refresh":"secret"}'), Response(b'{"id":1}'))
        client = AISClient(opener=opener, fingerprint="test-device")
        client.login("test-login", "test-password")
        payload = json.loads(opener.calls[0].data)
        self.assertEqual(payload, {"login":"test-login", "password":"test-password", "fingerprint":"test-device"})
        self.assertEqual(opener.calls[0].full_url, "https://aisks.netcom.corp/api/account/login")
        self.assertEqual(opener.calls[1].full_url, "https://aisks.netcom.corp/api/account/user")

    def test_login_html_is_not_success(self):
        client = AISClient(opener=Opener(Response(b'<html>login</html>', 'text/html')))
        with self.assertRaises(AISError):
            client.login("a", "b")

    def test_download_requires_login(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(AISError):
                AISClient(opener=Opener()).download_main("1", Path(directory)/"source.pdf")

    def test_download_validates_real_pdf_and_never_overwrites(self):
        import pymupdf
        doc = pymupdf.open()
        doc.new_page()
        pdf = doc.tobytes()
        doc.close()
        opener = Opener(Response(b'{}'), Response(b'{"id":1}'), Response(pdf, 'application/pdf'))
        client = AISClient(opener=opener)
        client.login("a", "b")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"source.pdf"
            digest = client.download_main("6520907", path)
            self.assertEqual(len(digest), 64)
            self.assertIn('id=6520907&type=main', opener.calls[-1].full_url)
            with self.assertRaises(AISError):
                client.download_main("6520907", path)
            self.assertEqual(path.read_bytes(), pdf)

    def test_html_and_broken_pdf_are_rejected_without_final_file(self):
        for body, kind in [(b'<html>login</html>', 'text/html'), (b'%PDF-fake', 'application/pdf')]:
            with self.subTest(kind=kind, body=body), tempfile.TemporaryDirectory() as directory:
                client = AISClient(opener=Opener(Response(b'{}'), Response(b'{"id":1}'), Response(body,kind)))
                client.login("a","b")
                path = Path(directory)/"source.pdf"
                with self.assertRaises(AISError):
                    client.download_main("1", path)
                self.assertFalse(path.exists())

    def test_size_limit(self):
        client = AISClient(opener=Opener(Response(b'{}'), Response(b'{"id":1}'), Response(b'%PDF-'+b'x'*20, 'application/pdf')), max_bytes=10)
        client.login("a","b")
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(AISError):
                client.download_main("1",Path(directory)/"source.pdf")

    def test_errors_do_not_leak_server_body_or_credentials(self):
        error = HTTPError('https://aisks.netcom.corp/',401,'SECRET',{},io.BytesIO(b'SECRET'))
        with self.assertRaises(AISError) as raised:
            AISClient(opener=Opener(error)).login('SECRET','SECRET')
        self.assertNotIn('SECRET', str(raised.exception))
        self.assertIn('401', str(raised.exception))

    def test_https_origin_only(self):
        for url in ['http://aisks.netcom.corp', 'https://user:pass@aisks.netcom.corp', 'https://aisks.netcom.corp/path', 'https://aisks.netcom.corp/?token=secret']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                AISClient(base_url=url)

    def test_tls_is_verified_by_default_and_opt_out_is_explicit(self):
        with patch('ai36_pdf.aisks.ssl.create_default_context', wraps=__import__('ssl').create_default_context) as verified:
            AISClient()
            self.assertTrue(verified.called)
        with patch('ai36_pdf.aisks.ssl._create_unverified_context', wraps=__import__('ssl')._create_unverified_context) as insecure:
            AISClient(insecure=True)
            self.assertTrue(insecure.called)

    def test_cross_origin_redirect_is_blocked(self):
        from ai36_pdf.aisks import SameOriginRedirect
        handler = SameOriginRedirect('https://aisks.netcom.corp')
        from urllib.request import Request
        request = Request('https://aisks.netcom.corp/api/document/file')
        for target in ['https://outside.example/file', 'http://aisks.netcom.corp/file']:
            with self.assertRaises(AISError):
                handler.redirect_request(request,None,302,'',{},target)


if __name__ == '__main__':
    unittest.main()
