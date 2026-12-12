"""Personal inspection bot. Start locally with python bot.py. No inbound port."""
import os
import re
import sys
import time
import json
import sqlite3
import secrets
import getpass
from pathlib import Path
import httpx
from report import (LABELS, LIMITS, EXAMPLE, DEFAULT_BRAND, PHOTO_KEYS,
                    clean, album, make_pdf, prepare_photo, demo_photos)
from analysis_engine import cloud_report, local_report, UserError

BASE=Path(__file__).resolve().parent
NEW='🚘 Новый осмотр'
SAMPLE='📄 Пример отчёта'
PAST='🗂 Мои отчёты'
SETTINGS='⚙ Настройки'
PREP='Сформировать'
UNDO='Убрать последнюю заметку'
BACK='В меню'
SKIP='Без ссылки'
EDIT='Изменить раздел'
PDF='✓ Получить PDF'
CANCEL='Отменить осмотр'
MORE='К заметкам'
ALBUM='Фотоархив'
PHOTOS='📷 Добавить фото'
UNDO_PHOTO='Убрать последнее фото'
STATUS='Сводка осмотра'
MAX_PHOTOS=30
PHOTO_SIZE=5*1024*1024
INVITE='Пригласить подборщика'
STOPINV='Закрыть приглашение'
REVOKE='Отключить гостей'
RENAME='Название компании'
DELETE='Удалить историю'
CONFIRM='Да, удалить историю'
RESUME='Продолжить осмотр'
CONT='К черновику'
TOTAL=12*1024*1024
MAX_SECONDS=20*60

def keyboard(rows):
    return {'keyboard':[[{'text':t} for t in row] for row in rows],
            'resize_keyboard':True,'is_persistent':True}

def chunks(s,limit=3400):
    while len(s)>limit:
        pos=s.rfind('\n',0,limit)
        if pos<100:pos=limit
        yield s[:pos]
        s=s[pos:].lstrip()
    if s:yield s

class Telegram:
    def __init__(self,client,token):
        self.client,self.token=client,token
    def call(self,method,**params):
        pdf=params.pop('_pdf',None)
        url='https://api.telegram.org/bot'+self.token+'/'+method
        try:
            if pdf is not None:
                r=self.client.post(url,data=params,files={'document':('Osmotr.pdf',pdf,'application/pdf')},timeout=60)
            else:
                r=self.client.post(url,json=params,timeout=45)
            data=r.json()
            if not data.get('ok'):
                code=data.get('error_code',0)
                if code==409:raise SystemExit('Конфликт getUpdates. Остановите вторую копию или проверьте webhook.')
                if code==401:raise SystemExit('Telegram не принял токен. Проверьте токен от BotFather.')
                if code==429:time.sleep(min(60,data.get('parameters',{}).get('retry_after',5)))
                raise UserError(f'Telegram вернул код {code}. Проверьте доступ и повторите действие.')
            return data['result']
        except (httpx.HTTPError,ValueError,KeyError):
            raise UserError('Нет ответа от Telegram. Проверьте интернет.') from None
    def download(self,file_id,limit):
        f=self.call('getFile',file_id=file_id)
        if f.get('file_size',0)>limit:raise UserError('Файл слишком большой.')
        try:
            b=bytearray()
            with self.client.stream('GET','https://api.telegram.org/file/bot'+self.token+'/'+f['file_path'],timeout=60) as r:
                r.raise_for_status()
                for part in r.iter_bytes(65536):
                    b.extend(part)
                    if len(b)>limit:raise UserError('Файл слишком большой.')
            return bytes(b)
        except (httpx.HTTPError,KeyError):
            raise UserError('Не удалось скачать файл из Telegram. Повторите попытку.') from None
    def voice(self,file_id):
        data=self.download(file_id,TOTAL)
        if not data.startswith(b'OggS'):raise UserError('Нужно обычное голосовое Telegram в формате OGG.')
        return data
    def photo(self,file_id):
        return self.download(file_id,PHOTO_SIZE)

