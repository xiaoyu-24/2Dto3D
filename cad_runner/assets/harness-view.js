function createHarnessView(spec, meshes, group, camera, controls, canvas, selectView){
  const vec=values=>new T.Vector3(...values);
  const start=vec(spec.start), gapEnd=vec(spec.gapEnd), shift=vec(spec.shift);
  const isBroken=spec.breakStyle==='broken';
  const axis=(spec.axis?vec(spec.axis):gapEnd.clone().sub(start)).normalize(), up=vec(data.up).normalize();
  const side=new T.Vector3().crossVectors(axis,up);
  if(side.lengthSq()<1e-6)side.crossVectors(axis,Math.abs(axis.x)<.8?vec([1,0,0]):vec([0,1,0]));
  side.normalize();
  const drawingUp=side.clone().cross(axis).normalize();
  const shortDirection=side.clone().addScaledVector(axis,-.43).addScaledVector(drawingUp,.18).normalize();
  const changed=Object.entries(spec.cableMeshes).map(([id,encoded])=>{
    const mesh=meshes.get(id);
    const shortGeo=displayGeometry(encoded);
    const edges=mesh.userData&&mesh.userData.edges?mesh.userData.edges:null;
    return {
      mesh,
      full:mesh.geometry,
      short:shortGeo,
      edges,
      fullEdges:edges?edges.geometry:null,
      shortEdges:edges?new T.EdgesGeometry(shortGeo,28):null,
    };
  });
  const moved=spec.movedParts.map(id=>meshes.get(id));
  function place(compact){
    for(const entry of changed){
      entry.mesh.geometry=compact?entry.short:entry.full;
      if(entry.edges)entry.edges.geometry=compact?entry.shortEdges:entry.fullEdges;
    }
    for(const mesh of moved){if(compact)mesh.position.copy(shift);else mesh.position.set(0,0,0)}
    group.updateMatrixWorld(true);
  }
  const fullBox=new T.Box3().setFromObject(group);
  place(true);
  const shortBox=new T.Box3().setFromObject(group);
  const select=$('view');
  const omitBtn=$('omit');
  if(omitBtn)omitBtn.hidden=false;
  const option=(id,title)=>new Option(title,id);
  const free=option('free','自由视角');free.disabled=true;
  select.replaceChildren(option('global','全局视角'),...spec.views.map(v=>option(v.id,v.label)),free);
  const main=canvas.parentElement;
  const length=document.createElement('div');length.className='harness-length';
  const title=document.createElement('strong'),status=document.createElement('small');
  title.textContent=`${spec.lengthLabel} ${spec.length.toLocaleString('zh-CN')}${spec.tolerance?' '+spec.tolerance:''} mm`;
  length.append(title,status);main.append(length);
  const ns='http://www.w3.org/2000/svg',wave=document.createElementNS(ns,'svg');
  wave.classList.add('break-mark');wave.setAttribute('viewBox','0 0 32 40');
  wave.setAttribute('preserveAspectRatio','none');wave.setAttribute('aria-hidden','true');
  const path=document.createElementNS(ns,'path');path.setAttribute('d','M10 1 C23 17 -3 23 10 39 M22 1 C35 17 9 23 22 39');
  wave.append(path);main.append(wave);
  const badges=spec.views.filter(v=>v.badge).map(v=>{
    const button=document.createElement('button');button.type='button';button.className='end-link';
    button.textContent=v.label;button.onclick=()=>selectView(v.id);main.append(button);
    const point=vec(v.target);
    if(point.clone().sub(start).dot(axis)>0)point.add(shift);
    return {button,point};
  });
  let omitted=true,inDetail=false,frameWidth=1,frameHeight=1;
  const isOmitted=()=>omitted&&!inDetail;
  function syncOmitButton(){
    if(!omitBtn)return;
    const active=isOmitted();
    omitBtn.classList.toggle('active',active);
    omitBtn.setAttribute('aria-pressed',String(active));
  }
  function resize(w,h){
    if(!w||!h)return;
    const aspect=w/h,half=Math.max(frameHeight,frameWidth/aspect)/2;
    camera.left=-half*aspect;camera.right=half*aspect;camera.top=half;camera.bottom=-half;
    camera.updateProjectionMatrix();
  }
  function setView(id){
    let detail=spec.views.find(v=>v.id===id)||null;
    if(id==='overview'){omitted=true;detail=null}
    else if(id==='whole'){omitted=false;detail=null}
    else if(id==='global'){detail=null}
    inDetail=!!detail;
    const compact=isOmitted();
    place(compact);
    const box=compact?shortBox:fullBox;
    const target=detail?vec(detail.target):box.getCenter(new T.Vector3());
    const direction=detail?vec(detail.direction).normalize():compact?shortDirection:side;
    const size=box.getSize(new T.Vector3());
    const distance=detail?detail.span*3:Math.max(size.length()*2,1);
    camera.up.copy(detail?up:drawingUp);
    if(Math.abs(camera.up.dot(direction))>.998){
      camera.up.copy(Math.abs(direction.y)<.8?vec([0,1,0]):vec([1,0,0]));
    }
    controls.target.copy(target);camera.position.copy(target).addScaledVector(direction,distance);
    camera.near=Math.max(.01,distance/1000);
    camera.far=distance+(detail?4*detail.span:2*size.length());
    camera.zoom=1;camera.lookAt(target);
    if(detail){frameWidth=frameHeight=detail.span}
    else{
      const right=vec([1,0,0]).applyQuaternion(camera.quaternion);
      const vertical=vec([0,1,0]).applyQuaternion(camera.quaternion);
      const extent=v=>Math.abs(v.x)*size.x+Math.abs(v.y)*size.y+Math.abs(v.z)*size.z;
      frameWidth=extent(right)*(compact?1.24:1.10);
      frameHeight=Math.max(extent(vertical)*1.32,spec.diameter*3);
    }
    resize(canvas.clientWidth,canvas.clientHeight);controls.update();
    select.value=detail?detail.id:'global';
    length.hidden=inDetail;
    status.textContent=compact?(isBroken?'中段省略':'中段连续省略'):`STEP 实测 ${spec.measuredLength.toLocaleString('zh-CN',{maximumFractionDigits:4})} mm`;
    syncOmitButton();
  }
  function setOmitted(next){
    setView(next?'overview':'whole');
  }
  function screen(point){
    const p=point.clone().project(camera);
    return {x:(p.x+1)*canvas.clientWidth/2,y:(1-p.y)*canvas.clientHeight/2,z:p.z};
  }
  function annotate(){
    const compact=isOmitted(),a=screen(start),b=screen(gapEnd);
    const dx=b.x-a.x,dy=b.y-a.y,separation=Math.hypot(dx,dy);
    const cableVisible=changed.some(entry=>entry.mesh.visible);
    wave.style.display=isBroken&&compact&&cableVisible&&separation>5&&Math.abs(a.z)<=1?'':'none';
    if(wave.style.display!=='none'){
      const w=separation*.86,h=Math.max(12,spec.diameter*canvas.clientHeight*camera.zoom/(camera.top-camera.bottom)*1.35);
      Object.assign(wave.style,{width:`${w}px`,height:`${h}px`,left:`${(a.x+b.x)/2}px`,top:`${(a.y+b.y)/2}px`,
        transform:`translate(-50%,-50%) rotate(${Math.atan2(dy,dx)}rad)`});
    }
    for(const {button,point} of badges){
      const p=screen(point),w=canvas.clientWidth,h=canvas.clientHeight;
      const y=p.y+Math.min(76,Math.max(24,spec.diameter*h*camera.zoom/(camera.top-camera.bottom)*1.3));
      button.hidden=!compact||Math.abs(p.z)>1||p.x<0||p.x>w||y<0||y>h-32;
      if(!button.hidden){
        const inset=button.offsetWidth/2+4;
        button.style.left=`${Math.max(inset,Math.min(w-inset,p.x))}px`;button.style.top=`${y}px`;
      }
    }
  }
  return {setView,setOmitted,isOmitted,resize,annotate,currentBox:()=>isOmitted()?shortBox:fullBox};
}
