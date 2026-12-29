#!/usr/bin/env python3
"""Local-only actual FF9/GnuTLS leaf certificate pin regression."""
import argparse
import hashlib
import http.server
import os
import ssl
import subprocess
import tempfile
import threading
from contextlib import ExitStack
from pathlib import Path

PIN = "vidall_peer_cert_sha256"


def cmd(*args):
    return subprocess.check_output(args, stderr=subprocess.DEVNULL)


def certs(root):
    key = root / "issuer.key"
    issuer = root / "issuer.pem"
    cmd("openssl", "req", "-new", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", str(key), "-out", str(issuer), "-days", "2", "-subj", "/CN=UGREEN",
        "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign,cRLSign",
        "-addext", "subjectAltName=DNS:UGREEN",
        "-addext", "extendedKeyUsage=serverAuth")
    ext = root / "leaf.ext"
    ext.write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:UGREEN\n")
    other_key = root / "different.key"
    csr = root / "different.csr"
    different = root / "different.pem"
    cmd("openssl", "req", "-new", "-newkey", "rsa:2048", "-nodes",
        "-keyout", str(other_key), "-out", str(csr), "-subj", "/CN=UGREEN")
    cmd("openssl", "x509", "-req", "-in", str(csr), "-CA", str(issuer),
        "-CAkey", str(key), "-set_serial", "100", "-out", str(different),
        "-days", "2", "-extfile", str(ext))
    # Renewal using the identical approved key but a new DER certificate.
    renewed_csr = root / "renewed.csr"
    renewed = root / "renewed.pem"
    cmd("openssl", "req", "-new", "-key", str(key), "-out", str(renewed_csr), "-subj", "/CN=UGREEN")
    cmd("openssl", "x509", "-req", "-in", str(renewed_csr), "-CA", str(issuer),
        "-CAkey", str(key), "-set_serial", "101", "-out", str(renewed),
        "-days", "2", "-extfile", str(ext))
    # Verify key and DER distinctions independently, not just server outcomes.
    assert cmd("openssl", "x509", "-in", str(issuer), "-pubkey", "-noout") == cmd("openssl", "x509", "-in", str(renewed), "-pubkey", "-noout")
    assert cmd("openssl", "x509", "-in", str(issuer), "-pubkey", "-noout") != cmd("openssl", "x509", "-in", str(different), "-pubkey", "-noout")
    return (issuer, key), (different, other_key), (renewed, key)


def fingerprint(pem):
    return hashlib.sha256(cmd("openssl", "x509", "-in", str(pem), "-outform", "DER")).hexdigest()


