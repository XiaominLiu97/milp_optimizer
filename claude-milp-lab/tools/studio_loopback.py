"""Optional Windows loopback-only Studio entry when WSL's native localhost relay is stale."""
import base64
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from urllib.parse import urlsplit

BACKEND_PORT = 8765
BACKEND_HOST = "127.0.0.1:8765"
MAX_INPUT = 1_000_000
MAX_OUTPUT = 32*1024*1024


def _fetch():
    r = json.loads(sys.stdin.buffer.read(2*MAX_INPUT))
    c = http.client.HTTPConnection("127.0.0.1", BACKEND_PORT, timeout=20)
    try:
        c.request(r["method"],r["path"],base64.b64decode(r["data"]),r["headers"])
        v = c.getresponse()
        body = v.read(MAX_OUTPUT+1)
        if len(body)>MAX_OUTPUT: raise ValueError("Large reply")
        headers={k:v.getheader(k) for k in ("Content-Type","Content-Security-Policy","Referrer-Policy","X-Content-Type-Options") if v.getheader(k)}
        sys.stdout.write(json.dumps([v.status,headers,base64.b64encode(body).decode("ascii")]))
    finally: c.close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def proxy(self):
        port=self.server.server_port
        hosts=self.headers.get_all("Host") or []
        origins=self.headers.get_all("Origin") or []
        if hosts not in ([f"127.0.0.1:{port}"],[f"localhost:{port}"]):
            return self.send_error(403)
        if origins and origins!=["http://"+hosts[0]]:
            return self.send_error(403)
        if (not self.path.startswith("/") or self.path.startswith("//") or urlsplit(self.path).netloc
                or self.headers.get("Transfer-Encoding")):
            return self.send_error(400)
        lengths=self.headers.get_all("Content-Length") or ["0"]
        if len(lengths)!=1 or not lengths[0].isascii() or not lengths[0].isdecimal() or len(lengths[0])>8:
            return self.send_error(400)
        size=int(lengths[0])
        if size>MAX_INPUT: return self.send_error(413)
        headers={"Host":BACKEND_HOST}
        if origins: headers["Origin"]="http://"+BACKEND_HOST
        for key in ["Content-Type","X-Studio-Token"]:
            if self.headers.get(key): headers[key]=self.headers[key]
        if not self.server.slots.acquire(blocking=False): return self.send_error(503)
        try:
            self.connection.settimeout(25)
            data=self.rfile.read(size)
            if len(data)!=size: return self.send_error(400)
            r={"path":self.path,"method":self.command,"headers":headers,"data":base64.b64encode(data).decode("ascii")}
            proc=subprocess.run(self.server.backend,input=json.dumps(r).encode(),stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,check=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
            status,out,blob=json.loads(proc.stdout)
            body=base64.b64decode(blob)
            self.send_response(status)
            for k,v in out.items(): self.send_header(k,v)
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (ValueError, OSError, subprocess.SubprocessError):
            try: self.send_error(502)
            except OSError: pass
        finally: self.server.slots.release()
    do_GET=proxy
    do_POST=proxy


if __name__=="__main__":
    if sys.argv[1:]==["--fetch"] and os.name=="posix":
        _fetch()
    elif os.name=="nt" and sys.argv[1:] in (["8765"],["8766"]):
        path=Path(__file__).resolve()
        linux_path="/mnt/"+path.drive[0].lower()+path.as_posix()[2:]
        srv=ThreadingHTTPServer(("127.0.0.1",int(sys.argv[1])),Handler)
        srv.slots=threading.BoundedSemaphore(12)
        srv.backend=[str(Path(os.environ["SystemRoot"])/"System32/wsl.exe"),"-d","Ubuntu-22.04","--exec",
                     "/usr/bin/python3","-B",linux_path,"--fetch"]
        srv.serve_forever()
    else: raise SystemExit("Windows usage: python studio_loopback.py 8766")
