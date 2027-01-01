// Uses local image templates from babalae/bettergi-scripts-list, 背包材料统计.
// Stock gate and five starconch paths. No crafting.
(async function(){
    setGameMetrics(1920,1080,1);

    const tab5=["星螺"];
    const mats={},results={};
    function match(cap,name,x,y,w,h,t) {
        if (!mats[name]) mats[name]=file.readImageMatSync(name+".png");
        const ro=RecognitionObject.TemplateMatch(mats[name],x,y,w,h);
        ro.threshold=t;
        const r=cap.find(ro);
        return r.isExist()?{x:r.x,y:r.y}:null;
    }
    function bag(c){return match(c,"Bagpack",48,18,65,70,0.79);}
    function inBag(){
        const c=captureGameRegion();
        try{return !!bag(c);}finally{c.dispose();}
    }
    function count(c,r,name) {
        let votes={};
        for(const pad of [1,4,2,0,6]){
            const ro=RecognitionObject.ocr(r.x-pad,r.y+97-pad,66+pad*2,22+pad*2);
            ro.threshold=0.75;
            const arr=c.findMulti(ro);
            if(arr.count!==1)continue;
            const value=String(arr[0].text).replace(/[\s,，]/g,"");
            if(!/^[1-9]\d{0,4}$/.test(value))continue;
            votes[value]=(votes[value]||0)+1;
            if(votes[value]>=2) return Number(value);
        }
        log.info("BAG_UNCERTAIN "+name+" "+JSON.stringify(votes));
        return null;
    }
    async function drag(x,y,distance){
        moveMouseTo(x,y);await sleep(120);
        leftButtonDown();
        try{
            await sleep(100);
            for(let j=0;j<distance;j+=10){moveMouseBy(0,-10);await sleep(9);}
            await sleep(140);
        }finally{leftButtonUp();}
        await sleep(520);
    }
    async function scan(x,items,limit){
        if(!inBag())throw Error("Backpack not visible");
        click(x,75);
        await sleep(850);
        if(!inBag())throw Error("Tab not visible");
        await drag(1288,124,0);
        for(let page=1;page<=limit;page++){
            moveMouseTo(1360,170);await sleep(120);
            const c=captureGameRegion();
            try{
                if(!bag(c))throw Error("Backpack lost");
                log.info("BAG_PAGE "+x+" "+page);
                for(const name of items){
                    if(results[name]!==undefined)continue;
                    const r=match(c,name,108,120,1160,735,0.82);
                    if(!r || r.y>823)continue;
                    const n=count(c,r,name);
                    if(n!==null){results[name]=n;log.info("BAG_COUNT "+name+"="+n);}
                }
            }finally{c.dispose();}
            if(items.every(k=>results[k]!==undefined))break;
            if(page<limit)await drag(1050,780,540);
        }
    }
    const TARGET=168;
    const stateFile="state.json";
    const day=new Date();
    const dateKey=Date.UTC(day.getFullYear(),day.getMonth(),day.getDate())/86400000;
    const state=JSON.parse(file.readTextSync(stateFile).replace(/^\uFEFF/,""));
    function save(){
        if(file.writeTextSync(stateFile,JSON.stringify(state),false)===false)
            throw Error("无法保存星螺采集状态");
    }
    if(!Number.isInteger(state.nextDay)||!Number.isInteger(state.count))throw Error("星螺记录无效");
    if(state.done || state.count>=TARGET){log.info("星螺已达标，停止采集");return;}
    const hour=3600000;
    if(dateKey<state.nextDay || Date.now()<(state.readyAt||0)){
        log.info("星螺未到采集时间，跳过 nextDay="+state.nextDay+" readyAt="+state.readyAt);
        return;
    }
    async function inventory(){
        delete results["星螺"];
        await genshin.returnMainUi();
        keyPress("B");await sleep(1600);
        try{await scan(960,tab5,12);}
        finally{if(inBag()){keyPress("ESCAPE");await sleep(1000);}}
        const n=results["星螺"];
        if(!Number.isInteger(n))throw Error("星螺库存未读到，暂停采集");
        state.count=n;
        if(n>=TARGET)state.done=true;
        save();
        log.info("STARCONCH_STOCK="+n);
        return n;
    }
    let n=await inventory();
    if(n>=TARGET)return;
    const paths=JSON.parse(file.readTextSync("routes.json").replace(/^\uFEFF/,""));
    // Prefer the largest route within the remaining amount, then the shortest one.
    const before=n;
    let failed=false;
    while(paths.length && n<TARGET){
        const need=TARGET-n;
        paths.sort((a,b)=>b.expected-a.expected);
        let idx=paths.findIndex(p=>p.expected<=need);
        if(idx<0)idx=paths.length-1;
        const route=paths.splice(idx,1)[0];
        const data=JSON.parse(file.readTextSync(route.path).replace(/^\uFEFF/,""));
        if(data.info.name.indexOf("星螺")<0 || data.positions.some(p=>p.action && p.action!=="stop_flying"))
            throw Error("非星螺采集路线");
        // With less than a full route remaining, split into short stages and recheck.
        let start=0;
        while(start<data.positions.length && n<TARGET){
            const left=TARGET-n;
            const end=left>=route.expected ? data.positions.length :
                Math.min(data.positions.length,start===0?2+left:start+left);
            const part={info:data.info,positions:data.positions.slice(start,end)};
            log.info("星螺采集 "+data.info.name+" "+start+"-"+end);
            dispatcher.addTimer(new RealtimeTimer("AutoPick"));
            let ok;
            try{ok=await pathingScript.run(JSON.stringify(part));await sleep(900);}
            finally{dispatcher.clearAllTriggers();}
            n=await inventory();
            if(ok===false){failed=true;log.warn("星螺路线未完成");break;}
            start=end;
        }
    }
    const gain=n-before;
    if(state.done)log.info("星螺已达标，停止采集");
    else if(gain>1) {
        // Use the end of the last route so even its final pickup has respawned.
        state.nextDay=dateKey+2;
        state.readyAt=Date.now()+46*hour+5*60000;
    } else {
        state.nextDay=dateKey;
        state.readyAt=Date.now()+2*hour;
        log.warn("星螺采集异常，保留补跑机会");
    }
    save();
    log.info("STARCONCH_GAIN="+gain+" stock="+n+" incomplete="+failed);
})();
