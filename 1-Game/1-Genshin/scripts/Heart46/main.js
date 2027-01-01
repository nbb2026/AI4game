// BetterGI 0.68.0. Only independently confirmed backpack counts can latch the switch.
(async function () {
    async function runDomainGuarded(p) {
        let done=false, error, seen=0, retries=0, cooldown=0, success=false;
        const task=Promise.resolve(dispatcher.RunAutoDomainTask(p)).then(
            ()=>{done=true;},e=>{error=e;done=true;});
        try {
            while(!done) {
                await sleep(1350);
                if(done || success || retries>=2 || Date.now()<cooldown) continue;
                const frame=captureGameRegion();
                try {
                    const s=frame.width/1920;
                    const scan=(x,y,w,h)=>frame.findMulti(RecognitionObject.ocr(...[x,y,w,h].map(z=>Math.round(s*z))));
                    const btns=scan(650,730,1220,335);
                    let button;
                    for(let i=0;i<btns.count;i++) {
                        const t=String(btns[i].text).replace(/\s/g,"");
                        if(/获得奖励|使用原粹树脂|继续挑战/.test(t)) success=true;
                        if(/^(再次挑战|重新挑战)$/.test(t)) button=btns[i];
                    }
                    if(!button || success) {seen=0;continue;}
                    const top=scan(350,45,1220,645);
                    let msg="";
                    for(let i=0;i<top.count;i++) msg+=top[i].text;
                    msg=msg.replace(/\s/g,"");
                    if(!/挑战失败|挑战未达成|挑战未完成/.test(msg)||/挑战达成|获得奖励/.test(msg)) {seen=0;continue;}
                    if(++seen>=2 && !done) {
                        button.click();
                        retries++; seen=0; cooldown=Date.now()+18000;
                        log.info("DOMAIN_RETRY 点击再次挑战 "+retries);
                    }
                } finally {frame.dispose();}
            }
        } finally {await task;}
        if(error) throw error;
    }


    const item = "净水之心", goal = 46, strategy = "E:/BetterGI/User/AutoFight/钟离八重雷神桑多涅.json";
    const stateFile = "state.json";
    function load() {
        const s = JSON.parse(file.readTextSync(stateFile).replace(/^\uFEFF/, ""));
        if (s.goal !== goal || typeof s.done !== "boolean" ||
            (s.done && !(Number.isInteger(s.count) && s.count >= goal)))
            throw Error("净水之心状态文件无效");
        return s;
    }
    async function readBag() {
        await genshin.returnMainUi();
        const p = new CountInventoryItemParam();
        p.ItemNames.Add(item);
        p.StopByItemSort = false;
        const counts = await dispatcher.RunCountInventoryItemTask(p);
        const n = counts && counts[item];
        return Number.isInteger(n) && n >= 0 ? n : null;
    }
    async function stock(previous) {
        const votes = new Map();
        for (let i = 0; i < 3; i++) {
            const n = await readBag();
            log.info("HEART46_READ=" + (n === null ? "unknown" : n));
            // Reject implausible changes across a single claim. Recheck the first
            // count, the switch threshold and any non-increasing stock.
            if (n === null || (previous !== null && (n < previous || n > previous + 10))) continue;
            votes.set(n, (votes.get(n) || 0) + 1);
            if (votes.get(n) >= 2 || (previous !== null && n > previous && n < goal)) {
                log.info("HEART46_STOCK=" + n);
                return n;
            }
        }
        return null;
    }
    async function domain(remaining) {
        const p = new AutoDomainParam(Math.floor(remaining/20));
        p.PartyName = "秘境";
        p.DomainName = "荒废砌造坞";
        p.CombatStrategyPath = strategy;
        p.SpecifyResinUse = true;
        p.OriginalResinUseCount = Math.floor(remaining/20);
        p.CondensedResinUseCount = 0;
        p.TransientResinUseCount = 0;
        p.FragileResinUseCount = 0;
        log.info("HEART46_DOMAIN 荒废砌造坞");
        await runDomainGuarded(p);
    }
    function readText(cap,x,y,w,h) {
        const s=cap.width/1920;
        const list=cap.findMulti(RecognitionObject.ocr(...[x,y,w,h].map(v=>Math.round(v*s))));
        let text="";
        for(let i=0;i<list.count;i++) text+=list[i].text;
        return text.replace(/\s/g,"");
    }
    function towardCenter(x,y,yaw) {
        // Both world axes run opposite the map's pixel axes. Camera yaw is clockwise.
        const angle=Math.atan2(y-1788.15,x-276.96)*180/Math.PI;
        return ["W","WD","D","SD","S","SA","A","WA"][Math.round(((angle-yaw)%360+360)%360/45)%8];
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
                    log.info("OCEAN_REWARD_CLOSE 点击空白区域继续");
                    await sleep(750);
                }
                continue;
            }
            try {
                // BetterGI rejects minimap queries outside the main HUD.
                if(genshin.getPositionFromMap()) {
                    log.info("OCEAN_REWARD_CLOSED 已回到主界面");
                    return;
                }
            } catch(e) {if(!/主界面|小地图|坐标/.test(String(e))) throw e;}
        }
        throw Error("未确认奖励界面关闭，暂不打开背包");
    }
    async function findFlower() {
        const icon=flowerIcon(), f=file.readImageMatSync("F.png");
        const until=Date.now()+30000;
        let presses=0, lastPress=0, aligned=0, steps=0;
        while(Date.now()<until) {
            await sleep(400);
            const frame=captureGameRegion();
            let walk=false;
            try {
                const s=frame.width/1920;
                const roi=(...a)=>a.map(v=>Math.round(v*s));
                if(wet(frame) && !presses) return "swim";
                if(bossTitle.test(readText(frame,530,0,860,135))) return "fight";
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
                try {pos=genshin.getPositionFromMap("Teyvat",277,1788);}
                catch(e) {if(/主界面|小地图|坐标/.test(String(e))) continue;throw e;}
                if(!pos || !(Math.hypot((pos.X??pos.x)-276.96,(pos.Y??pos.y)-1788.15)<32)) return false;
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
                ro.threshold=0.80;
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
            if(walk) { steps++; await returnStep("W",340); }
        }
        return false;
    }
    const bossTitle=/纯水精|水精灵|洛蒂|蒂娅|洛狄/;
    // Same scaled HUD patch and BGR bounds as BetterGI Avatar.SwimmingConfirm.
    let cvMode=0;
    function wet(frame) {
        const s=frame.width/1920, mat=frame.srcMat;
        const area=mat.SubMat(Math.round(1025*s),Math.round(1036*s),Math.round(1819*s),Math.round(1828*s));
        try {
            if(!cvMode) {
                try {
                    const cv=OpenCvSharp.OpenCvSharp;
                    const mask=area.InRange(new cv.Scalar(242,223,39,0),new cv.Scalar(255,233,44,255));
                    try {return mask.CountNonZero()>0;} finally {mask.Dispose();}
                } catch(e) {cvMode=1;}
            }
            for(let y=0;y<area.Rows;y++) for(let x=0;x<area.Cols;x++) {
                const px=area.SubMat(y,y+1,x,x+1);
                try {
                    const c=px.Mean(null);
                    if(c.Val0>=242&&c.Val0<=255&&c.Val1>=223&&c.Val1<=233&&c.Val2>=39&&c.Val2<=44) return true;
                } finally {px.Dispose();}
            }
            return false;
        } finally {area.Dispose();}
    }
    function inWater() {
        const cap=captureGameRegion();
        try {return wet(cap);} finally {cap.dispose();}
    }
    function position() {
        const p=genshin.getPositionFromMap("Teyvat",277,1788);
        if(!p) return null;
        const x=p.X??p.x,y=p.Y??p.y,d=Math.hypot(x-276.96,y-1788.15);
        return d<=34 ? {x,y,d} : null;
    }
    async function land() {
        let dry=0,last, stuck=0;
        log.info("OCEAN_SHORE 暂停攻击与切人，游回平台");
        for(let i=0;i<36;i++) {
            await sleep(300);
            let pos;
            try {pos=position();} catch(e) {if(!/主界面|小地图|坐标/.test(String(e))) throw e;}
            const swimming=inWater();
            if(!pos) {dry=0;continue;}
            if(!swimming && pos.d<10) {
                if(++dry>=3) {log.info("OCEAN_DRY 已连续确认上岸");return true;}
                continue;
            }
            dry=0;
            const yaw=genshin.getCameraOrientation();
            if(!(yaw>=0&&yaw<=360)) continue;
            if(last!==undefined && pos.d>last-0.35) stuck++; else stuck=0;
            last=pos.d;
            const keys=towardCenter(pos.x,pos.y,yaw+(stuck>=3?(i%2?45:-45):0));
            try {
                for(const k of keys) keyDown(k);
                if(stuck>=2) keyPress("SPACE");
                await sleep(pos.d>6?700:320);
            } finally {for(const k of keys) keyUp(k);}
        }
        log.warn("OCEAN_SHORE_FAILED 未确认上岸，不切换角色");
        return false;
    }
    function rewardCue(frame) {
        if(readText(frame,1110,260,520,550).includes("接触征讨之花")) return true;
        const ro=RecognitionObject.templateMatch(flowerIcon(),...[260,100,1400,780].map(v=>Math.round(v*frame.width/1920)));
        ro.threshold=0.80;
        return frame.find(ro).isExist();
    }
    let flowerMat;
    function flowerIcon() {return flowerMat||(flowerMat=file.readImageMatSync("box.png"));}
    async function encounter(p,resume,deadline) {
        const ct=dispatcher.GetLinkedCancellationTokenSource();
        let ended=false,error,run,swim,water=0;
        let active=resume,locked=resume,arrived=0,lastF=0,center=0,prompt,prev,lastStep,bad=0;
        let visible=resume,absent=0,nextScan=0,lastPosition=Date.now();
        try {
            if(resume) {
                if(inWater()) return "swim";
                const f=new AutoFightParam();
                f.CombatStrategyPath=p.CombatStrategyPath;
                f.FightFinishDetectEnabled=true;
                f.PickDropsAfterFightEnabled=false;
                f.KazuhaPickupEnabled=false;
                f.Timeout=Math.max(1,Math.ceil((deadline-Date.now())/1000));
                run=dispatcher.RunAutoFightTask(f,ct.Token);
            } else run=dispatcher.RunAutoBossTask(p,ct.Token);
            run=Promise.resolve(run).then(()=>{ended=true},e=>{error=e;ended=true});
            while(!ended) {
                await sleep(380);
                if(ended) break;
                const now=Date.now();
                if(now>=deadline) return "timeout";
                if(locked || active && arrived) {
                    if(typeof AutoFightParam.SwimmingEnabled==="boolean" && AutoFightParam.SwimmingEnabled) {
                        swim=true;
                        AutoFightParam.SwimmingEnabled=false;
                    }
                    // React before reading the minimap: the swimming animation can hide the map.
                    if(inWater()) {
                        if(++water>=2) return "swim";
                        continue;
                    }
                    water=0;
                    if(now-lastPosition>12000) return "lost";
                }
                let pos;
                try {pos=locked?position():genshin.getPositionFromMap();}
                catch(e) {if(/主界面|小地图|地图匹配|坐标/.test(String(e))) continue;throw e;}
                if(!pos) continue;
                const x=pos.X??pos.x,y=pos.Y??pos.y,d=Math.hypot(x-276.96,y-1788.15);
                if(!(d<=34)) continue;
                lastPosition=now;
                if(!active) {
                    const cap=captureGameRegion();
                    try {
                        const title=readText(cap,530,0,860,135);
                        if(bossTitle.test(title)) {active=true;log.info("HEART46_ACTIVE "+title);continue;}
                        const s=cap.width/1920;
                        if(!prompt) {
                            prompt=RecognitionObject.templateMatch(file.readImageMatSync("F.png"),
                                ...[1060,280,180,530].map(v=>Math.round(v*s)));
                            prompt.threshold=0.82;
                        }
                        if(d>10 && now-lastF>1800 && cap.find(prompt).isExist()) {
                            const label=readText(cap,1140,280,480,530);
                            if(/挑战|纯水|触碰|水面|战斗|开启|调查|涟漪/.test(label) && !/树脂|领取|征讨/.test(label)) {
                                keyPress("F");lastF=now;log.info("HEART46_INTERACT F "+label);
                            }
                        }
                        center=d<7?center||now:0;
                        if(center && now-center>4500 && now-lastF>10000) return "missed";
                    } finally {cap.dispose();}
                    continue;
                }
                if(!locked) {
                    arrived=d<4?arrived||now:0;
                    if(!arrived || now-arrived<2600) continue;
                    locked=true;
                    log.info("OCEAN_CENTER d="+d.toFixed(1));
                }
                if(now>=nextScan) {
                    const frame=captureGameRegion();
                    try {
                        visible=bossTitle.test(readText(frame,530,0,860,135));
                        absent=visible?0:absent+1;
                        if(absent>=2 && (rewardCue(frame)||absent>=6)) {
                            log.info("OCEAN_HANDOFF 首领栏消失，停止战斗并寻找征讨之花");
                            return "flower";
                        }
                    } finally {frame.dispose();}
                    nextScan=now+800;
                }
                if(!visible) {prev=null;continue;}
                const stable=prev && Math.hypot(x-prev.x,y-prev.y)<3 && now-prev.t<1900;
                prev={x,y,t:now};
                if(!stable || d>26) continue;
                if(lastStep!==undefined) {
                    bad=d>lastStep+0.65?bad+1:0;
                    lastStep=undefined;
                }
                if(d<2.6) {bad=0;continue;}
                if(bad>=2||ended) continue;
                const yaw=genshin.getCameraOrientation();
                if(!(yaw>=0 && yaw<=360)) continue;
                lastStep=d;
                await returnStep(towardCenter(x,y,yaw),d>5?520:280);
            }
            if(error) {
                if(locked && /超时未找到征讨之花领奖界面/.test(String(error))) return "flower";
                throw error;
            }
            return resume?"flower":"native";
        } finally {
            // Wait for native input to be released before swimming or navigating to rewards.
            try { if(run&&!ended) {ct.Cancel();await run;} }
            finally {if(swim!==undefined) AutoFightParam.SwimmingEnabled=swim;ct.Dispose();}
        }
    }
    async function guardedRun(p) {
        const deadline=Date.now()+510000;
        let resume=false;
        for(let i=0;i<6 && Date.now()<deadline;i++) {
            let result=await encounter(p,resume,deadline);
            if(result==="native") return true;
            if(result==="missed"||result==="timeout"||result==="lost") {
                log.warn("OCEAN_ABORT "+result);return false;
            }
            await sleep(550);
            if(result==="swim" || inWater()) {
                if(!await land()) throw Error("未上岸，停止切人");
            }
            const frame=captureGameRegion();
            try {resume=bossTitle.test(readText(frame,530,0,860,135));}
            finally {frame.dispose();}
            if(resume) continue;
            const outcome=await findFlower();
            if(outcome==="fight") {resume=true;continue;}
            if(outcome==="swim") {
                if(!await land()) throw Error("寻花时未上岸");
                const retry=await findFlower();
                if(retry==="fight") {resume=true;continue;}
                return retry===true;
            }
            return outcome;
        }
        return false;
    }

    async function boss() {
        const p = new AutoBossParam();
        p.BossName = "纯水精灵";
        p.TeamName = "秘境";
        p.CombatStrategyPath = "E:/BetterGI/User/AutoFight/纯水精灵桑多涅优先.json";
        p.SpecifyRunCount = true;
        p.RunCount = 1;
        p.RewardRecognitionEnabled = true;
        p.ReviveRetryCount = 0;
        p.Timeout = 360;
        p.UseTransientResin = false;
        p.UseFragileResin = false;
        if (p.UseTransientResin !== false || p.UseFragileResin !== false) throw Error("树脂补充开关未关闭");
        if (!p.SpecifyRunCount || p.RunCount !== 1) throw Error("单次领奖参数无效");
        log.info("HEART46_BOSS 单次讨伐，不补充树脂");
        return await guardedRun(p);
    }
    function parseResin(text) {
        const m=text.replace(/\s/g,"").match(/(?:^|[^0-9])([0-9]{1,3})[/／]200(?![0-9])/);
        return m && +m[1]<=200 ? +m[1] : null;
    }
    function mapResin(cap,icon) {
        const s=cap.width/1920;
        const ro=RecognitionObject.templateMatch(icon,...[1200,20,580,65].map(v=>Math.round(s*v)));
        ro.threshold=0.76;
        const hit=cap.find(ro);
        let value=null;
        if(hit.isExist()) {
            const left=Math.round((hit.x+hit.width)/s);
            value=parseResin(readText(cap,left,22,Math.min(175,1920-left),56));
        }
        if(value===null) value=parseResin(readText(cap,1200,20,640,65));
        return value;
    }
    async function resin() {
        const icon=file.readImageMatSync("resin.png");
        for(let pass=0;pass<2;pass++) {
            await genshin.returnMainUi();
            keyPress("M");
            try {
                await sleep(1400);
                let prior=null;
                for(let i=0;i<7;i++) {
                    await sleep(400);
                    const cap=captureGameRegion();
                    try {
                        const value=mapResin(cap,icon);
                        if(value!==null&&prior===value) {
                            log.info("HEART46_RESIN="+value);
                            return value;
                        }
                        prior=value;
                    } finally {cap.dispose();}
                }
            } finally {await genshin.returnMainUi();}
        }
        throw Error("地图原粹树脂读数无法确认");
    }
    function latch(n) {
        const saved={goal,done:true,count:n,confirmedAt:new Date().toISOString()};
        if(file.writeTextSync(stateFile,JSON.stringify(saved),false)===false||!load().done)
            throw Error("达标状态保存失败");
        log.info("HEART46_DONE="+n);
    }
    // Only claim the earned handbook gifts here. The guild step runs afterwards.
    function matchResin(frame,name,x,y,w,h) {
        const s=frame.width/1920;
        const ro=RecognitionObject.templateMatch(file.readImageMatSync(name+".png"),...[x,y,w,h].map(v=>Math.round(s*v)));
        ro.threshold=0.83;
        const r=frame.find(ro);
        return r.isExist()?r:null;
    }
    async function openTransient() {
        await genshin.returnMainUi();
        keyPress("M");
        await sleep(1900);
        let frame=captureGameRegion();
        try {
            const b=matchResin(frame,"openResin",1200,20,580,65);
            if(!b) return false;
            b.click();
        }finally{frame.dispose();}
        await sleep(1200);
        frame=captureGameRegion();
        try {
            if(!readText(frame,800,227,320,95).includes("补充原粹树脂")) return false;
            const item=matchResin(frame,"transient",640,365,640,215);
            if(!item) return false;
            item.click();
        }finally{frame.dispose();}
        await sleep(850);
        frame=captureGameRegion();
        try {
            const selected=readText(frame,850,578,220,50);
            log.info("TRANSIENT_SELECTED "+selected);
            return selected.includes("须臾树脂") && !/脆弱|原石/.test(selected);
        }finally{frame.dispose();}
    }
    function useButton(frame,x,y,w,h) {
        const s=frame.width/1920;
        const buttons=frame.findMulti(RecognitionObject.ocr(...[x,y,w,h].map(v=>Math.round(v*s))));
        for(let i=0;i<buttons.count;i++) if(String(buttons[i].text).trim()==="使用") return buttons[i];
        return null;
    }
    function expiryMinutes(text) {
        const m=/^(?:剩余)?(\d{1,2})(天|小时|分钟|分|秒)(?:后)?(?:过期|失效)(?:[，,。]?使用后获得60点原粹树脂[。]?)?$/.exec(text);
        if(!m || +m[1]===0) return null;
        return Number(m[1])*({天:1440,小时:60,分钟:1,分:1,秒:1/60})[m[2]];
    }
    async function tryOneTransient(day,expiryOnly=false) {
        const mark="transient-day.txt";
        if(day!==gameDay() || file.readTextSync(mark).trim()===day) return;
        try {
            if(!await openTransient()) {log.info("TRANSIENT_SKIP 背包未确认须臾树脂");return;}
            let first;
            if(expiryOnly) {
                const probe=captureGameRegion();
                try {first=expiryMinutes(readText(probe,610,638,705,65));}
                finally {probe.dispose();}
                await sleep(450);
            }
            let frame=captureGameRegion();
            try {
                if(!readText(frame,800,227,320,95).includes("补充原粹树脂")) return;
                const text=readText(frame,845,574,245,60);
                if(!text.includes("须臾树脂") || /脆弱|原石/.test(text)) return;
                if(expiryOnly) {
                    const desc=readText(frame,610,638,705,65);
                    const minutes=expiryMinutes(desc);
                    log.info("TRANSIENT_EXPIRY "+desc);
                    if(minutes===null || minutes>1440 || minutes!==first) return;
                }
                const button=useButton(frame,1110,716,170,110);
                if(!button || day!==gameDay()) return;
                if(file.writeTextSync(mark,day,false)===false || file.readTextSync(mark).trim()!==day) return;
                button.click();
                log.info((expiryOnly?"EXPIRING":"COMMISSION")+"_TRANSIENT 点击使用已核实的须臾树脂");
            } finally {frame.dispose();}
            await sleep(1400);
            frame=captureGameRegion();
            try {
                const pane=readText(frame,590,200,750,620);
                if(pane.includes("快捷使用") && !/脆弱树脂|原石/.test(pane)) {
                    const count=readText(frame,902,530,118,94);
                    if(!/^(?:使用数量[:：]?)?0?1$/.test(count)) {log.warn("TRANSIENT_SKIP 数量不是明确的1");return;}
                    const b=useButton(frame,1110,707,165,106);
                    if(!b) return;
                    b.click();
                    await sleep(1200);
                }
            } finally {frame.dispose();}
            frame=captureGameRegion();
            try {
                if(readText(frame,815,215,310,145).includes("获得")) click(960,920);
            } finally {frame.dispose();}
            await sleep(700);
        } finally {await genshin.returnMainUi();}
    }

    function progressFrom(page) {
        page=page.replace(/\s/g,"").replace(/／/g,"/");
        const c=page.match(/每日委托奖励([0-4])\/4/);
        const r=page.match(/原粹树脂消耗(\d{1,3})\/120/);
        const l=page.match(/长效历练点[^0-9]{0,6}(\d+(?:\.\d+)?)/);
        return c&&r ? {claims:+c[1],used:+r[1],long:l?+l[1]:null} : null;
    }
    function eligible(info) {
        return !!info && info.claims===3 && info.used===100 && info.long!==null && info.long>=0.7;
    }
    async function handbook(allowClaim) {
        await genshin.returnMainUi();
        keyPress("F1");
        try {
            await sleep(1900);
            let selected=false;
            for(let i=0;i<3 && !selected;i++) {
                const frame=captureGameRegion();
                try {
                    const s=frame.width/1920;
                    const opts=frame.findMulti(RecognitionObject.ocr(0,Math.round(60*s),Math.round(400*s),Math.round(900*s)));
                    for(let j=0;j<opts.count;j++) if(String(opts[j].text).trim()==="委托") {
                        opts[j].click();selected=true;break;
                    }
                } finally {frame.dispose();}
                await sleep(900);
            }
            if(!selected) return null;
            await sleep(650);
            let prior=null;
            for(let k=0;k<3;k++){
                const cap=captureGameRegion();
                try {
                    const info=progressFrom(readText(cap,270,100,1420,830));
                    if(info && prior && JSON.stringify(info)===JSON.stringify(prior)) {
                        log.info("COMMISSION_PROGRESS "+JSON.stringify(info));
                        if(allowClaim && info.used===100 && info.claims<3) {
                            const roi=[735,675,465,140].map(v=>Math.round(v*cap.width/1920));
                            const ro=RecognitionObject.templateMatch(file.readImageMatSync("encounter.png"),...roi);
                            ro.threshold=0.85;
                            const gift=cap.find(ro);
                            if(gift.isExist()) {
                                gift.click();
                                log.info("COMMISSION_GIFT 领取已有历练点奖励后复核");
                                await sleep(1600);
                                return {recheck:true};
                            }
                        }
                        return info;
                    }
                    prior=info;
                } finally {cap.dispose();}
                await sleep(500);
            }
            return null;
        } finally {await genshin.returnMainUi();}
    }
    function gameDay() {
        const now=new Date();
        now.setHours(now.getHours()-4);
        return [now.getFullYear(),now.getMonth()+1,now.getDate()].join("-");
    }
    async function checkCommissionProgress(remaining) {
        const day=gameDay(), guard="commission-day.txt";
        if(file.readTextSync(guard).trim()===day) return;
        let info=await handbook(true);
        if(info && info.recheck) info=await handbook(false);
        if(!eligible(info)) {
            if(!info || info.claims<4) log.info("COMMISSION_SKIP 未确认3/4、100/120及足量长效历练点，继续原生领奖");
            return;
        }
        // The last point may regenerate while the handbook is open.
        if(remaining<20 && day===gameDay()) remaining=await resin();
        if(remaining<20 && day===gameDay()) {
            await tryOneTransient(day);
            remaining=await resin();
            log.info("COMMISSION_RESIN_CHECK="+remaining);
        }
        const deadline=Date.now()+165*60000;
        while(remaining<20) {
            if(day!==gameDay() || Date.now()>=deadline) return;
            const minutes=Math.min(30,Math.max(1,(20-remaining-1)*8+1));
            log.info("COMMISSION_WAIT 原粹树脂="+remaining+"，"+minutes+"分钟后复查，不使用补充道具");
            await sleep(Math.max(1,Math.min(minutes*60000,deadline-Date.now())));
            if(day!==gameDay()) return;
            remaining=await resin();
        }
        if(day!==gameDay() || !eligible(await handbook(false))) return;
        const checked=await resin();
        if(checked<20 || day!==gameDay() || file.readTextSync(guard).trim()===day) return;
        const p=new AutoDomainParam(1);
        p.PartyName="秘境";
        p.DomainName="荒废砌造坞";
        p.CombatStrategyPath=strategy;
        p.SpecifyResinUse=true;
        p.OriginalResinUseCount=0;
        p.OriginalResin40UseCount=0;
        p.OriginalResin20UseCount=1;
        p.CondensedResinUseCount=0;
        p.TransientResinUseCount=0;
        p.FragileResinUseCount=0;
        if(p.OriginalResin20UseCount!==1 || !p.SpecifyResinUse) return;
        if(file.writeTextSync(guard,day,false)===false || file.readTextSync(guard).trim()!==day)
            throw Error("补跑标记未保存，取消消费");
        log.info("COMMISSION_20_ONLY 补足最后一份委托，限20点");
        await runDomainGuarded(p);
        const after=await resin();
        log.info("COMMISSION_AFTER 树脂 "+checked+" -> "+after+"，转入原生领奖");
    }

    async function drain() {
        let done=load().done;
        let remaining=await resin(), n=null, stalls=0;
        const initialResin=remaining;
        if(!done) {
            n=await stock(null);
            if(n===null && remaining>=40) throw Error("无法确认净水之心库存");
            if(n!==null && n>=goal) {latch(n);done=true;}
        }
        let checkedExpiry=false;
        for(;;) {
            if(!checkedExpiry && remaining<=139) {
                checkedExpiry=true;
                const prior=remaining, day=gameDay();
                try {await tryOneTransient(day,true);}
                catch(e) {
                    if(/cancel|取消/i.test(String(e))) throw e;
                    log.warn("TRANSIENT_CHECK_FAILED "+String(e));
                }
                remaining=await resin();
                log.info("TRANSIENT_RECHECK "+prior+" -> "+remaining);
            }
            if(remaining<20) break;
            const before=remaining;
            if(done || before<40) {
                log.info("HEART46_DOMAIN_RESIN="+before);
                await domain(before);
            } else {
                if(n===null) {
                    n=await stock(null);
                    if(n===null) throw Error("净水之心读数不明");
                    if(n>=goal) {latch(n);done=true;continue;}
                }
                await boss();
                const next=await stock(n);
                if(next===null) throw Error("无法确认领奖后库存");
                log.info("HEART46_GAIN="+(next-n));
                n=next;
                if(n>=goal) {latch(n);done=true;}
            }
            remaining=await resin();
            if(remaining>=20 && remaining>=before) {
                if(++stalls>=2) throw Error("连续两轮树脂未减少，余量="+remaining);
                log.warn("HEART46_RETRY 未消耗树脂，复查后重试一次");
                await sleep(5000);
            } else stalls=0;
        }
        log.info("HEART46_DRAINED="+remaining+" 原粹树脂不足20，继续一条龙");
        if(initialResin-remaining<120) {
            try {await checkCommissionProgress(remaining);}
            catch(e) {
                if(/取消|cancel|截图器未初始化/i.test(String(e))) throw e;
                log.warn("COMMISSION_CHECK 未能复核，继续原生领取 "+String(e));
            }
        }
    }
    try { await drain(); }
    catch(e) {
        if(/取消|cancel|截图器未初始化/i.test(String(e))) throw e;
        log.error("HEART46_BLOCKED "+String(e)+"，已暂停。可在BetterGI停止，或手动消耗后打开地图复核。");
        // A thrown JS error alone would let BetterGI advance. No keyboard or
        // mouse input while waiting for cancellation or a manual map check.
        const icon=file.readImageMatSync("resin.png");
        let prior=null;
        for(;;) {
            await sleep(5000);
            const cap=captureGameRegion();
            try {
                const value=mapResin(cap,icon);
                if(value!==null && value<20 && prior===value) {
                    log.info("HEART46_DRAINED="+value+" 手动消耗后已复核");
                    break;
                }
                prior=value;
            } finally {cap.dispose();}
        }
        await genshin.returnMainUi();
    }
})();




