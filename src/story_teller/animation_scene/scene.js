import {mulberry} from '/core/lib.js';
const canvas=document.querySelector('canvas'), c=canvas.getContext('2d');
const paper='#f7f3e9', ink='#252620', line='#9f9d90', accent='#a4412d';
const T=await (await fetch('./timeline.json')).json(), turns=T.turns;
const names=T.cast;
const sans='"Trebuchet MS", Arial, sans-serif', serif='Georgia, serif';
const width=540, height=960;
function box(x,y,w,h,fill,stroke=null,r=0,lw=1){
 c.beginPath(); c.roundRect(x,y,w,h,r); if(fill){c.fillStyle=fill;c.fill()} if(stroke){c.lineWidth=lw;c.strokeStyle=stroke;c.stroke()}
}
function localCanvas(){const a=document.createElement('canvas');a.width=a.height=628;return a}
const config={
 Moss:{neck:[158,119],head:[[90,4],[218,4],[218,116],[172,122],[140,121],[89,112]], mouth:[151,92,29,13],shoulder:[196,176],arm:[[190,172],[203,166],[232,202],[233,222],[204,225],[200,205]],seed:1},
 Reed:{neck:[151,100],head:[[94,1],[244,1],[244,88],[176,90],[153,101],[146,102],[100,95]], mouth:[144,68,19,10],shoulder:[152,104],arm:[[154,103],[174,117],[182,93],[204,85],[218,92],[218,110],[194,119],[178,141],[166,137],[152,110]],seed:2},
 Tara:{neck:[159,115],head:[[50,0],[224,0],[224,78],[199,98],[176,115],[151,116],[132,112],[109,146],[61,159]], mouth:[146,85,29,14],shoulder:[167,121],arm:[[169,117],[188,126],[198,102],[202,77],[216,74],[220,101],[222,117],[210,127],[198,149],[190,151],[169,132]],seed:3},
 Pip:{neck:[159,178],head:[[59,4],[223,4],[223,119],[202,129],[205,162],[185,177],[168,181],[137,179],[126,167],[57,168]],mouth:[162,132,27,23],shoulder:[141,197],arm:[[135,192],[147,196],[138,216],[134,232],[138,239],[136,253],[114,253],[114,236],[123,230],[128,207]],seed:4},
 June:{neck:[150,126],head:[[77,1],[238,1],[238,115],[192,131],[167,131],[154,119],[145,132],[78,122]],mouth:[160,93,20,16],shoulder:[125,130],arm:[[122,125],[137,128],[104,162],[117,184],[118,200],[99,206],[90,191],[101,180],[84,164]],seed:5},
 Vera:{neck:[146,109],head:[[77,0],[207,0],[207,88],[194,111],[159,111],[144,109],[124,109],[78,99]],mouth:[145,68,29,22],shoulder:[173,123],arm:[[170,119],[180,118],[196,158],[209,149],[216,141],[241,141],[245,161],[218,172],[209,161],[191,173]],seed:6}
};
function erasePoly(ctx,points){ctx.beginPath();points.forEach(([x,y],i)=>i?ctx.lineTo(x,y):ctx.moveTo(x,y));ctx.closePath()}
function extract(source,pts){const a=localCanvas(),g=a.getContext('2d');g.scale(2,2);erasePoly(g,pts);g.clip();g.drawImage(source,0,0,314,314);return a}
const rigs={};
for(const name of names){
 const cfg=config[name], im=new Image();im.src='./cast/'+name.toLowerCase()+'.png';await im.decode();
 const orig=localCanvas(),ctx=orig.getContext('2d');ctx.drawImage(im,0,0,628,628);
 const body=localCanvas(),b=body.getContext('2d');b.drawImage(orig,0,0);b.scale(2,2);
 for(const pts of [cfg.head,cfg.arm]){b.save();b.globalCompositeOperation='destination-out';erasePoly(b,pts);b.fill();b.restore()}
 const head=extract(orig,cfg.head), arm=extract(orig,cfg.arm);
 // Sample opaque skin within the mouth patch so nearby eyes and hair never smear.
 const g=head.getContext('2d'), [mx,my,mw,mh]=cfg.mouth.map(v=>2*v);
 const patch=g.getImageData(mx,my,mw,mh), pixels=patch.data, skin=[];
 for(let i=0;i<pixels.length;i+=4){
  if(pixels[i+3]>245 && pixels[i]>180 && pixels[i+1]>150)skin.push(i);
 }
 if(!skin.length)throw new Error('Missing mouth calibration for '+name);
 skin.sort((a,b)=>pixels[a]-pixels[b]);
 const sample=skin[Math.floor(skin.length/2)], tone=pixels.slice(sample,sample+3);
 for(let i=0;i<pixels.length;i+=4){
  if(pixels[i]<tone[0]-14)pixels.set(tone,i);
 }
 g.putImageData(patch,mx,my);
 rigs[name]={head,arm,body};
}
const rng=mulberry(42), grain=document.createElement('canvas');grain.width=grain.height=160;
const gc=grain.getContext('2d');for(let i=0;i<2200;i++){gc.fillStyle=rng()>.5?'rgba(74,61,43,.065)':'rgba(255,255,255,.32)';gc.fillRect(rng()*160,rng()*160,1,1)}
const pattern=c.createPattern(grain,'repeat');
function rotateAt(x,y,a){c.translate(x,y);c.rotate(a);c.translate(-x,-y)}
function room(place) {
 const office=place.startsWith('office')||place==='meeting_room';
 const home=['living_room','kitchen','bedroom'].includes(place);
 const wall=home?'#eadfcf':office?'#e3e8e3':'#e6e1d6';
 const floor=home?'#ad8668':'#b4b7aa';
 box(-650,-550,1800,1480,wall);
 box(-650,630,1800,300,floor);
 box(-650,625,1800,8,'#8b8475');
 if(place==='sidewalk'){
  box(-650,-550,1800,1020,'#dce6e5');
  for(let x=-560;x<1100;x+=205){
   box(x,205,175,325,'#c3b9a8','#827f73',3,3);
   for(let y=244;y<473;y+=88)box(x+28,y,49,60,'#879da2','#596b70',2,3);
  }
  box(-650,535,1800,55,'#8c8f88');
  box(-650,590,1800,99,'#bab7ac');
  box(-650,678,1800,220,'#7f8583');
  for(let x=-600;x<1100;x+=270)box(x,777,135,5,'#e4dfca');
 }else if(place==='meeting_room'){
  box(45,182,445,215,'#f8f8f4','#8b9b9d',5,6);
  box(62,210,210,13,'#becacc');box(62,238,365,7,'#d9ded8');
  box(62,258,305,7,'#d9ded8');
  box(-220,580,980,40,'#ad8468','#65584c',8,3);
  for(const x of [-100,600])box(x,615,16,115,'#65584c');
 }else if(place==='office_pantry'||place==='kitchen'){
  for(const x of [-190,200,590]){box(x,155,260,130,'#c6b5a3','#786b60',6,3);box(x+18,266,224,7,'#8d7969');}
  box(-400,537,1250,75,'#c4ad92','#76675a',4,2);
  box(-400,612,1250,80,'#a79079');
  box(326,397,242,137,'#dce4df','#6e807d',5,5);
  if(place==='office_pantry')box(-155,355,185,180,'#d6ddd5','#71817b',8,4);
 }else if(place==='living_room'){
  box(-300,493,1090,163,'#829c91','#536b62',24,5);
  box(-350,435,145,195,'#829c91','#536b62',19,5);
  box(646,435,145,195,'#829c91','#536b62',19,5);
  box(-300,656,1090,20,'#69594d');
  box(-20,200,175,225,'#f5eee1','#9d8d77',4,9);
  box(8,230,120,160,'#c9b8a5');
 }else if(place==='library'){
  for(const x of [-300,50,400]){box(x,190,280,420,'#94775d','#5c493c',3,4);for(let row=0;row<3;row++){
   for(let n=0;n<8;n++)box(x+15+n*30,214+row*130,20,104,['#bc775c','#758b96','#a39b72'][n%3]);
   box(x+7,315+row*130,264,9,'#5c493c');
  }}
 }else if(place==='bedroom'){
  box(-120,485,710,190,'#e6d3c0','#826e61',18,5);
  box(-145,641,760,22,'#6d5d52');
  box(390,251,155,209,'#c7d8d8','#8b9694',5,6);
 }else{
  for(let x=-540;x<1100;x+=250){
   box(x,220,200,227,'#d4e0d9','#b6baad',3,2);
   box(x+7,227,186,213,'#e5ece2');
   box(x+96,225,4,216,'#b6baad');box(x+4,340,192,4,'#b6baad');
  }
  if(place==='office_desk')box(-90,550,680,24,'#ba9077');
 }
}
function props(place){
 const items=T.visual.props;
 let x=56;
 for(const item of items){
  if(place==='sidewalk' && item!=='phone')continue;
  if(['table','sofa','fridge'].includes(item))continue;
  c.save();c.translate(x,560);
  if(item==='laptop'){
   box(-36,-43,72,45,'#465553','#272f2c',3,3);box(-43,3,86,6,'#aeb9b2');
  }else if(item==='books'){
   for(let n=0;n<3;n++)box(-31,-n*13,65,11,['#b66957','#658a8b','#d1ad70'][n],'#554d46',2);
  }else if(item==='phone'){
   box(-16,-45,33,57,'#343b39',null,5);box(-12,-39,25,45,'#b6c9c3',null,3);
  }else if(item==='mug'){
   box(-20,-26,38,37,'#f3e0ba','#655f50',4,2);box(17,-22,13,19,null,'#655f50',7,3);
  }else if(item==='quilt'){
   box(-43,-47,86,53,'#ae7784','#715b60',4,3);
   for(let n=0;n<3;n++)box(-37+n*27,-40,24,39,['#d9b88f','#9db3a7','#c58b8d'][n]);
  }else if(item==='box'){
   box(-38,-35,76,44,'#b88e64','#705943',2,3);box(-42,-39,84,7,'#d4b18b');
  }else if(item==='papers'||item==='report'){
   c.save();c.rotate(-.1);box(-38,-48,77,57,'#fffaf0','#a1a098',2,2);
   for(let n=0;n<4;n++)box(-29,-36+n*11,54,3,'#8f9d9d');c.restore();
  }
  c.restore();x+=96;
 }
}
function drawDocument(t,turn){
 if(!T.visual.document_title || !/(report|record|paper|schedule|form|email|document|letter|note)/i.test(turn.text) || t-turn.start>Math.min(1.4,(turn.end-turn.start)*.35))return;
 c.save();box(0,132,540,638,'#e6dfd1');box(42,206,456,474,'#fffaf0','#847e73',7,3);
 c.fillStyle=ink;c.textAlign='left';c.font='bold 27px '+serif;
 c.fillText(T.visual.document_title,65,256,400);
 T.visual.document_lines.forEach((line,i)=>{
  c.font='21px '+sans;
  for(const [j,row] of lines(line,393).entries())c.fillText(row,65,304+i*68+j*22,390);
 });c.restore();
}
function actor(name,index,t,speech,turn){
 const rig=rigs[name],a=config[name], x=position(index);
 const direction=index===names.length-1?-1:1;
 const motion=turn?.motion, phase=turn ? Math.max(0,Math.min(1,(t-turn.start)/(turn.end-turn.start))) : 0;
 const ease=phase*phase*(3-2*phase);
 const style=turn ? (turn.index+a.seed)%4 : 0;
 const step=motion==='step_back' ? 27*ease : 0;
 const sit=motion==='sit' ? 37*ease : motion==='stand' ? 37*(1-ease) : 0;
 const nod=motion==='nod' ? .13*Math.sin(phase*Math.PI*3) : 0;
 const shake=motion==='shake_head' ? .10*Math.sin(phase*Math.PI*4) : 0;
 const glance=motion==='look_away' ? .10*ease : 0;
 const lean=speech*[-.07,.055,.07,-.045][style]*Math.sin(Math.PI*phase);
 c.save();c.translate(x-direction*step+speech*(style-1.5)*4*ease,708+sit);c.scale(direction*1.24,1.24);c.translate(-157,-311);
 rotateAt(157,308,.008*Math.sin(t*1.6+a.seed)+lean-step*.001);
 c.drawImage(rig.body,0,0,314,314);
 const reach=['point','present_papers','hold_phone','type_laptop','open_book','carry_box'].includes(motion) ? .55*ease : 0;
 const gesture=speech*([.22,-.38,.30,-.26][style])*Math.sin(Math.PI*phase);
 const typing=motion==='type_laptop' ? .08*Math.sin(t*18)*Math.sin(Math.PI*phase) : 0;
 c.save();rotateAt(...a.shoulder,.022*Math.sin(t*2+a.seed)+gesture+typing-reach);
 c.drawImage(rig.arm,0,0,314,314);c.restore();
 const attention=speech*([-.07,.09,.055,-.10][style])*Math.sin(Math.PI*phase);
 c.save();rotateAt(...a.neck,.018*Math.sin(t*1.8+a.seed)+attention+nod+shake+glance);
 c.drawImage(rig.head,0,0,314,314);
 const [mx,my,mw,mh]=a.mouth, x0=mx+mw/2, y0=my+mh*.51;
 const open=speech*(T.envelope[Math.floor(t*T.fps)]||0), w=mw*(.34-.08*open);
 c.beginPath();c.moveTo(x0-w,y0);c.quadraticCurveTo(x0,y0+2-open*8,x0+w,y0-2);
 c.quadraticCurveTo(x0,y0+3+open*12,x0-w,y0);c.fillStyle=ink;c.fill();
 c.restore();c.restore();
 if(motion==='present_papers'||motion==='hold_phone'||motion==='open_book'||motion==='carry_box'){
  c.save();c.translate(x+direction*76,546+sit);
  if(motion==='hold_phone'){box(-13,-31,26,51,'#303a38',null,5);box(-9,-26,18,40,'#b9cfcb',null,2)}
  if(motion==='present_papers'){box(-37,-44,74,55,'#fffaf0','#807e75',2,2);for(let i=0;i<3;i++)box(-28,-30+i*12,50,2,'#8d9993')}
  if(motion==='open_book'){box(-44,-25,42,42,'#f0e6cf','#795d4c',2,2);box(2,-25,42,42,'#f0e6cf','#795d4c',2,2)}
  if(motion==='carry_box'){box(-36,-29,72,48,'#bf9871','#6d5848',2,3);box(-39,-33,78,8,'#d1ad83')}
  c.restore();
 }
}
function position(index){return (index-(names.length-1)/2)*219+270}
function lines(value,limit){
 const result=[''];
 for(const word of value.trim().split(/\s+/)){
  const i=result.length-1, next=result[i] ? result[i]+' '+word : word;
  if(result[i] && c.measureText(next).width>limit)result.push(word);else result[i]=next;
 }
 return result;
}
function caption(t){
 const cue=T.cues.find(q=>q.start<=t && t<q.end);if(!cue)return;
 c.font='bold 27px '+sans;
 const rows=lines(cue.text,440),h=18+rows.length*34;
 const center={upper_middle:240,middle:480,lower_middle:840}[T.placement];
 box(24,center-h/2,492,h,'#faf7ef',null,5);
 box(29,center-h/2+8,3,h-16,accent,null,1);
 rows.forEach((row,i)=>{c.font='bold 27px '+sans;c.fillStyle=ink;c.textAlign='left';c.fillText(row,44,center-h/2+34+i*34,450)});
}
window.DUR=T.duration;
window.render=function(t){
 const next=turns.findIndex(turn=>turn.start>t+.05);
 const i=next<0?turns.length-1:Math.max(0,next-1), turn=turns[i];
 const opening=t<Math.min(1.6,turns[0].end), ending=t>turns.at(-1).end+.06;
 const wide=opening || ending || i%5===3;
 const progress=Math.max(0,Math.min(1,(t-turn.start)/(turn.end-turn.start)));
 const z=wide?(turn.visible.length===1?1.16:names.length===3?.82:1.04):[1.35,1.52,1.43][i%3]+.04*progress;
 const cx=wide?(turn.visible.length===1?position(names.indexOf(turn.actor)):270):position(names.indexOf(turn.actor))+(i%2?10:-10),cy=wide?459:467;
 c.setTransform(canvas.width/width,0,0,canvas.height/height,0,0);
 c.lineCap='round';c.lineJoin='round';box(0,0,width,height,paper);
 c.save();c.beginPath();c.rect(0,132,width,638);c.clip();
 c.translate(270,448);c.scale(z,z);c.translate(-cx,-cy);
 room(turn.setting);
 props(turn.setting);
 names.forEach((name,index)=>{
  if(turn.visible.includes(name) && (wide || name===turn.actor))actor(name,index,t,Number(name===turn.actor && t>=turn.start && t<turn.end),name===turn.actor?turn:null);
 });
 c.restore();
 box(0,0,width,height,pattern);box(29,26,37,3,accent);
 c.font='bold 33px '+serif;
 const titleRows=lines(T.title,474);
 const fontSize=Math.min(33,Math.floor(80/titleRows.length));
 titleRows.forEach((row,index)=>{
  c.font='bold '+fontSize+'px '+serif;c.fillStyle=ink;c.textAlign='left';
  c.fillText(row,29,53+fontSize*.65+index*(fontSize+2),477);
 });
 box(0,130,width,2,line);box(0,770,width,2,line);
 drawDocument(t,turn);
 caption(t);
};
window.render(0);
window.READY=true;
