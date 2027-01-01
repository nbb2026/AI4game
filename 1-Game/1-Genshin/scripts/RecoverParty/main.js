(async()=>{
 setGameMetrics(1920,1080,1);
 function inspect(label){
   const f=captureGameRegion();
   try{
     file.writeImageSync(label+".png",f.srcMat);
     const s=f.width/1920;
     function ocr(...rect){
       const boxes=f.findMulti(RecognitionObject.ocr(...rect.map(x=>Math.round(x*s))));
       let text="";for(let i=0;i<boxes.count;i++)text+=boxes[i].text;
       return text.replace(/[\s,，]/g,"");
     }
     const pop=ocr(580,215,770,275);
     let hp="",match=null;
     for(const rect of [[799,982,385,64],[862,990,220,47],[830,999,275,33]]){
       hp=ocr(...rect);match=hp.match(/(\d{3,6})[\/／](\d{3,6})/);
       if(match)break;
     }
     return {hp,revive:/复苏|复活|恢复道具/.test(pop),full:match?match[1]===match[2]:null};
   }finally{f.dispose();}
 }
 await genshin.returnMainUi();await sleep(1000);
 log.info("RECOVER_BEFORE "+JSON.stringify(inspect("before")));
 let results={};
 for(let attempt=1;attempt<=2;attempt++){
   await genshin.returnMainUi();
   await genshin.tpToStatueOfTheSeven();
   await sleep(6200);
   let retry=false;
   for(const slot of [2,3,4,1]){
     keyPress(String(slot));await sleep(1800);
     let value=inspect("after"+slot);
     if(!value.revive&&value.full!==true){await sleep(1400);value=inspect("after"+slot);}
     log.info("RECOVER_SLOT "+slot+" "+JSON.stringify(value));
     results[slot]=value;
     if(value.revive){keyPress("ESCAPE");await sleep(900);retry=true;}
   }
   const bars=Object.values(results);
   const confirmed=bars.every(b=>b.full&&!b.revive)&&new Set(bars.map(b=>b.hp)).size===4;
   file.writeTextSync("last.json",JSON.stringify({time:new Date().toISOString(),results,confirmed}),false);
   if(!confirmed)log.warn("RECOVER_VERIFY 部分队员生命值无法确认，请查看 after 截图");
   if(!retry)break;
 }
 await genshin.returnMainUi();
})();
