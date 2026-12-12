import json,unittest
from kitt_local_signer import classify_broker,validate,sign
class SignerTests(unittest.TestCase):
 def setUp(self):self.a={"login":"6475712","server":"Headway-Demo","company":"Jarocel (Pty) Ltd","trade_mode":"0"}
 def req(self,route="heartbeat",body=None):
  body=body or {"account_id":"6475712","server":"Headway-Demo","broker":"HEADWAY","authenticated":True}
  return {"method":"POST","path":f"/live-api/profiles/default/bridge/{route}","body":json.dumps(body,separators=(",",":"))}
 def test_headway(self):self.assertEqual(classify_broker("Headway-Demo","Jarocel"),"HEADWAY")
 def test_exness(self):self.assertEqual(classify_broker("Exness-MT5Trial"),"EXNESS")
 def test_unknown(self):self.assertEqual(classify_broker("unknown"),"")
 def test_heartbeat_signature(self):
  q=self.req();ts,n,s=validate(q,"z"*40,"default",self.a,now=123);self.assertEqual(s,sign("z"*40,ts,n,"POST",q["path"],q["body"].encode()))
 def test_account_mismatch(self):
  q=self.req(body={"account_id":"1","server":"Headway-Demo","broker":"HEADWAY","authenticated":True})
  with self.assertRaisesRegex(ValueError,"identity"):validate(q,"z"*40,"default",self.a)
 def test_profile_mismatch(self):
  q=self.req();q["path"]=q["path"].replace("/default/","/other/")
  with self.assertRaises(ValueError):validate(q,"z"*40,"default",self.a)
 def test_real_execution_blocked(self):
  self.a["trade_mode"]="2"
  with self.assertRaisesRegex(ValueError,"demo"):validate(self.req("execution/poll",{"limit":1}),"z"*40,"default",self.a)
 def test_route_allowlist(self):
  q=self.req();q["path"]+="/orders"
  with self.assertRaises(ValueError):validate(q,"z"*40,"default",self.a)
if __name__=="__main__":unittest.main()