class Server:
    def __init__(self, tls=None, redirect=None):
        owner = self
        self.requests = []
        self.connections = 0
        self.redirect = redirect
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                owner.requests.append(self.path)
                if self.path == "/redirect" and owner.redirect:
                    self.send_response(302)
                    self.send_header("Location", owner.redirect)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"OK")
            def log_message(self, *_):
                pass
        ctx = None
        self.scheme = "http"
        if tls:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(*map(str, tls))
            self.scheme = "https"
        class LocalServer(http.server.ThreadingHTTPServer):
            def get_request(self):
                sock, addr = super().get_request()
                owner.connections += 1
                if ctx:
                    try:
                        sock = ctx.wrap_socket(sock, server_side=True)
                    except (OSError, ssl.SSLError):
                        sock.close()
                        raise
                return sock, addr
        self.http = LocalServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"{self.scheme}://127.0.0.1:{self.http.server_port}"

    def close(self):
        self.http.shutdown()
        self.thread.join(timeout=5)
        self.http.server_close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", type=Path, required=True)
    args = ap.parse_args()
    probe = args.probe.resolve()
    with tempfile.TemporaryDirectory() as d, ExitStack() as stack:
        root = Path(d)
        approved, alternative, renewed = certs(root)
        fp = fingerprint(approved[0])
        assert len(fp) == 64 and len({fp, fingerprint(alternative[0]), fingerprint(renewed[0])}) == 3
        def serve(cert=None, redirect=None):
            s = Server(cert, redirect)
            stack.callback(s.close)
            return s
        first = serve(approved)
        other = serve(alternative)
        same_key = serve(renewed)
        plain = serve()
        redirect_plain = serve(approved, plain.url + "/media")
        redirect_https = serve(approved, other.url + "/media")
        redirect_same = serve(approved)
        redirect_same.redirect = redirect_same.url + "/media"

        env = {k: v for k, v in os.environ.items() if k.lower() not in {"http_proxy", "https_proxy", "all_proxy", "no_proxy"}}
        def verify(label, server, accepted, pin=fp, ca=approved[0], hostname="UGREEN",
                   verify_flag="1", path="/media", url=None, expected_requests=None, external="-", expected_connections=None):
            counts = {s: len(s.requests) for s in (first,other,same_key,plain,redirect_plain,redirect_https,redirect_same)}
            connections = {s: s.connections for s in counts}
            res = subprocess.run([str(probe), url or server.url + path,
                                  str(ca) if ca else "-", verify_flag, hostname, pin, external],
                                 capture_output=True, text=True, env=env, timeout=8)
            expected = {s: 0 for s in counts}
            if expected_requests is None:
                expected[server] = int(accepted)
            else:
                expected.update(expected_requests)
            observed = {s: len(s.requests) - n for s,n in counts.items()}
            assert res.returncode == (0 if accepted else 1), (label, res.returncode, res.stdout, res.stderr)
            assert observed == expected, (label, "application requests", observed, expected)
            if expected_connections is not None:
                observed_connections = {s: s.connections - n for s,n in connections.items()}
                wanted_connections = {s: 0 for s in counts}
                wanted_connections.update(expected_connections)
                assert observed_connections == wanted_connections, (label, "TCP connections", observed_connections, wanted_connections)
            print("PASS", label, "accepted=", accepted, "requests=", sum(observed.values()), flush=True)

        verify("approved exact DER+CA+hostname", first, True)
        verify("same-CN trusted different leaf", other, False)
        verify("same key renewed different DER", same_key, False)
        verify("wrong fingerprint", first, False, pin="0"*64)
        verify("wrong hostname", first, False, hostname="not-UGREEN")
        verify("wrong CA", first, False, ca=alternative[0])
        verify("absent CA", first, False, ca=None)
        verify("verification disabled", first, False, verify_flag="0")
        for label, value in (("empty", ""), ("short", fp[:-1]), ("uppercase", fp.upper()), ("nonhex", "z"*64)):
            verify("malformed "+label, first, False, pin=value)
        verify("direct plaintext HTTP pin", plain, False)
        verify("HTTPS->HTTP redirect blocked", redirect_plain, False, path="/redirect", expected_requests={redirect_plain:1})
        verify("HTTPS cross-origin redirect blocked", redirect_https, False, path="/redirect", expected_requests={redirect_https:1})
        verify("same origin redirect blocked", redirect_same, False, path="/redirect", expected_requests={redirect_same:1})
        verify("external socket rejected", first, False, external="1")
        verify("direct TLS listener query rejected", first, False, url=f"tls://127.0.0.1:{first.http.server_port}?listen=1")
        verify("DTLS mode rejected", first, False, url=f"dtls://127.0.0.1:{first.http.server_port}")
        raw = f"tls://127.0.0.1:{first.http.server_port}"
        verify("query-only wrong pin before TCP", first, False, pin="-",
               url=raw + "?" + PIN + "=" + "0"*64, expected_connections={})
        verify("query-only exact pin before TCP", first, False, pin="-",
               url=raw + "?" + PIN + "=" + fp, expected_connections={})
        verify("query-only percent-encoded key before TCP", first, False, pin="-",
               url=raw + "?vidall%5Fpeer%5Fcert%5Fsha256=" + fp, expected_connections={})
        verify("query-only percent-encoded value before TCP", first, False, pin="-",
               url=raw + "?" + PIN + "=%30" + "0"*63, expected_connections={})
        verify("ordinary direct TLS query still works", first, True, pin="-",
               url=raw + "?tls_verify=1", expected_requests={}, expected_connections={first:1})
        # Ordinary existing verify semantics are untouched: no pin still accepts
        # trusted alternative leaves (and still rejects wrong host/default trust).
        verify("ordinary strict no pin", first, True, pin="-")
        verify("ordinary strict same-CN different trusted leaf", other, True, pin="-")
        verify("ordinary strict same-key renewed leaf", same_key, True, pin="-")
        verify("ordinary strict wrong hostname", first, False, pin="-", hostname="not-UGREEN")
        verify("ordinary no pin redirect", redirect_same, True, pin="-", path="/redirect",
               expected_requests={redirect_same:2})
        print("actual FFmpeg 9.1 GnuTLS pin regression PASS; no remote network or real credentials")


if __name__ == "__main__":
    main()
