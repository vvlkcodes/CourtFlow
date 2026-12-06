const $=s=>document.querySelector(s),view=$('#view'),DEMO_OTP_ENABLED=$('#loginForm')?.dataset.demoOtp==='true';
function localISODate(d=new Date()){return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`}
let me=JSON.parse(localStorage.getItem('courtflow_user')||sessionStorage.getItem('courtflow_user')||'null');
let currentView={page:null,caseId:null,tab:'Overview & AI Brief'};
let calendarCursor=new Date(),calendarSelected=localISODate(),refreshPromise=null,caseMessagePeer=null;

const esc=x=>String(x??'').replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
const tag=x=>`<span class="tag ${String(x??'').toLowerCase().replace(/[^a-z0-9-]/g,'-')}">${esc(x)}</span>`;
const toast=(x,b=false)=>{let e=document.createElement('div');e.className='toast'+(b?' error':'');e.textContent=x;$('#toast').append(e);setTimeout(()=>e.remove(),3800)};
const loadingHTML=(label='Loading workspace…')=>`<section class="panel"><p class="field-help">${esc(label)}</p><div class="skeleton-wrap"><div class="skeleton"></div><div class="skeleton tall"></div><div class="skeleton"></div></div></section>`;

function saveUserSession(userObj){
  me=userObj;
  const saved=JSON.stringify(me);
  if(localStorage.getItem('courtflow_user'))localStorage.setItem('courtflow_user',saved);
  else if(sessionStorage.getItem('courtflow_user'))sessionStorage.setItem('courtflow_user',saved);
  else localStorage.setItem('courtflow_user',saved);
}

function clearSessionToAuth(msg){
  stopStream();
  localStorage.removeItem('courtflow_user');
  sessionStorage.removeItem('courtflow_user');
  me=null;
  $('#app').classList.add('hidden');
  $('#publicSite').classList.add('hidden');
  $('#auth').classList.remove('hidden');
  if(msg)toast(msg,true);
}

async function refreshAccessToken(){
  if(!me?.refresh_token)return false;
  if(!refreshPromise){
    refreshPromise=(async()=>{
      try{
        const rr=await fetch('/api/auth/refresh',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({refresh_token:me.refresh_token})});
        if(!rr.ok)return false;
        const fresh=await rr.json();
        saveUserSession({...fresh.user,token:fresh.token,refresh_token:fresh.refresh_token});
        startStream();
        return true;
      }catch{return false}
      finally{refreshPromise=null}
    })();
  }
  return refreshPromise;
}

const api=async(path,opt={})=>{
  const headers={...(opt.headers||{})};
  if(!(opt.body instanceof FormData)&&!headers['Content-Type'])headers['Content-Type']='application/json';
  const send=()=>{
    const reqHeaders={...headers};
    if(me?.token)reqHeaders.Authorization=`Bearer ${me.token}`;
    return fetch(path,{...opt,headers:reqHeaders});
  };
  let r=await send();
  if(r.status===401&&me?.refresh_token&&path!=='/api/auth/refresh'){
    const ok=await refreshAccessToken();
    if(ok)r=await send();
    else if(me)clearSessionToAuth('Your session expired. Please sign in again.');
  }
  const ct=r.headers.get('content-type')||'';
  const d=ct.includes('json')?await r.json():await r.blob();
  if(!r.ok)throw Error(d.error||'Something went wrong.');
  return d;
};

async function withFormBusy(form,fn,errSel='.form-error'){
  const btns=[...form.querySelectorAll('button')];
  const primary=form.querySelector('button[type="submit"],button:not([type])');
  const orig=primary?primary.textContent:'';
  const errEl=errSel?form.querySelector(errSel):null;
  if(errEl){errEl.textContent='';errEl.classList.add('hidden')}
  btns.forEach(b=>b.disabled=true);
  if(primary)primary.textContent='Saving...';
  try{return await fn()}
  catch(err){
    if(errEl){errEl.textContent=err.message;errEl.classList.remove('hidden')}
    toast(err.message,true);
    return null;
  }finally{
    btns.forEach(b=>b.disabled=false);
    if(primary)primary.textContent=orig;
  }
}

const menu={
  ADMIN:[['◈','Dashboard','#/dashboard'],['▤','Filing review','#/filings'],['▦','All cases','#/cases'],['◫','Hearings & Calendar','#/hearings'],['☰','Cause list','#/cause-list'],['▣','Certified copies','#/certified-copies'],['⌂','Platform','#/admin'],['⚖','Manage judges','#/judges'],['♙','Manage lawyers','#/lawyers'],['●','Manage clients','#/clients'],['▥','Reports','#/reports'],['≡','Audit logs','#/audit'],['◉','Notifications','#/notifications']],
  JUDGE:[['◈','Dashboard','#/dashboard'],['▦','My cases','#/cases'],['◫','Hearings & Calendar','#/hearings'],['☰','Cause list','#/cause-list'],['▣','Certified copies','#/certified-copies'],['◉','Notifications','#/notifications']],
  LAWYER:[['◈','Dashboard','#/dashboard'],['+','File a case','#/file-case'],['▦','My cases','#/cases'],['◫','Hearings & Calendar','#/hearings'],['☰','Cause list','#/cause-list'],['▣','Certified copies','#/certified-copies'],['♧','Client requests','#/lawyer-requests'],['◉','Notifications','#/notifications']],
  CLIENT:[['◈','Dashboard','#/dashboard'],['+','File a case','#/file-case'],['▦','My cases','#/cases'],['◫','Hearings & Calendar','#/hearings'],['☰','Cause list','#/cause-list'],['◷','Case timeline','#/timeline'],['▤','Documents','#/documents'],['▣','Certified copies','#/certified-copies'],['♙','My lawyer','#/my-lawyer'],['⌕','Find a lawyer','#/lawyer-directory'],['◉','Notifications','#/notifications']]
};

const CASE_TRANSITIONS={
  'Filed':['Registered','Pending','Withdrawn','Settled','Closed'],
  'Registered':['Pending','Under Hearing','Withdrawn','Closed'],
  'Pending':['Under Hearing','Evidence','Arguments','Withdrawn','Settled','Closed'],
  'Under Hearing':['Evidence','Arguments','Reserved for Judgment','Disposed','Withdrawn','Settled','Closed'],
  'Evidence':['Under Hearing','Arguments','Reserved for Judgment','Disposed','Withdrawn','Settled','Closed'],
  'Arguments':['Under Hearing','Reserved for Judgment','Disposed','Withdrawn','Settled','Closed'],
  'Reserved for Judgment':['Disposed','Withdrawn','Settled','Closed']
};
const TERMINAL_STATUSES=['Disposed','Withdrawn','Closed','Settled'];
const NOTIF_KINDS=['General','Assignment','Filing','Client Request','Case Update','Hearing Reminder','Proceeding','Document Request','Order','Judgment'];

function navigate(hash){
  const target=hash.startsWith('#')?hash:`#${hash}`;
  if(location.hash===target)handleRoute();
  else location.hash=target;
}

