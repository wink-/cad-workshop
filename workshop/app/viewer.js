// WebGL 1.0 3D viewer with 2D CPU fallback.
const M=Math,{min,max,abs,hypot,sin,cos,floor,ceil,round,sign}=M,I=1/0,isF=Number.isFinite,isA=Array.isArray,N=Number,isB=v=>typeof v==="boolean";
const palette={base:[64,78,94],lid:[90,105,125],panel:[237,104,39],coupon:[231,116,44],part:[104,160,176],profile:[169,184,192],custom:[98,163,173],cabinet:[214,162,108],wood:[200,151,98],wall:[198,218,210],gable:[182,209,202],roof:[70,102,120],floor:[144,155,158],window:[83,178,203],door:[191,129,85],model:[97,163,181],screw:[227,125,46],washer:[120,133,148],bearing:[150,166,189],hardware:[120,133,148],clash:[245,61,36],"roof-zone":[48,92,102],"floor-zone":[94,122,130],header:[209,110,54],king:[224,128,66],jack:[235,150,89],rafter:[69,143,140],lookout:[84,158,156],joist:[189,138,92],rim:[166,112,76],keepout:[224,87,41]};
const clamp=(x,lo,hi)=>min(hi,max(lo,x)),cameras={iso:[-.56,.57],top:[0,M.PI/2],bottom:[M.PI,-M.PI/2],front:[0,0],back:[M.PI,0],left:[M.PI/2,0],right:[-M.PI/2,0]},gcd=(a,b)=>b?gcd(b,a%b):a;
const sub=(a,b)=>[a[0]-b[0],a[1]-b[1],a[2]-b[2]],cross=(u,v)=>[u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]];
function fmtIn(mm,quote=true){
const inc=mm/25.4,ai=abs(inc),s16=round(ai*16),ex=abs(ai-s16/16)<.004,neg=inc<0&&s16>0?"-":"",w=floor(s16/16),r=s16%16;
const t=ex?(neg+(r?`${w>0?w+"-":""}${r/gcd(r,16)}/${16/gcd(r,16)}`:w)):((inc<0?"-":"")+ai.toFixed(3).replace(/0+$/,"").replace(/\.$/,""));
return quote?t+'"':t;
}
function bodyEdges(s){
if(isA(s.edges)&&s.edges.length)return s.edges;
const pts=s.points||[],faces=s.faces||[];if(!pts.length||!faces.length)return[];
const map=new Map(),small=pts.length<1048576;
for(const t of faces){
if(!t||t.length<3)continue;
const[i0,i1,i2]=t,a=pts[i0],b=pts[i1],c=pts[i2];if(!a||!b||!c)continue;
const n=cross(sub(b,a),sub(c,a)),nl=hypot(...n)||1,nx=n[0]/nl,ny=n[1]/nl,nz=n[2]/nl;
for(const[p,q]of[[i0,i1],[i1,i2],[i2,i0]]){
const lo=p<q?p:q,hi=p<q?q:p,k=small?lo*1048576+hi:lo+":"+hi,e=map.get(k);
if(!e)map.set(k,{a:lo,b:hi,nx,ny,nz,n:1,c:0});else{e.n++;if(e.nx*nx+e.ny*ny+e.nz*nz<.96)e.c=1;}
}
}
const out=[];for(const e of map.values())if(e.n===1||e.c)out.push([e.a,e.b]);return out;
}
function clipPoly(poly,ax,lim){
if(ax<0||!poly.length)return[poly,null];
const out=[],cut=[];
for(let i=0;i<poly.length;i++){
const p=poly[i],q=poly[(i+1)%poly.length],pin=p[ax]<=lim,qin=q[ax]<=lim;
if(pin)out.push(p);
if(pin!==qin){
const d=q[ax]-p[ax],t=abs(d)>1e-12?(lim-p[ax])/d:0,h=[0,1,2].map(k=>p[k]+(q[k]-p[k])*t);h[ax]=lim;out.push(h);cut.push(h);
}
}
return[out,cut.length>=2?[cut[0],cut[1]]:null];
}