class Bot:
    def __init__(self,tg,name,db,analyze,cloud):
        self.tg,self.name,self.db,self.analyze,self.cloud=tg,name,db,analyze,cloud
        self.drafts={}
        self.views={}
        self.invite=None
        self.db.executescript('''CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,admin INTEGER,brand TEXT);
        CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY,user INTEGER,title TEXT,file TEXT);
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, val INTEGER);
        CREATE TABLE IF NOT EXISTS active(user INTEGER PRIMARY KEY, view TEXT, state TEXT);
        PRAGMA secure_delete=ON;''')
        for u,view,state in db.execute('SELECT user,view,state FROM active JOIN users ON users.id=active.user'):
            self.drafts[u]=json.loads(state)
            self.views[u]=view
        self.join=None if db.execute('SELECT 1 FROM users WHERE admin=1').fetchone() else secrets.token_urlsafe(16)
    def link(self,code):
        return 'https://t.me/'+self.name+'?start='+code
    def say(self,u,text,rows=None,quiet=False):
        msg={'chat_id':u,'text':text,'link_preview_options':{'is_disabled':True}}
        if quiet:msg['disable_notification']=True
        if rows is not None:msg['reply_markup']=keyboard(rows)
        self.tg.call('sendMessage',**msg)
    def send(self,u,data,caption):
        return self.tg.call('sendDocument',chat_id=u,_pdf=data,caption=caption)['document']['file_id']
    def menu(self,u):
        self.views[u]='home'
        rows=([[RESUME,CANCEL]] if u in self.drafts else [])+[[NEW,SAMPLE],[PAST,SETTINGS]]
        mode='Gemini · при формировании заметки и голосовые будут переданы Google.' if self.cloud else 'Локальный режим · текст по разделам, голос при установленном Whisper.'
        self.say(u,'Отчёт по осмотру автомобиля\n\nНажмите «Новый осмотр» и сразу записывайте голосовые. Для снимков есть кнопка «Добавить фото». Готовый PDF получите только вы.\n\n'+mode+' Снимки в Gemini не передаются. Не отправляйте личные данные.',rows)
    def counts(self,d):
        voices=[v for kind,v in d['items'] if kind=='voice']
        seconds=sum(v.get('duration',0) for v in voices)
        return (f'🎙 {len(voices)}  ·  {seconds//60}:{seconds%60:02d}   |   '
                f'📷 {len(d["photos"])}   |   Текстовых заметок — {len(d["items"])-len(voices)}')
    def checkpoint(self,u):
        """Save the current view before waiting for a Telegram notification."""
        state=self.drafts[u]
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO active VALUES(?,?,?)',
                            (u,self.views.get(u,'notes'),json.dumps(state,ensure_ascii=False)))
    def breakdown(self,d):
        return '\n'.join(f'{LABELS[key]} — {n} фото' for key in PHOTO_KEYS
                         if (n:=sum(p['key']==key for p in d['photos'])))
    def picker(self,u):
        d=self.drafts[u]
        self.views[u]='photos'
        d['section']=None
        buttons=[]
        for key in PHOTO_KEYS:
            n=sum(p['key']==key for p in d['photos'])
            buttons.append('📷 '+LABELS[key]+(f' · {n}' if n else ''))
        rows=[buttons[i:i+2] for i in range(0,len(buttons),2)]
        if d['photos']:rows.append([UNDO_PHOTO])
        pending=sum(not p['key'] for p in d['photos'])
        hint=f'Выберите раздел для полученных фото ({pending}).' if pending else 'К какому разделу добавить фото?'
        self.checkpoint(u)
        self.say(u,hint+' Голосовые можно отправлять в любой момент.\n'+self.counts(d),rows+[[MORE]],quiet=True)
    def notes(self,u,extra='',quiet=False):
        self.views[u]='notes'
        d=self.drafts[u]
        parts=[extra] if extra else []
        if not d['items'] and not d['photos']:
            parts.append('Записывайте голосовые подряд или пишите текст. Можно начать с модели, года и пробега. Для снимков нажмите «Добавить фото» и выберите раздел.')
            if not self.cloud:parts.append('Начинайте фразы с названия раздела. Например «Кузов. Окрашена дверь. Двигатель. Есть подтёк».')
        parts.append(self.counts(d))
        if d['section']:parts.append('Раздел для фото — '+LABELS[d['section']])
        if d['link']:parts.append('Ссылка на фотоархив добавлена.')
        rows=[[PHOTOS,PREP],[STATUS,ALBUM]]
        if d['items']:rows.append([UNDO])
        if d.get('draft'):rows.append([CONT])
        self.checkpoint(u)
        self.say(u,'\n'.join(parts),rows+[[BACK]],quiet=quiet)
    def collect_photos(self,d):
        photos={}
        for i,p in enumerate(d['photos'],1):
            try:
                data=prepare_photo(self.tg.photo(p['file_id']))
            except (UserError,ValueError):
                raise UserError(f'Не удалось загрузить фото №{i} ({LABELS[p["key"]]}). Черновик сохранён. Повторите создание PDF или уберите фото через «К заметкам» → «Сводка осмотра».') from None
            photos.setdefault(p['key'],[]).append((data,p['caption']))
        return photos
    def add_photo(self,u,m):
        d=self.drafts[u]
        if len(d['photos'])>=MAX_PHOTOS:
            raise UserError('В PDF помещается до 30 фото. Остальные можно приложить ссылкой через «Фотоархив».')
        candidates=[p for p in m['photo'] if p.get('file_size',0)<=PHOTO_SIZE and p.get('file_id')]
        if not candidates:raise UserError('Пришлите снимок как обычную фотографию Telegram до 5 МБ.')
        best=max(candidates,key=lambda p:p.get('width',0)*p.get('height',0))
        group=m.get('media_group_id')
        previous=next((p for p in d['photos'] if group and p['group']==group),None)
        key=previous['key'] if previous else d['section']
        caption=clean(m.get('caption',''))
        if len(caption)>160:caption=caption[:159]+'…'
        d['photos'].append({'file_id':best['file_id'],'key':key,'group':group,'caption':caption})
        # A Telegram album arrives as separate messages. Keep its original section.
        if previous:return
        if not key:return self.picker(u)
        text=('Принимаю альбом. Итоговое число фото см. в сводке.' if group else 'Фото добавлено.')
        self.notes(u,text,quiet=True)
    def preview(self,u):
        self.views[u]='preview'
        d=self.drafts[u]
        summary='ЧЕРНОВИК  /  Проверьте факты и суммы\n\n'+'\n\n'.join(LABELS[k]+'\n'+v for k,v in d['draft'].items() if v)
        if d['photos']:summary+='\n\nФото в PDF\n'+self.breakdown(d)
        if d['link']:summary+='\n\nФотоархив\n'+d['link']
        for part in chunks(summary):self.say(u,part)
        self.say(u,'Проверьте текст перед созданием PDF. Изменять можно любой раздел.',[[PDF],[EDIT,ALBUM],[MORE,BACK]])
    def settings(self,u,admin,brand):
        self.views[u]='settings'
        rows=[[RENAME],[DELETE]]
        if admin:rows+=[[INVITE,STOPINV],[REVOKE]]
        self.say(u,'Подпись на отчётах — '+brand+'\nРежим — '+('Gemini' if self.cloud else 'локальная обработка')+'.\nИстория содержит последние 10 PDF этого чата. Удаление истории не удаляет сообщения Telegram.',rows+[[BACK]])
    def save(self,u,title,f):
        with self.db:
            self.db.execute('INSERT INTO reports(user,title,file) VALUES(?,?,?)',(u,title,f))
            self.db.execute('DELETE FROM reports WHERE user=? AND id NOT IN (SELECT id FROM reports WHERE user=? ORDER BY id DESC LIMIT 10)',(u,u))
    def authorize(self,u,t):
        row=self.db.execute('SELECT admin,brand FROM users WHERE id=?',(u,)).fetchone()
        if row:return row
        token=t[7:].strip() if t.startswith('/start ') else ''
        if self.join and token==self.join:
            admin=1
            self.join=None
        elif self.invite and token==self.invite[0] and time.time()<self.invite[1]:
            admin=0
            self.invite=None
        else:
            if t.startswith('/start'):self.say(u,'Это закрытый бот. Откройте персональную ссылку-приглашение.')
            return None
        with self.db:self.db.execute('INSERT INTO users VALUES(?,?,?)',(u,admin,DEFAULT_BRAND))
        return admin,DEFAULT_BRAND
    def handle(self,m):
        chat=m.get('chat',{})
        u=chat.get('id')
        if not u or chat.get('type')!='private' or m.get('from',{}).get('id')!=u:return
        t=m.get('text','').strip()
        who=self.authorize(u,t)
        if not who:return
        # A retry after a lost Telegram acknowledgement must not duplicate a recording.
        mid=m.get('message_id')
        d=self.drafts.get(u)
        if mid and d and mid in d.get('received',[]):return
        if mid and d:
            d['received']=(d.get('received',[])+[mid])[-300:]
        try:
            self.dispatch(u,m,t,who)
        finally:
            if u in self.drafts:
                self.checkpoint(u)
            elif d is not None:
                with self.db:self.db.execute('DELETE FROM active WHERE user=?',(u,))
    def dispatch(self,u,m,t,who):
        admin,brand=who
        view=self.views.get(u,'home')
        d=self.drafts.get(u)
        if t in (BACK,'/start','/menu') or t.startswith('/start '):return self.menu(u)
        if t in (CANCEL,'/cancel'):
            self.drafts.pop(u,None)
            return self.menu(u)
        if t==SAMPLE or t=='/demo':
            self.send(u,make_pdf(EXAMPLE,brand=brand,photos=demo_photos()),'Kia K5 · 2021')
            return self.menu(u)
        if t==SETTINGS:return self.settings(u,admin,brand)
        if t==NEW or t=='/new':
            if d:
                self.say(u,'Сначала завершите текущий осмотр.',[[RESUME,CANCEL],[BACK]])
                return
            self.drafts[u]={'link':'','items':[],'photos':[],'section':None,
                            'received':[m['message_id']] if m.get('message_id') else []}
            return self.notes(u,'Осмотр начат.')
        if t==PAST:
            rows=self.db.execute('SELECT id,title FROM reports WHERE user=? ORDER BY id DESC',(u,)).fetchall()
            self.views[u]='history'
            return self.say(u,'Выберите PDF.' if rows else 'Готовых отчётов пока нет.',[[f'№{i} · {title}'] for i,title in rows]+[[BACK]])
        if view=='history' and re.match(r'^№[0-9]{1,14} ·',t):
            idx=int(t.split(' ')[0][1:])
            f=self.db.execute('SELECT file FROM reports WHERE user=? AND id=?',(u,idx)).fetchone()
            if f:self.tg.call('sendDocument',chat_id=u,document=f[0])
            return
        if view=='settings':
            if t==RENAME:
                self.views[u]='rename'
                return self.say(u,'Пришлите название компании для шапки PDF, до 28 символов.',[[BACK]])
            if t==DELETE:
                self.views[u]='delete'
                return self.say(u,'Удалить ссылки на ваши PDF из истории бота?',[[CONFIRM],[BACK]])
            if admin and t==INVITE:
                self.invite=(secrets.token_urlsafe(16),time.time()+1800)
                return self.say(u,'Одноразовое приглашение на 30 минут. Перешлите только доверенному подборщику. Он получит доступ к созданию отчётов за ваш счёт, пока вы его не отключите.\n\n'+self.link(self.invite[0]))
            if admin and t==STOPINV:
                self.invite=None
                return self.say(u,'Новые подключения по ссылке закрыты.')
            if admin and t==REVOKE:
                self.views[u]='revoke'
                return self.say(u,'Закрыть доступ всем гостям и удалить их историю из бота?', [['Да, отключить гостей'],[BACK]])
        if admin and view=='revoke' and t=='Да, отключить гостей':
            self.invite=None
            with self.db:
                self.db.execute('DELETE FROM reports WHERE user IN (SELECT id FROM users WHERE admin=0)')
                self.db.execute('DELETE FROM active WHERE user IN (SELECT id FROM users WHERE admin=0)')
                self.db.execute('DELETE FROM users WHERE admin=0')
            self.drafts={k:v for k,v in self.drafts.items() if k==u}
            self.views={}
            return self.menu(u)
        if view=='delete' and t==CONFIRM:
            with self.db:self.db.execute('DELETE FROM reports WHERE user=?',(u,))
            return self.menu(u)
        if view=='rename':
            if not 1<=len(clean(t))<=28:raise UserError('Введите название от 1 до 28 знаков.')
            with self.db:self.db.execute('UPDATE users SET brand=? WHERE id=?',(clean(t),u))
            return self.settings(u,admin,clean(t))
        if not d:return self.menu(u)
        if 'voice' in m and view in ('notes','photos','archive','home','preview','summary'):
            if len(d['items'])>=20:raise UserError('В одном осмотре до 20 заметок. Сформируйте отчёт или уберите последнюю.')
            v=m['voice']
            voices=[x for k,x in d['items'] if k=='voice']+[v]
            if sum(x.get('duration',0) for x in voices)>MAX_SECONDS or sum(x.get('file_size',0) for x in voices)>TOTAL:
                raise UserError('Лимит одного отчёта — 20 минут и 12 МБ аудио. Последняя запись не добавлена.')
            d['items'].append(('voice',{k:v[k] for k in ('file_id','duration','file_size') if k in v}))
            prior=d.pop('draft',None)
            if view=='photos':return self.picker(u)
            return self.notes(u,'Добавлена запись. Сформируйте черновик заново и проверьте ручные правки.' if prior else '',quiet=True)
        if 'photo' in m and view in ('notes','photos','archive','home','preview','summary'):
            return self.add_photo(u,m)
        if t==PHOTOS:return self.picker(u)
        # A previous keyboard can remain visible during a network delay.
        # Treat its buttons as commands even if another tap already switched views.
        if view in ('notes','photos','summary'):
            if t==MORE:return self.notes(u)
            choice=t.removeprefix('📷 ').split(' · ')[0]
            key=next((k for k in PHOTO_KEYS if LABELS[k]==choice),None)
            if key and (view=='photos' or t.startswith('📷 ')):
                repeated=(d['section']==key and view=='notes')
                d['section']=key
                for p in d['photos']:
                    if not p['key']:p['key']=key
                return self.notes(u,'' if repeated else 'Отправляйте фото по одному или альбомом. Голосовые можно записывать на любую тему.',quiet=repeated)
            if t==UNDO_PHOTO and view!='photos':return self.picker(u)
            if view=='notes' and re.fullmatch(r'Убрать №[0-9]{1,2}',t):return self.notes(u)
        if t==STATUS:
            self.views[u]='summary'
            desc=[self.counts(d),self.breakdown(d)]
            rows=[]
            if d['photos']:
                desc.append('Чтобы удалить снимок, нажмите его номер. Снимки перечислены в порядке отправки.')
                buttons=[f'Убрать №{i}' for i in range(1,len(d['photos'])+1)]
                rows=[buttons[i:i+3] for i in range(0,len(buttons),3)]
                for i,p in enumerate(d['photos'],1):
                    desc.append(f'№{i} · '+LABELS.get(p['key'],'Выберите раздел')+(' · '+p['caption'][:45] if p['caption'] else ''))
            desc.append('До 20 заметок, 20 минут и 12 МБ аудио, 30 фото. Полный архив можно приложить ссылкой.')
            return self.say(u,'\n'.join(x for x in desc if x),[[MORE,PHOTOS]]+rows)
        if view=='summary' and re.fullmatch(r'Убрать №[0-9]{1,2}',t):
            i=int(t.split('№')[1])
            if 1<=i<=len(d['photos']):d['photos'].pop(i-1)
            return self.notes(u)
        if view in ('photos','summary'):
            if t==UNDO_PHOTO:
                if d['photos']:d['photos'].pop()
                return self.picker(u)
            if t not in (PREP,ALBUM,RESUME):
                raise UserError('Выберите действие на клавиатуре или нажмите «К заметкам».')
        if t==RESUME or (t==CONT and view=='notes'):
            return self.preview(u) if d.get('draft') else self.notes(u)
        if t==ALBUM:
            self.views[u]='archive'
            return self.say(u,'Введите новую ссылку. «Без ссылки» уберёт фотоархив из PDF.',[[SKIP],[BACK]])
        if view=='archive' or (view=='notes' and t==SKIP):
            if t!=SKIP and not album(t):raise UserError('Нужна HTTPS-ссылка на папку фотосервиса. Для продолжения можно нажать «Без ссылки».')
            d['link']='' if t==SKIP else t
            return self.preview(u) if d.get('draft') else self.notes(u)
        if view=='preview':
            if t==PDF:
                if any(not p['key'] for p in d['photos']):return self.picker(u)
                if d['photos']:self.say(u,'Собираю PDF с фотографиями. Дождитесь готового файла.')
                data=make_pdf(d['draft'],d['link'],brand,photos=self.collect_photos(d))
                f=self.send(u,data,'Готовый отчёт об осмотре')
                title=d['draft']['car'] or 'Осмотр'
                self.save(u,title,f)
                del self.drafts[u]
                return self.menu(u)
            if t==EDIT:
                self.views[u]='pick'
                names=list(LABELS.values())
                return self.say(u,'Какой раздел исправить или добавить?',[[n] for n in names]+[[CONT]])
            if t==MORE:return self.notes(u,'При повторном формировании черновик будет составлен заново по исходным заметкам. Ручные правки в него не переносятся.')
            return self.preview(u)
        if view in ('pick','edit') and t==CONT:return self.preview(u)
        if view=='pick':
            k=next((k for k,v in LABELS.items() if v==t),None)
            if not k:raise UserError('Нажмите кнопку с названием раздела.')
            d['edit']=k
            self.views[u]='edit'
            return self.say(u,t+'\n'+(d['draft'][k] or 'Пока пусто')+f'\n\nПришлите новый текст (до {LIMITS[k]} знаков) или «-», чтобы очистить.',[[CONT]])
        if view=='edit':
            k=d['edit']
            if not clean(t) or len(clean(t))>LIMITS[k]:raise UserError('Нужен текст до '+str(LIMITS[k])+' знаков.')
            d['draft'][k]='' if t=='-' else clean(t)
            return self.preview(u)
        if view not in ('notes','photos','summary'):return self.menu(u)
        if t==UNDO:
            if d['items']:d['items'].pop()
            d.pop('draft',None)
            return self.notes(u)
        if t==PREP:
            if any(not p['key'] for p in d['photos']):return self.picker(u)
            if not d['items']:
                if not d['photos']:return self.notes(u,'Сначала добавьте запись, текст или фото.')
                d['draft']=dict.fromkeys(LABELS,'')
                return self.preview(u)
            self.say(u,'Готовлю черновик. Это может занять несколько минут.')
            items=[(kind,self.tg.voice(x['file_id']) if kind=='voice' else x) for kind,x in d['items']]
            if sum(len(x) for k,x in items if k=='voice')>TOTAL:raise UserError('Общий размер аудио выше 12 МБ.')
            d['draft']=self.analyze(items)
            return self.preview(u)
        if len(d['items'])>=20:raise UserError('В одном осмотре до 20 заметок. Сформируйте отчёт или уберите последнюю.')
        if t:
            if album(t):
                d['link']=t
                return self.notes(u)
            if re.search(r'(https?://|www\.)',t,re.I):raise UserError('Отправьте ссылку на фотоархив отдельно от заметок.')
            if len(t)+sum(len(x) for k,x in d['items'] if k=='text')>12000:raise UserError('Лимит заметок — 12 000 знаков.')
            d['items'].append(('text',t))
        else:
            raise UserError('Пришлите голосовое, текст или обычное фото Telegram. Файлы как документы не поддерживаются.')
        d.pop('draft',None)
        self.notes(u)

