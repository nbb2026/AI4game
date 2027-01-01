// Uses local image templates from babalae/bettergi-scripts-list, 背包材料统计.
// Read-only inventory scan. Only tab selection and scrolling; no use/crafting.
(async function(){
    setGameMetrics(1920,1080,1);
    const tab3=["新兵的徽记","士官的徽记","尉官的徽记","大英雄的经验","冒险家的经验","流浪者的经验","涤净青金碎屑","涤净青金断片","涤净青金块","涤净青金","净水之心"];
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
    await genshin.returnMainUi();
    keyPress("B");await sleep(1600);
    try{
        await scan(768,tab3,16);
        await scan(960,tab5,12);
    } finally {
        log.info("BAG_RESULT "+JSON.stringify(results));
        if(inBag()){keyPress("ESCAPE");await sleep(900);}
    }
})();
