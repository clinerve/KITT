"""Loopback-only MT5 identity checked signer. Backend HMAC secret never enters EA inputs."""
from __future__ import annotations
import hashlib,hmac,json,os,re,secrets,time
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
ROUTE=re.compile(r"^/live-api/profiles/(?P<profile>[A-Za-z0-9_-]{1,64})/bridge/(?P<route>heartbeat|signals/poll|signals/ack|execution/poll|execution/ack)$")
MAX_BODY=8*1024*1024
def load_env(p):
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            line=line.strip()
            if line and not line.startswith("#") and "=" in line:
                k,v=line.split("=",1);os.environ.setdefault(k.strip(),v.strip().strip('"').strip("'"))
def classify_broker(server,company=""):
    s=(server+" "+company).lower()
    if "headway" in s or "jarocel" in s:return "HEADWAY"
    if "exness" in s:return "EXNESS"
    return ""
def canonical(ts,nonce,method,path,body):
    return ts.encode("ascii")+b"\n"+nonce.encode("ascii")+b"\n"+method.upper().encode("ascii")+b"\n"+path.encode()+b"\n"+body
def sign(secret,ts,nonce,method,path,body):
    return hmac.new(secret.encode(),canonical(ts,nonce,method,path,body),hashlib.sha256).hexdigest()
def validate(data,secret,profile,account,now=None):
    if not isinstance(data,dict) or data.get("method")!="POST" or not isinstance(data.get("path"),str) or not isinstance(data.get("body"),str):raise ValueError("expected POST method, path and JSON body")\n    ts=str(data.get("timestamp",""));nonce=str(data.get("nonce",""))\n    if not ts.isdigit() or abs(int(time.time() if now is None else now)-int(ts))>60:raise ValueError("timestamp outside allowed clock window")\n    if not re.fullmatch(r"[A-Za-z0-9_-]{16,128}",nonce):raise ValueError("invalid request nonce")
    path=data["path"];m=ROUTE.fullmatch(path)
    if not m or m.group("profile")!=profile:raise ValueError("route/profile not allowed")
    body=data["body"].encode()
    if len(body)>MAX_BODY:raise ValueError("payload too large")
    payload=json.loads(body);login=str(account.get("login") or "");server=str(account.get("server") or "")
    broker=classify_broker(server,str(account.get("company") or ""))
    if not login.isdigit() or not server or not broker:raise ValueError("MT5 account unavailable or broker unrecognized")
    if m.group("route")=="heartbeat" and (str(payload.get("account_id") or "")!=login or payload.get("server")!=server or payload.get("broker")!=broker or payload.get("authenticated") is not True):raise ValueError("heartbeat identity does not match active MT5 account")
    if m.group("route").startswith("execution/") and str(account.get("trade_mode"))!="0":raise ValueError("execution signing is locked to MT5 demo accounts")
    ts=str(int(time.time() if now is None else now));nonce=secrets.token_urlsafe(24)
    return ts,nonce,sign(secret,ts,nonce,"POST",path,body)
def mt5_account():
    import MetaTrader5 as mt5
    if not mt5.initialize():raise RuntimeError(f"MT5 initialize failed: {mt5.last_error()}")
    try:
        a=mt5.account_info()
        if a is None:raise RuntimeError(f"MT5 account unavailable: {mt5.last_error()}")
        return {"login":str(a.login),"server":str(a.server),"company":str(a.company),"trade_mode":str(a.trade_mode)}
    finally:mt5.shutdown()
class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path!="/sign":self.send_error(404);return
        try:
            n=int(self.headers.get("Content-Length","0"))
            if n<1 or n>MAX_BODY+16384:raise ValueError("invalid request size")
            data=json.loads(self.rfile.read(n).decode())
            ts,nonce,sig=validate(data,self.server.secret,self.server.profile,mt5_account())
            out=f"X-KITT-Timestamp: {ts}\r\nX-KITT-Nonce: {nonce}\r\nX-KITT-Signature: {sig}\r\n".encode("ascii")
            self.send_response(200);self.send_header("Content-Type","text/plain; charset=ascii");self.send_header("Content-Length",str(len(out)));self.send_header("Cache-Control","no-store");self.end_headers();self.wfile.write(out)
        except Exception as e:
            out=str(e).encode("utf-8")[:500];self.send_response(403);self.send_header("Content-Length",str(len(out)));self.send_header("Cache-Control","no-store");self.end_headers();self.wfile.write(out)
    def log_message(self,fmt,*args):print("KITT signer:",fmt%args)
def main():
    root=Path(__file__).resolve().parents[2];load_env(root/".env")
    secret=os.environ.get("LIVE_BRIDGE_SHARED_SECRET","");profile=os.environ.get("KITT_PROFILE_ID","default")
    if len(secret)<32:raise SystemExit("Set LIVE_BRIDGE_SHARED_SECRET in KITT .env (32+ characters).")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",profile):raise SystemExit("Invalid KITT_PROFILE_ID.")
    srv=ThreadingHTTPServer(("127.0.0.1",8765),Handler);srv.secret=secret;srv.profile=profile
    print(f"KITT local signer ready at 127.0.0.1:8765 for profile {profile}")
    try:srv.serve_forever()
    except KeyboardInterrupt:pass
    finally:srv.server_close()
if __name__=="__main__":main()