function setActiveNav(routeHash){
  const base='#'+(routeHash.replace(/^#/,'').split('?')[0]||'/dashboard');
  document.querySelectorAll('#nav button').forEach(b=>{
    const active=b.dataset.route===base||(base.startsWith('#/cases/')&&b.dataset.route==='#/cases');
    b.classList.toggle('active',active);
  });
  $('#sidebar')?.classList.remove('open');
  $('#mobileNavBtn')?.setAttribute('aria-expanded','false');
}

async function handleRoute(){
  const raw=location.hash||'';
  if(raw==='#/public'){openPublicSearch();return}
  if(!me)return;
  const clean=raw.startsWith('#/')?raw.slice(2):'dashboard';
  const [pathPart,queryPart]=clean.split('?');
  const parts=pathPart.split('/').filter(Boolean);
  const route='/'+parts.join('/');
  const params=new URLSearchParams(queryPart||'');
  setActiveNav('#'+route);
  try{
    if(!parts.length||route==='/dashboard'){currentView={page:'dashboard',caseId:null,tab:'Overview & AI Brief'};await dashboard()}
    else if(parts[0]==='cases'&&parts[1]){await detail(parts[1],params.get('tab')||'Overview & AI Brief')}
    else if(route==='/cases'){currentView={page:'cases',caseId:null,tab:'Overview & AI Brief'};await cases()}
    else if(route==='/hearings'){currentView={page:'hearings',caseId:null,tab:'Overview & AI Brief'};await hearings()}
    else if(route==='/cause-list'){currentView={page:'cause-list',caseId:null,tab:'Overview & AI Brief'};await causeList()}
    else if(route==='/filings'){currentView={page:'filings',caseId:null,tab:'Overview & AI Brief'};await filingReview()}
    else if(route==='/certified-copies'){currentView={page:'certified-copies',caseId:null,tab:'Overview & AI Brief'};await certifiedCopies()}
    else if(route==='/admin'||route==='/platform'){currentView={page:'admin',caseId:null,tab:'Overview & AI Brief'};await platform()}
    else if(['/judges','/lawyers','/clients'].includes(route)){const r=route.slice(1,-1).toUpperCase();currentView={page:route.slice(1),caseId:null,tab:'Overview & AI Brief'};await users(r)}
    else if(route==='/users'){currentView={page:'users',caseId:null,tab:'Overview & AI Brief'};await users()}
    else if(route==='/reports'){currentView={page:'reports',caseId:null,tab:'Overview & AI Brief'};await reports()}
    else if(route==='/audit'){currentView={page:'audit',caseId:null,tab:'Overview & AI Brief'};await audit()}
    else if(route==='/notifications'){currentView={page:'notifications',caseId:null,tab:'Overview & AI Brief'};await notifications()}
    else if(route==='/file-case'){fileCaseModal()}
    else if(route==='/lawyer-directory'){currentView={page:'lawyer-directory',caseId:null,tab:'Overview & AI Brief'};await lawyerDirectory()}
    else if(route==='/lawyer-requests'){currentView={page:'lawyer-requests',caseId:null,tab:'Overview & AI Brief'};await lawyerRequests()}
    else if(route==='/timeline'){currentView={page:'timeline',caseId:null,tab:'Overview & AI Brief'};await clientCaseList('Timeline')}
    else if(route==='/documents'){currentView={page:'documents',caseId:null,tab:'Overview & AI Brief'};await clientCaseList('Documents & Requests')}
    else if(route==='/my-lawyer'){currentView={page:'my-lawyer',caseId:null,tab:'Overview & AI Brief'};await clientCaseList('Overview & AI Brief')}
    else{navigate('#/dashboard')}
  }catch(e){toast(e.message,true)}
}

async function setup(){
  if(!me){
    if(location.hash==='#/public')openPublicSearch();
    return;
  }
  try{
    if(!menu[me.role])throw Error('Invalid saved session');
    await api('/api/dashboard');
  }catch{
    clearSessionToAuth('Your session expired. Please sign in again.');
    return;
  }
  $('#publicSite').classList.add('hidden');
  $('#auth').classList.add('hidden');
  $('#app').classList.remove('hidden');
  $('#sideName').textContent=me.name;
  $('#sideRole').textContent=me.role;
  const inits=me.name.split(' ').map(x=>x[0]).slice(0,2).join('');
  $('#avatar').textContent=$('#headAvatar').textContent=inits;
  $('#today').textContent=new Intl.DateTimeFormat('en-IN',{dateStyle:'medium'}).format(new Date());
  $('#nav').innerHTML=menu[me.role].map(x=>`<button type="button" data-route="${x[2]}"><span class="icon">${x[0]}</span><span>${esc(x[1])}</span></button>`).join('');
  loadNotices();
  startStream();
  if(!location.hash||location.hash==='#landing'||!location.hash.startsWith('#/')){
    location.hash='#/dashboard';
  }else{
    await handleRoute();
  }
}

function pageTitle(x){$('#pageTitle').textContent=x;$('#sectionEye').textContent=me.role+' WORKSPACE'}
async function loadNotices(){try{const d=await api('/api/notifications');$('#badge').textContent=d.unread_count??d.notifications.filter(x=>!x.is_read).length}catch{}}

let sse=null;
function startStream(){
  try{
    if(sse)sse.close();
    api('/api/stream-ticket',{method:'POST'}).then(({ticket})=>{
      if(sse)sse.close();
      sse=new EventSource(`/api/stream?ticket=${encodeURIComponent(ticket)}`);
      sse.onmessage=e=>{
        try{
          const d=JSON.parse(e.data);
          if(d.type==='notification'){
            toast(`🔔 ${d.title}`);
            const b=$('#badge');
            b.textContent=String(parseInt(b.textContent||'0',10)+1);
            liveRefresh();
          }
        }catch{}
      };
      sse.onerror=()=>{};
    }).catch(()=>{});
  }catch{}
}
function stopStream(){if(sse){sse.close();sse=null}}
function liveRefresh(){
  if($('#modal')&&!$('#modal').classList.contains('hidden'))return;
  try{
    if(currentView.caseId)detail(currentView.caseId,currentView.tab);
    else if(currentView.page)handleRoute();
  }catch{}
}

async function downloadCalendar(){try{const b=await api('/api/calendar.ics'),u=URL.createObjectURL(b),a=document.createElement('a');a.href=u;a.download='courtflow-hearings.ics';a.click();URL.revokeObjectURL(u);toast('Calendar file downloaded.')}catch(e){toast(e.message,true)}}
async function downloadCaseSummary(id){try{const b=await api(`/api/cases/${id}/summary.pdf`),u=URL.createObjectURL(b),a=document.createElement('a');a.href=u;a.download=`case-summary-${id}.pdf`;a.click();URL.revokeObjectURL(u)}catch(e){toast(e.message,true)}}
async function download(id,filename){try{const b=await api(`/api/documents/${id}/download`),u=URL.createObjectURL(b),a=document.createElement('a');a.href=u;a.download=filename||'document';a.click();URL.revokeObjectURL(u)}catch(e){toast(e.message,true)}}
async function downloadHearingCalendar(id){try{const b=await api(`/api/hearings/${id}/calendar.ics`),u=URL.createObjectURL(b),a=document.createElement('a');a.href=u;a.download=`courtflow-hearing-${id}.ics`;a.click();URL.revokeObjectURL(u)}catch(e){toast(e.message,true)}}

function table(items,keys,heads,opts={}){
  if(!items?.length)return opts.emptyHtml||'<p class="empty">No records available.</p>';
  return `<div class="table-wrap"><table class="data-table"><thead><tr>${heads.map(x=>`<th>${esc(x)}</th>`).join('')}</tr></thead><tbody>${items.map(x=>`<tr ${opts.caseKey&&x[opts.caseKey]?`data-case="${esc(x[opts.caseKey])}" tabindex="0"`:''}>${keys.map((k,i)=>`<td data-label="${esc(heads[i])}">${k==='status'||k==='hearing_status'?tag(x[k]):esc(x[k]??'—')}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}

function caseTable(a,emptyAction=''){
  if(!a?.length){
    return `<div class="empty-state"><b>No cases match your current view</b><span>Cases assigned to your account or matching your filters will appear here.</span>${emptyAction}</div>`;
  }
  return `<div class="table-wrap"><table class="data-table"><thead><tr><th>Case</th><th>Parties</th><th>Judge / Court</th><th>Status</th><th>Next hearing</th></tr></thead><tbody>${a.map(c=>`<tr data-case="${c.id}" tabindex="0"><td data-label="Case"><b>${esc(c.case_number)}</b><br><small>${esc(c.title)}</small></td><td data-label="Parties">${esc(c.plaintiff)}<br><small>v. ${esc(c.defendant)}</small></td><td data-label="Judge / Court">${esc(c.judge_name||'Pending')}<br><small>${esc(c.court||'Court TBA')}</small></td><td data-label="Status">${tag(c.status)}</td><td data-label="Next hearing">${esc(c.next_hearing||'—')}</td></tr>`).join('')}</tbody></table></div>`;
}

function renderActionItems(ai){
  if(!ai)return '<p class="empty">No pending action items.</p>';
  const items=[];
  if(ai.pending_filings?.length){
    ai.pending_filings.forEach(f=>items.push(`<div class="triage-item"><div><b>Review filing: ${esc(f.case_number)}</b><small>${esc(f.title)} · by ${esc(f.submitter)}</small></div><button type="button" class="btn secondary sm" data-nav="#/filings">Review</button></div>`));
  }
  if(ai.pending_certified_copies?.length){
    ai.pending_certified_copies.forEach(r=>items.push(`<div class="triage-item"><div><b>Certified copy: ${esc(r.case_number)}</b><small>Requested by ${esc(r.requester)}</small></div><button type="button" class="btn secondary sm" data-nav="#/certified-copies">Review</button></div>`));
  }
  if(ai.pending_document_requests?.length){
    ai.pending_document_requests.forEach(r=>items.push(`<div class="triage-item"><div><b>Upload needed: ${esc(r.title)}</b><small>${esc(r.case_number)}${r.due_date?' · Due '+esc(r.due_date):''}</small></div><button type="button" class="btn primary sm" data-nav="#/cases/${r.case_id}?tab=${encodeURIComponent('Documents & Requests')}">Upload</button></div>`));
  }
  if(ai.pending_lawyer_requests?.length){
    ai.pending_lawyer_requests.forEach(r=>items.push(`<div class="triage-item"><div><b>Client request: ${esc(r.client_name)}</b><small>${esc(r.case_number||'General consultation')}</small></div><button type="button" class="btn secondary sm" data-nav="#/lawyer-requests">Respond</button></div>`));
  }
  if(ai.draft_orders?.length){
    ai.draft_orders.forEach(o=>items.push(`<div class="triage-item"><div><b>Draft order: ${esc(o.title)}</b><small>${esc(o.case_number)}</small></div><button type="button" class="btn secondary sm" data-nav="#/cases/${o.case_id}?tab=${encodeURIComponent('Orders & Judgment')}">Open</button></div>`));
  }
  if(ai.draft_judgments?.length){
    ai.draft_judgments.forEach(j=>items.push(`<div class="triage-item"><div><b>Draft judgment: ${esc(j.title)}</b><small>${esc(j.case_number)}</small></div><button type="button" class="btn secondary sm" data-nav="#/cases/${j.case_id}?tab=${encodeURIComponent('Orders & Judgment')}">Open</button></div>`));
  }
  if(ai.unread_messages>0){
    items.push(`<div class="triage-item"><div><b>${ai.unread_messages} unread case message${ai.unread_messages===1?'':'s'}</b><small>Open a case to reply in the Messages tab.</small></div><button type="button" class="btn secondary sm" data-nav="#/cases">View cases</button></div>`);
  }
  if(!items.length)return '<div class="empty-state"><b>All caught up</b><span>No pending filings, document requests, or reviews require action right now.</span></div>';
  return items.join('');
}

async function dashboard(){
  pageTitle('Dashboard');
  view.innerHTML=loadingHTML('Loading dashboard...');
  const [d,n]=await Promise.all([api('/api/dashboard'),api('/api/notifications')]);
  const s=d.summary;
  const c=[['▦',me.role==='ADMIN'?'Total cases':'My cases',s.total],['◌',me.role==='CLIENT'?'Active cases':'Open cases',s.active],['◷','Pending cases',s.pending],['✓','Disposed cases',s.disposed],['◫',"Today's hearings",s.today]];
  if(me.role==='ADMIN')c.push(['♙','Judges',s.judges||0],['♧','Lawyers',s.lawyers||0],['●','Clients',s.clients||0]);
  const todayUtc=new Date().toISOString().slice(0,10);
  const todaysHearings=d.upcoming.filter(h=>h.hearing_date===todayUtc||h.hearing_date===localISODate());
  const actions={
    ADMIN:[['+ Register case','#/cases'],['Filing review','#/filings'],['Certified copies','#/certified-copies'],['Manage users','#/users'],['Platform settings','#/admin']],
    JUDGE:[['My assigned cases','#/cases'],['Open hearing calendar','#/hearings'],['Today’s cause list','#/cause-list']],
    LAWYER:[['+ File a case','#/file-case'],['Open my cases','#/cases'],['Client requests','#/lawyer-requests'],['Certified copies','#/certified-copies']],
    CLIENT:[['+ File a case','#/file-case'],['View my cases','#/cases'],['Find a lawyer','#/lawyer-directory'],['Certified copies','#/certified-copies']]
  }[me.role]||[];

  view.innerHTML=`
    <div class="grid metrics">${c.map(x=>`<article class="metric"><span class="metric-icon">${x[0]}</span><small>${esc(x[1])}</small><strong>${esc(x[2])}</strong><em>Current records</em></article>`).join('')}</div>
    <div class="triage-grid">
      <section class="panel"><div class="panel-heading"><h3>Today's hearings</h3><button type="button" class="link" data-nav="#/cause-list">Open cause list →</button></div>${todaysHearings.length?todaysHearings.map(h=>`<div class="triage-item"><div><b>${esc(h.hearing_time||'TBA')} · ${esc(h.case_number)}</b><small>${esc(h.title)} · ${esc(h.courtroom||'Courtroom TBA')}</small></div><div class="filters"><button type="button" class="btn secondary sm" data-ics-hearing="${h.id}">.ics</button><button type="button" class="btn primary sm" data-nav="#/cases/${h.case_id}">Open</button></div></div>`).join(''):'<div class="empty-state"><b>No hearings scheduled today</b><span>Check the hearing calendar for upcoming listings.</span><button type="button" class="btn secondary sm" data-nav="#/hearings">Open calendar</button></div>'}</section>
      <section class="panel"><div class="panel-heading"><h3>Pending action items</h3></div>${renderActionItems(d.action_items)}</section>
    </div>
    <section class="panel quick-actions-panel"><div><p class="eyebrow">YOUR WORKSPACE</p><h3>Quick access</h3></div><div class="quick-actions">${actions.map(x=>`<button type="button" class="btn secondary" data-nav="${x[1]}">${esc(x[0])} <span>→</span></button>`).join('')}</div></section>
    <div class="grid two">
      <section class="panel"><h3>${me.role==='ADMIN'?'Case status overview':'Recent case activity'}</h3>${me.role==='ADMIN'?`<div class="chart">${d.chart.map(x=>`<div class="bar" style="--v:${x.count}"><span>${esc(x.status)}<br><b>${x.count}</b></span></div>`).join('')}</div>`:`<div id="recentCases">${caseTable(d.recent)}</div>`}</section>
      <section class="panel"><div class="panel-heading"><h3>Upcoming hearings</h3><button type="button" class="link" data-nav="#/hearings">Calendar →</button></div><div class="list">${d.upcoming.length?d.upcoming.slice(0,6).map(h=>`<div class="item"><i>◫</i><div><b>${esc(h.case_number)} · ${esc(h.title)}</b><small>${esc(h.hearing_date)} at ${esc(h.hearing_time||'TBA')} · ${esc(h.courtroom||'Courtroom TBA')}</small></div></div>`).join(''):'<p class="empty">No upcoming hearings.</p>'}</div></section>
    </div>
    <section class="panel" style="margin-top:16px"><div class="panel-heading"><h3>Recent notifications</h3><button type="button" class="link" data-nav="#/notifications">View all &amp; preferences →</button></div>${n.notifications.length?n.notifications.slice(0,4).map(x=>`<div class="notification ${x.is_read?'':'unread'}"><b>${esc(x.title)}</b><small>${esc(x.body)} · ${esc(x.created_at)}</small></div>`).join(''):'<p class="empty">You have no notifications.</p>'}</section>`;
  view.querySelectorAll('[data-ics-hearing]').forEach(b=>b.onclick=()=>downloadHearingCalendar(b.dataset.icsHearing));
}

async function cases(){
  pageTitle(me.role==='ADMIN'?'Case management':'My cases');
  view.innerHTML=loadingHTML('Loading cases...');
  const d=await api('/api/cases');
  const emptyCta=me.role==='ADMIN'?'<button type="button" class="btn primary sm" id="emptyNewCase">+ Register case</button>':(['CLIENT','LAWYER'].includes(me.role)?'<button type="button" class="btn primary sm" data-nav="#/file-case">+ File a case</button>':'');
  view.innerHTML=`<div class="actions"><h2>${me.role==='ADMIN'?'All court cases':'Cases assigned to you'}</h2><div class="filters"><div class="search"><input id="caseSearch" placeholder="Search case, party, or title"></div><select id="statusFilter"><option value="">All statuses</option>${['Filed','Registered','Pending','Under Hearing','Evidence','Arguments','Reserved for Judgment','Disposed','Withdrawn','Settled','Closed'].map(x=>`<option>${x}</option>`).join('')}</select>${me.role==='ADMIN'?'<button type="button" class="btn primary" id="newCase">+ Register case</button>':(['CLIENT','LAWYER'].includes(me.role)?'<button type="button" class="btn primary" data-nav="#/file-case">+ File a case</button>':'')}</div></div><section class="panel" id="caseList">${caseTable(d.cases,emptyCta)}</section>`;
  $('#caseSearch').oninput=e=>updateCases(e.target.value,$('#statusFilter').value,emptyCta);
  $('#statusFilter').onchange=e=>updateCases($('#caseSearch').value,e.target.value,emptyCta);
  if($('#newCase'))$('#newCase').onclick=caseModal;
  if($('#emptyNewCase'))$('#emptyNewCase').onclick=caseModal;
}
async function updateCases(q,s,emptyCta=''){
  const d=await api(`/api/cases?q=${encodeURIComponent(q)}&status=${encodeURIComponent(s)}`);
  $('#caseList').innerHTML=caseTable(d.cases,emptyCta);
  if($('#emptyNewCase'))$('#emptyNewCase').onclick=caseModal;
}

async function clientCaseList(tab){
  pageTitle(tab==='Timeline'?'Case timeline':tab==='Documents & Requests'?'My case documents':'My lawyer');
  view.innerHTML=loadingHTML('Loading your cases...');
  const d=await api('/api/cases');
  const title=tab==='Timeline'?'Choose a case to view its timeline':tab==='Documents & Requests'?'Choose a case to view or submit documents':'Choose a case to view your lawyer and case details';
  view.innerHTML=`<section class="panel"><h3>${title}</h3><p class="field-help">Select one of your assigned cases to open this section.</p><div id="clientCaseList">${caseTable(d.cases,'<button type="button" class="btn primary sm" data-nav="#/file-case">+ File a case</button>')}</div></section>`;
  $('#clientCaseList').onclick=e=>{
    const row=e.target.closest('[data-case]');
    if(row){e.stopPropagation();navigate(`#/cases/${row.dataset.case}?tab=${encodeURIComponent(tab)}`)}
  };
}

function partyBuilderHTML(existing=[]){
  return `<div class="full"><label>Additional parties (optional)</label><div class="party-builder" id="partyBuilder"><div id="partyRows">${existing.map(p=>partyRowHTML(p)).join('')}</div><button type="button" class="btn secondary sm" id="addPartyRow" style="margin-top:8px">+ Add party</button></div><small class="field-help">Add co-plaintiffs, co-defendants, petitioners, respondents, prosecutors, or representatives.</small></div>`;
}
function partyRowHTML(p={}){
  const roles=['Plaintiff','Defendant','Petitioner','Respondent','Prosecutor','Representative'];
  return `<div class="party-row"><input name="party_name" placeholder="Full name" value="${esc(p.name||'')}"><select name="party_role">${roles.map(r=>`<option ${p.role===r?'selected':''}>${r}</option>`).join('')}</select><input name="party_rep" placeholder="Represented by (optional)" value="${esc(p.represented_by||'')}"><button type="button" class="btn danger-outline sm" data-remove-party>Remove</button></div>`;
}
function wirePartyBuilder(){
  const wrap=$('#partyBuilder');if(!wrap)return;
  $('#addPartyRow').onclick=()=>$('#partyRows').insertAdjacentHTML('beforeend',partyRowHTML());
  wrap.onclick=e=>{if(e.target.matches('[data-remove-party]'))e.target.closest('.party-row').remove()};
}
function readPartiesFromForm(form){
  const rows=[...form.querySelectorAll('.party-row')];
  const parties=[];
  for(const row of rows){
    const name=row.querySelector('[name=party_name]').value.trim();
    const role=row.querySelector('[name=party_role]').value;
    const represented_by=row.querySelector('[name=party_rep]').value.trim();
    if(name)parties.push({name,role,represented_by});
  }
  return parties;
}

function fileCaseModal(){
  modal(`<h2>Submit a case filing</h2><p>Your filing stays private while court staff review it.</p><form id="fileCaseForm" class="form-grid"><label>Case title<input name="title" required maxlength="240"></label><label>Category<select name="category"><option>Civil</option><option>Criminal</option><option>Family</option><option>Commercial</option><option>Other</option></select></label><label>Plaintiff / petitioner<input name="plaintiff" required></label><label>Defendant / respondent<input name="defendant" required></label>${partyBuilderHTML()}<label class="full">Case details<textarea name="description" rows="4"></textarea></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button class="btn secondary" type="button" data-close-modal>Cancel</button><button class="btn primary" type="submit">Submit for court review</button></div></form>`);
  wirePartyBuilder();
  $('#fileCaseForm').onsubmit=async e=>{
    e.preventDefault();
    await withFormBusy(e.target,async()=>{
      const v=Object.fromEntries(new FormData(e.target));
      delete v.party_name;delete v.party_role;delete v.party_rep;
      v.parties=readPartiesFromForm(e.target);
      const r=await api('/api/cases',{method:'POST',body:JSON.stringify(v)});
      toast(`${r.message} ${r.case_number}`);
      close();
      navigate(`#/cases/${r.id}`);
    });
  };
}

async function filingReview(){
  pageTitle('Filing review');
  view.innerHTML=loadingHTML('Loading pending filings...');
  const [d,options]=await Promise.all([api('/api/filings'),api('/api/courts')]);
  view.innerHTML=`<div class="actions"><div><h2>Case filing review</h2><p class="field-help">Review private submissions before assigning a court and judge.</p></div><span>${d.filings.length} pending</span></div>${d.filings.length?d.filings.map(f=>`<section class="panel" style="margin-bottom:14px"><h3>${esc(f.title)} · ${esc(f.case_number)}</h3><p>${esc(f.category)} · ${esc(f.plaintiff)} v. ${esc(f.defendant)}</p><small class="field-help">Submitted by ${esc(f.submitter)} · ${esc(f.created_at)}</small><p>${esc(f.description||'')}</p><form class="filing-review" data-filing="${f.id}"><label>Court<select name="court_id" required>${options.courts.map(x=>`<option value="${x.id}">${esc(x.name)}</option>`).join('')}</select></label><label>Judge<select name="judge_id" required>${options.judges.map(x=>`<option value="${x.id}">${esc(x.name)}</option>`).join('')}</select></label><label>Courtroom<select name="courtroom_id"><option value="">Assign later</option>${options.courtrooms.map(x=>`<option value="${x.id}">${esc(x.number)}</option>`).join('')}</select></label><label>Lawyer<select name="lawyer_id"><option value="">Assign later</option>${options.lawyers.map(x=>`<option value="${x.id}">${esc(x.name)}</option>`).join('')}</select></label><label>Review note<input name="review_note" maxlength="1000"></label><button class="btn primary" type="submit">Accept &amp; register</button><button class="btn danger-outline" type="button" data-reject-filing="${f.id}">Reject</button></form></section>`).join(''):'<section class="panel empty-state"><b>No filings awaiting review</b><span>Client and lawyer case filings will appear here for registration.</span></section>'}`;
  document.querySelectorAll('.filing-review').forEach(form=>{
    form.onsubmit=async e=>{
      e.preventDefault();
      await withFormBusy(form,async()=>{
        const r=await api(`/api/filings/${form.dataset.filing}`,{method:'PATCH',body:JSON.stringify({...Object.fromEntries(new FormData(form)),status:'Accepted'})});
        toast(r.message);
        filingReview();
      },null);
    };
  });
  document.querySelectorAll('[data-reject-filing]').forEach(b=>{
    b.onclick=async()=>{
      const form=b.closest('section').querySelector('form');
      await withFormBusy(form,async()=>{
        const data=Object.fromEntries(new FormData(form));
        const r=await api(`/api/filings/${b.dataset.rejectFiling}`,{method:'PATCH',body:JSON.stringify({...data,status:'Rejected'})});
        toast(r.message);
        filingReview();
      },null);
    };
  });
}

async function renderCaseMessages(cid,caseDocs){
  const el=$('#tabBody');
  el.innerHTML=loadingHTML('Loading case conversation...');
  try{
    const base=await api(`/api/cases/${cid}/messages`),peers=base.participants.filter(x=>x.id!==me.id);
    if(!peers.length){
      el.innerHTML='<section class="panel empty-state"><b>No messaging peer assigned yet</b><span>Messages become available once both a client and a lawyer are assigned to this case.</span></section>';
      return;
    }
    if(!peers.some(x=>x.id===caseMessagePeer))caseMessagePeer=peers[0].id;
    const d=await api(`/api/cases/${cid}/messages?with=${caseMessagePeer}`);
    const docsList=caseDocs||(await api(`/api/cases/${cid}`)).documents;
    const shareable=docsList.filter(x=>x.uploaded_by===me.id&&(me.role!=='LAWYER'||x.client_visible));
    const msgTabBtn=document.querySelector('.tabs button[data-tab="Messages"]');
    if(msgTabBtn){
      msgTabBtn.innerHTML=`Messages${d.unread_count?` <span class="tab-badge">${d.unread_count}</span>`:''}`;
    }
    el.innerHTML=`<section class="panel"><div class="actions"><h3>Case conversation</h3><label style="margin:0;min-width:220px">Participant<select id="messagePeer">${peers.map(x=>`<option value="${x.id}" ${x.id===caseMessagePeer?'selected':''}>${esc(x.name)} · ${esc(x.role)}</option>`).join('')}</select></label></div><div class="case-messages">${d.messages.map(m=>`<article class="message ${m.sender_id===me.id?'sent':'received'}"><b>${esc(m.sender_name)}</b><p>${esc(m.content)}</p>${m.shared_document_id?`<button type="button" class="link" data-shared-doc="${m.shared_document_id}" data-doc-name="${esc(m.shared_document_name||'shared-document')}">⇩ ${esc(m.shared_document_name||'Download shared document')}</button>`:''}<small>${esc(m.created_at)}${m.read_at?' · Read':''}</small></article>`).join('')||'<p class="empty">No messages yet. Send a message to start the conversation.</p>'}</div><form id="messageForm" class="form-grid"><label class="full">Message<textarea name="content" rows="3" maxlength="4000" required placeholder="Write a message to your case participant..."></textarea></label><label class="full">Attach an eligible document<select name="document_id"><option value="">No attachment</option>${shareable.map(x=>`<option value="${x.id}">${esc(x.filename)}</option>`).join('')}</select></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button class="btn primary" type="submit">Send message</button></div></form></section>`;
    $('#messagePeer').onchange=e=>{caseMessagePeer=Number(e.target.value);renderCaseMessages(cid,docsList)};
    $('#messageForm').onsubmit=async e=>{
      e.preventDefault();
      await withFormBusy(e.target,async()=>{
        const v=Object.fromEntries(new FormData(e.target));
        const r=await api(`/api/cases/${cid}/messages`,{method:'POST',body:JSON.stringify({recipient_id:caseMessagePeer,content:v.content,document_id:v.document_id||null})});
        toast(r.message);
        renderCaseMessages(cid,docsList);
      });
    };
    el.querySelectorAll('[data-shared-doc]').forEach(b=>b.onclick=()=>download(b.dataset.sharedDoc,b.dataset.docName));
  }catch(x){el.innerHTML=`<p class="empty">${esc(x.message)}</p>`}
}

async function lawyerDirectory(){
  pageTitle('Find a lawyer');
  view.innerHTML=loadingHTML('Loading lawyer directory...');
  const [d,casesData]=await Promise.all([api('/api/lawyers'),api('/api/cases')]);
  view.innerHTML=`<div class="lawyer-directory-intro"><p class="eyebrow">COURTFLOW LAWYER DIRECTORY</p><h2>Find a lawyer for your case.</h2><p>Profiles show registered accounts only. CourtFlow does not publish unverified ratings or experience claims.</p><label>Search lawyers<input id="lawyerSearch" type="search" placeholder="Name or email"></label></div><div class="lawyer-grid" id="lawyerCards"></div>`;
  const drawCards=list=>{
    $('#lawyerCards').innerHTML=list.length?list.map(l=>`<article class="lawyer-card"><div class="lawyer-avatar">${esc(l.name.split(' ').slice(-2).map(x=>x[0]).join(''))}</div><h3>${esc(l.name)}</h3><p class="lawyer-specialty">Registered CourtFlow lawyer</p><p>${esc(l.email)}</p><button type="button" class="btn primary wide" data-request-lawyer="${l.id}">Request this lawyer <span>→</span></button></article>`).join(''):'<section class="panel empty-state"><b>No lawyers found</b><span>Try a different name or email search.</span></section>';
    $('#lawyerCards').querySelectorAll('[data-request-lawyer]').forEach(b=>b.onclick=()=>lawyerRequestModal(list.find(l=>String(l.id)===b.dataset.requestLawyer),casesData.cases));
  };
  drawCards(d.lawyers);
  $('#lawyerSearch').oninput=async e=>{
    const x=await api('/api/lawyers?q='+encodeURIComponent(e.target.value));
    drawCards(x.lawyers);
  };
}

function lawyerRequestModal(lawyer,casesList){
  if(!lawyer)return;
  const caseField=casesList.length?`<label>Case for representation<select name="case_id"><option value="">General consultation / appeal request</option>${casesList.map(c=>`<option value="${c.id}">${esc(c.case_number)} · ${esc(c.title)}</option>`).join('')}</select></label>`:'<input type="hidden" name="case_id" value="">';
  modal(`<h2>Request ${esc(lawyer.name)}</h2><p>Registered CourtFlow account</p><form id="lawyerRequestForm"><input type="hidden" name="lawyer_id" value="${lawyer.id}">${caseField}<label>Message to the lawyer<textarea name="message" rows="4" placeholder="Briefly describe your case, appeal or the help you need."></textarea></label><div class="form-error hidden" role="alert"></div><div class="form-actions"><button type="button" class="btn secondary" data-close-modal>Cancel</button><button class="btn primary" type="submit">Send request</button></div></form>`);
  $('#lawyerRequestForm').onsubmit=async e=>{
    e.preventDefault();
    await withFormBusy(e.target,async()=>{
      const r=await api('/api/lawyer-requests',{method:'POST',body:JSON.stringify(Object.fromEntries(new FormData(e.target)))});
      toast(r.message);
      close();
    });
  };
}

async function lawyerRequests(){
  pageTitle('Client requests');
  view.innerHTML=loadingHTML('Loading client requests...');
  const d=await api('/api/lawyer-requests');
  view.innerHTML=`<div class="actions"><div><h2>Client representation requests</h2><p class="field-help">Review requests from clients asking you to represent them in a case or appeal.</p></div></div><div class="request-list">${d.requests.length?d.requests.map(r=>`<article class="request-card"><div class="request-card-head"><div><p class="eyebrow">${esc(r.case_number||'General consultation')} ${r.category?'· '+esc(r.category):''}</p><h3>${esc(r.client_name)}</h3><p>${esc(r.title||'Representation inquiry')}</p></div>${tag(r.status)}</div>${r.message?`<blockquote>${esc(r.message)}</blockquote>`:'<p class="request-no-message">No message was included.</p>'}<small class="request-date">Received ${esc(r.created_at)}</small>${r.status==='Pending'?`<div class="request-actions"><button type="button" class="btn secondary" data-request-action="Declined" data-request-id="${r.id}">Decline</button><button type="button" class="btn primary" data-request-action="Accepted" data-request-id="${r.id}">Accept request <span>→</span></button></div>`:''}</article>`).join(''):'<section class="panel empty-state"><b>No client requests yet</b><span>New representation requests will appear here.</span></section>'}</div>`;
  view.querySelectorAll('[data-request-action]').forEach(b=>b.onclick=async()=>{
    b.disabled=true;
    try{
      const r=await api(`/api/lawyer-requests/${b.dataset.requestId}`,{method:'PATCH',body:JSON.stringify({status:b.dataset.requestAction})});
      toast(r.message);loadNotices();lawyerRequests();
    }catch(x){b.disabled=false;toast(x.message,true)}
  });
}

function people(items,label){
  return `<section class="panel" style="margin-top:16px"><h3>${esc(label)}</h3>${items?.length?items.map(x=>`<div class="item"><i>♙</i><div><b>${esc(x.name)}</b><small>${esc(x.email||x.role||'')} ${x.represented_by?' · Rep: '+esc(x.represented_by):''} ${x.phone?' · '+esc(x.phone):''}</small></div></div>`).join(''):'<p class="empty">None listed yet.</p>'}</section>`;
}

function docs(items){
  if(!items?.length)return '<div class="empty-state"><b>No documents yet</b><span>Upload supporting records securely to make them part of this case.</span></div>';
  return `<section class="panel">${table(items,['filename','doc_type','uploader','uploaded_at'],['Document','Type','Uploaded by','Date'])}<div class="document-actions">${items.map(x=>`<button type="button" class="link doc" data-doc="${x.id}" data-filename="${esc(x.filename)}">⇩ Download ${esc(x.filename)}</button>${(['ADMIN','JUDGE'].includes(me.role)||x.uploaded_by===me.id)?`<button type="button" class="link" style="color:var(--red)" data-archive-doc="${x.id}">Archive ${esc(x.filename)}</button>`:''}`).join('')}</div></section>`;
}

function countdownLabel(nextDate){
  if(!nextDate)return 'Next hearing: Not scheduled';
  const target=new Date(`${nextDate}T00:00:00Z`),today=new Date(`${localISODate()}T00:00:00Z`);
  const diff=Math.round((target-today)/86400000);
  if(diff===0)return `Hearing today (${nextDate})`;
  if(diff===1)return `Hearing tomorrow (${nextDate})`;
  if(diff>1)return `Next hearing in ${diff} days (${nextDate})`;
  return `Hearing date ${nextDate}`;
}

async function detail(id,startTab='Overview & AI Brief'){
  view.innerHTML=loadingHTML('Loading case workspace...');
  const tabMap={
    'Overview':'Overview & AI Brief',
    'Overview & AI Brief':'Overview & AI Brief',
    'Parties':'Overview & AI Brief',
    'Lawyers':'Overview & AI Brief',
    'Timeline':'Timeline',
    'Hearings':'Hearings & Proceedings',
    'Proceedings':'Hearings & Proceedings',
    'Hearings & Proceedings':'Hearings & Proceedings',
    'Documents':'Documents & Requests',
    'Documents & Requests':'Documents & Requests',
    'Messages':'Messages',
    'Orders':'Orders & Judgment',
    'Judgment':'Orders & Judgment',
    'Orders & Judgment':'Orders & Judgment'
  };
  const resolvedTab=tabMap[startTab]||'Overview & AI Brief';
  currentView={page:'detail',caseId:id,tab:resolvedTab};
  const d=await api('/api/cases/'+id),c=d.case;
  pageTitle(c.case_number);
  const tabs=['Overview & AI Brief','Timeline','Hearings & Proceedings','Documents & Requests',...(['CLIENT','LAWYER'].includes(me.role)?['Messages']:[]),'Orders & Judgment'];
  const terminal=TERMINAL_STATUSES.includes(c.status);
  const nextScheduled=(d.hearings||[]).find(h=>h.status==='Scheduled');
  const stageChoices=(CASE_TRANSITIONS[c.status]||[]).filter(s=>!TERMINAL_STATUSES.includes(s));

  const draw=t=>{
    let h='';
    if(t==='Overview & AI Brief'){
      h=`<section class="panel"><div class="detail-grid">
        <div><small>Case type</small><b>${esc(c.case_type)}</b></div>
        <div><small>Case status</small>${tag(c.status)}</div>
        <div><small>Priority</small>${tag(c.priority||'Normal')}</div>
        <div><small>Filing date</small><b>${esc(c.filing_date)}</b></div>
        <div><small>Court</small><b>${esc(c.court||'Pending assignment')} · ${esc(c.courtroom||'TBA')}</b></div>
        <div><small>Presiding judge</small><b>${esc(c.judge_name||'Pending assignment')}</b></div>
      </div>
      <div style="margin-top:16px"><h3>Parties</h3><div class="parties-list">${(d.parties?.length?d.parties:[{name:c.plaintiff,party_role:'Plaintiff'},{name:c.defendant,party_role:'Defendant'}]).map(p=>`<div class="party-chip"><b>${esc(p.name)}</b><small>${esc(p.party_role)}${p.represented_by?' · Counsel: '+esc(p.represented_by):''}</small></div>`).join('')}</div></div>
      <div style="margin-top:16px"><h3>Description</h3><p>${esc(c.description||'No description available.')}</p></div>
      <div class="case-actions">
        ${me.role==='JUDGE'&&!terminal?'<button type="button" class="btn primary" id="newOrder">Create / publish order</button><button type="button" class="btn secondary" id="newJudgment">Create / publish judgment</button>':''}
        ${(me.role==='JUDGE'||me.role==='ADMIN')&&!terminal?'<button type="button" class="btn danger-outline" id="closeCase">✕ Close case</button>':''}
        ${me.role==='LAWYER'?'<button type="button" class="btn secondary" id="newNote">Add private case note</button><button type="button" class="btn secondary" id="newSummary">Add client-visible summary</button>':''}
        ${me.role==='CLIENT'?'<div class="client-callout"><span>▤</span><div><b>Have supporting material?</b><small>Submit a document securely for this case.</small></div><button type="button" class="btn primary" id="clientUpload">Upload document</button></div>':''}
        ${me.role==='ADMIN'?'<button type="button" class="btn secondary" id="assignParties">+ Assign lawyer/client</button>':''}
      </div>
      ${(['ADMIN','JUDGE'].includes(me.role)&&!terminal&&stageChoices.length)?`<form id="stageForm" class="stage-bar"><label style="margin:0">Advance case stage</label><select name="status">${stageChoices.map(s=>`<option value="${esc(s)}">${esc(s)}</option>`).join('')}</select><button type="submit" class="btn secondary sm">Update stage</button></form>`:''}
      </section>
      <section class="panel ai-panel" style="margin-top:16px"><h3>◈ AI case explainer</h3><p class="field-help">Get this case's status and next steps explained in plain language.</p><div class="case-actions"><button type="button" class="btn secondary" id="aiExplain">✨ Explain this case</button><button type="button" class="btn secondary" id="dlSummary">⇩ Download summary (PDF)</button></div><div id="aiPanel"></div></section>
      ${people(d.lawyers,'Counsel on record')}
      ${people(d.clients,'Linked clients')}
      ${clientSummaries(d.client_summaries)}
      ${d.notes?`<section class="panel" style="margin-top:16px"><h3>Private lawyer notes</h3>${d.notes.length?d.notes.map(n=>`<div class="item"><i>✎</i><div><b>Private note</b><small>${esc(n.created_at)}</small><p>${esc(n.content)}</p></div></div>`).join(''):'<p class="empty">No private notes yet.</p>'}</section>`:''}`;
    }else if(t==='Timeline'){
      h=`<section class="panel"><h3>Case timeline</h3>${d.timeline.length?`<div class="timeline">${d.timeline.map(x=>`<div class="event"><b>${esc(x.event)}</b><small>${esc(x.event_date)} · ${esc(x.related_type)}</small><p>${esc(x.description)}</p></div>`).join('')}</div>`:'<p class="empty">No timeline entries yet.</p>'}</section>`;
    }else if(t==='Hearings & Proceedings'){
      h=`<section class="panel"><div class="panel-heading"><h3>Hearings</h3>${(me.role==='ADMIN'||me.role==='JUDGE')&&!terminal?'<button type="button" class="btn primary sm" id="schedule">+ Schedule hearing</button>':''}</div>${table(d.hearings,['hearing_date','hearing_time','hearing_type','purpose','status'],['Date','Time','Type','Purpose','Status'],{emptyHtml:'<p class="empty">No hearings recorded yet.</p>'})}</section>
      <section class="panel" style="margin-top:16px"><div class="panel-heading"><h3>Court proceedings</h3>${me.role==='JUDGE'&&d.hearings?.length&&!terminal?'<button type="button" class="btn primary sm" id="newProceeding">+ Record proceedings</button>':''}</div>${d.proceedings?table(d.proceedings,['proceeding_date','proceedings','decision_action','next_hearing'],['Date','Proceedings','Decision','Next hearing'],{emptyHtml:'<p class="empty">No proceedings recorded yet.</p>'}):'<p class="empty">Proceedings are visible only to the court and presiding judge.</p>'}</section>`;
    }else if(t==='Documents & Requests'){
      h=docRequests(d.document_requests,c.id)+docs(d.documents)+`<div class="upload-zone"><div><b>${me.role==='CLIENT'?'Submit a document to this case':'Add a case document'}</b><small>${me.role==='CLIENT'?'Accepted: Evidence, Affidavit, supporting records and other submissions.':'Files are access-controlled and recorded in the timeline.'}</small></div><button type="button" class="btn primary" id="upload">+ Upload document</button>${me.role==='LAWYER'?'<button type="button" class="btn secondary" id="reqDoc">+ Request document from client</button>':''}</div>`;
    }else if(t==='Messages'){
      renderCaseMessages(c.id,d.documents);
      return;
    }else if(t==='Orders & Judgment'){
      h=`<section class="panel"><div class="panel-heading"><h3>Court orders</h3>${me.role==='JUDGE'&&!terminal?'<button type="button" class="btn secondary sm" id="newOrder">+ New order</button>':''}</div>${(me.role==='JUDGE'&&d.orders?.some(x=>x.status==='Draft')?'<p class="field-help">Draft orders are shown only to the assigned judge.</p>':'')+(d.orders?.length?d.orders.map(x=>`<div class="item"><i>⚖</i><div style="flex:1"><b>${esc(x.title)} ${tag(x.status)}</b><p>${esc(x.content)}</p><small>${x.status==='Published'?'Published':'Draft'} ${esc(x.published_at||'')}</small></div>${x.status==='Draft'&&me.role==='JUDGE'?`<button type="button" class="btn primary sm" data-publish-order="${x.id}">Publish draft</button>`:''}</div>`).join(''):'<p class="empty">No orders issued yet.</p>')}</section>
      <section class="panel" style="margin-top:16px"><div class="panel-heading"><h3>Final judgment</h3>${me.role==='JUDGE'&&!terminal&&(!d.judgment||d.judgment.status!=='Published')?'<button type="button" class="btn secondary sm" id="newJudgment">Create / edit judgment</button>':''}</div>${d.judgment?`<div><h4>${esc(d.judgment.title)} ${tag(d.judgment.status)}</h4><p style="white-space:pre-wrap">${esc(d.judgment.content)}</p><small class="field-help">${d.judgment.status==='Published'?'Published':'Draft'} ${esc(d.judgment.published_at||'')}</small>${d.judgment.status==='Draft'&&me.role==='JUDGE'&&!terminal?`<div class="form-actions"><button type="button" class="btn primary" data-publish-judgment="${c.id}">Publish draft judgment</button></div>`:''}</div>`:'<p class="empty">No judgment recorded yet.</p>'}</section>`;
    }

    $('#tabBody').innerHTML=h;
    $('#tabBody').querySelectorAll('[data-publish-order]').forEach(b=>b.onclick=async()=>{try{const r=await api(`/api/orders/${b.dataset.publishOrder}/publish`,{method:'PATCH'});toast(r.message);detail(c.id,'Orders & Judgment')}catch(err){toast(err.message,true)}});
    $('#tabBody').querySelectorAll('[data-publish-judgment]').forEach(b=>b.onclick=async()=>{try{const r=await api(`/api/judgments/${b.dataset.publishJudgment}/publish`,{method:'PATCH'});toast(r.message);detail(c.id,'Orders & Judgment')}catch(err){toast(err.message,true)}});
    if($('#stageForm'))$('#stageForm').onsubmit=async e=>{e.preventDefault();await withFormBusy(e.target,async()=>{const r=await api(`/api/cases/${c.id}/status`,{method:'PATCH',body:JSON.stringify(Object.fromEntries(new FormData(e.target)))});toast(r.message);detail(c.id,'Overview & AI Brief')},null)};
    if($('#schedule'))$('#schedule').onclick=()=>hearingModal(c);
    if($('#upload'))$('#upload').onclick=()=>uploadModal(c);
    if($('#clientUpload'))$('#clientUpload').onclick=()=>uploadModal(c);
    if($('#newOrder'))$('#newOrder').onclick=()=>judicialModal(c,'orders','Order');
    if($('#newJudgment'))$('#newJudgment').onclick=()=>judicialModal(c,'judgments','Judgment');
    if($('#newProceeding'))$('#newProceeding').onclick=()=>proceedingsModal(c,d.hearings);
    if($('#newNote'))$('#newNote').onclick=()=>noteModal(c);
    if($('#newSummary'))$('#newSummary').onclick=()=>summaryModal(c);
    if($('#closeCase'))$('#closeCase').onclick=()=>closeCaseModal(c);
    if($('#assignParties'))$('#assignParties').onclick=()=>assignModal(c);
    if($('#reqDoc'))$('#reqDoc').onclick=()=>docRequestModal(c);
    if($('#aiExplain'))$('#aiExplain').onclick=()=>aiExplain(c.id);
    if($('#dlSummary'))$('#dlSummary').onclick=()=>downloadCaseSummary(c.id);
    $('#tabBody').querySelectorAll('.doc').forEach(x=>x.onclick=()=>download(x.dataset.doc,x.dataset.filename));
    $('#tabBody').querySelectorAll('[data-archive-doc]').forEach(b=>b.onclick=async()=>{try{const r=await api(`/api/documents/${b.dataset.archiveDoc}`,{method:'DELETE'});toast(r.message);detail(c.id,'Documents & Requests')}catch(err){toast(err.message,true)}});
    $('#tabBody').querySelectorAll('[data-fulfil]').forEach(x=>x.onclick=()=>uploadModal(c,x.dataset.fulfil));
  };

  view.innerHTML=`
    <div class="case-head-sticky">
      <div class="case-head">
        <div>
          <p>${esc(c.category)} · ${esc(c.case_number)}</p>
          <h2>${esc(c.title)}</h2>
          <p>${esc(c.plaintiff)} v. ${esc(c.defendant)}</p>
          <div class="case-head-meta">${tag(c.status)} ${tag(c.priority||'Normal')} <span class="countdown-pill">◷ ${esc(countdownLabel(c.next_hearing))}</span></div>
        </div>
        <div class="case-head-actions">
          <div class="case-quick-btns">
            <button type="button" class="btn" id="quickPdf">⇩ Download PDF Brief</button>
            <button type="button" class="btn" id="quickIcs">◫ Add to Calendar (.ics)</button>
            <button type="button" class="btn" id="quickCertCopy">▣ Request Certified Copy</button>
          </div>
        </div>
      </div>
      <div class="tabs">${tabs.map(x=>`<button type="button" data-tab="${esc(x)}" class="${x===resolvedTab?'active':''}">${esc(x)}</button>`).join('')}</div>
    </div>
    <section id="tabBody"></section>`;

  $('#quickPdf').onclick=()=>downloadCaseSummary(c.id);
  $('#quickIcs').onclick=()=>nextScheduled?downloadHearingCalendar(nextScheduled.id):downloadCalendar();
  $('#quickCertCopy').onclick=()=>certifiedCopyModal([c],c.id);
  $('.tabs').onclick=e=>{
    const b=e.target.closest('button');if(!b)return;
    currentView.tab=b.dataset.tab;
    document.querySelectorAll('.tabs button').forEach(x=>x.classList.toggle('active',x===b));
    draw(b.dataset.tab);
  };
  draw(resolvedTab);
  if(['CLIENT','LAWYER'].includes(me.role)){
    api(`/api/cases/${c.id}/messages`).then(m=>{
      const msgBtn=document.querySelector('.tabs button[data-tab="Messages"]');
      if(msgBtn&&m.unread_count)msgBtn.innerHTML=`Messages <span class="tab-badge">${m.unread_count}</span>`;
    }).catch(()=>{});
  }
}

async function hearings(){
  pageTitle('Hearings & calendar');
  view.innerHTML=loadingHTML('Loading hearing calendar...');
  const d=await api('/api/hearings');
  view.innerHTML=`<div class="actions"><div><h2>Hearings &amp; calendar</h2><p class="field-help">Review hearing dates across your assigned cases.</p></div><div class="filters"><button type="button" class="btn secondary" id="syncCal">▧ Export Calendar (.ics)</button>${(me.role==='ADMIN'||me.role==='JUDGE')?'<button type="button" class="btn primary" id="quickHearing">+ Schedule hearing</button>':''}</div></div><section class="panel court-calendar-panel"><div id="courtCalendar"></div></section><section class="panel"><h3>All hearings</h3>${table(d.hearings,['hearing_date','hearing_time','case_number','title','courtroom','judge_name','status'],['Date','Time','Case','Title','Courtroom','Judge','Status'],{caseKey:'case_id'})}${(me.role==='ADMIN'||me.role==='JUDGE')?adjournList(d.hearings):''}</section>`;
  drawCalendar(d.hearings);
  $('#syncCal').onclick=downloadCalendar;
  if($('#quickHearing'))$('#quickHearing').onclick=async()=>{const c=(await api('/api/cases')).cases;if(!c.length)return toast('No accessible cases.',true);hearingModal(c[0])};
  wireAdjourn();
}

function drawCalendar(hs){
  const wrap=$('#courtCalendar');if(!wrap)return;
  const yy=calendarCursor.getFullYear(),mm=calendarCursor.getMonth(),first=new Date(yy,mm,1),offset=first.getDay(),start=new Date(yy,mm,1-offset),names=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'];
  const monthName=new Intl.DateTimeFormat('en-IN',{month:'long',year:'numeric'}).format(first);
  const days=Array.from({length:42},(_,i)=>{
    const dt=new Date(start);dt.setDate(start.getDate()+i);
    const key=`${dt.getFullYear()}-${String(dt.getMonth()+1).padStart(2,'0')}-${String(dt.getDate()).padStart(2,'0')}`,events=hs.filter(h=>h.hearing_date===key);
    const classes=[dt.getMonth()===mm?'':'outside-month',key===calendarSelected?'selected':'',key===localISODate()?'today':''].filter(Boolean).join(' ');
    return `<button type="button" class="calendar-day ${classes}" data-cal-date="${key}"><span>${dt.getDate()}</span>${events.length?`<small>${events.length} hearing${events.length===1?'':'s'}</small>`:''}</button>`;
  }).join('');
  const selected=hs.filter(h=>h.hearing_date===calendarSelected);
  wrap.innerHTML=`<div class="calendar-heading"><div><p class="eyebrow">HEARING CALENDAR</p><h3>${monthName}</h3></div><div class="calendar-controls"><button type="button" class="btn secondary" id="calPrev" aria-label="Previous month">←</button><button type="button" class="btn secondary" id="calToday">Today</button><button type="button" class="btn secondary" id="calNext" aria-label="Next month">→</button></div></div><div class="calendar-grid calendar-weekdays">${names.map(n=>`<span>${n}</span>`).join('')}</div><div class="calendar-grid">${days}</div><div class="calendar-events"><h4>${new Intl.DateTimeFormat('en-IN',{weekday:'long',day:'numeric',month:'long'}).format(new Date(calendarSelected+'T12:00:00'))}</h4>${selected.length?selected.map(h=>`<article class="calendar-event"><div><b>${esc(h.hearing_time||'Time TBA')} · ${esc(h.case_number)}</b><span>${esc(h.title)} · ${esc(h.courtroom||'Courtroom TBA')}</span></div><button type="button" class="link" data-hearing-calendar="${h.id}">Download .ics</button></article>`).join(''):'<p class="empty calendar-empty">No hearings scheduled for this day.</p>'}</div>`;
  $('#calPrev').onclick=()=>{calendarCursor=new Date(yy,mm-1,1);drawCalendar(hs)};
  $('#calNext').onclick=()=>{calendarCursor=new Date(yy,mm+1,1);drawCalendar(hs)};
  $('#calToday').onclick=()=>{const t=new Date();calendarCursor=new Date(t.getFullYear(),t.getMonth(),1);calendarSelected=localISODate(t);drawCalendar(hs)};
  wrap.querySelector('.calendar-grid:not(.calendar-weekdays)').onclick=e=>{const b=e.target.closest('[data-cal-date]');if(b){calendarSelected=b.dataset.calDate;drawCalendar(hs)}};
  wrap.querySelectorAll('[data-hearing-calendar]').forEach(b=>b.onclick=()=>downloadHearingCalendar(b.dataset.hearingCalendar));
}
function adjournList(hs){
  const open=hs.filter(h=>h.status==='Scheduled');
  return open.length?`<div class="document-actions" style="margin-top:12px">${open.map(h=>`<button type="button" class="link" data-adjourn="${h.id}" data-date="${esc(h.hearing_date)}">↺ Adjourn ${esc(h.case_number)} (${esc(h.hearing_date)})</button>`).join('')}</div>`:'';
}
function wireAdjourn(){document.querySelectorAll('[data-adjourn]').forEach(b=>b.onclick=()=>adjournModal(b.dataset.adjourn,b.dataset.date))}
function adjournModal(hid,oldDate){
  modal(`<h2>Adjourn hearing</h2><p>Currently scheduled for ${esc(oldDate)}. This records the adjournment and books the new date.</p><form id="adjournForm" class="form-grid"><label>New hearing date<input name="new_date" type="date" required></label><label>New time<input name="new_time" type="time" value="10:30"></label><label class="full">Reason<textarea name="reason" rows="2" placeholder="e.g. Judge unavailable / Counsel sought adjournment"></textarea></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button class="btn secondary" type="button" data-close-modal>Cancel</button><button class="btn primary" type="submit">Adjourn &amp; notify</button></div></form>`);
  $('#adjournForm').onsubmit=async e=>{e.preventDefault();await withFormBusy(e.target,async()=>{const v=Object.fromEntries(new FormData(e.target));const r=await api(`/api/hearings/${hid}/adjourn`,{method:'PATCH',body:JSON.stringify(v)});toast(r.message);close();hearings()})};
}

async function causeList(){
  pageTitle('Daily cause list');
  view.innerHTML=loadingHTML('Loading cause list...');
  const [opts,initial]=await Promise.all([api('/api/courts'),api(`/api/cause-list?date=${encodeURIComponent(localISODate())}`)]);
  view.innerHTML=`<div class="actions"><div><h2>Daily cause list</h2><p class="field-help">Filter scheduled hearings by date, court, judge, or courtroom.</p></div></div>
  <section class="panel"><form id="causeFilterForm" class="filters" style="margin-bottom:16px">
    <input type="date" name="date" value="${esc(initial.date)}">
    <select name="court_id"><option value="">All courts</option>${opts.courts.map(c=>`<option value="${c.id}">${esc(c.name)}</option>`).join('')}</select>
    <select name="judge_id"><option value="">All judges</option>${opts.judges.map(j=>`<option value="${j.id}">${esc(j.name)}</option>`).join('')}</select>
    <select name="courtroom_id"><option value="">All courtrooms</option>${opts.courtrooms.map(r=>`<option value="${r.id}">${esc(r.number)}</option>`).join('')}</select>
    <button type="submit" class="btn primary sm">Filter</button>
  </form><div id="causeListBody">${table(initial.cause_list,['hearing_time','case_number','title','court','courtroom','judge_name','hearing_type','hearing_status'],['Time','Case','Title','Court','Courtroom','Judge','Type','Status'],{caseKey:'case_id',emptyHtml:'<div class="empty-state"><b>No hearings listed for this date</b><span>Adjust the date or filters to view other scheduled hearings.</span></div>'})}</div></section>`;
  $('#causeFilterForm').onsubmit=async e=>{
    e.preventDefault();
    const qs=new URLSearchParams([...new FormData(e.target).entries()].filter(([,v])=>v)).toString();
    const d=await api('/api/cause-list?'+qs);
    $('#causeListBody').innerHTML=table(d.cause_list,['hearing_time','case_number','title','court','courtroom','judge_name','hearing_type','hearing_status'],['Time','Case','Title','Court','Courtroom','Judge','Type','Status'],{caseKey:'case_id',emptyHtml:'<div class="empty-state"><b>No hearings listed for these filters</b><span>Try another date or clear court/judge filters.</span></div>'});
  };
}

async function certifiedCopies(){
  pageTitle('Certified copies');
  view.innerHTML=loadingHTML('Loading certified-copy requests...');
  const [d,casesData]=await Promise.all([api('/api/certified-copies'),api('/api/cases')]);
  const rows=d.requests||[];
  view.innerHTML=`<div class="actions"><div><h2>Certified copy requests</h2><p class="field-help">Request official certified copies of orders or judgments and track court approval.</p></div><button type="button" class="btn primary" id="newCertCopy">+ Request certified copy</button></div>
  <section class="panel">${rows.length?`<div class="table-wrap"><table class="data-table"><thead><tr><th>Case</th><th>Requester</th><th>Status</th><th>Notes</th><th>Document</th><th>Actions</th></tr></thead><tbody>${rows.map(r=>`<tr><td data-label="Case"><button type="button" class="link" data-nav="#/cases/${r.case_id}">${esc(r.case_number)}</button><br><small>${esc(r.created_at)}</small></td><td data-label="Requester">${esc(r.requester)}</td><td data-label="Status">${tag(r.status)}</td><td data-label="Notes">${esc(r.notes||'—')}</td><td data-label="Document">${r.document_id&&r.document_name?`<button type="button" class="link" data-dl-cert="${r.document_id}" data-doc-name="${esc(r.document_name)}">⇩ ${esc(r.document_name)}</button>`:'—'}</td><td data-label="Actions">${me.role==='ADMIN'&&r.status==='Pending'?`<button type="button" class="btn primary sm" data-review-cert="${r.id}" data-case-id="${r.case_id}">Review</button>`:esc(r.updated_at||'—')}</td></tr>`).join('')}</tbody></table></div>`:`<div class="empty-state"><b>No certified-copy requests yet</b><span>Participants can request a certified copy of an order or judgment from here or any case header.</span><button type="button" class="btn primary sm" id="emptyCertBtn">+ Request certified copy</button></div>`}</section>`;
  const openReq=()=>certifiedCopyModal(casesData.cases);
  $('#newCertCopy').onclick=openReq;
  if($('#emptyCertBtn'))$('#emptyCertBtn').onclick=openReq;
  view.querySelectorAll('[data-dl-cert]').forEach(b=>b.onclick=()=>download(b.dataset.dlCert,b.dataset.docName));
  view.querySelectorAll('[data-review-cert]').forEach(b=>b.onclick=()=>reviewCertifiedCopyModal(b.dataset.reviewCert,b.dataset.caseId));
}

function certifiedCopyModal(casesList,preselectId=''){
  if(!casesList?.length)return toast('No accessible cases available.',true);
  modal(`<h2>Request certified copy</h2><p>Court administration will attach the certified record upon approval.</p><form id="certCopyForm" class="form-grid"><label class="full">Case<select name="case_id" required>${casesList.map(c=>`<option value="${c.id}" ${String(c.id)===String(preselectId)?'selected':''}>${esc(c.case_number)} · ${esc(c.title)}</option>`).join('')}</select></label><label class="full">Notes / document requested<textarea name="notes" rows="3" placeholder="e.g. Certified copy of final judgment or order dated..."></textarea></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button type="button" class="btn secondary" data-close-modal>Cancel</button><button type="submit" class="btn primary">Submit request</button></div></form>`);
  $('#certCopyForm').onsubmit=async e=>{
    e.preventDefault();
    await withFormBusy(e.target,async()=>{
      const v=Object.fromEntries(new FormData(e.target));
      const r=await api(`/api/cases/${v.case_id}/certified-copies`,{method:'POST',body:JSON.stringify({notes:v.notes})});
      toast(r.message);close();
      if(currentView.page==='certified-copies')certifiedCopies();
    });
  };
}

async function reviewCertifiedCopyModal(rid,cid){
  modal(`<h2>Review certified-copy request</h2><p class="field-help">Loading active documents for this case...</p>`);
  try{
    const detailData=await api(`/api/cases/${cid}`);
    const activeDocs=detailData.documents||[];
    modal(`<h2>Review certified-copy request #${esc(rid)}</h2><p>${esc(detailData.case.case_number)} · Select an active case document to approve, or reject the request.</p><form id="reviewCertForm" class="form-grid"><label class="full">Attach active case document (required to approve)<select name="document_id"><option value="">— Select document —</option>${activeDocs.map(doc=>`<option value="${doc.id}">${esc(doc.filename)} (${esc(doc.doc_type)})</option>`).join('')}</select></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button type="button" class="btn secondary" data-close-modal>Cancel</button><button type="button" class="btn danger-outline" id="rejectCertBtn">Reject</button><button type="submit" class="btn primary">Approve &amp; attach</button></div></form>`);
    $('#reviewCertForm').onsubmit=async e=>{
      e.preventDefault();
      await withFormBusy(e.target,async()=>{
        const docId=new FormData(e.target).get('document_id');
        if(!docId)throw Error('Select an active document to approve this request.');
        const r=await api(`/api/certified-copies/${rid}`,{method:'PATCH',body:JSON.stringify({status:'Approved',document_id:Number(docId)})});
        toast(r.message);close();certifiedCopies();
      });
    };
    $('#rejectCertBtn').onclick=async()=>{
      await withFormBusy($('#reviewCertForm'),async()=>{
        const r=await api(`/api/certified-copies/${rid}`,{method:'PATCH',body:JSON.stringify({status:'Rejected'})});
        toast(r.message);close();certifiedCopies();
      });
    };
  }catch(err){toast(err.message,true);close()}
}

function userTable(list){
  return `<div class="table-wrap"><table class="data-table"><thead><tr><th>Account</th><th>Contact</th><th>Role</th><th>Status</th><th>Action</th></tr></thead><tbody>${list.map(x=>`<tr><td data-label="Account"><b>${esc(x.name)}</b><br><small>Joined ${esc(x.created_at)}</small></td><td data-label="Contact">${esc(x.email)}<br><small>${esc(x.phone||'—')}</small></td><td data-label="Role">${tag(x.role)}</td><td data-label="Status">${tag(x.status)}</td><td data-label="Action">${x.id===me.id?'<small class="field-help">Current admin</small>':`<button type="button" class="link status-toggle" data-user="${x.id}" data-active="${x.status==='Active'?0:1}">${x.status==='Active'?'Deactivate':'Activate'}</button>`}</td></tr>`).join('')}</tbody></table></div>`;
}
async function users(role=''){
  const label=role?role[0]+role.slice(1).toLowerCase():'User';
  pageTitle(role?`Manage ${label.toLowerCase()}s`:'User management');
  view.innerHTML=loadingHTML('Loading accounts...');
  const d=await api('/api/users');
  const list=role?d.users.filter(x=>x.role===role):d.users;
  view.innerHTML=`<div class="actions"><div><h2>${role?`${label} management`:'Users and court accounts'}</h2><p class="eyebrow">${list.length} platform record${list.length===1?'':'s'}</p></div><button type="button" class="btn primary" id="newUser">+ Add ${label.toLowerCase()}</button></div><section class="panel">${list.length?userTable(list):'<p class="empty">No user accounts found.</p>'}</section>`;
  $('#newUser').onclick=()=>userModal(role);
  view.querySelectorAll('.status-toggle').forEach(b=>b.onclick=async()=>{
    b.disabled=true;
    try{const r=await api('/api/users/'+b.dataset.user+'/status',{method:'PATCH',body:JSON.stringify({active:b.dataset.active==='1'})});toast(r.message);users(role)}
    catch(e){b.disabled=false;toast(e.message,true)}
  });
}

async function platform(){
  pageTitle('Platform management');
  view.innerHTML=loadingHTML('Loading courts and courtrooms...');
  const d=await api('/api/courts');
  view.innerHTML=`<div class="platform-hero"><div><p class="eyebrow">SYSTEM CONFIGURATION</p><h2>Platform workspace</h2><p>Manage court locations, courtrooms and the operational structure used by every case.</p></div><div class="platform-stats"><span><b>${d.courts.length}</b> Courts</span><span><b>${d.courtrooms.length}</b> Courtrooms</span></div></div><div class="grid two"><section class="panel"><div class="panel-heading"><h3>Courts</h3>${me.role==='ADMIN'?'<button type="button" class="btn primary sm" id="addCourt">+ Add court</button>':''}</div>${table(d.courts,['name','number','location','court_type','status'],['Court','Number','Location','Type','Status'])}</section><section class="panel"><div class="panel-heading"><h3>Courtrooms</h3>${me.role==='ADMIN'?'<button type="button" class="btn primary sm" id="addCourtroom">+ Add courtroom</button>':''}</div>${table(d.courtrooms,['number','court_id','capacity','status'],['Courtroom','Court ID','Capacity','Status'])}</section></div>`;
  if($('#addCourt'))$('#addCourt').onclick=()=>courtModal();
  if($('#addCourtroom'))$('#addCourtroom').onclick=()=>courtroomModal(d.courts);
}
function courtModal(){
  modal(`<h2>Add court</h2><form id="courtForm" class="form-grid"><label>Court name<input name="name" required></label><label>Reference number<input name="number"></label><label class="full">Location<input name="location" required></label><label>Court type<select name="court_type"><option>District Court</option><option>Family Court</option><option>High Court</option><option>Other</option></select></label><label>Contact<input name="contact"></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button type="button" class="btn secondary" data-close-modal>Cancel</button><button type="submit" class="btn primary">Save court</button></div></form>`);
  $('#courtForm').onsubmit=async e=>{e.preventDefault();await withFormBusy(e.target,async()=>{const d=await api('/api/courts',{method:'POST',body:JSON.stringify(Object.fromEntries(new FormData(e.target)))});toast(d.message);close();platform()})};
}
function courtroomModal(courtsList){
  if(!courtsList.length)return toast('Add a court before creating a courtroom.',true);
  modal(`<h2>Add courtroom</h2><form id="courtroomForm" class="form-grid"><label class="full">Court<select name="court_id">${courtsList.map(c=>`<option value="${c.id}">${esc(c.name)}</option>`).join('')}</select></label><label>Room name or number<input name="number" required></label><label>Capacity<input name="capacity" type="number" min="0" value="40"></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button type="button" class="btn secondary" data-close-modal>Cancel</button><button type="submit" class="btn primary">Save courtroom</button></div></form>`);
  $('#courtroomForm').onsubmit=async e=>{e.preventDefault();await withFormBusy(e.target,async()=>{const v=Object.fromEntries(new FormData(e.target));v.capacity=Number(v.capacity);const d=await api('/api/courtrooms',{method:'POST',body:JSON.stringify(v)});toast(d.message);close();platform()})};
}

async function reports(){
  pageTitle('Reports & analytics');
  view.innerHTML=loadingHTML('Loading analytics...');
  const d=await api('/api/reports');
  view.innerHTML=`<div class="actions"><h2>Court performance reports</h2><button type="button" class="btn primary" id="export">⇩ Export CSV</button></div><div class="grid two"><section class="panel"><h3>Cases by status</h3>${table(d.by_status,['label','value'],['Status','Cases'])}</section><section class="panel"><h3>Cases by category</h3>${table(d.by_category,['label','value'],['Category','Cases'])}</section></div><section class="panel" style="margin-top:16px"><h3>Judge-wise distribution</h3>${table(d.by_judge,['label','value'],['Judge','Assigned cases'])}</section>`;
  $('#export').onclick=async()=>{try{const b=await api('/api/reports/export'),u=URL.createObjectURL(b),a=document.createElement('a');a.href=u;a.download='courtflow-case-report.csv';a.click();URL.revokeObjectURL(u)}catch(e){toast(e.message,true)}};
}

function notificationPrefsModal(currentPrefs={}){
  modal(`<h2>Notification preferences</h2><p>Choose which real-time alerts and reminders are delivered to your account.</p><form id="prefsModalForm"><div class="prefs-grid">${NOTIF_KINDS.map(k=>`<label class="prefs-item"><input type="checkbox" name="${esc(k)}" ${currentPrefs[k]===false?'':'checked'}> ${esc(k)}</label>`).join('')}</div><div class="form-error hidden" role="alert"></div><div class="form-actions"><button type="button" class="btn secondary" data-close-modal>Cancel</button><button type="submit" class="btn primary">Save preferences</button></div></form>`);
  $('#prefsModalForm').onsubmit=async e=>{
    e.preventDefault();
    await withFormBusy(e.target,async()=>{
      const preferences={};
      e.target.querySelectorAll('input[type=checkbox]').forEach(inp=>{preferences[inp.name]=inp.checked});
      const r=await api('/api/notification-preferences',{method:'PATCH',body:JSON.stringify({preferences})});
      toast(r.message);close();
      if(currentView.page==='notifications')notifications();
    });
  };
}

async function notifications(){
  pageTitle('Notifications');
  view.innerHTML=loadingHTML('Loading notifications...');
  const [d,prefs]=await Promise.all([api('/api/notifications'),api('/api/notification-preferences')]);
  view.innerHTML=`<div class="actions"><h2>Notifications <small class="field-help">${d.unread_count||0} unread</small></h2><div class="filters"><button type="button" class="btn secondary" id="openPrefsBtn">⚙ Preferences</button><button type="button" class="btn secondary" id="markAllRead">Mark all read</button></div></div>
  <section class="panel" style="margin-bottom:16px"><h3>Notification preferences</h3><form id="notificationPrefs"><div class="prefs-grid">${NOTIF_KINDS.map(k=>`<label class="prefs-item"><input type="checkbox" name="${esc(k)}" ${prefs.preferences[k]===false?'':'checked'}> ${esc(k)}</label>`).join('')}</div><div class="form-actions" style="margin-top:8px"><button type="submit" class="btn secondary">Save preferences</button></div></form></section>
  <section class="panel">${d.notifications.length?d.notifications.map(x=>`<div class="notification ${x.is_read?'':'unread'}" data-notice="${x.id}" tabindex="0" role="button"><b>${esc(x.title)} ${tag(x.kind)}</b><small>${esc(x.body)} · ${esc(x.created_at)}</small></div>`).join(''):'<p class="empty">You have no notifications.</p>'}</section>`;
  $('#openPrefsBtn').onclick=()=>notificationPrefsModal(prefs.preferences);
  $('#markAllRead').onclick=async()=>{await api('/api/notifications/read-all',{method:'POST'});loadNotices();notifications()};
  $('#notificationPrefs').onsubmit=async e=>{
    e.preventDefault();
    await withFormBusy(e.target,async()=>{
      const preferences={};
      e.target.querySelectorAll('input[type=checkbox]').forEach(inp=>{preferences[inp.name]=inp.checked});
      const r=await api('/api/notification-preferences',{method:'PATCH',body:JSON.stringify({preferences})});
      toast(r.message);
    },null);
  };
  view.querySelectorAll('[data-notice]').forEach(x=>{
    const mark=async()=>{await api('/api/notifications/'+x.dataset.notice+'/read',{method:'PATCH'});x.classList.remove('unread');loadNotices()};
    x.onclick=mark;
    x.onkeydown=e=>{if(e.key==='Enter'||e.key===' ')mark()};
  });
}

async function audit(){
  pageTitle('Audit logs');
  view.innerHTML=loadingHTML('Loading audit trail...');
  const d=await api('/api/audit-logs');
  view.innerHTML=`<section class="panel">${table(d.logs,['created_at','user_name','action','module','record_id','ip_address'],['Time','User','Action','Module','Record ID','IP address'])}</section>`;
}

function modal(html){$('#modalContent').innerHTML=html;$('#modal').classList.remove('hidden')}
function close(){$('#modal').classList.add('hidden')}

async function caseModal(){
  const d=await api('/api/courts');
  modal(`<h2>Register a new case</h2><p>Creates a case record, assignment, audit event and timeline entry.</p><form id="caseForm" class="form-grid"><label>Case title<input name="title" required></label><label>Case category<select name="category"><option>Criminal</option><option>Civil</option><option>Family</option><option>Commercial</option><option>Other</option></select></label><label>Plaintiff / petitioner<input name="plaintiff" required></label><label>Defendant / respondent<input name="defendant" required></label><label>Court<select name="court_id">${d.courts.map(x=>`<option value="${x.id}">${esc(x.name)}</option>`).join('')}</select></label><label>Courtroom<select name="courtroom_id"><option value="">— Assign later —</option>${d.courtrooms.map(x=>`<option value="${x.id}">${esc(x.number)}</option>`).join('')}</select></label><label>Judge<select name="judge_id">${d.judges.map(x=>`<option value="${x.id}">${esc(x.name)}</option>`).join('')}</select></label><label>Priority<select name="priority"><option>Normal</option><option>High</option></select></label><label>Assign lawyer<select name="lawyer_id"><option value="">— Assign later —</option>${d.lawyers.map(x=>`<option value="${x.id}">${esc(x.name)}</option>`).join('')}</select></label><label>Assign client<select name="client_id"><option value="">— Assign later —</option>${d.clients.map(x=>`<option value="${x.id}">${esc(x.name)}</option>`).join('')}</select></label><label>Next hearing date<input name="next_hearing" type="date"></label>${partyBuilderHTML()}<label class="full">Description<textarea name="description" rows="3"></textarea></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button class="btn secondary" type="button" data-close-modal>Cancel</button><button class="btn primary" type="submit">Register case</button></div></form>`);
  wirePartyBuilder();
  $('#caseForm').onsubmit=async e=>{
    e.preventDefault();
    await withFormBusy(e.target,async()=>{
      const v=Object.fromEntries(new FormData(e.target));
      delete v.party_name;delete v.party_role;delete v.party_rep;
      v.parties=readPartiesFromForm(e.target);
      const r=await api('/api/cases',{method:'POST',body:JSON.stringify(v)});
      toast(r.message+' '+r.case_number);close();cases();
    });
  };
}

async function assignModal(c){
  const d=await api('/api/courts');
  modal(`<h2>Assign lawyer / client</h2><p>${esc(c.case_number)} · Grants case access; the person is notified immediately.</p><form id="assignForm" class="form-grid"><label>Lawyer<select name="lawyer_id"><option value="">— No change —</option>${d.lawyers.map(x=>`<option value="${x.id}">${esc(x.name)}</option>`).join('')}</select></label><label>Client<select name="client_id"><option value="">— No change —</option>${d.clients.map(x=>`<option value="${x.id}">${esc(x.name)}</option>`).join('')}</select></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button class="btn secondary" type="button" data-close-modal>Cancel</button><button class="btn primary" type="submit">Assign</button></div></form>`);
  $('#assignForm').onsubmit=async e=>{e.preventDefault();await withFormBusy(e.target,async()=>{const v=Object.fromEntries(new FormData(e.target));const r=await api(`/api/cases/${c.id}/assign`,{method:'POST',body:JSON.stringify(v)});toast(r.message);close();detail(c.id)})};
}

function hearingModal(c){
  modal(`<h2>Schedule hearing</h2><p>${esc(c.case_number)} · ${esc(c.title)}</p><form id="hearingForm" class="form-grid"><label>Hearing date<input name="hearing_date" type="date" required></label><label>Time<input name="hearing_time" type="time" value="10:30" required></label><label>Hearing type<select name="hearing_type"><option>Regular Hearing</option><option>Evidence</option><option>Arguments</option><option>Final Hearing</option></select></label><label>Purpose<input name="purpose" value="Case review"></label><label class="full">Notes<textarea name="notes" rows="3"></textarea></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button class="btn secondary" type="button" data-close-modal>Cancel</button><button class="btn primary" type="submit">Schedule &amp; notify</button></div></form>`);
  $('#hearingForm').onsubmit=async e=>{e.preventDefault();await withFormBusy(e.target,async()=>{const v=Object.fromEntries(new FormData(e.target));v.case_id=c.id;const r=await api('/api/hearings',{method:'POST',body:JSON.stringify(v)});toast(r.message);close();detail(c.id,'Hearings & Proceedings')})};
}

function uploadModal(c,requestId){
  const client=me.role==='CLIENT',lawyerTypes=['Petition','Evidence','Affidavit','Application','Court Order','Judgment','Notice','Hearing Documents','Other'],types=client?['Client Submission','Evidence','Affidavit','Other']:lawyerTypes;
  modal(`<h2>${requestId?'Upload requested document':(client?'Submit a document':'Upload case document')}</h2><p>${esc(c.case_number)} · ${requestId?'This will fulfil the document request sent to you.':(client?'Your submission is securely added to the court record.':'Secure, access-controlled storage.')}</p><form id="uploadForm" class="form-grid"><label class="full">File<div class="file-row"><input id="fileInput" name="file" type="file" accept=".pdf,.doc,.docx,.jpg,.jpeg,.png" required><button type="button" class="btn secondary" id="scanBtn">📷 Scan with camera</button></div><input id="cameraInput" type="file" accept="image/*" capture="environment" class="hidden"><small class="field-help">PDF, DOC, DOCX, JPG or PNG · maximum 10 MB</small></label><label>Document type<select name="doc_type">${types.map(x=>`<option>${x}</option>`).join('')}</select></label>${client?'<div class="submission-note">Your document is visible to you and authorized court staff. It is not public.</div>':`<label>Client visibility<select name="client_visible"><option value="0">Court/lawyer only</option><option value="1">Visible to client</option></select></label>`}<label class="full">Description<textarea name="description" rows="2" placeholder="Briefly describe this document"></textarea></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button type="button" class="btn secondary" data-close-modal>Cancel</button><button type="submit" class="btn primary">${requestId?'Upload &amp; fulfil request':(client?'Submit document':'Upload securely')}</button></div></form>`);
  $('#scanBtn').onclick=()=>$('#cameraInput').click();
  $('#cameraInput').onchange=()=>{const file=$('#cameraInput').files[0];if(!file)return;const dt=new DataTransfer();dt.items.add(new File([file],`scan-${Date.now()}.jpg`,{type:file.type||'image/jpeg'}));$('#fileInput').files=dt.files;toast('Photo captured — ready to upload.')};
  $('#uploadForm').onsubmit=async e=>{
    e.preventDefault();
    await withFormBusy(e.target,async()=>{
      const f=new FormData(e.target),file=f.get('file');
      if(!file||!file.name)throw Error('Choose a file or scan a document with your camera.');
      if(file.size>10*1024*1024)throw Error('File is too large. Maximum permitted size is 10 MB.');
      f.append('case_id',c.id);if(requestId)f.append('request_id',requestId);
      const r=await api('/api/documents',{method:'POST',body:f});
      toast(r.message);close();detail(c.id,'Documents & Requests');
    });
  };
}

function docRequests(list){
  if(!list?.length)return '';
  return `<section class="panel doc-requests"><h3>Document requests</h3>${list.map(r=>`<div class="item"><i>${r.status==='Fulfilled'?'✓':'!'}</i><div style="flex:1"><b>${esc(r.title)}</b><small>${esc(r.description||'')}${r.due_date?' · Due '+esc(r.due_date):''} · Requested by ${esc(r.requested_by_name)} · ${esc(r.created_at)}</small></div>${(me.role==='CLIENT'&&r.status==='Pending')?`<button type="button" class="btn primary sm" data-fulfil="${r.id}">Upload</button>`:tag(r.status==='Pending'?'Requested':r.status)}</div>`).join('')}</section>`;
}
function clientSummaries(list){
  if(!list?.length)return '';
  return `<section class="panel" style="margin-top:16px"><h3>Case updates for the client</h3>${list.map(s=>`<div class="item"><i>✎</i><div><b>${esc(s.lawyer_name)}</b><small>${esc(s.created_at)}</small><p>${esc(s.content)}</p></div></div>`).join('')}</section>`;
}
async function aiExplain(cid){
  $('#aiPanel').innerHTML='<p class="empty">Preparing a plain-language case explanation…</p>';
  try{
    const d=await api(`/api/cases/${cid}/ai-summary`);
    $('#aiPanel').innerHTML=`<div class="ai-result"><h4>What this case means</h4><p>${esc(d.status_explanation)}</p><h4>What happened so far</h4><ul>${d.what_happened.map(s=>`<li>${esc(s)}</li>`).join('')}</ul><h4>What happens next</h4><ul>${d.next_steps.map(s=>`<li>${esc(s)}</li>`).join('')}</ul><h4>Required actions</h4><ul>${d.required_actions.map(s=>`<li>${esc(s)}</li>`).join('')}</ul><h4>Important dates</h4><ul>${d.important_dates.map(x=>`<li>${esc(x.label)}: ${esc(x.date)}</li>`).join('')}</ul>${d.local_ai_supplement?`<h4>Optional local model explanation</h4><p>${esc(d.local_ai_supplement)}</p>`:''}<small class="ai-disclaimer">⚠ ${esc(d.disclaimer)}</small></div>`;
  }catch(x){$('#aiPanel').innerHTML=`<p class="empty">${esc(x.message)}</p>`}
}

function summaryModal(c){
  modal(`<h2>Add client-visible summary</h2><p>Shown to your client in plain language; not a private note.</p><form id="summaryForm"><label>Summary<textarea name="content" rows="6" required placeholder="e.g. We filed our response on time; the next hearing is procedural, no action needed from you."></textarea></label><div class="form-error hidden" role="alert"></div><div class="form-actions"><button type="button" class="btn secondary" data-close-modal>Cancel</button><button type="submit" class="btn primary">Publish to client</button></div></form>`);
  $('#summaryForm').onsubmit=async e=>{e.preventDefault();await withFormBusy(e.target,async()=>{const r=await api('/api/case-summaries',{method:'POST',body:JSON.stringify({case_id:c.id,content:new FormData(e.target).get('content')})});toast(r.message);close();detail(c.id)})};
}
function docRequestModal(c){
  modal(`<h2>Request document from client</h2><p>${esc(c.case_number)} · Client is notified immediately.</p><form id="docReqForm" class="form-grid"><label>Document type<select name="title"><option>Petition</option><option>Evidence</option><option>Affidavit</option><option>Identity proof</option><option>Address proof</option><option>Other</option></select></label><label>Due date<input name="due_date" type="date"></label><label class="full">Notes<textarea name="description" rows="2" placeholder="Why this document is needed"></textarea></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button type="button" class="btn secondary" data-close-modal>Cancel</button><button type="submit" class="btn primary">Send request</button></div></form>`);
  $('#docReqForm').onsubmit=async e=>{e.preventDefault();await withFormBusy(e.target,async()=>{const v=Object.fromEntries(new FormData(e.target));v.case_id=c.id;const r=await api('/api/document-requests',{method:'POST',body:JSON.stringify(v)});toast(r.message);close();detail(c.id,'Documents & Requests')})};
}
function closeCaseModal(c){
  modal(`<h2>Close case</h2><p>${esc(c.case_number)} · Closure cancels pending hearings and notifies all parties.</p><form id="closeForm" class="form-grid"><label class="full">New status<select name="status"><option>Disposed</option><option>Withdrawn</option><option>Settled</option><option>Closed</option></select></label><label class="full">Reason for closure<textarea name="remarks" rows="2" required></textarea></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button class="btn secondary" type="button" data-close-modal>Cancel</button><button class="btn primary" type="submit">Confirm &amp; close case</button></div></form>`);
  $('#closeForm').onsubmit=async e=>{e.preventDefault();await withFormBusy(e.target,async()=>{const v=Object.fromEntries(new FormData(e.target));const r=await api(`/api/cases/${c.id}/close`,{method:'POST',body:JSON.stringify(v)});toast(r.message);close();detail(c.id)})};
}
function userModal(fixedRole=''){
  const label=fixedRole?fixedRole[0]+fixedRole.slice(1).toLowerCase():'court';
  const options=['JUDGE','LAWYER','CLIENT'].map(x=>`<option value="${x}" ${x===fixedRole?'selected':''}>${x[0]+x.slice(1).toLowerCase()}</option>`).join('');
  modal(`<h2>Add ${label} account</h2><p>Use a unique password of at least 12 characters with letters and numbers.</p><form id="userForm" class="form-grid"><label>Name<input name="name" required></label><label>Email<input type="email" name="email" required></label><label>Role<select name="role" ${fixedRole?'disabled':''}>${options}</select>${fixedRole?`<input type="hidden" name="role" value="${fixedRole}">`:''}</label><label>Phone<input name="phone"></label><label class="full">Temporary password<input type="password" name="password" minlength="12" required autocomplete="new-password"></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button type="button" class="btn secondary" data-close-modal>Cancel</button><button type="submit" class="btn primary">Create account</button></div></form>`);
  $('#userForm').onsubmit=async e=>{e.preventDefault();await withFormBusy(e.target,async()=>{const r=await api('/api/users',{method:'POST',body:JSON.stringify(Object.fromEntries(new FormData(e.target)))});toast(r.message);close();users(fixedRole)})};
}
function judicialModal(c,path,label){
  modal(`<h2>${label}</h2><p>${esc(c.case_number)} · Publishing is recorded in the audit trail.${label==='Judgment'?' Publishing disposes the case.':''}</p><form id="judicialForm"><label>Title<input name="title" value="${label==='Order'?'Court Order':'Final Judgment'}" required></label><label>Content<textarea name="content" rows="7" required></textarea></label><div class="form-error hidden" role="alert"></div><div class="form-actions"><button type="button" class="btn secondary" data-close-modal>Cancel</button><button class="btn secondary" type="submit" id="saveJudicialDraft">Save draft</button><button class="btn primary" type="submit">Publish ${label.toLowerCase()}</button></div></form>`);
  $('#judicialForm').onsubmit=async e=>{
    e.preventDefault();
    const isDraft=e.submitter?.id==='saveJudicialDraft';
    await withFormBusy(e.target,async()=>{
      const v=Object.fromEntries(new FormData(e.target));
      v.case_id=c.id;v.publish=!isDraft;
      const r=await api('/api/'+path,{method:'POST',body:JSON.stringify(v)});
      toast(r.message);close();detail(c.id,'Orders & Judgment');
    });
  };
}
function proceedingsModal(c,hearingsList){
  modal(`<h2>Record proceedings</h2><p>${esc(c.case_number)} · Recorded proceedings are visible only to the court.</p><form id="proceedingsForm" class="form-grid"><label class="full">Hearing<select name="hearing_id">${hearingsList.map(h=>`<option value="${h.id}">${esc(h.hearing_date)} · ${esc(h.hearing_type)} (${esc(h.status)})</option>`).join('')}</select></label><label class="full">Proceedings<textarea name="proceedings" rows="3" required></textarea></label><label class="full">Arguments<textarea name="arguments" rows="2"></textarea></label><label class="full">Evidence<textarea name="evidence" rows="2"></textarea></label><label>Decision / action<input name="decision_action"></label><label>Next hearing date (optional)<input name="next_hearing" type="date"></label><label class="full">Judge's notes<textarea name="judge_notes" rows="2"></textarea></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button class="btn secondary" type="button" data-close-modal>Cancel</button><button class="btn primary" type="submit">Save proceedings</button></div></form>`);
  $('#proceedingsForm').onsubmit=async e=>{e.preventDefault();await withFormBusy(e.target,async()=>{const v=Object.fromEntries(new FormData(e.target));const hid=v.hearing_id;delete v.hearing_id;const r=await api(`/api/hearings/${hid}/proceedings`,{method:'POST',body:JSON.stringify(v)});toast(r.message);close();detail(c.id,'Hearings & Proceedings')})};
}
function noteModal(c){
  modal(`<h2>Private lawyer note</h2><p>This note is never shown to clients, judges, other lawyers, or public users.</p><form id="noteForm"><label>Note<textarea name="content" rows="7" required></textarea></label><div class="form-error hidden" role="alert"></div><div class="form-actions"><button type="button" class="btn secondary" data-close-modal>Cancel</button><button type="submit" class="btn primary">Save private note</button></div></form>`);
  $('#noteForm').onsubmit=async e=>{e.preventDefault();await withFormBusy(e.target,async()=>{const r=await api('/api/notes',{method:'POST',body:JSON.stringify({case_id:c.id,content:new FormData(e.target).get('content')})});toast(r.message);close();detail(c.id)})};
}

// Single global delegated handlers (no duplicate listeners across re-renders)
document.addEventListener('click',e=>{
  if(e.target.closest('[data-close-modal]')){close();return}
  const navBtn=e.target.closest('[data-nav]');
  if(navBtn){navigate(navBtn.dataset.nav);return}
  const sideBtn=e.target.closest('#nav button[data-route]');
  if(sideBtn){navigate(sideBtn.dataset.route);return}
  const caseRow=e.target.closest('#view tr[data-case]');
  if(caseRow&&!e.target.closest('button,a,#clientCaseList')){navigate(`#/cases/${caseRow.dataset.case}`)}
});
document.addEventListener('keydown',e=>{
  if(e.key==='Escape'&&!$('#modal').classList.contains('hidden'))close();
  if((e.key==='Enter'||e.key===' ')&&e.target.matches('tr[data-case]')){e.preventDefault();navigate(`#/cases/${e.target.dataset.case}`)}
});
window.addEventListener('hashchange',handleRoute);

$('#closeModal').onclick=close;
$('#modal').onclick=e=>{if(e.target===$('#modal'))close()};
if($('#mobileNavBtn'))$('#mobileNavBtn').onclick=()=>{
  const open=$('#sidebar').classList.toggle('open');
  $('#mobileNavBtn').setAttribute('aria-expanded',String(open));
};
const showAuth=()=>{$('#publicSite').classList.add('hidden');$('#auth').classList.remove('hidden')};
['getStarted','accessCourtFlow','accessCourtFlowBottom'].forEach(id=>{if($('#'+id))$('#'+id).onclick=showAuth});
$('#backToLanding').onclick=()=>{$('#auth').classList.add('hidden');$('#publicSite').classList.remove('hidden')};
$('#notificationBtn').onclick=()=>navigate('#/notifications');

let otpTimer=null,pendingLogin=null;
function otpStatus(el,d){
  if(otpTimer)clearInterval(otpTimer);
  let remaining=d.expires_in||300;
  const tick=()=>{
    if(!el)return;
    const mm=String(Math.floor(remaining/60)).padStart(2,'0'),ss=String(remaining%60).padStart(2,'0');
    el.textContent=(d.demo_code?`Mobile Demo Mode — Demo OTP: ${d.demo_code}. `:'A verification code was sent to your email. ')+`Expires in ${mm}:${ss}.`;
    if(remaining<=0){clearInterval(otpTimer);el.textContent='This code has expired. Request a new code.';return}
    remaining--;
  };
  tick();otpTimer=setInterval(tick,1000);
}
$('#loginForm').onsubmit=async e=>{
  e.preventDefault();
  await withFormBusy(e.target,async()=>{
    pendingLogin={email:$('#email').value,password:$('#password').value,role:$('#role').value,delivery:$('#otpDelivery').value};
    const d=await api('/api/auth/request-otp',{method:'POST',body:JSON.stringify(pendingLogin)});
    otpStatus($('#otpStatus'),d);
    $('#loginForm').classList.add('hidden');$('#otpForm').classList.remove('hidden');$('#otpStep').classList.add('active');
    $('#authTitle').textContent='Verify your identity';$('#authCopy').textContent='Complete the one-time verification to enter your workspace.';$('#otpCode').focus();
  },'#loginError');
};
$('#resendOtp').onclick=async()=>{
  if(!pendingLogin)return;
  try{const d=await api('/api/auth/request-otp',{method:'POST',body:JSON.stringify(pendingLogin)});otpStatus($('#otpStatus'),d);$('#otpCode').value=''}catch(x){toast(x.message,true)}
};
$('#otpForm').onsubmit=async e=>{
  e.preventDefault();
  if(!pendingLogin)return toast('Return to login and request a new code.',true);
  await withFormBusy(e.target,async()=>{
    const d=await api('/api/auth/verify-otp',{method:'POST',body:JSON.stringify({email:pendingLogin.email,code:$('#otpCode').value})});
    if(otpTimer)clearInterval(otpTimer);
    const nextUser={...d.user,token:d.token,refresh_token:d.refresh_token};
    me=nextUser;
    const saved=JSON.stringify(me);
    if($('#rememberMe').checked){localStorage.setItem('courtflow_user',saved);sessionStorage.removeItem('courtflow_user')}
    else{sessionStorage.setItem('courtflow_user',saved);localStorage.removeItem('courtflow_user')}
    await setup();
  },'#otpError');
};
$('#backLogin').onclick=()=>{
  if(otpTimer)clearInterval(otpTimer);pendingLogin=null;
  $('#otpForm').classList.add('hidden');$('#loginForm').classList.remove('hidden');$('#otpStep').classList.remove('active');
  $('#authTitle').textContent='Welcome back';$('#authCopy').textContent='Sign in to receive a verification code.';
};
$('#logout').onclick=async()=>{
  try{await api('/api/auth/logout',{method:'POST'})}catch{}
  stopStream();localStorage.removeItem('courtflow_user');sessionStorage.removeItem('courtflow_user');me=null;location.hash='';location.reload();
};
$('#forgot').onclick=()=>{
  modal(`<h2>Reset your password</h2><p>If your account exists, a reset code will be sent.</p><form id="forgotForm"><label>Email address<input name="email" type="email" required value="${esc($('#email').value)}"></label><label>Delivery<select name="delivery"><option value="email">Email</option>${DEMO_OTP_ENABLED?'<option value="mobile">Mobile OTP — Demo Mode</option>':''}</select></label><div class="form-error hidden" role="alert"></div><div class="form-actions"><button type="button" class="btn secondary" data-close-modal>Cancel</button><button type="submit" class="btn primary">Send reset code</button></div></form>`);
  $('#forgotForm').onsubmit=async e=>{
    e.preventDefault();
    const values=Object.fromEntries(new FormData(e.target)),email=values.email;
    await withFormBusy(e.target,async()=>{
      const d=await api('/api/auth/forgot-password',{method:'POST',body:JSON.stringify(values)});
      $('#modalContent').innerHTML=`<h2>Choose a new password</h2><p>${esc(d.message)}</p><form id="resetForm"><input name="email" type="hidden" value="${esc(email)}"><label>Six-digit code<input name="code" inputmode="numeric" maxlength="6" required autocomplete="one-time-code"></label><small id="resetOtpStatus" class="field-help" role="status" aria-live="polite"></small><label>New password<input name="password" type="password" minlength="12" required autocomplete="new-password"></label><label>Confirm password<input name="confirm" type="password" minlength="12" required autocomplete="new-password"></label><div class="form-error hidden" role="alert"></div><div class="form-actions"><button class="btn secondary" type="button" id="resendReset">Resend code</button><button type="submit" class="btn primary">Reset password</button></div></form>`;
      otpStatus($('#resetOtpStatus'),d);
      $('#resendReset').onclick=async()=>{try{const next=await api('/api/auth/forgot-password',{method:'POST',body:JSON.stringify(values)});otpStatus($('#resetOtpStatus'),next);$('#resetForm [name=code]').value=''}catch(err){toast(err.message,true)}};
      $('#resetForm').onsubmit=async x=>{
        x.preventDefault();
        await withFormBusy(x.target,async()=>{
          const v=Object.fromEntries(new FormData(x.target));
          if(v.password!==v.confirm)throw Error('Passwords do not match.');
          delete v.confirm;
          const out=await api('/api/auth/reset-password',{method:'POST',body:JSON.stringify(v)});
          toast(out.message);close();$('#email').value=email;
        });
      };
    });
  };
};
function openPublicSearch(){
  modal(`<h2>Public Case Search</h2><p>Search published case details. Private notes and protected documents are never included.</p><form id="publicForm"><label>Case number, title or party name<input name="q" placeholder="e.g. CIV/2026/0001" required></label><div class="form-actions"><button type="submit" class="btn primary wide">Search public records</button></div></form><div id="publicResults"></div>`);
}
['publicSearch','publicSearchTop','publicSearchHero','publicSearchBottom'].forEach(id=>{if($('#'+id))$('#'+id).onclick=()=>{location.hash='#/public';openPublicSearch()}});
$('#registerClient').onclick=()=>{
  modal(`<h2>Create a client account</h2><p>Client registration gives you access only to cases assigned to your account.</p><form id="registerForm" class="form-grid"><label>Name<input name="name" required autocomplete="name"></label><label>Email<input name="email" type="email" required autocomplete="email"></label><label>Phone<input name="phone" type="tel" autocomplete="tel"></label><label>Password<input id="regPassword" name="password" type="password" minlength="12" required autocomplete="new-password"></label><label class="full">Confirm password<input id="regConfirm" type="password" minlength="12" required autocomplete="new-password"></label><div class="form-error hidden full" role="alert"></div><div class="form-actions full"><button type="button" class="btn secondary" data-close-modal>Cancel</button><button type="submit" class="btn primary">Create client account</button></div></form>`);
  $('#registerForm').onsubmit=async e=>{
    e.preventDefault();
    await withFormBusy(e.target,async()=>{
      if($('#regPassword').value!==$('#regConfirm').value)throw Error('Passwords do not match.');
      const v=Object.fromEntries(new FormData(e.target));
      const r=await api('/api/auth/register',{method:'POST',body:JSON.stringify(v)});
      toast(r.message);close();$('#email').value=v.email;$('#role').value='CLIENT';
    });
  };
};
document.addEventListener('submit',async e=>{
  if(e.target.id!=='publicForm')return;
  e.preventDefault();
  try{
    const d=await api('/api/public/cases?q='+encodeURIComponent(new FormData(e.target).get('q')));
    $('#publicResults').innerHTML=`<div style="margin-top:18px">${table(d.cases,['case_number','title','court','filing_date','status','next_hearing'],['Case number','Title','Court','Filed','Status','Next hearing'],{emptyHtml:'<p class="empty">No matching public records found.</p>'})}</div>`;
  }catch(x){toast(x.message,true)}
});
setup();
