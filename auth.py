"""Local accounts created by an administrator, password hashes and revocable sessions."""
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
import runtime
from http.cookies import SimpleCookie, CookieError
from import_catalog import DATA, save

LOCK = threading.RLock()
ITERATIONS = 600000
SESSION_SECONDS = 12 * 3600
ATTEMPTS = {}
COOKIE = 'nashr_session'


def store():
    p=DATA/'accounts.json'
    return json.loads(p.read_text()) if p.exists() else {'users':[], 'sessions':{}}


def public(u):return {k:u[k] for k in ('id','username','name','role','active')}
def password_hash(password,salt):
    return hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),ITERATIONS).hex()


def throttle(ip):
    now=time.time()
    for key in list(ATTEMPTS):
        ATTEMPTS[key]=[t for t in ATTEMPTS[key] if now-t<900]
        if not ATTEMPTS[key]:del ATTEMPTS[key]
    if ip not in ATTEMPTS and len(ATTEMPTS)>=10000:
        raise RuntimeError('Juda ko‘p urinish. Keyinroq urinib ko‘ring.')
    times=ATTEMPTS.get(ip,[])
    if len(times)>=10:raise RuntimeError('Juda ko‘p urinish. 15 daqiqadan keyin qayta urinib ko‘ring.')
    ATTEMPTS[ip]=times+[now]


def token_from_cookie(header):
    try:
        c=SimpleCookie();c.load(header or '')
        return c[COOKIE].value if COOKIE in c else ''
    except CookieError:return ''


def cookie(token='',clear=False):
    secure = '; Secure' if runtime.public_origin() else ''
    return f'{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={0 if clear else SESSION_SECONDS}{secure}'


def current(header):
    token=token_from_cookie(header)
    if not token:return None
    with LOCK:
        s=store();session=s['sessions'].get(hashlib.sha256(token.encode()).hexdigest())
        if not session or session['expires']<=time.time():return None
        return next((public(u) for u in s['users'] if u['id']==session['userId'] and u['active']),None)


def session(s,user):
    token=secrets.token_urlsafe(32)
    s['sessions']={k:v for k,v in s['sessions'].items() if v['expires']>time.time()}
    s['sessions'][hashlib.sha256(token.encode()).hexdigest()]={'userId':user['id'],'expires':time.time()+SESSION_SECONDS}
    return token


USERNAME=re.compile(r'[a-z0-9_@.+-]{3,254}')
ROLES=('member','admin')


def clean_text(value,limit):
    """Plain single-line text: no control characters, angle brackets or quotes."""
    if not isinstance(value,str):return None
    value=value.strip()
    if not 1<=len(value)<=limit or any(ord(c)<32 or ord(c)==127 or c in '<>"\'`' for c in value):return None
    return value


def new_user(s,body,role):
    username=body.get('username','');name=clean_text(body.get('name',''),100);password=body.get('password','')
    if not isinstance(username,str) or not USERNAME.fullmatch(username.strip().lower()):
        raise ValueError('Login yoki email: 3–254 belgi, lotin harflari, raqamlar va @ . + - _.')
    if not name:raise ValueError('Ism: 1–100 belgi, < > " \' ` belgilarisiz.')
    if not isinstance(password,str) or not 8<=len(password)<=128:raise ValueError('Parol 8–128 belgidan iborat bo‘lsin.')
    username=username.strip().lower()
    if any(u['username']==username for u in s['users']):raise ValueError('Bu login band.')
    salt=secrets.token_hex(16)
    u={'id':secrets.token_hex(16),'username':username,'name':name,'salt':salt,
        'passwordHash':password_hash(password,salt),'role':role,'active':True}
    s['users'].append(u)
    return u


def create_user(actor,body):
    """Only an administrator adds accounts; there is no public registration."""
    if not actor or actor['role']!='admin':raise PermissionError('Faqat administrator uchun.')
    role=body.get('role','member')
    if role not in ROLES:raise ValueError('Rol noto‘g‘ri.')
    with LOCK:
        s=store();u=new_user(s,body,role);save('accounts.json',s)
    return {'user':public(u),'users':users(actor)}


def login(body,ip):
    with LOCK:
        throttle(ip)
        username=body.get('username','');password=body.get('password','')
        if not isinstance(username,str) or not isinstance(password,str) or not USERNAME.fullmatch(username.strip().lower()) or len(password)>128:
            raise ValueError('Login yoki parol noto‘g‘ri.')
        s=store();u=next((u for u in s['users'] if u['username']==username.strip().lower()),None)
        salt=u['salt'] if u else '00'*16
        hashed=password_hash(password,salt)
        if not u or not hmac.compare_digest(hashed,u['passwordHash']):raise ValueError('Login yoki parol noto‘g‘ri.')
        if not u['active']:raise PermissionError('Hisob administrator tasdig‘ini kutmoqda yoki o‘chirilgan.')
        token=session(s,u);save('accounts.json',s)
        ATTEMPTS.pop(ip,None)
        return {'user':public(u)},token


def logout(header):
    with LOCK:
        s=store();token=token_from_cookie(header)
        s['sessions'].pop(hashlib.sha256(token.encode()).hexdigest(),None);save('accounts.json',s)


def users(actor):
    if not actor or actor['role']!='admin':raise PermissionError('Faqat administrator uchun.')
    with LOCK:return [public(u) for u in store()['users']]


def approve(actor,body):
    if not actor or actor['role']!='admin':raise PermissionError('Faqat administrator uchun.')
    if type(body.get('active')) is not bool:raise ValueError('Hisob holati noto‘g‘ri.')
    with LOCK:
        s=store();u=next((u for u in s['users'] if u['id']==body.get('id')),None)
        if not u or u['role']=='admin':raise ValueError('Bu hisobni o‘zgartirib bo‘lmaydi.')
        u['active']=body['active']
        if not u['active']:s['sessions']={k:v for k,v in s['sessions'].items() if v['userId']!=u['id']}
        save('accounts.json',s);return {'users':users(actor)}


def delete_user(actor,body):
    """Remove an account and its sessions. An administrator cannot delete themself or the last administrator."""
    if not actor or actor['role']!='admin':raise PermissionError('Faqat administrator uchun.')
    target=body.get('id')
    if not isinstance(target,str):raise ValueError('Hisob topilmadi.')
    with LOCK:
        s=store();u=next((u for u in s['users'] if u['id']==target),None)
        if not u:raise ValueError('Hisob topilmadi.')
        if u['id']==actor['id']:raise ValueError('O‘z hisobingizni o‘chirib bo‘lmaydi.')
        if u['role']=='admin' and sum(x['role']=='admin' for x in s['users'])<=1:raise ValueError('Oxirgi administratorni o‘chirib bo‘lmaydi.')
        s['users']=[x for x in s['users'] if x['id']!=u['id']]
        s['sessions']={k:v for k,v in s['sessions'].items() if v.get('userId')!=u['id']}
        save('accounts.json',s)
    return {'users':users(actor)}
