// Reads the Primogem and Intertwined Fate counts from the Wish screen (F3) and logs
// "PRIMOGEMS=<number>" and "INTERTWINED_FATE=<number>".
// The desktop widget on the Mac picks that line out of BetterGI's log.
// Read-only: presses F3 and Esc, never clicks.
(async function () {
    setGameMetrics(1920, 1080, 1);
    await genshin.returnMainUi();
    await sleep(1200);

    keyPress("F3");
    await sleep(4000);

    // Coordinates are relative to a 1920-wide Wish screen. Never infer
    // the currency from the order in which OCR returned the numbers.
    function readSlot(items, left, right) {
        const values = [];
        for (const item of items) {
            if (item.x < left || item.x >= right) continue;
            const m = item.text.replace(/[,，.\s]/g, "").match(/^\D{0,2}(\d{1,7})\D{0,2}$/);
            if (m) values.push(parseInt(m[1], 10));
        }
        return values.length === 1 ? values[0] : null;
    }

    function scan(cap, left, right, height) {
        const scale = cap.width / 1920;
        const ro = RecognitionObject.ocr(Math.round(left * scale), 0,
            Math.round((right - left) * scale), Math.round(cap.height * height));
        const list = cap.findMulti(ro);
        const items = [];
        for (let i = 0; i < list.count; i++) {
            items.push({ x: Math.round(list[i].x / scale), text: String(list[i].text || "").trim() });
        }
        return items;
    }

    function confirm(samples, value) {
        if (value !== null) samples.push(value);
        for (const v of samples) {
            if (samples.filter(x => x === v).length > samples.length / 2 && samples.length >= 2) return v;
        }
        return null;
    }

    const templates = [];
    // Mean brightness of 2x2 cells in the 20x20 single-digit slot.
    // Each row represents one numeral from the local SDK_SC_Web font (0..9).
    const numerals=[
        "0018ba600001de68f90007f800df300bf5009f700df3008f800df3008f800bf5009f7008f800cf3001de47fa000029cc7000",
        "0000293000002aff40000025ef40000000bf40000000bf40000000bf40000000bf40000000bf40000000bf20000000960000",
        "0018ba600001dd5af70006f601fd0006c301fd0000000af7000002be7000004ec2000002ef20011007ffddde1006bbbbb900",
        "004aba400003fb7cf50008f103fb00024005f9000007bfd10000035bf800046001ff0009e001ff0005fb7cf900005bdb6000",
        "00003db0000001dfd0000008afd000003d3fd00000c52fd00008b12fd1102fffffffc016667fe64000002fc00000001b3000",
        "004aaaa800008feed50000bb00000000d933000001fedfe400004004fe10034000df3009e000ef2004f95afa00005bdb7000",
        "00002850000006e80000006f80000002ee23100007fedef8000af801df300bf500af6008f700af5002ed45fd10003acc9200",
        "05aaaaaa3009ddddfb00010005f30000002ea00000009f40000001fe00000006fa00000009f70000000bf40000000a900000",
        "0039bb710002ed57fc0007f800df1005fd33fd00009fffe30002dfaefc100bf501cf600cf2007f7008fa34df20006bdca300",
        "0029ba700002ed57fb0008f700cf300af600af5007fa00cf5001bfddff20000234fb0000000ce2000001ae40000008810000",
    ].map(row=>Array.from(row,c=>parseInt(c,16)/15));
    function singleDigit(cap) {
        if(cap.width!==1920) return null; // other sizes still use OCR
        const src=cap.srcMat;
        function intensity(x,y,w,h) {
            const patch=src.SubMat(y,y+h,x,x+w);
            try {
                const v=patch.Mean(null);
                return (v.Val0+2*v.Val1+v.Val2)/4;
            } finally {patch.Dispose();}
        }
        const left=intensity(1725,38,9,18),right=intensity(1756,38,9,18);
        if(Math.max(left,right)>145||Math.abs(left-right)>25) return null;
        const bg=(left+right)/2, features=[];
        for(let y=37;y<57;y+=2) for(let x=1735;x<1755;x+=2) {
            const b=intensity(x,y,2,2);
            features.push(Math.max(0,Math.min(1,(b-bg)/(255-bg))));
        }
        const scores=numerals.map((row,d)=>({
            d,loss:row.reduce((sum,v,i)=>sum+(v-features[i])**2,0)/100
        })).sort((a,b)=>a.loss-b.loss);
        if(scores[0].loss<0.038 && scores[1].loss-scores[0].loss>0.018) {
            log.info("FATE_DIGIT "+scores[0].d+" error="+scores[0].loss.toFixed(4));
            return scores[0].d;
        }
        return null;
    }
    function fateNumber(cap,items,attempt) {
        if (!hasFateIcon(cap)) {
            log.info("FATE_ICON unconfirmed");
            return null;
        }
        const broad=readSlot(items,1718,1780);
        let digit=null;
        try {digit=singleDigit(cap);} catch(e) {log.warn("FATE_TEMPLATE "+String(e));}
        if(digit!==null) return broad===null || broad===digit ? digit : null;
        // Isolate the digits from the pink wish icon and the close button.
        const s=cap.width/1920;
        const box=attempt%2 ? [1726,31,86,34] : [1723,26,95,44];
        const list=cap.findMulti(RecognitionObject.ocr(...box.map(n=>Math.round(n*s))));
        const values=[];
        for(let i=0;i<list.count;i++){
            const text=String(list[i].text||"").trim().replace(/[,，\s]/g,"");
            if(/^\d{1,6}$/.test(text)) values.push(Number(text));
        }
        log.info("FATE_OCR digits="+values.join(","));
        if(values.length>1 || (values.length===1 && broad!==null && broad!==values[0])) return null;
        return values.length===1 ? values[0] : broad;
    }
    function hasFateIcon(cap) {
        const scale = cap.width / 1920;
        if (!templates.length) {
            for (const size of [37,40,34,43,31,46,28,49,52]) {
                const mat = file.readImageMatSync("fate" + size + ".png");
                const ro = RecognitionObject.templateMatch(mat, Math.round(1610*scale), 0,
                    Math.round(136*scale), Math.round(98*scale));
                ro.use3Channels = true;
                ro.threshold = 0.78;
                templates.push(ro);
            }
        }
        return templates.some(ro => cap.find(ro).isExist());
    }
    const gems = [], wishes = [];
    let found = null, fates = null;
    try {
        for (let attempt = 0; attempt < 5; attempt++) {
            if (attempt) await sleep(900);
            const cap = captureGameRegion();
            try {
                const items = scan(cap, 1190, 1881, 0.09);
                log.info("PRIMOGEM_OCR " + items.map(it => it.x + ":" + it.text).join(" | "));
                found = confirm(gems, readSlot(items, 1460, 1610));
                fates = confirm(wishes, fateNumber(cap,items,attempt));
            } catch (err) {
                log.warn("Wish OCR retry: " + String(err));
            } finally {
                cap.dispose();
            }
            if (found !== null && fates !== null) break;
        }
        if (found !== null) log.info("PRIMOGEMS=" + found);
        else log.warn("PRIMOGEMS not read");
        if (fates !== null) {
            log.info("VERIFIED_FATE_223=" + fates);
            log.info("INTERTWINED_FATE=" + fates);
        }
        else log.warn("INTERTWINED_FATE not read");
    } finally {
        keyPress("ESCAPE");
        await sleep(1500);
        await genshin.returnMainUi();
    }
})();
