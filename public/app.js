(function(){
  var MAX=20, MAXB=4*1024*1024, state={files:[],act:'auto',vl:'non',year:'2026',docs:[]};
  var $=function(id){return document.getElementById(id)};
  var drop=$('drop'),input=$('file'),list=$('files'),go=$('go'),msg=$('msg'),count=$('count'),recap=$('recap'),frame=$('frame');
  var run=0, ctl=null, running=false;

  function say(text,kind){msg.textContent=text||'';msg.className='msg'+(text?' '+kind:'');}
  function fmt(b){return b>1048576?(b/1048576).toFixed(1)+' Mo':Math.round(b/1024)+' Ko'}
  function eur(x){return Math.abs(+x||0).toLocaleString('fr-FR',{minimumFractionDigits:2,maximumFractionDigits:2})+' €'}
  function plural(n,w){return n+' '+w+(n>1?'s':'')}
  function summary(d){   // one line under the file name: what the server read, before any calculation
    if(!d)return '';
    var inv=d.invoice,b=d.bank,u=d.urssaf;
    if(inv&&(d.doc_type==='invoice'||d.doc_type==='credit_note'))return (d.doc_type==='credit_note'||inv.is_credit_note?'Avoir':'Facture')+' n° '+(inv.number||'?')+' · '+(inv.date||'date non lue')+' · '+eur(inv.total_ht)+' HT';
    if(b&&d.doc_type==='bank_statement')return 'Relevé bancaire · '+plural((b.lines||[]).length,'mouvement');
    if(u)return 'Récapitulatif URSSAF '+(u.year||'')+' · '+plural((u.quarters||[]).length,'période');
    if(d.doc_type==='expense')return 'Achat ou dépense : hors chiffre d’affaires';
    return 'Non reconnu : ni facture, ni relevé, ni récapitulatif URSSAF';
  }
  function recognised(d){return !!(d&&((d.invoice&&(d.doc_type==='invoice'||d.doc_type==='credit_note'))||(d.bank&&d.doc_type==='bank_statement')||d.urssaf))}
  function doubtful(d){return !!d&&typeof d.confidence==='number'&&d.confidence<.6}   // same threshold as the récapitulatif (schema.DOUBTFUL)
  function render(){
    list.innerHTML='';
    state.files.forEach(function(f){
      var li=document.createElement('li');
      li.innerHTML='<span class="n"></span><small></small><span class="st"></span><button type="button" aria-label="Retirer">×</button><span class="d"></span><span class="v"></span><span class="w"></span>';
      li.querySelector('.n').textContent=f.file.name; li.querySelector('small').textContent=fmt(f.file.size);
      var st=li.querySelector('.st'),warn=f.status==='ok'&&(!recognised(f.doc)||doubtful(f.doc));
      st.textContent=f.status==='ok'?(recognised(f.doc)?(warn?'lu · à vérifier':'lu'):'non reconnu'):f.status==='err'?(f.error||'erreur'):f.status==='run'?'lecture…':'en attente';
      st.className='st '+(f.status==='ok'&&warn?'warn':(f.status||''));
      li.querySelector('.d').textContent=f.status==='ok'?summary(f.doc):'';
      li.querySelector('.v').textContent=f.status==='ok'&&f.doc?(f.doc.verified||[]).join(' '):'';
      var w=li.querySelector('.w');w.textContent=f.status==='ok'?(f.warnings||[]).join(' '):'';w.className=warn?'w':'w note';
      var rm=li.querySelector('button');rm.disabled=running;
      rm.addEventListener('click',function(){var k=state.files.indexOf(f);if(k>-1&&!running){state.files.splice(k,1);render();}});
      list.appendChild(li);
    });
    if(!running)go.disabled=!state.files.length;
    count.textContent=state.files.length?plural(state.files.length,'fichier'):'';
  }
  function add(files){
    var refused=[],capped=0,dupes=0;
    Array.prototype.forEach.call(files,function(file){
      var ext=(file.name.split('.').pop()||'').toLowerCase();
      if(ext!=='pdf'&&ext!=='csv'&&ext!=='xlsx'){refused.push('« '+file.name+' » : PDF, CSV ou Excel (.xlsx) seulement');return;}
      if(file.size>MAXB){refused.push('« '+file.name+' » : plus de 4 Mo');return;}
      if(state.files.some(function(f){return f.file.name===file.name&&f.file.size===file.size})){dupes++;return;}
      if(state.files.length>=MAX){capped++;return;}
      state.files.push({file:file,status:'',doc:null,warnings:[]});
    });
    var parts=refused.slice(0,3);
    if(refused.length>3)parts.push('et '+(refused.length-3)+' autre'+(refused.length>4?'s':''));
    if(capped)parts.push(plural(capped,'fichier')+' non ajouté'+(capped>1?'s':'')+' : 20 maximum par analyse');
    if(dupes)parts.push(plural(dupes,'fichier')+' déjà dans la liste');
    say(parts.length?'Non ajoutés : '+parts.join(' · ')+'.':'',parts.length?'err':'');
    render();
  }
  input.addEventListener('change',function(){add(input.files);input.value='';});
  drop.addEventListener('keydown',function(e){if(e.key==='Enter'||e.key===' '){e.preventDefault();input.click();}});
  ['dragenter','dragover'].forEach(function(ev){drop.addEventListener(ev,function(e){e.preventDefault();drop.classList.add('over')})});
  ['dragleave','drop'].forEach(function(ev){drop.addEventListener(ev,function(e){e.preventDefault();drop.classList.remove('over')})});
  drop.addEventListener('drop',function(e){add(e.dataTransfer.files)});

  function tag(){var y=+state.year;$('tag').textContent='Revenus '+y+' · déclaration '+(y+1)+' · en développement';}
  function seg(id,key){var s=$(id);s.querySelectorAll('button').forEach(function(b){b.addEventListener('click',function(){
    s.querySelectorAll('button').forEach(function(x){x.setAttribute('aria-pressed',x===b)});state[key]=b.dataset.v;if(key==='year')tag();})});}
  seg('act','act');seg('vl','vl');seg('year','year');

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
      return {ok:r.ok,status:r.status,json:j,reason:j&&j.reason||'',error:r.ok?'':reason(r,j)};
    }catch(e){
      if(c.signal.aborted&&!timedOut)return {aborted:true};
      return {ok:false,status:0,json:null,reason:timedOut?'timeout':'network',error:timedOut?'délai dépassé, réessayez':'pas de connexion au serveur'};
    }finally{clearTimeout(t);if(ctl===c)ctl=null;}
  }
  function pause(ms,my,text){   // a visible countdown; cancelled by « Arrêter » or « Tout effacer »
    return new Promise(function(done){
      var left=Math.ceil(ms/1000);say(text+' Reprise dans '+left+' s.','info');
      var t=setInterval(function(){left--;if(my!==run||left<=0){clearInterval(t);done();return;}say(text+' Reprise dans '+left+' s.','info');},1000);
    });
  }
  async function extractOne(f,my,label){
    f.status='run';render();
    var res=await call('/api/extract',{method:'POST',headers:{'Content-Type':f.file.type||'application/octet-stream','X-Impia-Filename':encodeURIComponent(f.file.name)},body:f.file},120000);
    if(res.aborted||my!==run){f.status='';render();return {stopped:true};}
    if(res.status===429){   // the server's own limit: wait once, then retry this same file
      await pause(60000,my,label+' : trop de requêtes.');
      if(my!==run){f.status='';render();return {stopped:true};}
      res=await call('/api/extract',{method:'POST',headers:{'Content-Type':f.file.type||'application/octet-stream','X-Impia-Filename':encodeURIComponent(f.file.name)},body:f.file},120000);
      if(res.aborted||my!==run){f.status='';render();return {stopped:true};}
    }
    if(!res.ok){f.status='err';f.error=res.error;f.doc=null;f.warnings=[];render();return {failed:true,reason:res.reason};}
    f.status='ok';f.error='';f.doc=res.json.document;f.warnings=res.json.warnings||[];render();return {ok:true};
  }
  function setRunning(on){running=on;go.textContent=on?'Arrêter':'Analyser';go.disabled=on?false:!state.files.length;render();}
  function stopRun(text){run++;if(ctl)ctl.abort();setRunning(false);say(text,'info');}
  go.addEventListener('click',async function(){
    if(running){var read=state.files.filter(function(f){return f.status==='ok'}).length;stopRun('Analyse arrêtée. '+plural(read,'document')+' déjà lu'+(read>1?'s':'')+', conservé'+(read>1?'s':'')+' : cliquez sur « Analyser » pour reprendre.');return;}
    var my=++run;setRunning(true);recap.style.display='none';
    var todo=state.files.filter(function(f){return f.status!=='ok'}),n=todo.length,outages=0;   // files already read are not sent again
    for(var k=0;k<n;k++){
      var f=todo[k];if(state.files.indexOf(f)<0)continue;
      say('Lecture du document '+(k+1)+' sur '+n+' : '+f.file.name,'info');
      var r=await extractOne(f,my,'Document '+(k+1)+' sur '+n);
      if(r.stopped)return;
      outages=r.failed&&(r.reason==='model'||r.reason==='timeout')?outages+1:0;
      if(outages>=2){   // the reader is down, not this file: stop instead of failing every remaining file
        var left=n-k-1;
        stopRun('Le modèle de lecture ne répond pas. '+plural(state.files.filter(function(x){return x.status==='ok'}).length,'document')+' lu'+(left?', '+plural(left,'fichier')+' en attente':'')+' : réessayez dans quelques minutes, ce qui est lu est conservé.');return;
      }
    }
    state.docs=state.files.filter(function(f){return f.status==='ok'&&f.doc}).map(function(f){return f.doc});
    var failed=state.files.filter(function(f){return f.status==='err'}).length;
    if(!state.docs.length){setRunning(false);say('Aucun document n’a pu être lu.','err');return;}
    say('Calcul des cases…','info');
    var res=await call('/api/compute',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({documents:state.docs,activity:state.act==='auto'?null:state.act,vl:state.vl==='oui'?true:state.vl==='non'?false:null,year:+state.year,
        unread:state.files.filter(function(f){return f.status==='err'}).map(function(f){return f.file.name})})},60000);
    if(res.aborted||my!==run)return;
    setRunning(false);
    if(!res.ok){say('Calcul impossible : '+res.error+'.','err');return;}
    frame.srcdoc=res.json.html;recap.style.display='block';
    var result=res.json.result||{},boxes=Object.keys(result.boxes||{}),used=(result.documents||[]).filter(function(d){return d.used}).length;
    if(!boxes.length&&!used)say('Aucun document reconnu comme facture, relevé ou récapitulatif URSSAF : le récapitulatif dit comment chaque fichier a été lu.','err');
    else if(!boxes.length)say('Aucun encaissement de '+state.year+' retenu dans ces documents : vérifiez l’année choisie et celle des pièces. Le récapitulatif liste ce qui a été écarté.','err');
    else say(failed?plural(failed,'document')+' non lu'+(failed>1?'s':'')+' : le récapitulatif est calculé sans.':'','info');
    recap.scrollIntoView({behavior:'smooth',block:'start'});
  });
  $('demo').addEventListener('click',async function(){   // a synthetic dossier, computed without any model call; never touches the user's files or answers
    if(running){say('Une analyse est en cours : attendez la fin ou cliquez « Arrêter ».','info');return;}
    var my=run,done=function(){go.disabled=!state.files.length};
    go.disabled=true;say('Calcul de l’exemple…','info');recap.style.display='none';
    var d=await call('/demo/dossier.json',{method:'GET'},15000);
    if(my!==run)return;
    if(!d.ok||!d.json||!d.json.documents){say('Exemple indisponible : '+(d.error||'fichier manquant')+'.','err');done();return;}
    var res=await call('/api/compute',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({documents:d.json.documents,activity:d.json.activity,vl:d.json.vl,year:d.json.year})},60000);
    if(my!==run)return;
    if(!res.ok){say('Calcul impossible : '+res.error+'.','err');done();return;}
    frame.srcdoc=res.json.html;recap.style.display='block';
    say('Exemple : dossier fictif de '+d.json.documents.length+' documents, activité libérale (BNC) sans versement libératoire, activité lue dans les documents. Vos réponses ci-dessus restent les vôtres ; déposez vos fichiers et cliquez sur « Analyser » pour le remplacer.','info');
    recap.scrollIntoView({behavior:'smooth',block:'start'});done();
  });
  function pick(id,v){$(id).querySelectorAll('button').forEach(function(b){b.setAttribute('aria-pressed',b.dataset.v===v)});}
  frame.addEventListener('load',function(){   // the récapitulatif becomes part of the page: one scroll, no box inside a box
    try{var h=frame.contentDocument&&frame.contentDocument.documentElement.scrollHeight;if(h)frame.style.height=(h+24)+'px';}catch(e){}
  });
  $('print').addEventListener('click',function(){frame.contentWindow.focus();frame.contentWindow.print();});
  $('clear').addEventListener('click',function(){
    run++;if(ctl)ctl.abort();setRunning(false);   // an analysis in flight is cancelled, its late answers are ignored
    state.files=[];state.docs=[];state.act='auto';state.vl='non';state.year='2026';pick('act','auto');pick('vl','non');pick('year','2026');tag();
    input.value='';frame.srcdoc='';frame.style.height='';recap.style.display='none';say('');render();
  });
  call('/api/health',{method:'GET'},8000).then(function(h){   // a server without a reader model: say what still works before the first file
    if(h.ok&&h.json&&h.json.model_ready===false&&!state.files.length)say('Le modèle de lecture n’est pas activé sur ce serveur. Les relevés bancaires et les documents dont les montants se recoupent sont lus sans lui ; les autres seront marqués « non lu ».','info');
  });
})();
