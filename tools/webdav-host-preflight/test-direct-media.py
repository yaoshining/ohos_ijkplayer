#!/usr/bin/env python3
"""Synthetic local RFC1918 direct media proof; no real NAS, credentials or media."""
import argparse, hashlib, http.server, importlib.util, ipaddress, json, os, re, ssl, struct, subprocess, tempfile, threading
from pathlib import Path
from contextlib import ExitStack
PARSER = argparse.ArgumentParser()
PARSER.add_argument("--probe", type=Path, required=True)
PARSER.add_argument("--tls-fixture", type=Path, required=True)
PARSER.add_argument("--report", type=Path, required=True)
ARGS = PARSER.parse_args()
spec = importlib.util.spec_from_file_location("tls_fixture", ARGS.tls_fixture)
tls = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tls)
def run(*args):
    subprocess.run(args,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
def pack32(n):
    return struct.pack(">I",n)
def box(kind,data):
    return pack32(len(data)+8)+kind+data
def atoms(data):
    p=0
    while p<len(data):
        size,kind=struct.unpack_from(">I4s",data,p)
        assert size>=8 and p+size<=len(data),(p,size,kind)
        yield kind,data[p+8:p+size]
        p+=size
    assert p==len(data)
def external_mov(raw):
    top=list(atoms(raw))
    assert next(i for i,(k,_) in enumerate(top) if k==b"mdat") < next(i for i,(k,_) in enumerate(top) if k==b"moov")
    path=b"Disk:folder:external.mov"
    payload=(b"\0"*10+b"\x04"+b"Disk".ljust(27,b"\0")+b"\0"*12+
             b"\x0c"+b"external.mov".ljust(63,b"\0")+b"\0"*16+
             struct.pack(">HH",1,1)+b"\0"*16+
             struct.pack(">HH",2,len(path))+path+(b"\0" if len(path)%2 else b"")+
             struct.pack(">hH",-1,0))
    alias=box(b"alis",b"\0"*4+payload)
    replaced=0
    def rewrite(items):
        nonlocal replaced
        out=[]
        for kind,data in items:
            if kind in (b"moov",b"trak",b"mdia",b"minf",b"dinf") and not replaced:
                data=rewrite(list(atoms(data)))
            elif kind==b"dref" and not replaced:
                assert data[:8]==b"\0"*4+pack32(1) and data[12:16]==b"url "
                data=data[:8]+alias
                replaced=1
            out.append(box(kind,data))
        return b"".join(out)
    result=rewrite(top)
    assert replaced==1 and b"alis" in result and len(result)>len(raw)
    return result
def private_local_ip():
    interfaces=json.loads(subprocess.check_output(["ip","-j","-4","address","show"],text=True))
    for interface in interfaces:
        for row in interface.get("addr_info",[]):
            if row.get("family") != "inet": continue
            addr=ipaddress.IPv4Address(row["local"])
            if any(addr in ipaddress.IPv4Network(net) for net in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")):
                return str(addr)
    raise RuntimeError("host runner lacks a local RFC1918 interface")

class Server:
    def __init__(self,cert,assets,addr,redirect=None):
        owner=self
        self.requests=[]
        self.connections=0
        self.redirect=redirect
        self.addr=addr
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                auth=self.headers.get("Authorization")=="Basic Zml4dHVyZTpsb2NhbA=="
                r=self.headers.get("Range","")
                offset=0
                end=None
                if r:
                    m=re.fullmatch(r"bytes=(\d+)-(\d*)",r)
                    if not m:
                        self.send_error(416);return
                    offset=int(m.group(1));end=int(m.group(2)) if m.group(2) else None
                owner.requests.append((self.path,auth,offset))
                if not auth:
                    self.send_response(401);self.send_header("WWW-Authenticate",'Basic realm="fixture"');self.send_header("Content-Length","0");self.end_headers();return
                if self.path=="/redirect.mp4" and owner.redirect:
                    self.send_response(302);self.send_header("Location",owner.redirect);self.send_header("Content-Length","0");self.end_headers();return
                body=assets.get(self.path)
                if body is None:
                    self.send_error(404);return
                if offset>=len(body):
                    self.send_response(416);self.send_header("Content-Range",f"bytes */{len(body)}");self.send_header("Content-Length","0");self.end_headers();return
                last=min(end if end is not None else len(body)-1,len(body)-1)
                if last<offset:
                    self.send_error(416);return
                selected=body[offset:last+1]
                self.send_response(206 if r else 200)
                if r:self.send_header("Content-Range",f"bytes {offset}-{last}/{len(body)}")
                self.send_header("Accept-Ranges","bytes")
                self.send_header("Content-Length",str(len(selected)))
                self.end_headers()
                try:self.wfile.write(selected)
                except (OSError,ssl.SSLError):pass
            def log_message(self,*_):pass
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(*map(str,cert))
        class Local(http.server.ThreadingHTTPServer):
            def get_request(self):
                sock,addr=super().get_request()
                owner.connections+=1
                try:sock=ctx.wrap_socket(sock,server_side=True)
                except (ssl.SSLError,OSError):
                    sock.close()
                    raise
                return sock,addr
        self.http=Local((addr,0),Handler)
        self.http.daemon_threads=True
        self.thread=threading.Thread(target=self.http.serve_forever,daemon=True)
        self.thread.start()
    @property
    def url(self):
        return f"https://{self.addr}:{self.http.server_port}"
    def close(self):
        self.http.shutdown()
        self.thread.join(timeout=5)
        self.http.server_close()
def main():
    addr=private_local_ip()
    with tempfile.TemporaryDirectory() as d, ExitStack() as stack:
        root=Path(d)
        approved,other,renewed=tls.certs(root)
        fp=tls.fingerprint(approved[0])
        base=root/"base.mkv"
        run("ffmpeg","-nostdin","-v","error","-f","lavfi","-i","testsrc2=size=640x360:rate=24",
            "-f","lavfi","-i","sine=frequency=417:sample_rate=48000","-t","8",
            "-c:v","libx264","-preset","ultrafast","-crf","12","-g","24","-threads","2","-c:a","aac",str(base))
        assets={"/media.mkv":base.read_bytes()}
        for suffix in ("mp4","mov","ts"):
            output=root/f"media.{suffix}"
            run("ffmpeg","-nostdin","-v","error","-i",str(base),"-map","0","-c","copy",str(output))
            assets[f"/media.{suffix}"]=output.read_bytes()
        assert all(len(x)>2**18 for x in assets.values()),"Fixture too small for meaningful Range/seek"
        assets["/alias.mov"]=external_mov(assets["/media.mov"])
        def serve(cert,redirect=None):
            s=Server(cert,assets,addr,redirect);stack.callback(s.close);return s
        main=serve(approved); alt=serve(other); renewal=serve(renewed); destination=serve(approved)
        redirect=serve(approved,destination.url+"/media.mp4")
        same_redirect=serve(approved)
        same_redirect.redirect=same_redirect.url+"/media.mp4"
        plain=tls.Server();stack.callback(plain.close)
        downgrade=serve(approved,plain.url+"/media.mp4")
        servers=[main,alt,renewal,destination,redirect,same_redirect,downgrade]
        assets["/hls.mp4"]=(f"#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:8,\n{destination.url}/media.ts\n#EXT-X-ENDLIST\n").encode()
        assets["/dash.mkv"]=(f'<MPD xmlns="urn:mpeg:dash:schema:mpd:2011"><Period><AdaptationSet><Representation><BaseURL>{destination.url}/media.mp4</BaseURL></Representation></AdaptationSet></Period></MPD>').encode()
        assets["/hls.ts"]=assets["/hls.mp4"]
        env={k:v for k,v in os.environ.items() if k.lower() not in {"http_proxy","https_proxy","all_proxy","no_proxy"}}
        results=[]
        def probe(label,s,path,fmt,*,success=False,pin=fp,host="UGREEN",auth=True,no_http=False,control=False,expected_alias=False,mode="pin",scope=None,no_socket=False):
            before={x:(len(x.requests),x.connections) for x in servers}
            result=subprocess.run([str(ARGS.probe.resolve()),s.url+path,str(approved[0]),host,pin,fmt,"auth" if auth else "none","alias-control" if control else "normal",mode,scope if scope is not None else s.url],env=env,capture_output=True,text=True,timeout=30)
            m=re.search(r"phase=(\d+) denied=(\d+) result=(-?\d+) first_us=(-?\d+) later_us=(-?\d+)",result.stdout)
            assert m, (label,result.returncode,result.stdout,result.stderr[-600:])
            phase,denied,code,first,later=map(int,m.groups())
            assert (result.returncode==0)==success,(label,result.stdout,result.stderr[-1500:])
            delta=s.requests[before[s][0]:]
            assert all(len(x.requests)==before[x][0] and x.connections==before[x][1] for x in servers if x is not s),(label,"unexpected subordinate connection")
            assert all(req[0]==path for req in delta),(label,"alternate resource requested")
            if no_http: assert not delta and phase==0,(label,"sent HTTP before verification",delta)
            elif auth: assert delta and all(x[1] for x in delta),(label,"auth missing")
            else: assert delta and not any(x[1] for x in delta) and phase==0,(label,"unexpected authentication")
            if no_socket: assert s.connections==before[s][1],(label,"sent TCP before scope verification")
            if success:
                assert phase==5 and denied==0 and later-first>=2500000 and any(x[2]>0 for x in delta),(label,delta)
            if expected_alias:
                assert "Skipped opening external track" in result.stderr and denied==0,(label,result.stderr[-1500:])
            if control: assert denied>0 and "error opening alias" in result.stderr,(label,result.stderr[-1500:])
            row=f"PASS {label}: phase={phase} denied={denied} http={len(delta)} auth={sum(x[1] for x in delta)} nonzero_range={sum(x[2]>0 for x in delta)} media_delta_us={later-first}"
            print(row,flush=True); results.append(row)
        for suffix,fmt in {"mkv":"matroska","mp4":"mov","mov":"mov","ts":"mpegts"}.items():
            print(f"synthetic {suffix} bytes={len(assets['/media.'+suffix])} sha256={hashlib.sha256(assets['/media.'+suffix]).hexdigest()}")
            probe("valid-"+suffix,main,"/media."+suffix,fmt,success=True)
        probe("wrong-fingerprint",main,"/media.mp4","mov",pin="0"*64,no_http=True)
        probe("other-leaf-same-ca",alt,"/media.mp4","mov",no_http=True)
        probe("renewed-same-key",renewal,"/media.mp4","mov",no_http=True)
        probe("wrong-name",main,"/media.mp4","mov",host="wrong.invalid",no_http=True)
        probe("no-auth",main,"/media.mp4","mov",auth=False)
        probe("redirect",redirect,"/redirect.mp4","mov")
        probe("same-origin-redirect",same_redirect,"/redirect.mp4","mov")
        probe("downgrade-redirect",downgrade,"/redirect.mp4","mov")
        assert plain.connections==0 and not plain.requests
        direct=subprocess.run([str(ARGS.probe.resolve()),plain.url+"/media.mp4",str(approved[0]),"UGREEN",fp,"mov","auth","normal","pin",main.url],env=env,capture_output=True,text=True,timeout=30)
        assert direct.returncode!=0 and "phase=0 " in direct.stdout and plain.connections==0 and not plain.requests
        results.append("PASS direct-http: zero TCP/HTTP, before any authentication")
        print(results[-1])
        probe("hls-masquerade-mp4",main,"/hls.mp4","mov")
        probe("dash-masquerade-mkv",main,"/dash.mkv","matroska")
        probe("hls-masquerade-ts",main,"/hls.ts","mpegts")
        probe("mov-external-alias-disabled",main,"/alias.mov","mov",expected_alias=True)
        probe("mov-external-alias-deny-callback-control",main,"/alias.mov","mov",control=True)
        # Scoped exception: use the same generated media and native forced input path.
        for suffix,fmt in {"mkv":"matroska","mp4":"mov","mov":"mov","ts":"mpegts"}.items():
            probe("ignore-valid-"+suffix,main,"/media."+suffix,fmt,success=True,mode="ignore")
        probe("ignore-other-certificate-only-its-origin",alt,"/media.mp4","mov",success=True,mode="ignore")
        probe("strict-default-after-ignore",main,"/media.mp4","mov",mode="strict",no_http=True)
        probe("ordinary-verified-CA-no-pin",main,"/media.mp4","mov",mode="trusted-strict",success=True)
        probe("ignore-origin-mismatch",main,"/media.mp4","mov",mode="ignore",scope=alt.url,no_http=True,no_socket=True)
        probe("ignore-no-auth",main,"/media.mp4","mov",auth=False,mode="ignore")
        probe("ignore-cross-origin-redirect",redirect,"/redirect.mp4","mov",mode="ignore")
        probe("ignore-same-origin-redirect",same_redirect,"/redirect.mp4","mov",mode="ignore")
        probe("ignore-downgrade-redirect",downgrade,"/redirect.mp4","mov",mode="ignore")
        assert plain.connections==0 and not plain.requests
        direct=subprocess.run([str(ARGS.probe.resolve()),plain.url+"/media.mp4",str(approved[0]),"UGREEN",fp,"mov","auth","normal","ignore",main.url],env=env,capture_output=True,text=True,timeout=30)
        assert direct.returncode!=0 and "phase=0 " in direct.stdout and plain.connections==0 and not plain.requests
        results.append("PASS ignore-direct-http: zero TCP/HTTP, before authentication")
        print(results[-1])
        probe("ignore-hls-disguised-mp4",main,"/hls.mp4","mov",mode="ignore")
        probe("ignore-dash-disguised-mkv",main,"/dash.mkv","matroska",mode="ignore")
        probe("ignore-hls-disguised-ts",main,"/hls.ts","mpegts",mode="ignore")
        probe("ignore-mov-external-alias-disabled",main,"/alias.mov","mov",expected_alias=True,mode="ignore")
        probe("ignore-mov-external-alias-deny-callback-control",main,"/alias.mov","mov",control=True,mode="ignore")
        ARGS.report.write_text("\n".join(results)+"\n")
        print(f"PASS {len(results)} actual direct media cases; no physical device/NAS")
if __name__=="__main__":main()
