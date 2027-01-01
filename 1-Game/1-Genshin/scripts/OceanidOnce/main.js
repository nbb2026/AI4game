// BetterGI 0.68.0. Single Oceanid trial. No domain or repeat.
(async function () {
    const item = "净水之心", goal = 46;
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
    const before=await stock(null);
    if(before===null || before>=goal) return log.warn("ONCE_SKIP 库存异常或已达标");
    try { await boss(); }
    catch(e) {
        log.warn("ONCE_ERROR "+String(e));
        if(/取消|cancel|截图器未初始化/i.test(String(e))) return;
    }
    const after=await stock(before);
    log.info("ONCE_RESULT "+before+" -> "+after+" gain="+(after!==null && after>before));
})();


