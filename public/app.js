(function(){
  var MAX=40, MAXB=4*1024*1024, state={files:[],docs:[]};
  var $=function(id){return document.getElementById(id)};
  var drop=$('drop'),input=$('file'),list=$('files'),go=$('go'),msg=$('msg'),note=$('note'),count=$('count'),recap=$('recap'),frame=$('frame');
  var run=0, ctl=null, running=false, began=0, edits=0, hint='', example=false, opening={};

  // an invitation arrives after the # of the link: browsers never send that part to a server. Kept for this tab only.
  var invite=(location.hash.match(/^#invitation=([\w-]{6,64})$/)||[])[1]||sessionStorage.getItem('invite')||'',version='';
  if(location.hash){sessionStorage.setItem('invite',invite);history.replaceState(null,'',location.pathname);}
  function say(text,kind){msg.textContent=text||'';msg.className='msg'+(text?' '+kind:'');}
  function fmt(b){return b>1048576?(b/1048576).toFixed(1)+' Mo':Math.round(b/1024)+' Ko'}
  function eur(x){return Math.abs(+x||0).toLocaleString('fr-FR',{minimumFractionDigits:2,maximumFractionDigits:2})+' €'}
  function plural(n,w){return n+' '+w+(n>1?'s':'')}
  function frDate(d){return /^\d{4}-\d\d-\d\d/.test(d)?d.slice(8,10)+'/'+d.slice(5,7)+'/'+d.slice(0,4):d}
  function calm(){return matchMedia('(prefers-reduced-motion:reduce)').matches?'auto':'smooth'}
  function summary(d){   // one line under the file name: what the server read, before any calculation
    if(!d)return '';
    var inv=d.invoice,b=d.bank,u=d.urssaf;
    if(inv&&(d.doc_type==='invoice'||d.doc_type==='credit_note'))return (d.doc_type==='credit_note'||inv.is_credit_note?'Avoir':'Facture')+' n° '+(inv.number||'?')+' · '+(frDate(inv.date)||'date non lue')+' · '+eur(inv.total_ht)+' HT';
    if(b&&d.doc_type==='bank_statement')return 'Relevé bancaire · '+plural((b.lines||[]).length,'mouvement');
    if(b&&d.doc_type==='receipts_ledger')return 'Livre des recettes · '+plural((b.lines||[]).length,'ligne');
    if(u)return 'Document URSSAF '+(u.year||'')+' · '+plural((u.quarters||[]).length,'période');
    if(d.doc_type==='expense')return 'Achat ou dépense : hors chiffre d’affaires';
    return 'Non reconnu : ni facture, ni relevé, ni document URSSAF';
  }
  function recognised(d){return !!(d&&((d.invoice&&(d.doc_type==='invoice'||d.doc_type==='credit_note'))||(d.bank&&(d.doc_type==='bank_statement'||d.doc_type==='receipts_ledger'))||d.urssaf))}
  function doubtful(d){return !!d&&typeof d.confidence==='number'&&d.confidence<.6}   // same threshold as the récapitulatif (schema.DOUBTFUL)
  function el(tag,cls,text){var e=document.createElement(tag);e.className=cls;e.textContent=text;return e;}
  // the récapitulatif is the only HTML ever injected: escaped by the server, shown in a frame that cannot run a script
  var recapHtml=window.trustedTypes?trustedTypes.createPolicy('recap',{createHTML:function(s){return s}}):{createHTML:function(s){return s}};
  function showRecap(html,demo){example=!!demo;frame.srcdoc=recapHtml.createHTML(html);recap.style.display=html?'block':'none';}
  var CHANGED='Vos fichiers ou vos réponses ont changé : cliquez sur « Analyser » pour recalculer.';
  function changed(){   // what is on screen no longer answers the files and the questions above it
    edits++;if(!running&&!example&&recap.style.display==='block'){showRecap('');say(CHANGED,'info');}
  }
  function sendable(){return state.files.filter(function(f){return !f.no})}
  function render(){
    var place=0,full='Au-delà de '+MAX+' fichiers : l’export CSV ou Excel de l’année remplace les relevés mensuels.';
    state.files.forEach(function(f){   // a place freed goes to the first file that was waiting for one
      if(f.no&&f.no!==full)return;
      var no=place++<MAX?'':full;if(no!==f.no){f.no=f.error=no;f.status=no?'err':'';}
    });
    list.textContent='';
    state.files.forEach(function(f){
      var read=f.status==='ok',warn=read&&(!recognised(f.doc)||doubtful(f.doc)),li=el('li','',''),rm=el('button','','×');
      var st=read?(recognised(f.doc)?(warn?'lu · à vérifier':'lu'):'non reconnu'):f.status==='err'?(f.error||'erreur'):f.status==='run'?'lecture…':'en attente';
      li.append(el('span','n',f.file.name),el('small','',fmt(f.file.size)),el('span','st '+(warn?'warn':(f.status||'')),st),rm,
        el('span','d',read?summary(f.doc):''),el('span','v',read&&f.doc?(f.doc.verified||[]).join(' '):''),el('span',warn?'w':'w note',read?(f.warnings||[]).join(' '):''));
      rm.type='button';rm.setAttribute('aria-label','Retirer '+f.file.name);rm.disabled=running;
      rm.addEventListener('click',function(){var k=state.files.indexOf(f);if(k>-1&&!running){state.files.splice(k,1);hint='';changed();render();(list.querySelectorAll('button')[k]||drop).focus({preventScroll:true});}});
      list.appendChild(li);
    });
    var n=sendable().length,out=state.files.length-n;
    if(!running)go.disabled=!n;
    count.textContent=n?plural(n,'fichier'):'';
    var text=hint+(out?(hint&&' ')+plural(out,'fichier')+' de la liste ne '+(out>1?'seront':'sera')+' pas lu'+(out>1?'s':'')+' : la raison est sous '+(out>1?'chaque':'son')+' nom.':'');
    if(text!==note.textContent){note.textContent=text;note.className='msg'+(out?' err':text?' info':'');}      // written once: a screen reader would say it again at each file read
  }
  var INSTEAD=[   // what the server cannot read, and what to drop instead
    [/^(jpe?g|png|hei[cf]|webp|gif|tiff?|bmp)$/,'Image : enregistrez-la en PDF, ou scannez le document avec votre téléphone (« Scanner des documents » dans Fichiers sur iPhone, Google Drive sur Android), puis déposez ce PDF.'],
    [/^(zip|rar|7z)$/,'Archive : ouvrez-la, puis déposez les fichiers qu’elle contient.'],
    [/^(xls[mb]?|ods|numbers|tsv)$/,'Tableur : enregistrez-le en .xlsx ou en CSV, puis déposez cette copie.'],
    [/^(docx?|odt|pages|rtf)$/,'Document texte : enregistrez-le en PDF, puis déposez cette copie.'],
    [/^/,'PDF, CSV ou Excel (.xlsx) seulement.']];
  function refusal(file,folder){
    var ext=(file.name.split('.').pop()||'').toLowerCase();
    if(folder)return 'Dossier : ouvrez-le, sélectionnez ses fichiers, puis déposez-les.';
    if(ext==='pdf'||ext==='csv'||ext==='xlsx')return file.size>MAXB?'Plus de 4 Mo : pour un relevé, déposez l’export CSV ou Excel de votre banque ; sinon, découpez le PDF.':'';
    return INSTEAD.find(function(x){return x[0].test(ext)})[1];
  }
  function add(files,folders){   // a refused file keeps its row: the user sees why, and the récapitulatif names it
    var dupes=0,before=state.files.length;
    Array.prototype.forEach.call(files,function(file){
      if(state.files.some(function(f){return f.file.name===file.name&&f.file.size===file.size&&f.file.lastModified===file.lastModified})){dupes++;return;}
      var no=refusal(file,folders&&folders.indexOf(file.name)>-1);
      state.files.push({file:file,no:no,status:no?'err':'',error:no,reason:'page',doc:null,warnings:[]});
    });
    hint=dupes?plural(dupes,'fichier')+' déjà dans la liste.':'';
    if(state.files.length>before)changed();
    render();
  }
  input.addEventListener('change',function(){add(input.files);input.value='';});
  drop.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();input.click();}});
  ['dragenter','dragover'].forEach(function(ev){drop.addEventListener(ev,function(e){e.preventDefault();drop.classList.add('over')})});
  ['dragleave','drop'].forEach(function(ev){drop.addEventListener(ev,function(e){e.preventDefault();drop.classList.remove('over')})});
  document.addEventListener('dragover',function(e){e.preventDefault()});
  document.addEventListener('drop',function(e){   // anywhere on the page: released beside the zone, the file would open on its own instead of joining the list
    e.preventDefault();
    var folders=Array.prototype.map.call(e.dataTransfer.items,function(i){return i.webkitGetAsEntry&&i.webkitGetAsEntry()}).filter(function(x){return x&&x.isDirectory}).map(function(x){return x.name});
    if(e.dataTransfer.files.length)add(e.dataTransfer.files,folders);
    else{hint='Un lien ou une pièce jointe ne peut pas être lu d’ici : téléchargez le document, puis déposez le fichier.';render();}
  });

  function tag(){var y=+state.year;$('tag').textContent='Revenus '+y+' · déclaration '+(y+1)+' · en développement';}
  function pick(id,v){state[id]=v;$(id).querySelectorAll('button').forEach(function(b){b.setAttribute('aria-pressed',b.dataset.v===v)});tag();}
  function seg(id){
    opening[id]=state[id]=$(id).querySelector('[aria-pressed=true]').dataset.v;      // index.html says which answer is pressed at first
    $(id).querySelectorAll('button').forEach(function(b){b.addEventListener('click',function(){if(state[id]!==b.dataset.v){pick(id,b.dataset.v);changed();}})});
  }
  seg('act');seg('person');seg('year');seg('vl');

  function reason(r,j){   // one French line for any failed response, JSON or not (Vercel's own 413/504 are not JSON)
    if(j&&j.error)return j.error;
    if(r.status===413)return 'fichier trop volumineux pour le serveur';
    if(r.status===429)return 'trop de requêtes, patientez une minute';
    if(r.status>=502&&r.status<=504)return 'serveur trop lent ou indisponible, réessayez';
    return 'erreur serveur ('+r.status+')';
  }
  async function call(url,init,ms){
    var c=new AbortController(),timedOut=false,t=setTimeout(function(){timedOut=true;c.abort()},ms);ctl=c;
    try{
      var r=await fetch(url,Object.assign({signal:c.signal},init)),j=null;
      try{j=await r.json()}catch(e){}
      return {ok:r.ok&&!!j,status:r.status,json:j,reason:j&&j.reason||'',error:!r.ok?reason(r,j):j?'':'réponse incomplète du serveur, réessayez'};
    }catch(e){
      if(c.signal.aborted&&!timedOut)return {aborted:true};
      return {ok:false,status:0,json:null,reason:timedOut?'timeout':'network',error:timedOut?'délai dépassé, réessayez':'pas de connexion au serveur'};
    }finally{clearTimeout(t);if(ctl===c)ctl=null;}
  }
  function dot(sentence){return sentence.replace(/\.$/,'')+'.'}
  function pause(ms,my,text){   // a visible countdown; cancelled by « Arrêter » or « Tout effacer »
    return new Promise(function(done){
      var left=Math.ceil(ms/1000);say(text+' Reprise dans '+left+' s.','info');
      var t=setInterval(function(){left--;if(my!==run||left<=0){clearInterval(t);done();return;}say(text+' Reprise dans '+left+' s.','info');},1000);
    });
  }
  function readable(file){return file.slice(0,1).arrayBuffer().then(function(){return true},function(){return false})}
  var CLOSED='Impia est en développement : la lecture de documents est ouverte sur invitation. Écrivez à contact@impia.fr pour recevoir un lien.',entered=false;
  function health(ms){return call('/api/health',{method:'GET',headers:{'X-Impia-Invite':invite}},ms);}
  async function closed(){   // asked before the first file leaves the browser; null = the server reads for this visitor
    if(entered)return null;
    var h=await health(15000);
    if(!h.ok)return h;
    if(h.json.invite_only)return {ok:false,status:401,json:null,reason:'invite',error:CLOSED};
    entered=true;return null;
  }
  function send(f){return call('/api/extract',{method:'POST',headers:{'Content-Type':f.file.type||'application/octet-stream','X-Impia-Filename':encodeURIComponent(f.file.name),'X-Impia-Invite':invite},body:f.file},120000);}
  async function extractOne(f,my,label){
    f.status='run';render();
    var res=await closed()||await send(f);
    if(res.aborted||my!==run){f.status='';render();return {stopped:true};}
    if(res.status===429){   // the server's own limit: wait once, then retry this same file
      await pause(60000,my,label+' : trop de requêtes.');
      if(my!==run){f.status='';render();return {stopped:true};}
      res=await closed()||await send(f);
      if(res.aborted||my!==run){f.status='';render();return {stopped:true};}
    }
    if(res.reason==='network'&&!await readable(f.file))res.error='Fichier modifié ou déplacé depuis son ajout : retirez-le (×), puis déposez-le à nouveau.';
    f.reason=res.reason;
    if(!res.ok){f.status='err';f.error=res.error;f.doc=null;f.warnings=[];render();return {failed:true,reason:res.reason};}
    f.status='ok';f.error='';f.doc=res.json.document;f.warnings=res.json.warnings||[];render();return {ok:true};
  }
  function setRunning(on){running=on;go.textContent=on?'Arrêter':'Analyser';go.disabled=false;render();}
  function stopRun(text){run++;if(ctl)ctl.abort();setRunning(false);say(text,'info');}
  function waiting(my){return sendable().filter(function(f){return f.status!=='ok'&&f.run!==my})}   // read once per run; what is already read is not sent again
  function unread(){   // the names of the files left out: the server takes as many as documents
    var names=state.files.filter(function(f){return f.status==='err'}).map(function(f){return f.file.name});
    return names.length>MAX?names.slice(0,MAX-1).concat('et '+(names.length-MAX+1)+' autres fichiers'):names;
  }
  go.addEventListener('click',async function(){
    if(running){
      if(Date.now()-began<700)return;      // the second click of a double click
      var read=state.files.filter(function(f){return f.status==='ok'}).length;stopRun('Analyse arrêtée. '+plural(read,'document')+' déjà lu'+(read>1?'s':'')+', conservé'+(read>1?'s':'')+' : cliquez sur « Analyser » pour reprendre.');return;
    }
    var my=++run,k=0,outages=0,todo;began=Date.now();setRunning(true);showRecap('');
    while((todo=waiting(my)).length){      // asked again each time: a file added meanwhile is read too
      var f=todo[0],place=' '+(++k)+' sur '+(k+todo.length-1);f.run=my;
      say('Lecture du document'+place+' : '+f.file.name,'info');
      var r=await extractOne(f,my,'Document'+place);
      if(r.stopped)return;
      if(r.reason==='invite'){f.status='';stopRun(f.error);return;}     // the same answer awaits every file: say it once
      outages=r.failed&&(r.reason==='model'||r.reason==='timeout')?outages+1:0;
      if(outages>=2){   // the reader is down, not this file: stop instead of failing every remaining file
        var left=waiting(my).length;
        stopRun('Le modèle de lecture ne répond pas. '+plural(state.files.filter(function(x){return x.status==='ok'}).length,'document')+' lu'+(left?', '+plural(left,'fichier')+' en attente':'')+' : réessayez dans quelques minutes, ce qui est lu est conservé.');return;
      }
    }
    state.docs=state.files.filter(function(f){return f.status==='ok'&&f.doc}).map(function(f){return f.doc});
    var failed=state.files.filter(function(f){return f.status==='err'}).length,asked=edits;
    if(!state.docs.length){setRunning(false);say('Aucun document n’a pu être lu : la raison est sous chaque nom.','err');return;}
    say('Calcul des cases…','info');
    var res=await call('/api/compute',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({documents:state.docs,activity:state.act==='auto'?null:state.act,vl:state.vl==='oui'?true:state.vl==='non'?false:null,person:+state.person,year:+state.year,unread:unread()})},60000);
    if(res.aborted||my!==run)return;
    setRunning(false);
    if(!res.ok){say('Calcul impossible : '+dot(res.error),'err');return;}
    if(edits!==asked){say(CHANGED,'info');return;}
    showRecap(res.json.html);
    var result=res.json.result||{},boxes=Object.keys(result.boxes||{}),used=(result.documents||[]).filter(function(d){return d.used}).length;
    if(!boxes.length&&!used)say('Aucun document reconnu comme facture, relevé ou document URSSAF : le récapitulatif dit comment chaque fichier a été lu.','err');
    else if(!boxes.length)say('Aucun encaissement de '+state.year+' retenu dans ces documents : vérifiez l’année choisie et celle des pièces. Le récapitulatif liste ce qui a été écarté.','err');
    else say(failed?'Récapitulatif calculé sans '+plural(failed,'fichier')+' non lu'+(failed>1?'s':'')+' : les montants peuvent être incomplets.':'Récapitulatif prêt.',failed?'err':'info');
    msg.scrollIntoView({behavior:calm(),block:'start'});
  });
  $('demo').addEventListener('click',async function(){   // a synthetic dossier, computed without any model call; never touches the user's files or answers
    if(running){say('Une analyse est en cours : attendez la fin ou cliquez « Arrêter ».','info');return;}
    var my=run;
    go.disabled=true;say('Calcul de l’exemple…','info');showRecap('');
    var d=await call('/demo/dossier.json',{method:'GET'},15000);
    if(my!==run)return;
    if(!d.ok||!d.json||!d.json.documents){say('Exemple indisponible : '+dot(d.error||'fichier manquant'),'err');render();return;}
    var res=await call('/api/compute',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({documents:d.json.documents,activity:d.json.activity,vl:d.json.vl,year:d.json.year})},60000);
    if(my!==run)return;
    if(!res.ok){say('Calcul impossible : '+dot(res.error),'err');render();return;}
    showRecap(res.json.html,true);
    say('Exemple : dossier fictif de '+d.json.documents.length+' documents, activité libérale (BNC) sans versement libératoire, activité lue dans les documents. Vos réponses ci-dessus restent les vôtres ; déposez vos fichiers et cliquez sur « Analyser » pour le remplacer.','info');
    msg.scrollIntoView({behavior:calm(),block:'start'});render();
  });
  function fit(){var body=frame.contentDocument.body;if(body&&body.firstChild)frame.style.height=Math.ceil(body.getBoundingClientRect().height)+4+'px';}
  function unfold(){frame.contentDocument.querySelectorAll('details').forEach(function(d){d.open=true});fit();}      // folded lines would be missing on paper, or push the end out of the frame
  frame.addEventListener('load',function(){   // the récapitulatif becomes part of the page: one scroll, no box inside a box, also once a fold is open or the window narrower
    var body=frame.contentDocument.body;if(!body||!body.firstChild)return;
    if(example){var box=el('div','flag warn','');box.append(el('b','','Exemple'),el('div','','Dossier fictif : ces montants ne sont pas les vôtres.'));body.prepend(box);}
    new ResizeObserver(fit).observe(body);
  });
  function printRecap(){unfold();frame.contentWindow.focus();frame.contentWindow.print();}
  $('print').addEventListener('click',printRecap);
  addEventListener('keydown',function(e){   // same as the button: printed with the page, the frame is one block and its lines are cut between two sheets
    if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='p'&&recap.style.display==='block'){e.preventDefault();printRecap();}
  });
  addEventListener('beforeprint',unfold);
  addEventListener('beforeunload',function(e){if(running||state.files.some(function(f){return f.status==='ok'})){e.preventDefault();e.returnValue='';}});      // nothing is saved: a reload loses the reading
  $('clear').addEventListener('click',function(){
    run++;if(ctl)ctl.abort();setRunning(false);   // an analysis in flight is cancelled, its late answers are ignored
    state.files=[];state.docs=[];hint='';Object.keys(opening).forEach(function(id){pick(id,opening[id])});
    input.value='';showRecap('');frame.style.height='';say('');render();
  });
  // What helps us fix a reading and nothing about the person: no name, no label, no amount, no date. The user reads it in
  // their own mail before sending it, and nothing is sent from here.
  function report(){
    var lines=state.files.map(function(f,i){
      var d=f.doc||{},n=d.bank?(d.bank.lines||[]).length+' mouvements':d.invoice?(d.invoice.lines||[]).length+' lignes':d.urssaf?(d.urssaf.quarters||[]).length+' périodes':'';
      return (i+1)+'. '+f.file.name.split('.').pop().toLowerCase()+', '+fmt(f.file.size)+' : '+(f.status==='ok'?[d.doc_type,n,'confiance '+d.confidence,(d.verified||[]).length?'vérifié':'non vérifié',plural((d.notes||[]).length,'remarque')].filter(Boolean).join(', '):f.status==='err'?'refusé ('+(f.reason||'?')+')':'non lu');
    });
    return 'Ce qui ne va pas (décrivez, sans joindre vos documents) :\n\n\n---\nRenseignements techniques, sans nom ni montant :\nVersion '+(version||'?')+', activité '+state.act+', année '+state.year+'\n'+lines.join('\n');
  }
  $('problem').addEventListener('click',function(){this.href='mailto:contact@impia.fr?subject='+encodeURIComponent('Impia : un problème de lecture')+'&body='+encodeURIComponent(report());});
  health(8000).then(function(h){   // say what this server can do before the first file
    if(!h.ok||!h.json)return;
    version=h.json.version||'';$('version').textContent=version?'version '+version:'';
    if(state.files.length)return;
    if(h.json.invite_only)hint=CLOSED+' L’exemple fonctionne pour tout le monde.';
    else if(h.json.model_ready===false)hint='Le modèle de lecture n’est pas activé sur ce serveur. Les relevés bancaires et les documents dont les montants se recoupent sont lus sans lui ; les autres seront marqués « non lu ».';
    render();
  });
})();
