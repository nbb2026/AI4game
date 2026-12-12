// Reads the Primogem and Intertwined Fate counts from the Wish screen (F3) and logs
// "PRIMOGEMS=<number>" and "INTERTWINED_FATE=<number>".
// The desktop widget on the Mac picks that line out of BetterGI's log.
// Read-only: presses F3 and Esc, never clicks.
(async function () {
    setGameMetrics(1920, 1080, 1);
    await genshin.returnMainUi();

    keyPress("F3");
    await sleep(4000);

    let found = null;
    let fates = null;
    let raw = "";
    for (let attempt = 0; attempt < 3 && found === null; attempt++) {
        const cap = captureGameRegion();
        // Top-right strip: [primogem icon] 12345 [+]   [fate icon] 12   [x]
        const ro = RecognitionObject.ocr(cap.width * 0.62, 0, cap.width * 0.36, cap.height * 0.09);
        const list = cap.findMulti(ro);
        const items = [];
        for (let i = 0; i < list.count; i++) {
            items.push({ x: list[i].x, text: String(list[i].text || "").trim() });
        }
        cap.dispose();
        items.sort((a, b) => a.x - b.x);
        raw = items.map(it => it.x + ":" + it.text).join(" | ");
        // The leftmost number in the strip is the Primogem count; the next one is the Fate count
        // (Intertwined Fate on the event banners, which is the tab the Wish screen opens on).
        const numbers = [];
        for (const it of items) {
            const m = it.text.replace(/[,，.\s]/g, "").match(/^\D{0,2}(\d{1,7})\D{0,2}$/);
            if (m) { numbers.push(parseInt(m[1], 10)); }
        }
        if (numbers.length > 0) { found = numbers[0]; }
        if (numbers.length > 1) { fates = numbers[1]; }
        if (found === null) { await sleep(1500); }
    }

    log.info("PRIMOGEM_OCR " + raw);
    if (found !== null) {
        log.info("PRIMOGEMS=" + found);
        if (fates !== null) { log.info("INTERTWINED_FATE=" + fates); }
    } else {
        log.warn("PRIMOGEMS not read");
    }

    keyPress("ESCAPE");
    await sleep(1500);
    await genshin.returnMainUi();
})();
