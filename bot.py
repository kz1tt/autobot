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
from report import LABELS, LIMITS, EXAMPLE, clean, album, make_pdf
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
    def voice(self,file_id):
        f=self.call('getFile',file_id=file_id)
        if f.get('file_size',0)>TOTAL:raise UserError('Файл слишком большой.')
        try:
            b=bytearray()
            with self.client.stream('GET','https://api.telegram.org/file/bot'+self.token+'/'+f['file_path'],timeout=60) as r:
                r.raise_for_status()
                for part in r.iter_bytes(65536):
                    b.extend(part)
                    if len(b)>TOTAL:raise UserError('Слишком длинная запись.')
            if not b.startswith(b'OggS'):raise UserError('Нужно обычное голосовое Telegram в формате OGG.')
            return bytes(b)
        except (httpx.HTTPError,KeyError):
            raise UserError('Не удалось получить запись из Telegram. Отправьте голосовое ещё раз.') from None

class Bot:
    def __init__(self,tg,name,db,analyze,cloud):
        self.tg,self.name,self.db,self.analyze,self.cloud=tg,name,db,analyze,cloud
        self.drafts={}
        self.views={}
        self.invite=None
        self.db.executescript('''CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,admin INTEGER,brand TEXT);
        CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY,user INTEGER,title TEXT,file TEXT);
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, val INTEGER);
        PRAGMA secure_delete=ON;''')
        self.join=None if db.execute('SELECT 1 FROM users WHERE admin=1').fetchone() else secrets.token_urlsafe(16)
    def link(self,code):
        return 'https://t.me/'+self.name+'?start='+code
    def say(self,u,text,rows=None):
        msg={'chat_id':u,'text':text,'link_preview_options':{'is_disabled':True}}
        if rows is not None:msg['reply_markup']=keyboard(rows)
        self.tg.call('sendMessage',**msg)
    def send(self,u,data,caption):
        return self.tg.call('sendDocument',chat_id=u,_pdf=data,caption=caption)['document']['file_id']
    def menu(self,u):
        self.views[u]='home'
        rows=([[RESUME,CANCEL]] if u in self.drafts else [])+[[NEW,SAMPLE],[PAST,SETTINGS]]
        mode='Gemini · при формировании заметки и голосовые будут переданы Google.' if self.cloud else 'Локальный режим · текст по разделам, голос при установленном Whisper.'
        self.say(u,'Отчёт по осмотру автомобиля\n\nДобавьте ссылку на папку, запишите голосовое и проверьте черновик. Клиенту вы сами перешлёте готовый PDF.\n\n'+mode+' Папку с фото бот не скачивает. Не отправляйте личные данные.',rows)
    def notes(self,u,extra=''):
        self.views[u]='notes'
        d=self.drafts[u]
        n=len(d['items'])
        hint='Пришлите голосовые или текст. Можно несколькими сообщениями. Укажите модель, год, пробег, цену, замечания и свой вывод.'
        if not self.cloud:
            hint='Начинайте отдельные фразы с названий разделов. Например «Автомобиль Kia K5. Пробег 83 400 км. Кузов. Окрашена дверь. Вывод. Нужен подъёмник».'
        self.say(u,(extra+'\n' if extra else '')+('Заметок — '+str(n)+'. Добавьте ещё или сформируйте черновик.' if n else hint)+'\nФотоархив '+('добавлен.' if d['link'] else 'не указан.'),
                ([[PREP],[UNDO]] if n else [])+([[CONT]] if d.get('draft') else [])+[[ALBUM,BACK]])
    def preview(self,u):
        self.views[u]='preview'
        d=self.drafts[u]
        summary='ЧЕРНОВИК  /  Проверьте факты и суммы\n\n'+'\n\n'.join(LABELS[k]+'\n'+v for k,v in d['draft'].items() if v)
        summary+='\n\nФотоархив\n'+(d['link'] or 'Без ссылки')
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
        with self.db:self.db.execute('INSERT INTO users VALUES(?,?,?)',(u,admin,'Автоподбор'))
        return admin,'Автоподбор'
    def handle(self,m):
        chat=m.get('chat',{})
        u=chat.get('id')
        if not u or chat.get('type')!='private' or m.get('from',{}).get('id')!=u:return
        t=m.get('text','').strip()
        who=self.authorize(u,t)
        if not who:return
        admin,brand=who
        view=self.views.get(u,'home')
        d=self.drafts.get(u)
        if t in (BACK,'/start','/menu') or t.startswith('/start '):return self.menu(u)
        if t in (CANCEL,'/cancel'):
            self.drafts.pop(u,None)
            return self.menu(u)
        if t==SAMPLE or t=='/demo':
            self.send(u,make_pdf(EXAMPLE,brand=brand,demo=True),'Пример оформления. Все данные вымышлены.')
            return self.menu(u)
        if t==SETTINGS:return self.settings(u,admin,brand)
        if t==NEW or t=='/new':
            if d:
                self.say(u,'Сначала завершите текущий осмотр.',[[RESUME,CANCEL],[BACK]])
                return
            self.drafts[u]={'link':'','items':[]}
            self.views[u]='archive'
            return self.say(u,'Отправьте ссылку на папку с фотографиями (Яндекс Диск, Google Диск, Облако Mail и другие) или пропустите этот шаг.',[[SKIP],[BACK]])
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
        if t==RESUME or (t==CONT and view=='notes'):
            return self.preview(u) if d.get('draft') else self.notes(u)
        if t==ALBUM:
            self.views[u]='archive'
            return self.say(u,'Введите новую ссылку. «Без ссылки» уберёт фотоархив из PDF.',[[SKIP],[BACK]])
        if view=='archive':
            if t!=SKIP and not album(t):raise UserError('Нужна HTTPS-ссылка на папку фотосервиса. Для продолжения можно нажать «Без ссылки».')
            d['link']='' if t==SKIP else t
            return self.preview(u) if d.get('draft') else self.notes(u)
        if view=='preview':
            if t==PDF:
                data=make_pdf(d['draft'],d['link'],brand)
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
        if view!='notes':return self.menu(u)
        if t==UNDO:
            if d['items']:d['items'].pop()
            d.pop('draft',None)
            return self.notes(u)
        if t==PREP:
            if not d['items']:return self.notes(u)
            self.say(u,'Готовлю черновик. Это может занять несколько минут.')
            items=[(kind,self.tg.voice(x['file_id']) if kind=='voice' else x) for kind,x in d['items']]
            if sum(len(x) for k,x in items if k=='voice')>TOTAL:raise UserError('Общий размер аудио выше 12 МБ.')
            d['draft']=self.analyze(items)
            return self.preview(u)
        if len(d['items'])>=20:raise UserError('В одном осмотре до 20 заметок. Сформируйте отчёт или уберите последнюю.')
        if 'voice' in m:
            v=m['voice']
            voices=[x for k,x in d['items'] if k=='voice']+[v]
            if sum(x.get('duration',0) for x in voices)>MAX_SECONDS or sum(x.get('file_size',0) for x in voices)>TOTAL:
                raise UserError('Лимит одного отчёта — 20 минут и 12 МБ аудио.')
            d['items'].append(('voice',v))
        elif t:
            if album(t):
                d['link']=t
                return self.notes(u)
            if re.search(r'(https?://|www\.)',t,re.I):raise UserError('Отправьте ссылку на фотоархив отдельно от заметок.')
            if len(t)+sum(len(x) for k,x in d['items'] if k=='text')>12000:raise UserError('Лимит заметок — 12 000 знаков.')
            d['items'].append(('text',t))
        else:
            raise UserError('Нужен текст или голосовое сообщение. Добавьте фотографии ссылкой на папку.')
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
