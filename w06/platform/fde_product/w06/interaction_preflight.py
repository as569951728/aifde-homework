"""Read-only direct official checks before a new interaction permit is created."""
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
from html.parser import HTMLParser
from pathlib import Path
from urllib import request,error
import hashlib,json,ssl
from ..models import NoRedirect,ModelError
from .egress import check_environment,require,private_write,encoded,MODEL,sha

PRICE_URL='https://api-docs.deepseek.com/zh-cn/quick_start/pricing/'
class Tables(HTMLParser):
    def __init__(self):super().__init__();self.tables=[];self.table=None;self.row=None;self.cell=None
    def handle_starttag(self,tag,attrs):
        if tag=='table':self.table=[]
        elif tag=='tr' and self.table is not None:self.row=[]
        elif tag in ('td','th') and self.row is not None:self.cell=[]
    def handle_data(self,data):
        if self.cell is not None:self.cell.append(data)
    def handle_endtag(self,tag):
        if tag in ('td','th') and self.cell is not None:self.row.append(''.join(self.cell).strip());self.cell=None
        elif tag=='tr' and self.row is not None:self.table.append(self.row);self.row=None
        elif tag=='table' and self.table is not None:self.tables.append(self.table);self.table=None

def parse_price(html):
    p=Tables();p.feed(html)
    tables=[t for t in p.tables if t and any('deepseek-flash' in c for c in t[0])]
    require(len(tables)==1,'W06_INTERACTION_PRICE_UNRECOGNIZED');rows=tables[0];peak=[]
    for row in rows:
        for i,c in enumerate(row):
            if c.strip()=='高峰时段' and i+1<len(row):
                try:peak.append(Decimal(row[i+1].replace('元','').strip()))
                except InvalidOperation:raise ModelError('W06_INTERACTION_PRICE_UNRECOGNIZED') from None
    require(peak==[Decimal('0.04'),Decimal('2'),Decimal('8')] and any('上下文长度' in r[0] and '1M' in ''.join(r[1:]) for r in rows if r),'W06_INTERACTION_PRICE_CHANGED')
    return {'source':PRICE_URL,'checked_at':datetime.now(timezone.utc).isoformat(),'model':MODEL,'input_cny_per_million':2,'output_cny_per_million':8,'context_window_tokens':1048576,'html_sha256':hashlib.sha256(html.encode()).hexdigest(),'basis':'official RMB peak ceiling; actual supplier charge separate'}

def official_get(path,key=None):
    check_environment();allowed={'/models','/user/balance',PRICE_URL};require(path in allowed,'W06_PREFLIGHT_ENDPOINT')
    url=path if path==PRICE_URL else 'https://api.deepseek.com'+path
    headers={'Accept':'text/html' if path==PRICE_URL else 'application/json','User-Agent':'W06-local-interaction/1'}
    if key is not None:headers['Authorization']='Bearer '+key
    opener=request.build_opener(request.ProxyHandler({}),NoRedirect(),request.HTTPSHandler(context=ssl.create_default_context()))
    try:
        with opener.open(request.Request(url,headers=headers),timeout=15) as res:
            raw=res.read(2_000_001);require(res.status==200 and len(raw)<=2_000_000,'W06_PREFLIGHT_RESPONSE')
    except error.HTTPError as exc:raise ModelError('W06_PREFLIGHT_AUTH_FAILED' if exc.code in (401,403) else 'W06_PREFLIGHT_HTTP_FAILED') from None
    except (OSError,error.URLError):raise ModelError('W06_PREFLIGHT_DIRECT_NETWORK_FAILED') from None
    return raw.decode('utf-8')

def preflight(home,offline_evidence,folder,key):
    require(isinstance(key,str) and bool(key.strip()) and '\n' not in key and '\r' not in key,'W06_CREDENTIAL_REQUIRED')
    home=Path(home);root=home.parents[1];manifest=json.loads((root/'source-manifest.json').read_text());offline=Path(offline_evidence).resolve(strict=True)
    require(not offline.is_symlink(),'W06_INTERACTION_OFFLINE_REQUIRED')
    proof=json.loads(offline.read_text());require(proof.get('schema')=='w06-interaction-offline-1' and proof.get('decision')=='passed' and proof.get('candidate_sha256')==manifest['candidate_sha256'],'W06_INTERACTION_OFFLINE_REQUIRED')
    prices=parse_price(official_get(PRICE_URL));price=Path(folder)/'official-price.json';private_write(price,encoded(prices))
    models=json.loads(official_get('/models',key));require(any(r.get('id')==MODEL for r in models.get('data',[])),'W06_PREFLIGHT_MODEL_MISSING')
    balance=json.loads(official_get('/user/balance',key))
    require(balance.get('is_available') is True and any(r.get('currency')=='CNY' and Decimal(str(r.get('total_balance','0')))>=Decimal('2.23') for r in balance.get('balance_infos',[])),'W06_PREFLIGHT_BALANCE_INSUFFICIENT')
    admission={'checked_at':datetime.now(timezone.utc).isoformat(),'candidate_sha256':manifest['candidate_sha256'],'offline_evidence':str(offline),'offline_sha256':sha(offline),'price_evidence':str(price.resolve()),'price_sha256':sha(price),'official_auth':True,'direct_https':True,'balance_available':True,'model_available':True}
    private_write(Path(folder)/'admission.json',encoded(admission));return admission