export function view(canvas, bodies, kind, interactive = false, opts = {}) {
const list=isA(bodies)?bodies:[],opt=opts||{},zen=!!opt.zen;
const fm=opt.fitMotion,fp=(s,p=s.points)=>s.cartExcluded?[]:fm&&s.fitPoints||p;
const clr=()=>{sel=selB=0;mPair=null;emitS();emitM();};
let gl=null;try{gl=canvas?.getContext?.("webgl",{antialias:true,alpha:true,preserveDrawingBuffer:!!opt.preserveDrawingBuffer})||null;}catch(_){}
const ctx=gl?null:canvas?.getContext?.("2d")||null;
let[a,b]=cameras.iso,camName="iso",scale=1,offset=[0,0],edges=true,showKo=true,showHw=true,mM=false;
let cA=-1,cP=50,eP=0,units=opt.units==="in"?"in":"mm",sel=0,selB=0,mPair=null,frame=null,lW=0,lH=0,idB=null,gfA=.22,pinch=null,mt=0,pan=0,trv=0;
const pointers=new Map(),home=()=>{[a,b]=cameras.iso;camName="iso";scale=1;offset=[0,0];};
const low=[I,I,I],high=[-I,-I,-I];let ptN=0;
for(const s of list)for(const p of s?.points||[]){
if(!p||p.length<3||!isF(p[0]+p[1]+p[2]))continue;
ptN++;for(let i=0;i<3;i++){low[i]=min(low[i],p[i]);high[i]=max(high[i],p[i]);}
}
const bm=ptN?[0,1,2].map(i=>[low[i],high[i]]):[[0,0],[0,0],[0,0]],c0=bm.map(([l,h])=>(l+h)/2);
let r0=0;
for(const s of list)for(const p of s?.points||[])if(p&&p.length>=3){const d=hypot(...sub(p,c0));if(isF(d)&&d>r0)r0=d;}
if(!isF(r0)||r0<1e-6)r0=1;
const hasKeepouts=list.some(s=>s?.role==="keepout"||s?.role==="prop"),hasHardware=list.some(s=>s?.role==="hardware");
const eCache=list.map(s=>s?bodyEdges(s):[]),vis=s=>!!s&&(s.cartFocus||!s.cartExcluded&&!s.cartHidden&&!((s.role==="keepout"||s.role==="prop")&&!showKo)&&!(s.role==="hardware"&&!showHw));
const resCol=s=>{
if(s.cartTint)return s.cartTint;
if(isA(s?.color)&&s.color.length>=3){const r=[0,1,2].map(i=>N(s.color[i])||0),d=r.some(v=>v>1)?255:1;return r.map(v=>clamp(v/d,0,1));}
const role=String(s?.role||"model");return(palette[role]||palette[role.split("-")[0]]||palette[kind]||[200,176,144]).map(v=>v/255);
};
const shift=m=>{
if(isA(m?.offset)&&m.offset.length>=3)return[0,1,2].map(i=>N(m.offset[i])||0);
const pts=m?.points||[];if(!pts.length)return[0,0,0];
const sum=[0,0,0];for(const p of pts)for(let j=0;j<3;j++)sum[j]+=p[j];
return c0.map((c,j)=>(sum[j]/pts.length-c)*.55);
};
const pBox=m=>{
const sp=eP/100,sh=shift(m),lo=[I,I,I],hi=[-I,-I,-I];
for(const p of m?.points||[])for(let j=0;j<3;j++){const v=p[j]+sp*sh[j];if(v<lo[j])lo[j]=v;if(v>hi[j])hi[j]=v;}
return{min:lo,max:hi,center:[0,1,2].map(j=>(lo[j]+hi[j])/2)};
};
function compMeas(iA,iB){
const mA=list[iA-1],mB=list[iB-1];if(!mA?.points?.length||!mB?.points?.length)return null;
const A=pBox(mA),B=pBox(mB),pA=[0,0,0],pB=[0,0,0],g=[0,0,0];
for(let k=0;k<3;k++){
g[k]=max(0,B.min[k]-A.max[k],A.min[k]-B.max[k]);
if(B.min[k]>A.max[k]){pA[k]=A.max[k];pB[k]=B.min[k];}
else if(A.min[k]>B.max[k]){pA[k]=A.min[k];pB[k]=B.max[k];}
else{const m=(max(A.min[k],B.min[k])+min(A.max[k],B.max[k]))/2;pA[k]=m;pB[k]=m;}
}
return{gx:g[0],gy:g[1],gz:g[2],gap:hypot(...g),c2c:hypot(...sub(B.center,A.center)),dzTop:B.max[2]-A.max[2],pA,pB};
}
const fmtM=v=>units==="in"?fmtIn(v,true):v.toFixed(1)+" mm";
const fmtD=s=>units==="in"?String(s).replace(/(-?\d+(?:\.\d+)?(?:\s*[×x]\s*-?\d+(?:\.\d+)?)*)\s*mm\b/g,(_,n)=>n.split(/\s*[×x]\s*/).map(v=>fmtIn(N(v),false)).join(" × ")+" in"):String(s);
const pInfo=idx=>{
if(!idx||!list[idx-1])return null;
const s=list[idx-1],id=s.id??s.name??String(idx),label=s.label||s.id||s.name||(s.detail?String(s.detail).split(/\s+\/\s+/)[0].trim():"#"+idx);
return{index:idx-1,id,label,role:String(s.role||"model"),detail:fmtD(s.detail?String(s.detail):label)};
};
const mPay=()=>{
if(!mPair||!sel||!selB)return null;
const A=pInfo(sel),B=pInfo(selB),m=mPair;
return{a:A,b:B,...m,units,gapText:fmtM(m.gap),c2cText:fmtM(m.c2c),dzTopText:fmtM(m.dzTop),text:`Measure: ${A.label} ↔ ${B.label}\nGap: ${fmtM(m.gap)} (ΔX ${fmtM(m.gx)}, ΔY ${fmtM(m.gy)}, ΔZ ${fmtM(m.gz)}) · Center-to-center: ${fmtM(m.c2c)} · Top ΔZ: ${fmtM(m.dzTop)}`};
};
const emitS=()=>opt.onSelect?.(pInfo(sel)),emitM=()=>opt.onMeasure?.(mPay()),cutPos=()=>cA<0?null:bm[cA][0]+(bm[cA][1]-bm[cA][0])*cP/100;
const dims=()=>{
const r=canvas?.getBoundingClientRect?.(),rw=r?.width||canvas?.clientWidth||canvas?.width||0,rh=r?.height||canvas?.clientHeight||canvas?.height||0;
if(!rw||!rh)return null;const ratio=min(pointers.size?1:globalThis.devicePixelRatio||1,2,1800/rw,1450/rh);
return{w:max(1,round(rw*ratio)),h:max(1,round(rh*ratio)),ratio};
};
let prog=null,buf=null,uL={},tc=0,lc=0,cc=0,rc=0,gtc=0,shc=0,glc=0,trc=0;
const u3=(k,v)=>gl.uniform3f(uL[k],...v),u2=(k,x,y)=>gl.uniform2f(uL[k],x,y),u1=(k,v)=>gl.uniform1f(uL[k],v);
if(gl){
prog=gl.createProgram();
const sh=(t,s)=>{const o=gl.createShader(t);gl.shaderSource(o,s);gl.compileShader(o);if(!gl.getShaderParameter(o,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(o));gl.attachShader(prog,o);};
sh(gl.VERTEX_SHADER,`attribute vec3 P,C;attribute float pt;uniform vec3 right,up,eye,nm;uniform vec2 scale,pan;uniform float s1,s2,lm;uniform bool pk;varying float dc;varying vec3 ti;void main(){dc=dot(P,nm)-lm;gl_Position=vec4(dot(P,right)*scale.x+pan.x,dot(P,up)*scale.y+pan.y,-dot(P,eye)*.48,1.);ti=pk?vec3(mod(pt,256.),floor(pt/256.),0.)/255.:(pt>0.&&pt==s1?mix(C,vec3(.05,.8,.68),.64):(pt>0.&&pt==s2?mix(C,vec3(.95,.58,.14),.64):C));}`);
sh(gl.FRAGMENT_SHADER,`precision highp float;uniform float alpha;varying vec3 ti;varying float dc;void main(){if(dc>0.)discard;gl_FragColor=vec4(ti*alpha,alpha);}`);
gl.linkProgram(prog);if(!gl.getProgramParameter(prog,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(prog));
gl.useProgram(prog);gl.enable(gl.DEPTH_TEST);gl.disable(gl.DITHER);
for(const n of["right","up","eye","nm","scale","pan","s1","s2","lm","pk","alpha"])uL[n]=gl.getUniformLocation(prog,n);
buf=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,buf);
for(const[n,sz,off]of[["P",3,0],["C",3,3],["pt",1,6]]){const l=gl.getAttribLocation(prog,n);if(l>=0){gl.enableVertexAttribArray(l);gl.vertexAttribPointer(l,sz,gl.FLOAT,false,28,4*off);}}
}
function rebuild(){
const on=new Set();list.forEach((s,i)=>{if(vis(s)&&s.role!=="keepout")on.add(i+1);});
if(sel&&!on.has(sel)){sel=0;selB=0;mPair=null;emitS();emitM();}
if(selB&&!on.has(selB)){selB=0;mPair=null;emitM();}
mPair=mM&&sel&&selB?compMeas(sel,selB):null;
if(!gl)return;
const F=[],L=[],C=[],R=[],GF=[],GL=[],T=[],sp=eP/100,pos=cutPos(),th=cA<0?1:(pos-c0[cA])/r0;
let visKo=0;
list.forEach((s,i)=>{
if(!s?.points?.length||!vis(s))return;
const ko=s.role==="keepout",sh=shift(s),vs=s.points.map(p=>p.map((x,j)=>(x+sp*sh[j]-c0[j])/r0));
if(ko)visKo=1;
const bc=resCol(s),fO=ko?GF:F,lO=ko?GL:L,cO=ko?GL:C;
for(const t of s.faces||[]){
if(!t||t.length<3)continue;const a=vs[t[0]],b=vs[t[1]],c=vs[t[2]];if(!a||!b||!c)continue;
if(cA>=0){
const cr=[];for(const[p,q]of[[a,b],[b,c],[c,a]])if((p[cA]<th)!==(q[cA]<th)){
const u=(th-p[cA])/(q[cA]-p[cA]),pt=[0,1,2].map(k=>p[k]+(q[k]-p[k])*u);pt[cA]=th-1e-6;cr.push(pt);
}
if(cr.length>=2)cO.push(...cr[0],.96,.29,.06,i+1,...cr[1],.96,.29,.06,i+1);
}
const[nx,ny,nz]=cross(sub(b,a),sub(c,a)),nl=hypot(nx,ny,nz)||1,lum=bc[0]*.3+bc[1]*.59+bc[2]*.11,dk=lum<.24,wt=zen&&!dk,dt=(nx*.18-ny*.55+nz*.81)/nl;
const shd=zen?(dk?.74+.38*(.5+.5*dt):.76+.24*(.5+.5*dt)+.03*max(0,nz/nl)):.68+.32*abs((nx*.13-ny*.5+nz*.85)/nl);
const ab=dk?bc.map(v=>max(v,.13)):bc,cr=clamp(ab[0]*shd*(wt?1.02:1),0,1),cg=clamp(ab[1]*shd,0,1),cb=clamp(ab[2]*shd*(wt?.96:1),0,1);
for(let k=0;k<3;k++)fO.push(...vs[t[k]],cr,cg,cb,i+1);
}
const pen=ko?[.71,.28,.03]:zen?[.18,.21,.22]:[.12,.23,.25];
for(const e of eCache[i]){const p=vs[e[0]],q=vs[e[1]];if(p&&q)lO.push(...p,...pen,i+1,...q,...pen,i+1);}
});
shc=0;
if(zen&&ptN){
const pd=.2,x0=(bm[0][0]-c0[0])/r0-pd,x1=(bm[0][1]-c0[0])/r0+pd,y0=(bm[1][0]-c0[1])/r0-pd,y1=(bm[1][1]-c0[1])/r0+pd,zf=(bm[2][0]-c0[2])/r0-.002,sc=[.55,.54,.5];
for(const p of[[x0,y0,zf],[x1,y0,zf],[x1,y1,zf],[x0,y0,zf],[x1,y1,zf],[x0,y1,zf]])GF.push(...p,...sc,0);
shc=6;
}
gfA=visKo?.22:.11;
if(mPair){
const col=[.98,.25,.08],na=mPair.pA.map((x,j)=>(x-c0[j])/r0),nb=mPair.pB.map((x,j)=>(x-c0[j])/r0);
R.push(...na,...col,0,...nb,...col,0);const d=sub(nb,na),len=hypot(...d),tk=.028;
if(len>1e-6){
const u0=cross(d.map(v=>v/len),abs(d[2]/len)<.9?[0,0,1]:[1,0,0]),ul=hypot(...u0)||1,u=u0.map(v=>v/ul*tk);
for(const pt of[na,nb])R.push(...sub(pt,u),...col,0,...pt.map((v,j)=>v+u[j]),...col,0);
}else for(let j=0;j<3;j++){const p0=[...na],p1=[...na];p0[j]-=tk;p1[j]+=tk;R.push(...p0,...col,0,...p1,...col,0);}
}
if(interactive)for(const[v,c]of[[[1,0,0],[.706,.337,.243]],[[0,1,0],[.098,.51,.384]],[[0,0,1],[.208,.451,.675]]])T.push(0,0,0,...c,0,...v,...c,0);
gl.bufferData(gl.ARRAY_BUFFER,new Float32Array(F.concat(L,C,R,GF,GL,T)),gl.STATIC_DRAW);
tc=F.length/7;lc=L.length/7;cc=C.length/7;rc=R.length/7;gtc=GF.length/7;glc=GL.length/7;trc=T.length/7;
}
function drawGl(pick=false){
if(!gl||canvas.isConnected===false)return;const d=dims();if(!d)return;
const{w,h,ratio}=d;if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h;}lW=w;lH=h;
const yaw=-a,sy=sin(yaw),cy=cos(yaw),st=sin(b),ct=cos(b);
let sz=min(w,h)*(interactive?.78:.82)*scale/(1+eP*.0038);
if(fm){
let rx=1,ry=1;
for(const m of list)for(const p of fp(m)){
const x=p[0]-c0[0],y=p[1]-c0[1],z=p[2]-c0[2];
rx=max(rx,abs(cy*x+sy*y));ry=max(ry,abs(-sy*st*x+cy*st*y+ct*z));
}
sz=.87*r0*scale*min(w/rx,h/ry)/(1+eP*.0038);
}
const th=cA<0?1:(cutPos()-c0[cA])/r0+1e-5;
gl.viewport(0,0,w,h);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
u3("right",[cy,sy,0]);u3("up",[-sy*st,cy*st,ct]);u3("eye",[sy*ct,-cy*ct,st]);
u3("nm",[+(cA===0),+(cA===1),+(cA===2)]);u1("lm",th);
u2("scale",sz/w,sz/h);u2("pan",2*offset[0]*ratio/w,-2*offset[1]*ratio/h);
u1("s1",sel);u1("s2",selB);gl.uniform1i(uL.pk,pick?1:0);u1("alpha",1);
if(tc){gl.enable(gl.POLYGON_OFFSET_FILL);gl.polygonOffset(1,1);gl.drawArrays(gl.TRIANGLES,0,tc);gl.disable(gl.POLYGON_OFFSET_FILL);}
if(pick)return;let off=tc;
if(edges&&lc)gl.drawArrays(gl.LINES,off,lc);off+=lc;
if(cc)gl.drawArrays(gl.LINES,off,cc);off+=cc;
if(rc){u3("nm",[0,0,0]);u1("lm",1);gl.drawArrays(gl.LINES,off,rc);}off+=rc;
if(gtc||glc){
u3("nm",[+(cA===0),+(cA===1),+(cA===2)]);u1("lm",th);
gl.enable(gl.BLEND);gl.blendFunc(gl.ONE??1,gl.ONE_MINUS_SRC_ALPHA);gl.depthMask(false);
if(gtc>shc){u1("alpha",.22);gl.drawArrays(gl.TRIANGLES,off,gtc-shc);}
if(shc){u1("alpha",.11);gl.drawArrays(gl.TRIANGLES,off+gtc-shc,shc);}
if(glc){u1("alpha",.85);gl.drawArrays(gl.LINES,off+gtc,glc);}
gl.depthMask(true);gl.disable(gl.BLEND);u1("alpha",1);
}
off+=gtc+glc;
if(interactive&&trc){
gl.disable(gl.DEPTH_TEST);u3("nm",[0,0,0]);u1("lm",1);
u2("scale",44*ratio/w,44*ratio/h);u2("pan",-1+92*ratio/w,-1+86*ratio/h);
gl.drawArrays(gl.LINES,off,trc);gl.enable(gl.DEPTH_TEST);
}
}
function draw2d(){
if(!ctx||canvas.isConnected===false)return;const d=dims();if(!d)return;
const{w,h,ratio}=d;canvas.width=w;canvas.height=h;lW=w;lH=h;
const img=ctx.createImageData(w,h),px=img.data,zb=new Float32Array(w*h).fill(-I),ib=new Uint32Array(w*h);
const ca=cos(a),sa=sin(a),cb=cos(b),sb=sin(b),rot=([x,y,z])=>[ca*x-sa*y,-cb*z-sb*(sa*x+ca*y),sb*z-cb*(sa*x+ca*y)];
const sp=eP/100,lim=cutPos(),wld=list.map(s=>{const sh=shift(s);return(s?.points||[]).map(p=>[p[0]+sp*sh[0],p[1]+sp*sh[1],p[2]+sp*sh[2]]);});
let x0=I,x1=-I,y0=I,y1=-I;
for(const[i,l]of wld.entries())for(const p of fm?fp(list[i],l):l){const[x,y]=rot(sub(p,c0));x0=min(x0,x);x1=max(x1,x);y0=min(y0,y);y1=max(y1,y);}
const dxS=x1-x0,dyS=y1-y0,fit=ptN&&isF(dxS+dyS)?(dxS<1e-6&&dyS<1e-6?1:min(w/max(1e-6,dxS),h/max(1e-6,dyS))*(interactive?.76:.78))*scale/(1+eP*.0038):1;
const cx=isF(x0+x1)?(x0+x1)/2:0,cy=isF(y0+y1)?(y0+y1)/2:0;
const scr=wp=>{const[rx,ry,rz]=rot(sub(wp,c0));return[(rx-cx)*fit+w/2+offset[0]*ratio,(ry-cy)*fit+h/2+offset[1]*ratio,rz*fit];},cSegs=[];
for(const[idx,s]of list.entries()){
if(!s?.points?.length||!vis(s))continue;
const ko=s.role==="keepout",bs=resCol(s).map(c=>c*255),pid=idx+1,hi=pid===sel?[13,204,173]:pid===selB?[242,148,36]:null;
const col=hi?bs.map((c,j)=>c*.36+hi[j]*.64):bs,wp=wld[idx];
for(const f of s.faces||[]){
if(!f||f.length<3)continue;const p0=wp[f[0]],p1=wp[f[1]],p2=wp[f[2]];if(!p0||!p1||!p2)continue;
const[poly,cs]=clipPoly([p0,p1,p2],cA,lim);if(cs)cSegs.push(cs.map(scr));
for(let k=1;k+1<poly.length;k++){
const[A,B,C]=[poly[0],poly[k],poly[k+1]].map(scr),u=sub(B,A),v=sub(C,A),[nx,ny,nz]=cross(u,v);
if(abs(nz)<1e-5)continue;
const shd=.71+.55*((-0.42*nx-.7*ny+.55*nz)/((hypot(nx,ny,nz)||1)*sign(nz))),rgb=col.map(c=>clamp(c*shd+6,14,250));
const l=max(0,ceil(min(A[0],B[0],C[0]))),r=min(w-1,floor(max(A[0],B[0],C[0]))),t=max(0,ceil(min(A[1],B[1],C[1]))),bt=min(h-1,floor(max(A[1],B[1],C[1])));
for(let y=t;y<=bt;y++)for(let x=l;x<=r;x++){
const bu=((x-A[0])*v[1]-(y-A[1])*v[0])/nz,bv=((y-A[1])*u[0]-(x-A[0])*u[1])/nz;
if(bu<-1e-5||bv<-1e-5||bu+bv>1.00001)continue;
const z=A[2]+bu*u[2]+bv*v[2],pos=y*w+x;if(z<zb[pos])continue;const c=4*pos;
if(ko){for(let j=0;j<3;j++)px[c+j]=px[c+j]*.76+rgb[j]*.24;px[c+3]=max(px[c+3],64);}
else{zb[pos]=z;ib[pos]=pid;for(let j=0;j<3;j++)px[c+j]=rgb[j];px[c+3]=255;}
}
}
}
}
if(edges){
const dk=[];for(let i=w;i<w*h-w;i++)if(ib[i]&&(ib[i]!==ib[i+1]||ib[i]!==ib[i+w]||!ib[i-1]||!ib[i-w]||abs(px[4*i]-px[4*i+4])>34||abs(px[4*i]-px[4*(i+w)])>34||zb[i]-zb[i+1]>6||zb[i]-zb[i+w]>6))dk.push(i*4);
for(const i of dk)for(let j=0;j<3;j++)px[i+j]*=.46;
}
idB=ib;ctx.putImageData(img,0,0);
if(cSegs.length){ctx.save();ctx.strokeStyle="#f54a0f";ctx.lineWidth=max(1.5,ratio);ctx.beginPath();for(const[p,q]of cSegs){ctx.moveTo(p[0],p[1]);ctx.lineTo(q[0],q[1]);}ctx.stroke();ctx.restore();}
if(mPair){
const sA=scr(mPair.pA),sB=scr(mPair.pB),dx=sB[0]-sA[0],dy=sB[1]-sA[1],len=hypot(dx,dy)||1,nx=(-dy/len)*6*ratio,ny=(dx/len)*6*ratio;
ctx.save();ctx.strokeStyle="#fa4014";ctx.lineWidth=max(2,ratio);ctx.beginPath();
ctx.moveTo(sA[0],sA[1]);ctx.lineTo(sB[0],sB[1]);ctx.moveTo(sA[0]-nx,sA[1]-ny);ctx.lineTo(sA[0]+nx,sA[1]+ny);ctx.moveTo(sB[0]-nx,sB[1]-ny);ctx.lineTo(sB[0]+nx,sB[1]+ny);
ctx.stroke();ctx.restore();
}
if(interactive){
ctx.save();ctx.scale(ratio,ratio);ctx.translate(46,h/ratio-43);ctx.font="bold 10px system-ui";ctx.textAlign="center";ctx.lineWidth=1.6;
for(const[n,v]of[[0,[1,0,0]],[1,[0,1,0]],[2,[0,0,1]]]){
const[x,y]=rot(v);if(hypot(x,y)<.1)continue;
ctx.fillStyle=ctx.strokeStyle=["#b4563e","#198262","#3573ac"][n];
ctx.beginPath();ctx.moveTo(0,0);ctx.lineTo(22*x,22*y);ctx.stroke();ctx.fillText("XYZ"[n],31*x,31*y+4);
}
ctx.restore();
}
}
const draw=()=>gl?drawGl(false):ctx?draw2d():undefined;
const raf=globalThis.requestAnimationFrame||(fn=>setTimeout(fn,0)),caf=globalThis.cancelAnimationFrame||clearTimeout;
const redraw=()=>{caf(frame);frame=raf(draw);};
function pickAt(e){
const r=canvas.getBoundingClientRect?.()||{left:0,top:0,bottom:lH,width:lW,height:lH},rw=max(1,r.width||lW),rh=max(1,r.height||lH);
let pk=0;
if(gl){
drawGl(true);const px=clamp(floor((e.clientX-r.left)*canvas.width/rw),0,max(0,canvas.width-1)),py=clamp(floor((r.bottom-e.clientY)*canvas.height/rh),0,max(0,canvas.height-1));
const pix=new Uint8Array(4);gl.readPixels(px,py,1,1,gl.RGBA,gl.UNSIGNED_BYTE,pix);pk=pix[0]+256*pix[1];
}else if(idB&&lW&&lH)pk=idB[clamp(floor((e.clientY-r.top)*lH/rh),0,lH-1)*lW+clamp(floor((e.clientX-r.left)*lW/rw),0,lW-1)]||0;
select(pk);
}
function select(pk){
if(pk>list.length||pk<1||!vis(list[pk-1]))pk=0;
if(mM){
if(!pk){sel=0;selB=0;mPair=null;}else if(!sel||selB){sel=pk;selB=0;mPair=null;}else if(pk!==sel){selB=pk;mPair=compMeas(sel,selB);}
emitS();emitM();rebuild();draw();
}else{sel=pk;selB=0;mPair=null;emitS();emitM();draw();}
}
const resize=typeof ResizeObserver!=="undefined"?new ResizeObserver(redraw):null;
if(resize&&canvas)resize.observe(canvas);
const zoom=f=>{scale=clamp(scale*f,.25,8);redraw();};
if(interactive&&canvas){
const keys={ArrowLeft:[-.12,0,1],ArrowRight:[.12,0,1],ArrowUp:[0,.12,1],ArrowDown:[0,-.12,1],"+":[0,0,1.1],"=":[0,0,1.1],"-":[0,0,1/1.1],_:[0,0,1/1.1]};
const pid=e=>e?.pointerId!==undefined?e.pointerId:(pointers.size===1?[...pointers.keys()][0]:0);
const pair=()=>{if(pointers.size<2)return null;const[p,q]=[...pointers.values()];return{d:hypot(q.x-p.x,q.y-p.y)||1,mx:(p.x+q.x)/2,my:(p.y+q.y)/2};};
const drop=e=>{if(e?.pointerId!==undefined)pointers.delete(e.pointerId);else pointers.clear();if(pointers.size<2)pinch=null;if(!pointers.size){mt=0;trv=0;}redraw();};
canvas.oncontextmenu=e=>e.preventDefault();
canvas.ondblclick=e=>{e?.preventDefault?.();home();draw();};
canvas.onpointerdown=e=>{
const id=pid(e);canvas.setPointerCapture?.(id);
if(!pointers.size){mt=0;trv=0;pan=!!(e.shiftKey||(e.button!==undefined&&e.button!==0));}
pointers.set(id,{x:e.clientX,y:e.clientY});
if(pointers.size>=2){mt=1;pinch=pair();}
};
canvas.onpointermove=e=>{
const id=pid(e),c=pointers.get(id);if(!c)return;
const dx=e.clientX-c.x,dy=e.clientY-c.y;c.x=e.clientX;c.y=e.clientY;
if(pointers.size===1&&!mt){trv+=hypot(dx,dy);if(pan){offset[0]+=dx;offset[1]+=dy;}else{camName="custom";a+=dx*.012;b=clamp(b+dy*.012,-M.PI/2,M.PI/2);}redraw();}
else if(pointers.size>=2){const n=pair();if(n&&pinch){scale=clamp(scale*(n.d/pinch.d),.25,8);offset[0]+=n.mx-pinch.mx;offset[1]+=n.my-pinch.my;}pinch=n;redraw();}
};
canvas.onpointerup=e=>{
if(!pointers.delete(pid(e)))return;
if(pointers.size<2)pinch=null;
if(!pointers.size){const clk=!mt&&trv<5&&(e.button===undefined||e.button===0)&&!e.shiftKey;mt=0;trv=0;if(clk)pickAt(e);else redraw();}
};
canvas.onpointercancel=canvas.onlostpointercapture=drop;
canvas.onwheel=e=>{e.preventDefault?.();zoom(M.exp(-e.deltaY*.001));};
canvas.onkeydown=e=>{
if(e.key==="Escape"){mM=false;clr();rebuild();draw();return;}
if(/^[fr]$/i.test(e.key)){home();draw();return;}
const mv=Object.hasOwn(keys,e.key)&&keys[e.key];if(!mv)return;e.preventDefault?.();
if(mv[0]||mv[1]){camName="custom";a+=mv[0];b=clamp(b+mv[1],-M.PI/2,M.PI/2);}
if(mv[2]!==1)scale=clamp(scale*mv[2],.25,8);draw();
};
}
rebuild();draw();
return{
updatePose(){
low.fill(I);high.fill(-I);
for(const s of list)for(const p of fp(s))for(let j=0;j<3;j++){low[j]=min(low[j],p[j]);high[j]=max(high[j],p[j]);}
for(let j=0;j<3;j++){bm[j]=[low[j],high[j]];c0[j]=(low[j]+high[j])/2;}
r0=1;
for(const s of list)for(const p of fp(s))r0=max(r0,hypot(...sub(p,c0)));
rebuild();if(mPair)emitM();caf(frame);draw();
},
dispose(){pointers.clear();pinch=null;resize?.disconnect();caf(frame);if(canvas)for(const k of"contextmenu dblclick pointerdown pointermove pointerup pointercancel lostpointercapture wheel keydown".split(" "))canvas["on"+k]=null;if(gl){gl.deleteBuffer?.(buf);gl.deleteProgram?.(prog);}},
getState(){return{renderer:gl?"webgl":ctx?"2d":"none",camera:camName,edges,keepouts:showKo,hardware:showHw,hasKeepouts,hasHardware,measure:mM,cut:{axis:cA,percent:cP,positionMm:cutPos()},explode:eP,units,selected:sel?sel-1:-1,selectedB:selB?selB-1:-1,measurement:mPay(),bounds:bm};},
snapshot(mime="image/png"){draw();return canvas?.toDataURL?.(mime)||"";},
act(key,val){
let rb=0;
if(key==="select"){select(Number.isInteger(val)?val+1:0);return;}
if(cameras[key]){[a,b]=cameras[key];camName=key;scale=1;offset=[0,0];}
else if(key==="edges")edges=isB(val)?val:!edges;
else if(key==="in"||key==="out")scale=clamp(scale*(key==="in"?1.2:1/1.2),.25,8);
else if(key==="keepouts"){showKo=isB(val)?val:!showKo;rb=1;}
else if(key==="hardware"){showHw=isB(val)?val:!showHw;rb=1;}
else if(key==="measure"){mM=isB(val)?val:!mM;if(!mM)sel=0;selB=0;mPair=null;emitS();emitM();rb=1;}
else if(key==="measure-clear"){clr();rb=1;}
else if(key==="cut"){if(val&&typeof val==="object"){if(val.axis!==undefined)cA=clamp(N(val.axis)|0,-1,2);if(val.percent!==undefined)cP=clamp(N(val.percent)||0,0,100);}else cA=typeof val==="number"?clamp(val|0,-1,2):-1;rb=1;}
else if(key==="explode"){eP=clamp(N(val)||0,0,100);rb=1;}
else if(key==="units"){units=val==="in"?"in":"mm";if(sel)emitS();if(mPair)emitM();}
else if(key==="reset"){home();edges=showKo=showHw=true;mM=false;cA=-1;cP=50;eP=0;clr();rb=1;}
if(rb){rebuild();if(key==="explode"&&mM&&sel&&selB)emitM();}
caf(frame);draw();
},
};
}
