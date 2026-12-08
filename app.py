"""CourtFlow: role-secured court case tracker prototype."""
from __future__ import annotations
import csv,hashlib,hmac,io,json,os,sqlite3,textwrap,time,uuid,warnings,secrets,logging,smtplib,ssl,re,zipfile,mimetypes
from email.message import EmailMessage
import urllib.error,urllib.request
warnings.filterwarnings('ignore',message='.*parameter "ln" is deprecated.*')
from datetime import date,datetime,time as datetime_time,timedelta,timezone
from functools import wraps
from pathlib import Path
from flask import Flask,Response,jsonify,render_template,request,send_from_directory,stream_with_context
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash,generate_password_hash
from werkzeug.utils import secure_filename
import jwt as pyjwt

def load_env():
 for env_path in (Path(__file__).parent/'.env',):
  if not env_path.exists():continue
  for line in env_path.read_text(encoding='utf-8').splitlines():
   line=line.strip()
   if not line or line.startswith('#') or '=' not in line:continue
   key,value=line.split('=',1)
   value=value.strip().strip(chr(34)).strip(chr(39))
   os.environ.setdefault(key.strip(),value)
load_env()

BASE=Path(__file__).parent; DB=Path(os.environ.get('COURTFLOW_DB_PATH') or str(BASE/'courtflow.db')); UPLOADS=Path(os.environ.get('COURTFLOW_UPLOAD_DIR') or str(BASE/'uploads')); SECRET=os.environ.get('JWT_SECRET'); DATABASE_URL=os.environ.get('DATABASE_URL',''); DB_DIALECT=('postgres' if DATABASE_URL.startswith(('postgres://','postgresql://')) else ('mysql' if DATABASE_URL.startswith(('mysql://','mysql+pymysql://')) else 'sqlite')); PRODUCTION=os.environ.get('COURTFLOW_ENV','').lower()=='production'; SUPABASE_URL=os.environ.get('SUPABASE_URL','').rstrip('/'); SUPABASE_SERVICE_ROLE_KEY=os.environ.get('SUPABASE_SERVICE_ROLE_KEY',''); SUPABASE_STORAGE_BUCKET=os.environ.get('SUPABASE_STORAGE_BUCKET','courtflow-documents'); STORAGE_ENABLED=bool(SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY); ALLOWED={'pdf','doc','docx','jpg','jpeg','png'}
if not SECRET or len(SECRET)<32: raise RuntimeError('JWT_SECRET must be set to at least 32 characters in the environment before CourtFlow starts.')
if PRODUCTION and DB_DIALECT=='sqlite' and os.environ.get('COURTFLOW_ALLOW_SQLITE_PRODUCTION')!='1': raise RuntimeError('Production requires Supabase/PostgreSQL or MySQL. SQLite is allowed only with an explicitly configured persistent disk.')
class StructuredLogFormatter(logging.Formatter):
 def format(self,record):
  entry={'timestamp':datetime.now(timezone.utc).isoformat(),'level':record.levelname,'logger':record.name,'message':record.getMessage()}
  if record.exc_info:entry['exception_type']=record.exc_info[0].__name__
  return json.dumps(entry,ensure_ascii=False)
