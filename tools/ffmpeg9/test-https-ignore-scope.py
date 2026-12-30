#!/usr/bin/env python3
"""Accept only an explicitly scoped local HTTPS file; actual FF9/GnuTLS."""
import argparse
import importlib.util
import ipaddress
import json
import http.server
import os
from pathlib import Path
import socket
import ssl
import subprocess
import tempfile
import threading
from contextlib import ExitStack

spec = importlib.util.spec_from_file_location("pin_fixture", Path(__file__).with_name("test-tls-peer-pin.py"))
pin_fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pin_fixture)
PAYLOAD = b"OK" * 2097152

def private_local_ip():
    # Only a local interface on this hosted runner; never contact external network.
    interfaces = json.loads(subprocess.check_output(["ip","-j","-4","address","show"],text=True))
    candidates = [row["local"] for interface in interfaces for row in interface.get("addr_info", [])
                  if row.get("family") == "inet"]
    for candidate in candidates:
        addr = ipaddress.IPv4Address(candidate)
        if any(addr in ipaddress.IPv4Network(net) for net in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")):
            return str(addr)
    raise RuntimeError("hosted runner lacks RFC1918 local interface")

class Server:
    def __init__(self, addr, cert=None, redirect=None):
        self.requests = []
        self.connections = 0
        self.redirect = redirect
        self.addr = addr
        owner = self
        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def do_GET(self):
                range_value = self.headers.get("Range", "")
                owner.requests.append((self.path, range_value))
                if self.path == "/redirect" and owner.redirect:
                    self.send_response(302)
                    self.send_header("Location", owner.redirect)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                offset = int(range_value.split("=")[1].split("-")[0]) if range_value.startswith("bytes=") else 0
                self.send_response(206 if range_value else 200)
                self.send_header("Accept-Ranges", "bytes")
                if range_value:
                    self.send_header("Content-Range", f"bytes {offset}-{len(PAYLOAD)-1}/{len(PAYLOAD)}")
                self.send_header("Content-Length", str(len(PAYLOAD)-offset))
                self.end_headers()
                try:
                    self.wfile.write(PAYLOAD[offset:])
                except (OSError, ssl.SSLError):
                    pass
            def log_message(self, *_): pass
        ctx = None
        self.scheme = "https" if cert else "http"
        if cert:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(*map(str,cert))
        class Local(http.server.ThreadingHTTPServer):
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
        self.http = Local((addr, 0), Handler)
        self.http.daemon_threads = True
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
    @property
    def url(self): return f"{self.scheme}://{self.addr}:{self.http.server_port}"
    def close(self):
        self.http.shutdown()
        self.thread.join(timeout=5)
        self.http.server_close()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", type=Path, required=True)
    a = ap.parse_args()
    addr = private_local_ip()
    env = {k:v for k,v in os.environ.items() if k.lower() not in {"http_proxy","https_proxy","all_proxy","no_proxy"}}
    with tempfile.TemporaryDirectory() as d, ExitStack() as stack:
        cert, other_cert, _ = pin_fixture.certs(Path(d))
        all_servers = []
        def serve(identity=None, host=addr):
            s = Server(host, identity)
            stack.callback(s.close)
            all_servers.append(s)
            return s
        first, other, plain, loopback = serve(cert), serve(other_cert), serve(), serve(cert,"127.0.0.1")
        redirects = [serve(cert) for _ in range(3)]
        redirects[0].redirect = redirects[0].url + "/media"
        redirects[1].redirect = other.url + "/media"
        redirects[2].redirect = plain.url + "/media"
        def run(label, s, accept, *, path="/media", scope=None, verify="0", pin="-", proxy="", maximum="0",
                whitelist="https,tls,tcp", mode="read", reuse="-", expected=None, no_socket=False, url=None, extra_env=None):
            before = {x:(len(x.requests),x.connections) for x in all_servers}
            scope = s.url if scope is None else scope
            res = subprocess.run([str(a.probe.resolve()),url or s.url+path,scope,verify,pin,proxy,maximum,whitelist,mode,reuse],
                                 capture_output=True,text=True,env=env if extra_env is None else {**env,**extra_env},timeout=12)
            observed = {x:len(x.requests)-v[0] for x,v in before.items()}
            assert res.returncode == (0 if accept else 1), (label,res.returncode,res.stderr)
            if expected is not None:
                assert observed == {x:expected.get(x,0) for x in all_servers}, (label, observed)
            else:
                assert all(n == 0 for x,n in observed.items() if x != s), (label, "crossed origin")
            if no_socket:
                assert all(x.connections == v[1] for x,v in before.items()), (label,"unexpected TCP connect")
            print("PASS",label,"requests",sum(observed.values()),flush=True)
        run("explicit private origin range seek",first,True,mode="seek")
        assert any(r.startswith("bytes=1048576-") for _,r in first.requests), first.requests
        run("explicit choice accepts other certificate only at its own scope",other,True,expected={other:1})
        run("ordinary strict rejects self-signed after scoped use",first,False,scope="-",verify="1",expected={})
        run("strict flag conflicts with exception",first,False,verify="1",expected={},no_socket=True)
        run("missing explicit verification flag",first,False,verify="-",expected={},no_socket=True)
        run("pinned identity mutually exclusive",first,False,pin="0"*64,expected={},no_socket=True)
        run("wrong origin",first,False,scope=other.url,expected={},no_socket=True)
        run("plain HTTP forbidden",plain,False,scope=first.url,whitelist="http,https,tls,tcp",expected={},no_socket=True)
        run("loopback not private RFC1918",loopback,False,expected={},no_socket=True)
        for path in ("/media?x=1","/media#x","/media\\x","/bad%0a/media","/bad%2f/media"):
            run("unsafe URL suffix",first,False,path=path,expected={},no_socket=True)
        run("proxy forbidden",first,False,proxy=plain.url,expected={},no_socket=True)
        run("explicit no proxy overrides environment",first,True,extra_env={"http_proxy":plain.url},expected={first:1})
        run("redirect limit not zero",first,False,maximum="1",expected={},no_socket=True)
        run("unsafe protocol list",first,False,whitelist="https,tls,tcp,http",expected={},no_socket=True)
        for s in redirects:
            run("redirect rejected",s,False,path="/redirect",expected={s:1})
        run("same-origin different resource reuse rejected",first,True,mode="reuse",reuse=first.url+"/other",expected={first:1})
        run("cross-origin reuse rejected",first,True,mode="reuse",reuse=other.url+"/media",expected={first:1})
        run("downgrade reuse rejected",first,True,mode="reuse",reuse=plain.url+"/media",expected={first:1})
        run("late option mutation rejected",first,True,mode="change",reuse=first.url+"/media",expected={first:1})
        run("cannot introduce exception on existing ordinary context",first,True,scope="-",mode="late",reuse=first.url,expected={first:1})
        run("direct TLS option rejected before TCP",first,False,url=first.url.replace("https://","tls://"),expected={},no_socket=True)
        print("actual scoped HTTPS exception regression PASS (local synthetic certificates only)")
if __name__ == "__main__": main()
