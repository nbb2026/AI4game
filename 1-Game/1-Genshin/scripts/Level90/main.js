(async()=>{
 setGameMetrics(1920,1080,1);
 const data=JSON.parse(file.readTextSync("progress.json").replace(/^\uFEFF/,""));
 const save=()=>file.writeTextSync("progress.json",JSON.stringify(data,null,2),false);
 const snap=name=>{const f=captureGameRegion();try{file.writeImageSync(name+".png",f.srcMat);}finally{f.dispose();}};
 function inspect(x=0,y=0,w=1920,h=1080,button=null){
   const f=captureGameRegion();
   try{
     const s=f.width/1920,a=f.findMulti(RecognitionObject.ocr(...[x,y,w,h].map(v=>Math.round(v*s))));
     const texts=[],hits=[];
     for(let i=0;i<a.count;i++){
       const t=String(a[i].text).replace(/\s/g,"");
       texts.push(t);
       if(button&&button.test(t))hits.push(a[i]);
     }
     if(button){if(hits.length!==1)return false;hits[0].click();return true;}
     return texts.join(" ");
   }finally{f.dispose();}
 }
 const grid=()=>/等级顺序|等级排序/.test(inspect(40,960,560,110));
 const getStatus=()=>{
    for(const rect of [[1390,98,510,330],[1380,90,530,390],[1440,100,455,248]]){
      const text=inspect(...rect).replace(/\s/g,"");
      const m=text.match(/^([一-龥A-Za-z]{2,10})[^一-龥]*等级(\d{1,3})[\/／](20|40|50|60|70|80|90|100)(?:[0-9,，\/／]{1,17})?生命值/);
      if(m&&+m[2]>=1&&+m[2]<=+m[3])return {name:m[1],level:+m[2],cap:+m[3]};
    }
    const name=inspect(1435,111,357,70).trim(),lv=inspect(1435,192,250,61).replace(/\s/g,"");
    const match=lv.match(/^等级(\d{1,2})[\/／](20|40|50|60|70|80|90)$/);
    if(match&&/^[一-龥]{2,8}$/.test(name)&&+match[1]>0&&+match[1]<=+match[2]&&inspect(1430,250,460,110).includes("生命值"))
      return {name,level:+match[1],cap:+match[2]};
    return null;
 };
 const same=(a,b)=>a&&b&&a.name===b.name&&a.level===b.level&&a.cap===b.cap;
 const record=(c,status)=>{data[c.name]={...c,status,updated:new Date().toISOString()};save();log.info("LEVEL90 "+JSON.stringify(data[c.name]));};
 const slots=[[489,400],[615,400],...[555,712,866].flatMap(y=>[100,230,360,489,615].map(x=>[x,y])).slice(0,11)];
 async function open(){
 await sleep(4800);
 for(let attempt=0;attempt<3;attempt++){
 await genshin.returnMainUi();await sleep(1700);keyPress("C");await sleep(3000);
 snap("start"+attempt);
 const f=captureGameRegion();
 try{
   const s=f.width/1920,a=f.findMulti(RecognitionObject.ocr(...[1380,90,530,430].map(x=>Math.round(x*s))));
   let t="";for(let j=0;j<a.count;j++)t+=a[j].text;
   log.info("CHECK_PAGE "+t);
   if(/等级|元素精通|生命值上限/.test(t))break;
   if(attempt===2)return;
 }finally{f.dispose();}
 }
 click(68,1012);await sleep(1200);
 return bottom(6);
 }
 async function bottom(passes){
 if(!grid())return false;
 for(let k=1;k<=passes;k++){
    moveMouseTo(422,870);await sleep(150);leftButtonDown();
    try{await sleep(100);for(let d=0;d<590;d+=10){moveMouseBy(0,-10);await sleep(10);}await sleep(240);}
    finally{leftButtonUp();}
    await sleep(800);if(!grid()){snap("missing-grid");return false;}
 }
 snap("bottom");return grid();
 }
 async function select(i){
   if(!grid())return null;
   click(...slots[i]);await sleep(1200);
   const a=getStatus();if(!a){snap("unknown"+i);log.info("LEVEL90_UNKNOWN "+inspect(1390,98,510,330));}await sleep(280);
   return same(a,getStatus())?a:null;
 }
 const unsafe=t=>/购买|兑换|原石|无主的|命星|命座|星辉|不足|缺少|转化|溢出|天赋|武器突破|武器强化/.test(t);
 function readCosts(required){
   if(required.length!==4)return null;
   return required.map((need,i)=>{
     const x=1340+115*i;
     const votes=[];
     for(const pad of [0,3,6]){
       const t=inspect(x-49-pad,913-pad,98+2*pad,25+2*pad).replace(/\s/g,"");
       const m=/^(\d{1,5})[\/／](\d+)$/.exec(t);
       if(!m||+m[2]!==need)continue;
       if(votes.includes(+m[1]))return [+m[1],need];
       votes.push(+m[1]);
     }
     return null;
   });
 }
 async function advance(c){
   if(!c||c.level>=90||c.cap>90||!same(c,getStatus()))return false;
   const up=c.level<c.cap;
   if(!inspect(1360,944,545,130,up?/^升级$/:/^突破$/))return false;
   await sleep(1600);
   const title=up?/角色升级|角色等级提升|[\/／!！]\s*升级/:/角色突破|[\/／!！]\s*突破/;
   let t=inspect();
   snap("before-"+c.name);
   log.info("LEVEL90_PAGE "+c.name+" "+t);
   if(!title.test(t)||unsafe(t))return false;
   let quick=false;
   if(up){
     quick=t.includes("快捷放入")&&t.includes("升级材料")&&t.includes(c.name);
     if(!/经验|升级材料/.test(t)||!inspect(0,0,1920,1080,/^(快捷放入|自动放入|自动添加|一键放入|一键添加|自动选择)$/))return false;
     await sleep(1000);t=inspect();snap("filled-"+c.name);
     log.info("LEVEL90_FILLED "+t);
     if(!title.test(t)||unsafe(t)||!/消耗|所需摩拉|需要/.test(t)||!/经验|升级材料/.test(t))return false;
     if(quick&&(!t.includes(c.name)||!t.includes("使用数量")||!t.includes("快捷放入")))return false;
   }else{
     const line=t.split("所需材料").pop().split("需要")[0];
     let costs=[...line.matchAll(/([0-9]+)\s*[\/／]\s*([0-9]+)/g)].map(m=>[+m[1],+m[2]]);
     const required={20:[1,3,3],40:[3,2,10,15],50:[6,4,20,12],60:[3,8,30,18],70:[6,12,45,12],80:[6,20,60,24]}[c.cap];
     if(!required||!t.includes("材料"))return false;
     if(t.includes("所需材料")){
       const cells=readCosts(required);
       if(cells&&cells.every(Boolean)){
         if(costs.some(([n,v])=>!cells.some(([a,b])=>a===n&&b===v)))return false;
         costs=cells;
       }
       data[c.name].materials=costs;save();
       log.info("LEVEL90_COST "+c.name+" "+JSON.stringify({cells,costs}));
       if(costs.length!==required.length||costs.some(([n,v])=>n<v))return false;
     }
     const valid=costs.filter(([n,v])=>v>0&&n>=v);
     for(const need of required){
       const idx=valid.findIndex(([n,v])=>v===need);
       if(idx<0)return false;
       valid.splice(idx,1);
     }
   }
   const fresh=inspect();
   if(!title.test(fresh)||unsafe(fresh))return false;
   if(quick&&(!fresh.includes(c.name)||!fresh.includes("升级材料")||!fresh.includes("快捷放入")))return false;
   if(fresh!==t&&!quick) {
     if(up)return false;
     const normalized=fresh.replace(/\s/g,"").replace(/／/g,"/");
     if(!normalized.includes(c.name)||!normalized.includes("所需材料"))return false;
     const next={40:50,50:60,60:70,70:80,80:90}[c.cap];
     if(!normalized.includes("等级"+c.level+"/"+c.cap)&&!normalized.includes("等级上限开放至"+next+"级"))return false;
     const pairs=data[c.name].materials;
     if(!pairs||pairs.length!==4)return false;
     const again=readCosts(pairs.map(p=>p[1]));
     const reread=normalized.split("所需材料").pop().split("需要")[0];
     const sameRow=fresh.split("所需材料").pop().split("需要")[0].match(/\d+[\/／]\d+/g)||[];
     if(!reread||!pairs.every(([held,need],i)=>again[i]?again[i][0]===held&&again[i][1]===need:sameRow.some(x=>x.replace("／","/")===held+"/"+need)))return false;
   }
   if(!inspect(quick?1510:1080,quick?960:850,quick?400:840,quick?115:230,up?/^升级$/:/^突破$/)){
     log.warn("LEVEL90_BUTTON "+inspect(1500,953,390,110));
     if(up||!inspect(1500,953,390,110,/^突破$/))return false;
   }
   await sleep(2800);
   snap("result-"+c.name);
   let r=inspect();log.info("LEVEL90_RESULT "+c.name+" "+r);
   if(up&&quick){
     const modal=inspect(530,245,860,560);
     if(/经验/.test(modal)&&/溢出|超过|超出/.test(modal)&&/升级/.test(modal)&&!/原石|购买|兑换|不足|转化|命星/.test(modal)&&inspect(970,560,460,290,/^(确认|确定|继续升级)$/)){
       await sleep(2400);snap("confirmed-"+c.name);r=inspect();log.info("LEVEL90_CONFIRMED "+r);
     }
   }
   if(/升级成功|突破成功|点击空白|突破完成|等级上限提升/.test(r)&&!/原石|购买|兑换|转化/.test(r)){click(940,945);await sleep(1400);}
   if(!getStatus()&&/基础生命值|等级上限开放|等级上限已/.test(inspect())){
     keyPress("ESCAPE");await sleep(1200);
   }
   const after=getStatus();
   if(after&&after.name===c.name&&after.level<=90&&after.cap<=90&&(after.cap>c.cap||after.level>c.level)){
     record(after,after.level===90?"完成":"已提升");return true;
   }
   record(c,"等待复核");return false;
 }
 async function checkGems(){
   const c=data["鹿野院平藏"];
   if(!c||c.level!==80||c.cap!==80)return;
   const gems=["自在松石碎屑","自在松石断片","自在松石块","自在松石"];
   const check=new CountInventoryItemParam();
   for(const g of gems)check.ItemNames.Add(g);
   check.StopByItemSort=false;
   const items=await dispatcher.RunCountInventoryItemTask(check);
   const amounts=gems.map(g=>items&&Number.isInteger(items[g])&&items[g]>=0?items[g]:null);
   const possible=Math.floor(amounts.reduce((n,v,i)=>n+(v||0)*Math.pow(3,i),0)/27);
   c.gems={names:gems,amounts,confirmedEquivalent:possible};
   save();log.info("LEVEL90_GEMS "+JSON.stringify(c.gems));
   file.writeTextSync("gem-stock.json",JSON.stringify({...c.gems,updated:new Date().toISOString()}),false);
   if(amounts.includes(null)){
     await genshin.returnMainUi();await sleep(900);keyPress("B");await sleep(1800);
     if(/武器|圣遗物|道具|材料|食物|任务|摆设|贵重物品|养成/.test(inspect(0,0,460,125))){
       click(768,75);await sleep(1000);
       for(let k=0;k<5;k++){
         snap("materials"+k);
         moveMouseTo(1070,800);await sleep(120);leftButtonDown();
         try{await sleep(120);for(let j=0;j<53;j++){moveMouseBy(0,-10);await sleep(10);}await sleep(220);}
         finally{leftButtonUp();}
         await sleep(650);
       }
     }
     await genshin.returnMainUi();
   }
 }
 async function collect(){
   const c=data["鹿野院平藏"];
   if(!c||c.level!==80||c.cap!==80||Date.now()-Date.parse(c.updated)>1800000)return;
   const mark=JSON.parse(file.readTextSync("beetles.json").replace(/^\uFEFF/,""));
   if(mark.next>Date.now())return;
   const stock=async()=>{
     const p=new CountInventoryItemParam();p.ItemNames.Add("鬼兜虫");p.StopByItemSort=false;
     const counts=await dispatcher.RunCountInventoryItemTask(p);
     const n=counts&&counts["鬼兜虫"];
     log.info("LEVEL90 鬼兜虫="+n);
     return Number.isInteger(n)&&n>=0?n:null;
   };
   let n=await stock();if(n===null||n>=60)return;
   for(let i=1;i<=14&&n<60;i++){
     const r=JSON.parse(file.readTextSync("route"+i+".json").replace(/^\uFEFF/,""));
     if(r.info.type!=="collect"||!r.info.name.includes("鬼兜虫")||r.positions.some(v=>v.action&&v.action!=="stop_flying"))continue;
     dispatcher.addTimer(new RealtimeTimer("AutoPick"));
     try{await pathingScript.run(JSON.stringify(r));await sleep(1000);}
     finally{dispatcher.clearAllTriggers();}
     if(i%4===0||i===14||n>=52){n=await stock();if(n===null)return;}
   }
   file.writeTextSync("beetles.json",JSON.stringify({n,next:Date.now()+48*3600000}),false);
   await genshin.returnMainUi();
   await genshin.tpToStatueOfTheSeven();await sleep(6000);
 }
 async function jade(scale=false,horn=false){
   const c=data[horn?"欧洛伦":scale?"伊安珊":"蓝砚"];
   const target=c&&c.level===c.cap&&({40:10,50:20,60:30,70:45,80:60})[c.cap];
   if(!target)return false;
   const item=horn?"微光角菌":scale?"琉鳞石":"清水玉",prefix=horn?"horn":scale?"scale":"jade";
   const actions=horn?["stop_flying"]:scale?["force_tp","combat_script"]:["mining","stop_flying"];
   let mark={};
   try{mark=JSON.parse(file.readTextSync(prefix+".json").replace(/^\uFEFF/,""));}catch(e){}
   if(mark.next>Date.now())return false;
   const stock=async()=>{
     await genshin.returnMainUi();
     const p=new CountInventoryItemParam();p.ItemNames.Add(item);p.StopByItemSort=false;
     const bag=await dispatcher.RunCountInventoryItemTask(p);
     const n=bag&&bag[item];
     log.info("LEVEL90_JADE "+item+"="+n+" target="+target);
     return Number.isInteger(n)&&n>=0?n:null;
   };
   let n=await stock();
   if(n===null||n>=target)return false;
   let started=false;
   try{
     for(let i=1;i<=(horn?3:scale?2:7)&&n<target;i++){
       const route=JSON.parse(file.readTextSync(prefix+i+".json").replace(/^\uFEFF/,""));
       if(route.info.type!=="collect"||!route.info.name.includes(item)||
          route.positions.some(v=>v.action&&!actions.includes(v.action)))continue;
       dispatcher.addTimer(new RealtimeTimer("AutoPick"));
       started=true;
       log.info("LEVEL90_ROUTE "+route.info.name);
       try{await pathingScript.run(JSON.stringify(route));await sleep(1300);}
       finally{dispatcher.clearAllTriggers();}
       n=await stock();if(n===null)break;
     }
     file.writeTextSync(prefix+".json",JSON.stringify({n,next:Date.now()+48*3600000}),false);
   }finally{
     if(started){await genshin.returnMainUi();await genshin.tpToStatueOfTheSeven();await sleep(6500);}
   }
   return started;
 }
    function readText(cap,x,y,w,h) {
        const s=cap.width/1920;
        const list=cap.findMulti(RecognitionObject.ocr(...[x,y,w,h].map(v=>Math.round(v*s))));
        let text="";
        for(let i=0;i<list.count;i++) text+=list[i].text;
        return text.replace(/\s/g,"");
    }
    async function returnStep(keys,ms) {
        try {
            for(const k of keys) keyDown(k);
            await sleep(ms);
        } finally { for(const k of keys) keyUp(k); }
    }
    // Called only after native navigation has released its keys. Never restart the fight.
    async function closeRewardResult() {
        let clicks=0;
        for(let i=0;i<28;i++) {
            await sleep(450);
            const cap=captureGameRegion();
            let footer,heading;
            try {
                footer=readText(cap,580,845,760,210);
                heading=readText(cap,550,100,820,345);
            } finally {cap.dispose();}
            if(/点击空白|空白区域|区域继续/.test(footer) ||
                (i>=5 && /获得奖励|获得物品/.test(heading))) {
                if(clicks<4) {
                    click(960,975);
                    clicks++;
                    log.info("BOSS_REWARD_CLOSE 点击空白区域继续");
                    await sleep(750);
                }
                continue;
            }
            try {
                // BetterGI rejects minimap queries outside the main HUD.
                if(genshin.getPositionFromMap()) {
                    log.info("BOSS_REWARD_CLOSED 已回到主界面");
                    return;
                }
            } catch(e) {if(!/主界面|小地图|坐标/.test(String(e))) throw e;}
        }
        throw Error("未确认奖励界面关闭，暂不打开背包");
    }
    async function findFlower(arena) {
        const icon=flowerIcon(), f=file.readImageMatSync("F.png");
        const until=Date.now()+55000;
        let lastShot=0;
        let presses=0, lastPress=0, aligned=0, steps=0;
        while(Date.now()<until) {
            await sleep(400);
            const frame=captureGameRegion();
            let walk=false;
            try {
                const s=frame.width/1920;
                const roi=(...a)=>a.map(v=>Math.round(v*s));
                
                if(Date.now()-lastShot>4000){file.writeImageSync("flower-live.png",frame.srcMat);lastShot=Date.now();}
                if(barVisible(frame))return false;
                {
                    const panel=frame.findMulti(RecognitionObject.ocr(...roi(700,660,540,230)));
                    let use;
                    for(let i=0;i<panel.count;i++) {
                        const txt=String(panel[i].text).replace(/\s/g,"");
                        if(/补充|脆弱树脂|须臾树脂|原石/.test(txt)) return false;
                        if(txt==="使用原粹树脂") use=panel[i];
                    }
                    if(use) {
                        use.click();
                        log.info("ONCE_RESIN 已点击使用原粹树脂，等待背包确认");
                        await sleep(1500);
                        await closeRewardResult();
                        return true;
                    }
                    if(presses && Date.now()-lastPress<2000) continue;
                    if(presses>=2) return false;
                }
                let pos;
                try {pos=genshin.getPositionFromMap();}
                catch(e) {if(/主界面|小地图|坐标/.test(String(e))) continue;throw e;}
                if(!pos||!arena.position())return false;
                const label=readText(frame,1120,260,510,550);
                if(/接触征讨之花/.test(label) && !/挑战|补充|使用/.test(label) &&
                    frame.find(RecognitionObject.templateMatch(f,...roi(1060,260,190,550))).isExist()) {
                    keyPress("F");
                    log.info("ONCE_FLOWER 接触征讨之花 F");
                    presses++;
                    lastPress=Date.now();
                    continue;
                }
                if(presses) continue;
                const ro=RecognitionObject.templateMatch(icon,...roi(260,100,1400,780));
                ro.threshold=Date.now()>until-25000?0.73:0.80;
                const box=frame.find(ro);
                const dx=box.isExist() ? (box.x+box.width/2)/s-960 : NaN;
                if(Number.isFinite(dx) && box.y>frame.height/2) {
                    aligned=0;
                    moveMouseBy(0,Math.round(frame.height/2));
                    await sleep(150);
                    moveMouseBy(Math.round(frame.width/2),0);
                } else if(!Number.isFinite(dx) || Math.abs(dx)>90) {
                    aligned=0;
                    moveMouseBy(Number.isFinite(dx)?Math.round(Math.max(-200,Math.min(200,dx))):160,0);
                } else if(++aligned>=2 && steps<18) walk=true;
            } finally {frame.dispose();}
            if(walk) {
                const pos=arena.position();
                if(!pos||pos.d>=13)return false;
                steps++; await returnStep("W",280);
            }
        }
        return false;
    }
    function flowerIcon(){return file.readImageMatSync("box.png");}
 function barVisible(frame){
   const s=frame.width/1920;
   for(const x of [725,739,780]){
     const patch=frame.srcMat.SubMat(Math.round(84*s),Math.round(91*s),Math.round(x*s),Math.round((x+4)*s));
     try{
       const c=patch.Mean(null);
       if(c.Val2>225&&Math.abs(c.Val1-90)<26&&Math.abs(c.Val0-90)<26)return true;
     }finally{patch.Dispose();}
   }
   return false;
 }
 // BetterGI AutoBossRoutes.json uses the last approach point for repositioning.
 function arenaGuard(name){
   const center=({"深邃摹结株":[9328.75,-1281.68],"秘源机兵·构型械":[8335.36,-2738.89],"隐山猊兽":[2221.53,1408.24]})[name];
   if(!center)throw Error("未配置首领场地 "+name);
   let prev=null,lastStep=null,returning=false,next=Date.now()+8000,away=0,lost=0;
   function position(){
     try{
       const p=genshin.getPositionFromMap("Teyvat",0);
       if(!p)return null;
       const x=(p.X??p.x)-center[0],y=(p.Y??p.y)-center[1],d=Math.hypot(x,y);
       return d<=40?{x,y,d,t:Date.now()}:null;
     }catch(e){if(/取消|cancel/i.test(String(e)))throw e;return null;}
   }
   async function tick(active){
     const pos=position();
     if(!pos){
       prev=null;lastStep=null;
       if(++lost>=10)throw Error("连续定位失败，停止追击");
       return;
     }
     lost=0;
     const stable=prev&&pos.t-prev.t<2400&&Math.hypot(pos.x-prev.x,pos.y-prev.y)<6;
     prev=pos;
     if(!stable)return;
     if(lastStep!==null){
       away=pos.d>lastStep+0.6?away+1:0;
       lastStep=null;
       if(away>=2){
         if(pos.d>=14)throw Error("回中方向不可靠，停止追击");
         returning=false;away=0;prev=null;next=pos.t+4000;
         log.info("BOSS_CENTER 暂停移动，重新定位");return;
       }
     }
     if(pos.d<=3){returning=false;next=pos.t+8000;away=0;return;}
     if(pos.d>=9||pos.t>=next) returning=true;
     if(!returning||!active())return;
     const yaw=genshin.getCameraOrientation();
     if(!Number.isFinite(yaw)||yaw<0||yaw>360)return;
     const degrees=Math.atan2(pos.y,pos.x)*180/Math.PI;
     const keys=["W","WD","D","SD","S","SA","A","WA"][Math.round(((degrees-yaw)%360+360)%360/45)%8];
     if(!active())return;
     lastStep=pos.d;
     log.info("BOSS_CENTER "+name+" d="+pos.d.toFixed(1)+" "+keys);
     await returnStep(keys,pos.d>=9?490:260);
   }
   return {position,tick,reset(){prev=null;lastStep=null;away=0;lost=0;}};
 }
 async function watchBoss(p){
   const arena=arenaGuard(p.BossName);
   let outside=0;
   const ct=dispatcher.GetLinkedCancellationTokenSource();
   let finished=false,err,visible=0,missing=0,seen=false,flower=false,last=0;
   const pending=dispatcher.RunAutoBossTask(p,ct.Token).then(()=>{finished=true;},e=>{finished=true;err=e;});
   try{
     while(!finished){
       await sleep(650);if(finished)break;
       const frame=captureGameRegion();
       try{
         if(Date.now()-last>10000){file.writeImageSync("boss-live.png",frame.srcMat);last=Date.now();}
         if(barVisible(frame)){
           outside=0;
           missing=0;
           if(!seen&&++visible>=2&&/秘源机兵|构型械|隐山|猊兽|深邃|摹结株/.test(readText(frame,590,0,740,100))){
             seen=true;log.info("BOSS_BAR_LOCK "+p.BossName);
           }
           if(seen)await arena.tick(()=>!finished);
           continue;
         }
         arena.reset();visible=0;if(!seen)continue;
         if(/复苏|复活|七天神像|使用原粹树脂|获得奖励/.test(readText(frame,540,170,840,680))){
           seen=false;missing=0;continue;
         }
         if(!arena.position()){
           missing=0;
           if(++outside>=5)throw Error("离开场地或角色倒下，返回神像后复查");
           continue;
         }
         outside=0;
         if(!/Lv|等级|秘源机兵|构型械|隐山|猊兽|深邃|摹结株/i.test(readText(frame,590,0,740,100))&&
            /\d{3,}/.test(readText(frame,800,982,380,64))){
           if(++missing>=3){flower=true;log.info("BOSS_BAR_GONE 停止攻击，寻找征讨之花");break;}
         }else missing=0;
       }finally{frame.dispose();}
     }
   }finally{if(!finished)ct.Cancel();await pending;ct.Dispose();}
   if(flower){await sleep(400);await findFlower(arena);}
   else if(err)throw err;
 }
 async function farmGaze(core=false,limit=2,suanni=false){
   const material=suanni?"凝云鳞甲":core?"秘刻金纹的源核":"深邃纠缠的凝视";
   const boss=suanni?"隐山猊兽":core?"秘源机兵·构型械":"深邃摹结株";
   const goal=suanni?12:core?38:4;
   const count=async()=>{
     await genshin.returnMainUi();
     const p=new CountInventoryItemParam(),item=material;
     p.ItemNames.Add(item);p.StopByItemSort=false;
     const bag=await dispatcher.RunCountInventoryItemTask(p);
     const n=bag&&bag[item];log.info("GAZE_COUNT "+n);return n;
   };
   const resin=async()=>{
     await genshin.returnMainUi();keyPress("M");await sleep(1900);
     try{
       let last=-1;
       for(let j=0;j<6;j++){
         const m=inspect(1200,20,640,65).replace(/\s/g,"").match(/(?:^|\D)(\d{1,3})[\/／]200(?!\d)/);
         if(m&&+m[1]===last&&last<=200)return last;
         last=m?+m[1]:-1;await sleep(400);
       }
       return -1;
     }finally{await genshin.returnMainUi();}
   };
   let before=await resin();log.info("GAZE_RESIN "+before);
   if(before<40)return;
   if(core||suanni)limit=Math.min(limit,Math.max(0,Math.floor((before-80)/40)));
   if(!limit)return;
   let n=await count();
   if(n>=goal)return;
   let retries=0;
   for(let i=0;i<limit&&before>=40;i++){
     const p=new AutoBossParam();
     p.BossName=boss;p.TeamName="秘境";p.CombatStrategyPath="E:/BetterGI/User/AutoFight/培养首领护盾.json";
     p.SpecifyRunCount=true;p.RunCount=1;p.UseTransientResin=false;p.UseFragileResin=false;
     p.RewardRecognitionEnabled=true;p.ReviveRetryCount=0;p.Timeout=240;
     if(p.UseTransientResin!==false||p.UseFragileResin!==false||p.RunCount!==1)return;
     try{await watchBoss(p);}catch(err){if(/取消|cancel/i.test(String(err)))throw err;log.warn("BOSS_RECHECK "+String(err));}
     const after=await resin();log.info("GAZE_AFTER "+after);
     if(after>=before&&retries++<2){
       await genshin.returnMainUi();await genshin.tpToStatueOfTheSeven();await sleep(6000);
       before=after;i--;continue;
     }
     if(after<0||before-after<36)break;
     before=after;n=await count();
     if(!Number.isInteger(n)||n<=0||n>=goal)break;
   }
   await genshin.returnMainUi();await genshin.tpToStatueOfTheSeven();await sleep(6200);
 }
 async function run(){
   let focus=false;
   try{focus=file.readTextSync("focus.txt").trim();}catch(e){}
   if(/^猊兽[123]$/.test(focus)){
     file.writeTextSync("focus.txt","all",false);
     await farmGaze(false,+focus.slice(-1),true);return;
   }
   if(focus==="材料120"){
     file.writeTextSync("focus.txt","all",false);
     await farmGaze(true,2);await farmGaze(false,1,true);return;
   }
   if(/^源核[12]$/.test(focus)){
     file.writeTextSync("focus.txt","all",false);
     await farmGaze(true,Number(focus.slice(-1)));return;
   }
   const gaze=focus==="伊安珊-凝视";
   if(gaze)focus="伊安珊";
   if(["蓝砚","伊安珊","鹿野院平藏","欧洛伦"].includes(focus)){
     file.writeTextSync("focus.txt","all",false);
     if(gaze&&data["伊安珊"].level===50&&data["伊安珊"].cap===50)await farmGaze();
     if(focus==="伊安珊")await jade(true);
     if(focus==="欧洛伦")await jade(false,true);
     if(!await open())return;
     for(const slot of (focus==="鹿野院平藏"?[0,0,1,2,3,4]:focus==="欧洛伦"?[1,1,0,2,3,4]:focus==="伊安珊"?[10,10,9,8,7,6,5,4,3,2,1,0]:[4,4,3,5,2,6,1,7,0,8,9,10])){
       const c=await select(slot);
       if(!c||c.name!==focus)continue;
       keyPress("ESCAPE");await sleep(1300);
       snap("focus-status");
       log.info("FOCUS_STATUS "+inspect(1380,90,530,390)+" "+inspect(1350,940,560,140));
       if(!same(c,getStatus())||grid())return;
       record(c,"单独复核");
       for(let j=0;j<3;j++){
         const current=getStatus();
         if(!current||current.name!==c.name||current.level>=90)break;
         if(!await advance(current))break;
       }
       snap("last-"+focus);log.info("LEVEL90_LAST "+inspect());return;
     }
     return;
   }
   let checked=0;
   try{checked=Date.parse(JSON.parse(file.readTextSync("gem-stock.json").replace(/^\uFEFF/,"")).updated)||0;}catch(e){}
   if(Date.now()-checked>3600000)try{await checkGems();}catch(e){if(/取消|cancel/i.test(String(e)))throw e;log.warn("GEMS_ERROR "+String(e));}
   let mined=false;
   try{mined=await jade();}catch(e){if(/取消|cancel/i.test(String(e)))throw e;log.warn("JADE_ERROR "+String(e));}
   try{await jade(true);}catch(e){if(/取消|cancel/i.test(String(e)))throw e;log.warn("SCALE_ERROR "+String(e));}
   if(!await open())return;
   const seen=new Set();
   const order=slots.map((_,i)=>i);
   if(mined)order.unshift(...order.splice(4,1));
   for(const i of order){
     if(!grid()&&!await open())break;
     let c=await select(i);
     if(!c||seen.has(c.name)||c.level>=90){
       await bottom(3);c=await select(i);
     }
     if(!c||c.level>=90||seen.has(c.name))continue;
     seen.add(c.name);
     const prior=data[c.name];
     if(mined&&c.name!=="蓝砚"&&same(prior,c)&&prior.materials&&prior.materials.some(([n,v])=>n<v)&&Date.now()-Date.parse(prior.updated)<1800000)continue;
     record(c,"已确认等级");
     keyPress("ESCAPE");await sleep(1000);
     if(!same(c,getStatus())||grid()){snap("miss-"+i);continue;}
     if(!/^[一-龥]+$/.test(c.name)){
       snap("custom-"+i);record(c,"特殊培养界面待核实");
       click(68,1012);await sleep(1200);await bottom(2);continue;
     }
     record(c,"等待材料或界面核对");
     let current=c;
     for(let stage=0;stage<12&&current&&current.level<90;stage++){
       if(!await advance(current))break;
       const next=getStatus();
       if(!next||next.name!==c.name||same(current,next))break;
       current=next;
     }
     if(!getStatus()){keyPress("ESCAPE");await sleep(1100);}
     if(getStatus()){click(68,1012);await sleep(1100);await bottom(2);}
     if(!grid())await genshin.returnMainUi();
   }
   log.info("LEVEL90_SCAN "+[...seen].join("，"));
   await genshin.returnMainUi();
   await collect();
 }
 try{await run();}finally{await genshin.returnMainUi();}
})();


