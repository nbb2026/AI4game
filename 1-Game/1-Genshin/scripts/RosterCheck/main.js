(async()=>{
 setGameMetrics(1920,1080,1);
 await genshin.returnMainUi();
 await sleep(2000);
 for(const i of [2,3,4,1]){
   keyPress(String(i)); await sleep(1700);
   keyPress("C"); await sleep(2400);
   const f=captureGameRegion();
   try {
     file.writeImageSync("slot"+i+".png",f.srcMat);
     const s=f.width/1920, a=f.findMulti(RecognitionObject.ocr(...[1380,90,530,390].map(x=>Math.round(x*s))));
     let t="";for(let j=0;j<a.count;j++)t+=a[j].text+" ";
     log.info("ROSTER "+i+" "+t);
     if(!/等级|基础属性|生命值|元素精通/.test(t)) break;
   }finally{f.dispose();}
   if(i===1){
     click(68,1012); await sleep(1200);
     const grid=captureGameRegion();
     try{file.writeImageSync("grid.png",grid.srcMat);}finally{grid.dispose();}
   }
   await genshin.returnMainUi(); await sleep(1200);
 }
 await genshin.returnMainUi();
})();
