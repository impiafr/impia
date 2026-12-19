(function(){
  var MAX=20, MAXB=4*1024*1024, state={files:[],act:'auto',vl:'non',year:'2026',docs:[]};
  var $=function(id){return document.getElementById(id)};
  var drop=$('drop'),input=$('file'),list=$('files'),go=$('go'),msg=$('msg'),count=$('count'),recap=$('recap'),frame=$('frame');

  function say(text,kind){msg.textContent=text||'';msg.className='msg'+(text?' '+kind:'');}
  function fmt(b){return b>1048576?(b/1048576).toFixed(1)+' Mo':Math.round(b/1024)+' Ko'}
  function render(){
    list.innerHTML='';
    state.files.forEach(function(f,i){
      var li=document.createElement('li');
      li.innerHTML='<span class="n"></span><small></small><span class="st"></span><button type="button" aria-label="Retirer">×</button>';
      li.querySelector('.n').textContent=f.file.name; li.querySelector('small').textContent=fmt(f.file.size);
      var st=li.querySelector('.st'); st.textContent=f.status==='ok'?'lu':f.status==='err'?(f.error||'erreur'):f.status==='run'?'lecture…':'en attente'; st.className='st '+(f.status||'');
      li.querySelector('button').addEventListener('click',function(){state.files.splice(i,1);render();});
      list.appendChild(li);
    });
    go.disabled=!state.files.length; count.textContent=state.files.length?state.files.length+' fichier'+(state.files.length>1?'s':''):'';
  }
  function add(files){
    var refused=[],capped=0;
    Array.prototype.forEach.call(files,function(file){
      var ext=(file.name.split('.').pop()||'').toLowerCase();
      if(ext!=='pdf'&&ext!=='csv'&&ext!=='xlsx'){refused.push('« '+file.name+' » : PDF, CSV ou Excel (.xlsx) seulement');return;}
      if(file.size>MAXB){refused.push('« '+file.name+' » : plus de 4 Mo');return;}
      if(state.files.some(function(f){return f.file.name===file.name&&f.file.size===file.size}))return;
      if(state.files.length>=MAX){capped++;return;}
      state.files.push({file:file,status:''});
    });
    var parts=refused.slice(0,3);
    if(refused.length>3)parts.push('et '+(refused.length-3)+' autre'+(refused.length>4?'s':''));
    if(capped)parts.push(capped+' fichier'+(capped>1?'s':'')+' non ajouté'+(capped>1?'s':'')+' : 20 maximum par analyse');
    say(parts.length?'Non ajoutés : '+parts.join(' · ')+'.':'',parts.length?'err':'');
    render();
  }
  input.addEventListener('change',function(){add(input.files);input.value='';});
  ['dragenter','dragover'].forEach(function(ev){drop.addEventListener(ev,function(e){e.preventDefault();drop.classList.add('over')})});
  ['dragleave','drop'].forEach(function(ev){drop.addEventListener(ev,function(e){e.preventDefault();drop.classList.remove('over')})});
  drop.addEventListener('drop',function(e){add(e.dataTransfer.files)});

  function tag(){var y=+state.year;$('tag').textContent='Revenus '+y+' · déclaration '+(y+1)+' · en développement';}
  function seg(id,key){var s=$(id);s.querySelectorAll('button').forEach(function(b){b.addEventListener('click',function(){
    s.querySelectorAll('button').forEach(function(x){x.setAttribute('aria-pressed',x===b)});state[key]=b.dataset.v;if(key==='year')tag();})});}
  seg('act','act');seg('vl','vl');seg('year','year');

  var run=0, ctl=null;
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
      return {ok:r.ok,status:r.status,json:j,error:r.ok?'':reason(r,j)};
    }catch(e){
      if(c.signal.aborted&&!timedOut)return {aborted:true};
      return {ok:false,status:0,json:null,error:timedOut?'délai dépassé, réessayez':'réseau'};
    }finally{clearTimeout(t);if(ctl===c)ctl=null;}
  }
  async function extractOne(f){
    f.status='run';render();
    var res=await call('/api/extract',{method:'POST',headers:{'Content-Type':f.file.type||'application/octet-stream','X-Impia-Filename':encodeURIComponent(f.file.name)},body:f.file},120000);
    if(res.aborted)return null;
    if(!res.ok){f.status='err';f.error=res.error;render();return null;}
    f.status='ok';render();return res.json.document;
  }
  go.addEventListener('click',async function(){
    var my=++run;
    go.disabled=true;say('Lecture des documents…','info');recap.style.display='none';state.docs=[];
    for(var i=0;i<state.files.length;i++){var d=await extractOne(state.files[i]);if(my!==run)return;if(d)state.docs.push(d);}
    var failed=state.files.filter(function(f){return f.status==='err'}).length;
    if(!state.docs.length){say('Aucun document n’a pu être lu.','err');go.disabled=false;return;}
    say('Calcul des cases…','info');
    var res=await call('/api/compute',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({documents:state.docs,activity:state.act==='auto'?null:state.act,vl:state.vl==='oui'?true:state.vl==='non'?false:null,year:+state.year})},60000);
    if(my!==run)return;
    if(!res.ok){say('Calcul impossible : '+res.error+'.','err');go.disabled=false;return;}
    frame.srcdoc=res.json.html;recap.style.display='block';
    var result=res.json.result||{},boxes=Object.keys(result.boxes||{}),used=(result.documents||[]).filter(function(d){return d.used}).length;
    if(!boxes.length&&!used)say('Aucun document reconnu comme facture, relevé ou récapitulatif URSSAF : le récapitulatif dit comment chaque fichier a été lu.','err');
    else if(!boxes.length)say('Aucun encaissement de '+state.year+' retenu dans ces documents : vérifiez l’année choisie et celle des pièces. Le récapitulatif liste ce qui a été écarté.','err');
    else say(failed?failed+' document'+(failed>1?'s':'')+' non lu'+(failed>1?'s':'')+' : le récapitulatif est calculé sans.':'','info');
    recap.scrollIntoView({behavior:'smooth',block:'start'});
    go.disabled=false;
  });
  $('demo').addEventListener('click',async function(){   // a synthetic dossier, computed without any model call; never touches the user's files or answers
    if(ctl){say('Une analyse est en cours : attendez la fin ou cliquez « Tout effacer ».','info');return;}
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
    say('Exemple : dossier fictif de '+d.json.documents.length+' documents, activité libérale (BNC) sans versement libératoire. Vos réponses ci-dessus restent les vôtres ; déposez vos fichiers et cliquez sur « Analyser » pour le remplacer.','info');
    recap.scrollIntoView({behavior:'smooth',block:'start'});done();
  });
  function pick(id,v){$(id).querySelectorAll('button').forEach(function(b){b.setAttribute('aria-pressed',b.dataset.v===v)});}
  $('print').addEventListener('click',function(){frame.contentWindow.focus();frame.contentWindow.print();});
  $('clear').addEventListener('click',function(){
    run++;if(ctl)ctl.abort();   // an analysis in flight is cancelled, its late answers are ignored
    state.files=[];state.docs=[];state.act='auto';state.vl='non';state.year='2026';pick('act','auto');pick('vl','non');pick('year','2026');tag();
    input.value='';frame.srcdoc='';recap.style.display='none';say('');render();
  });
  render();
})();