def run():
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(errors='replace')
    print('Автоподбор • Локальный запуск. Секреты при вставке не отображаются.')
    token=(os.getenv('TELEGRAM_BOT_TOKEN') or getpass.getpass('Введите токен BotFather и нажмите Enter: ')).strip()
    if not re.fullmatch(r'\d{5,18}:[a-zA-Z0-9_-]{20,100}',token):
        raise SystemExit('Проверьте токен Telegram. Нужна вся строка с цифрами до двоеточия.')
    key=os.getenv('GEMINI_API_KEY','').strip()
    if not key and os.getenv('LOCAL_ONLY')!='1':
        key=getpass.getpass('Введите ключ Gemini API или оставьте поле пустым для локального режима: ').strip()
    if os.getenv('LOCAL_ONLY')=='1':key=''
    model=os.getenv('GEMINI_MODEL','gemini-3.1-flash-lite')
    if not key:print('Локальный режим. Голосовые требуют faster-whisper, текст и демо доступны сразу.')
    else:print('Выбран Gemini. Доступ к модели проверяется при создании первого черновика.')
    with httpx.Client(timeout=45,follow_redirects=False) as client:
        tg=Telegram(client,token)
        me=tg.call('getMe')
        if tg.call('getWebhookInfo').get('url'):
            raise SystemExit('У бота уже настроен webhook. Используйте отдельного бота. Настройки не изменены.')
        store=BASE/'private'
        store.mkdir(mode=0o700,exist_ok=True)
        db=sqlite3.connect(store/(str(me['id'])+'.sqlite3'))
        def analyze(items):
            return cloud_report(items,client,key,model) if key else local_report(items)
        bot=Bot(tg,me['username'],db,analyze,bool(key))
        if bot.join:
            print('Откройте в своём Telegram ссылку и нажмите «Запустить». Это вход владельца. Не пересылайте!\n'+bot.link(bot.join))
        else:print('Откройте https://t.me/'+me['username']+' и нажмите /start.')
        print('Бот работает, пока это окно открыто. Для выхода нажмите Ctrl+C.',flush=True)
        row=db.execute("SELECT val FROM meta WHERE key='offset'").fetchone()
        offset=row[0] if row else 0
        while True:
            try:updates=tg.call('getUpdates',offset=offset,timeout=25,allowed_updates=['message'])
            except UserError as e:
                print(e,'Повтор через 5 секунд.')
                time.sleep(5)
                continue
            for update in updates:
                m=update.get('message') or {}
                try:
                    if m:bot.handle(m)
                except Exception as e:
                    # Do not log request URLs, keys, message text or raw provider exceptions.
                    print('Ошибка обработки:',type(e).__name__)
                    uid=m.get('chat',{}).get('id')
                    if uid:
                        try:bot.say(uid,str(e) if isinstance(e,UserError) else 'Не удалось обработать сообщение. Попробуйте /menu.')
                        except Exception:pass
                offset=update['update_id']+1
                with db:db.execute("INSERT OR REPLACE INTO meta VALUES('offset',?)",(offset,))

if __name__=='__main__':
    try:run()
    except UserError as e:sys.exit(str(e))
    except (KeyboardInterrupt,EOFError):print('Бот остановлен.')
    except Exception as e:sys.exit('Не удалось запустить бота. Тип ошибки: '+type(e).__name__+'. Не публикуйте ключи.')
