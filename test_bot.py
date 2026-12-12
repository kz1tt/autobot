"""Offline checks. They use no network and do not require API keys."""
import json,sqlite3,base64,unittest
import httpx
from bot import *
from analysis_engine import group_notes
from report import *
from unittest.mock import patch

class FakeTG:
    def __init__(self):
        self.out=[]
        self.pdf=[]
    def call(self,api,**kw):
        self.out.append(kw)
        if api=='sendDocument':
            if '_pdf' in kw:self.pdf.append(kw['_pdf'])
            return {'document':{'file_id':'example-file-id'}}
    def voice(self,id):
        return b'OggS-test-'+id.encode()

class TestBot(unittest.TestCase):
    def setUp(self):
        self.t=FakeTG()
        self.db=sqlite3.connect(':memory:')
        self.calls=[]
        def extract(items):
            self.calls.append(items)
            return EXAMPLE.copy()
        self.bot=Bot(self.t,'TestBot',self.db,extract,True)
        self.write('/start '+self.bot.join)
    def write(self,text,uid=4,**kw):
        self.bot.handle({'chat':{'id':uid,'type':'private'},'from':{'id':uid},'text':text,**kw})
    def test_voice_and_pdf(self):
        for text in [NEW,'https://disk.yandex.ru/d/fake','Kia K5']:self.write(text)
        for id in ['a','b']:self.write('',voice={'file_id':id,'duration':61,'file_size':250})
        self.write(PREP)
        self.assertEqual(self.calls[0],[('text','Kia K5'),('voice',b'OggS-test-a'),('voice',b'OggS-test-b')])
        self.assertFalse(self.t.pdf)
        for x in [EDIT,LABELS['mileage'],'73 000 км']:self.write(x)
        self.assertEqual(self.bot.drafts[4]['draft']['mileage'],'73 000 км')
        self.write(PDF)
        self.assertIn(b'%PDF',self.t.pdf[0])
        self.assertIn(b'https://disk.yandex.ru/d/fake',self.t.pdf[0])
        self.write(PAST)
        self.write('№1 · Kia')
        self.assertEqual(self.t.out[-1]['document'],'example-file-id')
        for s in [SETTINGS,DELETE,CONFIRM]:self.write(s)
        self.assertFalse(self.db.execute('SELECT * FROM reports').fetchall())
    def test_isolation(self):
        self.write(NEW,99)
        self.assertNotIn(99,self.bot.drafts)
        for t in (SETTINGS,INVITE):self.write(t)
        start='/start '+self.bot.invite[0]
        self.write(start,55)
        self.write(start,56)
        self.write(NEW,55)
        self.write(NEW,56)
        self.assertIn(55,self.bot.drafts)
        self.assertNotIn(56,self.bot.drafts)
        self.bot.save(4,'private','file')
        self.write(PAST,55)
        self.write('№1 · private',55)
        self.assertNotIn('document',self.t.out[-1])
        self.write(REVOKE)
        self.write('Да, отключить гостей')
        self.assertNotIn(55,self.bot.drafts)
    def test_local(self):
        d=local_report([('text','Автомобиль Kia. Пробег 102 тыс. км. Кузов. Есть скол. Вывод. Проверить документы.')])
        self.assertEqual(d['body'],'Есть скол')
        self.assertEqual(d['verdict'],'Проверить документы')
        self.assertEqual(d['price'],'')
    def test_gemini_shape(self):
        def fake(r):
            payload=json.loads(r.content)
            self.assertEqual(r.headers['x-goog-api-key'],'test-key')
            self.assertEqual(payload['contents'][0]['parts'][0]['inlineData']['data'],base64.b64encode(b'OggS').decode())
            self.assertEqual(payload['generationConfig']['responseMimeType'],'application/json')
            return httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':json.dumps(EXAMPLE)}]}}]})
        with httpx.Client(transport=httpx.MockTransport(fake)) as client:
            self.assertEqual(cloud_report([('voice',b'OggS')],client,'test-key','gemini-3.1-flash-lite'),EXAMPLE)
        for status in [200,400,403,429,500]:
            with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(status,json={}))) as client:
                with self.assertRaises(UserError):cloud_report([('text','проба')],client,'test','gemini-x')
    def test_persistence(self):
        self.write(SETTINGS)
        self.write(RENAME)
        self.write('ОСМОТР')
        self.assertIsNone(Bot(self.t,'TestBot',self.db,lambda x:None,False).join)
        self.assertEqual(self.db.execute('select brand from users').fetchone()[0],'ОСМОТР')
        for i in range(13):self.bot.save(4,str(i),'file')
        self.assertEqual(self.db.execute('select count(*) from reports').fetchone()[0],10)
    def test_file_transport(self):
        def fake(r):
            if r.url.path.endswith('getFile'):return httpx.Response(200,json={'ok':True,'result':{'file_path':'voice/test.oga'}})
            if r.url.path.endswith('test.oga'):return httpx.Response(200,content=b'OggS-demo')
            self.assertIn(b'application/pdf',r.content)
            return httpx.Response(200,json={'ok':True,'result':{'document':{'file_id':'test'}}})
        with httpx.Client(transport=httpx.MockTransport(fake)) as c:
            t=Telegram(c,'fake')
            self.assertEqual(t.voice('id'),b'OggS-demo')
            self.assertIn('document',t.call('sendDocument',_pdf=b'%PDF',chat_id=4))
    def test_limits_and_links(self):
        self.write(NEW)
        self.write(SKIP)
        with self.assertRaises(UserError):self.write('',voice={'file_id':'x','duration':1201})
        for bad in ['javascript:1','https://disk.yandex.ru.fake.net/a','https://x.ru','https://user@disk.yandex.ru/d/x','https://disk.yandex.ru/']:
            self.assertFalse(album(bad))
        self.write(CANCEL)
        self.assertFalse(self.bot.drafts)
        self.write(SAMPLE)
        self.assertIn(b'%PDF',self.t.pdf[0])

if __name__=='__main__':unittest.main()
