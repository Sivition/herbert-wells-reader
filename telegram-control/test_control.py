import copy
import unittest
from control import validate, reserve, fingerprint, payload, ControlError

def command(**overrides):
    return dict({"action":"publish","request_id":"test-0001","target":"chekhov","text":"Текст"},**overrides)

def ledger():
    return {"version":1,"requests":{},"posts":{}}

class Tests(unittest.TestCase):
    def setUp(self):
        self.chat={"id":-1001}
        self.member={"can_post_messages":True,"can_edit_messages":True}
    def test_allowed(self):
        for op in ("check","list"):
            validate({"action":op,"target":"wells","request_id":"test-0001"})
        validate(command())
    def test_unknown_target(self):
        with self.assertRaises(ControlError): validate(command(target="@other"))
    def test_unknown_field(self):
        with self.assertRaises(ControlError): validate(command(chat_id=123))
    def test_unknown_action(self):
        with self.assertRaises(ControlError): validate(command(action="delete"))
    def test_invalid_text(self):
        with self.assertRaises(ControlError): validate(command(text=" "))
    def test_invalid_button(self):
        with self.assertRaises(ControlError): validate(command(read_button="yes"))
    def test_reserve(self):
        l=ledger()
        p,h=reserve(command(),l,self.chat,self.member)
        self.assertEqual(h,fingerprint(p))
        self.assertEqual(l["requests"]["test-0001"]["status"],"pending")
    def test_no_rights(self):
        with self.assertRaises(ControlError): reserve(command(),ledger(),self.chat,{})
    def test_repeat(self):
        l=ledger()
        reserve(command(),l,self.chat,self.member)
        with self.assertRaises(ControlError): reserve(command(),l,self.chat,self.member)
    def test_pending_blocks(self):
        l=ledger()
        reserve(command(),l,self.chat,self.member)
        with self.assertRaises(ControlError): reserve(command(request_id="test-0002",text="Другой"),l,self.chat,self.member)
    def test_duplicate(self):
        l=ledger()
        reserve(command(),l,self.chat,self.member)
        l["requests"]["test-0001"]["status"]="success"
        with self.assertRaises(ControlError): reserve(command(request_id="test-0002"),l,self.chat,self.member)
    def test_edit_unknown(self):
        c=command(action="edit",message_id=7,expected_sha256="a"*64)
        with self.assertRaises(ControlError): reserve(c,ledger(),self.chat,self.member)
    def test_edit_guards(self):
        l=ledger()
        p={"text":"Старый","read_button":True}
        h=fingerprint(p)
        l["posts"]["chekhov:7"]={"target":"chekhov","chat_id":-1001,"sha256":h,**p}
        c=command(action="edit",message_id=7,expected_sha256=h)
        for chat,req in [({"id":-1002},c),({"id":-1001,"pinned_message":{"message_id":7}},c),(self.chat,dict(c,expected_sha256="a"*64))]:
            with self.assertRaises(ControlError): reserve(req,copy.deepcopy(l),chat,self.member)
        p2,h2=reserve(c,l,self.chat,self.member)
        self.assertTrue(p2["read_button"])
        self.assertNotEqual(h,h2)
    def test_separate_targets(self):
        l=ledger()
        reserve(command(),l,self.chat,self.member)
        reserve(command(target="wells",request_id="test-0002"),l,self.chat,self.member)
    def test_selftest(self):
        validate({"action":"selftest","request_id":"test-0001"})

if __name__ == "__main__":
    unittest.main()