logging.basicConfig(level=os.environ.get('LOG_LEVEL','INFO'))
for _handler in logging.getLogger().handlers:_handler.setFormatter(StructuredLogFormatter())
app=Flask(__name__); app.config['MAX_CONTENT_LENGTH']=10*1024*1024
@app.after_request
def security_headers(response):
 response.headers.setdefault('X-Content-Type-Options','nosniff');response.headers.setdefault('X-Frame-Options','DENY');response.headers.setdefault('Referrer-Policy','strict-origin-when-cross-origin');response.headers.setdefault('Permissions-Policy','camera=(), microphone=(), geolocation=()');response.headers.setdefault('Cross-Origin-Resource-Policy','same-origin');response.headers.setdefault('Strict-Transport-Security','max-age=31536000');response.headers.setdefault('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'");return response
OTP_TTL_SECONDS=300
OTP_TTL=300
CASE_STATUSES={'Filed','Registered','Pending','Under Hearing','Evidence','Arguments','Reserved for Judgment','Disposed','Withdrawn','Closed','Settled'}
TERMINAL_CASE_STATUSES={'Disposed','Withdrawn','Closed','Settled'}
CASE_TRANSITIONS={'Filed':{'Registered','Pending','Withdrawn','Settled','Closed'},'Registered':{'Pending','Under Hearing','Withdrawn','Closed'},'Pending':{'Under Hearing','Evidence','Arguments','Withdrawn','Settled','Closed'},'Under Hearing':{'Evidence','Arguments','Reserved for Judgment','Disposed','Withdrawn','Settled','Closed'},'Evidence':{'Under Hearing','Arguments','Reserved for Judgment','Disposed','Withdrawn','Settled','Closed'},'Arguments':{'Under Hearing','Reserved for Judgment','Disposed','Withdrawn','Settled','Closed'},'Reserved for Judgment':{'Disposed','Withdrawn','Settled','Closed'}}
EMAIL_RE=re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
AI_DISCLAIMER='AI-generated information is provided for informational purposes only and does not constitute legal advice. Always refer to official court records and your lawyer for guidance.'
def utc_today(): return datetime.now(timezone.utc).date()
def now(): return datetime.now(timezone.utc).replace(tzinfo=None).strftime('%Y-%m-%d %H:%M:%S')
# --- Paginated PDF writer with system Unicode font support where available. ---
def _pdf_esc(s): return str(s).replace('\\','\\\\').replace('(','\\(').replace(')','\\)')
def _pdf_wrap(text,width=95):
 out=[]
 for para in str(text).split('\n'):
  out.extend(textwrap.wrap(para,width=width) or [''])
 return out
def simple_pdf(builder):
 """Render builder(emit) output into a wrapped, paginated PDF with page numbers."""
 from reportlab.lib import colors
 from reportlab.lib.enums import TA_LEFT
 from reportlab.lib.pagesizes import letter
 from reportlab.lib.styles import ParagraphStyle
 from reportlab.pdfbase import pdfmetrics
 from reportlab.pdfbase.ttfonts import TTFont
 from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
 from reportlab.lib.units import inch
 from xml.sax.saxutils import escape
 ops=[]
 def emit(text='',font='F1',size=11,color=None,gap=None,indent=0,table_rows=None):
  if table_rows is not None:
   ops.append(('__TABLE__',table_rows,size,color,gap,indent))
  else:
   ops.append((str(text),font,size,color,gap,indent))
 builder(emit)
 fonts={'F1':'Helvetica','F2':'Helvetica-Bold','F3':'Helvetica-Oblique'}
 script_fonts={}
 for script,name,path in [('deva','CourtFlowDevanagari','/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf'),('telugu','CourtFlowTelugu','/usr/share/fonts/truetype/noto/NotoSansTelugu-Regular.ttf')]:
  if Path(path).is_file():
   try:pdfmetrics.registerFont(TTFont(name,path));script_fonts[script]=name
   except Exception:pass
 for script,name,path in [('deva','CourtFlowDevanagari','C:/Windows/Fonts/Nirmala.ttf'),('deva','CourtFlowDevanagari','C:/Windows/Fonts/mangal.ttf'),('telugu','CourtFlowTelugu','C:/Windows/Fonts/Nirmala.ttf'),('telugu','CourtFlowTelugu','C:/Windows/Fonts/gautami.ttf')]:
  if script not in script_fonts and Path(path).is_file():
   try:pdfmetrics.registerFont(TTFont(name,path));script_fonts[script]=name
   except Exception:pass
 candidates=[('Nirmala','C:/Windows/Fonts/Nirmala.ttf','C:/Windows/Fonts/Nirmala.ttf','C:/Windows/Fonts/Nirmala.ttf'),('CourtFlowUnicode','C:/Windows/Fonts/arial.ttf','C:/Windows/Fonts/arialbd.ttf','C:/Windows/Fonts/ariali.ttf'),('DejaVu','/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf','/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf','/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf'),('Noto','/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf','/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf','/usr/share/fonts/truetype/noto/NotoSans-Italic.ttf')]
 for name,regular,bold,italic in candidates:
  if Path(regular).is_file():
   try:
    pdfmetrics.registerFont(TTFont(name,regular));fonts['F1']=name
    if Path(bold).is_file():pdfmetrics.registerFont(TTFont(name+'Bold',bold));fonts['F2']=name+'Bold'
    else:fonts['F2']=name
    if Path(italic).is_file():pdfmetrics.registerFont(TTFont(name+'Italic',italic));fonts['F3']=name+'Italic'
    else:fonts['F3']=name
   except Exception:pass
   break
 def _render_markup(val):
  rendered=escape(str(val)).replace('\n','<br/>')
  if 'deva' in script_fonts:rendered=re.sub(r'([\u0900-\u097f]+)',lambda m:f'<font name="{script_fonts["deva"]}">{m.group(1)}</font>',rendered)
  if 'telugu' in script_fonts:rendered=re.sub(r'([\u0c00-\u0c7f]+)',lambda m:f'<font name="{script_fonts["telugu"]}">{m.group(1)}</font>',rendered)
  return rendered
 buffer=io.BytesIO()
 doc=SimpleDocTemplate(buffer,pagesize=letter,rightMargin=.65*inch,leftMargin=.65*inch,topMargin=.65*inch,bottomMargin=.65*inch,title='CourtFlow Case Summary',author='CourtFlow')
 story=[]
 for text,font,size,color,gap,indent in ops:
  if text=='__TABLE__':
   label_style=ParagraphStyle('cf_lbl',fontName=fonts.get('F2','Helvetica-Bold'),fontSize=10,leading=14,textColor=colors.HexColor('#4a5568'))
   val_style=ParagraphStyle('cf_val',fontName=fonts.get('F1','Helvetica'),fontSize=10.5,leading=14,textColor=colors.HexColor('#172238'))
   tdata=[[Paragraph(_render_markup(f'{lbl}:'),label_style),Paragraph(_render_markup(val),val_style)] for lbl,val in font]
   tbl=Table(tdata,colWidths=[1.55*inch,5.65*inch])
   tbl.setStyle(TableStyle([
    ('VALIGN',(0,0),(-1,-1),'TOP'),
    ('LEFTPADDING',(0,0),(-1,-1),8),
    ('RIGHTPADDING',(0,0),(-1,-1),8),
    ('TOPPADDING',(0,0),(-1,-1),5),
    ('BOTTOMPADDING',(0,0),(-1,-1),5),
    ('LINEBELOW',(0,0),(-1,-1),0.5,colors.HexColor('#e2e8f0')),
    ('ROWBACKGROUNDS',(0,0),(-1,-1),[colors.HexColor('#f8fafc'),colors.white]),
   ]))
   story.append(tbl)
   if gap:story.append(Spacer(1,max(0,gap)))
   continue
  rgb=colors.HexColor('#%02x%02x%02x'%tuple(max(0,min(255,int(c*255))) for c in color)) if color else colors.HexColor('#20252d')
  style=ParagraphStyle('cf',fontName=fonts.get(font,'Helvetica'),fontSize=size,leading=max(size*1.35,12),textColor=rgb,leftIndent=max(0,indent),spaceAfter=max(0,gap or 0))
  story.append(Paragraph(_render_markup(text),style))
 doc.build(story,onFirstPage=_pdf_footer,onLaterPages=_pdf_footer)
 return buffer.getvalue()

def _pdf_footer(canvas,doc):
 from reportlab.lib.units import inch
 canvas.saveState();canvas.setFont('Helvetica',8);canvas.setFillColorRGB(.4,.43,.48)
 canvas.drawString(.65*inch,.35*inch,'CourtFlow · Informational copy')
 canvas.drawRightString(7.85*inch,.35*inch,f'Page {doc.page}')
 canvas.restoreState()
def db():
 if DB_DIALECT=='postgres':
  try:
   import psycopg2
   from psycopg2.extras import RealDictCursor
  except ImportError as exc: raise RuntimeError('Install psycopg2-binary to use Supabase/PostgreSQL DATABASE_URL.') from exc
  return psycopg2.connect(DATABASE_URL,sslmode=os.environ.get('PGSSLMODE','require'),connect_timeout=10,options='-c search_path=courtflow_private,public',cursor_factory=RealDictCursor)
 if DB_DIALECT=='mysql':
  try: import pymysql
  except ImportError as exc: raise RuntimeError('Install PyMySQL to use a MySQL DATABASE_URL.') from exc
  from urllib.parse import urlparse,unquote
  u=urlparse(DATABASE_URL)
  return pymysql.connect(host=u.hostname,port=u.port or 3306,user=unquote(u.username or ''),password=unquote(u.password or ''),database=u.path.lstrip('/'),charset='utf8mb4',cursorclass=pymysql.cursors.DictCursor,autocommit=False)
 d=sqlite3.connect(DB);d.row_factory=sqlite3.Row;d.execute('PRAGMA foreign_keys=ON');return d
def _sql(sql):
 # Resolve the dialect from the active connection URI so tests and controlled
 # runtime reconfiguration cannot leave SQL translation on a stale module constant.
 dialect='postgres' if DATABASE_URL.startswith(('postgres://','postgresql://')) else ('mysql' if DATABASE_URL.startswith(('mysql://','mysql+pymysql://')) else 'sqlite')
 if dialect=='sqlite': return re.sub(r'(\b\w+)\s*<=>\s*\?',r'\1 IS ?',sql)
 if dialect=='mysql':
  sql=sql.replace('INSERT OR IGNORE INTO','INSERT IGNORE INTO').replace('INSERT OR REPLACE INTO','REPLACE INTO').replace('case_id IS ?', 'case_id <=> __CF_PARAM__').replace('INSERT INTO case_lawyers VALUES', 'INSERT IGNORE INTO case_lawyers VALUES').replace('INSERT INTO case_clients VALUES', 'INSERT IGNORE INTO case_clients VALUES')
  old='INSERT INTO lawyer_requests(client_id,lawyer_id,case_id,message,status,created_at) VALUES(?,?,?,?,?,?)'
  sql=sql.replace(old,old.replace('INSERT INTO','INSERT IGNORE INTO'))
  sql=sql.replace('%','%%')
  return sql.replace('?','%s').replace('__CF_PARAM__','%s')
 # PostgreSQL: translate the small, known SQLite/MySQL dialect surface used by this app.
 ignore=False
 if sql.lstrip().upper().startswith('INSERT OR IGNORE INTO'):
  sql=re.sub(r'^\s*INSERT OR IGNORE INTO','INSERT INTO',sql,flags=re.I);ignore=True
 if sql.lstrip().upper().startswith('INSERT OR REPLACE INTO'):
  sql=re.sub(r'^\s*INSERT OR REPLACE INTO','INSERT INTO',sql,flags=re.I)
  table=re.search(r'INSERT INTO\s+(\w+)',sql,re.I).group(1).lower()
  conflicts={
   'ai_summary_cache': ' ON CONFLICT (case_id) DO UPDATE SET context_hash=EXCLUDED.context_hash, explanation=EXCLUDED.explanation, cached_at=EXCLUDED.cached_at',
   'notification_preferences': ' ON CONFLICT (user_id,kind) DO UPDATE SET enabled=EXCLUDED.enabled',
   'case_number_counters': ' ON CONFLICT (prefix,year) DO UPDATE SET sequence_value=EXCLUDED.sequence_value',
   'rate_limit_buckets': ' ON CONFLICT (bucket_key) DO UPDATE SET window_started_at=EXCLUDED.window_started_at, count=EXCLUDED.count'
  }
  sql+=conflicts.get(table,' ON CONFLICT DO NOTHING')
 elif ignore:
  sql+=' ON CONFLICT DO NOTHING'
 sql=re.sub(r'\b(\w+)\s*<=>\s*\?',r'\1 IS NOT DISTINCT FROM ?',sql)
 sql=re.sub(r'\b(\w+)\s+IS\s+\?',r'\1 IS NOT DISTINCT FROM ?',sql,flags=re.I)
 return sql.replace('?','%s')

def _cursor(d): return d.cursor()
def _normalize_row(row):
 out={}
 for key,value in dict(row).items():
  if isinstance(value,timedelta):
   total=int(value.total_seconds());sign='-' if total<0 else '';total=abs(total)
   hours,rem=divmod(total,3600);minutes,seconds=divmod(rem,60)
   value=f'{sign}{hours:02d}:{minutes:02d}:{seconds:02d}'
  elif isinstance(value,(date,datetime)):
   value=value.isoformat(sep=' ') if isinstance(value,datetime) else value.isoformat()
  elif isinstance(value,datetime_time):
   value=value.isoformat(timespec='seconds')
  out[key]=value
 return out
def all(sql,a=()):
 d=db()
 try:
  c=_cursor(d);c.execute(_sql(sql),a);return [_normalize_row(x) for x in c.fetchall()]
 finally:d.close()
def one(sql,a=()):
 x=all(sql,a);return x[0] if x else None
SERIAL_TABLES={'users','courts','courtrooms','cases','hearings','documents','proceedings','orders_tbl','judgments','timeline','notifications','audit_logs','lawyer_notes','document_requests','case_summaries','lawyer_requests','case_messages','certified_copy_requests','case_filings','case_parties'}
def run(sql,a=()):
 d=db()
 try:
  c=_cursor(d)
  if DB_DIALECT=='postgres' and re.match(r'\s*INSERT\s+INTO\s+(\w+)',sql,re.I):
   table=re.match(r'\s*INSERT\s+INTO\s+(\w+)',sql,re.I).group(1).lower()
   if table in SERIAL_TABLES and not re.search(r'\bRETURNING\b',sql,re.I): sql=sql.rstrip().rstrip(';')+' RETURNING id'
  c.execute(_sql(sql),a)
  result=None
  if DB_DIALECT=='postgres' and c.description:
   row=c.fetchone(); result=row.get('id') if row and 'id' in row else None
  elif DB_DIALECT!='postgres': result=getattr(c,'lastrowid',None)
  d.commit();return result
 except Exception:d.rollback();raise
 finally:d.close()
def next_case_number(prefix,year):
 d=db()
 try:
  c=_cursor(d)
  if DB_DIALECT=='postgres':
   c.execute('INSERT INTO case_number_counters(prefix,year,sequence_value) VALUES(%s,%s,0) ON CONFLICT(prefix,year) DO NOTHING',(prefix,year))
   c.execute('SELECT sequence_value FROM case_number_counters WHERE prefix=%s AND year=%s FOR UPDATE',(prefix,year));current=int(c.fetchone()['sequence_value'])
   c.execute('SELECT case_number FROM cases WHERE case_number LIKE %s',(f'{prefix}/{year}/%',));existing=[int(row['case_number'].rsplit('/',1)[1]) for row in c.fetchall() if row['case_number'].rsplit('/',1)[1].isdigit()]
   n=max([current,*existing],default=0)+1;c.execute('UPDATE case_number_counters SET sequence_value=%s WHERE prefix=%s AND year=%s',(n,prefix,year))
  elif DB_DIALECT=='mysql':
   c.execute('INSERT IGNORE INTO case_number_counters(prefix,year,sequence_value) VALUES(%s,%s,0)',(prefix,year))
   c.execute('SELECT sequence_value FROM case_number_counters WHERE prefix=%s AND year=%s FOR UPDATE',(prefix,year));current=int(c.fetchone()['sequence_value'])
   c.execute('SELECT case_number FROM cases WHERE case_number LIKE %s',(f'{prefix}/{year}/%',));existing=[int(row['case_number'].rsplit('/',1)[1]) for row in c.fetchall() if row['case_number'].rsplit('/',1)[1].isdigit()]
   n=max([current,*existing],default=0)+1;c.execute('UPDATE case_number_counters SET sequence_value=%s WHERE prefix=%s AND year=%s',(n,prefix,year))
  else:
   d.execute('BEGIN IMMEDIATE');row=d.execute('SELECT sequence_value FROM case_number_counters WHERE prefix=? AND year=?',(prefix,year)).fetchone();current=int(row['sequence_value']) if row else 0
   rows=d.execute('SELECT case_number FROM cases WHERE case_number LIKE ?',(f'{prefix}/{year}/%',)).fetchall();existing=[int(x['case_number'].rsplit('/',1)[1]) for x in rows if x['case_number'].rsplit('/',1)[1].isdigit()]
   n=max([current,*existing],default=0)+1;d.execute('INSERT OR REPLACE INTO case_number_counters(prefix,year,sequence_value) VALUES(?,?,?)',(prefix,year,n))
  d.commit();return n
 except Exception:d.rollback();raise
 finally:d.close()
def book_hearing(case_id,day,tm,room,judge_id,hearing_type,purpose,notes,replace_hearing_id=None):
 d=db()
 try:
  if DB_DIALECT=='sqlite':d.execute('BEGIN IMMEDIATE')
  c=_cursor(d)
  conflict_sql="SELECT id FROM hearings WHERE hearing_date=? AND hearing_time=? AND status='Scheduled' AND (judge_id=? OR courtroom_id=?)"
  params=[day,tm,judge_id,room]
  if replace_hearing_id:conflict_sql+=' AND id<>?';params.append(replace_hearing_id)
  c.execute(_sql(conflict_sql),params)
  if c.fetchone():d.rollback();return None
  if replace_hearing_id:
   c.execute(_sql("UPDATE hearings SET status='Adjourned',notes=? WHERE id=? AND status='Scheduled'"),[notes,replace_hearing_id])
   c.execute(_sql('DELETE FROM hearing_reservations WHERE hearing_id=?'),[replace_hearing_id])
  resources=[(kind,resource) for kind,resource in (('judge',judge_id),('room',room)) if resource is not None]
  for kind,resource in resources:c.execute(_sql('INSERT INTO hearing_reservations(hearing_date,hearing_time,resource_type,resource_id,hearing_id) VALUES(?,?,?,?,NULL)'),[day,tm,kind,resource])
  hearing_insert="INSERT INTO hearings(case_id,hearing_date,hearing_time,courtroom_id,judge_id,hearing_type,purpose,status,notes) VALUES(?,?,?,?,?,?,?,'Scheduled',?)" + (' RETURNING id' if DB_DIALECT=='postgres' else '')
  c.execute(_sql(hearing_insert),[case_id,day,tm,room,judge_id,hearing_type,purpose,notes])
  hid=c.fetchone()['id'] if DB_DIALECT=='postgres' else c.lastrowid
  for kind,resource in resources:c.execute(_sql('UPDATE hearing_reservations SET hearing_id=? WHERE hearing_date=? AND hearing_time=? AND resource_type=? AND resource_id=? AND hearing_id IS NULL'),[hid,day,tm,kind,resource])
  d.commit();return hid
 except Exception as exc:
  d.rollback()
  if 'unique' in str(exc).lower() or 'duplicate' in str(exc).lower():return None
  raise
 finally:d.close()

def _validate_case_assignments(court_id=None,courtroom_id=None,judge_id=None,lawyer_id=None,client_id=None,require_court_judge=False):
 """Validate active court, judge, courtroom, lawyer, and client references."""
 if require_court_judge:
  if not court_id or not one("SELECT id FROM courts WHERE id=? AND status='Active'",(court_id,)):
   return 'Choose an active court.'
  if not judge_id or not one("SELECT id FROM users WHERE id=? AND role='JUDGE' AND status='Active'",(judge_id,)):
   return 'Choose an active judge.'
 else:
  if court_id and not one("SELECT id FROM courts WHERE id=? AND status='Active'",(court_id,)):
   return 'Choose an active court.'
  if judge_id and not one("SELECT id FROM users WHERE id=? AND role='JUDGE' AND status='Active'",(judge_id,)):
   return 'Choose an active judge.'
 if courtroom_id:
  if court_id:
   if not one("SELECT id FROM courtrooms WHERE id=? AND court_id=? AND status='Active'",(courtroom_id,court_id)):
    return 'Choose an active courtroom from the selected court.'
  elif not one("SELECT id FROM courtrooms WHERE id=? AND status='Active'",(courtroom_id,)):
   return 'Choose an active courtroom.'
 if lawyer_id and not one("SELECT id FROM users WHERE id=? AND role='LAWYER' AND status='Active'",(lawyer_id,)):
  return 'Choose an active lawyer.'
 if client_id and not one("SELECT id FROM users WHERE id=? AND role='CLIENT' AND status='Active'",(client_id,)):
  return 'Choose an active client.'
 return None

def _finalize_case_hearings(cid):
 """Cancel remaining scheduled hearings, free reservations, and clear next_hearing."""
 d=db()
 try:
  if DB_DIALECT=='sqlite':d.execute('BEGIN IMMEDIATE')
  c=_cursor(d)
  c.execute(_sql("SELECT id FROM hearings WHERE case_id=? AND status='Scheduled'"),(cid,))
  hids=[row['id'] for row in c.fetchall()]
  for hid in hids:
   c.execute(_sql('DELETE FROM hearing_reservations WHERE hearing_id=?'),(hid,))
  if hids:
   c.execute(_sql("UPDATE hearings SET status='Cancelled' WHERE case_id=? AND status='Scheduled'"),(cid,))
  c.execute(_sql('UPDATE cases SET next_hearing=NULL WHERE id=?'),(cid,))
  d.commit()
 except Exception:d.rollback();raise
 finally:d.close()

def jwt(payload,with_refresh=False):
 claims=dict(payload);claims.update(iat=int(time.time()),exp=int(time.time())+3600,jti=uuid.uuid4().hex,iss='courtflow',sub=str(payload['id']))
 token=pyjwt.encode(claims,SECRET,algorithm='HS256');refresh=secrets.token_urlsafe(48);refresh_exp=datetime.now(timezone.utc)+timedelta(days=30)
 run('INSERT INTO auth_sessions(jti,user_id,created_at,expires_at,revoked_at,refresh_hash,refresh_expires_at) VALUES(?,?,?,?,NULL,?,?)',(claims['jti'],claims['id'],now(),datetime.fromtimestamp(claims['exp'],timezone.utc).replace(tzinfo=None).strftime('%Y-%m-%d %H:%M:%S'),hashlib.sha256(refresh.encode()).hexdigest(),refresh_exp.replace(tzinfo=None).strftime('%Y-%m-%d %H:%M:%S')))
 return (token,refresh) if with_refresh else token

def identity_from_token(t):
 try:
  p=pyjwt.decode(t,SECRET,algorithms=['HS256'],issuer='courtflow',options={'require':['exp','iat','jti','sub','id','role']})
  if str(p['sub'])!=str(p['id']):return None
  u=one('SELECT status,role FROM users WHERE id=?',(p['id'],));session=one('SELECT jti FROM auth_sessions WHERE jti=? AND user_id=? AND revoked_at IS NULL',(p['jti'],p['id']))
  return p if u and u['status']=='Active' and u['role']==p['role'] and session else None
 except Exception:return None
def identity():
 header=request.headers.get('Authorization','');return identity_from_token(header[7:]) if header.startswith('Bearer ') else None
def required(*roles):
 def deco(fn):
  @wraps(fn)
  def wrap(*a,**kw):
   u=identity()
   if not u:return jsonify(error='Authentication required.'),401
   if roles and u['role'] not in roles:return jsonify(error='You are not authorized for this action.'),403
   return fn(*a,user=u,**kw)
  return wrap
 return deco
def audit(u,action,module,rid=''):run('INSERT INTO audit_logs(user_name,action,module,record_id,created_at,ip_address) VALUES(?,?,?,?,?,?)',(u['name'],action,module,str(rid),now(),request.remote_addr or 'local'))
def notify(uid,title,body,kind='General'):
 pref=one('SELECT enabled FROM notification_preferences WHERE user_id=? AND kind=?',(uid,kind))
 if pref and not pref['enabled']:return None
 nid=run('INSERT INTO notifications(user_id,title,body,kind,created_at) VALUES(?,?,?,?,?)',(uid,title,body,kind,now()))
 return nid

def _claim_hearing_reminder(hearing_id,user_id,reminder_day):
 d=db()
 try:
  c=_cursor(d);c.execute(_sql('INSERT OR IGNORE INTO hearing_reminder_dispatches(hearing_id,user_id,reminder_date,created_at) VALUES(?,?,?,?)'),(hearing_id,user_id,reminder_day,now()));claimed=c.rowcount==1;d.commit();return claimed
 except Exception:d.rollback();raise
 finally:d.close()

def dispatch_hearing_reminders(days_ahead=None):
 """Idempotently notify assigned case participants about upcoming hearings."""
 interval=int(os.environ.get('HEARING_REMINDER_DAYS','1')) if days_ahead is None else int(days_ahead)
 if interval<0 or interval>30:raise ValueError('HEARING_REMINDER_DAYS must be between 0 and 30.')
 hearing_day=(utc_today()+timedelta(days=interval)).isoformat();sent=0
 rows=all("SELECT h.id,h.case_id,c.case_number,h.hearing_time FROM hearings h JOIN cases c ON c.id=h.case_id WHERE h.hearing_date=? AND h.status='Scheduled'",(hearing_day,))
 for h in rows:
  participants=all('SELECT lawyer_id id FROM case_lawyers WHERE case_id=? UNION SELECT client_id id FROM case_clients WHERE case_id=?',(h['case_id'],h['case_id']))
  for p in participants:
   if _claim_hearing_reminder(h['id'],p['id'],hearing_day):
    notify(p['id'],'Upcoming hearing reminder',f"{h['case_number']} is scheduled for {hearing_day} at {h['hearing_time'] or 'time TBA'}.",'Hearindef send_otp_email(user,code,purpose):
 subject=f'CourtFlow {purpose.title()} verification code'
 body=f"CourtFlow\\n\\nYour one-time verification code is {code}. It expires in exactly 5 minutes.\\n\\nIf you did not request this code, ignore this email and secure your account."
 api_key=os.environ.get('BREVO_API_KEY','').strip()
 if api_key:
  sender=(os.environ.get('BREVO_SENDER_EMAIL') or os.environ.get('GMAIL_EMAIL','')).strip()
  if not sender:raise RuntimeError('BREVO_SENDER_EMAIL must be set to a verified Brevo sender address.')
  payload={'sender':{'name':os.environ.get('BREVO_SENDER_NAME','CourtFlow').strip() or 'CourtFlow','email':sender},'to':[{'email':user['email']}],'subject':subject,'textContent':body}
  req=urllib.request.Request('https://api.brevo.com/v3/smtp/email',data=json.dumps(payload).encode('utf-8'),headers={'accept':'application/json','api-key':api_key,'content-type':'application/json'},method='POST')
  try:
   with urllib.request.urlopen(req,timeout=15) as response:
    if not 200<=response.status<300:raise RuntimeError(f'Brevo email API returned HTTP {response.status}.')
  except urllib.error.HTTPError as exc:
   raise RuntimeError(f'Brevo email API rejected the request (HTTP {exc.code}).') from None
  except urllib.error.URLError:
   raise RuntimeError('Could not connect to the Brevo email API.') from None
  return
 if PRODUCTION:raise RuntimeError('BREVO_API_KEY is required for production email delivery because Render Free blocks outbound SMTP.')
 sender=os.environ.get('GMAIL_EMAIL','').strip();password=os.environ.get('GMAIL_APP_PASSWORD','').strip()
 if not sender or not password:raise RuntimeError('Configure BREVO_API_KEY or local Gmail SMTP credentials for email delivery.')
 msg=EmailMessage();msg['Subject']=subject;msg['From']=sender;msg['To']=user['email'];msg.set_content(body)
 with smtplib.SMTP_SSL('smtp.gmail.com',465,context=ssl.create_default_context(),timeout=15) as smtp:
  smtp.login(sender,password);smtp.send_message(msg)

def log_email_delivery_failure(purpose,user,code,exc):
 detail=str(exc)
 for secret in (os.environ.get('BREVO_API_KEY','').strip(),os.environ.get('GMAIL_APP_PASSWORD','').strip(),str(code or ''),os.environ.get('GMAIL_EMAIL','').strip(),os.environ.get('BREVO_SENDER_EMAIL','').strip()):
  if secret:detail=detail.replace(secret,'[redacted]')
 app.logger.warning('%s email delivery failed for user id %s (%s): %s',purpose,user['id'],type(exc).__name__,detail[:300])

,type(exc).__name__,detail[:300])

def _otp_digest(challenge_id,code):return hashlib.sha256(f'{challenge_id}:{code}:{SECRET}'.encode()).hexdigest()
def _rate_limit(key,limit=10,window=900):
 bucket=hashlib.sha256(key.encode()).hexdigest();cutoff=datetime.fromtimestamp(time.time()-window,timezone.utc).replace(tzinfo=None).strftime('%Y-%m-%d %H:%M:%S')
 d=db();started=now()
 try:
  if DB_DIALECT=='sqlite':d.execute('BEGIN IMMEDIATE')
  c=_cursor(d)
  if DB_DIALECT=='postgres':
   c.execute('INSERT INTO rate_limit_buckets(bucket_key,window_started_at,count) VALUES(%s,%s,1) ON CONFLICT(bucket_key) DO UPDATE SET count=CASE WHEN rate_limit_buckets.window_started_at<%s THEN 1 ELSE rate_limit_buckets.count+1 END, window_started_at=CASE WHEN rate_limit_buckets.window_started_at<%s THEN %s ELSE rate_limit_buckets.window_started_at END',(bucket,started,cutoff,cutoff,started))
  elif DB_DIALECT=='mysql':
   c.execute('INSERT INTO rate_limit_buckets(bucket_key,window_started_at,count) VALUES(%s,%s,1) ON DUPLICATE KEY UPDATE count=IF(window_started_at<%s,1,count+1),window_started_at=IF(window_started_at<%s,%s,window_started_at)',(bucket,started,cutoff,cutoff,started))
  else:
   c.execute('SELECT window_started_at,count FROM rate_limit_buckets WHERE bucket_key=?',(bucket,));row=c.fetchone()
   if row and row['window_started_at']>cutoff:c.execute('UPDATE rate_limit_buckets SET count=count+1 WHERE bucket_key=?',(bucket,))
   else:c.execute('INSERT OR REPLACE INTO rate_limit_buckets(bucket_key,window_started_at,count) VALUES(?,?,1)',(bucket,started))
  c.execute(_sql('SELECT count FROM rate_limit_buckets WHERE bucket_key=?'),(bucket,));allowed=int(c.fetchone()['count'])<=limit;d.commit();return allowed
 except Exception:d.rollback();raise
 finally:d.close()
def create_otp(user,purpose,method):
 run('DELETE FROM otp_challenges WHERE expires_at<? OR used=1',(now(),))
 run('DELETE FROM auth_sessions WHERE (refresh_expires_at IS NOT NULL AND refresh_expires_at<?) OR (revoked_at IS NOT NULL AND created_at<?)',(now(),(datetime.now(timezone.utc)-timedelta(days=30)).replace(tzinfo=None).strftime('%Y-%m-%d %H:%M:%S')))
 run('DELETE FROM rate_limit_buckets WHERE window_started_at<?',(datetime.fromtimestamp(time.time()-86400,timezone.utc).replace(tzinfo=None).strftime('%Y-%m-%d %H:%M:%S'),))
 identifier=user['email'].lower();ip=request.remote_addr or 'unknown'
 if not _rate_limit(f'otp:{purpose}:{identifier}:{ip}',5,900):return None,None
 d=db()
 try:
  if DB_DIALECT=='sqlite':d.execute('BEGIN IMMEDIATE')
  c=_cursor(d)
  if DB_DIALECT in ('mysql','postgres'):c.execute('SELECT id FROM users WHERE id=%s FOR UPDATE',(user['id'],))
  else:c.execute('SELECT id FROM users WHERE id=?',(user['id'],))
  q='SELECT created_at FROM otp_challenges WHERE identifier=? AND purpose=? AND used=0 ORDER BY created_at DESC LIMIT 1'+(' FOR UPDATE' if DB_DIALECT in ('mysql','postgres') else '')
  c.execute(_sql(q),[identifier,purpose]);prior=c.fetchone()
  if prior:
   prior_time=_normalize_row(prior)['created_at']
   try:
    if datetime.fromisoformat(prior_time)>datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(seconds=60):d.rollback();return None,None
   except ValueError:pass
  code=f'{secrets.randbelow(1_000_000):06d}';challenge=uuid.uuid4().hex;created=datetime.now(timezone.utc).replace(tzinfo=None);expires=created+timedelta(seconds=OTP_TTL)
  c.execute(_sql('UPDATE otp_challenges SET used=1 WHERE identifier=? AND purpose=? AND used=0'),[identifier,purpose])
  c.execute(_sql('INSERT INTO otp_challenges(id,identifier,user_id,otp_hash,purpose,delivery_method,created_at,expires_at,attempts,used) VALUES(?,?,?,?,?,?,?,?,0,0)'),[challenge,identifier,user['id'],_otp_digest(challenge,code),purpose,method,created.strftime('%Y-%m-%d %H:%M:%S.%f'),expires.strftime('%Y-%m-%d %H:%M:%S.%f')])
  d.commit();return code,challenge
 except Exception:d.rollback();raise
 finally:d.close()

def verify_otp_challenge(identifier,purpose,code):
 identifier=(identifier or '').strip().lower();ip=request.remote_addr or 'unknown'
 if not _rate_limit(f'otp-verify:{purpose}:{identifier}:{ip}',10,900):return None,'limited'
 d=db()
 try:
  if DB_DIALECT=='sqlite':d.execute('BEGIN IMMEDIATE')
  q='SELECT * FROM otp_challenges WHERE identifier=? AND purpose=? AND used=0 ORDER BY created_at DESC LIMIT 1'+(' FOR UPDATE' if DB_DIALECT in ('mysql','postgres') else '')
  c=_cursor(d);c.execute(_sql(q),[identifier,purpose]);row=c.fetchone();challenge=_normalize_row(row) if row else None
  if not challenge:d.commit();return None,'invalid'
  try:expired=datetime.fromisoformat(challenge['expires_at'])<=datetime.now(timezone.utc).replace(tzinfo=None)
  except ValueError:expired=True
  if expired:
   c.execute(_sql('UPDATE otp_challenges SET used=1 WHERE id=?'),[challenge['id']]);d.commit();return None,'invalid'
  if challenge['attempts']>=5:
   c.execute(_sql('UPDATE otp_challenges SET used=1 WHERE id=?'),[challenge['id']]);d.commit();return None,'limited'
  if not hmac.compare_digest(challenge['otp_hash'],_otp_digest(challenge['id'],str(code or ''))):
   attempts=challenge['attempts']+1;c.execute(_sql('UPDATE otp_challenges SET attempts=?,used=? WHERE id=?'),[attempts,int(attempts>=5),challenge['id']]);d.commit();return None,'limited' if attempts>=5 else 'invalid'
  c.execute(_sql('UPDATE otp_challenges SET used=1 WHERE id=? AND used=0'),[challenge['id']])
  if c.rowcount!=1:d.rollback();return None,'invalid'
  d.commit();return challenge,None
 except Exception:d.rollback();raise
 finally:d.close()

SCHEMA='''
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT,email TEXT UNIQUE,password TEXT,role TEXT,phone TEXT,status TEXT DEFAULT 'Active',created_at TEXT);
CREATE TABLE IF NOT EXISTS courts(id INTEGER PRIMARY KEY,name TEXT,number TEXT,location TEXT,court_type TEXT,contact TEXT,status TEXT DEFAULT 'Active');
CREATE TABLE IF NOT EXISTS courtrooms(id INTEGER PRIMARY KEY,court_id INTEGER,number TEXT,capacity INTEGER,status TEXT DEFAULT 'Active');
CREATE TABLE IF NOT EXISTS cases(id INTEGER PRIMARY KEY,case_number TEXT UNIQUE,filing_number TEXT,title TEXT,case_type TEXT,category TEXT,filing_date TEXT,court_id INTEGER,courtroom_id INTEGER,judge_id INTEGER,plaintiff TEXT,defendant TEXT,priority TEXT,status TEXT,next_hearing TEXT,description TEXT,disposal_date TEXT,is_public INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS case_lawyers(case_id INTEGER,lawyer_id INTEGER,PRIMARY KEY(case_id,lawyer_id)); CREATE TABLE IF NOT EXISTS case_clients(case_id INTEGER,client_id INTEGER,PRIMARY KEY(case_id,client_id));
CREATE TABLE IF NOT EXISTS hearings(id INTEGER PRIMARY KEY,case_id INTEGER,hearing_date TEXT,hearing_time TEXT,courtroom_id INTEGER,judge_id INTEGER,hearing_type TEXT,purpose TEXT,status TEXT DEFAULT 'Scheduled',notes TEXT);
CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY,case_id INTEGER,filename TEXT,stored_name TEXT,doc_type TEXT,description TEXT,uploaded_by INTEGER,uploaded_at TEXT,client_visible INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS case_parties(id INTEGER PRIMARY KEY,case_id INTEGER NOT NULL,name TEXT NOT NULL,party_role TEXT NOT NULL,represented_by TEXT,created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ai_summary_cache(case_id INTEGER PRIMARY KEY,context_hash TEXT NOT NULL,explanation TEXT NOT NULL,cached_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sse_tickets(ticket_hash TEXT PRIMARY KEY,user_id INTEGER NOT NULL,jti TEXT NOT NULL,expires_at TEXT NOT NULL,used_at TEXT,last_notification_id INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS proceedings(id INTEGER PRIMARY KEY,case_id INTEGER,hearing_id INTEGER,proceeding_date TEXT,proceedings TEXT,arguments TEXT,evidence TEXT,decision_action TEXT,next_hearing TEXT,judge_notes TEXT,created_by INTEGER);
CREATE TABLE IF NOT EXISTS orders_tbl(id INTEGER PRIMARY KEY,case_id INTEGER,hearing_id INTEGER,title TEXT,content TEXT,status TEXT,published_at TEXT,created_by INTEGER); CREATE TABLE IF NOT EXISTS judgments(id INTEGER PRIMARY KEY,case_id INTEGER UNIQUE,title TEXT,content TEXT,status TEXT,published_at TEXT,created_by INTEGER);
CREATE TABLE IF NOT EXISTS timeline(id INTEGER PRIMARY KEY,case_id INTEGER,event_date TEXT,event TEXT,description TEXT,related_type TEXT,created_at TEXT); CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY,user_id INTEGER,title TEXT,body TEXT,kind TEXT,is_read INTEGER DEFAULT 0,created_at TEXT); CREATE TABLE IF NOT EXISTS audit_logs(id INTEGER PRIMARY KEY,user_name TEXT,action TEXT,module TEXT,record_id TEXT,created_at TEXT,ip_address TEXT); CREATE TABLE IF NOT EXISTS lawyer_notes(id INTEGER PRIMARY KEY,case_id INTEGER,lawyer_id INTEGER,content TEXT,created_at TEXT);
CREATE TABLE IF NOT EXISTS document_requests(id INTEGER PRIMARY KEY,case_id INTEGER,requested_by INTEGER,title TEXT,description TEXT,status TEXT DEFAULT 'Pending',fulfilled_document_id INTEGER,created_at TEXT,fulfilled_at TEXT,due_date TEXT);
CREATE TABLE IF NOT EXISTS case_summaries(id INTEGER PRIMARY KEY,case_id INTEGER,lawyer_id INTEGER,content TEXT,created_at TEXT);
CREATE TABLE IF NOT EXISTS lawyer_profiles(user_id INTEGER PRIMARY KEY,specialty TEXT);
CREATE TABLE IF NOT EXISTS lawyer_requests(id INTEGER PRIMARY KEY,client_id INTEGER NOT NULL,lawyer_id INTEGER NOT NULL,case_id INTEGER,message TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'Pending',created_at TEXT NOT NULL,responded_at TEXT);
CREATE TABLE IF NOT EXISTS case_messages(id INTEGER PRIMARY KEY,case_id INTEGER NOT NULL,sender_id INTEGER NOT NULL,recipient_id INTEGER NOT NULL,content TEXT NOT NULL,shared_document_id INTEGER,created_at TEXT NOT NULL,read_at TEXT);
CREATE INDEX IF NOT EXISTS case_messages_lookup ON case_messages(case_id,sender_id,recipient_id,created_at);
CREATE TABLE IF NOT EXISTS certified_copy_requests(id INTEGER PRIMARY KEY,case_id INTEGER NOT NULL,requested_by INTEGER NOT NULL,document_id INTEGER,status TEXT NOT NULL DEFAULT 'Pending',notes TEXT,created_at TEXT NOT NULL,updated_at TEXT);
CREATE TABLE IF NOT EXISTS notification_preferences(user_id INTEGER NOT NULL,kind TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 1,PRIMARY KEY(user_id,kind));
CREATE TABLE IF NOT EXISTS hearing_reminder_dispatches(hearing_id INTEGER NOT NULL,user_id INTEGER NOT NULL,reminder_date TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(hearing_id,user_id,reminder_date));
CREATE TABLE IF NOT EXISTS case_filings(id INTEGER PRIMARY KEY,case_id INTEGER NOT NULL,submitted_by INTEGER NOT NULL,status TEXT NOT NULL DEFAULT 'Pending',reviewed_by INTEGER,review_note TEXT,created_at TEXT NOT NULL,reviewed_at TEXT);
CREATE TABLE IF NOT EXISTS otp_challenges(id TEXT PRIMARY KEY,identifier TEXT NOT NULL,user_id INTEGER NOT NULL,otp_hash TEXT NOT NULL,purpose TEXT NOT NULL,delivery_method TEXT NOT NULL,created_at TEXT NOT NULL,expires_at TEXT NOT NULL,attempts INTEGER NOT NULL DEFAULT 0,used INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS otp_lookup ON otp_challenges(identifier,purpose,used,created_at);
CREATE TABLE IF NOT EXISTS auth_sessions(jti TEXT PRIMARY KEY,user_id INTEGER NOT NULL,created_at TEXT NOT NULL,expires_at TEXT NOT NULL,revoked_at TEXT,refresh_hash TEXT,refresh_expires_at TEXT);
CREATE TABLE IF NOT EXISTS rate_limit_buckets(bucket_key TEXT PRIMARY KEY,window_started_at TEXT NOT NULL,count INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS case_number_counters(prefix TEXT NOT NULL,year INTEGER NOT NULL,sequence_value INTEGER NOT NULL,PRIMARY KEY(prefix,year));
CREATE TABLE IF NOT EXISTS hearing_reservations(id INTEGER PRIMARY KEY,hearing_date TEXT NOT NULL,hearing_time TEXT NOT NULL,resource_type TEXT NOT NULL,resource_id INTEGER NOT NULL,hearing_id INTEGER,UNIQUE(hearing_date,hearing_time,resource_type,resource_id));'''

MYSQL_SCHEMA = [
 "CREATE TABLE IF NOT EXISTS users(id INT AUTO_INCREMENT PRIMARY KEY,name VARCHAR(255),email VARCHAR(320) UNIQUE,password TEXT,role VARCHAR(32),phone VARCHAR(64),status VARCHAR(32) DEFAULT 'Active',created_at DATETIME)",
 "CREATE TABLE IF NOT EXISTS courts(id INT AUTO_INCREMENT PRIMARY KEY,name VARCHAR(255),number VARCHAR(64),location VARCHAR(255),court_type VARCHAR(128),contact VARCHAR(64),status VARCHAR(32) DEFAULT 'Active')",
 "CREATE TABLE IF NOT EXISTS courtrooms(id INT AUTO_INCREMENT PRIMARY KEY,court_id INT,number VARCHAR(128),capacity INT,status VARCHAR(32) DEFAULT 'Active')",
 "CREATE TABLE IF NOT EXISTS cases(id INT AUTO_INCREMENT PRIMARY KEY,case_number VARCHAR(64) UNIQUE,filing_number VARCHAR(128),title VARCHAR(512),case_type VARCHAR(128),category VARCHAR(128),filing_date DATE,court_id INT,courtroom_id INT,judge_id INT,plaintiff TEXT,defendant TEXT,priority VARCHAR(32),status VARCHAR(64),next_hearing DATE,description TEXT,disposal_date DATE,is_public TINYINT DEFAULT 1)",
 "CREATE TABLE IF NOT EXISTS case_lawyers(case_id INT,lawyer_id INT,PRIMARY KEY(case_id,lawyer_id))",
 "CREATE TABLE IF NOT EXISTS case_clients(case_id INT,client_id INT,PRIMARY KEY(case_id,client_id))",
 "CREATE TABLE IF NOT EXISTS hearings(id INT AUTO_INCREMENT PRIMARY KEY,case_id INT,hearing_date DATE,hearing_time TIME,courtroom_id INT,judge_id INT,hearing_type VARCHAR(128),purpose TEXT,status VARCHAR(32) DEFAULT 'Scheduled',notes TEXT,INDEX hearing_slots(hearing_date,hearing_time,judge_id,courtroom_id))",
 "CREATE TABLE IF NOT EXISTS documents(id INT AUTO_INCREMENT PRIMARY KEY,case_id INT,filename VARCHAR(255),stored_name VARCHAR(255),doc_type VARCHAR(128),description TEXT,uploaded_by INT,uploaded_at DATETIME,client_visible TINYINT DEFAULT 0,archived_at DATETIME NULL)",
 "CREATE TABLE IF NOT EXISTS proceedings(id INT AUTO_INCREMENT PRIMARY KEY,case_id INT,hearing_id INT,proceeding_date DATE,proceedings TEXT,arguments TEXT,evidence TEXT,decision_action TEXT,next_hearing DATE,judge_notes TEXT,created_by INT)",
 "CREATE TABLE IF NOT EXISTS orders_tbl(id INT AUTO_INCREMENT PRIMARY KEY,case_id INT,hearing_id INT,title VARCHAR(255),content LONGTEXT,status VARCHAR(32),published_at DATETIME,created_by INT)",
 "CREATE TABLE IF NOT EXISTS judgments(id INT AUTO_INCREMENT PRIMARY KEY,case_id INT UNIQUE,title VARCHAR(255),content LONGTEXT,status VARCHAR(32),published_at DATETIME,created_by INT)",
 "CREATE TABLE IF NOT EXISTS timeline(id INT AUTO_INCREMENT PRIMARY KEY,case_id INT,event_date DATE,event VARCHAR(255),description TEXT,related_type VARCHAR(64),created_at DATETIME)",
 "CREATE TABLE IF NOT EXISTS notifications(id INT AUTO_INCREMENT PRIMARY KEY,user_id INT,title VARCHAR(255),body TEXT,kind VARCHAR(64),is_read TINYINT DEFAULT 0,created_at DATETIME)",
 "CREATE TABLE IF NOT EXISTS audit_logs(id INT AUTO_INCREMENT PRIMARY KEY,user_name VARCHAR(255),action VARCHAR(128),module VARCHAR(128),record_id VARCHAR(128),created_at DATETIME,ip_address VARCHAR(64))",
 "CREATE TABLE IF NOT EXISTS lawyer_notes(id INT AUTO_INCREMENT PRIMARY KEY,case_id INT,lawyer_id INT,content TEXT,created_at DATETIME)",
 "CREATE TABLE IF NOT EXISTS document_requests(id INT AUTO_INCREMENT PRIMARY KEY,case_id INT,requested_by INT,title VARCHAR(255),description TEXT,status VARCHAR(32) DEFAULT 'Pending',fulfilled_document_id INT,created_at DATETIME,fulfilled_at DATETIME,due_date DATE)",
 "CREATE TABLE IF NOT EXISTS case_summaries(id INT AUTO_INCREMENT PRIMARY KEY,case_id INT,lawyer_id INT,content TEXT,created_at DATETIME)",
 "CREATE TABLE IF NOT EXISTS lawyer_profiles(user_id INT PRIMARY KEY,specialty VARCHAR(128) NULL)",
 "CREATE TABLE IF NOT EXISTS lawyer_requests(id INT AUTO_INCREMENT PRIMARY KEY,client_id INT NOT NULL,lawyer_id INT NOT NULL,case_id INT,message TEXT NOT NULL,status VARCHAR(32) NOT NULL DEFAULT 'Pending',created_at DATETIME NOT NULL,responded_at DATETIME)",
 "CREATE TABLE IF NOT EXISTS case_messages(id INT AUTO_INCREMENT PRIMARY KEY,case_id INT NOT NULL,sender_id INT NOT NULL,recipient_id INT NOT NULL,content TEXT NOT NULL,shared_document_id INT NULL,created_at DATETIME NOT NULL,read_at DATETIME NULL,INDEX case_messages_lookup(case_id,sender_id,recipient_id,created_at))",
 "CREATE TABLE IF NOT EXISTS certified_copy_requests(id INT AUTO_INCREMENT PRIMARY KEY,case_id INT NOT NULL,requested_by INT NOT NULL,document_id INT NULL,status VARCHAR(32) NOT NULL DEFAULT 'Pending',notes TEXT,created_at DATETIME NOT NULL,updated_at DATETIME NULL)",
 "CREATE TABLE IF NOT EXISTS notification_preferences(user_id INT NOT NULL,kind VARCHAR(64) NOT NULL,enabled TINYINT NOT NULL DEFAULT 1,PRIMARY KEY(user_id,kind))",
 "CREATE TABLE IF NOT EXISTS hearing_reminder_dispatches(hearing_id INT NOT NULL,user_id INT NOT NULL,reminder_date DATE NOT NULL,created_at DATETIME NOT NULL,PRIMARY KEY(hearing_id,user_id,reminder_date))",
 "CREATE TABLE IF NOT EXISTS case_filings(id INT AUTO_INCREMENT PRIMARY KEY,case_id INT NOT NULL,submitted_by INT NOT NULL,status VARCHAR(32) NOT NULL DEFAULT 'Pending',reviewed_by INT NULL,review_note TEXT,created_at DATETIME NOT NULL,reviewed_at DATETIME NULL)",
 "CREATE TABLE IF NOT EXISTS case_parties(id INT AUTO_INCREMENT PRIMARY KEY,case_id INT NOT NULL,name VARCHAR(255) NOT NULL,party_role VARCHAR(64) NOT NULL,represented_by VARCHAR(255),created_at DATETIME NOT NULL)",
 "CREATE TABLE IF NOT EXISTS ai_summary_cache(case_id INT PRIMARY KEY,context_hash CHAR(64) NOT NULL,explanation TEXT NOT NULL,cached_at DATETIME NOT NULL)",
 "CREATE TABLE IF NOT EXISTS sse_tickets(ticket_hash CHAR(64) PRIMARY KEY,user_id INT NOT NULL,jti CHAR(32) NOT NULL,expires_at DATETIME NOT NULL,used_at DATETIME NULL,last_notification_id INT NOT NULL DEFAULT 0)",
 "CREATE TABLE IF NOT EXISTS otp_challenges(id CHAR(32) PRIMARY KEY,identifier VARCHAR(320) NOT NULL,user_id INT NOT NULL,otp_hash CHAR(64) NOT NULL,purpose VARCHAR(32) NOT NULL,delivery_method VARCHAR(16) NOT NULL,created_at DATETIME(6) NOT NULL,expires_at DATETIME(6) NOT NULL,attempts INT NOT NULL DEFAULT 0,used TINYINT NOT NULL DEFAULT 0,INDEX otp_lookup(identifier,purpose,used,created_at))",
 "CREATE TABLE IF NOT EXISTS auth_sessions(jti CHAR(32) PRIMARY KEY,user_id INT NOT NULL,created_at DATETIME NOT NULL,expires_at DATETIME NOT NULL,revoked_at DATETIME NULL,refresh_hash CHAR(64) NULL,refresh_expires_at DATETIME NULL,UNIQUE KEY session_refresh(refresh_hash))",
 "CREATE TABLE IF NOT EXISTS rate_limit_buckets(bucket_key CHAR(64) PRIMARY KEY,window_started_at DATETIME NOT NULL,count INT NOT NULL)",
 "CREATE TABLE IF NOT EXISTS case_number_counters(prefix VARCHAR(16) NOT NULL,year INT NOT NULL,sequence_value INT NOT NULL,PRIMARY KEY(prefix,year))",
 "CREATE TABLE IF NOT EXISTS hearing_reservations(id INT AUTO_INCREMENT PRIMARY KEY,hearing_date DATE NOT NULL,hearing_time TIME NOT NULL,resource_type VARCHAR(16) NOT NULL,resource_id INT NOT NULL,hearing_id INT NULL,UNIQUE KEY hearing_resource_slot(hearing_date,hearing_time,resource_type,resource_id))"
]
def init_mysql():
 d=db()
 try:
  c=d.cursor()
  for ddl in MYSQL_SCHEMA:c.execute(ddl)
  c.execute("SELECT COUNT(*) AS n FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='documents' AND COLUMN_NAME='archived_at'")
  if not c.fetchone()['n']:c.execute('ALTER TABLE documents ADD COLUMN archived_at DATETIME NULL')
  c.execute("SELECT COUNT(*) AS n FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='document_requests' AND COLUMN_NAME='due_date'")
  if not c.fetchone()['n']:c.execute('ALTER TABLE document_requests ADD COLUMN due_date DATE')
  c.execute("SELECT COUNT(*) AS n FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='auth_sessions' AND COLUMN_NAME='refresh_hash'")
  if not c.fetchone()['n']:c.execute('ALTER TABLE auth_sessions ADD COLUMN refresh_hash CHAR(64) NULL, ADD COLUMN refresh_expires_at DATETIME NULL, ADD UNIQUE KEY session_refresh(refresh_hash)')
  d.commit()
 except Exception:d.rollback();raise
 finally:d.close()

def _supabase_storage_request(method, stored, content=None, content_type='application/octet-stream'):
 if not STORAGE_ENABLED: raise RuntimeError('Supabase Storage is not configured.')
 from urllib.parse import quote
 from urllib.request import Request, urlopen
 from urllib.error import HTTPError, URLError
 path=f'{SUPABASE_URL}/storage/v1/object/{quote(SUPABASE_STORAGE_BUCKET,safe="")}/{quote(stored,safe="")}'
 headers={'apikey':SUPABASE_SERVICE_ROLE_KEY,'Authorization':f'Bearer {SUPABASE_SERVICE_ROLE_KEY}'}
 if method=='POST': headers.update({'Content-Type':content_type,'x-upsert':'false'})
 req=Request(path,data=content if method=='POST' else None,headers=headers,method=method)
 try:
  with urlopen(req,timeout=25) as response:return response.read()
 except (HTTPError,URLError) as exc:
  app.logger.error('Supabase Storage %s failed: %s',method,type(exc).__name__)
  raise RuntimeError('Secure document storage is temporarily unavailable.') from exc

def store_document(stored, content, content_type):
 if STORAGE_ENABLED:
  _supabase_storage_request('POST',stored,content,content_type)
  return
 if DB_DIALECT=='postgres':
  run('INSERT INTO courtflow_private.document_blobs(stored_name,content,content_type,created_at) VALUES(?,?,?,?)',(stored,content,content_type,now()))
  return
 if PRODUCTION: raise RuntimeError('Production document storage is not configured. Use Supabase Storage or Supabase PostgreSQL.')
 UPLOADS.mkdir(parents=True,exist_ok=True)
 (UPLOADS/stored).write_bytes(content)

def load_document(stored):
 if STORAGE_ENABLED:return _supabase_storage_request('GET',stored)
 if DB_DIALECT=='postgres':
  item=one('SELECT content FROM courtflow_private.document_blobs WHERE stored_name=?',(stored,))
  if not item:raise FileNotFoundError(stored)
  return bytes(item['content'])
 path=(UPLOADS/stored).resolve()
 if path.parent!=UPLOADS.resolve() or not path.is_file():raise FileNotFoundError(stored)
 return path.read_bytes()

def scan_upload(content):
 scanner=app.config.get('UPLOAD_SCANNER')
 return bool(scanner(content)) if scanner else True
def timeline(cid,event,desc,day=None,typ='Case'):run('INSERT INTO timeline(case_id,event_date,event,description,related_type,created_at) VALUES(?,?,?,?,?,?)',(cid,day or utc_today().isoformat(),event,desc,typ,now()))
def bootstrap_admin():
 """Create the first administrator only when explicitly configured by the deployer."""
 email=os.environ.get('COURTFLOW_BOOTSTRAP_ADMIN_EMAIL','').strip().lower()
 password=os.environ.get('COURTFLOW_BOOTSTRAP_ADMIN_PASSWORD','')
 if not email and not password:return False
 if not EMAIL_RE.match(email) or len(password)<12 or not re.search(r'[A-Za-z]',password) or not re.search(r'\d',password):
  raise RuntimeError('COURTFLOW_BOOTSTRAP_ADMIN_EMAIL and a 12+ character COURTFLOW_BOOTSTRAP_ADMIN_PASSWORD are required together for first-admin setup.')
 if one('SELECT id FROM users LIMIT 1'):return False
 name=os.environ.get('COURTFLOW_BOOTSTRAP_ADMIN_NAME','CourtFlow Administrator').strip() or 'CourtFlow Administrator'
 try:
  run('INSERT INTO users(name,email,password,role,status,created_at) VALUES(?,?,?,?,?,?)',(name,email,generate_password_hash(password),'ADMIN','Active',now()))
 except Exception:
  if one('SELECT id FROM users WHERE email=?',(email,)):return False
  raise
 app.logger.warning('Initial CourtFlow administrator account created; remove bootstrap credentials from the deployment environment.')
 return True

def init():
 DB.parent.mkdir(parents=True,exist_ok=True)
 if not STORAGE_ENABLED: UPLOADS.mkdir(parents=True,exist_ok=True)
 if DB_DIALECT=='postgres':
  d=db()
  try:
   c=d.cursor();c.execute('SELECT 1 FROM users LIMIT 0');c.execute('SELECT 1 FROM courtflow_private.document_blobs LIMIT 0');d.commit()
  except Exception as exc:
   d.rollback();raise RuntimeError('CourtFlow PostgreSQL schema is missing or incompatible. Apply the Supabase migrations before starting.') from exc
  finally:d.close()
  bootstrap_admin()
  return
 if DB_DIALECT=='mysql':
  init_mysql()
  bootstrap_admin()
  return
 with db() as d:
  d.executescript(SCHEMA)
  request_columns={x['name'] for x in d.execute('PRAGMA table_info(document_requests)').fetchall()}
  if 'due_date' not in request_columns:d.execute('ALTER TABLE document_requests ADD COLUMN due_date TEXT')
  document_columns={x['name'] for x in d.execute('PRAGMA table_info(documents)').fetchall()}
  if 'archived_at' not in document_columns:d.execute('ALTER TABLE documents ADD COLUMN archived_at TEXT')
  session_columns={x['name'] for x in d.execute('PRAGMA table_info(auth_sessions)').fetchall()}
  if 'refresh_hash' not in session_columns:d.execute('ALTER TABLE auth_sessions ADD COLUMN refresh_hash TEXT')
  if 'refresh_expires_at' not in session_columns:d.execute('ALTER TABLE auth_sessions ADD COLUMN refresh_expires_at TEXT')
  d.commit()
 if one('SELECT id FROM users LIMIT 1'):
  return
 if bootstrap_admin():return
 if DATABASE_URL or PRODUCTION or os.environ.get('COURTFLOW_SEED_DEMO')!='1' or not os.environ.get('COURTFLOW_DEMO_PASSWORD'): return
 pw=generate_password_hash(os.environ['COURTFLOW_DEMO_PASSWORD']); people=[('System Administrator','admin@example.com','ADMIN'),('Justice Ananya Rao','judge@example.com','JUDGE'),('Justice Vikram Shah','judge2@example.com','JUDGE'),('Justice Meera Nair','judge3@example.com','JUDGE'),('Adv. Arjun Mehta','lawyer@example.com','LAWYER'),('Adv. Nisha Kapoor','lawyer2@example.com','LAWYER'),('Adv. Farah Khan','lawyer3@example.com','LAWYER'),('Adv. Rohan Das','lawyer4@example.com','LAWYER'),('Adv. Priya Iyer','lawyer5@example.com','LAWYER')]+[(f'Client {i}','client@example.com' if i==1 else f'client{i}@example.com','CLIENT') for i in range(1,11)]
 for i,(n,e,r) in enumerate(people):run('INSERT INTO users(name,email,password,role,phone,created_at) VALUES(?,?,?,?,?,?)',(n,e,pw,r,f'+91 90000 {10000+i}',now()))
 for x in [('District & Sessions Court','D-01','Central Judicial Complex','District Court'),('Family Court','F-02','Central Judicial Complex','Family Court')]:run('INSERT INTO courts(name,number,location,court_type,contact) VALUES(?,?,?,?,?)',(*x,'011-2458 1000'))
 for c,n in [(1,'Courtroom 1'),(1,'Courtroom 4'),(1,'Courtroom 6'),(2,'Family Hall A'),(2,'Family Hall B')]:run('INSERT INTO courtrooms(court_id,number,capacity) VALUES(?,?,?)',(c,n,40))
 specs=[('CR','Criminal','Pending','State v. Rakesh Kumar'),('CIV','Civil','Under Hearing','Mehta Estates v. Green Homes'),('FAM','Family','Evidence','Sharma v. Sharma'),('CIV','Civil','Arguments','Patel Industries v. Horizon Ltd.'),('CR','Criminal','Registered','State v. N. Verma'),('FAM','Family','Pending','Khan v. Khan'),('CIV','Civil','Reserved for Judgment','Rao v. Municipal Council'),('CR','Criminal','Disposed','State v. Ajay Singh'),('CIV','Civil','Under Hearing','Das Traders v. Apex Bank'),('FAM','Family','Pending','Iyer v. Iyer')]
 for i,(p,cat,st,title) in enumerate(specs,1):
  nxt=(utc_today()+timedelta(days=i*3)).isoformat() if st!='Disposed' else None
  # Case #1 is pinned to the three headline demo accounts (judge@, lawyer@, client@example.com)
  # so a fresh install already shows a shared case across all three roles.
  judge_id=2 if i==1 else 2+i%3;lawyer_id=5 if i==1 else 5+i%5;client_id=10 if i==1 else 10+(i-1)%10
  cid=run('INSERT INTO cases(case_number,filing_number,title,case_type,category,filing_date,court_id,courtroom_id,judge_id,plaintiff,defendant,priority,status,next_hearing,description,disposal_date) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(f'{p}/2026/{i:04d}',f'FN/2026/{1000+i}',title,cat+' Petition',cat,f'2026-0{(i%8)+1}-15',2 if cat=='Family' else 1,(i%5)+1,judge_id,f'Petitioner {i}',f'Respondent {i}','High' if i in(1,7) else 'Normal',st,nxt,'A structured demonstration matter for CourtFlow.','2026-08-14' if st=='Disposed' else None));run('INSERT OR IGNORE INTO case_lawyers(case_id,lawyer_id) VALUES(?,?)',(cid,lawyer_id));run('INSERT OR IGNORE INTO case_clients(case_id,client_id) VALUES(?,?)',(cid,client_id));timeline(cid,'Case Filed','Filing accepted and diary number generated',f'2026-0{(i%8)+1}-15');timeline(cid,'Case Registered','Matter registered and assigned to court',f'2026-0{(i%8)+1}-18')
  if nxt:
   run('INSERT INTO hearings(case_id,hearing_date,hearing_time,courtroom_id,judge_id,hearing_type,purpose,status,notes) VALUES(?,?,?,?,?,?,?,?,?)',(cid,nxt,'10:30',(i%5)+1,judge_id,'Regular Hearing','Case review and directions','Scheduled','Please bring all relevant submissions.'));timeline(cid,'Hearing Scheduled',f'Regular hearing fixed for {nxt} at 10:30 AM',nxt,'Hearing')
  else:timeline(cid,'Case Disposed','Final judgment published','2026-08-14','Judgment')
 notify(10,'Hearing reminder','Your case CR/2026/0001 has a hearing scheduled shortly.','Hearing Reminder')
def access(cid,u):
 c=one('SELECT * FROM cases WHERE id=?',(cid,))
 if not c:return None
 if u['role']=='ADMIN' or (u['role']=='JUDGE' and c['judge_id']==u['id']) or (u['role']=='LAWYER' and one('SELECT 1 FROM case_lawyers WHERE case_id=? AND lawyer_id=?',(cid,u['id']))) or (u['role']=='CLIENT' and one('SELECT 1 FROM case_clients WHERE case_id=? AND client_id=?',(cid,u['id']))):return c

# --- Common Case & AI Layer: safe, rule-based explanation with an optional local Ollama supplement. ---
STATUS_TEXT={
 'Filed':'Your case has been filed with the court and is waiting to be registered and assigned for hearing.',
 'Registered':'The case has been registered and assigned to a court and a judge.',
 'Pending':'The case is pending before the court and has not yet reached active hearing.',
 'Under Hearing':'The case is actively being heard by the court; hearings are ongoing.',
 'Evidence':'The court is currently recording evidence in this matter.',
 'Arguments':'Final arguments from both sides are currently being heard.',
 'Reserved for Judgment':'All hearings have concluded and the court is preparing its judgment.',
 'Disposed':'This case has concluded. The court has passed its final judgment.',
 'Withdrawn':'This case has been withdrawn by the filing party and is now closed.',
 'Closed':'This case has been administratively closed.',
 'Settled':'This case has been closed after the parties reached a settlement.',
}
def ai_case_brief(c,pending_requests):
 status=c['status'];base=STATUS_TEXT.get(status,f"The case is currently at the '{status}' stage.")
 explanation=f"{base} It is a {c['category']} matter (case number {c['case_number']}) filed on {c['filing_date']} in {c['court']}, presided over by {c['judge_name'] or 'the assigned judge'}."
 history=all('SELECT event,event_date,description FROM timeline WHERE case_id=? ORDER BY event_date DESC,id DESC LIMIT 5',(c['id'],))
 happened=[f"{x['event_date']}: {x['event']} — {x['description']}" for x in reversed(history)]
 steps=[]
 open_end=status not in ('Disposed','Withdrawn','Closed','Settled')
 if open_end:
  steps.append(f"Attend the next hearing on {c['next_hearing']} at {c['court']}, {c['courtroom'] or 'courtroom to be announced'}." if c.get('next_hearing') else 'No hearing date is fixed yet; watch your notifications for the next scheduling update.')
 for r in pending_requests:steps.append(f"Upload the requested document: \"{r['title']}\".")
 if status=='Reserved for Judgment':steps.append("No action is required from you right now; the court will notify all parties once the judgment is published.")
 if status=='Disposed':steps.append('You may request a certified copy of the judgment from the court registry if required.')
 if not steps:steps.append('Continue monitoring the case timeline and notifications for updates.')
 result={'status_explanation':explanation,'what_happened':happened or ['The case record is available, but no timeline entries have been recorded yet.'],'next_steps':steps,'required_actions':[f"Submit the requested document: {r['title']}" for r in pending_requests] or ['No outstanding document requests are recorded.'],'important_dates':[{'label':'Filing date','date':c['filing_date']},*([{'label':'Next hearing','date':c['next_hearing']}] if c.get('next_hearing') else [])],'source':'rule-based','disclaimer':AI_DISCLAIMER,'generated_at':now()}
 supplement=ollama_case_supplement(c)
 if supplement:result['local_ai_supplement']=supplement;result['source']='rule-based + local Ollama'
 return result

def ollama_case_supplement(c):
 model=os.environ.get('OLLAMA_MODEL','').strip()
 if not model:return None
 context={'category':str(c.get('category',''))[:80],'status':str(c.get('status',''))[:80],'filing_date':str(c.get('filing_date',''))[:20],'next_hearing':str(c.get('next_hearing') or '')[:20]}
 digest=hashlib.sha256(json.dumps([model,context],sort_keys=True).encode()).hexdigest();cached=one('SELECT context_hash,explanation,cached_at FROM ai_summary_cache WHERE case_id=?',(c['id'],))
 if cached and cached['context_hash']==digest:
  try:
   if datetime.fromisoformat(cached['cached_at'])>datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(hours=12):return cached['explanation']
  except ValueError:pass
 try:
  from urllib.request import Request,urlopen
  endpoint=os.environ.get('OLLAMA_URL','http://127.0.0.1:11434').rstrip('/')+'/api/generate'
  prompt='Explain the court case status in plain language using only the supplied structured facts. This is not legal advice. Do not invent events, legal outcomes, deadlines, or recommend a legal strategy. Do not ask for or infer names. Facts: '+json.dumps(context,ensure_ascii=False)
  payload=json.dumps({'model':model,'prompt':prompt,'stream':False,'options':{'num_predict':180,'temperature':0.2}}).encode()
  with urlopen(Request(endpoint,data=payload,headers={'Content-Type':'application/json'}),timeout=8) as response:answer=json.loads(response.read(256*1024).decode('utf-8')).get('response','')
  answer=' '.join(str(answer).split())[:1200]
  if answer:
   run('INSERT OR REPLACE INTO ai_summary_cache(case_id,context_hash,explanation,cached_at) VALUES(?,?,?,?)',(c['id'],digest,answer,now()));return answer
 except Exception as exc:app.logger.info('Local Ollama supplement unavailable (%s). Using rule-based explanation.',type(exc).__name__)
 return None
def case_list(u,q='',status=''):
 s='SELECT c.*,co.name court,co.number court_number,cr.number courtroom,j.name judge_name FROM cases c LEFT JOIN courts co ON co.id=c.court_id LEFT JOIN courtrooms cr ON cr.id=c.courtroom_id LEFT JOIN users j ON j.id=c.judge_id';w=[];a=[]
 if u['role']=='JUDGE':w+=['c.judge_id=?'];a+=[u['id']]
 if u['role']=='LAWYER':s+=' JOIN case_lawyers cl ON cl.case_id=c.id';w+=['cl.lawyer_id=?'];a+=[u['id']]
 if u['role']=='CLIENT':s+=' JOIN case_clients cc ON cc.case_id=c.id';w+=['cc.client_id=?'];a+=[u['id']]
 if q:w+=['(c.case_number LIKE ? OR c.title LIKE ? OR c.plaintiff LIKE ? OR c.defendant LIKE ?)'];a += [f'%{q}%']*4
 if status:w+=['c.status=?'];a+=[status]
 return all(s+(' WHERE '+' AND '.join(w) if w else '')+' ORDER BY CASE WHEN c.next_hearing IS NULL THEN 1 ELSE 0 END,c.next_hearing',a)

@app.get('/')
def home():return render_template('index.html',demo_otp_enabled=not PRODUCTION)
@app.post('/api/auth/login')
def login(): return request_otp()
@app.post('/api/auth/request-otp')
def request_otp():
 d=request.get_json(silent=True) or {};email=str(d.get('email','')).lower().strip();ip=request.remote_addr or 'unknown'
 if not _rate_limit(f'login:{ip}',10,900):return jsonify(error='Too many sign-in attempts. Try again later.'),429
 u=one('SELECT * FROM users WHERE email=?',(email,))
 valid=bool(u and check_password_hash(u['password'],str(d.get('password',''))) and u['status']=='Active' and (not d.get('role') or d.get('role')==u['role']))
 if not valid:return jsonify(error='Invalid credentials or inactive account.'),401
 method=str(d.get('delivery','mobile')).lower()
 if method not in ('email','mobile'):return jsonify(error='Choose Email or Mobile Demo Mode.'),400
 if PRODUCTION and method=='mobile':return jsonify(error='Mobile OTP Demo Mode is disabled in production. Configure email OTP to continue.'),400
 code,challenge=create_otp(u,'login',method)
 if not code:return jsonify(error='Please wait before requesting another code.'),429
 if method=='email':
  try:send_otp_email(u,code,'login')
  except Exception as exc:
   run('UPDATE otp_challenges SET used=1 WHERE id=?',(challenge,));log_email_delivery_failure('OTP',u,code,exc);return jsonify(error='Could not send the verification email. Please try again later.'),503
  return jsonify(message='A verification code was sent to your email.',delivery='email',expires_in=OTP_TTL_SECONDS)
 return jsonify(message='Mobile OTP is Demo Mode. Enter the code displayed below.',delivery='mobile_demo',demo_code=code,expires_in=OTP_TTL_SECONDS)
@app.post('/api/auth/verify-otp')
def verify_otp():
 d=request.get_json(silent=True) or {};email=str(d.get('email','')).lower().strip();challenge,error=verify_otp_challenge(email,'login',d.get('code'))
 if error:return jsonify(error='Too many attempts. Request a new code.' if error=='limited' else 'Invalid or expired verification code.'),429 if error=='limited' else 401
 if PRODUCTION and challenge.get('delivery_method')=='mobile':return jsonify(error='Mobile OTP Demo Mode is disabled in production.'),401
 u=one('SELECT * FROM users WHERE id=?',(challenge['user_id'],))
 if not u or u['status']!='Active':return jsonify(error='Invalid or expired verification code.'),401
 p={k:u[k] for k in ('id','name','email','role')};token,refresh_token=jwt(p,with_refresh=True);audit(p,'LOGIN_OTP_VERIFIED','Authentication',u['id']);return jsonify(token=token,refresh_token=refresh_token,user=p)
@app.post('/api/auth/logout')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def logout(user):
 claims=identity();run('UPDATE auth_sessions SET revoked_at=? WHERE jti=? AND user_id=? AND revoked_at IS NULL',(now(),claims['jti'],user['id']));return jsonify(message='Logged out.')
@app.post('/api/auth/refresh')
def refresh_session():
 d=request.get_json(silent=True) or {};refresh=str(d.get('refresh_token',''));ip=request.remote_addr or 'unknown'
 if not refresh or len(refresh)>256 or not _rate_limit(f'refresh:{ip}',20,900):return jsonify(error='Refresh session is invalid or expired.'),401
 digest=hashlib.sha256(refresh.encode()).hexdigest();conn=db()
 try:
  if DB_DIALECT=='sqlite':conn.execute('BEGIN IMMEDIATE')
  cur=_cursor(conn);query='SELECT * FROM auth_sessions WHERE refresh_hash=? AND revoked_at IS NULL'+(' FOR UPDATE' if DB_DIALECT in ('mysql','postgres') else '')
  cur.execute(_sql(query),[digest]);row=cur.fetchone();session=_normalize_row(row) if row else None
  if not session:conn.rollback();return jsonify(error='Refresh session is invalid or expired.'),401
  if datetime.fromisoformat(session['refresh_expires_at'])<=datetime.now(timezone.utc).replace(tzinfo=None):
   cur.execute(_sql('UPDATE auth_sessions SET revoked_at=? WHERE jti=?'),[now(),session['jti']]);conn.commit();return jsonify(error='Refresh session is invalid or expired.'),401
  cur.execute(_sql('UPDATE auth_sessions SET revoked_at=? WHERE jti=? AND revoked_at IS NULL'),[now(),session['jti']])
  if cur.rowcount!=1:conn.rollback();return jsonify(error='Refresh session is invalid or expired.'),401
  conn.commit()
 except Exception:conn.rollback();raise
 finally:conn.close()
 user=one("SELECT id,name,email,role FROM users WHERE id=? AND status='Active'",(session['user_id'],))
 if not user:return jsonify(error='Refresh session is invalid or expired.'),401
 token,new_refresh=jwt(user,with_refresh=True);return jsonify(token=token,refresh_token=new_refresh,user=user)
@app.post('/api/auth/register')
def register():
 d=request.get_json(silent=True) or {}
 name=str(d.get('name','')).strip();email=str(d.get('email','')).strip().lower();password=str(d.get('password',''))
 if not name or not EMAIL_RE.match(email) or len(password)<12 or not re.search(r'[A-Za-z]',password) or not re.search(r'\d',password):return jsonify(error='Name, valid email and a password of at least 12 characters with letters and numbers are required.'),400
 try:uid=run('INSERT INTO users(name,email,password,role,phone,created_at) VALUES(?,?,?,?,?,?)',(name,email,generate_password_hash(password),'CLIENT',str(d.get('phone','')).strip(),now()))
 except Exception as exc:
  if 'integrity' in str(type(exc)).lower() or 'duplicate' in str(exc).lower():return jsonify(error='That email is already registered.'),409
  raise
 return jsonify(message='Registration successful. You can now sign in.',id=uid),201
@app.post('/api/auth/forgot-password')
def forgot():
 d=request.get_json(silent=True) or {};email=str(d.get('email','')).lower().strip();method=str(d.get('delivery','mobile')).lower();ip=request.remote_addr or 'unknown'
 if method not in ('email','mobile'):return jsonify(error='Choose Email or Mobile Demo Mode.'),400
 if PRODUCTION and method=='mobile':return jsonify(error='Mobile OTP Demo Mode is disabled in production. Configure email OTP to continue.'),400
 result={'message':'If the account exists, reset instructions have been sent.','delivery':'email' if method=='email' else 'mobile_demo','expires_in':OTP_TTL_SECONDS}
 if not _rate_limit(f'reset-request:{ip}:{email}',5,900):return jsonify(error='Please wait before requesting another reset code.'),429
 u=one("SELECT * FROM users WHERE email=? AND status='Active'",(email,))
 target=u or {'id':0,'email':email}
 code,challenge=create_otp(target,'reset',method)
 if not code:return jsonify(error='Please wait before requesting another code.'),429
 if method=='email':
  try:
   if u:send_otp_email(u,code,'password reset')
  except Exception as exc:
   run('UPDATE otp_challenges SET used=1 WHERE id=?',(challenge,));log_email_delivery_failure('Password reset',u,code,exc);return jsonify(**result)
  return jsonify(**result)
 return jsonify(**(result|{'demo_code':code}))
@app.post('/api/auth/reset-password')
def reset_password():
 d=request.get_json(silent=True) or {};email=str(d.get('email','')).lower().strip();password=str(d.get('password',''))
 if len(password)<12 or not re.search(r'[A-Za-z]',password) or not re.search(r'\d',password):return jsonify(error='Use at least 12 characters with letters and numbers.'),400
 challenge,error=verify_otp_challenge(email,'reset',d.get('code'))
 if error:return jsonify(error='Too many attempts. Request a new code.' if error=='limited' else 'Invalid or expired reset code.'),429 if error=='limited' else 401
 if PRODUCTION and challenge.get('delivery_method')=='mobile':return jsonify(error='Mobile OTP Demo Mode is disabled in production.'),401
 account=one("SELECT id FROM users WHERE id=? AND status='Active'",(challenge['user_id'],))
 if account:run('UPDATE users SET password=? WHERE id=?',(generate_password_hash(password),challenge['user_id']))
 run('UPDATE auth_sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL',(now(),challenge['user_id']))
 return jsonify(message='If the account exists, password reset instructions have been processed.')

@app.get('/api/dashboard')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def dashboard(user):
 cs=case_list(user);today=utc_today().isoformat();sql="SELECT h.*,c.case_number,c.title,cr.number courtroom FROM hearings h JOIN cases c ON c.id=h.case_id LEFT JOIN courtrooms cr ON cr.id=h.courtroom_id WHERE h.hearing_date>=? AND h.status='Scheduled'";a=[today]
 if user['role']=='JUDGE':sql+=' AND h.judge_id=?';a+=[user['id']]
 elif user['role']=='LAWYER':sql+=' AND EXISTS(SELECT 1 FROM case_lawyers x WHERE x.case_id=c.id AND x.lawyer_id=?)';a+=[user['id']]
 elif user['role']=='CLIENT':sql+=' AND EXISTS(SELECT 1 FROM case_clients x WHERE x.case_id=c.id AND x.client_id=?)';a+=[user['id']]
 hs=all(sql+' ORDER BY h.hearing_date,h.hearing_time LIMIT 10000',a); extra={}; action_items={}
 if user['role']=='ADMIN':
  extra={x['role'].lower()+'s':x['count'] for x in all('SELECT role,COUNT(*) count FROM users GROUP BY role')}
  action_items['pending_filings']=all("SELECT f.id,f.case_id,c.case_number,c.title,u.name submitter,f.created_at FROM case_filings f JOIN cases c ON c.id=f.case_id JOIN users u ON u.id=f.submitted_by WHERE f.status='Pending' ORDER BY f.created_at LIMIT 10")
  action_items['pending_certified_copies']=all("SELECT r.id,r.case_id,c.case_number,u.name requester,r.created_at FROM certified_copy_requests r JOIN cases c ON c.id=r.case_id JOIN users u ON u.id=r.requested_by WHERE r.status='Pending' ORDER BY r.created_at LIMIT 10")
 elif user['role']=='LAWYER':
  extra={'clients':one('SELECT COUNT(DISTINCT cc.client_id) count FROM case_clients cc JOIN case_lawyers cl ON cl.case_id=cc.case_id WHERE cl.lawyer_id=?',(user['id'],))['count']}
  action_items['pending_lawyer_requests']=all("SELECT r.id,r.case_id,c.case_number,c.title,u.name client_name,r.created_at FROM lawyer_requests r JOIN users u ON u.id=r.client_id LEFT JOIN cases c ON c.id=r.case_id WHERE r.lawyer_id=? AND r.status='Pending' ORDER BY r.created_at LIMIT 10",(user['id'],))
  action_items['unread_messages']=one('SELECT COUNT(*) count FROM case_messages WHERE recipient_id=? AND read_at IS NULL',(user['id'],))['count']
 elif user['role']=='CLIENT':
  action_items['pending_document_requests']=all("SELECT dr.id,dr.case_id,c.case_number,dr.title,dr.due_date,dr.created_at FROM document_requests dr JOIN cases c ON c.id=dr.case_id JOIN case_clients cc ON cc.case_id=dr.case_id WHERE cc.client_id=? AND dr.status='Pending' ORDER BY dr.created_at LIMIT 10",(user['id'],))
  action_items['unread_messages']=one('SELECT COUNT(*) count FROM case_messages WHERE recipient_id=? AND read_at IS NULL',(user['id'],))['count']
 elif user['role']=='JUDGE':
  action_items['draft_orders']=all("SELECT o.id,o.case_id,c.case_number,o.title FROM orders_tbl o JOIN cases c ON c.id=o.case_id WHERE o.status='Draft' AND c.judge_id=? ORDER BY o.id DESC LIMIT 10",(user['id'],))
  action_items['draft_judgments']=all("SELECT j.id,j.case_id,c.case_number,j.title FROM judgments j JOIN cases c ON c.id=j.case_id WHERE j.status='Draft' AND c.judge_id=? ORDER BY j.id DESC LIMIT 10",(user['id'],))
 return jsonify(summary={'total':len(cs),'active':sum(x['status'] not in TERMINAL_CASE_STATUSES for x in cs),'pending':sum(x['status'] in('Pending','Registered') for x in cs),'disposed':sum(x['status']=='Disposed' for x in cs),'today':one("SELECT COUNT(*) count FROM hearings h JOIN cases c ON c.id=h.case_id WHERE h.hearing_date=? AND h.status='Scheduled'"+(" AND h.judge_id=?" if user['role']=='JUDGE' else " AND EXISTS(SELECT 1 FROM case_lawyers x WHERE x.case_id=c.id AND x.lawyer_id=?)" if user['role']=='LAWYER' else " AND EXISTS(SELECT 1 FROM case_clients x WHERE x.case_id=c.id AND x.client_id=?)" if user['role']=='CLIENT' else ''),([today,user['id']] if user['role']!='ADMIN' else [today]))['count'],**extra},upcoming=hs,chart=all('SELECT status,COUNT(*) count FROM cases GROUP BY status') if user['role']=='ADMIN' else [],recent=cs[:5],action_items=action_items)
@app.get('/api/cases')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def cases(user):
 try:limit=max(1,min(100,int(request.args.get('limit',50))));offset=max(0,int(request.args.get('offset',0)))
 except (ValueError,TypeError):return jsonify(error='Pagination values must be positive integers.'),400
 data=case_list(user,request.args.get('q','').strip(),request.args.get('status','').strip());return jsonify(cases=data[offset:offset+limit],total=len(data),limit=limit,offset=offset)
@app.get('/api/lawyers')
@required('CLIENT')
def lawyer_directory(user):
 q=request.args.get('q','').strip()
 args=[];sql="SELECT id,name,email FROM users WHERE role='LAWYER' AND status='Active'"
 if q:sql+=" AND (name LIKE ? OR email LIKE ?)";args=[f'%{q}%',f'%{q}%']
 return jsonify(lawyers=all(sql+' ORDER BY name LIMIT 100',args))
@app.post('/api/lawyer-requests')
@required('CLIENT')
def request_lawyer(user):
 d=request.get_json() or {};cid=d.get('case_id')
 c=None
 if cid:
  try:cid=int(cid)
  except (TypeError,ValueError):return jsonify(error='Select a valid case.'),400
  c=access(cid,user)
  if not c:return jsonify(error='Case not found or it is not assigned to your client account.'),404
 try: lawyer_id=int(d.get('lawyer_id'))
 except (ValueError,TypeError):return jsonify(error='Select a valid lawyer.'),400
 lawyer=one("SELECT id FROM users WHERE id=? AND role='LAWYER' AND status='Active'",(lawyer_id,))
 if not lawyer:return jsonify(error='That lawyer profile is unavailable.'),404
 if c and one('SELECT 1 FROM case_lawyers WHERE case_id=? AND lawyer_id=?',(cid,lawyer['id'])):return jsonify(error='This lawyer is already assigned to your case.'),409
 if one("SELECT id FROM lawyer_requests WHERE client_id=? AND lawyer_id=? AND case_id IS ? AND status='Pending'",(user['id'],lawyer['id'],cid)):return jsonify(error='You already have a pending request for this lawyer and case.'),409
 rid=run('INSERT INTO lawyer_requests(client_id,lawyer_id,case_id,message,status,created_at) VALUES(?,?,?,?,?,?)',(user['id'],lawyer['id'],cid,d.get('message','').strip(),'Pending',now()))
 matter=f" for {c['case_number']}" if c else ''
 notify(lawyer['id'],'New client request',f"{user['name']} has requested representation{matter}.",'Client Request');audit(user,'REQUEST_LAWYER','Lawyer Requests',rid)
 return jsonify(message='Your request was sent to the lawyer.',id=rid),201
@app.get('/api/lawyer-requests')
@required('LAWYER')
def lawyer_requests(user):
 return jsonify(requests=all('SELECT r.id,r.case_id,r.message,r.status,r.created_at,r.responded_at,u.name client_name,c.case_number,c.title,c.category FROM lawyer_requests r JOIN users u ON u.id=r.client_id LEFT JOIN cases c ON c.id=r.case_id WHERE r.lawyer_id=? ORDER BY CASE r.status WHEN \'Pending\' THEN 0 ELSE 1 END,r.created_at DESC',(user['id'],)))
@app.patch('/api/lawyer-requests/<int:rid>')
@required('LAWYER')
def respond_lawyer_request(rid,user):
 d=request.get_json() or {};status=d.get('status')
 if status not in ('Accepted','Declined'):return jsonify(error='Choose accept or decline for this request.'),400
 r=one('SELECT * FROM lawyer_requests WHERE id=? AND lawyer_id=?',(rid,user['id']))
 if not r:return jsonify(error='Request not found.'),404
 if r['status']!='Pending':return jsonify(error='This request has already been answered.'),409
 c=one('SELECT case_number FROM cases WHERE id=?',(r['case_id'],)) if r['case_id'] else None
 run('UPDATE lawyer_requests SET status=?,responded_at=? WHERE id=?',(status,now(),rid))
 if status=='Accepted' and r['case_id']:run('INSERT OR IGNORE INTO case_lawyers(case_id,lawyer_id) VALUES(?,?)',(r['case_id'],user['id']))
 title='Lawyer accepted your request' if status=='Accepted' else 'Lawyer declined your request'
 body=f"{user['name']} {status.lower()} your request for {c['case_number']}." if c else f"{user['name']} {status.lower()} your request to discuss representation."
 notify(r['client_id'],title,body,'Client Request');audit(user,f'{status.upper()}_CLIENT_REQUEST','Lawyer Requests',rid)
 if status=='Accepted' and c:timeline(r['case_id'],'Lawyer Joined Case',f"{user['name']} accepted the client's request to represent them.",typ='Assignment')
 return jsonify(message=f'Request {status.lower()}. The client has been notified.')
@app.post('/api/cases')
@required('ADMIN','CLIENT','LAWYER')
def create_case(user):
 d=request.get_json() or {};need=['title','category','court_id','judge_id','plaintiff','defendant'];parties=d.get('parties',[])
 if not isinstance(parties,list) or len(parties)>50 or any(not isinstance(p,dict) or not str(p.get('name','')).strip() or p.get('role') not in ('Plaintiff','Defendant','Petitioner','Respondent','Prosecutor','Representative') for p in parties):return jsonify(error='Parties must be a list of named people with a valid role.'),400
 if user['role'] in ('CLIENT','LAWYER'):
  need=['title','category','plaintiff','defendant']
  if any(not isinstance(d.get(x),str) or not d.get(x).strip() for x in need):return jsonify(error='Case title, category and both party names are required.'),400
  if d.get('category') not in ('Civil','Criminal','Family','Commercial','Other'):return jsonify(error='Choose a valid case category.'),400
  d['court_id']=None;d['judge_id']=None;d['courtroom_id']=None;d['priority']='Normal';d['is_public']=False
 elif any(not d.get(x) for x in need):return jsonify(error='Please complete all required case fields.'),400
 if any(not isinstance(d.get(x),str) or not d[x].strip() for x in ('title','category','plaintiff','defendant')):return jsonify(error='Case title, category and party names must be text values.'),400
 if d.get('category') not in ('Civil','Criminal','Family','Commercial','Other'):return jsonify(error='Choose a valid case category.'),400
 if d.get('next_hearing'):
  try: day=date.fromisoformat(d['next_hearing'])
  except (ValueError,TypeError):return jsonify(error='Enter a valid hearing date.'),400
  if day<datetime.now(timezone.utc).date():return jsonify(error='A hearing cannot be scheduled in the past.'),400
 for field in ('court_id','courtroom_id','judge_id','lawyer_id','client_id'):
  if d.get(field):
   try:d[field]=int(d[field])
   except (ValueError,TypeError):return jsonify(error=f'{field} must be a numeric ID.'),400
 if user['role']=='ADMIN':
  ref_err=_validate_case_assignments(d.get('court_id'),d.get('courtroom_id'),d.get('judge_id'),d.get('lawyer_id'),d.get('client_id'),require_court_judge=True)
  if ref_err:return jsonify(error=ref_err),400
 if 'is_public' in d and d['is_public'] not in (True,False,0,1,'0','1'):return jsonify(error='Choose a valid visibility setting.'),400
 pre={'Criminal':'CR','Civil':'CIV','Family':'FAM'}.get(d['category'],'GEN');today_utc=utc_today();year=today_utc.year;n=next_case_number(pre,year);num=f'{pre}/{year}/{n:04d}';submitted=user['role'] in ('CLIENT','LAWYER');cid=run('INSERT INTO cases(case_number,filing_number,title,case_type,category,filing_date,court_id,courtroom_id,judge_id,plaintiff,defendant,priority,status,next_hearing,description,is_public) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(num,d.get('filing_number',f'FN/{year}/{1000+n}'),d['title'],d.get('case_type',d['category']+' Petition'),d['category'],today_utc.isoformat(),d.get('court_id'),d.get('courtroom_id') or None,d.get('judge_id'),d['plaintiff'],d['defendant'],d.get('priority','Normal'),'Filed',d.get('next_hearing') or None,d.get('description',''),int(d.get('is_public',d['category'] not in ('Criminal','Family')))));timeline(cid,'Case Filing Submitted' if submitted else 'Case Filed','Submitted for court staff review' if submitted else 'Case registered by court administration');audit(user,'SUBMIT_CASE_FILING' if submitted else 'CREATE_CASE','Cases',cid)
 party_rows=[{'name':d['plaintiff'].strip(),'role':'Plaintiff'},{'name':d['defendant'].strip(),'role':'Defendant'}]+parties
 for party in party_rows:run('INSERT INTO case_parties(case_id,name,party_role,represented_by,created_at) VALUES(?,?,?,?,?)',(cid,party['name'].strip(),party['role'],str(party.get('represented_by',''))[:255],now()))
 if submitted:
  run('INSERT INTO case_filings(case_id,submitted_by,status,created_at) VALUES(?,?,?,?)',(cid,user['id'],'Pending',now()))
  if user['role']=='CLIENT':run('INSERT OR IGNORE INTO case_clients(case_id,client_id) VALUES(?,?)',(cid,user['id']))
  else:run('INSERT OR IGNORE INTO case_lawyers(case_id,lawyer_id) VALUES(?,?)',(cid,user['id']))
  for admin in all("SELECT id FROM users WHERE role='ADMIN' AND status='Active'"):notify(admin['id'],'Case filing awaiting review',f'{num} has been submitted for court review.','Filing')
  return jsonify(message='Filing submitted for court staff review.',id=cid,case_number=num,filing_status='Pending'),201
 notify(d['judge_id'],'New case assigned',f'{num} has been assigned to you.','Assignment')
 lawyer_id=d.get('lawyer_id') or None;client_id=d.get('client_id') or None
 if lawyer_id:lawyer_id=int(lawyer_id);run('INSERT OR IGNORE INTO case_lawyers(case_id,lawyer_id) VALUES(?,?)',(cid,lawyer_id));notify(lawyer_id,'New case assigned',f'{num} has been assigned to you as counsel.','Assignment')
 if client_id:client_id=int(client_id);run('INSERT OR IGNORE INTO case_clients(case_id,client_id) VALUES(?,?)',(cid,client_id));notify(client_id,'Case registered',f'{num} has been registered under your account.','Assignment')
 return jsonify(message='Case registered successfully.',id=cid,case_number=num),201
@app.get('/api/filings')
@required('ADMIN')
def pending_filings(user):return jsonify(filings=all("SELECT f.*,c.case_number,c.title,c.category,c.plaintiff,c.defendant,u.name submitter FROM case_filings f JOIN cases c ON c.id=f.case_id JOIN users u ON u.id=f.submitted_by WHERE f.status='Pending' ORDER BY f.created_at LIMIT 500"))
@app.patch('/api/filings/<int:fid>')
@required('ADMIN')
def review_filing(fid,user):
 d=request.get_json(silent=True) or {};status=d.get('status');filing=one('SELECT * FROM case_filings WHERE id=?',(fid,))
 if not filing:return jsonify(error='Filing not found.'),404
 if filing['status']!='Pending':return jsonify(error='This filing has already been reviewed.'),409
 if status not in ('Accepted','Rejected'):return jsonify(error='Choose Accepted or Rejected.'),400
 c=one('SELECT * FROM cases WHERE id=?',(filing['case_id'],))
 if status=='Accepted':
  try:court=int(d.get('court_id'));judge=int(d.get('judge_id'))
  except (TypeError,ValueError):return jsonify(error='A court and judge are required to register the filing.'),400
  room=None
  if d.get('courtroom_id'):
   try:room=int(d['courtroom_id'])
   except (ValueError,TypeError):return jsonify(error='Courtroom ID must be numeric.'),400
  lawyer_id=d.get('lawyer_id') or None
  if lawyer_id:
   try:lawyer_id=int(lawyer_id)
   except (ValueError,TypeError):return jsonify(error='Lawyer ID must be numeric.'),400
  client_id=d.get('client_id') or None
  if client_id:
   try:client_id=int(client_id)
   except (ValueError,TypeError):return jsonify(error='Client ID must be numeric.'),400
  ref_err=_validate_case_assignments(court,room,judge,lawyer_id,client_id,require_court_judge=True)
  if ref_err:return jsonify(error=ref_err),400
  run("UPDATE cases SET court_id=?,courtroom_id=?,judge_id=?,status='Registered' WHERE id=?",(court,room,judge,c['id']));run('UPDATE case_filings SET status=?,reviewed_by=?,review_note=?,reviewed_at=? WHERE id=?',(status,user['id'],str(d.get('review_note',''))[:1000],now(),fid));notify(judge,'New case assigned',f"{c['case_number']} has been registered and assigned to you.",'Assignment')
  if lawyer_id:run('INSERT OR IGNORE INTO case_lawyers(case_id,lawyer_id) VALUES(?,?)',(c['id'],lawyer_id));notify(lawyer_id,'Case assigned',f"{c['case_number']} has been assigned to you as counsel.",'Assignment')
  if client_id:run('INSERT OR IGNORE INTO case_clients(case_id,client_id) VALUES(?,?)',(c['id'],client_id));notify(client_id,'Case access granted',f"You now have access to {c['case_number']}.",'Assignment')
 else:run('UPDATE case_filings SET status=?,reviewed_by=?,review_note=?,reviewed_at=? WHERE id=?',(status,user['id'],str(d.get('review_note',''))[:1000],now(),fid))
 timeline(c['id'],f'Filing {status}',str(d.get('review_note','Court staff reviewed the filing.'))[:1000]);audit(user,f'{status.upper()}_CASE_FILING','Case Filings',fid);notify(filing['submitted_by'],f'Case filing {status.lower()}',f"Filing for {c['case_number']} was {status.lower()}.",'Filing')
 return jsonify(message=f'Filing {status.lower()}.')
@app.post('/api/cases/<int:cid>/assign')
@required('ADMIN')
def assign_case(cid,user):
 c=one('SELECT * FROM cases WHERE id=?',(cid,))
 if not c:return jsonify(error='Case not found.'),404
 d=request.get_json() or {};lawyer_id=d.get('lawyer_id') or None;client_id=d.get('client_id') or None
 try:
  lawyer_id=int(lawyer_id) if lawyer_id else None;client_id=int(client_id) if client_id else None
 except (ValueError,TypeError):return jsonify(error='Lawyer and client IDs must be numeric.'),400
 if not lawyer_id and not client_id:return jsonify(error='Choose a lawyer or a client to assign.'),400
 ref_err=_validate_case_assignments(lawyer_id=lawyer_id,client_id=client_id)
 if ref_err:return jsonify(error=ref_err),400
 if lawyer_id:lawyer_id=int(lawyer_id);run('INSERT OR IGNORE INTO case_lawyers(case_id,lawyer_id) VALUES(?,?)',(cid,lawyer_id));notify(lawyer_id,'Case assigned',f"{c['case_number']} has been assigned to you as counsel.",'Assignment')
 if client_id:client_id=int(client_id);run('INSERT OR IGNORE INTO case_clients(case_id,client_id) VALUES(?,?)',(cid,client_id));notify(client_id,'Case access granted',f"You now have access to {c['case_number']}.",'Assignment')
 timeline(cid,'Parties Updated','Additional lawyer/client access granted by court administration',typ='Case');audit(user,'ASSIGN_CASE_PARTY','Cases',cid);return jsonify(message='Assigned successfully.')
@app.patch('/api/cases/<int:cid>/visibility')
@required('ADMIN')
def case_visibility(cid,user):
 d=request.get_json() or {};value=d.get('is_public')
 if value not in (True,False,0,1):return jsonify(error='Choose a valid public visibility setting.'),400
 c=one('SELECT id FROM cases WHERE id=?',(cid,))
 if not c:return jsonify(error='Case not found.'),404
 run('UPDATE cases SET is_public=? WHERE id=?',(int(value),cid));audit(user,'CHANGE_PUBLIC_VISIBILITY','Cases',cid);return jsonify(message='Case visibility updated.')
@app.patch('/api/cases/<int:cid>/status')
@required('ADMIN','JUDGE')
def update_case_status(cid,user):
 c=access(cid,user)
 if not c:return jsonify(error='Case not found or access denied.'),404
 d=request.get_json(silent=True) or {};status=d.get('status')
 if status not in CASE_STATUSES or status in TERMINAL_CASE_STATUSES:return jsonify(error='Choose a valid active case stage.'),400
 if status not in CASE_TRANSITIONS.get(c['status'],set()):return jsonify(error='This case status transition is not allowed.'),409
 run('UPDATE cases SET status=? WHERE id=?',(status,cid));timeline(cid,'Case Stage Updated',f"Stage updated from {c['status']} to {status}",typ='Case');audit(user,'UPDATE_CASE_STATUS','Cases',cid)
 return jsonify(message=f'Case status updated to {status}.',status=status)
@app.get('/api/cases/<int:cid>')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def detail(cid,user):
 if not access(cid,user):return jsonify(error='Case not found or access is denied.'),404
 c=one('SELECT c.*,co.name court,co.number court_number,cr.number courtroom,j.name judge_name FROM cases c LEFT JOIN courts co ON co.id=c.court_id LEFT JOIN courtrooms cr ON cr.id=c.courtroom_id LEFT JOIN users j ON j.id=c.judge_id WHERE c.id=?',(cid,));docs='SELECT d.*,u.name uploader FROM documents d JOIN users u ON u.id=d.uploaded_by WHERE d.case_id=? AND d.archived_at IS NULL';docargs=(cid,)
 if user['role']=='CLIENT':docs+=' AND (d.client_visible=1 OR d.uploaded_by=?)';docargs=(cid,user['id'])
 out={'case':c,'parties':all('SELECT id,name,party_role,represented_by FROM case_parties WHERE case_id=? ORDER BY id',(cid,)),'lawyers':all('SELECT u.id,u.name,u.email,u.phone FROM users u JOIN case_lawyers x ON x.lawyer_id=u.id WHERE x.case_id=?',(cid,)),'clients':all('SELECT u.id,u.name,u.email,u.phone FROM users u JOIN case_clients x ON x.client_id=u.id WHERE x.case_id=?',(cid,)),'hearings':all('SELECT h.*,cr.number courtroom FROM hearings h LEFT JOIN courtrooms cr ON cr.id=h.courtroom_id WHERE h.case_id=? ORDER BY hearing_date DESC',(cid,)),'documents':all(docs,docargs),'timeline':all('SELECT * FROM timeline WHERE case_id=? ORDER BY event_date DESC,id DESC',(cid,)),'orders':all("SELECT * FROM orders_tbl WHERE case_id=? AND (status='Published' OR ?) ORDER BY published_at DESC,id DESC",(cid,int(user['role'] in ('ADMIN','JUDGE')))),'judgment':one("SELECT * FROM judgments WHERE case_id=? AND (status='Published' OR ?) ORDER BY id DESC LIMIT 1",(cid,int(user['role'] in ('ADMIN','JUDGE')))),'document_requests':all('SELECT dr.*,u.name requested_by_name FROM document_requests dr JOIN users u ON u.id=dr.requested_by WHERE dr.case_id=? ORDER BY dr.created_at DESC',(cid,)),'client_summaries':all('SELECT cs.*,u.name lawyer_name FROM case_summaries cs JOIN users u ON u.id=cs.lawyer_id WHERE cs.case_id=? ORDER BY cs.created_at DESC',(cid,))}
 if user['role'] in ('ADMIN','JUDGE'):out['proceedings']=all('SELECT * FROM proceedings WHERE case_id=? ORDER BY proceeding_date DESC',(cid,))
 if user['role']=='LAWYER':out['notes']=all('SELECT * FROM lawyer_notes WHERE case_id=? AND lawyer_id=? ORDER BY created_at DESC',(cid,user['id']))
 return jsonify(**out)

@app.get('/api/hearings')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def hearings(user):
 cs=case_list(user);ids=[x['id'] for x in cs]
 if not ids:return jsonify(hearings=[])
 marks=','.join('?'*len(ids));return jsonify(hearings=all(f'SELECT h.*,c.case_number,c.title,cr.number courtroom,j.name judge_name FROM hearings h JOIN cases c ON c.id=h.case_id LEFT JOIN courtrooms cr ON cr.id=h.courtroom_id LEFT JOIN users j ON j.id=h.judge_id WHERE h.case_id IN ({marks}) ORDER BY h.hearing_date,h.hearing_time',ids))
@app.post('/api/hearings')
@required('ADMIN','JUDGE')
def schedule(user):
 d=request.get_json(silent=True) or {};c=access(d.get('case_id'),user)
 if not c:return jsonify(error='Case not found or access denied.'),404
 if c['status'] in TERMINAL_CASE_STATUSES:return jsonify(error='Cannot schedule hearings for a closed or disposed case.'),409
 judge_id=d.get('judge_id') or c['judge_id']
 if judge_id:
  try:judge_id=int(judge_id)
  except (ValueError,TypeError):return jsonify(error='Judge ID must be numeric.'),400
 if not judge_id or not one("SELECT id FROM users WHERE id=? AND role='JUDGE' AND status='Active'",(judge_id,)):return jsonify(error='Assign an active judge before scheduling a hearing.'),400
 day=d.get('hearing_date','')
 try: parsed=date.fromisoformat(day)
 except (ValueError,TypeError): return jsonify(error='Enter a valid hearing date.'),400
 if parsed<utc_today():return jsonify(error='A hearing cannot be scheduled in the past.'),400
 tm=d.get('hearing_time','10:30');room=d.get('courtroom_id') if d.get('courtroom_id') not in (None,'') else c['courtroom_id']
 if room is not None:
  try:room=int(room)
  except (ValueError,TypeError):return jsonify(error='Courtroom ID must be numeric.'),400
  if c.get('court_id') and not one("SELECT id FROM courtrooms WHERE id=? AND court_id=? AND status='Active'",(room,c['court_id'])):return jsonify(error='Choose an active courtroom from the case court.'),400
  if not c.get('court_id') and not one("SELECT id FROM courtrooms WHERE id=? AND status='Active'",(room,)):return jsonify(error='Choose an active courtroom.'),400
 try:tm=datetime.strptime(tm,'%H:%M').strftime('%H:%M')
 except (ValueError,TypeError):return jsonify(error='Enter a valid 24-hour hearing time (HH:MM).'),400
 hid=book_hearing(c['id'],day,tm,room,judge_id,d.get('hearing_type','Regular Hearing'),d.get('purpose','Case review'),d.get('notes',''))
 if not hid:return jsonify(error='The judge or courtroom is already booked at that date and time.'),409
 run('UPDATE cases SET next_hearing=? WHERE id=?',(day,c['id']));timeline(c['id'],'Hearing Scheduled',f"{d.get('hearing_type','Regular Hearing')} scheduled at {tm}",day,'Hearing')
 for x in all('SELECT lawyer_id id FROM case_lawyers WHERE case_id=? UNION SELECT client_id id FROM case_clients WHERE case_id=?',(c['id'],c['id'])):notify(x['id'],'Hearing scheduled',f"{c['case_number']} is listed on {d['hearing_date']}.",'Hearing Reminder')
 audit(user,'SCHEDULE_HEARING','Hearings',hid);return jsonify(message='Hearing scheduled and affected parties notified.',id=hid),201
@app.post('/api/hearings/<int:hid>/proceedings')
@required('JUDGE')
def proceeding(hid,user):
 h=one('SELECT * FROM hearings WHERE id=?',(hid,));c=access(h['case_id'],user) if h else None
 if not c:return jsonify(error='Access denied.'),403
 if c['status'] in TERMINAL_CASE_STATUSES or h['status']=='Cancelled':return jsonify(error='Cannot record proceedings for a closed case or cancelled hearing.'),409
 d=request.get_json(silent=True) or {}
 next_hearing=(d.get('next_hearing') or '').strip() or None
 if next_hearing:
  try:parsed_next=date.fromisoformat(next_hearing)
  except (ValueError,TypeError):return jsonify(error='Enter a valid next hearing date (YYYY-MM-DD).'),400
  if parsed_next<utc_today():return jsonify(error='Next hearing date cannot be in the past.'),400
 target_status=d.get('case_status')
 if target_status:
  if target_status not in CASE_TRANSITIONS.get(c['status'],set()) or target_status in TERMINAL_CASE_STATUSES:return jsonify(error='This case stage transition is not allowed.'),409
 elif c['status'] in ('Registered','Pending'):
  target_status='Under Hearing'
 run('INSERT INTO proceedings(case_id,hearing_id,proceeding_date,proceedings,arguments,evidence,decision_action,next_hearing,judge_notes,created_by) VALUES(?,?,?,?,?,?,?,?,?,?)',(c['id'],hid,utc_today().isoformat(),d.get('proceedings',''),d.get('arguments',''),d.get('evidence',''),d.get('decision_action',''),next_hearing,d.get('judge_notes',''),user['id']));run("UPDATE hearings SET status='Completed',notes=? WHERE id=?",(d.get('proceedings',''),hid));run('DELETE FROM hearing_reservations WHERE hearing_id=?',(hid,))
 if target_status:run('UPDATE cases SET status=? WHERE id=?',(target_status,c['id']))
 timeline(c['id'],'Proceedings Recorded',d.get('decision_action') or 'Proceedings added by presiding judge',typ='Proceeding');audit(user,'RECORD_PROCEEDINGS','Proceedings',hid)
 for x in all('SELECT lawyer_id id FROM case_lawyers WHERE case_id=? UNION SELECT client_id id FROM case_clients WHERE case_id=?',(c['id'],c['id'])):notify(x['id'],'Proceedings recorded',f"{c['case_number']}: the court recorded proceedings for the hearing on {h['hearing_date']}.",'Proceeding')
 return jsonify(message='Proceedings recorded.')
@app.post('/api/documents')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def document(user):
 cid=request.form.get('case_id',type=int);c=access(cid,user);f=request.files.get('file');ext=f.filename.rsplit('.',1)[-1].lower() if f and '.' in f.filename else ''
 if not c:return jsonify(error='Case not found or access denied.'),404
 if not f or not f.filename or ext not in ALLOWED:return jsonify(error='Only PDF, DOC, DOCX, JPG and PNG files are allowed.'),400
 mime_ok={
  'pdf':{'application/pdf','application/x-pdf','application/acrobat','applications/vnd.pdf','text/pdf','text/x-pdf'},
  'doc':{'application/msword','application/x-ole-storage','application/vnd.ms-word','application/octet-stream'},
  'docx':{'application/vnd.openxmlformats-officedocument.wordprocessingml.document','application/zip','application/x-zip-compressed','application/octet-stream'},
  'jpg':{'image/jpeg','image/pjpeg'},
  'jpeg':{'image/jpeg','image/pjpeg'},
  'png':{'image/png','image/x-png'},
 }
 if f.mimetype not in mime_ok.get(ext,set()):return jsonify(error='The file MIME type does not match an allowed document type.'),400
 content=f.stream.read(10*1024*1024+1);f.stream.seek(0)
 if not content or len(content)>10*1024*1024:return jsonify(error='The file is empty or exceeds the 10 MB limit.'),400
 signatures={'pdf':content.startswith(b'%PDF-') and b'%%EOF' in content[-1024:],'doc':content.startswith(bytes.fromhex('D0CF11E0A1B11AE1')),'docx':content.startswith(b'PK\x03\x04'),'jpg':len(content)>4 and content.startswith(b'\xff\xd8\xff') and content.endswith(b'\xff\xd9'),'jpeg':len(content)>4 and content.startswith(b'\xff\xd8\xff') and content.endswith(b'\xff\xd9'),'png':content.startswith(bytes.fromhex('89504E470D0A1A0A')) and b'IEND' in content[-16:]}
 if not signatures[ext]:return jsonify(error='The uploaded file is malformed or its content does not match the extension.'),400
 if ext=='docx':
  try:
   with zipfile.ZipFile(io.BytesIO(content)) as archive:
    if archive.testzip() or '[Content_Types].xml' not in archive.namelist() or 'word/document.xml' not in archive.namelist():raise ValueError('invalid document package')
  except (zipfile.BadZipFile,ValueError):return jsonify(error='The uploaded DOCX file is malformed.'),400
 if not scan_upload(content):return jsonify(error='The uploaded file failed the security scan.'),400
 doc_type=request.form.get('doc_type','Other')
 if user['role']=='CLIENT' and doc_type not in ('Client Submission','Evidence','Affidavit','Other'):return jsonify(error='Clients may submit Evidence, Affidavits, Other supporting material, or a Client Submission.'),403
 req_id=request.form.get('request_id',type=int);req=one('SELECT * FROM document_requests WHERE id=? AND case_id=?',(req_id,cid)) if req_id else None
 stored=f'{uuid.uuid4().hex}.{ext}'
 try:store_document(stored,content,f.mimetype or 'application/octet-stream')
 except RuntimeError as exc:return jsonify(error=str(exc)),503
 visible=1 if user['role']=='CLIENT' else int(str(request.form.get('client_visible','0')).lower() in ('1','true'));did=run('INSERT INTO documents(case_id,filename,stored_name,doc_type,description,uploaded_by,uploaded_at,client_visible) VALUES(?,?,?,?,?,?,?,?)',(cid,secure_filename(f.filename),stored,doc_type,request.form.get('description',''),user['id'],now(),visible));timeline(cid,'Client Document Submitted' if user['role']=='CLIENT' else 'Document Uploaded',f'{secure_filename(f.filename)} was added to the record',typ='Document');audit(user,'CLIENT_UPLOAD_DOCUMENT' if user['role']=='CLIENT' else 'UPLOAD_DOCUMENT','Documents',did)
 notified=set()
 if req and req['status']!='Fulfilled':
  run("UPDATE document_requests SET status='Fulfilled',fulfilled_document_id=?,fulfilled_at=? WHERE id=?",(did,now(),req['id']));timeline(cid,'Document Request Fulfilled',f"\"{req['title']}\" was fulfilled with {secure_filename(f.filename)}",typ='Document');notify(req['requested_by'],'Requested document uploaded',f"{c['case_number']}: \"{req['title']}\" has been uploaded by the client.",'Document Request');notified.add(req['requested_by'])
 if user['role']=='CLIENT':
  for x in all('SELECT lawyer_id id FROM case_lawyers WHERE case_id=?',(cid,)):
   if x['id'] not in notified:notify(x['id'],'New document from client',f"{c['case_number']}: {secure_filename(f.filename)} was submitted by the client.",'Document Request')
 return jsonify(message='Document submitted for the case record.' if user['role']=='CLIENT' else 'Document uploaded securely.',id=did),201

@app.post('/api/document-requests')
@required('LAWYER','ADMIN','JUDGE')
def create_document_request(user):
 d=request.get_json() or {};c=access(d.get('case_id'),user)
 if d.get('due_date'):
  try: due=date.fromisoformat(d['due_date'])
  except (ValueError,TypeError):return jsonify(error='Enter a valid due date.'),400
  if due<utc_today():return jsonify(error='A due date cannot be in the past.'),400
 if not c or not d.get('title','').strip():return jsonify(error='A valid case and a document title are required.'),400
 rid=run('INSERT INTO document_requests(case_id,requested_by,title,description,status,created_at,due_date) VALUES(?,?,?,?,?,?,?)',(c['id'],user['id'],d['title'].strip(),d.get('description','').strip(),'Pending',now(),d.get('due_date') or None));timeline(c['id'],'Document Requested',f"{user['name']} requested: \"{d['title'].strip()}\"",typ='Document');audit(user,'CREATE_DOCUMENT_REQUEST','Document Requests',rid)
 for x in all('SELECT client_id id FROM case_clients WHERE case_id=?',(c['id'],)):notify(x['id'],'Document requested',f"{c['case_number']}: please upload \"{d['title'].strip()}\".",'Document Request')
 return jsonify(message='Document request sent to the client.',id=rid),201

@app.post('/api/case-summaries')
@required('LAWYER')
def add_case_summary(user):
 d=request.get_json() or {};c=access(d.get('case_id'),user)
 if not c or not d.get('content','').strip():return jsonify(error='A valid case and summary text are required.'),400
 sid=run('INSERT INTO case_summaries(case_id,lawyer_id,content,created_at) VALUES(?,?,?,?)',(c['id'],user['id'],d['content'].strip(),now()));timeline(c['id'],'Client Update Added','Your lawyer added a plain-language case update',typ='Summary');audit(user,'ADD_CLIENT_SUMMARY','Case Summaries',sid)
 for x in all('SELECT client_id id FROM case_clients WHERE case_id=?',(c['id'],)):notify(x['id'],'New update from your lawyer',f"{c['case_number']}: your lawyer added a case update.",'Case Update')
 return jsonify(message='Client-visible summary added.',id=sid),201

@app.patch('/api/hearings/<int:hid>/adjourn')
@required('ADMIN','JUDGE')
def adjourn(hid,user):
 h=one('SELECT * FROM hearings WHERE id=?',(hid,));c=access(h['case_id'],user) if h else None
 if not c:return jsonify(error='Hearing not found or access denied.'),404
 if c['status'] in TERMINAL_CASE_STATUSES:return jsonify(error='Cannot adjourn hearings for a closed or disposed case.'),409
 if h['status']!='Scheduled':return jsonify(error='Only scheduled hearings can be adjourned.'),409
 d=request.get_json() or {};new_date=d.get('new_date');reason=d.get('reason','').strip() or 'Adjourned by the court'
 if not new_date:return jsonify(error='A new hearing date is required to adjourn.'),400
 try:parsed_new=date.fromisoformat(new_date)
 except (ValueError,TypeError):return jsonify(error='Enter a valid hearing date.'),400
 if parsed_new<utc_today():return jsonify(error='A hearing cannot be scheduled in the past.'),400
 new_time=d.get('new_time',h['hearing_time'])
 try:new_time=datetime.strptime(str(new_time)[:5],'%H:%M').strftime('%H:%M')
 except (ValueError,TypeError):return jsonify(error='Enter a valid 24-hour hearing time (HH:MM).'),400
 if one("SELECT id FROM hearings WHERE id<>? AND hearing_date=? AND hearing_time=? AND status='Scheduled' AND (judge_id=? OR courtroom_id=?)",(hid,new_date,new_time,h['judge_id'],h['courtroom_id'])):return jsonify(error='The judge or courtroom is already booked at that date and time.'),409
 nid=book_hearing(c['id'],new_date,new_time,h['courtroom_id'],h['judge_id'],h['hearing_type'],h['purpose'],f'Rescheduled from {h["hearing_date"]}. {reason}',replace_hearing_id=hid)
 if not nid:return jsonify(error='The judge or courtroom is already booked at that date and time.'),409
 run('UPDATE cases SET next_hearing=? WHERE id=?',(new_date,c['id']));timeline(c['id'],'Hearing Adjourned',f"Hearing adjourned from {h['hearing_date']} to {new_date}: {reason}",new_date,'Hearing');audit(user,'ADJOURN_HEARING','Hearings',hid)
 for x in all('SELECT lawyer_id id FROM case_lawyers WHERE case_id=? UNION SELECT client_id id FROM case_clients WHERE case_id=?',(c['id'],c['id'])):notify(x['id'],'Hearing adjourned',f"{c['case_number']} adjourned to {new_date}. Reason: {reason}",'Hearing Reminder')
 return jsonify(message='Hearing adjourned and parties notified.',id=nid),201

@app.post('/api/cases/<int:cid>/close')
@required('ADMIN','JUDGE')
def close_case(cid,user):
 c=access(cid,user)
 if not c:return jsonify(error='Case not found or access denied.'),404
 d=request.get_json() or {};status=d.get('status') if d.get('status') in ('Disposed','Withdrawn','Closed','Settled') else None
 if not status:return jsonify(error='Choose a valid closing status: Disposed, Withdrawn, Closed or Settled.'),400
 if c['status'] not in CASE_STATUSES or status not in CASE_TRANSITIONS.get(c['status'],set()):return jsonify(error='This case status transition is not allowed.'),409
 reason=d.get('remarks','').strip()
 if not reason:return jsonify(error='Enter a reason for closing this case.'),400
 run('UPDATE cases SET status=?,disposal_date=? WHERE id=?',(status,utc_today().isoformat(),cid));_finalize_case_hearings(cid);timeline(cid,'Case Closed',f"Case marked {status.lower()}: {reason}",typ='Case');audit(user,'CLOSE_CASE','Cases',cid)
 for x in all('SELECT lawyer_id id FROM case_lawyers WHERE case_id=? UNION SELECT client_id id FROM case_clients WHERE case_id=?',(cid,cid)):notify(x['id'],'Case status updated',f"{c['case_number']} has been marked {status.lower()}.",'Case Update')
 return jsonify(message=f'Case marked {status.lower()}.')

@app.get('/api/cases/<int:cid>/ai-summary')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def ai_summary(cid,user):
 c=access(cid,user)
 if not c:return jsonify(error='Case not found or access denied.'),404
 full=one('SELECT c.*,co.name court,cr.number courtroom,j.name judge_name FROM cases c LEFT JOIN courts co ON co.id=c.court_id LEFT JOIN courtrooms cr ON cr.id=c.courtroom_id LEFT JOIN users j ON j.id=c.judge_id WHERE c.id=?',(cid,))
 pending=all("SELECT * FROM document_requests WHERE case_id=? AND status='Pending'",(cid,));audit(user,'VIEW_AI_SUMMARY','AI Layer',cid)
 return jsonify(**ai_case_brief(full,pending))

@app.get('/api/cases/<int:cid>/summary.pdf')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def summary_pdf(cid,user):
 c=access(cid,user)
 if not c:return jsonify(error='Case not found or access denied.'),404
 full=one('SELECT c.*,co.name court,cr.number courtroom,j.name judge_name FROM cases c LEFT JOIN courts co ON co.id=c.court_id LEFT JOIN courtrooms cr ON cr.id=c.courtroom_id LEFT JOIN users j ON j.id=c.judge_id WHERE c.id=?',(cid,))
 pending=all("SELECT * FROM document_requests WHERE case_id=? AND status='Pending'",(cid,));brief=ai_case_brief(full,pending)
 def build(emit):
  emit('CourtFlow Case Summary',font='F2',size=16)
  emit(f'Generated {now()} for {user["name"]} ({user["role"]})',font='F1',size=9,color=(0.35,0.35,0.35),gap=16)
  emit(f"{full['case_number']} - {full['title']}",font='F2',size=13,gap=14)
  emit(table_rows=[
   ('Category',full['category']),
   ('Status',full['status']),
   ('Court',f"{full['court'] or 'Pending assignment'} ({full['courtroom'] or 'TBA'})"),
   ('Judge',full['judge_name'] or '-'),
   ('Filed on',full['filing_date']),
   ('Next hearing',full.get('next_hearing') or 'Not scheduled'),
  ],gap=14)
  emit('What this means',font='F2',size=12,gap=10)
  for l in _pdf_wrap(brief['status_explanation']):emit(l,font='F1',size=11,gap=6)
  emit('What happens next',font='F2',size=12,gap=10)
  for s in brief['next_steps']:
   for j,l in enumerate(_pdf_wrap(f'- {s}')):emit(l,font='F1',size=11,gap=6)
  emit(font='F3',size=1,gap=10)
  for l in _pdf_wrap(brief['disclaimer'],width=100):emit(l,font='F3',size=9,color=(0.47,0.47,0.47),gap=4)
 audit(user,'DOWNLOAD_CASE_SUMMARY','Reports',cid)
 return Response(simple_pdf(build),mimetype='application/pdf',headers={'Content-Disposition':f'attachment; filename=case-summary-{full["case_number"].replace("/","-")}.pdf'})

def ics_event(uid_str,summary,description,day,tm,minutes=60):
 try:start=datetime.strptime(f'{day} {tm}','%Y-%m-%d %H:%M')
 except Exception:start=datetime.strptime(day,'%Y-%m-%d')
 end=start+timedelta(minutes=minutes);fmt='%Y%m%dT%H%M%S'
 def esc(t):return str(t).replace('\\','\\\\').replace(',','\\,').replace(';','\\;').replace('\n','\\n')
 return '\r\n'.join(['BEGIN:VEVENT',f'UID:{uid_str}@courtflow.local',f'DTSTAMP:{datetime.now(timezone.utc).strftime(fmt)}Z',f'DTSTART:{start.strftime(fmt)}',f'DTEND:{end.strftime(fmt)}',f'SUMMARY:{esc(summary)}',f'DESCRIPTION:{esc(description)}','END:VEVENT'])
@app.get('/api/calendar.ics')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def calendar_feed(user):
 cs=case_list(user);ids=[x['id'] for x in cs];events=[]
 if ids:
  marks=','.join('?'*len(ids));hs=all(f"SELECT h.*,c.case_number,c.title,cr.number courtroom FROM hearings h JOIN cases c ON c.id=h.case_id LEFT JOIN courtrooms cr ON cr.id=h.courtroom_id WHERE h.case_id IN ({marks}) AND h.status!='Adjourned' ORDER BY h.hearing_date",ids)
  events=[ics_event(f'hearing-{h["id"]}',f'{h["case_number"]} - {h["hearing_type"]}',f'{h["title"]} - {h["purpose"] or ""} at {h["courtroom"] or "TBA"}',h['hearing_date'],h['hearing_time'] or '10:30') for h in hs]
 audit(user,'EXPORT_CALENDAR','Calendar','')
 body='\r\n'.join(['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//CourtFlow//Case Tracker//EN','CALSCALE:GREGORIAN']+events+['END:VCALENDAR'])
 return Response(body,mimetype='text/calendar',headers={'Content-Disposition':'attachment; filename=courtflow-hearings.ics'})
@app.get('/api/hearings/<int:hid>/calendar.ics')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def hearing_ics(hid,user):
 h=one('SELECT h.*,c.case_number,c.title,cr.number courtroom FROM hearings h JOIN cases c ON c.id=h.case_id LEFT JOIN courtrooms cr ON cr.id=h.courtroom_id WHERE h.id=?',(hid,));c=access(h['case_id'],user) if h else None
 if not c:return jsonify(error='Hearing not found or access denied.'),404
 ev=ics_event(f'hearing-{h["id"]}',f'{h["case_number"]} - {h["hearing_type"]}',f'{h["title"]} - {h["purpose"] or ""} at {h["courtroom"] or "TBA"}',h['hearing_date'],h['hearing_time'] or '10:30')
 body='\r\n'.join(['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//CourtFlow//Case Tracker//EN','CALSCALE:GREGORIAN',ev,'END:VCALENDAR'])
 return Response(body,mimetype='text/calendar',headers={'Content-Disposition':f'attachment; filename=hearing-{hid}.ics'})

@app.post('/api/stream-ticket')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def stream_ticket(user):
 run('DELETE FROM sse_tickets WHERE expires_at<? OR used_at IS NOT NULL',(now(),));ticket=secrets.token_urlsafe(32);ticket_hash=hashlib.sha256(ticket.encode()).hexdigest();last=one('SELECT COALESCE(MAX(id),0) id FROM notifications WHERE user_id=?',(user['id'],))['id'];expires=(datetime.now(timezone.utc).replace(tzinfo=None)+timedelta(seconds=30)).strftime('%Y-%m-%d %H:%M:%S');run('INSERT INTO sse_tickets(ticket_hash,user_id,jti,expires_at,used_at,last_notification_id) VALUES(?,?,?,?,NULL,?)',(ticket_hash,user['id'],user['jti'],expires,last));return jsonify(ticket=ticket,expires_in=30)
@app.get('/api/stream')
def stream():
 ticket=request.args.get('ticket','')
 if not ticket or len(ticket)>128:return jsonify(error='Authentication required.'),401
 digest=hashlib.sha256(ticket.encode()).hexdigest();d=db()
 try:
  if DB_DIALECT=='sqlite':d.execute('BEGIN IMMEDIATE')
  c=_cursor(d);q='SELECT * FROM sse_tickets WHERE ticket_hash=? AND used_at IS NULL'+(' FOR UPDATE' if DB_DIALECT in ('mysql','postgres') else '');c.execute(_sql(q),[digest]);raw=c.fetchone();entry=_normalize_row(raw) if raw else None
  if not entry or datetime.fromisoformat(entry['expires_at'])<=datetime.now(timezone.utc).replace(tzinfo=None):d.rollback();return jsonify(error='Authentication required.'),401
  c.execute(_sql('UPDATE sse_tickets SET used_at=? WHERE ticket_hash=? AND used_at IS NULL'),[now(),digest])
  if c.rowcount!=1:d.rollback();return jsonify(error='Authentication required.'),401
  d.commit()
 except Exception:d.rollback();raise
 finally:d.close()
 u=one('SELECT id,name,email,role,status FROM users WHERE id=?',(entry['user_id'],));session=one('SELECT jti FROM auth_sessions WHERE jti=? AND user_id=? AND revoked_at IS NULL',(entry['jti'],entry['user_id'])) if u else None
 if not u or u['status']!='Active' or not session:return jsonify(error='Authentication required.'),401
 def gen():
  last_id=int(entry.get('last_notification_id') or 0);heartbeat=time.monotonic()
  try:
   yield 'retry: 3000\n\n'
   while True:
    live=one("SELECT u.status,s.jti FROM users u JOIN auth_sessions s ON s.user_id=u.id WHERE u.id=? AND u.status='Active' AND s.jti=? AND s.revoked_at IS NULL",(u['id'],entry['jti']))
    if not live:break
    events=all('SELECT id,title,body,kind,created_at FROM notifications WHERE user_id=? AND id>? ORDER BY id LIMIT 100',(u['id'],last_id))
    for event in events:
     last_id=event['id'];yield f'data: {json.dumps({"type":"notification",**event},ensure_ascii=False)}\n\n'
    if time.monotonic()-heartbeat>=15:yield ': keep-alive\n\n';heartbeat=time.monotonic()
    time.sleep(2)
  finally:pass
 return Response(stream_with_context(gen()),mimetype='text/event-stream',headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no'})
@app.get('/api/documents/<int:did>/download')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def download(did,user):
 d=one('SELECT * FROM documents WHERE id=? AND archived_at IS NULL',(did,));c=access(d['case_id'],user) if d else None
 if not c or (user['role']=='CLIENT' and not d['client_visible']):return jsonify(error='Document access is denied.'),403
 stored=d.get('stored_name','')
 if not re.fullmatch(r'[a-f0-9]{32}\.(pdf|doc|docx|jpg|jpeg|png)',stored):return jsonify(error='Document file is unavailable.'),404
 try:
  payload=load_document(stored)
 except (RuntimeError,FileNotFoundError):return jsonify(error='Document file is unavailable.'),404
 from flask import make_response
 response=make_response(payload);response.headers['Content-Type']=d.get('mime_type') or mimetypes.guess_type(d.get('filename',''))[0] or 'application/octet-stream';response.headers['Content-Disposition']=f'attachment; filename="{secure_filename(d['filename']) or 'document'}"';response.headers['Cache-Control']='private, no-store';return response
@app.delete('/api/documents/<int:did>')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def archive_document(did,user):
 doc=one('SELECT * FROM documents WHERE id=? AND archived_at IS NULL',(did,));c=access(doc['case_id'],user) if doc else None
 if not c:return jsonify(error='Document not found or access denied.'),404
 if user['role'] not in ('ADMIN','JUDGE') and doc['uploaded_by']!=user['id']:return jsonify(error='Only the uploader or court staff may archive this document.'),403
 run('UPDATE documents SET archived_at=? WHERE id=? AND archived_at IS NULL',(now(),did));timeline(c['id'],'Document Archived',f'{doc["filename"]} was archived by an authorized user.',typ='Document');audit(user,'ARCHIVE_DOCUMENT','Documents',did)
 return jsonify(message='Document archived from the case view.')
@app.post('/api/notes')
@required('LAWYER')
def note(user):
 d=request.get_json() or {};c=access(d.get('case_id'),user)
 if not c or not d.get('content','').strip():return jsonify(error='A valid case and note are required.'),400
 run('INSERT INTO lawyer_notes(case_id,lawyer_id,content,created_at) VALUES(?,?,?,?)',(c['id'],user['id'],d['content'].strip(),now()));audit(user,'CREATE_PRIVATE_NOTE','Case Notes',c['id']);return jsonify(message='Private note saved.')
@app.post('/api/orders')
@required('JUDGE')
def order(user):
 d=request.get_json() or {};c=access(d.get('case_id'),user)
 if not c:return jsonify(error='Access denied.'),403
 st='Published' if d.get('publish') else 'Draft';oid=run('INSERT INTO orders_tbl(case_id,hearing_id,title,content,status,published_at,created_by) VALUES(?,?,?,?,?,?,?)',(c['id'],d.get('hearing_id'),d.get('title','Court Order'),d.get('content',''),st,now() if st=='Published' else None,user['id']))
 if st=='Published':timeline(c['id'],'Order Published',d.get('title','Court Order'),typ='Order')
 audit(user,'PUBLISH_ORDER' if st=='Published' else 'CREATE_ORDER','Orders',oid);return jsonify(message=f'Order {st.lower()}.')
@app.patch('/api/orders/<int:oid>/publish')
@required('JUDGE')
def publish_order(oid,user):
 o=one('SELECT * FROM orders_tbl WHERE id=?',(oid,));c=access(o['case_id'],user) if o else None
 if not c:return jsonify(error='Order not found or access denied.'),404
 if o['status']=='Published':return jsonify(error='A published order is immutable.'),409
 run("UPDATE orders_tbl SET status='Published',published_at=? WHERE id=? AND status='Draft'",(now(),oid));timeline(c['id'],'Order Published',o['title'],typ='Order');audit(user,'PUBLISH_ORDER','Orders',oid);return jsonify(message='Order published.')
@app.post('/api/judgments')
@required('JUDGE')
def judgment(user):
 d=request.get_json() or {};c=access(d.get('case_id'),user)
 if not c:return jsonify(error='Access denied.'),403
 if c['status'] in TERMINAL_CASE_STATUSES:return jsonify(error='Judgments cannot be changed after a case is closed.'),409
 existing=one('SELECT * FROM judgments WHERE case_id=?',(c['id'],))
 if existing and existing['status']=='Published':return jsonify(error='A published judgment is immutable.'),409
 st='Published' if d.get('publish') else 'Draft'
 if st=='Published' and 'Disposed' not in CASE_TRANSITIONS.get(c['status'],set()):return jsonify(error='Case must be in an active hearing stage before publishing a judgment.'),409
 if existing:run('UPDATE judgments SET title=?,content=?,status=?,published_at=?,created_by=? WHERE id=?',(d.get('title','Final Judgment'),d.get('content',''),st,now() if st=='Published' else None,user['id'],existing['id']))
 else:run('INSERT INTO judgments(case_id,title,content,status,published_at,created_by) VALUES(?,?,?,?,?,?)',(c['id'],d.get('title','Final Judgment'),d.get('content',''),st,now() if st=='Published' else None,user['id']))
 if st=='Published':
  run("UPDATE cases SET status='Disposed',disposal_date=? WHERE id=?",(utc_today().isoformat(),c['id']));_finalize_case_hearings(c['id']);timeline(c['id'],'Case Disposed','Final judgment published and case disposed',typ='Judgment')
  for x in all('SELECT lawyer_id id FROM case_lawyers WHERE case_id=? UNION SELECT client_id id FROM case_clients WHERE case_id=?',(c['id'],c['id'])):notify(x['id'],'Judgment published',f"Final judgment is available for {c['case_number']}.",'Judgment')
 audit(user,'PUBLISH_JUDGMENT' if st=='Published' else 'CREATE_JUDGMENT','Judgments',c['id']);return jsonify(message=f'Judgment {st.lower()}.')
@app.patch('/api/judgments/<int:cid>/publish')
@required('JUDGE')
def publish_judgment(cid,user):
 j=one('SELECT * FROM judgments WHERE case_id=?',(cid,));c=access(cid,user)
 if not j or not c:return jsonify(error='Judgment not found or access denied.'),404
 if c['status'] in TERMINAL_CASE_STATUSES:return jsonify(error='Judgments cannot be changed after a case is closed.'),409
 if 'Disposed' not in CASE_TRANSITIONS.get(c['status'],set()):return jsonify(error='Case must be in an active hearing stage before publishing a judgment.'),409
 if j['status']=='Published':return jsonify(error='A published judgment is immutable.'),409
 run("UPDATE judgments SET status='Published',published_at=?,created_by=? WHERE case_id=? AND status='Draft'",(now(),user['id'],cid));run("UPDATE cases SET status='Disposed',disposal_date=? WHERE id=?",(utc_today().isoformat(),cid));_finalize_case_hearings(cid);timeline(cid,'Case Disposed','Final judgment published and case disposed',typ='Judgment')
 for x in all('SELECT lawyer_id id FROM case_lawyers WHERE case_id=? UNION SELECT client_id id FROM case_clients WHERE case_id=?',(cid,cid)):notify(x['id'],'Judgment published',f"Final judgment is available for {c['case_number']}.",'Judgment')
 audit(user,'PUBLISH_JUDGMENT','Judgments',cid);return jsonify(message='Judgment published.')
@app.get('/api/users')
@required('ADMIN')
def users(user):return jsonify(users=all('SELECT id,name,email,phone,role,status,created_at FROM users ORDER BY created_at DESC'))
@app.post('/api/users')
@required('ADMIN')
def create_user(user):
 d=request.get_json(silent=True) or {}
 name=str(d.get('name','')).strip();email=str(d.get('email','')).strip().lower();password=str(d.get('password',''))
 if d.get('role') not in ('JUDGE','LAWYER','CLIENT') or not name or not EMAIL_RE.match(email) or len(password)<12 or not re.search(r'[A-Za-z]',password) or not re.search(r'\d',password):return jsonify(error='Name, valid email, a valid role and a password of at least 12 characters with letters and numbers are required.'),400
 try:uid=run('INSERT INTO users(name,email,password,role,phone,created_at) VALUES(?,?,?,?,?,?)',(name,email,generate_password_hash(password),d['role'],str(d.get('phone','')).strip(),now()))
 except Exception as exc:
  if 'integrity' in str(type(exc)).lower() or 'duplicate' in str(exc).lower():return jsonify(error='Email already exists.'),409
  raise
 audit(user,'CREATE_USER','Users',uid);return jsonify(message='User created.',id=uid),201
@app.patch('/api/users/<int:uid>/status')
@required('ADMIN')
def user_status(uid,user):
 target=one('SELECT id,status FROM users WHERE id=?',(uid,))
 if not target:return jsonify(error='User not found.'),404
 active=bool((request.get_json(silent=True) or {}).get('active'))
 if uid==user['id'] and not active:return jsonify(error='You cannot deactivate your own account.'),400
 run('UPDATE users SET status=? WHERE id=?',('Active' if active else 'Inactive',uid))
 if not active:run('UPDATE auth_sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL',(now(),uid))
 audit(user,'CHANGE_ACCOUNT_STATUS','Users',uid);return jsonify(message='Account status updated.')
@app.get('/api/courts')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def courts(user):return jsonify(courts=all('SELECT * FROM courts'),courtrooms=all('SELECT * FROM courtrooms'),judges=all("SELECT id,name FROM users WHERE role='JUDGE' AND status='Active'"),lawyers=all("SELECT id,name FROM users WHERE role='LAWYER' AND status='Active'"),clients=all("SELECT id,name FROM users WHERE role='CLIENT' AND status='Active'"))
@app.post('/api/courts')
@required('ADMIN')
def create_court(user):
 d=request.get_json() or {}
 if not d.get('name','').strip() or not d.get('location','').strip():return jsonify(error='Court name and location are required.'),400
 cid=run('INSERT INTO courts(name,number,location,court_type,contact,status) VALUES(?,?,?,?,?,?)',(d['name'].strip(),d.get('number','').strip(),d['location'].strip(),d.get('court_type','District Court'),d.get('contact','').strip(),d.get('status','Active')));audit(user,'CREATE_COURT','Courts',cid);return jsonify(message='Court added.',id=cid),201
@app.post('/api/courtrooms')
@required('ADMIN')
def create_courtroom(user):
 d=request.get_json(silent=True) or {}
 if not d.get('court_id') or not str(d.get('number','')).strip():return jsonify(error='Select a court and enter a courtroom name.'),400
 try:court_id=int(d['court_id'])
 except (ValueError,TypeError):return jsonify(error='Court ID must be numeric.'),400
 if not one('SELECT id FROM courts WHERE id=?',(court_id,)):return jsonify(error='Selected court does not exist.'),400
 raw_cap=d.get('capacity',0)
 try:capacity=int(0 if raw_cap is None or raw_cap=='' else raw_cap)
 except (ValueError,TypeError):return jsonify(error='Capacity must be a non-negative integer.'),400
 if capacity<0:return jsonify(error='Capacity must be a non-negative integer.'),400
 rid=run('INSERT INTO courtrooms(court_id,number,capacity,status) VALUES(?,?,?,?)',(court_id,str(d['number']).strip(),capacity,d.get('status','Active')));audit(user,'CREATE_COURTROOM','Courtrooms',rid);return jsonify(message='Courtroom added.',id=rid),201
@app.get('/api/notifications')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def notifications(user):return jsonify(notifications=all('SELECT * FROM notifications WHERE user_id=? ORDER BY is_read,created_at DESC LIMIT 100',(user['id'],)),unread_count=one('SELECT COUNT(*) count FROM notifications WHERE user_id=? AND is_read=0',(user['id'],))['count'])
@app.patch('/api/notifications/<int:nid>/read')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def mark_read(nid,user):run('UPDATE notifications SET is_read=1 WHERE id=? AND user_id=?',(nid,user['id']));return jsonify(message='Marked as read.')
@app.post('/api/notifications/read-all')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def mark_all_read(user):run('UPDATE notifications SET is_read=1 WHERE user_id=? AND is_read=0',(user['id'],));return jsonify(message='All notifications marked as read.')
@app.get('/api/notification-preferences')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def get_notification_preferences(user):
 rows=all('SELECT kind,enabled FROM notification_preferences WHERE user_id=?',(user['id'],));return jsonify(preferences={x['kind']:bool(x['enabled']) for x in rows})
@app.patch('/api/notification-preferences')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def set_notification_preferences(user):
 prefs=(request.get_json(silent=True) or {}).get('preferences')
 if not isinstance(prefs,dict) or any(not isinstance(k,str) or not isinstance(v,bool) for k,v in prefs.items()):return jsonify(error='Provide a map of notification types to true or false.'),400
 allowed={'General','Assignment','Filing','Client Request','Case Update','Hearing Reminder','Proceeding','Document Request','Order','Judgment'}
 if set(prefs)-allowed:return jsonify(error='One or more notification types are unsupported.'),400
 for kind,enabled in prefs.items():run('INSERT OR REPLACE INTO notification_preferences(user_id,kind,enabled) VALUES(?,?,?)',(user['id'],kind,int(enabled)))
 return jsonify(message='Notification preferences saved.')
@app.get('/api/cause-list')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def cause_list(user):
 day=request.args.get('date',utc_today().isoformat())
 try:date.fromisoformat(day)
 except (ValueError,TypeError):return jsonify(error='Enter a valid date.'),400
 sql="SELECT h.id hearing_id,h.hearing_date,h.hearing_time,h.status hearing_status,h.hearing_type,h.purpose,c.id case_id,c.case_number,c.title,c.category,co.name court,cr.number courtroom,j.name judge_name FROM hearings h JOIN cases c ON c.id=h.case_id JOIN courts co ON co.id=c.court_id LEFT JOIN courtrooms cr ON cr.id=h.courtroom_id LEFT JOIN users j ON j.id=h.judge_id WHERE h.hearing_date=?";args=[day]
 if user['role']=='JUDGE':sql+=' AND h.judge_id=?';args.append(user['id'])
 elif user['role']=='LAWYER':sql+=' AND EXISTS(SELECT 1 FROM case_lawyers x WHERE x.case_id=c.id AND x.lawyer_id=?)';args.append(user['id'])
 elif user['role']=='CLIENT':sql+=' AND EXISTS(SELECT 1 FROM case_clients x WHERE x.case_id=c.id AND x.client_id=?)';args.append(user['id'])
 for field,col in [('court_id','c.court_id'),('judge_id','h.judge_id'),('courtroom_id','h.courtroom_id'),('case_id','c.id')]:
  value=request.args.get(field)
  if value:
   try:value=int(value)
   except ValueError:return jsonify(error=f'{field} must be numeric.'),400
   sql+=f' AND {col}=?';args.append(value)
 return jsonify(cause_list=all(sql+' ORDER BY h.hearing_time,c.case_number LIMIT 500',args),date=day)
@app.get('/api/cases/<int:cid>/messages')
@required('CLIENT','LAWYER')
def case_messages(cid,user):
 if not access(cid,user):return jsonify(error='Case not found or access denied.'),404
 peers=all('SELECT client_id id FROM case_clients WHERE case_id=? UNION SELECT lawyer_id id FROM case_lawyers WHERE case_id=?',(cid,cid));ids={x['id'] for x in peers}
 if user['id'] not in ids:return jsonify(error='Case conversation access is denied.'),403
 peer=request.args.get('with')
 if peer:
  try:peer=int(peer)
  except ValueError:return jsonify(error='Conversation participant must be numeric.'),400
  if peer not in ids or peer==user['id']:return jsonify(error='Conversation participant is not assigned to this case.'),403
  run('UPDATE case_messages SET read_at=? WHERE case_id=? AND sender_id=? AND recipient_id=? AND read_at IS NULL',(now(),cid,peer,user['id']))
  messages=all('SELECT m.*,u.name sender_name,d.filename shared_document_name FROM case_messages m JOIN users u ON u.id=m.sender_id LEFT JOIN documents d ON d.id=m.shared_document_id AND d.archived_at IS NULL WHERE m.case_id=? AND ((m.sender_id=? AND m.recipient_id=?) OR (m.sender_id=? AND m.recipient_id=?)) ORDER BY m.created_at LIMIT 500',(cid,user['id'],peer,peer,user['id']))
 else:messages=[]
 return jsonify(participants=all('SELECT id,name,role FROM users WHERE id IN ('+','.join('?'*len(ids))+') ORDER BY name',list(ids)),messages=messages,unread_count=one('SELECT COUNT(*) count FROM case_messages WHERE case_id=? AND recipient_id=? AND read_at IS NULL',(cid,user['id']))['count'])
@app.post('/api/cases/<int:cid>/messages')
@required('CLIENT','LAWYER')
def send_case_message(cid,user):
 if not access(cid,user):return jsonify(error='Case not found or access denied.'),404
 d=request.get_json(silent=True) or {};content=d.get('content','')
 try:recipient=int(d.get('recipient_id'))
 except (TypeError,ValueError):return jsonify(error='Choose a valid conversation participant.'),400
 ids={x['id'] for x in all('SELECT client_id id FROM case_clients WHERE case_id=? UNION SELECT lawyer_id id FROM case_lawyers WHERE case_id=?',(cid,cid))}
 if user['id'] not in ids or recipient not in ids or recipient==user['id']:return jsonify(error='Conversation access is denied.'),403
 if not isinstance(content,str) or not content.strip() or len(content)>4000:return jsonify(error='Enter a message of 1–4000 characters.'),400
 document_id=d.get('document_id')
 if document_id:
  try:document_id=int(document_id)
  except (TypeError,ValueError):return jsonify(error='Shared document is invalid.'),400
  doc=one('SELECT * FROM documents WHERE id=? AND case_id=? AND archived_at IS NULL',(document_id,cid))
  if not doc or doc['uploaded_by']!=user['id'] or (user['role']=='LAWYER' and not doc['client_visible']):return jsonify(error='Only an authorized case document can be shared.'),403
 mid=run('INSERT INTO case_messages(case_id,sender_id,recipient_id,content,shared_document_id,created_at) VALUES(?,?,?,?,?,?)',(cid,user['id'],recipient,content.strip(),document_id,now()));notify(recipient,'New case message',f'A participant sent you a message in case {cid}.','Case Update');audit(user,'SEND_CASE_MESSAGE','Case Messages',mid)
 return jsonify(message='Message sent.',id=mid),201
@app.post('/api/cases/<int:cid>/certified-copies')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def request_certified_copy(cid,user):
 c=access(cid,user)
 if not c:return jsonify(error='Case not found or access denied.'),404
 request_id=run('INSERT INTO certified_copy_requests(case_id,requested_by,status,notes,created_at) VALUES(?,?,?,?,?)',(cid,user['id'],'Pending',str((request.get_json(silent=True) or {}).get('notes',''))[:1000],now()));audit(user,'REQUEST_CERTIFIED_COPY','Certified Copy',request_id)
 for admin in all("SELECT id FROM users WHERE role='ADMIN' AND status='Active'"):notify(admin['id'],'Certified copy request',f'{c["case_number"]} has a pending certified-copy request.','General')
 return jsonify(message='Certified-copy request submitted. Court staff will review it.',id=request_id,status='Pending'),201
@app.get('/api/certified-copies')
@required('ADMIN','JUDGE','LAWYER','CLIENT')
def certified_copies(user):
 if user['role']=='ADMIN':rows=all('SELECT r.*,c.case_number,u.name requester,d.filename document_name FROM certified_copy_requests r JOIN cases c ON c.id=r.case_id JOIN users u ON u.id=r.requested_by LEFT JOIN documents d ON d.id=r.document_id AND d.archived_at IS NULL ORDER BY r.created_at DESC LIMIT 500')
 else:rows=all('SELECT r.*,c.case_number,u.name requester,d.filename document_name FROM certified_copy_requests r JOIN cases c ON c.id=r.case_id JOIN users u ON u.id=r.requested_by LEFT JOIN documents d ON d.id=r.document_id AND d.archived_at IS NULL WHERE r.requested_by=? ORDER BY r.created_at DESC LIMIT 100',(user['id'],))
 return jsonify(requests=rows)
@app.patch('/api/certified-copies/<int:rid>')
@required('ADMIN')
def review_certified_copy(rid,user):
 d=request.get_json(silent=True) or {};status=d.get('status')
 if status not in ('Approved','Rejected') or (status=='Approved' and not d.get('document_id')):return jsonify(error='Choose Approved or Rejected; approval requires a final document ID.'),400
 row=one('SELECT * FROM certified_copy_requests WHERE id=?',(rid,))
 if not row:return jsonify(error='Request not found.'),404
 if row['status']!='Pending':return jsonify(error='This request has already been reviewed.'),409
 doc_id=None
 if status=='Approved':
  try:doc_id=int(d['document_id'])
  except (ValueError,TypeError):return jsonify(error='Document ID must be numeric.'),400
  doc=one('SELECT id FROM documents WHERE id=? AND case_id=? AND archived_at IS NULL',(doc_id,row['case_id']))
  if not doc:return jsonify(error='The final document must belong to this case and not be archived.'),400
 run('UPDATE certified_copy_requests SET status=?,document_id=?,updated_at=? WHERE id=? AND status=\'Pending\'',(status,doc_id,now(),rid));notify(row['requested_by'],'Certified-copy request updated',f'Your request for case {row["case_id"]} was {status.lower()}.','General');audit(user,f'{status.upper()}_CERTIFIED_COPY','Certified Copy',rid)
 return jsonify(message=f'Certified-copy request {status.lower()}.')
@app.get('/api/reports')
@required('ADMIN')
def reports(user):return jsonify(by_status=all('SELECT status label,COUNT(*) value FROM cases GROUP BY status'),by_category=all('SELECT category label,COUNT(*) value FROM cases GROUP BY category'),by_judge=all("SELECT u.name label,COUNT(c.id) value FROM users u LEFT JOIN cases c ON c.judge_id=u.id WHERE u.role='JUDGE' GROUP BY u.id"))
@app.get('/api/reports/export')
@required('ADMIN')
def export(user):
 out=io.StringIO();fields=['case_number','title','category','filing_date','court','judge_name','status','next_hearing'];w=csv.DictWriter(out,fieldnames=fields);w.writeheader();w.writerows([{k:x.get(k,'') for k in fields} for x in case_list(user)]);return Response(out.getvalue(),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename=courtflow-case-report.csv'})
@app.get('/api/audit-logs')
@required('ADMIN')
def logs(user):return jsonify(logs=all('SELECT * FROM audit_logs ORDER BY id DESC LIMIT 100'))
@app.get('/api/public/cases')
def public():
 q=request.args.get('q','').strip();s="SELECT c.case_number,c.filing_number,c.title,c.case_type,c.category,c.filing_date,c.status,c.next_hearing,co.name court FROM cases c JOIN courts co ON co.id=c.court_id WHERE c.is_public=1 AND lower(c.category) NOT IN ('family','criminal')";a=[]
 if q:s+=' AND (c.case_number LIKE ? OR c.filing_number LIKE ? OR c.title LIKE ?)';a=[f'%{q}%']*3
 return jsonify(cases=all(s+' ORDER BY c.filing_date DESC',a))
@app.errorhandler(413)
def large(e):return jsonify(error='File is too large. Maximum permitted size is 10 MB.'),413
@app.errorhandler(400)
def bad_request(e):return jsonify(error='The request is invalid.'),400
@app.errorhandler(404)
def not_found(e):return jsonify(error='The requested resource was not found.'),404
@app.errorhandler(405)
def method_not_allowed(e):return jsonify(error='This HTTP method is not allowed for the requested resource.'),405
@app.errorhandler(Exception)
def unexpected(e):
 # Preserve routing/client HTTP statuses (404/405/413/etc.) instead of
 # converting every Werkzeug HTTPException into an internal server error.
 if isinstance(e,HTTPException):
  return jsonify(error=e.description),e.code or 400,e.get_headers()
 app.logger.exception('Unhandled request error')
 return jsonify(error='An unexpected server error occurred.'),500
@app.get('/health')
def health():
 try:one('SELECT 1 value');return jsonify(status='ok',database_status='ok',database=DB_DIALECT)
 except Exception:app.logger.exception('Health check database failure');return jsonify(status='unavailable'),503
init()
if __name__=='__main__':app.run(host=os.environ.get('HOST','127.0.0.1'),port=int(os.environ.get('PORT','5000')),debug=False,threaded=True)

